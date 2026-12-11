#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def make_docx(path: Path, size: float, alignment=WD_ALIGN_PARAGRAPH.CENTER) -> None:
    doc = Document()
    style = doc.styles["Heading 1"]
    style.font.size = Pt(size)
    style.font.bold = True
    style.paragraph_format.alignment = alignment
    paragraph = doc.add_paragraph("第一章 绪论")
    paragraph.style = style
    doc.save(path)


def write_inputs(root: Path, *, official_size: float = 15, generated_size: float = 15,
                 required_size: float = 15) -> tuple[Path, Path, Path, Path, Path]:
    official = root / "official.docx"
    generated = root / "generated.docx"
    spec = root / "format-spec.json"
    official_map = root / "official-style-map.json"
    generated_map = root / "generated-style-map.json"
    make_docx(official, official_size)
    make_docx(generated, generated_size)
    spec.write_text(json.dumps({
        "schema_version": "1.0", "source_document": "rules.docx", "status": "rule_resolved",
        "roles": {"heading_1": {
            "font": {"size_pt": required_size, "bold": True},
            "paragraph": {"alignment": "center"},
        }},
        "requirements": [],
    }), encoding="utf-8")
    official_map.write_text(json.dumps({"mappings": {"heading_1": {"style_name": "Heading 1"}}}), encoding="utf-8")
    generated_map.write_text(json.dumps({"heading_1": {"style_name": "Heading 1"}}), encoding="utf-8")
    return generated, official, spec, official_map, generated_map


def run_audit(root: Path, inputs: tuple[Path, Path, Path, Path, Path], strict: bool = True, *, requirements_only: bool = False):
    generated, official, spec, official_map, generated_map = inputs
    report = root / "format-comparison.json"
    markdown = root / "FORMAT-COMPARISON.md"
    command = [
        PY, "scripts/post_generation_format_audit.py", str(generated),
        "--official-template", str(official), "--format-spec", str(spec),
        "--official-style-map", str(official_map), "--generated-style-map", str(generated_map),
        "--out", str(report), "--markdown", str(markdown),
    ]
    if strict:
        command.append("--strict")
    if requirements_only:
        command.append("--requirements-only")
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    return result, (json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None), markdown


