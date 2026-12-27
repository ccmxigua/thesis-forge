"""Synthetic mapped text and synthetic PDFs. No native acceptance or user material."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import json
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as E

from tests.test_dynamic_styleref_header_gate import source, rendered
from tests.test_native_toc_folio_gate import docfile, pdffile
from dynamic_styleref_header_gate import audit_styleref_headers
from native_source_cache_diagnostic import inspect_cached_headers
from native_toc_folio_gate import audit_toc_folios

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DATA = "{http://schemas.openxmlformats.org/officeDocument/2006/customXml}"
T = "{urn:example:anonymous}"
ID = "{93A13C9F-081A-4B70-9670-246002A75CC2}"
DOC = "word/document.xml"
DEFAULT_PATH = "/s:catalog[1]/s:title[2]"


def xml(root):
    return E.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def wrap(run, *, path=DEFAULT_PATH, prefix="xmlns:s='urn:example:anonymous'",
         mapped=True, ns=W, whole=False):
    original = run.getparent() if whole else run
    sdt = E.Element(W + "sdt")
    props = E.SubElement(sdt, W + "sdtPr")
    E.SubElement(props, W + "id", {W + "val": "9241"})
    if mapped:
        attrs = {W + "storeItemID": ID, W + "xpath": path, W + "prefixMappings": prefix}
        E.SubElement(props, ns + "dataBinding", attrs)
    E.SubElement(props, W + "text")
    original.getparent().replace(original, sdt)
    E.SubElement(sdt, W + "sdtContent").append(original)
    return sdt


def xml_store(parts, value, *, duplicate=False, malformed=False, modified=None, bare=False):
    docrels = "word/_rels/document.xml.rels"
    ct = "[Content_Types].xml"
    rels, types = E.fromstring(parts[docrels]), E.fromstring(parts[ct])
    for j in ([2, 3] if duplicate else [2]):
        store = 'item' + str(j) + '.xml'
        prop = 'itemProps' + str(j) + '.xml'
        E.SubElement(rels, PKG + "Relationship", Id="rIdMapped" + str(j),
                     Target="../customXml/" + store, Type=R + "customXml")
        deps = E.Element(PKG + "Relationships")
        E.SubElement(deps, PKG + "Relationship", Id="rId1",
                     Target=prop, Type=R + "customXmlProps")
        parts["customXml/_rels/" + store + ".rels"] = xml(deps)
        props = E.Element(DATA + "datastoreItem", {DATA + "itemID": ID.lower()})
        parts["customXml/" + prop] = xml(props)
        E.SubElement(types, types.tag.replace("Types", "Override"),
                     PartName="/customXml/" + prop,
                     ContentType="application/vnd.openxmlformats-officedocument.customXmlProperties+xml")
        q = "" if bare else T
        root = E.Element(q + "catalog")
        E.SubElement(root, q + "title").text = "Do not disclose this other record"
        second = E.SubElement(root, q + "title")
        second.text = value
        if modified:
            modified(second)
        parts["customXml/" + store] = b"<broken" if malformed else xml(root)
    parts[docrels], parts[ct] = xml(rels), xml(types)


@contextmanager
def fixture(role="title", *, stored=None, cached="8", missing=False, duplicate=False, malformed=False,
            modified=None, bare=False, control_change=None, package_change=None, **wrap_args):
    """Use the same paragraph text in the XML and PDF fixture, vary only its source mapping."""
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        initial = folder / "input.docx"
        pdf = folder / "fixture.pdf"
        is_toc = role.startswith("toc")
        if is_toc:
            docfile(initial, page=cached)
            pdffile(pdf, displayed=cached, footer="8")
        else:
            source(initial, continuation=role == "continuation")
            rendered(pdf, continuation=role == "continuation")
        with ZipFile(initial) as z:
            parts = {k: z.read(k) for k in z.namelist()}
        # This is an intentionally matching saved STYLEREF result.
        if not is_toc:
            hdr = E.fromstring(parts["word/header2.xml"])
            next(hdr.iter(W + "t")).text = "Chapter two"
            parts["word/header2.xml"] = xml(hdr)
        part = {"header": "word/header2.xml", "toc_footer": "word/footer1.xml"}.get(role, DOC)
        root = E.fromstring(parts[part])
        text, index = {
            "title": ("Chapter two", 0), "anchor": ("Anonymous cover", 0),
            "continuation": ("Anonymous body on physical page 3", 0),
            "other": ("Anonymous supporting paragraph", 0), "header": ("Chapter two", 0),
            "toc_start": ("CONTENTS", 0), "toc_end": ("Body start", 0),
            "toc_target": ("Afterword", 1), "toc_row": ("Afterword", 0),
            "toc_folio": ("8", 0), "toc_footer": ("I", 0),
        }[role]
        run = [n for n in root.iter(W + "t") if n.text == text][index].getparent()
        sdt = wrap(run, **wrap_args)
        if control_change:
            control_change(sdt)
        parts[part] = xml(root)
        if not missing:
            xml_store(parts, text if stored is None else stored, duplicate=duplicate,
                      malformed=malformed, modified=modified, bare=bare)
        if package_change:
            package_change(parts)
        dst = folder / "mapped.docx"
        with ZipFile(dst, "x", compression=ZIP_DEFLATED) as out:
            for key, val in parts.items():
                out.writestr(key, val)
        before = (dst.read_bytes(), pdf.read_bytes())
        yield dst, pdf
        assert before == (dst.read_bytes(), pdf.read_bytes())


class MappedTitleTests(unittest.TestCase):
    def evaluate(self, role="title", **kwargs):
        with fixture(role, **kwargs) as (doc, pdf):
            result = (audit_toc_folios(doc, pdf) if role.startswith("toc") else
                      audit_styleref_headers(doc, pdf, require_dynamic=True, require_heading1=True))
            self.assertFalse(result["native_verified"])
            self.assertFalse(result["submission_ready"])
            self.assertEqual(result["docx_sha256"], sha256(doc.read_bytes()).hexdigest())
            self.assertEqual(result["pdf_sha256"], sha256(pdf.read_bytes()).hexdigest())
            return result

    def blocked(self, result, issue):
        self.assertEqual(result["status"], "hold")
        self.assertIn(issue, [r["code"] for r in result["findings"]])
        self.assertNotIn("Do not disclose", json.dumps(result))

    def test_saved_pdf_and_styleref_agree_but_title_maps_to_another_value(self):
        self.blocked(self.evaluate(stored="Earlier name"), "mapped_text_value_mismatch")

    def test_stale_section_start_and_invisible_whitespace_changes_hold(self):
        for role, value in [("anchor", "Old cover"), ("title", "Chapter  two"),
                            ("title", "Chapter two "), ("title", "Chapter Two")]:
            with self.subTest(role=role, value=value):
                self.blocked(self.evaluate(role, stored=value), "mapped_text_value_mismatch")

    def test_cached_header_uses_no_positive_binding_if_mapped_title_disagrees(self):
        with fixture(stored="Private outdated store value") as (doc, _):
            q = inspect_cached_headers(doc)
            item = q["observations"][-1]
            self.assertEqual(item["cached_result"], "Chapter two")
            self.assertIsNone(item["section_start_heading_candidate"])
            self.assertEqual(item["classification"], "cache_observed_mapping_unresolved")
            self.assertEqual(item["mapping"]["issue"], "mapped_text_value_mismatch")
            self.assertNotIn("Private outdated store value", json.dumps(q))
            self.assertTrue(all(q[n] is False for n in
                                ("native_live_update_pass", "native_verified", "submission_ready")))

    def test_exact_single_node_mapping_and_run_partitions_keep_mechanical_check(self):
        def split(sdt):
            r = sdt.find(W + "sdtContent/" + W + "r")
            r.find(W + "t").text = "Chapter "
            E.SubElement(E.SubElement(r.getparent(), W + "r"), W + "t").text = "two"
        for args in [{}, {"path": "/s:catalog/s:title[2]", "control_change": split},
                     {"bare": True, "path": "/catalog/title[2]", "prefix": ""}]:
            with self.subTest(args=args), fixture(**args) as (doc, pdf):
                self.assertEqual(audit_styleref_headers(doc, pdf, require_dynamic=True)["status"], "verified")
                item = inspect_cached_headers(doc)["observations"][-1]
                self.assertEqual(item["classification"], "section_start_heading_cache_matches")
                self.assertEqual(item["mapping"]["status"], "exact")
                self.assertEqual(item["mapping"]["checks"][0]["value_sha256"],
                                 sha256(b"Chapter two").hexdigest())
                self.assertNotIn("Do not disclose", json.dumps(item))

    def test_unrelated_control_unmapped_sdt_and_unrelated_broken_store_do_not_change_result(self):
        for args in [{"role": "other", "stored": "Unrelated"},
                     {"role": "title", "mapped": False, "malformed": True},
                     {"role": "toc_target", "mapped": False, "missing": True}]:
            with self.subTest(args=args):
                self.assertEqual(self.evaluate(**args)["status"], "verified")

    def test_missing_ambiguous_or_malformed_item_does_not_fall_back_to_display(self):
        for args in [{"missing": True}, {"duplicate": True}, {"malformed": True}]:
            with self.subTest(args=args):
                self.blocked(self.evaluate(**args), "mapped_text_store_unresolved")

    def test_no_guess_for_invalid_mapping_or_unsupported_path(self):
        for args in [{"path": "/s:catalog/s:title"}, {"path": "/s:catalog/s:title[0]"},
                     {"path": "/s:catalog/s:title[999]"}, {"path": "//s:title[2]"},
                     {"path": "/s:catalog/*[2]"}, {"path": "/s:catalog/other:title[2]"},
                     {"path": "/s:catalog/s:title[last()]"}, {"prefix": "xmlns:s='urn:wrong'"},
                     {"prefix": "xmlns:s='urn:example:anonymous' xmlns:s='urn:wrong'"},
                     {"path": "/s:catalog/s:title[2]/@value"}]:
            with self.subTest(args=args):
                self.blocked(self.evaluate(**args), "mapped_text_path_unresolved")

    def test_ambiguous_rich_placeholder_or_non_text_data_is_never_an_exact_match(self):
        def repeat(c):
            pr = c.find(W + "sdtPr")
            E.SubElement(pr, W15 + "dataBinding", dict(pr.find(W + "dataBinding").attrib))
        def placeholder(c):
            E.SubElement(c.find(W + "sdtPr"), W + "showingPlcHdr")
        def rich(c):
            c.find(".//" + W + "text").tag = W + "richText"
        def add_element(node):
            E.SubElement(node, T + "nested")
        for args in [{"control_change": repeat}, {"control_change": placeholder},
                     {"control_change": rich}, {"ns": W15}, {"modified": add_element}]:
            with self.subTest(args=args):
                self.blocked(self.evaluate(**args), "mapped_text_shape_unresolved")

    def test_active_header_or_footer_field_result_cannot_be_a_mapped_value(self):
        for role in ("header", "toc_footer"):
            with self.subTest(role=role):
                self.blocked(self.evaluate(role, stored="Other"), "mapped_field_result_unresolved")

    def test_toc_title_termination_and_target_must_agree_with_mapping(self):
        for role in ("toc_start", "toc_end", "toc_target"):
            with self.subTest(role=role):
                self.blocked(self.evaluate(role, stored="Earlier text"), "mapped_text_value_mismatch")
                self.assertEqual(self.evaluate(role)["status"], "verified")

    def test_toc_row_and_pageref_caches_inside_mapped_controls_hold(self):
        for role in ("toc_row", "toc_folio"):
            with self.subTest(role=role):
                self.blocked(self.evaluate(role, stored="Unrelated"), "mapped_field_result_unresolved")

    def test_block_owner_cannot_hide_a_mapping_outside_the_measured_paragraph(self):
        self.blocked(self.evaluate("toc_start", whole=True, stored="Old directory"),
                     "mapped_text_shape_unresolved")
        self.blocked(self.evaluate("toc_row", whole=True, stored="Old name"),
                     "mapped_field_result_unresolved")

    def test_duplicate_relationship_ids_and_case_variants_hide_no_other_title(self):
        def doc_id(parts):
            path = "word/_rels/document.xml.rels"
            parts[path] = parts[path].replace(b"rIdMapped3", b"rIdMapped2")
            p = "customXml/item2.xml"
            parts[p] = parts[p].replace(b"Chapter two", b"Conflicting title")

        def item_id(parts):
            path = "customXml/_rels/item2.xml.rels"
            root = E.fromstring(parts[path])
            root.insert(0, E.Element(PKG + "Relationship", Type=R + "customXmlProps",
                                     Id="rId1", Target="itemProps1.xml"))
            parts[path] = xml(root)

        def case_alias(parts):
            parts["customXml/Item2.xml"] = parts["customXml/item2.xml"].replace(
                b"Chapter two", b"Conflicting title")

        def ambiguous_type(parts):
            name = "[Content_Types].xml"
            root = E.fromstring(parts[name])
            entry = root[-1]
            root.insert(len(root) - 1, E.Element(entry.tag, PartName=entry.get("PartName"),
                                                 ContentType="application/xml"))
            parts[name] = xml(root)

        for change in (doc_id, item_id, case_alias, ambiguous_type):
            with self.subTest(change=change.__name__):
                result = self.evaluate(package_change=change, duplicate=change is doc_id)
                self.blocked(result, "mapped_text_store_unresolved")

    def test_binding_leaf_allows_no_conflicting_instruction_or_child(self):
        def competing(sdt):
            sdt.find(".//" + W + "dataBinding").set("xpath", "/s:catalog/s:title[1]")

        def nested(sdt):
            E.SubElement(sdt.find(".//" + W + "dataBinding"), W + "text")

        for change in (competing, nested):
            with self.subTest(change=change.__name__):
                self.blocked(self.evaluate(control_change=change), "mapped_text_shape_unresolved")

    def test_in_memory_title_without_the_original_package_cannot_supply_a_mapping(self):
        from docx import Document
        from native_toc_folio_gate import source_rows

        with fixture("toc_target") as (doc, _):
            with self.assertRaisesRegex(ValueError, "^mapped_text_store_unresolved$"):
                source_rows(Document(doc))

    def test_only_the_selected_item_and_position_supply_the_source_value(self):
        def missing_id(sdt):
            del sdt.find(".//" + W + "dataBinding").attrib[W + "storeItemID"]

        def wrong_id(sdt):
            sdt.find(".//" + W + "dataBinding").set(W + "storeItemID", ID.replace("93A", "AB4"))

        for change in (missing_id, wrong_id):
            with self.subTest(change=change.__name__):
                self.blocked(self.evaluate(control_change=change), "mapped_text_store_unresolved")
        self.blocked(self.evaluate(path="/s:catalog/s:title[1]"), "mapped_text_value_mismatch")

    def test_cache_observation_preserves_the_raw_row_but_exposes_the_strict_hold(self):
        from native_toc_cache_diagnostic import observe

        for value, issue in [("Afterword", None), ("Previous", "mapped_text_value_mismatch")]:
            with self.subTest(value=value), fixture("toc_target", stored=value) as (doc, _):
                r = observe(doc, sha256(doc.read_bytes()).hexdigest())
                self.assertEqual(r["strict_source_issue"], issue)
                self.assertEqual(r["rows"][0]["cached_folio"], "8")
                self.assertNotIn("Previous", json.dumps(r))

    def test_only_coherent_targets_can_supply_an_anonymous_cache_candidate(self):
        from tests.test_post_native_toc_candidate import receipt, run

        for mode in ("cache_only", "split_hyperlinks"):
            for value in ("Afterword", "Former title"):
                with self.subTest(value=value, mode=mode), fixture(
                    "toc_target", stored=value, cached="12"
                ) as (doc, pdf):
                    obs = doc.with_name("synthetic.json")
                    destination = doc.with_name("new.docx")
                    receipt(doc, pdf, obs)
                    r = run(doc, pdf, obs, destination, mode=mode)
                    self.assertTrue(all(r[k] is False for k in
                                        ("native_refresh_pass", "native_verified", "submission_ready")))
                    if value == "Former title":
                        self.assertEqual(r["status"], "hold")
                        self.assertIn("mapped_text_value_mismatch", r["findings"])
                        self.assertFalse(destination.exists())
                        continue
                    self.assertEqual(r["status"], "candidate_requires_native_review", r)
                    with ZipFile(doc) as before, ZipFile(destination) as after:
                        self.assertEqual(set(before.namelist()), set(after.namelist()))
                        self.assertEqual([p for p in before.namelist() if before.read(p) != after.read(p)], [DOC])
                    self.assertEqual(audit_toc_folios(destination, pdf)["status"], "hold")
                    corrected = doc.with_name("corrected.pdf")
                    pdffile(corrected, displayed="8", footer="8")
                    self.assertEqual(audit_toc_folios(destination, corrected)["status"], "verified")

    def test_new_print_cannot_substitute_for_the_source_print_during_repair(self):
        from tests.test_post_native_toc_candidate import receipt, run

        with fixture("toc_target", cached="12") as (doc, _):
            new_print = doc.with_name("different.pdf")
            pdffile(new_print, displayed="8", footer="8")
            obs = doc.with_name("synthetic.json")
            destination = doc.with_name("new.docx")
            receipt(doc, new_print, obs)
            result = run(doc, new_print, obs, destination)
            self.assertIn("pdf_toc_cache_mismatch", result["findings"])
            self.assertEqual(result["status"], "hold")
            self.assertFalse(destination.exists())

    def test_release_callers_preserve_the_mapping_hold(self):
        from dual_native_release import _mechanical_styleref_evidence, _mechanical_toc_evidence

        for role in ("title", "toc_target"):
            with self.subTest(role=role), fixture(role, stored="Other name") as (doc, pdf):
                x, y = [{"sha256": sha256(path.read_bytes()).hexdigest()} for path in (doc, pdf)]
                with self.assertRaisesRegex(ValueError, "mapped_text_value_mismatch"):
                    if role == "title":
                        spec = {"roles": {"header": {"header_content": {"right_field": "styleref_heading_1"}}}}
                        _mechanical_styleref_evidence(doc, pdf, spec, x, y, {"pages": []})
                    else:
                        _mechanical_toc_evidence(doc, pdf, {"toc": {"status": "passed"}}, x, y)

    def test_packaged_diagnostic_cli_reports_the_conflict_without_store_contents(self):
        import subprocess
        import sys

        with fixture(stored="Earlier display in private XML") as (doc, _):
            script = Path(__file__).resolve().parents[1] / "scripts" / "native_source_cache_diagnostic.py"
            p = subprocess.run([sys.executable, "-B", str(script), str(doc)], capture_output=True, check=True)
            r = json.loads(p.stdout)
            self.assertEqual(r["status"], "diagnostic_only")
            self.assertEqual(r["observations"][-1]["mapping"]["issue"], "mapped_text_value_mismatch")
            self.assertTrue(all(r[k] is False for k in ("native_live_update_pass", "native_verified", "submission_ready")))
            self.assertNotIn(b"Earlier display in private XML", p.stdout + p.stderr)

    def test_untrusted_supplement_cannot_erase_an_existing_section_contradiction(self):
        import fitz

        for stored in ("Anonymous supporting paragraph", "Outdated supplement"):
            with self.subTest(stored=stored), fixture("other", stored=stored) as (doc, pdf):
                wrong = doc.with_name("wrong-section.pdf")
                with fitz.open(pdf) as rendered_doc:
                    rendered_doc[2].insert_text((72, 330), "Anonymous supporting paragraph")
                    rendered_doc.save(wrong)
                self.blocked(audit_styleref_headers(doc, wrong, require_dynamic=True),
                             "styleref_body_evidence_order_or_section_unresolved")

    def test_untrusted_supplement_does_not_authorize_a_continuation(self):
        exact = self.evaluate("continuation")
        self.assertEqual(exact["status"], "verified", exact["findings"])
        bad = self.evaluate("continuation", stored="Previous print")
        self.blocked(bad, "styleref_continuation_section_evidence_unresolved")
        self.assertEqual(bad["unresolved_body_mappings"][0]["physical_page"], 3)
        self.assertEqual(bad["unresolved_body_mappings"][0]["mapping"]["issue"], "mapped_text_value_mismatch")
        self.assertTrue(all(item["physical_page"] != 3 for item in bad["independent_body_page_anchors"]))
