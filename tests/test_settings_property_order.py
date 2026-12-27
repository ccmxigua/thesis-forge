"""Anonymous CT_Settings regressions. No rendering or native acceptance inferred."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree as X

from docx import Document
from docx.oxml import OxmlElement
from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import apply_format_spec
import ooxml_compatibility
import postprocess_docx
import toc_navigation
import toc_refresh

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
EXT = "{urn:anonymous:future}"
VAL = W + "val"


def node(key, **attrs):
    result = OxmlElement("w:" + key)
    for k, v in attrs.items():
        result.set(W + k, v)
    return result


def toc_fixture():
    doc = Document()

    def delimiter(p, kind):
        p.add_run()._r.append(node("fldChar", fldCharType=kind))

    def instruction(p, content):
        element = node("instrText")
        element.text = " " + content + " "
        p.add_run()._r.append(element)

    p = doc.add_paragraph()
    delimiter(p, "begin")
    instruction(p, r'TOC \o "1-3" \h')
    delimiter(p, "separate")
    row = doc.add_paragraph(style="TOC Heading")
    delimiter(row, "begin")
    instruction(row, r"HYPERLINK \l old")
    delimiter(row, "separate")
    row.add_run("Gamma")
    delimiter(row, "end")
    row.add_run("\t")
    delimiter(row, "begin")
    instruction(row, r"PAGEREF old \h")
    delimiter(row, "separate")
    row.add_run("26")
    delimiter(row, "end")
    delimiter(doc.add_paragraph(), "end")
    heading = doc.add_heading("Gamma", level=1)
    heading._p.insert(1, node("bookmarkStart", id="10", name="GammaTarget"))
    heading._p.append(node("bookmarkEnd", id="10"))
    return doc


def repair(doc):
    plan = SimpleNamespace(owners={doc.paragraphs[3]._p: "heading_1"})
    return toc_navigation.repair_toc_links(doc, {"toc_results": {doc.paragraphs[1]._p}}, plan)


def state(doc):
    return ET.tostring(doc._element.body), ET.tostring(doc.settings.element)


def reopen(doc):
    target = BytesIO()
    doc.save(target)
    target.seek(0)
    return Document(target)


class SettingsOrderTests(TestCase):
    def test_postprocess_both_templates_preserve_existing_separator_nodes(self):
        for separators in (False, True):
            with self.subTest(separators=separators):
                root = X.Element(W + "settings")
                head = X.SubElement(root, W + "savePreviewPicture")
                refs = []
                if separators:
                    ft = X.SubElement(root, W + "footnotePr")
                    refs = [X.SubElement(ft, W + "footnote", {W + "id": i}) for i in ("-1", "0")]
                rest = [X.SubElement(root, tag) for tag in (W + "rsids", M + "mathPr", W + "listSeparator")]
                postprocess_docx.update_settings(root)
                refresh, prop = root.find(W + "updateFields"), root.find(W + "footnotePr")
                self.assertEqual(list(root), [head, refresh, prop, *rest])
                self.assertEqual(refresh.get(VAL), "true")
                self.assertEqual(list(prop)[2:], refs)
                self.assertEqual([e.tag for e in prop][:2], [W + "numFmt", W + "numRestart"])
                once = X.tostring(root)
                postprocess_docx.update_settings(root)
                self.assertEqual(X.tostring(root), once)

    def test_legacy_reverse_order_repaired_without_rewriting_compat_or_unknown(self):
        root = X.Element(W + "settings")
        before = X.SubElement(root, W + "savePreviewPicture")
        compat = X.SubElement(root, W + "compat")
        X.SubElement(compat, W + "compatSetting", {W + "name": "compatibilityMode", VAL: "14"})
        other = X.SubElement(root, W + "listSeparator")
        ft = X.SubElement(root, W + "footnotePr")
        update = X.SubElement(root, W + "updateFields", {VAL: "0"})
        unknown = X.SubElement(root, EXT + "tail", {"tag": "fixed"})
        snapshot = [X.tostring(k) for k in (before, compat, other, unknown)]
        postprocess_docx.update_settings(root)
        self.assertEqual(list(root), [before, update, ft, compat, other, unknown])
        self.assertEqual(snapshot, [X.tostring(k) for k in (before, compat, other, unknown)])

    def test_unknown_barrier_and_duplicate_settings_are_not_partially_fixed(self):
        for invalid in ("barrier", "updateFields", "footnotePr", "conditional"):
            with self.subTest(invalid=invalid):
                root = X.Element(W + "settings")
                X.SubElement(root, W + "compat")
                if invalid == "barrier":
                    X.SubElement(root, EXT + "updateFields")
                elif invalid == "conditional":
                    branch = X.SubElement(X.SubElement(root, MC + "AlternateContent"), MC + "Choice")
                    X.SubElement(branch, W + "updateFields")
                else:
                    X.SubElement(root, W + invalid)
                X.SubElement(root, W + "updateFields", {VAL: "false"})
                X.SubElement(root, W + "footnotePr")
                snapshot = X.tostring(root)
                with self.assertRaisesRegex(ValueError, "settings_"):
                    postprocess_docx.update_settings(root)
                self.assertEqual(X.tostring(root), snapshot)

    def test_insert_before_later_named_namespace_properties(self):
        for tag in (M + "mathPr", "{http://schemas.openxmlformats.org/schemaLibrary/2006/main}schemaLibrary"):
            with self.subTest(qname=tag):
                root = X.Element(W + "settings")
                other = X.SubElement(root, tag)
                postprocess_docx.update_settings(root)
                self.assertIs(root[-1], other)

    def test_refresh_request_reopens_in_order_without_recomputing_folio(self):
        d = toc_fixture()
        report = toc_refresh.request_toc_refresh(d)
        self.assertEqual(report["status"], "native_update_required")
        self.assertFalse(report["field_results_recomputed"])
        self.assertFalse(report["native_page_numbers_verified"])
        doc = reopen(d)
        settings = doc.settings.element
        self.assertLess(settings.index(settings.find(W + "updateFields")), settings.index(settings.find(W + "compat")))
        self.assertEqual(doc.paragraphs[1].text, "Gamma\t26")

    def test_document_wide_opt_out_is_preserved_even_with_preexisting_bad_order(self):
        d = toc_fixture()
        d.settings.element.append(node("updateFields", val="off"))
        before = state(d)
        toc_refresh.request_toc_refresh(d, apply=False)
        self.assertEqual(state(d), before)
        result = toc_refresh.request_toc_refresh(d, request_document_update=False)
        self.assertEqual(result["status"], "native_update_required")
        self.assertFalse(result["document_wide_update_requested"])
        self.assertEqual(state(d)[1], before[1])

    def test_refresh_ambiguity_preserves_settings_and_dirty_bits(self):
        for kind in ("duplicate", "barrier"):
            with self.subTest(kind=kind):
                d = toc_fixture()
                settings = d.settings.element
                if kind == "duplicate":
                    settings.append(node("updateFields", val="false"))
                settings.append(node("updateFields", val="true"))
                before = state(d)
                report = toc_refresh.request_toc_refresh(d)
                self.assertEqual(report["status"], "unhandled_preserved")
                self.assertFalse(report["refresh_flags_written"])
                self.assertEqual(state(d), before)

    def test_navigation_request_order_and_inverse(self):
        d = toc_fixture()
        old = state(d)
        report = repair(d)
        self.assertEqual(len(report["changes"]), 1, report)
        self.assertFalse(report["native_navigation_verified"])
        settings = d.settings.element
        self.assertLess(settings.index(settings.find(W + "updateFields")), settings.index(settings.find(W + "compat")))
        self.assertTrue(toc_navigation.restore_additive_navigation(d, report)["restored"])
        self.assertEqual(state(d), old)

    def test_navigation_failure_restores_original_setting_and_position(self):
        for preexisting in (True, False):
            with self.subTest(preexisting=preexisting):
                d = toc_fixture()
                settings = d.settings.element
                if preexisting:
                    settings.insert(settings.index(settings.find(W + "compat")) + 1, node("updateFields", val="0"))
                before = state(d)
                observed = []
                def fault(item):
                    item.set(VAL, "true")
                    observed.append(settings.index(item) < settings.index(settings.find(W + "compat")))
                    raise ValueError("injected after relocation")
                with patch.object(toc_navigation, "_set_refresh_request", side_effect=fault):
                    report = repair(d)
                self.assertEqual(report["transaction_status"], "rolled_back")
                self.assertEqual(state(d), before)
                self.assertEqual(observed, [True])

    def test_explicit_odd_even_page_setting_before_grid_or_compat(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                d = Document()
                settings = d.settings.element
                grid = node("drawingGridHorizontalSpacing", val="20")
                settings.insert(settings.index(settings.find(W + "characterSpacingControl")), grid)
                if existing:
                    settings.insert(settings.index(grid) + 1, node("evenAndOddHeaders", val="0"))
                apply_format_spec.apply_page(d, {"different_odd_even": True})
                again = reopen(d)
                self.assertTrue(again.settings.odd_and_even_pages_header_footer)
                s = again.settings.element
                self.assertEqual(len(s.findall(W + "evenAndOddHeaders")), 1)
                self.assertLess(s.index(s.find(W + "evenAndOddHeaders")), s.index(s.find(grid.tag)))

    def test_static_audit_uses_original_bytes_and_reports_specific_problem(self):
        for mode, finding in (("inverted", "settings_property_order"), ("duplicate", "settings_property_duplicate")):
            with self.subTest(mode=mode), TemporaryDirectory() as temp:
                d = Document()
                s = d.settings.element
                s.insert(s.index(s.find(W + "compat")) + 1, node("updateFields", val="0"))
                if mode == "duplicate":
                    s.insert(0, node("updateFields", val="1"))
                file = Path(temp) / "check.docx"
                d.save(file)
                before = sha256(file.read_bytes()).hexdigest()
                result = ooxml_compatibility.audit_docx(file)
                self.assertEqual(sha256(file.read_bytes()).hexdigest(), before)
                self.assertIn(finding, [row["code"] for row in result["findings"]])
                self.assertFalse(result["compatible"])

    def test_repair_rejects_conditional_or_malformed_settings_before_dirty_marking(self):
        for mode in ("conditional", "unknown", "content", "attribute"):
            with self.subTest(mode=mode):
                d = toc_fixture()
                s = d.settings.element
                if mode == "conditional":
                    alt = ET.SubElement(s, MC + "AlternateContent")
                    ET.SubElement(alt, MC + "Fallback").append(node("updateFields"))
                else:
                    setting = node("updateFields", val="perhaps" if mode == "unknown" else "true")
                    if mode == "content":
                        setting.append(node("compat"))
                    if mode == "attribute":
                        setting.set("foreign", "marked")
                    s.insert(0, setting)
                old = state(d)
                report = toc_refresh.request_toc_refresh(d)
                self.assertEqual(report["status"], "unhandled_preserved")
                self.assertEqual(state(d), old)
                report = repair(d)
                self.assertFalse(report["changes"])
                self.assertEqual(state(d), old)

    def test_odd_even_preflight_does_not_edit_margins_on_ambiguous_or_unsupported_input(self):
        for mode in ("duplicate", "non_boolean", "invalid_lexical_form"):
            with self.subTest(mode=mode):
                d = Document()
                s = d.settings.element
                s.insert(0, node("evenAndOddHeaders", val="invalid" if mode == "invalid_lexical_form" else "0"))
                if mode == "duplicate":
                    s.insert(0, node("evenAndOddHeaders", val="off"))
                profile = {"different_odd_even": "false" if mode == "non_boolean" else True,
                           "margins_pt": {"top": 133}}
                before = state(d)
                with self.assertRaises(ValueError):
                    apply_format_spec.apply_page(d, profile)
                self.assertEqual(state(d), before)

    def test_existing_odd_even_is_ordered_in_all_header_writers(self):
        import document_repair
        import rebuild_tju_sections
        from section_executor import execute_section_plan
        from section_model import compile_section_plan
        for writer in ("section", "header", "rebuild"):
            with self.subTest(writer=writer), TemporaryDirectory() as temp:
                folder = Path(temp)
                d = Document()
                d.add_paragraph("Cover")
                d.add_paragraph("目 录", style="TOC Heading")
                d.add_heading("第1章 Gamma", 1)
                d.add_paragraph("Anonymous body")
                s = d.settings.element
                s.insert(s.index(s.find(W + "compat")) + 1, node("evenAndOddHeaders", val="false"))
                src = folder / "before.docx"
                dest = folder / "after.docx"
                d.save(src)
                original = sha256(src.read_bytes()).hexdigest()
                spec = {"page": {"different_odd_even": True, "page_number": {
                    "body_format": "decimal",
                    "body_start_selector": {"strategy": "section_index", "section_index": 1}}},
                    "roles": {"header": {"header_content": {
                        "right_field": "styleref_heading_1", "left_text": "Anonymous"}}}}
                if writer == "section":
                    plan = compile_section_plan(spec, src)
                    self.assertTrue(plan["valid"], plan["findings"])
                    execute_section_plan(d, plan)
                    d.save(dest)
                elif writer == "header":
                    self.assertTrue(document_repair.configure_body_headers(d, spec)["changed_sections"])
                    d.save(dest)
                else:
                    rebuild_tju_sections.rebuild(src, dest, folder / "report.json")
                self.assertEqual(original, sha256(src.read_bytes()).hexdigest())
                copy = Document(dest)
                self.assertTrue(copy.settings.odd_and_even_pages_header_footer)
                s = copy.settings.element
                self.assertLess(s.index(s.find(W + "evenAndOddHeaders")), s.index(s.find(W + "compat")))

    def test_compatibility_edition_only_repositions_present_settings(self):
        import compatibility_builder as builder
        for mode in ("absent", "misplaced", "protected"):
            with self.subTest(mode=mode), TemporaryDirectory() as temp:
                folder = Path(temp)
                src, dest = folder / "before.docx", folder / "after.docx"
                d = Document()
                d.add_paragraph("Anonymous")
                s = d.settings.element
                if mode != "absent":
                    s.insert(s.index(s.find(W + "compat")) + 1, node("updateFields", val="false"))
                if mode == "protected":
                    s.insert(0, node("documentProtection", edit="readOnly", enforcement="1"))
                d.save(src)
                original = sha256(src.read_bytes()).hexdigest()
                with patch.object(builder, "compile_profile", return_value={}), \
                        patch.object(builder, "load_profile", return_value={"profile_id": "Anonymous"}):
                    def prepare():
                        return builder.build_compatibility_edition(folder / "profile.json", dest,
                                                                   folder / "report.json", source=src)
                    if mode == "protected":
                        with self.assertRaisesRegex(ValueError, "settings_protected"):
                            prepare()
                        self.assertFalse(dest.exists())
                        self.assertEqual(original, sha256(src.read_bytes()).hexdigest())
                        continue
                    receipt = prepare()
                self.assertEqual(original, sha256(src.read_bytes()).hexdigest())
                self.assertFalse(receipt["word_finalization"]["submission_ready"])
                result = Document(dest).settings.element
                self.assertEqual(receipt["transformations"]["settings_properties_reordered"], mode == "misplaced")
                if mode == "absent":
                    self.assertEqual(ET.tostring(result), ET.tostring(s))
                else:
                    self.assertEqual(result.find(W + "updateFields").get(VAL), "false")
                    self.assertLess(result.index(result.find(W + "updateFields")), result.index(result.find(W + "compat")))
                    self.assertIsNone(result.find(W + "footnotePr"))

    def test_static_order_review_survives_comments_and_processing_instructions(self):
        with TemporaryDirectory() as temp:
            d = Document()
            s = d.settings.element
            compat = s.find(W + "compat")
            target = s.index(compat) + 1
            s.insert(target, ET.Comment("anonymous"))
            s.insert(target + 1, ET.ProcessingInstruction("note", "anonymous"))
            s.insert(target + 2, node("updateFields", val="0"))
            f = Path(temp) / "comments.docx"
            d.save(f)
            raw = f.read_bytes()
            audit = ooxml_compatibility.audit_docx(f)
            self.assertIn("settings_property_order", [i["code"] for i in audit["findings"]])
            self.assertEqual(f.read_bytes(), raw)

    def test_protected_refresh_stops_before_field_or_settings_mutation(self):
        for marker in ("writeProtection", "documentProtection"):
            with self.subTest(marker=marker):
                d = toc_fixture()
                d.settings.element.insert(0, node(marker))
                before = state(d)
                result = toc_refresh.request_toc_refresh(d)
                self.assertEqual(result["status"], "unhandled_preserved")
                self.assertIn("settings_protected", [f["code"] for f in result["findings"]])
                self.assertEqual(state(d), before)

    def test_page_parity_opt_out_or_absence_does_not_invent_a_refresh(self):
        for parity in (None, False):
            with self.subTest(parity=parity):
                d = Document()
                settings = d.settings.element
                prior = node("evenAndOddHeaders", val="off")
                settings.insert(settings.index(settings.find(W + "characterSpacingControl")), prior)
                snapshot = ET.tostring(settings)
                apply_format_spec.apply_page(d, {} if parity is None else {"different_odd_even": parity})
                if parity is None:
                    self.assertEqual(snapshot, ET.tostring(settings))
                else:
                    self.assertIsNone(settings.find(W + "evenAndOddHeaders"))
                self.assertIsNone(settings.find(W + "updateFields"))