class PostGenerationFormatAuditTest(unittest.TestCase):
    def test_outline_level_is_compared_as_one_based_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inputs = write_inputs(root)
            for path in inputs[:2]:
                doc = Document(path)
                ppr = doc.styles["Heading 1"].element.get_or_add_pPr()
                outline = ppr.find(qn("w:outlineLvl"))
                if outline is None:
                    outline = OxmlElement("w:outlineLvl")
                    ppr.append(outline)
                outline.set(qn("w:val"), "0")
                doc.save(path)
            spec = json.loads(inputs[2].read_text(encoding="utf-8"))
            spec["roles"]["heading_1"]["paragraph"]["outline_level"] = 1
            inputs[2].write_text(json.dumps(spec), encoding="utf-8")
            result, report, _ = run_audit(root, inputs)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            row = next(row for row in report["comparisons"]
                       if row["property"] == "paragraph.outline_level")
            self.assertEqual(row["generated_value"], 1)
            self.assertEqual(row["status"], "pass")

    def test_matching_requirement_template_and_output_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result, report, markdown = run_audit(root, write_inputs(root))
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["summary"]["blocking"], 0)
            self.assertGreaterEqual(report["summary"]["pass"], 3)
            self.assertTrue(markdown.exists())
            schema = json.loads((ROOT / "schema/format-comparison.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(schema["properties"]["schema_version"]["const"], report["schema_version"])
            self.assertIn(report["status"], schema["properties"]["status"]["enum"])
            allowed = schema["properties"]["comparisons"]["items"]["properties"]["status"]["enum"]
            self.assertTrue(all(row["status"] in allowed for row in report["comparisons"]))

    def test_generated_value_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result, report, _ = run_audit(root, write_inputs(root, generated_size=14))
            self.assertEqual(result.returncode, 1)
            self.assertEqual(report["status"], "failed")
            failures = [row for row in report["comparisons"] if row["status"] == "fail"]
            self.assertTrue(any(row["property"] == "font.size_pt" for row in failures))

    def test_written_rule_and_official_template_conflict_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result, report, _ = run_audit(root, write_inputs(root, official_size=16, generated_size=15, required_size=15))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(report["status"], "passed")
            conflicts = [row for row in report["comparisons"] if row["status"] == "conflict"]
            self.assertTrue(any(row["property"] == "font.size_pt" for row in conflicts))
            row = next(row for row in conflicts if row["property"] == "font.size_pt")
            self.assertEqual(row["authoritative_source"], "written_requirement")
            self.assertEqual(row["generated_value"], 15.0)
            self.assertFalse(row["blocking"])


# Exact fixture dimensions in twips, independently derived from 184 x 260 mm.
_CUSTOM = (10431, 14740)
_A4 = (11906, 16838)


def set_section_dimensions(path, dimensions):
    doc = Document(path)
    for _ in dimensions[1:]:
        doc.add_section(WD_SECTION.NEW_PAGE)
    for section, pair in zip(doc.sections, dimensions, strict=True):
        page = section._sectPr.get_or_add_pgSz()
        for key, value in zip(("w", "h"), pair, strict=True):
            attr = qn("w:" + key)
            if value is None:
                page.attrib.pop(attr, None)
            else:
                page.set(attr, str(value))
    doc.save(path)


class ExplicitPaperSizeAuditTests(unittest.TestCase):
    def _audit_geometry(self, root, page, generated, *, official=(_CUSTOM,), requirements_only=False):
        inputs = write_inputs(root)
        set_section_dimensions(inputs[0], generated)
        set_section_dimensions(inputs[1], official)
        spec = json.loads(inputs[2].read_text())
        spec["page"] = page
        inputs[2].write_text(json.dumps(spec), encoding="utf-8")
        result, report, _markdown = run_audit(root, inputs, requirements_only=requirements_only)
        self.assertIsNotNone(report, result.stderr + result.stdout)
        row, = (row for row in report["comparisons"] if (row["role"], row["property"]) == ("page", "size"))
        return result, report, row

    def test_equal_custom_size_is_observable_in_all_sections_both_cli_modes(self):
        for requirements_only in (False, True):
            with self.subTest(requirements_only=requirements_only), tempfile.TemporaryDirectory() as td:
                result, report, row = self._audit_geometry(
                    Path(td), {"size": [184, 260]}, (_CUSTOM, _CUSTOM),
                    official=(_CUSTOM, _CUSTOM), requirements_only=requirements_only,
                )
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertEqual(row["status"], "pass")
                self.assertEqual(row["generated_value"]["expected_twips"], [10431, 14740])
                self.assertEqual(
                    [(item["section"], item["actual_twips"], item["status"])
                     for item in row["generated_value"]["sections"]],
                    [(1, [10431, 14740], "pass"), (2, [10431, 14740], "pass")],
                )
                if requirements_only:
                    self.assertIsNone(report["inputs"]["official_template"])
                    self.assertIsNone(row["official_template_value"])

    def test_correct_width_wrong_height_fails_in_later_section(self):
        with tempfile.TemporaryDirectory() as td:
            result, _, row = self._audit_geometry(
                Path(td), {"size": [184, 260]}, (_CUSTOM, (10431, 15000)),
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(row["status"], "fail")
            self.assertTrue(row["blocking"])
            self.assertEqual(
                [(r["section"], r["actual_twips"]) for r in row["generated_value"]["sections"] if r["status"] == "fail"],
                [(2, [10431, 15000])],
            )

    def test_later_a4_reversion_fails_even_if_first_section_is_correct(self):
        with tempfile.TemporaryDirectory() as td:
            result, _, row = self._audit_geometry(
                Path(td), {"size": [184, 260]}, (_CUSTOM, _A4), requirements_only=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(row["status"], "fail")
            bad, = (r for r in row["generated_value"]["sections"] if r["status"] == "fail")
            self.assertEqual((bad["section"], bad["actual_twips"]), (2, [11906, 16838]))

    def test_ordered_custom_dimensions_follow_only_explicit_orientation(self):
        cases = (
            ({"size": [184, 260], "orientation": "landscape"}, (14740, 10431), "pass"),
            ({"size": [260, 184]}, (14740, 10431), "pass"),
            ({"size": [260, 184], "orientation": "portrait"}, _CUSTOM, "pass"),
            ({"size": [184, 260]}, (14740, 10431), "fail"),
            ({"size": [184, 260], "orientation": "portrait"}, (14740, 10431), "fail"),
        )
        for rule, dims, status in cases:
            with self.subTest(rule=rule, dimensions=dims), tempfile.TemporaryDirectory() as td:
                result, _, row = self._audit_geometry(
                    Path(td), rule, (dims,), requirements_only=True,
                )
                self.assertEqual(row["status"], status)
                self.assertEqual(result.returncode, 0 if status == "pass" else 1)

    def test_written_ordered_size_is_not_overruled_by_template_orientation_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            result, report, row = self._audit_geometry(
                Path(td), {"size": [260, 184]}, ((14740, 10431),), official=(_A4,),
            )
            self.assertEqual(row["status"], "conflict")
            self.assertFalse(row["blocking"])
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertFalse(any(
                item["role"] == "page" and item["property"] == "orientation" and item["blocking"]
                for item in report["comparisons"]
            ))

    def test_named_a4_remains_observable(self):
        with tempfile.TemporaryDirectory() as td:
            result, _, row = self._audit_geometry(
                Path(td), {"size": "A4", "orientation": "portrait"}, (_A4,), official=(_A4,),
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual((row["status"], row["generated_value"]), ("pass", "A4"))

    def test_invalid_written_size_does_not_fall_back_to_template(self):
        for invalid in (None, [], [184], ["184", 260], [True, 260], [184, 560], [0, 260],
                        {"width": 184, "height": 260}, "[184, 260]"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as td:
                result, _, row = self._audit_geometry(
                    Path(td), {"size": invalid}, (_A4,), official=(_A4,),
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(row["authoritative_source"], "written_requirement")
                self.assertEqual(row["status"], "not_observable")
                self.assertTrue(row["blocking"])

    def test_missing_or_invalid_size_evidence_is_localized_not_a_crash(self):
        for height in (None, "invalid", 9999999999):
            with self.subTest(height=height), tempfile.TemporaryDirectory() as td:
                result, _, row = self._audit_geometry(
                    Path(td), {"size": [184, 260]}, (_CUSTOM, (10431, height)),
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(row["status"], "not_observable")
                self.assertTrue(row["blocking"])
                missing, = (r for r in row["generated_value"]["sections"] if r["status"] == "not_observable")
                self.assertEqual(missing["section"], 2)

    def test_first_section_missing_height_is_a_structured_unobservable_result(self):
        with tempfile.TemporaryDirectory() as td:
            result, _, row = self._audit_geometry(
                Path(td), {"size": [184, 260]}, ((10431, None), _CUSTOM),
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(row["status"], "not_observable")
            self.assertEqual(row["generated_value"]["sections"][0]["status"], "not_observable")

    def test_explicit_geometry_reports_conflict_without_demoting_written_rule(self):
        for actual, expected_block in ((_CUSTOM, False), (_A4, True)):
            with self.subTest(actual=actual), tempfile.TemporaryDirectory() as td:
                result, _, row = self._audit_geometry(
                    Path(td), {"size": [184, 260]}, (actual,), official=(_A4,),
                )
                self.assertEqual(row["status"], "conflict")
                self.assertEqual(row["authoritative_source"], "written_requirement")
                self.assertEqual(row["blocking"], expected_block)
                self.assertEqual(result.returncode, int(expected_block))


if __name__ == "__main__":
    unittest.main()
