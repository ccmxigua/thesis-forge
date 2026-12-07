"""Anonymous native-TOC audit regressions; no editor or thesis is invoked."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import subprocess
import tempfile
import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def node(tag, **attrs):
    item = OxmlElement("w:" + tag)
    for key, val in attrs.items():
        item.set(qn("w:" + key), val)
    return item


def field(p, value, cache=None):
    def add(n):
        p.add_run()._r.append(n)
    add(node("fldChar", fldCharType="begin"))
    instr = node("instrText")
    instr.text = value
    add(instr)
    add(node("fldChar", fldCharType="separate"))
    if cache is not None:
        p.add_run(cache)
        add(node("fldChar", fldCharType="end"))


def docfile(path, page="II", title_size=18, duplicate=None, rename=False, changed_settings=False, cjk_face=None):
    d = Document()
    if duplicate == "before":
        d.add_paragraph("Index")
    title = d.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("Index")
    if cjk_face is None:
        run.bold, run.font.size = True, Pt(title_size)
    else:
        run.text = "目录"
        face = d.styles.add_style("AnonymousCjkTitle", WD_STYLE_TYPE.CHARACTER)
        face.font.name = "Liberation Serif"
        face.font.size, face.font.bold = Pt(title_size), True
        face.element.find(qn("w:rPr")).find(qn("w:rFonts")).set(qn("w:eastAsia"), cjk_face)
        run.style = face
    line = d.add_paragraph()
    field(line, ' TOC \\o "1-3" \\h ')
    line2 = d.add_paragraph()
    field(line2, " HYPERLINK \\l _TocExample ")
    line2.add_run("Sample chapter")
    field(line2, " PAGEREF _TocExample \\h ", page)
    for _ in range(2):
        line2.add_run()._r.append(node("fldChar", fldCharType="end"))
    gallery = node("sdt")
    content = node("sdtContent")
    gallery.append(content)
    title._p.addprevious(gallery)
    for p in (title, line, line2):
        content.append(p._p)
    if duplicate == "different_inside":
        extra = d.add_paragraph("Contenido")
        content.insert(0, extra._p)
    if duplicate == "after":
        d.add_paragraph("Index")
    heading = d.add_heading("Other chapter" if rename else "Sample chapter", 1)
    heading._p.insert(1, node("bookmarkStart", name="_TocExample", id="5"))
    heading._p.append(node("bookmarkEnd", id="5"))
    field(d.sections[0].footer.paragraphs[0], " PAGE ", "I")
    if changed_settings:
        d.settings.element.append(node("updateFields", val="true"))
    d.save(path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receipt(before, after, action="page_numbers_only"):
    return dict(action=action, app="wps_web", object_ref="synthetic:test",
                saved_and_reopened=True, sha_pair=[sha(before), sha(after)],
                titles=[{"text": "Index", "properties": {"font.size_pt": 18,
                         "font.bold": True, "paragraph.alignment": "center"}}],
                rows=[{"anchor": "_TocExample", "heading": "Sample chapter",
                       "before_cache": "II", "printed_page_before": "III",
                       "printed_page_after": "III", "before_ref": "fixture:before",
                       "after_ref": "fixture:after"}])


class NativeTocAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.before = Path(self.tmp.name) / "before.docx"
        self.after = Path(self.tmp.name) / "after.docx"
        docfile(self.before)

    def audit(self, evidence=None):
        from native_toc_refresh_audit import audit_pair
        return audit_pair(self.before, self.after, evidence or receipt(self.before, self.after))

    def test_page_only_binds_roman_cached_pages_without_claiming_full_release(self):
        docfile(self.after, page="III")
        report = self.audit()
        self.assertEqual(report["status"], "page_only_consistent")
        self.assertEqual(report["changed_anchors"], ["_TocExample"])
        self.assertFalse(report["entire_table_update_verified"])
        self.assertFalse(report["submission_ready"])

    def test_page_only_ignores_only_adjacent_unadorned_caret_bookmarks(self):
        cases = {
            "adjacent": "page_only_consistent",
            "same_paragraph_text_range": "caret_bookmark_unresolved",
            "cross_paragraph_range": "caret_bookmark_unresolved",
            "column_range": "caret_bookmark_unresolved",
        }
        for kind, expected in cases.items():
            with self.subTest(kind=kind):
                docfile(self.after, page="III")
                d = Document(self.after)
                new_first = d.paragraphs[0]._p
                start = node("bookmarkStart", name="_GoBack", id="87")
                end = node("bookmarkEnd", id="87")
                if kind == "column_range":
                    start.set(qn("w:colFirst"), "0")
                    start.set(qn("w:colLast"), "1")
                if kind == "same_paragraph_text_range":
                    text = next(ch for ch in new_first if ch.tag == qn("w:r"))
                    text.addprevious(start)
                    text.addnext(end)
                elif kind == "cross_paragraph_range":
                    # Open in the gallery and close in the body, in forward order.
                    gallery = d.element.body.find(qn("w:sdt"))
                    gallery.find(qn("w:sdtContent"))[0].append(start)
                    new_first.append(end)
                else:
                    new_first.append(start)
                    new_first.append(end)
                d.save(self.after)
                before_bytes = self.before.read_bytes()
                after_bytes = self.after.read_bytes()
                report = self.audit()
                actual = report["status"] if report["status"] != "review_required" else report["finding"]
                self.assertEqual(actual, expected)
                self.assertEqual(self.before.read_bytes(), before_bytes)
                self.assertEqual(self.after.read_bytes(), after_bytes)

    def test_full_refresh_detects_effective_title_reset_with_unchanged_text(self):
        docfile(self.after, page="III", title_size=10.5)
        report = self.audit(receipt(self.before, self.after, "entire_table"))
        self.assertEqual(report["status"], "review_required")
        self.assertEqual(report["finding"], "title_format_changed")
        self.assertIn("font.size_pt", report["details"])

    def test_adjacent_duplicate_on_either_side_is_review_only_and_never_deleted(self):
        for side in ("before", "after"):
            with self.subTest(side=side):
                docfile(self.after, page="III", duplicate=side)
                original = self.after.read_bytes()
                report = self.audit(receipt(self.before, self.after, "entire_table"))
                self.assertEqual(report["finding"], "adjacent_duplicate_title")
                self.assertEqual(self.after.read_bytes(), original)

    def test_new_gallery_preamble_detected_even_when_not_same_title_text(self):
        docfile(self.after, page="III", duplicate="different_inside")
        report = self.audit(receipt(self.before, self.after, "entire_table"))
        self.assertEqual(report["finding"], "toc_preamble_changed")

    def test_formal_request_routes_to_shipped_read_only_audit(self):
        from toc_refresh import request_toc_refresh
        report = request_toc_refresh(Document(self.before), apply=False)
        self.assertEqual(report["native_refresh_pair_audit"]["entrypoint"],
                         "scripts/native_toc_refresh_audit.py")
        self.assertIn("page numbers only", report["required_action"])
        self.assertFalse(report["field_results_recomputed"])

    def test_generic_full_check_does_not_grant_native_full_verification(self):
        docfile(self.after, page="III")
        report = self.audit(receipt(self.before, self.after, "entire_table"))
        self.assertEqual(report["status"], "title_preserved_only")
        self.assertFalse(report["entire_table_update_verified"])

    def test_unknown_bookmark_target_or_settings_drift_does_not_pass(self):
        docfile(self.after, page="III", rename=True)
        self.assertEqual(self.audit()["finding"], "bookmark_target_unresolved")
        docfile(self.after, page="III", changed_settings=True)
        self.assertEqual(self.audit()["finding"], "settings_changed_beyond_edit_metadata")

    def test_full_refresh_blocks_new_target_inside_table_for_both_link_encodings(self):
        for handling in ("nested_field", "hyperlink_element"):
            with self.subTest(handling=handling):
                docfile(self.after, page="III")
                d = Document(self.after)
                gallery = d.element.body.find(qn("w:sdt"))
                row = gallery.find(qn("w:sdtContent"))[-1]
                tc = d.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
                tc.text = "Sample chapter"
                tc._p.insert(0, node("bookmarkStart", name="_CellHeading", id="85"))
                tc._p.append(node("bookmarkEnd", id="85"))
                for n in row.iter(qn("w:instrText")):
                    n.text = n.text.replace("_TocExample", "_CellHeading")
                if handling == "hyperlink_element":
                    # Rebuild row with the alternate native w:hyperlink + PAGEREF layout.
                    op = d.add_paragraph()
                    hyperlink = node("hyperlink", anchor="_CellHeading")
                    hyperlink.append(op.add_run("Sample chapter")._r)
                    op._p.append(hyperlink)
                    field(op, " PAGEREF _CellHeading \\h ", "III")
                    op.add_run()._r.append(node("fldChar", fldCharType="end"))
                    row.getparent().replace(row, op._p)
                d.save(self.after)
                report = self.audit(receipt(self.before, self.after, "entire_table"))
                self.assertEqual(report["status"], "review_required")
                self.assertEqual(report["finding"], "toc_table_cell_target_added")
                self.assertEqual(report["details"], ["Sample chapter"])

    def test_cached_number_and_actual_footer_are_distinct(self):
        docfile(self.after, page="III")
        observed = receipt(self.before, self.after)
        observed["rows"][0]["printed_page_after"] = "II"
        self.assertEqual(self.audit(observed)["finding"], "native_footer_or_row_binding_mismatch")

    def test_inherited_cjk_face_is_not_inferred_from_latin_face(self):
        for path in (self.before, self.after):
            docfile(path, cjk_face="SimSun")
        observed = receipt(self.before, self.after, "entire_table")
        observed["titles"][0]["text"] = "目录"
        observed["titles"][0]["properties"]["font.cjk"] = "SimSun"
        self.assertEqual(self.audit(observed)["status"], "title_preserved_only")
        docfile(self.after, cjk_face="SimHei")
        observed["sha_pair"][1] = sha(self.after)
        report = self.audit(observed)
        self.assertEqual(report["finding"], "title_format_changed")
        self.assertEqual(report["details"], ["font.cjk"])

    def test_cli_invalid_observations_fails_closed_with_machine_readable_reason(self):
        path = Path(self.tmp.name) / "observations.json"
        path.write_text('{"unfinished":', encoding="utf-8")
        cmd = [sys.executable, str(ROOT / "scripts" / "native_toc_refresh_audit.py"),
               str(self.before), str(self.after), "--observations", str(path)]
        completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 2)
        report = json.loads(completed.stdout)
        self.assertEqual(report["finding"], "invalid_observations_file")
        self.assertFalse(report["submission_ready"])

    def test_stale_hash_and_inferred_action_is_rejected(self):
        docfile(self.after, page="III")
        evidence = receipt(self.before, self.after)
        evidence["sha_pair"][1] = "0" * 64
        self.assertEqual(self.audit(evidence)["finding"], "sha_pair_mismatch")
        self.assertEqual(self.audit(receipt(self.before, self.after, "automatic"))["finding"], "action_unverified")
