"""PDFium is optional. Test the engine independently from annotation rectangles."""
from pathlib import Path
import sys
import tempfile
import unittest

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import layout_probes as probes


class Probes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "citations.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=225, height=280)
            page.insert_text((40, 80), "[1,2]", fontname="cour", fontsize=20)
            page.insert_text((40, 170), "Body")
            page.insert_text((60, 260), "1")
            page = doc.new_page(width=225, height=280)
            page.insert_text((20, 60), "[1] First")
            page.insert_text((20, 180), "[2] Second")
            # Reverse z-order to expose the first digit's right stroke to a
            # neighbor's target. The text width of each digit is 12 points.
            for left, right, top in [(49, 64, 46), (59, 88, 166)]:
                doc[0].insert_link({"kind": fitz.LINK_GOTO, "page": 1, "to": fitz.Point(20, top),
                                    "from": fitz.Rect(left, 53, right, 90)})
            doc.save(self.pdf)
        self.probe = {"type": "citation", "physical": 1, "box": [53, 54, 63, 88], "digit": "1",
                      "target_entry": [10, 40, 165, 70], "target_physical": 2, "target_label": "[1]"}

    def test_geometry_and_target_anchor(self):
        with fitz.open(self.pdf) as doc:
            with self.assertRaisesRegex(ValueError, "target entry"):
                probes.citation(doc, None, {**self.probe, "target_entry": [10, 10, 160, 220]})
            result = probes.citation(doc, None, self.probe)
            self.assertEqual(result["reader"], "not_clicked")
            self.assertEqual(len(result["overlap_pairs"]), 1)
            self.assertEqual(len(result["points"]["center"]["geometry_candidates"]), 1)
            self.assertEqual(len(result["points"]["right_ink"]["geometry_candidates"]), 2)
            self.assertEqual(result["points"]["center"]["engine"]["status"], "not_tested")
            for wrong in ("[2]", "1", "First", "[01]", "[1"):
                with self.subTest(label=wrong), self.assertRaises(ValueError):
                    probes.citation(doc, None, dict(self.probe, target_label=wrong))

    def test_actual_pdfium_selects_a_different_entry_on_the_same_page(self):
        with fitz.open(self.pdf) as doc, probes.pdfium(self.pdf) as engine:
            if engine is None:
                self.skipTest("requires optional pypdfium2")
            result = probes.citation(doc, engine, self.probe)["points"]
            self.assertTrue(result["center"]["engine"]["same_entry"], result)
            self.assertEqual(result["right_ink"]["engine"]["physical"], 2)
            self.assertFalse(result["right_ink"]["engine"]["same_entry"], result)

    def test_gap_excludes_folio_and_requires_clearance(self):
        probe = {"physical": 1, "body": [15, 32, 210, 225], "next_block": [15, 38, 150, 70], "clearance_pt": 9}
        with fitz.open(self.pdf) as doc:
            result = probes.gap(doc, probe)
            self.assertTrue(result["trial_candidate"])
            self.assertLess(abs(result["free_pt"] - 55), 5)
            self.assertFalse(probes.gap(doc, dict(probe, clearance_pt=60))["trial_candidate"])
            with self.assertRaises(ValueError):
                probes.gap(doc, dict(probe, clearance_pt=-1))

    def test_lines_preserve_visible_breaks_and_detect_isolated_citation(self):
        with fitz.open(self.pdf) as doc:
            result = probes.line_report(doc, {"physical": 1, "box": [20, 20, 180, 200],
                                               "expected_lines": ["[1,2]", "Body"]})
            self.assertTrue(result["exact_breaks"])
            self.assertTrue(result["lines"][0]["lonely_citation_or_stop"])
            self.assertFalse(result["lines"][1]["lonely_citation_or_stop"])

    def test_three_formula_layouts_and_toc_spacing(self):
        with fitz.open() as doc:
            for name, rows in [("one_line", ["a + b (x + y)"]),
                               ("between_terms", ["a", "+ b (x + y)"]),
                               ("inside_term", ["a + b (x", "+ y)"])]:
                page = doc.new_page(width=230, height=180)
                bands = []
                for n, text in enumerate(rows):
                    y = 40 + 24 * n
                    page.insert_text((15, y), text, fontsize=12)
                    bands.append([8, y - 16, 210, y + 4])
                trial = {"physical": page.number + 1, "variant": name, "rows": bands, "box": [8, 20, 210, 72]}
                result = probes.equation_trial(doc, trial)
                self.assertEqual((result["row_count"], result["text_sizes_pt"]), (len(rows), [12]))
                self.assertEqual(len(result["vertical_gaps_pt"]), len(rows) - 1)
                if name != "one_line":
                    with self.assertRaises(ValueError):
                        probes.equation_trial(doc, dict(trial, rows=bands[::-1]))
            # A title in the body can wrap correctly and acquire extra spaces in a refreshed TOC.
            page.insert_text((15, 115), "Chapter 2   Methods", fontsize=12)
            lines = probes.line_report(doc, {"physical": 3, "box": [8, 88, 210, 140],
                                             "expected_lines": ["Chapter 2  Methods"]})
            self.assertEqual(lines["inspect_spacing"], [1])
            self.assertFalse(lines["exact_breaks"])
