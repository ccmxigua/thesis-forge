"""Synthetic section writer and compatibility regressions. Never a native receipt."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ooxml_compatibility
import postprocess_docx
import rebuild_tju_sections
from section_executor import execute_section_plan, normalize_section_property_order
from section_model import audit_plan_against_docx, compile_section_plan

# Independent CT_SectPr order from ECMA-376 Part 4, fifth edition, wml.xsd.
SEQUENCE = ("footnotePr", "endnotePr", "type", "pgSz", "pgMar", "paperSrc",
            "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign",
            "noEndnote", "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid",
            "printerSettings", "sectPrChange")
REFS = ("headerReference", "footerReference")


def node(name, **attrs):
    el = OxmlElement("w:" + name)
    for key, value in attrs.items():
        el.set(qn("w:" + key), str(value))
    return el


def names(section):
    return [el.tag.rsplit("}", 1)[-1] for el in section if isinstance(el.tag, str)]


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def reference(name, index, variant="default"):
    ref = node(name, type=variant)
    ref.set(qn("r:id"), f"rId{index}")
    return ref


def wrong_order(sp):
    sp.append(node("pgNumType", fmt="upperRoman", start="7", chapStyle="1", chapSep="hyphen"))


def four_sections():
    d = Document()
    d.add_paragraph("Cover")
    for title in ("Front section anchor", "First heading", "Second heading"):
        d.add_section(WD_SECTION.NEW_PAGE)
        d.add_heading(title, 1)
    return d


def policy():
    return {"page": {"page_number": {
        "front_matter_format": "roman_upper", "body_format": "decimal",
        "front_matter_start": 7, "body_start": 25,
        "front_matter_start_selector": {"strategy": "section_index", "section_index": 2},
        "body_start_selector": {"strategy": "section_index", "section_index": 3},
    }}}


class SectionPropertyOrderTests(TestCase):
    def setUp(self):
        f = TemporaryDirectory()
        self.addCleanup(f.cleanup)
        self.a, self.b = [Path(f.name) / n for n in ("source.docx", "copy.docx")]

    def ordered(self, sp):
        ranks = [0 if k in REFS else 1 + SEQUENCE.index(k) for k in names(sp)]
        self.assertEqual(ranks, sorted(ranks), names(sp))

    def test_mixed_folios_actual_plan_save_reopen_and_audit(self):
        d = four_sections()
        d.save(self.a)
        original = sha(self.a)
        plan = compile_section_plan(policy(), self.a)
        self.assertTrue(plan["valid"], plan.get("findings"))
        receipt = execute_section_plan(d, plan)
        self.assertEqual(receipt["status"], "applied")
        d.save(self.b)
        self.assertEqual(sha(self.a), original)
        self.assertEqual(audit_plan_against_docx(plan, self.b), [])
        copy = Document(self.b)
        self.assertEqual(len(copy.sections), 4)
        for section, fmt, start in zip(copy.sections, (None, "upperRoman", "decimal", "decimal"),
                                       (None, "7", "25", None)):
            sp = section._sectPr
            with self.subTest(fmt=fmt, start=start):
                self.ordered(sp)
                pg = sp.find(qn("w:pgNumType"))
                if fmt is None:
                    self.assertIsNone(pg)
                else:
                    self.assertEqual(pg.get(qn("w:fmt")), fmt)
                    self.assertEqual(pg.get(qn("w:start")), start)
        self.assertEqual(normalize_section_property_order(copy), 0)
        self.assertEqual(execute_section_plan(copy, plan)["section_properties_reordered"], 0)

    def test_existing_page_number_moves_without_changing_node_or_attributes(self):
        d = Document()
        sp = d.sections[0]._sectPr
        wrong_order(sp)
        pg = sp[-1]
        raw = ET.tostring(pg)
        self.assertEqual(normalize_section_property_order(d), 1)
        self.assertIs(sp.find(qn("w:pgNumType")), pg)
        self.assertEqual(ET.tostring(pg), raw)
        self.assertEqual(names(sp), ["pgSz", "pgMar", "pgNumType", "cols", "docGrid"])
        self.assertEqual(normalize_section_property_order(d), 0)

    def test_only_the_direct_properties_move_and_reference_order_is_stable(self):
        d = Document()
        sp = d.sections[0]._sectPr
        for child in list(sp):
            sp.remove(child)
        refs = [reference(k, i, t) for i, (k, t) in enumerate(
            [(k, t) for t in ("first", "even", "default") for k in reversed(REFS)], 5)]
        props = [node(k) for k in SEQUENCE]
        history = node("sectPr")
        wrong_order(history)
        history.append(node("pgMar"))
        props[-1].append(history)
        for i, p in enumerate(reversed(props)):
            sp.append(p)
            if i < len(refs):
                sp.append(refs[i])
        initial = [(n, ET.tostring(n)) for n in sp]
        self.assertEqual(normalize_section_property_order(d), 1)
        self.assertEqual(list(sp), refs + props)
        for item, raw in initial:
            with self.subTest(tag=item.tag):
                self.assertEqual(ET.tostring(item), raw)
        self.assertEqual(names(history), ["pgNumType", "pgMar"])
        self.assertEqual(normalize_section_property_order(d), 0)

    def test_preserve_existing_keeps_all_page_field_and_story_bytes(self):
        d = four_sections()
        for i, section in enumerate(d.sections):
            section.footer.is_linked_to_previous = False
            p = section.footer.paragraphs[0]
            field = node("fldSimple", instr=" PAGE ")
            r = node("r")
            text = node("t")
            text.text = str(i + 1)
            r.append(text)
            field.append(r)
            p._p.append(field)
            section._sectPr.append(node("pgNumType", fmt="decimal", start=i + 1))
        d.save(self.a)
        plan = compile_section_plan({"page": {"page_number": {"preserve_existing_locations": True}}}, self.a)
        self.assertTrue(plan["valid"], plan.get("findings"))
        self.assertEqual(plan["page_properties_policy"], "preserve_existing")
        execute_section_plan(d, plan)
        d.save(self.b)
        with ZipFile(self.a) as x, ZipFile(self.b) as y:
            self.assertEqual(x.namelist(), y.namelist())
            for n in x.namelist():
                if n.startswith(("word/footer", "word/header", "word/_rels/")):
                    self.assertEqual(x.read(n), y.read(n))
        for i, s in enumerate(Document(self.b).sections):
            self.ordered(s._sectPr)
            self.assertEqual(s._sectPr.find(qn("w:pgNumType")).get(qn("w:start")), str(i + 1))
        self.assertEqual(audit_plan_against_docx(plan, self.b), [])

    def test_duplicate_known_singleton_stops_before_any_section_mutation(self):
        for name in ("pgNumType", "pgSz", "titlePg", "docGrid", "sectPrChange"):
            with self.subTest(name=name):
                d = four_sections()
                wrong_order(d.sections[0]._sectPr)
                sp = d.sections[-1]._sectPr
                if sp.find(qn("w:" + name)) is None:
                    sp.append(node(name))
                sp.append(node(name))
                before = ET.tostring(d._element)
                with self.assertRaisesRegex(ValueError, "section_property_duplicate"):
                    normalize_section_property_order(d)
                self.assertEqual(before, ET.tostring(d._element))

    def test_duplicate_page_number_cannot_disappear_under_an_unnumbered_plan(self):
        d = four_sections()
        d.save(self.a)
        plan = compile_section_plan(policy(), self.a)
        self.assertTrue(plan["valid"])
        wrong_order(d.sections[0]._sectPr)
        wrong_order(d.sections[0]._sectPr)
        initial = ET.tostring(d._element)
        with self.assertRaisesRegex(ValueError, "section_property_duplicate"):
            execute_section_plan(d, plan)
        self.assertEqual(initial, ET.tostring(d._element))

    def test_conflicting_references_must_not_be_reordered_into_apparent_validity(self):
        for ref in REFS:
            with self.subTest(ref=ref):
                d = Document()
                sp = d.sections[0]._sectPr
                sp.extend([reference(ref, 3), reference(ref, 4)])
                before = ET.tostring(sp)
                with self.assertRaisesRegex(ValueError, "section_reference_duplicate"):
                    normalize_section_property_order(d)
                self.assertEqual(before, ET.tostring(sp))

    def test_cannot_move_a_property_across_an_unresolved_extension(self):
        for ns in ("urn:unknown", "http://schemas.openxmlformats.org/markup-compatibility/2006"):
            with self.subTest(ns=ns):
                d = Document()
                sp = d.sections[0]._sectPr
                sp.append(ET.Element("{" + ns + "}AlternateContent"))
                wrong_order(sp)
                before = ET.tostring(sp)
                with self.assertRaisesRegex(ValueError, "section_property_order_unresolved"):
                    normalize_section_property_order(d)
                self.assertEqual(before, ET.tostring(sp))

    def test_unaffected_extensions_and_comments_stay_at_the_same_indices(self):
        d = Document()
        sp = d.sections[0]._sectPr
        ext = ET.Element("{urn:other}pgNumType", hint="keep")
        sp.insert(0, ext)
        mark = ET.Comment("keep")
        sp.insert(4, mark)
        wrong_order(sp)
        self.assertEqual(normalize_section_property_order(d), 1)
        self.assertIs(sp[0], ext)
        self.assertIs(sp[4], mark)
        self.assertEqual(names(sp)[1:], ["pgSz", "pgMar", "pgNumType", "cols", "docGrid"])

    def test_compatibility_report_blocks_invalid_order_read_only(self):
        d = Document()
        wrong_order(d.sections[0]._sectPr)
        d.save(self.a)
        initial = sha(self.a)
        report = ooxml_compatibility.audit_docx(self.a)
        self.assertFalse(report["compatible"])
        self.assertEqual(sha(self.a), initial)
        errors = [f for f in report["findings"] if f["code"] == "section_property_order"]
        self.assertEqual(len(errors), 1, report["findings"])
        self.assertEqual(errors[0]["evidence"]["section"], 0)
        self.assertEqual(errors[0]["evidence"]["actual"][-1], "pgNumType")
        self.assertEqual(errors[0]["evidence"]["expected"][-1], "docGrid")
        normalize_section_property_order(d)
        d.save(self.b)
        fixed = ooxml_compatibility.audit_docx(self.b)
        self.assertNotIn("section_property_order", {f["code"] for f in fixed["findings"]})
        self.assertEqual([f for f in report["findings"] if f not in errors], fixed["findings"])

    def test_compatibility_report_names_duplicate_properties(self):
        d = Document()
        sp = d.sections[0]._sectPr
        sp.append(deepcopy(sp.find(qn("w:docGrid"))))
        d.save(self.a)
        report = ooxml_compatibility.audit_docx(self.a)
        self.assertIn("section_property_duplicate", [f["code"] for f in report["findings"]])

    def test_legacy_section_export_orders_page_setup_and_footnotes(self):
        sp = XML.Element(qn("w:sectPr"))
        keep = [XML.SubElement(sp, qn("w:" + name)) for name in ("cols", "type", "titlePg")]
        postprocess_docx.configure_sectpr(sp, page_fmt="upperRoman", page_start=7,
                                        header_rid="rId8", footer_rid="rId9")
        self.ordered(sp)
        self.assertEqual(names(sp), ["headerReference", "footerReference", "footnotePr", "type",
                                     "pgSz", "pgMar", "pgNumType", "cols", "titlePg", "docGrid"])
        self.assertEqual(names(sp.find(qn("w:footnotePr"))), ["numFmt", "numRestart"])
        self.assertTrue(all(el in list(sp) for el in keep))
        pg = sp.find(qn("w:pgNumType"))
        self.assertEqual((pg.get(qn("w:fmt")), pg.get(qn("w:start"))), ("upperRoman", "7"))
        before = XML.tostring(sp)
        postprocess_docx.configure_sectpr(sp, page_fmt="upperRoman", page_start=7,
                                        header_rid="rId8", footer_rid="rId9")
        self.assertEqual(XML.tostring(sp), before)

    def test_footnote_start_and_separator_ids_survive_the_settings_writer(self):
        props = XML.Element(qn("w:footnotePr"))
        for name in ("pos", "numStart", "footnote", "footnote"):
            el = XML.SubElement(props, qn("w:" + name))
            el.set(qn("w:id" if name == "footnote" else "w:val"), str(len(props)))
        markers = list(props)
        postprocess_docx.configure_footnote_pr(props)
        self.assertEqual(names(props), ["pos", "numFmt", "numStart", "numRestart", "footnote", "footnote"])
        self.assertEqual([p for p in props if p in markers], markers)

    def test_conditional_numbering_cannot_be_overlaid_with_a_second_definition(self):
        d = four_sections()
        d.save(self.a)
        plan = compile_section_plan(policy(), self.a)
        self.assertTrue(plan["valid"])
        ns = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
        holder = ET.Element(ns + "AlternateContent")
        for branch in ("Choice", "Fallback"):
            part = ET.SubElement(holder, ns + branch)
            if branch == "Choice":
                part.set("Requires", "w14")
            part.append(node("pgNumType", fmt="decimal", start="4"))
        d.sections[2]._sectPr.insert(2, holder)
        original = ET.tostring(d._element)
        with self.assertRaisesRegex(ValueError, "section_property_order_unresolved"):
            execute_section_plan(d, plan)
        self.assertEqual(ET.tostring(d._element), original)

    def test_existing_rebuild_operation_cannot_silently_remove_one_of_two_numbering_nodes(self):
        d = Document()
        sp = d.sections[0]._sectPr
        wrong_order(sp)
        wrong_order(sp)
        original = ET.tostring(sp)
        with self.assertRaisesRegex(ValueError, "section_property_duplicate"):
            rebuild_tju_sections.set_page_number(d.sections[0], None)
        self.assertEqual(ET.tostring(sp), original)

    def _compatibility_edition(self, compiled):
        # Use only anonymous profile metadata. Execute the real writer, audit,
        # manifest and fixed-block checks.
        from unittest.mock import patch
        import compatibility_builder as build
        profile = self.a.with_suffix(".json")
        manifest = self.b.with_suffix(".json")
        with patch.object(build, "compile_profile", return_value=compiled), \
                patch.object(build, "load_profile", return_value={"profile_id": "anonymous"}):
            return build.build_compatibility_edition(profile, self.b, manifest, source=self.a)

    def test_compatibility_output_orders_sections_and_remains_pending_native_render(self):
        d = four_sections()
        for section in list(d.sections)[1:]:
            wrong_order(section._sectPr)
        d.save(self.a)
        initial = sha(self.a)
        report = self._compatibility_edition({})
        self.assertEqual(sha(self.a), initial)
        self.assertEqual(report["transformations"]["section_properties_reordered"], 3)
        self.assertTrue(report["compatibility_editing_edition"]["static_compatibility_passed"])
        self.assertEqual(report["word_finalization"]["status"], "pending_trusted_word_render")
        self.assertFalse(report["word_finalization"]["submission_ready"])
        for section in Document(self.b).sections:
            self.ordered(section._sectPr)

    def test_fixed_declaration_paragraph_is_protected_from_section_reordering(self):
        d = four_sections()
        wrong_order(d.sections[0]._sectPr)
        d.save(self.a)
        initial = sha(self.a)
        with ZipFile(self.a) as z:
            tree = ET.fromstring(z.read("word/document.xml"))
        p = next(el for el in tree.iter(qn("w:p")) if el.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None)
        required = sha256(ET.tostring(p, method="c14n")).hexdigest()
        compiled = {"fixed_text_evidence": {"fixed": {
            "required": True, "locators": [{"ooxml_sha256": required}]}}}
        with self.assertRaisesRegex(ValueError, "would alter fixed declaration block"):
            self._compatibility_edition(compiled)
        self.assertFalse(self.b.exists())
        self.assertFalse(self.b.with_suffix(".json").exists())
        self.assertEqual(sha(self.a), initial)

    def test_existing_rebuild_path_keeps_policy_while_ordering_the_elements(self):
        d = Document()
        s = d.sections[0]
        sp = s._sectPr
        sp.append(reference("footerReference", 17))
        sp.append(node("footnotePr"))
        rebuild_tju_sections.set_section_type(s, "oddPage")
        rebuild_tju_sections.set_page_number(s, "decimal", 25)
        rebuild_tju_sections.normalize_refs(d)
        self.ordered(sp)
        self.assertEqual(sp.find(qn("w:type")).get(qn("w:val")), "oddPage")
        self.assertEqual(sp.find(qn("w:pgNumType")).get(qn("w:start")), "25")
        self.assertEqual(sp[0].get(qn("r:id")), "rId17")
