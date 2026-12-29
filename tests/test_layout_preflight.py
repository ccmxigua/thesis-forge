"""Anonymous reproductions; never distribute source templates or manuscripts."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import layout_preflight as layout


class School(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        profile = layout.strict_json_read(layout.PROFILE)
        self.spec = {k: profile[k] for k in ("school", "degree", "language", "packet")}
        self.spec.update({"profile": profile["id"], "discipline": "管理科学与工程",
                          "cohort": "2027", "sources": {},
                          "styles": {"Heading 2": "h2", "Heading 3": "h3", "Normal": "body"}})
        for key in ("standard", "template"):
            path = root / (key + ".docx")
            doc = Document()
            doc.add_paragraph("fixture " + key)
            doc.save(path)
            digest = layout.sha256_file(path)
            self.spec["sources"][key] = {"version": "fixture", "path": path.name, "sha256": digest}
            profile["sources"][key]["sha256"] = digest
        self.profile = root / "fixture.json"
        self.spec["applicability"] = {**self.spec["sources"]["standard"], "from_year": 2026,
                                      "through_year": 2027, "locator": "sample p1", "basis": "synthetic"}
        self.profile.write_text(json.dumps(profile), encoding="utf8")
        self.docx = root / "draft.docx"
        self.make(self.docx)

    def make(self, path, *, blank=20, next_role="h3", inherited=False, ref="https://example.org/long"):
        doc = Document()
        doc.add_heading("1.2  Sample", level=2)
        if blank:
            empty = doc.add_paragraph().paragraph_format
            empty.line_spacing = Pt(blank)
            if not inherited:
                empty.space_after = Pt(0)
        if next_role == "h3":
            doc.add_heading("1.2.1  Example", level=3)
        doc.add_paragraph("sample")
        doc.add_paragraph("[2] Sample. " + ref + ".")
        doc.save(path)

    def check(self, before=None):
        with patch.object(layout, "PROFILE", self.profile):
            return layout.check_document(self.docx, self.spec, self.root, before)

    def test_school_switch_requires_both_sources_and_positive_identity(self):
        self.assertIn("checksum", str(layout.identify(self.spec, self.root)[1]["gaps"]))
        self.assertEqual(self.check()["identity"]["applied"], "tjufe-management-doctoral")
        for field, value in (("school", "天津大学"), ("degree", "硕士"), ("discipline", "会计专硕"),
                             ("cohort", ""), ("cohort", "2028"), ("language", "en"), ("conflicts", ["conflict"]),
                             ("packet", "20250303"), ("applicability", None)):
            with self.subTest(field=field), patch.dict(self.spec, {field: value}):
                report = self.check()
                self.assertIsNone(report["identity"]["applied"])
                self.assertTrue(report["identity"]["gaps"])
                self.assertNotIn("rule_inventory", report)
        for field in ("template", "standard"):
            with patch.dict(self.spec["sources"][field], {"path": "missing"}):
                self.assertIn(field + ".unreadable", self.check()["identity"]["gaps"])
        with patch.dict(self.spec, profile="generic"):
            report = self.check()
            self.assertIsNone(report["identity"]["applied"])
            self.assertFalse(report["checks"])

    def test_heading_transition_and_first_paragraph_are_separate(self):
        for blank in (0, 10, 20, 30):
            self.make(self.docx, blank=blank)
            findings = [r for r in self.check()["checks"] if "gap_to_h3" in r["at"]]
            self.assertEqual(bool(findings), blank != 20)
            if findings:
                self.assertEqual(findings[0]["locator"], 79)
        self.make(self.docx, inherited=True)
        self.assertTrue(any("gap_to_h3" in r["at"] for r in self.check()["checks"]))
        old = self.root / "old.docx"
        self.make(old, blank=20, next_role="body")
        self.make(self.docx, blank=0, next_role="body")
        findings = self.check(old)["checks"]
        self.assertIn("heading_gap_changed", {r["rule"] for r in findings})
        self.assertFalse(any("gap_to_body" in str(r["at"]) for r in findings))

    def test_number_target_and_url_wrapping_are_opt_in(self):
        old = self.root / "before.docx"
        self.make(old)
        self.make(self.docx, ref="https://example.org/\nlong")
        self.assertNotIn("author", {r["source"] for r in self.check(old)["checks"]})
        self.spec["reference_wrap"] = "preserve"
        self.assertEqual([r["at"] for r in self.check(old)["checks"] if r["source"] == "author"], [2])
        self.make(self.docx, ref="https://example.org/other")
        self.assertIn("entry_text_target_or_break", {r["rule"] for r in self.check(old)["checks"]})
        self.assertIn("missing", {r["status"] for r in self.check()["checks"]})

    def test_inherited_reference_wrap_and_direct_override(self):
        old = self.root / "before.docx"
        self.spec["reference_wrap"] = "preserve"
        doc = Document(self.docx)
        setting = OxmlElement("w:wordWrap")
        setting.set(qn("w:val"), "1")
        doc.styles["Normal"].element.get_or_add_pPr().append(setting)
        doc.save(old)
        setting.set(qn("w:val"), "0")
        doc.save(self.docx)
        changes = [r for r in self.check(old)["checks"] if r["source"] == "author"]
        self.assertEqual([r["at"] for r in changes], [2])
        self.assertEqual(changes[0]["actual"]["wrap"]["wordWrap"], {"val": "0"})
        override = OxmlElement("w:wordWrap")
        override.set(qn("w:val"), "1")
        doc.paragraphs[-1]._p.get_or_add_pPr().append(override)
        doc.save(self.docx)
        self.assertFalse(any(r["source"] == "author" for r in self.check(old)["checks"]))

    def test_tab_number_alone_does_not_hide_body_or_reference(self):
        doc = Document()
        doc.add_heading("1.2  Sample", level=2)
        doc.add_paragraph("Case\t8")
        doc.add_paragraph("[7] Example\t8")
        self.assertEqual([r[1] for r in layout.scan(doc, {})], ["h2", "body", "bibliography"])

    def test_hyperlink_target_and_split_field_instruction(self):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        before = self.root / "before.docx"
        for file, variant in ((before, "a"), (self.docx, "b")):
            doc = Document()
            line = doc.add_paragraph("[7] Example. ")
            link = OxmlElement("w:hyperlink")
            target = doc.part.relate_to("https://example.org/" + variant, RT.HYPERLINK, is_external=True)
            link.set(qn("r:id"), target)
            link.append(line.add_run("same label")._r)
            line._p.append(link)
            line.add_run(".")
            other = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
            other.add_run("[8] Example. ")
            for text in (" HYPER", "LINK ", "https://example.org/" + variant):
                ins = OxmlElement("w:instrText")
                ins.text = text
                other.add_run()._r.append(ins)
            doc.save(file)
        self.spec["reference_wrap"] = "preserve"
        self.assertEqual([c["at"] for c in self.check(before)["checks"] if c["source"] == "author"], [7, 8])

    def test_cohort_source_drift_and_baseline_spacing(self):
        with patch.dict(self.spec["applicability"], sha256="0" * 64):
            self.assertIn("cohort.checksum", self.check()["identity"]["gaps"])
        old = self.root / "before.docx"
        self.make(old, blank=0, next_role="body")
        doc = Document(old)
        doc.paragraphs[0].paragraph_format.space_after = Pt(6)
        doc.save(self.docx)
        checks = self.check(old)["checks"]
        self.assertIn("heading_gap_changed", {r["rule"] for r in checks})
        self.assertEqual([r["status"] for r in checks if r["at"] == "body:1/spacing"], ["mismatch"])

    def test_inner_pairs_are_an_example(self):
        doc = Document()
        t = doc.add_table(rows=4, cols=4)
        for row in t.rows:
            for i, cell in enumerate(row.cells):
                cell.text = "sample"
                if i not in (1, 3):
                    continue
                border = OxmlElement("w:tcBorders")
                rule = OxmlElement("w:bottom")
                rule.set(qn("w:val"), "single")
                rule.set(qn("w:sz"), "4")
                border.append(rule)
                cell._tc.get_or_add_tcPr().append(border)
        self.spec["inner_table"] = 1
        doc.save(self.docx)
        self.assertNotIn("inner_pairs", {x["rule"] for x in self.check()["checks"]})
        rule.set(qn("w:val"), "nil")
        doc.save(self.docx)
        self.assertEqual([r["source"] for r in self.check()["checks"] if r["rule"] == "inner_pairs"],
                         ["template"])

    def test_cli_does_not_overwrite(self):
        spec = self.root / "spec.json"
        spec.write_text(json.dumps(self.spec), encoding="utf8")
        report = self.root / "result.json"
        self.assertEqual(layout.main([str(self.docx), "--out", str(report), "--spec", str(spec)]), 1)
        with self.assertRaises(FileExistsError):
            layout.write_new(report, {})
        self.assertEqual(layout.strict_json_read(report)["source_sha256"], layout.sha256_file(self.docx))
