"""Synthetic checks for first-page and even-page story activation."""
from __future__ import annotations

import sys
import unittest
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_format_spec import apply_headers_footers, apply_page, audit_headers, audit_page_numbering
from header_scope import compile_header_scope_plan
from header_scope_audit import audit_scoped_headers
from page_field_ops import inspect_docx
from section_executor import execute_section_plan
from section_model import audit_plan_against_docx, compile_section_plan
from submission_audit import audit_docx

ABSENT = object()
CHOICES = [(ABSENT, False), (None, True), ("1", True), ("on", True), ("true", True),
           ("0", False), ("off", False), ("false", False)]
PAGE = {"page_number": {"body_format": "decimal",
                        "body_start_selector": {"strategy": "section_index", "section_index": 1}}}
DISPLAY = {"header": {"header_content": {"left_text": "Alpha"}}}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def switch(root, name, value):
    if value is ABSENT:
        return None
    node = OxmlElement("w:" + name)
    if value is not None:
        node.set(W + "val", value)
    before = root.find(W + ("characterSpacingControl" if name == "evenAndOddHeaders" else "docGrid"))
    root.insert(root.index(before) if before is not None else len(root), node)
    return node


def source(first="0", even="off", *, dormant=False):
    doc = Document()
    doc.add_heading("Alpha", 1)
    section = doc.sections[0]
    section.header.paragraphs[0].text = "Alpha"
    section.footer.paragraphs[0].text = ""
    if dormant:
        for variant in ("first", "even"):
            getattr(section, variant + "_page_header").paragraphs[0].text = "Hidden " + variant
            paragraph = getattr(section, variant + "_page_footer").paragraphs[0]
            paragraph.text = "Reserved " + variant
            field = OxmlElement("w:fldSimple")
            field.set(qn("w:instr"), r" PAGE \* ROMAN ")
            getattr(section, variant + "_page_footer").add_paragraph()._p.append(field)
    switch(section._sectPr, "titlePg", first)
    switch(doc.settings.element, "evenAndOddHeaders", even)
    return doc


def scoped_spec():
    return {"roles": {"header": {"header_content": {"left_text": "Index"}}},
            "requirements": [{
                "id": "Anonymous", "role": "header", "resolved_by": "llm", "confidence": 0.97,
                "properties": {"header_content": {"left_text": "Index"}},
                "evidence_ids": ["E"], "clause_ids": ["C"],
                "applicability": {"status": "conditional", "conditions": [{
                    "fact": "source_inventory.table_of_contents", "operator": "present", "value": None,
                }], "exceptions": []}}]}


def state(doc):
    return {str(part.partname): sha256(part.blob).hexdigest() for part in doc.part.package.parts}


class StoryActivationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "in.docx"
        self.result = self.path.with_name("out.docx")

    def test_read_64_switch_pairs_and_both_story_kinds(self):
        # Use small packages to exercise the real serialized reader without loading 64 templates.
        for (f, first), (e, even) in product(CHOICES, repeat=2):
            with self.subTest(first=f, even=e):
                doc, settings = OxmlElement("w:document"), OxmlElement("w:settings")
                section = ET.SubElement(ET.SubElement(doc, W + "body"), W + "sectPr")
                switch(section, "titlePg", f)
                switch(settings, "evenAndOddHeaders", e)
                with ZipFile(self.path, "w") as z:
                    z.writestr("word/document.xml", ET.tostring(doc))
                    z.writestr("word/settings.xml", ET.tostring(settings))
                row = inspect_docx(self.path)["sections"][0]
                self.assertEqual((row["titlePg"], row["evenAndOdd"]), (first, even))
                for kind in ("header", "footer"):
                    self.assertEqual({k: v["active"] for k, v in row["stories"][kind].items()},
                                     {"default": True, "first": first, "even": even})

    def test_preserve_plan_does_not_enable_or_erase_false_switches(self):
        for f, e in (("0", "off"), ("false", "0"), ("off", "false"), ("on", "1")):
            with self.subTest(first=f, even=e):
                doc = source(f, e, dormant=True)
                doc.save(self.path)
                before = state(doc)
                plan = compile_section_plan({}, self.path)
                self.assertTrue(plan["valid"], plan["findings"])
                execute_section_plan(doc, plan)
                doc.save(self.result)
                after = state(doc)
                self.assertEqual([k for k, b in before.items() if after.get(k) != b], [])
                self.assertEqual(after.keys(), before.keys())
                self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_unrelated_margin_preserves_disabled_first_and_even_nodes(self):
        doc = source()
        apply_page(doc, {"margins_pt": {"top": 132}})
        self.assertEqual(doc.sections[0].top_margin.pt, 132)
        self.assertEqual(doc.sections[0]._sectPr.find(W + "titlePg").get(W + "val"), "0")
        self.assertEqual(doc.settings.element.find(W + "evenAndOddHeaders").get(W + "val"), "off")

    def test_page_writer_creates_fields_only_for_active_slots(self):
        doc = source()
        doc.save(self.path)
        plan = compile_section_plan({"page": PAGE}, self.path)
        execute_section_plan(doc, plan)
        doc.save(self.result)
        result = Document(self.result)
        self.assertFalse(result.settings.odd_and_even_pages_header_footer)
        self.assertFalse(result.sections[0].different_first_page_header_footer)
        row = inspect_docx(self.result)["sections"][0]
        self.assertEqual({k: len(v["page_fields"]) for k, v in row["stories"]["footer"].items()},
                         {"default": 1, "first": 0, "even": 0})
        self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_inactive_explicit_parts_retain_their_bytes_during_numbering(self):
        doc = source(dormant=True)
        doc.save(self.path)
        before = inspect_docx(self.path)["sections"][0]
        parts = [before["stories"][kind][v]["part"] for kind in ("header", "footer") for v in ("first", "even")]
        plan = compile_section_plan({"page": PAGE}, self.path)
        execute_section_plan(doc, plan)
        doc.save(self.result)
        after = inspect_docx(self.result)["sections"][0]
        self.assertEqual([after["stories"][kind][v]["part"] for kind in ("header", "footer")
                          for v in ("first", "even")], parts)
        with ZipFile(self.path) as a, ZipFile(self.result) as b:
            self.assertEqual([name for name in parts if a.read(name) != b.read(name)], [])
        self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_explicit_footer_text_does_not_overwrite_hidden_templates(self):
        doc = source(dormant=True)
        old = state(doc)
        count = apply_headers_footers(doc, {"footer": {"text": "Printed"}}, {}, {}, {})
        self.assertEqual(count["footers"], 1)
        self.assertEqual(doc.sections[0].footer.paragraphs[0].text, "Printed")
        self.assertEqual([name for name in old if name.startswith("/word/footer")
                          and old[name] != state(doc)[name]], ["/word/footer1.xml"])

    def test_submission_and_legacy_checks_use_effective_flags(self):
        doc = source()
        doc.save(self.path)
        report = audit_docx(self.path)
        flags = report["evidence"]["sections"][0]
        self.assertEqual((flags["different_first_page"], flags["different_odd_even"]), (False, False))
        self.assertFalse(report["submission_ready"])
        errors = audit_page_numbering(self.path, PAGE, 0, {(0, "default"): True})
        self.assertIn("sections[1].default_page_field_count", {entry["property"] for entry in errors})
        self.assertFalse(any("_footer" in entry["property"] for entry in errors))
        source(dormant=True).save(self.result)
        self.assertEqual(audit_headers(self.result, DISPLAY, {}), [])
        self.assertFalse(audit_docx(self.result)["submission_ready"])

    def test_inherited_scope_and_independent_output_audit(self):
        doc = source(dormant=True)
        p = doc.paragraphs[0]
        p.text, p.style = "目 录", "TOC Heading"
        doc.add_section()
        doc.add_heading("第1章 Alpha", 1)
        doc.sections[1].header.is_linked_to_previous = False
        doc.sections[1].header.paragraphs[0].text = "第1章 Alpha"
        doc.save(self.path)
        pin = sha256(self.path.read_bytes()).hexdigest()
        spec = scoped_spec()
        plan = compile_header_scope_plan(self.path, spec)
        self.assertTrue(plan["valid"], plan["findings"])
        self.assertTrue(all(not s["variants"][v]["active"] for s in plan["sections"] for v in ("first", "even")))
        apply_headers_footers(doc, spec["roles"], {}, {}, {}, header_scope_plan=plan)
        doc.save(self.result)
        report = audit_scoped_headers(self.path, self.result, spec)
        self.assertTrue(report["valid"], report["findings"])
        self.assertEqual(sha256(self.path.read_bytes()).hexdigest(), pin)
        doc.sections[0].different_first_page_header_footer = True
        doc.settings.odd_and_even_pages_header_footer = True
        doc.save(self.result)
        result = audit_scoped_headers(self.path, self.result, spec)
        self.assertFalse(result["valid"])
        self.assertIn("header_scope_active_variant_mismatch", {f["code"] for f in result["findings"]})

    def test_override_in_both_directions_controls_all_future_reads(self):
        for first, even in product((True, False), repeat=2):
            with self.subTest(first=first, even=even):
                doc = source("off" if first else "on", "false" if even else "1")
                doc.save(self.path)
                page = {"different_first_page": first, "different_odd_even": even, **PAGE}
                plan = compile_section_plan({"page": page}, self.path)
                execute_section_plan(doc, plan)
                doc.save(self.result)
                row = inspect_docx(self.result)["sections"][0]
                self.assertEqual((row["titlePg"], row["evenAndOdd"]), (first, even))
                self.assertEqual(audit_plan_against_docx(plan, self.result), [])
                self.assertEqual([len(row["stories"]["footer"][v]["page_fields"]) for v in ("first", "even")],
                                 [int(first), int(even)])

    def test_ambiguous_or_malformed_switches_stop_before_mutation(self):
        for key in ("titlePg", "evenAndOddHeaders"):
            for shape in ("duplicate", "nested", "foreign_attribute", "empty", "bad", "text", "child"):
                with self.subTest(key=key, shape=shape):
                    doc = source()
                    doc.save(self.path)
                    plan = compile_section_plan({"page": PAGE}, self.path)
                    root = doc.sections[0]._sectPr if key == "titlePg" else doc.settings.element
                    item = root.find(W + key)
                    if shape == "duplicate":
                        switch(root, key, "1")
                    elif shape == "nested":
                        wrapper = ET.SubElement(root,
                            "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent")
                        wrapper.append(item)
                    elif shape == "foreign_attribute":
                        item.set("val", "true")
                    elif shape in ("empty", "bad"):
                        item.set(W + "val", "" if shape == "empty" else "maybe")
                    elif shape == "text":
                        item.text = "on"
                    else:
                        item.append(OxmlElement("w:r"))
                    doc.save(self.result)
                    old = state(doc)
                    with self.assertRaises(ValueError):
                        inspect_docx(self.result)
                    with self.assertRaises(ValueError):
                        execute_section_plan(doc, plan)
                    self.assertEqual(state(doc), old)
                    with self.assertRaises(ValueError):
                        apply_page(doc, {"margins_pt": {"top": 137}, "different_first_page": True,
                                         "different_odd_even": True})
                    self.assertEqual(state(doc), old)
                    audit = audit_docx(self.result)
                    self.assertFalse(audit["submission_ready"])
                    self.assertIn("docx_parse_failed", {i["code"] for i in audit["issues"]})

    def test_nonboolean_authority_cannot_activate_stories(self):
        for key in ("different_first_page", "different_odd_even"):
            for value in ("false", 0, 1, None):
                with self.subTest(key=key, value=value):
                    doc = source()
                    doc.save(self.path)
                    old = state(doc)
                    request = {key: value, "margins_pt": {"top": 131}}
                    with self.assertRaises(ValueError):
                        apply_page(doc, request)
                    self.assertEqual(state(doc), old)
                    plan = compile_section_plan({"page": request}, self.path)
                    self.assertFalse(plan["valid"])
                    self.assertIn("story_activation_not_boolean", {i["code"] for i in plan["findings"]})


    def test_ambiguous_output_has_a_structured_scoped_failure(self):
        doc = source()
        doc.paragraphs[0].text = "目 录"
        doc.paragraphs[0].style = "TOC Heading"
        doc.save(self.path)
        switch(doc.sections[0]._sectPr, "titlePg", "1")
        doc.save(self.result)
        spec = scoped_spec()
        for a, b in ((self.path, self.result), (self.result, self.path)):
            with self.subTest(source=a.name):
                scoped = audit_scoped_headers(a, b, spec)
                self.assertFalse(scoped["valid"])
                self.assertIn("header_scope_activation_unresolved", {i["code"] for i in scoped["findings"]})
                audit = audit_docx(b, spec, source_docx=a)
                self.assertFalse(audit["submission_ready"])
                self.assertIn("header_scope_activation_unresolved", {i["code"] for i in audit["issues"]})

    def test_late_invalid_first_switch_aborts_even_if_prior_sections_are_valid(self):
        doc = source()
        doc.add_section()
        doc.add_heading("Beta", 1)
        doc.sections[1]._sectPr.find(W + "titlePg").set(W + "val", "OFF")
        old = state(doc)
        with self.assertRaises(ValueError):
            apply_page(doc, {"different_first_page": True, "margins_pt": {"top": 141}})
        self.assertEqual(old, state(doc))
        with self.assertRaises(ValueError):
            apply_headers_footers(doc, {"footer": {"text": "Printed"}}, {}, {}, {})
        self.assertEqual(old, state(doc))

    def test_bad_plan_cannot_enable_or_disable_unrelated_stories(self):
        for corruption in ("mistyped", "activation", "order"):
            with self.subTest(problem=corruption):
                doc = source()
                doc.save(self.path)
                plan = compile_section_plan({"page": PAGE}, self.path)
                row = plan["sections"][0]
                if corruption == "mistyped":
                    row["evenAndOdd"] = "false"
                if corruption == "activation":
                    row["stories"]["footer"]["first"]["active"] = True
                if corruption == "order":
                    row["section_index"] = 2
                old = state(doc)
                with self.assertRaises(ValueError):
                    execute_section_plan(doc, plan)
                self.assertEqual(old, state(doc))

    def test_scope_inventory_does_not_create_dormant_parts(self):
        doc = source()
        doc.paragraphs[0].text = "目 录"
        doc.paragraphs[0].style = "TOC Heading"
        doc.save(self.path)
        old = state(doc)
        plan = compile_header_scope_plan(self.path, scoped_spec(), document=doc)
        self.assertTrue(plan["valid"], plan["findings"])
        self.assertEqual(old.keys(), state(doc).keys())

    def test_optional_settings_part_not_synthesized_on_preserve(self):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        doc = source(even=ABSENT)
        rid, = [r.rId for r in doc.part.rels.values() if r.reltype == RT.SETTINGS]
        doc.part.drop_rel(rid)
        doc.save(self.path)
        doc = Document(self.path)
        self.assertNotIn("/word/settings.xml", state(doc))
        plan = compile_section_plan({}, self.path)
        execute_section_plan(doc, plan)
        doc.save(self.result)
        self.assertNotIn("/word/settings.xml", state(doc))
        self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_future_active_section_clones_its_inherited_inactive_definition(self):
        doc = source(dormant=True)
        doc.add_section()
        doc.add_heading("Beta", 1)
        doc.sections[1].different_first_page_header_footer = True
        doc.save(self.path)
        first = inspect_docx(self.path)["sections"][0]["stories"]["footer"]["first"]
        plan = compile_section_plan({"page": PAGE}, self.path)
        execute_section_plan(doc, plan)
        doc.save(self.result)
        a, b = [s["stories"]["footer"]["first"] for s in inspect_docx(self.result)["sections"]]
        self.assertEqual(first["part"], a["part"])
        self.assertNotEqual(a["part"], b["part"])
        self.assertFalse(a["active"])
        self.assertTrue(b["active"])
        with ZipFile(self.path) as left, ZipFile(self.result) as right:
            self.assertEqual(left.read(a["part"]), right.read(a["part"]))
        self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_inactive_alias_isolated_before_active_page_write(self):
        doc = source()
        section = doc.sections[0]
        raw = section._sectPr
        ref = raw.find(W + "footerReference")
        alias = OxmlElement("w:footerReference")
        alias.set(W + "type", "first")
        alias.set(qn("r:id"), ref.get(qn("r:id")))
        raw.insert(raw.index(ref) + 1, alias)
        doc.save(self.path)
        plan = compile_section_plan({"page": PAGE}, self.path)
        execute_section_plan(doc, plan)
        doc.save(self.result)
        row = inspect_docx(self.result)["sections"][0]["stories"]["footer"]
        self.assertNotEqual(row["first"]["part"], row["default"]["part"])
        self.assertEqual(row["first"]["page_fields"], [])
        self.assertEqual(len(row["default"]["page_fields"]), 1)
        self.assertEqual(audit_plan_against_docx(plan, self.result), [])

    def test_preserve_font_refuses_a_hidden_alias_before_mutating_markup(self):
        from section_executor import add_page_field

        doc = source()
        section = doc.sections[0]
        add_page_field(section.footer.paragraphs[0], "ARABIC")
        raw = section._sectPr
        ref = raw.find(W + "footerReference")
        alias = OxmlElement("w:footerReference")
        alias.set(W + "type", "even")
        alias.set(qn("r:id"), ref.get(qn("r:id")))
        raw.insert(raw.index(ref) + 1, alias)
        doc.save(self.path)
        plan = compile_section_plan({}, self.path)
        old = state(doc)
        with self.assertRaisesRegex(ValueError, "shared inactive footer"):
            execute_section_plan(doc, plan, footer_font={"size_pt": 15})
        self.assertEqual(old, state(doc))

    def test_direct_content_write_refuses_active_inactive_alias_before_any_edit(self):
        for kind in ("footer", "header"):
            with self.subTest(kind=kind):
                doc = source()
                section = doc.sections[0]._sectPr
                tag = kind + "Reference"
                ref = section.find(W + tag)
                alias = OxmlElement("w:" + tag)
                alias.set(W + "type", "first")
                alias.set(qn("r:id"), ref.get(qn("r:id")))
                section.insert(section.index(ref) + 1, alias)
                old = state(doc)
                with self.assertRaisesRegex(ValueError, "shared inactive"):
                    apply_headers_footers(doc, {kind: {"text": "Changed"}}, {}, {}, {})
                self.assertEqual(old, state(doc))


    def test_unchanged_parity_still_obeys_protection_and_property_order(self):
        for value in ("false", "true"):
            with self.subTest(value=value):
                doc = source(even=value)
                root = doc.settings.element
                flag = root.find(W + "evenAndOddHeaders")
                root.remove(flag)
                root.insert(root.index(root.find(W + "compat")) + 1, flag)
                doc.save(self.path)
                plan = compile_section_plan({"page": PAGE}, self.path)
                protected = OxmlElement("w:documentProtection")
                root.insert(0, protected)
                old = state(doc)
                with self.assertRaisesRegex(ValueError, "settings_protected"):
                    execute_section_plan(doc, plan)
                self.assertEqual(old, state(doc))
                with self.assertRaisesRegex(ValueError, "settings_protected"):
                    apply_headers_footers(doc, {"footer": {"text": "Changed"}}, {}, {}, {})
                self.assertEqual(old, state(doc))
                root.remove(protected)
                execute_section_plan(doc, plan)
                self.assertIs(root.find(W + "evenAndOddHeaders"), flag)
                self.assertEqual(flag.get(W + "val"), value)
                self.assertLess(root.index(flag), root.index(root.find(W + "compat")))

    def test_unchanged_parity_beyond_an_unknown_extension_remains_blocked(self):
        doc = source(even="0")
        settings = doc.settings.element
        ET.SubElement(settings, "{urn:anonymous:extension}barrier")
        settings.append(settings.find(W + "evenAndOddHeaders"))
        doc.save(self.path)
        plan = compile_section_plan({"page": PAGE}, self.path)
        old = state(doc)
        with self.assertRaisesRegex(ValueError, "settings_property_order_unresolved"):
            execute_section_plan(doc, plan)
        self.assertEqual(old, state(doc))

    def test_borrowed_evidence_cannot_reinterpret_strings_as_boolean(self):
        doc = source()
        doc.save(self.path)
        for key in ("titlePg", "evenAndOdd"):
            with self.subTest(key=key):
                evidence = inspect_docx(self.path)
                evidence["sections"][0][key] = "false"
                with self.assertRaisesRegex(ValueError, "story_activation_not_boolean"):
                    compile_section_plan({}, evidence)
                with self.assertRaisesRegex(ValueError, "story_activation_not_boolean"):
                    audit_plan_against_docx(compile_section_plan({}, self.path), evidence)

    def test_format_only_explicit_opt_out_leaves_first_and_even_stories_untouched(self):
        doc = source("on", "true", dormant=True)
        before = state(doc)
        roles = {"header": {"font": {"size_pt": 13}}}
        request = {"different_first_page": False, "different_odd_even": False}
        report = apply_headers_footers(doc, roles, request, {}, {}, preserve_source_styles=True)
        self.assertEqual(report["headers"], 1)
        after = state(doc)
        self.assertEqual(sorted(n for n in before if n.startswith("/word/header")
                                and before[n] != after[n]), ["/word/header1.xml"])

    def test_submission_keeps_explicit_activation_requirements_binding(self):
        for key, other in (("different_first_page", "different_odd_even"),
                           ("different_odd_even", "different_first_page")):
            for actual in (True, False):
                with self.subTest(key=key, actual=actual):
                    flag = "on" if actual else "off"
                    source(flag, flag).save(self.path)
                    for expected in (not actual, actual, "false"):
                        request = {"page": {key: expected, other: actual}}
                        report = audit_docx(self.path, request)
                        errors = [i for i in report["issues"] if i["code"] == "story_activation_mismatch"]
                        self.assertEqual(len(errors), int(expected is not actual))
                        if errors:
                            self.assertEqual(errors[0]["severity"], "critical")
                            self.assertFalse(report["submission_ready"])

if __name__ == "__main__":
    unittest.main()
