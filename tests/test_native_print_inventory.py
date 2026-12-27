"""Tests use generated documents only. The optional inventory cannot supply release evidence."""
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import fitz
from docx import Document
from docx.oxml.ns import qn

from tests.test_native_toc_pdf_diagnostic import (
    FALSE_FLAGS, ROOT, audit_toc_folios, docfile, make_pdf, saved, sha,
)


class PageInventoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.before, self.after, self.copy, self.pdf = [self.folder / n for n in
            ("old.docx", "current.docx", "again.docx", "paper.pdf")]
        docfile(self.before, page="VII")
        shutil.copyfile(self.before, self.after)
        shutil.copyfile(self.after, self.copy)
        self.make()

    def make(self, **kwargs):
        make_pdf(self.pdf, sizes=(595, 842), **kwargs)

    def call(self, **changes):
        args = dict(before_sha=sha(self.before), after_sha=sha(self.after),
                    after_pdf = self.pdf, after_pdf_sha=sha(self.pdf), pdf_origin="print",
                    post_pdf_docx = self.copy, pdf_body_y_pt=(80, 730))
        args.update(changes)
        return saved.compare(self.before, self.after, **args)

    def check_hold(self, error, **changes):
        result = self.call(**changes)
        self.assertEqual(result["status"], "hold")
        self.assertIn(error, result["findings"])
        self.assertNotIn("after", result)
        self.assertNotIn(str(self.folder), json.dumps(result))
        for key in FALSE_FLAGS:
            self.assertIs(result[key], False)

    def inventory(self):
        q = self.call()
        self.assertEqual(q["status"], "diagnostic_only", q["findings"])
        info = q["after"]["pdf_observations"]
        inv = info["page_inventory"]
        for key in FALSE_FLAGS + ("same_revision_verified", ):
            self.assertIs(info[key], False)
            self.assertIs(inv[key], False)
        self.assertIsNone(q["after"]["rows"][0]["physical_page"])
        self.assertIsNone(q["after"]["rows"][0]["printed_footer"])
        return inv

    def test_letter_docx_printed_on_a4_keeps_mismatch_and_separate_raw_observations(self):
        self.make(bottom="25", token="1")
        initial = {f: sha(f) for f in self.folder.iterdir()}
        strict = audit_toc_folios(self.after, self.pdf)
        default = self.call(pdf_body_y_pt=None)
        actual = self.call()
        inv = actual["after"]["pdf_observations"].pop("page_inventory")
        self.assertEqual(actual, default)
        self.assertEqual(inv["protocol"], "pdf_page_inventory_v1")
        self.assertEqual(inv["body_y_pt"], [80, 730])
        self.assertEqual(inv["bounds_origin"], "operator_supplied")
        self.assertFalse(inv["assigns_rows_to_pages"])
        observations = actual["after"]["pdf_observations"]["rows"][0]
        self.assertIn("source_page_size_mismatch", observations["issues"])
        self.assertIsNone(observations["heading"])
        self.assertIsNone(observations["footer_candidate"])
        self.assertIsNone(observations["pdf_label_matches_footer"])
        self.assertIs(observations["pdf_label_matches_cache"], False)
        toc, target = inv["pages"]
        self.assertEqual([p["physical_page"] for p in inv["pages"]], [1, 2])
        self.assertEqual(target["size_pt"], [595, 842])
        self.assertEqual([line["band"] for line in target["target_lines"]], ["above", "body"])
        self.assertTrue(all(line["source_rows"] == [1] and not line["ink_issue"]
                            for line in target["target_lines"]))
        self.assertEqual(target["lower_band"]["candidate"], "25")
        self.assertIsNone(target["lower_band"]["issue"])
        self.assertIsNone(toc["lower_band"]["candidate"])
        self.assertEqual(toc["entry_lines"][0]["folio"], "1")
        self.assertEqual(audit_toc_folios(self.after, self.pdf), strict)
        self.assertEqual(initial, {f: sha(f) for f in self.folder.iterdir()})

    def test_hit_geometry_is_for_exact_title_and_label_glyphs(self):
        self.make(extra="partial")
        inv = self.inventory()
        row, = inv["pages"][0]["entry_lines"]
        self.assertEqual(row["source_rows"], [1])
        self.assertEqual(row["band"], "body")
        self.assertEqual(len(row["title_centers_pt"]), 9)
        self.assertEqual(len(row["folio_centers_pt"]), 3)
        self.assertIsNone(row["ink_issue"])
        self.assertEqual(len(row["hits"]), 3)
        title, = [h for h in row["hits"] if h["title_center"]]
        self.assertEqual(title["title_indices"], list(range(1, 10)))
        self.assertEqual(title["folio_indices"], [1, 2, 3])
        number = [h for h in row["hits"] if not h["title_indices"]]
        self.assertEqual({h["target_page"] for h in number}, {2})
        self.assertEqual(sorted(len(h["folio_indices"]) for h in number)[-1], 3)
        self.assertLess(min(len(h["folio_indices"]) for h in number), 3)

    def test_ambiguous_or_unobservable_extra_text_never_becomes_an_observed_folio(self):
        for option in ("other-footer", "mixed-footer", "hidden", "white"):
            with self.subTest(option=option):
                self.make(extra=option)
                record = self.inventory()["pages"][1]["lower_band"]
                self.assertIsNone(record["candidate"])
                self.assertTrue(record["issue"])
        for bottom in (None, "IXX", "vI", "1-9", "003."):
            with self.subTest(bottom=bottom):
                self.make(bottom=bottom)
                self.assertIsNone(self.inventory()["pages"][1]["lower_band"]["candidate"])

    def test_same_title_header_duplicates_and_repeated_toc_entries_are_all_retained(self):
        self.make(extra="repeated-heading")
        target = self.inventory()["pages"][1]
        self.assertEqual([line["band"] for line in target["target_lines"]], ["above", "body", "body"])
        self.make(extra="mismatched-duplicate")
        toc = self.inventory()["pages"][0]
        self.assertEqual([line["folio"] for line in toc["entry_lines"]], ["VII", "389"])
        self.make(heading="Unrelated private heading")
        inv = self.inventory()
        self.assertEqual(inv["pages"][1]["target_lines"], [])
        self.assertNotIn("Unrelated", json.dumps(inv))
        self.assertEqual(inv["pages"][1]["lower_band"]["candidate"], "VII")

    def test_annotation_conflicts_stay_separate_and_no_uri_or_arbitrary_text_is_emitted(self):
        for option in ("overlap-uri", "conflict", "boundary-uri"):
            with self.subTest(option=option):
                self.make(extra=option)
                inv = self.inventory()
                hits = inv["pages"][0]["entry_lines"][0]["hits"]
                if option == "conflict":
                    self.assertEqual({h["target_page"] for h in hits}, {1, 2})
                else:
                    self.assertIn("other", {h["kind"] for h in hits})
                for forbidden in ("example.invalid", "unrelated", str(self.folder), "paper.pdf", "Afterword"):
                    self.assertNotIn(forbidden, json.dumps(inv))

    def test_missing_or_nonindependent_post_print_copy_and_unlabeled_origin_hold(self):
        for changed in ({"post_pdf_docx": None}, {"pdf_origin": None}, {"pdf_origin": "unspecified"}):
            with self.subTest(changes=changed):
                self.check_hold("pdf_inventory_requires_origin_and_copy", **changed)
        self.check_hold("post_pdf_copy_unresolved", post_pdf_docx=self.after)
        self.copy.write_bytes(b"changed")
        self.check_hold("post_pdf_copy_sha256_mismatch")
        self.check_hold("after_pdf_sha256_mismatch", after_pdf_sha="a"*64)
        self.check_hold("after_pdf_pair_required", after_pdf=None, after_pdf_sha=None,
                        post_pdf_docx = None, pdf_origin=None)

    def test_invalid_measured_bounds_and_intersections_do_not_silently_assign_a_region(self):
        for coords in ((0, 730), (-1, 720), (80, 842), (80, 900), (100, 90), (120, 120),
                       (True, 720), (80, False), (80.0, math.inf), (math.nan, 730), ("80", 730),
                       (80, ), (80, 730, 731), (), [], "80 730", {}):
            with self.subTest(coords=coords):
                self.check_hold("pdf_inventory_bounds_unresolved", pdf_body_y_pt=coords)
        info = self.call(pdf_body_y_pt=[135, 805])["after"]["pdf_observations"]["page_inventory"]
        self.assertEqual(info["pages"][1]["target_lines"][1]["band"], "straddles")
        self.assertIsNone(info["pages"][1]["lower_band"]["candidate"])
        self.assertEqual(info["pages"][1]["lower_band"]["issue"], "boundary_overlap")

    def test_hidden_toc_and_mobile_pdf_transform_are_never_verified(self):
        self.make(render=3)
        entry = self.inventory()["pages"][0]["entry_lines"][0]
        self.assertTrue(entry["ink_issue"])
        for option in ("encrypted", "cropped", "rotated"):
            with self.subTest(option=option):
                self.make(extra=option)
                self.check_hold("after_pdf_unresolved")

    def test_cli_is_opt_in_and_legacy_result_is_exact(self):
        base = [sys.executable, str(ROOT / "scripts" / "native_toc_cache_diagnostic.py"),
                str(self.before), str(self.after), "--before-sha256", sha(self.before),
                "--after-sha256", sha(self.after), "--after-pdf", str(self.pdf),
                "--after-pdf-sha256", sha(self.pdf), "--post-pdf-docx", str(self.copy),
                "--pdf-origin", "print"]
        for args, kwargs, code in (([], {"pdf_body_y_pt": None}, 0),
                                    (["--pdf-body-y-pt", "80", "730"], {}, 0),
                                    (["--pdf-body-y-pt", "nan", "729"], {"pdf_body_y_pt": (math.nan, 729)}, 2)):
            with self.subTest(args=args):
                cp = subprocess.run(base + args, cwd=self.folder, capture_output=True, timeout=60)
                self.assertEqual(cp.returncode, code, cp.stderr[-300:])
                self.assertEqual(json.loads(cp.stdout), self.call(**kwargs))

    def test_before_file_cannot_double_as_an_independent_post_print_download(self):
        for duplicate in (self.before, self.after):
            with self.subTest(name=duplicate.name):
                self.check_hold("post_pdf_copy_unresolved", post_pdf_docx=duplicate)
        alias = self.folder / "old-again.docx"
        alias.hardlink_to(self.before)
        self.check_hold("post_pdf_copy_unresolved", post_pdf_docx=alias)
        # Existing defaults never imply an independent inventory was requested.
        self.assertEqual(self.call(pdf_body_y_pt=None, post_pdf_docx=self.before)["status"], "diagnostic_only")

    def test_changing_measured_bands_keeps_all_literal_matches(self):
        self.make(extra="repeated-heading", bottom="vii")
        before = self.inventory()
        changed = self.call(pdf_body_y_pt=(175, 737))["after"]["pdf_observations"]["page_inventory"]
        for item in (before, changed):
            self.assertFalse(item["assigns_rows_to_pages"])
            self.assertEqual(item["pages"][1]["lower_band"]["candidate"], "vii")
        self.assertEqual([t["band"] for t in changed["pages"][1]["target_lines"]], ["above", "above", "body"])
        self.assertEqual([t["band"] for t in before["pages"][1]["target_lines"]], ["above", "body", "body"])

    def test_unrelated_docx_without_saved_toc_is_unresolved(self):
        Document().save(self.after)
        shutil.copyfile(self.after, self.copy)
        self.check_hold("pdf_inventory_requires_saved_toc")

    def test_cover_ink_occlusion_and_side_by_side_folio_digits_are_not_inferred(self):
        for case in ("extra-text", "overlay", "image-overlay", "split", "unclear-heading"):
            with self.subTest(case=case):
                self.make(bottom=None if case == "split" else "VII")
                with fitz.open(self.pdf) as src:
                    page = src[1]
                    if case == "extra-text":
                        page.insert_text((122, 800), "33")
                    elif case == "overlay":
                        page.draw_rect(fitz.Rect(298, 793, 320, 813), color=None, fill=(1, 1, 1))
                    elif case == "split":
                        page.insert_text((300, 808), "V")
                        page.insert_text((326, 808), "II")
                    elif case == "unclear-heading":
                        page.draw_rect(fitz.Rect(72, 126, 139, 148), color=None, fill=(1, 1, 1))
                    else:
                        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 30, 30), False)
                        pix.clear_with(255)
                        page.insert_image(fitz.Rect(298, 793, 320, 813), pixmap=pix)
                    image = src.tobytes()
                self.pdf.write_bytes(image)
                target = self.inventory()["pages"][1]
                if case == "unclear-heading":
                    self.assertTrue(target["target_lines"][1]["ink_issue"])
                else:
                    self.assertIsNone(target["lower_band"]["candidate"])

    def test_long_non_numeric_footer_and_ambiguous_uri_never_emit_unrelated_text(self):
        self.make(bottom="private-reference", extra="overlap-uri")
        inv = self.inventory()
        self.assertNotIn("private-reference", json.dumps(inv))
        self.assertNotIn("unrelated-uri", json.dumps(inv))
        self.assertIsNone(inv["pages"][1]["lower_band"]["candidate"])

    def test_printed_heading_targets_and_saved_titles_can_diverge(self):
        doc = Document(self.after)
        labels = [n for n in doc._element.body.iter(qn("w:t")) if n.text == "Afterword"]
        self.assertGreaterEqual(len(labels), 2)
        labels[-1].text = "Another Heading"
        doc.save(self.after)
        shutil.copyfile(self.after, self.copy)
        self.make(heading="Another Heading")
        result = self.call()
        self.assertEqual(result["status"], "diagnostic_only", result["findings"])
        observation = result["after"]["pdf_observations"]
        self.assertIn("saved_title_target_mismatch", observation["rows"][0]["issues"])
        inventory = observation["page_inventory"]
        self.assertEqual(inventory["pages"][0]["entry_lines"][0]["source_rows"], [1])
        self.assertEqual(len(inventory["pages"][1]["target_lines"]), 2)
        self.assertFalse(inventory["assigns_rows_to_pages"])
        self.assertNotIn("Another Heading", json.dumps(inventory))

    def test_inventory_missing_paths_are_redacted(self):
        self.check_hold("post_pdf_copy_unresolved", post_pdf_docx=self.folder / "missing.docx")
        self.check_hold("after_pdf_unresolved", after_pdf=self.folder / "missing.pdf")

    def test_different_render_sizes_require_independent_bounds_for_every_page(self):
        self.make()
        with fitz.open(self.pdf) as pages:
            pages.new_page(width=400, height=560)
            updated = pages.tobytes()
        self.pdf.write_bytes(updated)
        self.check_hold("pdf_inventory_bounds_unresolved")
        view = self.call(pdf_body_y_pt=(65, 499))["after"]["pdf_observations"]["page_inventory"]
        self.assertEqual(view["pages"][-1]["physical_page"], 3)
        self.assertEqual(view["pages"][-1]["size_pt"], [400, 560])
        self.assertIsNone(view["pages"][-1]["lower_band"]["candidate"])
        self.assertEqual(view["pages"][-1]["target_lines"], [])
