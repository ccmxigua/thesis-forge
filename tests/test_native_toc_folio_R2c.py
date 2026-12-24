"""Actual anonymous RED/GREEN for mixed TOC rows and per-span overpaint."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from tests.test_native_toc_folio_gate import docfile,pdffile,node,field
from native_toc_folio_gate import audit_toc_folios


def pdf_case(path, *, split=False, covered=False, stale=False, normal_body=False, other_directory=False, dark_split=False):
    d=fitz.open()
    for i in range(1,9):
        p=d.new_page(width=612,height=792)
        if i==1:
            p.insert_text((72,120),"CONTENTS")
            p.insert_text((72,155),"Afterword ........ 8")
            if stale:p.insert_text((72,190),"Stale section ........ 99")
            if normal_body:
                p.insert_text((72,205),"Body start")
                p.insert_text((72,230),"Ordinary body discusses topic 99.")
            if other_directory:
                p.insert_text((72,185),"List of figures")
                p.insert_text((72,215),"Figure A1 ........ 8")
        elif i==8 and split:
            if dark_split:p.draw_rect(fitz.Rect(65,140,130,170),fill=(0,0,0),color=None)
            color=(1,1,1) if dark_split else (0,0,0)
            p.insert_text((72,160),"After",color=color)
            if covered:p.draw_rect(fitz.Rect(70,140,95.15,170),fill=(0,0,0) if dark_split else (1,1,1),color=None)
            p.insert_text((95.23199,160),"word",color=color)
        else:
            if i==2 and not normal_body:p.insert_text((72,120),"Body start")
            p.insert_text((72,160),"Afterword" if i==8 else f"Unrelated page {i}")
        if i==8 and other_directory:p.insert_text((72,250),"Figure A1")
        p.insert_text((300,760),str(i))
    d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,250,160),"page":7,"to":fitz.Point(72,155)})
    if other_directory:d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,200,250,220),"page":7,"to":fitz.Point(72,245)})
    d.save(path);d.close()


class R2cCoverage(unittest.TestCase):
    def case(self, *, styled=False, mixed=False, split=False, covered=False, stale=False, normal_body=False, other_directory=False, dark_split=False, plain_stale=False):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            docfile(d,page="8")
            doc=Document(d)
            row=doc.paragraphs[2]
            if styled:row._p.get_or_add_pPr().append(node("pStyle",val="Contents1"))
            if mixed:
                row.add_run().add_break()
                row.add_run("Stale section");row.add_run().add_tab();row.add_run("99")
            if plain_stale:
                ext=doc.paragraphs[3].insert_paragraph_before("Stale section")
                ext.add_run().add_tab();ext.add_run("99")
            if other_directory:
                target=doc.paragraphs[3]
                target.insert_paragraph_before("List of figures")
                p0=target.insert_paragraph_before();field(p0,' TOC \\c "Figure" \\h ')
                r=target.insert_paragraph_before()
                field(r," HYPERLINK \\l figure_target ")
                r.add_run("Figure A1");r.add_run().add_tab()
                field(r," PAGEREF figure_target \\h ","8")
                for _ in range(2):r.add_run()._r.append(node("fldChar",fldCharType="end"))
                fig=doc.add_paragraph("Figure A1")
                fig._p.insert(0,node("bookmarkStart",name="figure_target",id="7"))
                fig._p.append(node("bookmarkEnd",id="7"))
            doc.save(d)
            pdf_case(p,split=split,covered=covered,stale=stale,normal_body=normal_body,
                     other_directory=other_directory,dark_split=dark_split)
            return audit_toc_folios(d,p)

    def test_same_paragraph_after_outer_field_end_rejects_text(self):
        r=self.case(styled=True,mixed=True,stale=True)
        self.assertEqual(r["status"],"hold",r)
        self.assertIn("toc_styled_row_outside_field",[f["code"] for f in r["findings"]])
        plain=self.case(mixed=True,stale=True)
        self.assertIn("toc_row_crosses_field_boundary",[f["code"] for f in plain["findings"]])
        # The ordinary field end markers in same paragraph are allowed.
        r=self.case(styled=True)
        self.assertEqual(r["status"],"verified",r)

    def test_adjacent_split_text_is_legal_but_covered_prefix_holds(self):
        r=self.case(split=True)
        self.assertEqual(r["status"],"verified",r)
        for dark in (False,True):
            with self.subTest(dark=dark):
                self.assertEqual(self.case(split=True,dark_split=dark)["status"],"verified")
                r=self.case(split=True,covered=True,dark_split=dark)
                self.assertEqual(r["status"],"hold",r)
                self.assertIn("toc_pdf_ink_overpaint_unresolved",[f["code"] for f in r["findings"]])

    def test_unbound_obvious_index_line_on_contents_pdf_not_ordinary_prose(self):
        r=self.case(stale=True)
        self.assertEqual(r["status"],"hold",r)
        self.assertIn("toc_scope_unattributed_body_row",[f["code"] for f in r["findings"]])
        external=self.case(stale=True,plain_stale=True)
        self.assertIn("toc_scope_termination_source_unresolved",[f["code"] for f in external["findings"]])
        r=self.case(normal_body=True)
        self.assertEqual(r["status"],"verified",r)
        r=self.case(other_directory=True)
        self.assertEqual(r["status"],"verified",r)
        self.assertEqual([row["title"] for row in r["rows"]],["Afterword","Figure A1"])
