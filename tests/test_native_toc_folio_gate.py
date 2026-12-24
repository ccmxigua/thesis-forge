"""Synthetic PDF/DOCX fixture only; no native receipts or editor claims."""
import sys
import tempfile
import unittest
from pathlib import Path

import fitz
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def node(tag, **attrs):
    item = OxmlElement("w:" + tag)
    for key, val in attrs.items():
        item.set(qn("w:" + key), val)
    return item


def field(p, code, cache=None):
    p.add_run()._r.append(node("fldChar", fldCharType="begin"))
    instr = node("instrText")
    instr.text = code
    p.add_run()._r.append(instr)
    p.add_run()._r.append(node("fldChar", fldCharType="separate"))
    if cache is not None:
        p.add_run(cache)
        p.add_run()._r.append(node("fldChar", fldCharType="end"))


def docfile(path, page="12", *, markup=False, second=None, bad_anchor=False, same_page=False):
    d = Document()
    d.add_paragraph("CONTENTS")
    p = d.add_paragraph()
    field(p, ' TOC \\o "1-3" \\h ')
    rows = [("Afterword", page, "a")]
    if second is not None:
        rows.append(("Other chapter", second, "b"))
    for title, label, anchor in rows:
        p = d.add_paragraph()
        if markup:
            link = node("hyperlink", anchor=anchor)
            p._p.append(link)
            r = node("r")
            t = node("t"); t.text = title; r.append(t); link.append(r)
            r = node("r"); r.append(node("tab")); link.append(r)
            r = node("r"); t = node("t"); t.text = label; r.append(t); link.append(r)
        else:
            field(p, " HYPERLINK \\l " + anchor)
            p.add_run(title)
            p.add_run().add_tab()
            field(p, " PAGEREF " + ("bad" if bad_anchor else anchor) + " \\h ", label)
            p.add_run()._r.append(node("fldChar", fldCharType="end"))
    p.add_run()._r.append(node("fldChar", fldCharType="end"))
    d.add_heading("Body start",1)
    for i, (title, _, anchor) in enumerate(rows):
        if i and not same_page:
            section=d.add_section(WD_SECTION_START.NEW_PAGE)
            section._sectPr.append(node("pgNumType", fmt="decimal" if second.isdigit() else "upperRoman", start="4"))
        heading = d.add_heading(title, 1)
        heading._p.insert(1, node("bookmarkStart", name=anchor, id=str(i+1)))
        heading._p.append(node("bookmarkEnd", id=str(i+1)))
    if second is not None:
        d.sections[0]._sectPr.append(node("pgNumType", fmt="decimal" if second.isdigit() else "upperRoman", start="4"))
    field(d.sections[0].footer.paragraphs[0], " PAGE ", "I")
    d.save(path)


def pdffile(path, displayed="12", footer="8", *, target_title="Afterword",
            wrong_page=False, missing_link=False, duplicate_title=False,
            duplicate_footer=False, second=None, split_links=False, wrong_target_point=False, same_page=False, extra_goto=False, hidden_footer=False):
    d = fitz.open()
    p = d.new_page(width=612, height=792)
    p.insert_text((72,120),"CONTENTS")
    p.insert_text((72,155),f"Afterword ........ {displayed}")
    if second is not None:
        p.insert_text((72,190),f"Other chapter ........ {second}")
    for i in range(2, 9):
        p = d.new_page(width=612, height=792)
        first_page = 7 if second is not None and not same_page else 8
        title = (target_title if i == first_page else "Other chapter" if i == 8 and second is not None else
                 "Afterword" if duplicate_title and i == 3 else f"Unrelated page {i}")
        if i==2:p.insert_text((72,120),"Body start")
        p.insert_text((72,160),title)
        p.insert_text((72,220),f"Synthetic body paragraph {i}.")
        if same_page and i == 8:
            p.insert_text((72,300),"Other chapter")
        token=footer if i==8 or (i==7 and (second is not None or wrong_page)) else str(i)
        p.insert_text((300,760),token,fontname="china-s" if not token.isascii() else "helv",
                      render_mode=3 if hidden_footer and i==8 else 0)
        if duplicate_footer and i == 8:
            p.insert_text((400,760),"9")
    if not missing_link:
        page = 6 if wrong_page or (second is not None and not same_page) else 7
        to = fitz.Point(72,220 if wrong_target_point else 155)
        if split_links:
            words=d[0].get_text("words")
            pieces=[w for w in words if w[4] in ("Afterword",displayed)]
            for w in pieces:
                d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(*w[:4]),"page":page,"to":to})
        else:
            d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,250,160),"page":page,"to":to})
    if second is not None:
        d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,175,250,195),"page":7,"to":fitz.Point(72,295 if same_page else 155)})
    if extra_goto:
        d[0].insert_text((72,225),"Unattributed extra row 8")
        d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,210,250,230),"page":7,"to":fitz.Point(72,155)})
    d.save(path); d.close()


