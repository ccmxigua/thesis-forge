"""Anonymous, local PDFs. Positive geometry is never editor or release evidence."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256

import fitz
from docx import Document
from docx.oxml.ns import qn
from tests.test_native_toc_folio_gate import docfile, pdffile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import native_toc_cache_diagnostic as saved
from native_toc_folio_gate import audit_toc_folios

FALSE_FLAGS = ("native_verified", "submission_ready", "interactive_click_verified",
               "printed_folios_verified", "whole_refresh_verified")


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def make_pdf(path, *, token="VII", bottom="VII", dot_leader=True, title_gap=12, point=(72, 135),
             sizes=(612, 792), extra=None, heading="Afterword", render=0, annotated=True,
             entry="Afterword"):
    """Single row plus title, repeated running head, unrelated control and numeric annotation."""
    with fitz.open() as d:
        p = d.new_page(width=sizes[0], height=sizes[1])
        p.insert_text((72, 105), "CONTENTS")
        y = 105 + title_gap
        line = entry + ("." * 75 if dot_leader else "    ") + token
        if extra == "no-separator":
            line = entry + token
        p.insert_text((72, y), line, render_mode=render)
        if extra == "leader-overlap":
            x = p.search_for(token)[0].x0
            p.insert_text((x-1, y), ".", overlay=False)
        p.insert_text((72, 288), "unrelated-body-string")
        if extra == "duplicate":
            p.insert_text((72, 216), line)
        if extra == "mismatched-duplicate":
            p.insert_text((72, 216), entry + " .... 389")
        if extra == "repeated-title":
            p.insert_text((72, 316), "CONTENTS")
        page = d.new_page(width=sizes[0], height=sizes[1])
        page.insert_text((72, 40), heading)
        page.insert_text((72, 140), heading)
        if extra == "repeated-heading":
            page.insert_text((72, 222), heading)
        if extra == "other-footer":
            page.insert_text((442, sizes[1]-34), "XVI")
        if extra == "mixed-footer":
            page.insert_text((442, sizes[1]-34), "unrelated-footer-string")
        if bottom is not None:
            page.insert_text((300, sizes[1]-34), bottom, render_mode=3 if extra == "hidden" else 0,
                             color=(1, 1, 1) if extra == "white" else (0, 0, 0))
        p = d[0]
        box = p.search_for(token)[0]
        broad = fitz.Rect(70, y-11, box.x1+1, y+3)
        if annotated:
            for rect in [broad, box]:
                p.insert_link({"kind": fitz.LINK_GOTO, "from": rect, "page": 1, "to": fitz.Point(*point)})
            if extra == "conflict":
                p.insert_link({"kind": fitz.LINK_GOTO, "from": box, "page": 0, "to": fitz.Point(72, 105)})
            if extra in {"partial", "midpoint-miss"}:
                fraction = 1/2 if extra == "partial" else 1/4
                part = fitz.Rect(box.x0, box.y0, box.x0 + box.width * fraction, box.y1)
                p.insert_link({"kind": fitz.LINK_GOTO, "from": part, "page": 1, "to": fitz.Point(*point)})
            other = box if extra == "overlap-uri" else fitz.Rect(72, 263, 180, 289)
            if extra == "boundary-uri":
                other = fitz.Rect(box.x0 - 1, box.y0, box.x0 + 0.5, box.y1)
            p.insert_link({"kind": fitz.LINK_URI, "from": other,
                           "uri": "https://example.invalid/unrelated-uri-string"})
        if extra == "rotated":
            p.set_rotation(90)
        if extra == "cropped":
            p.set_cropbox(fitz.Rect(10, 10, sizes[0]-5, sizes[1]-5))
        d.save(path, encryption=fitz.PDF_ENCRYPT_AES_256 if extra == "encrypted" else fitz.PDF_ENCRYPT_NONE,
               owner_pw="synthetic", user_pw="local" if extra == "encrypted" else "")


class PdfObservationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.a, self.b, self.c, self.pdf = [self.folder / n for n in
                                            ("original.docx", "current.docx", "second.docx", "test.pdf")]
        docfile(self.a, page="VII")
        shutil.copyfile(self.a, self.b)
        shutil.copyfile(self.a, self.c)

    def call(self, **extra):
        return saved.compare(self.a, self.b, before_sha=sha(self.a), after_sha=sha(self.b), **extra)

    def observations(self, **extra):
        q = self.call(after_pdf=self.pdf, after_pdf_sha=sha(self.pdf), **extra)
        self.assertEqual(q["status"], "diagnostic_only", q["findings"])
        info = q["after"]["pdf_observations"]
        self.assertEqual(info["protocol"], "saved_toc_pdf_observations_v1")
        self.assertEqual(info["docx_sha256"], sha(self.b))
        self.assertEqual(info["pdf_sha256"], sha(self.pdf))
        self.assertFalse(info["same_revision_verified"])
        for name in FALSE_FLAGS:
            self.assertIs(info[name], False)
            self.assertIs(q[name], False)
        self.assertIsNone(q["after"]["rows"][0]["physical_page"])
        self.assertIsNone(q["after"]["rows"][0]["printed_footer"])
        return info

    def assert_hold(self, issue, **kwargs):
        result = self.call(**kwargs)
        self.assertEqual(result["status"], "hold")
        self.assertIn(issue, result["findings"])
        self.assertNotIn("pdf_observations", result.get("after", {}))
        for name in FALSE_FLAGS:
            self.assertIs(result[name], False)
        self.assertNotIn(str(self.folder), json.dumps(result))

    def test_merged_title_and_dot_leader_word_are_measured_without_weakening_gate(self):
        make_pdf(self.pdf)
        items = {f: sha(f) for f in self.folder.iterdir()}
        strict = audit_toc_folios(self.b, self.pdf)
        default = self.call()
        q = self.call(after_pdf=self.pdf, after_pdf_sha=sha(self.pdf), pdf_origin="export", post_pdf_docx=self.c)
        info = q["after"].pop("pdf_observations")
        self.assertEqual(q, default)
        self.assertEqual(info["origin"], "export")
        self.assertEqual(info["post_pdf_copy_sha256"], sha(self.b))
        self.assertEqual(info["page_count"], 2)
        self.assertEqual(info["pages"][0]["internal_goto_count"], 2)
        self.assertEqual(info["pages"][0]["other_link_count"], 1)
        self.assertEqual(info["directory_titles"], [
            {"source_index": 1, "exact_lines": 1, "isolated_blocks": 0, "shared_block_lines": 1}])
        r = info["rows"][0]
        self.assertEqual(r["candidate_count"], 1)
        row = r["row"]
        self.assertEqual(row["page"], 1)
        self.assertEqual(row["label"], "VII")
        self.assertIsNone(row["label_ink_issue"])
        self.assertFalse(row["label_is_one_word"])
        self.assertEqual(len(row["glyph_centers_pt"]), 3)
        self.assertEqual(len(row["annotations"]), 2)
        number = next(a for a in row["annotations"] if not a["hits_first_title_glyph"])
        self.assertEqual(number["glyph_indices"], [1, 2, 3])
        self.assertTrue(number["hits_label_center"])
        self.assertFalse(number["hits_word_center"])
        self.assertTrue(number["points_inside_heading"])
        self.assertEqual(number["target_page"], 2)
        self.assertEqual(r["heading_candidate_count"], 1)
        self.assertEqual(r["heading"]["page"], 2)
        self.assertEqual(r["footer_candidate"], "VII")
        self.assertTrue(r["pdf_label_matches_cache"])
        self.assertTrue(r["pdf_label_matches_footer"])
        self.assertTrue(r["cache_matches_footer"])
        self.assertNotIn("label_word_midpoint_outside_link", r["issues"])
        self.assertEqual(r["geometry_notices"], ["merged_word_midpoint_not_label_midpoint"])
        self.assertEqual(audit_toc_folios(self.b, self.pdf), strict)
        self.assertEqual(items, {f: sha(f) for f in self.folder.iterdir()})

    def test_merged_word_midpoint_notice_is_propagated_to_boundary_report(self):
        make_pdf(self.pdf)
        q = self.call(after_pdf=self.pdf, after_pdf_sha=sha(self.pdf),
                      pdf_origin="export", post_pdf_docx=self.c, target_boundaries=True)
        self.assertEqual(q["status"], "diagnostic_only", q["findings"])
        b = q["after"]["target_boundaries"]["rows"][0]
        self.assertEqual(b["geometry_notices"], ["merged_word_midpoint_not_label_midpoint"])
        self.assertNotIn("label_word_midpoint_outside_link", b["issues"])
        self.assertEqual(b["physical_page"], 2)
        self.assertEqual(b["printed_footer"], "VII")
        for name in FALSE_FLAGS:
            self.assertFalse(q[name])

    def test_actual_number_word_midpoint_and_partial_glyph_miss_remain_issues(self):
        docfile(self.b, page="625")
        make_pdf(self.pdf, token="625", bottom="625", dot_leader=False, extra="midpoint-miss")
        r = self.observations()["rows"][0]
        self.assertTrue(r["row"]["label_is_one_word"])
        self.assertIn("label_word_midpoint_outside_link", r["issues"])
        self.assertIn("partial_label_glyph_coverage", r["issues"])
        self.assertIn("label_center_outside_link", r["issues"])
        self.assertEqual(r["geometry_notices"], [])

    def test_isolated_title_separate_number_word_and_no_path_or_uri_leakage(self):
        make_pdf(self.pdf, dot_leader=False, title_gap=49)
        info = self.observations(title_context=True)
        self.assertEqual(info["directory_titles"][0]["isolated_blocks"], 1)
        self.assertEqual(info["directory_titles"][0]["shared_block_lines"], 0)
        self.assertTrue(info["rows"][0]["row"]["label_is_one_word"])
        self.assertTrue(all(a["hits_word_center"] for a in info["rows"][0]["row"]["annotations"]))
        self.assertEqual(info["origin"], "unspecified")
        self.assertIsNone(info["post_pdf_copy_sha256"])
        for value in ("unrelated", "example.invalid", str(self.folder), "current.docx", "test.pdf"):
            self.assertNotIn(value, json.dumps(info))

    def test_pdf_versus_docx_versus_footer_are_three_independent_values(self):
        for labels, checks in [(("VII", "1", "VII"), (False, False, True)),
                               (("1", "1", "VII"), (True, False, False)),
                               (("25", "VII", "VII"), (False, True, False)),
                               (("vii", "VII", "vii"), (False, False, True))]:
            with self.subTest(values=labels):
                docfile(self.b, page=labels[0])
                make_pdf(self.pdf, token=labels[1], bottom=labels[2])
                row = self.observations()["rows"][0]
                self.assertEqual((row["pdf_label_matches_cache"], row["pdf_label_matches_footer"],
                                  row["cache_matches_footer"]), checks)

    def test_wrong_paper_records_positions_without_assigning_body_or_footer(self):
        make_pdf(self.pdf, sizes=(595, 842), annotated=False)
        info = self.observations(pdf_origin="print")
        self.assertEqual(info["pages"][0]["size_pt"], [595, 842])
        self.assertEqual(info["pages"][0]["matching_sections"], [])
        row = info["rows"][0]
        self.assertIsNone(row["heading"])
        self.assertIsNone(row["footer_candidate"])
        self.assertFalse(row["row"]["geometry_matches_source_section"])
        self.assertEqual(row["row"]["annotations"], [])
        self.assertIn("source_page_size_mismatch", row["issues"])
        self.assertIn("no_label_goto", row["issues"])

    def test_unique_line_never_inferred_from_matching_label_or_proximity(self):
        for extra in ("duplicate", "mismatched-duplicate"):
            with self.subTest(case=extra):
                make_pdf(self.pdf, extra=extra)
                r = self.observations()["rows"][0]
                self.assertEqual(r["candidate_count"], 2)
                self.assertIsNone(r["row"])
                self.assertIsNone(r["pdf_label_matches_cache"])
        make_pdf(self.pdf, entry="After word")
        self.assertEqual(self.observations()["rows"][0]["candidate_count"], 0)
        make_pdf(self.pdf, extra="repeated-title")
        self.assertEqual(self.observations()["directory_titles"][0]["exact_lines"], 2)

    def test_no_footer_inferred_when_heading_is_absent_or_ambiguous(self):
        for kwargs in ({"extra": "repeated-heading"}, {"heading": "Different"}, {"heading": "After word"}):
            with self.subTest(case=kwargs):
                make_pdf(self.pdf, **kwargs)
                row = self.observations()["rows"][0]
                self.assertIsNone(row["heading"])
                self.assertIsNone(row["footer_candidate"])
                self.assertIsNone(row["pdf_label_matches_footer"])
                self.assertTrue(all(a["points_inside_heading"] is None for a in row["row"]["annotations"]))

    def test_unusable_footer_does_not_turn_into_an_inferred_value(self):
        for args in ({"bottom": None}, {"extra": "other-footer"}, {"extra": "mixed-footer"},
                     {"extra": "hidden"}, {"extra": "white"}, {"bottom": "NotAPage"}):
            with self.subTest(**args):
                make_pdf(self.pdf, **args)
                row = self.observations()["rows"][0]
                self.assertIsNone(row["footer_candidate"])
                self.assertIsNone(row["cache_matches_footer"])
                self.assertIsNone(row["pdf_label_matches_footer"])
                self.assertNotIn("unrelated-footer-string", json.dumps(row))

    def test_unpainted_row_exposes_extraction_but_suppresses_comparisons(self):
        make_pdf(self.pdf, render=3)
        row = self.observations()["rows"][0]
        self.assertEqual(row["row"]["label"], "VII")
        self.assertIsNotNone(row["row"]["label_ink_issue"])
        self.assertIsNone(row["pdf_label_matches_cache"])
        self.assertIsNone(row["pdf_label_matches_footer"])

    def test_covering_links_disagree_or_overlap_noninternal_action(self):
        for case, issue in [("conflict", "label_link_destinations_conflict"),
                            ("overlap-uri", "label_non_goto_overlap")]:
            with self.subTest(case=case):
                make_pdf(self.pdf, extra=case)
                row = self.observations()["rows"][0]
                self.assertIn(issue, row["issues"])
                self.assertEqual(len(row["row"]["annotations"]), 3)
                self.assertNotIn("example.invalid", json.dumps(row))
        make_pdf(self.pdf, point=(72, 300))
        row = self.observations()["rows"][0]
        self.assertTrue(all(a["points_inside_heading"] is False for a in row["row"]["annotations"]))
        self.assertIn("label_destination_outside_heading", row["issues"])

    def test_partial_glyph_coverage_does_not_become_a_whole_label_hit(self):
        make_pdf(self.pdf, extra="partial")
        row = self.observations()["rows"][0]
        part = [a for a in row["row"]["annotations"] if len(a["glyph_indices"]) < 3]
        self.assertEqual(len(part), 1)
        self.assertEqual(part[0]["glyph_indices"], [1])
        self.assertIn("partial_label_glyph_coverage", row["issues"])

    def test_multiple_rows_and_sections_stay_separate(self):
        docfile(self.b, page="VII", second="25")
        pdffile(self.pdf, displayed="VII", footer="25", second="25")
        info = self.observations()
        self.assertEqual([(r["anchor"], r["row"]["label"], r["heading"]["page"]) for r in info["rows"]],
                         [("a", "VII", 7), ("b", "25", 8)])
        self.assertEqual(info["pages"][0]["matching_sections"], [1, 2])

    def test_no_toc_never_promotes_a_standalone_number(self):
        d = Document()
        d.add_paragraph("CONTENTS")
        d.save(self.b)
        make_pdf(self.pdf)
        q = self.call(after_pdf=self.pdf, after_pdf_sha=sha(self.pdf))
        self.assertEqual(q["after"]["pdf_observations"]["rows"], [])
        self.assertEqual(q["after"]["pdf_observations"]["pages"][0]["internal_goto_count"], 2)

    def test_pair_and_provenance_arguments_are_not_silently_ignored(self):
        make_pdf(self.pdf)
        for args in ({"after_pdf": self.pdf}, {"after_pdf_sha": sha(self.pdf)},
                     {"pdf_origin": "print"}, {"post_pdf_docx": self.c}):
            with self.subTest(args=args):
                self.assert_hold("after_pdf_pair_required", **args)
        self.assert_hold("after_pdf_sha256_mismatch", after_pdf=self.pdf, after_pdf_sha="f"*64)
        self.assert_hold("after_pdf_origin_unresolved", after_pdf=self.pdf, after_pdf_sha=sha(self.pdf),
                         pdf_origin="native_verified")
        self.assert_hold("after_pdf_unresolved", after_pdf=self.folder/"missing.pdf", after_pdf_sha="f"*64)
        other = self.folder/"link.pdf"
        other.symlink_to(self.pdf)
        self.assert_hold("after_pdf_unresolved", after_pdf=other, after_pdf_sha=sha(self.pdf))

    def test_optional_download_after_export_must_be_distinct_and_byte_identical(self):
        make_pdf(self.pdf)
        alias = self.folder/"other.docx"
        os.link(self.b, alias)
        for source in (self.b, alias, self.folder/"missing.docx"):
            with self.subTest(source=source):
                self.assert_hold("post_pdf_copy_unresolved", after_pdf=self.pdf,
                                 after_pdf_sha=sha(self.pdf), post_pdf_docx=source)
        docfile(self.c, page="XIX")
        self.assert_hold("post_pdf_copy_sha256_mismatch", after_pdf=self.pdf,
                         after_pdf_sha=sha(self.pdf), post_pdf_docx=self.c)

    def test_unreadable_pdf_encryption_and_unknown_geometry_hold(self):
        for extra in ("encrypted", "rotated", "cropped", "junk", "truncated"):
            with self.subTest(extra=extra):
                make_pdf(self.pdf, extra=extra)
                if extra == "junk":
                    self.pdf.write_bytes(b"this is not a PDF")
                if extra == "truncated":
                    self.pdf.write_bytes(self.pdf.read_bytes()[:-128])
                self.assert_hold("after_pdf_unresolved", after_pdf=self.pdf, after_pdf_sha=sha(self.pdf))

    def test_overlapping_leader_trace_is_disclosed_and_never_promoted(self):
        make_pdf(self.pdf, token="26", bottom="26", extra="leader-overlap")
        row = self.observations()["rows"][0]
        self.assertEqual(row["row"]["label_ink_issue"], "toc_pdf_ink_character_unresolved")
        self.assertEqual(row["row"]["label_trace"], {
            "nonblank_characters": 3, "equals_label": False, "extra_leader_prefix": True})
        self.assertIsNone(row["pdf_label_matches_cache"])
        self.assertIsNone(row["pdf_label_matches_footer"])
        self.assertIn("label_ink_unresolved", row["issues"])
        self.assertIn("label_trace_includes_leader", row["issues"])

    def test_discrepancies_are_explicit_and_never_repaired(self):
        make_pdf(self.pdf, token="1", bottom="IX")
        row = self.observations()["rows"][0]
        self.assertTrue({"pdf_label_cache_mismatch", "cache_footer_mismatch",
                         "pdf_label_footer_mismatch"}.issubset(row["issues"]))
        self.assertEqual(row["row"]["label_trace"], {
            "nonblank_characters": 1, "equals_label": True, "extra_leader_prefix": False})

    def test_label_boundary_hit_without_glyph_center_is_not_ignored(self):
        make_pdf(self.pdf, extra="boundary-uri")
        r = self.observations()["rows"][0]
        item = next(a for a in r["row"]["annotations"] if a["kind"] == "other")
        self.assertEqual(item["glyph_indices"], [])
        self.assertTrue(item["intersects_label"])
        self.assertIn("label_non_goto_overlap", r["issues"])
        self.assertNotIn("unrelated-uri-string", json.dumps(r))

    def test_missing_row_is_not_a_heading_footer_attribution(self):
        make_pdf(self.pdf, entry="Unrelated")
        r = self.observations()["rows"][0]
        self.assertEqual(r["candidate_count"], 0)
        self.assertEqual(r["heading_candidate_count"], 1)
        self.assertIsNone(r["heading"])
        self.assertIsNone(r["footer_candidate"])
        self.assertIsNone(r["cache_matches_footer"])
        self.assertIn("row_candidate_unresolved", r["issues"])

    def test_identical_saved_entry_titles_are_not_paired_using_row_order(self):
        docfile(self.b, page="VII", second="25")
        d = Document(self.b)
        for t in d.element.body.iter(qn("w:t")):
            if t.text == "Other chapter":
                t.text = "Afterword"
        d.save(self.b)
        make_pdf(self.pdf)
        rows = self.observations()["rows"]
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertIsNone(r["row"])
            self.assertIsNone(r["heading"])
            self.assertIsNone(r["footer_candidate"])
            self.assertIn("saved_title_or_target_not_unique", r["issues"])

    def test_raw_pdf_may_have_a_title_like_line_outside_the_document_body(self):
        make_pdf(self.pdf, title_gap=625)
        r = self.observations()["rows"][0]
        self.assertFalse(r["row"]["inside_declared_body"])
        self.assertIn("row_outside_declared_body", r["issues"])
        self.assertIsNone(r["heading"])
        self.assertIsNone(r["pdf_label_matches_footer"])
        self.assertIsNone(r["footer_candidate"])

    def test_token_cannot_be_taken_from_a_heading_with_digits_and_no_separator(self):
        make_pdf(self.pdf, entry="Afterword", token="12", dot_leader=False, extra="no-separator")
        r = self.observations()["rows"][0]
        self.assertEqual(r["candidate_count"], 0)
        self.assertIsNone(r["row"])

    def test_command_line_reports_only_bound_observations_and_failure_exit(self):
        make_pdf(self.pdf)
        argv = [sys.executable, "-B", str(ROOT/"scripts/native_toc_cache_diagnostic.py"),
                str(self.a), str(self.b), "--before-sha256", sha(self.a), "--after-sha256", sha(self.b),
                "--title-context", "--after-pdf", str(self.pdf), "--pdf-origin", "export",
                "--post-pdf-docx", str(self.c), "--after-pdf-sha256"]
        for supplied, code in [(sha(self.pdf), 0), ("0"*64, 2)]:
            run = subprocess.run([*argv, supplied], capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, code, run.stderr)
            data = json.loads(run.stdout)
            self.assertFalse(data["native_verified"])
            self.assertEqual("pdf_observations" in data.get("after", {}), code == 0)
            self.assertEqual(data["status"], "hold" if code else "diagnostic_only")
