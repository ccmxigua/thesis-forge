"""Section bindings are saved-package observations, never native receipts."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.oxml.ns import qn
from lxml import etree as ET

from tests.test_native_toc_folio_gate import docfile, node, field
from native_toc_cache_diagnostic import compare

ROOT = Path(__file__).resolve().parents[1]
DOC = "word/document.xml"
REL = "word/_rels/document.xml.rels"
SETTINGS = "word/settings.xml"


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def mutate(source, dest, change):
    with ZipFile(BytesIO(source.read_bytes())) as z:
        raw = {name: z.read(name) for name in z.namelist()}
    change(raw)
    with ZipFile(dest, "w", ZIP_DEFLATED) as out:
        for name, content in raw.items():
            out.writestr(name, content)


def edit(raw, part, update):
    tree = ET.fromstring(raw[part])
    update(tree)
    raw[part] = ET.tostring(tree, encoding="UTF-8", xml_declaration=True, standalone=True)


def slot(report, index, kind="footer", variant="default", side="after"):
    return report[side]["section_stories"]["sections"][index - 1]["slots"][kind][variant]


def changes(report):
    return {(r["section"], r["kind"], r["variant"]): r["changes"]
            for r in report["comparison"]["section_stories"]["changed_slots"]}


def populated(dest):
    doc = Document()
    doc.add_paragraph("CONTENTS")
    doc.add_paragraph()
    for i, label in enumerate((None, "VII", "25", "26")):
        if i:
            doc.add_section(WD_SECTION_START.NEW_PAGE)
        s = doc.sections[-1]
        s.header.is_linked_to_previous = False
        s.footer.is_linked_to_previous = False
        s.header.paragraphs[0].text = "Local header " + str(i + 1)
        if label:
            field(s.footer.paragraphs[0], " PAGE ", label)
            doc.add_heading("Heading " + str(i), 1)
    doc.save(dest)


class SectionStoriesTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b = [Path(tmp.name) / x for x in ("a.docx", "b.docx")]
        populated(self.a)

    def report(self, *, expected="diagnostic_only", **options):
        old = sha(self.a), sha(self.b)
        r = compare(self.a, self.b, before_sha=old[0], after_sha=old[1],
                    section_stories=True, **options)
        self.assertEqual(r["status"], expected, r["findings"])
        self.assertEqual((sha(self.a), sha(self.b)), old)
        for key in ("native_verified", "submission_ready", "whole_refresh_verified",
                    "interactive_click_verified", "printed_folios_verified"):
            self.assertIs(r[key], False)
        return r

    def test_empty_cover_removed_and_later_parts_renumbered(self):
        # One reference disappears, all later rIds and footer filenames shift.
        def shift(raw):
            removed = []
            def body(root):
                for ref in list(root.iter(qn("w:footerReference"))):
                    if not removed:
                        removed.append(ref.get(qn("r:id")))
                        ref.getparent().remove(ref)
                for kind in ("header", "footer"):
                    for ref in root.iter(qn("w:" + kind + "Reference")):
                        ref.set(qn("r:id"), "moved" + ref.get(qn("r:id")))
            def rels(root):
                for ref in list(root):
                    if ref.get("Id") in removed:
                        root.remove(ref)
                    elif ref.get("Type").endswith(("/header", "/footer")):
                        ref.set("Id", "moved" + ref.get("Id"))
                        if ref.get("Type").endswith("/footer"):
                            old = int(ref.get("Target")[6:-4])
                            ref.set("Target", f"footer{old-1}.xml")
            def types(root):
                root.remove(next(c for c in root if c.get("PartName") == "/word/footer4.xml"))
            edit(raw, DOC, body)
            edit(raw, REL, rels)
            edit(raw, "[Content_Types].xml", types)
            for i in (2, 3, 4):
                raw[f"word/footer{i-1}.xml"] = raw.pop(f"word/footer{i}.xml")
        mutate(self.a, self.b, shift)
        r = self.report()
        self.assertFalse(r["comparison"]["section_properties_equal"])
        self.assertEqual(slot(r, 1, side="before")["text_characters"], 0)
        self.assertEqual(slot(r, 1, side="before")["binding"], "direct")
        self.assertEqual(slot(r, 1)["binding"], "absent")
        self.assertIsNone(slot(r, 1)["text_characters"])
        delta = changes(r)
        for i in (2, 3, 4):
            with self.subTest(section=i):
                self.assertEqual(set(delta[i, "footer", "default"]), {"part", "relationship_id"})
                self.assertEqual(delta[i, "header", "default"], ["relationship_id"])
                self.assertEqual(slot(r, i)["sha256"], slot(r, i, side="before")["sha256"])
        self.assertNotIn("Local header", json.dumps(r))

    def test_retargeted_relationship_without_any_sectpr_change(self):
        def swap(root):
            a, b = (next(r for r in root if r.get("Target") == f"footer{i}.xml") for i in (2, 3))
            a.set("Target", "footer3.xml")
            b.set("Target", "footer2.xml")
        mutate(self.a, self.b, lambda raw: edit(raw, REL, swap))
        r = self.report()
        self.assertTrue(r["comparison"]["section_properties_equal"])
        self.assertEqual(r["comparison"]["changed_xml_parts"], [REL])
        for i in (2, 3):
            with self.subTest(i=i):
                delta = changes(r)[i, "footer", "default"]
                self.assertIn("part", delta)
                self.assertIn("field_cache_sha256", delta)
                self.assertIn("text_sha256", delta)
                self.assertNotIn("relationship_id", delta)
                self.assertNotIn("field_instruction_sha256", delta)
        self.assertEqual(len(changes(r)), 2)

    def test_same_part_with_new_field_cache_or_instruction(self):
        for before, after, changed, unchanged in [
                (b">VII<", b">VIII<", "field_cache_sha256", "field_instruction_sha256"),
                (b" PAGE ", b" PAGE \\* ROMAN ", "field_instruction_sha256", "field_cache_sha256")]:
            with self.subTest(value=after):
                def replace(raw):
                    part = "word/footer2.xml"
                    raw[part] = raw[part].replace(before, after)
                mutate(self.a, self.b, replace)
                delta = changes(self.report())[2, "footer", "default"]
                self.assertIn(changed, delta)
                self.assertIn("sha256", delta)
                self.assertNotIn(unchanged, delta)
                self.assertNotIn("part", delta)

    def test_inheriting_empty_reference_is_different_from_using_prior_content(self):
        d = Document(self.a)
        d.sections[2].footer.is_linked_to_previous = True
        d.sections[3].footer.is_linked_to_previous = True
        d.save(self.a)
        d.sections[2].footer.is_linked_to_previous = False
        d.save(self.b)
        r = self.report()
        for i in (3, 4):
            with self.subTest(section=i):
                self.assertEqual(slot(r, i, side="before")["declared_section"], 2)
                self.assertEqual(slot(r, i, side="before")["field_count"], 1)
                self.assertEqual(slot(r, i)["declared_section"], 3)
                self.assertEqual(slot(r, i)["field_count"], 0)
                self.assertEqual(slot(r, i)["text_characters"], 0)
        self.assertEqual(slot(r, 4)["binding"], "inherited")
        self.assertEqual(slot(r, 3)["binding"], "direct")
        self.assertEqual(slot(r, 4, "header")["declared_section"], 4)

    def test_latent_first_and_even_definitions_inherit_only_by_kind_and_variant(self):
        d = Document(self.a)
        d.sections[0].first_page_header.paragraphs[0].text = "First"
        d.sections[1].even_page_footer.is_linked_to_previous = False
        d.sections[1].even_page_footer.paragraphs[0].text = "Even"
        d.save(self.a)
        d.settings.odd_and_even_pages_header_footer = True
        d.sections[2].different_first_page_header_footer = True
        d.save(self.b)
        r = self.report()
        self.assertFalse(r["before"]["section_stories"]["even_and_odd_headers"])
        self.assertTrue(r["after"]["section_stories"]["even_and_odd_headers"])
        self.assertTrue(r["comparison"]["section_stories"]["even_and_odd_headers_changed"])
        self.assertEqual(slot(r, 3, "header", "first")["declared_section"], 1)
        self.assertEqual(slot(r, 3, "header", "first")["binding"], "inherited")
        self.assertEqual(slot(r, 3, "footer", "even")["declared_section"], 2)
        self.assertEqual(slot(r, 3, "header", "even")["binding"], "absent")
        self.assertEqual(slot(r, 3, "footer", "first")["binding"], "absent")
        for i in range(1, 5):
            for k in ("header", "footer"):
                with self.subTest(section=i, kind=k):
                    self.assertEqual(slot(r, i, k, "first")["enabled"], i == 3)
                    self.assertTrue(slot(r, i, k, "even")["enabled"])
                    self.assertTrue(slot(r, i, k)["enabled"])
                    self.assertEqual(changes(r)[i, k, "even"], ["enabled"])

    def test_section_counts_must_not_be_zipped_or_misidentified(self):
        docfile(self.b)
        report = self.report()["comparison"]["section_stories"]
        self.assertEqual(report["alignment"], "section_count_changed")
        self.assertIsNone(report["changed_slots"])

    def test_optional_report_preserves_the_previous_json(self):
        docfile(self.a, page="VII", second="25")
        docfile(self.b, page="1", second="3")
        legacy = compare(self.a, self.b, before_sha=sha(self.a), after_sha=sha(self.b), title_context=True)
        observed = self.report(title_context=True)
        for key in ("before", "after", "comparison"):
            observed[key].pop("section_stories")
        self.assertEqual(legacy, observed)

    def test_conflicting_or_invalid_switches_hold(self):
        for part, key in [(SETTINGS, "evenAndOddHeaders"), (DOC, "titlePg")]:
            for values in [("0", "1"), ("bogus",)]:
                with self.subTest(key=key, values=values):
                    def bad(root):
                        parent = root if part == SETTINGS else next(root.iter(qn("w:sectPr")))
                        for val in values:
                            parent.append(node(key, val=val))
                    mutate(self.a, self.b, lambda raw: edit(raw, part, bad))
                    self.report(expected="hold")

    def test_reject_missing_external_duplicated_or_redirected_settings(self):
        for action in ("missing", "external", "duplicate", "redirected"):
            with self.subTest(action=action):
                def bad(raw):
                    def replace(root):
                        r = next(item for item in root if item.get("Type").endswith("/settings"))
                        if action == "external":
                            r.set("TargetMode", "External")
                            r.set("Target", "https://example.invalid/unused")
                        elif action == "missing":
                            root.remove(r)
                        elif action == "duplicate":
                            extra = deepcopy(r)
                            extra.set("Id", "otherSettings")
                            root.append(extra)
                        else:
                            raw["word/other-settings.xml"] = raw[SETTINGS]
                            r.set("Target", "other-settings.xml")
                    edit(raw, REL, replace)
                mutate(self.a, self.b, bad)
                r = self.report(expected="hold")
                self.assertIn("section_settings_relationship_unresolved", r["findings"])

    def test_rejected_story_relationships_do_not_supply_bindings(self):
        for action in ("wrong-kind", "external", "wrong-root", "duplicate", "indirect"):
            with self.subTest(action=action):
                def bad(raw):
                    def replace(root):
                        r = next(item for item in root if item.get("Target") == "footer2.xml")
                        if action == "external":
                            r.set("TargetMode", "External")
                            r.set("Target", "https://example.invalid/unused")
                        elif action == "wrong-kind":
                            r.set("Type", r.get("Type").replace("/footer", "/header"))
                        elif action == "wrong-root":
                            raw["word/footer2.xml"] = raw["word/header2.xml"]
                        else:
                            def ref_change(body):
                                sp = next(body.iter(qn("w:sectPr")))
                                ref = deepcopy(sp.find(qn("w:footerReference")))
                                if action == "duplicate":
                                    sp.append(ref)
                                else:
                                    holder = node("sectPrChange")
                                    holder.append(ref)
                                    sp.append(holder)
                            edit(raw, DOC, ref_change)
                    edit(raw, REL, replace)
                mutate(self.a, self.b, bad)
                self.report(expected="hold")

    def test_auxiliary_view_ignores_only_paragraph_ids_and_keeps_raw_changes(self):
        ns = "{http://schemas.microsoft.com/office/word/2010/wordml}"
        for change in ("ids", "style", "other_id", "foreign_id"):
            with self.subTest(change=change):
                def update(root):
                    p = next(root.iter(qn("w:p")))
                    p.set(ns + "paraId", "0A000001")
                    p.set(ns + "textId", "0A000002")
                    if change == "style":
                        next(p.iter(qn("w:pStyle"))).set(qn("w:val"), "Other")
                    if change == "other_id":
                        next(p.iter(qn("w:r"))).set(ns + "textId", "0A000003")
                    if change == "foreign_id":
                        p.set("{urn:other}textId", "0A000004")
                mutate(self.a, self.b, lambda raw: edit(raw, "word/footer2.xml", update))
                r = self.report()
                delta = changes(r)[2, "footer", "default"]
                self.assertIn("sha256", delta)
                self.assertIn("paragraph_ids_sha256", delta)
                self.assertIn("paragraph_id_count", delta)
                self.assertNotIn("text_sha256", delta)
                self.assertNotIn("field_cache_sha256", delta)
                self.assertEqual(slot(r, 2)["paragraph_id_count"], 2)
                self.assertEqual("markup_without_paragraph_ids_sha256" in delta, change != "ids")

    def test_story_relationship_table_can_change_without_touching_the_story_xml(self):
        def linked(raw):
            root = ET.fromstring(raw[REL])
            for rel in list(root):
                if not rel.get("Type").endswith("/styles"):
                    root.remove(rel)
            self.assertEqual(len(root), 1)
            raw["word/_rels/footer2.xml.rels"] = ET.tostring(root)
        mutate(self.a, self.b, linked)
        self.assertEqual(changes(self.report()), {(2, "footer", "default"): ["relationships_sha256"]})

    def test_incorrect_content_type_holds_even_if_xml_root_matches(self):
        def replace(root):
            part = next(item for item in root if item.get("PartName") == "/word/footer2.xml")
            part.set("ContentType", "application/xml")
        mutate(self.a, self.b, lambda raw: edit(raw, "[Content_Types].xml", replace))
        self.assertIn("section_story_content_type_unresolved", self.report(expected="hold")["findings"])

    def test_changed_source_hash_never_produces_story_comparison(self):
        self.b.write_bytes(self.a.read_bytes())
        result = compare(self.a, self.b, before_sha=sha(self.a), after_sha="0" * 64, section_stories=True)
        self.assertEqual(result["status"], "hold")
        self.assertIn("source_sha256_mismatch", result["findings"])
        self.assertNotIn("comparison", result)

    def test_ordinary_cli_reads_exact_sources_and_preserves_negative_flags(self):
        self.b.write_bytes(self.a.read_bytes())
        p = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/native_toc_cache_diagnostic.py"),
                            str(self.a), str(self.b), "--before-sha256", sha(self.a),
                            "--after-sha256", sha(self.b), "--section-stories"],
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["comparison"]["section_stories"]["alignment"], "section_ordinal_only")
        self.assertEqual(changes(r), {})
        self.assertFalse(r["native_verified"])
        self.assertFalse(r["submission_ready"])