class NativeTocFolioGateTests(unittest.TestCase):
    def run_case(self, doc_args=None, pdf_args=None):
        with tempfile.TemporaryDirectory() as td:
            doc, pdf = Path(td)/"synthetic.docx", Path(td)/"synthetic.pdf"
            docfile(doc, **(doc_args or {})); pdffile(pdf, **(pdf_args or {}))
            # A standalone deterministic validator; not an editor receipt.
            from native_toc_folio_gate import audit_toc_folios
            return audit_toc_folios(doc, pdf)

    def test_reproduced_wrong_printed_folio_holds(self):
        result = self.run_case()
        self.assertEqual(result["status"], "hold")
        self.assertIn("toc_visible_footer_mismatch", [f["code"] for f in result["findings"]])
        self.assertEqual(result["rows"][0]["printed_folio"],"12")
        self.assertEqual(result["rows"][0]["target_footer"],"8")

    def test_valid_arabic_and_split_link(self):
        for split in (False,True):
            with self.subTest(split=split):
                result=self.run_case({"page":"8"},{"displayed":"8","split_links":split})
                self.assertEqual(result["status"],"verified",result)
                self.assertFalse(result["native_verified"])
                self.assertFalse(result["submission_ready"])

    def test_valid_roman_and_same_folio_reset(self):
        result=self.run_case({"page":"IV","markup":True,"second":"IV"},
                             {"displayed":"IV","footer":"IV","second":"IV"})
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual(sorted(r["target_physical_page"] for r in result["rows"]),[7,8])

    def test_two_headings_on_same_physical_page(self):
        result=self.run_case({"page":"8","second":"8","same_page":True},
                             {"displayed":"8","footer":"8","second":"8","same_page":True})
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual([r["target_physical_page"] for r in result["rows"]],[8,8])
        self.assertNotEqual(result["rows"][0]["target_rect"],result["rows"][1]["target_rect"])

    def test_chinese_or_unsupported_visible_footer_is_hold(self):
        result=self.run_case({"page":"8"},{"displayed":"8","footer":"八"})
        self.assertEqual(result["status"],"hold")
        self.assertIn("toc_target_visible_footer_unresolved",[x["code"] for x in result["findings"]])

    def test_wrong_page_even_same_footer(self):
        result=self.run_case({"page":"8"},{"displayed":"8","wrong_page":True})
        self.assertEqual(result["status"],"hold")

    def test_wrong_target_point_even_correct_page(self):
        self.assertEqual(self.run_case({"page":"8"},{"displayed":"8","wrong_target_point":True})["status"],"hold")

    def test_missing_or_ambiguous_evidence_holds(self):
        for arg in ({"missing_link":True},{"duplicate_title":True},{"duplicate_footer":True},
                    {"target_title":"Wrong title"},{"extra_goto":True},{"hidden_footer":True}):
            with self.subTest(arg=arg):
                self.assertEqual(self.run_case({"page":"8"},{"displayed":"8",**arg})["status"],"hold")

    def test_mismatched_source_anchor_holds(self):
        self.assertEqual(self.run_case({"bad_anchor":True})["status"],"hold")

    def test_formal_mechanical_gate_requires_verified_actual_rows_and_hashes(self):
        from dual_native_release import _mechanical_toc_evidence, file_record
        with tempfile.TemporaryDirectory() as td:
            doc, pdf = Path(td)/"synthetic.docx", Path(td)/"synthetic.pdf"
            docfile(doc); pdffile(pdf)
            layout = {"toc":{"status":"passed"}}  # claim alone cannot override mismatch
            with self.assertRaisesRegex(ValueError,"toc_visible_footer_mismatch"):
                _mechanical_toc_evidence(doc,pdf,layout,file_record(doc),file_record(pdf))
            docfile(doc,page="8"); pdffile(pdf,displayed="8")
            result=_mechanical_toc_evidence(doc,pdf,layout,file_record(doc),file_record(pdf))
            self.assertFalse(result["native_verified"])
            with self.assertRaisesRegex(ValueError,"artifact hash differs"):
                _mechanical_toc_evidence(doc,pdf,layout,{"sha256":"0"*64},file_record(pdf))
            Document().save(doc)
            with self.assertRaisesRegex(ValueError,"lacks a bound serialized TOC"):
                _mechanical_toc_evidence(doc,pdf,layout,file_record(doc),file_record(pdf))

    def test_pdf_display_disagrees_with_bound_cache(self):
        self.assertEqual(self.run_case({"page":"7"},{"displayed":"8"})["status"],"hold")


if __name__=="__main__":
    unittest.main()
