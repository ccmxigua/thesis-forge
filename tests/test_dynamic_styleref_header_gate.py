"""Synthetic DOCX and actual PDF geometry; no native receipt or user paper."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.style import WD_STYLE_TYPE
from docx.shared import Inches
from tests.test_native_toc_folio_gate import field, node


def source(path, *, multi=False, last=False, missing=False, variants=False,
           variant_diff=False, overlap=False, complicated=False, continuation=False,
           duplicate_source=False, custom=False):
    d=Document();d.add_paragraph("Anonymous cover")
    if custom:d.styles.add_style("Anonymous chapter",WD_STYLE_TYPE.PARAGRAPH)
    def heading(title):
        if custom:d.add_paragraph(title,style="Anonymous chapter")
        else:d.add_heading(title,1)
    d.add_section(WD_SECTION_START.NEW_PAGE)
    heading("Chapter one")
    if multi:heading("Chapter one later")
    if duplicate_source:heading("Chapter one")
    d.add_paragraph("Anonymous supporting paragraph")
    if continuation:
        for page in (3,4):d.add_paragraph(f"Anonymous body on physical page {page}")
    d.add_section(WD_SECTION_START.NEW_PAGE)
    heading("Chapter two")
    if continuation:
        for page in (6,7):d.add_paragraph(f"Anonymous body on physical page {page}")
        d.add_section(WD_SECTION_START.NEW_PAGE); heading("Afterword")
    if variants: d.settings.odd_and_even_pages_header_footer=True
    for i in range(1,len(d.sections)):
        sec=d.sections[i]
        sec.header_distance=Inches(1.1 if overlap and i==1 else .4)
        sec.different_first_page_header_footer=variants
        variants_to_set=[sec.header]
        if variants: variants_to_set += [sec.first_page_header,sec.even_page_header]
        for j,header in enumerate(variants_to_set):
            header.is_linked_to_previous=False
            p=header.paragraphs[0]
            if missing and i==1:
                p.add_run("Afterword")
                continue
            code=' STYLEREF "Anonymous chapter" \\* MERGEFORMAT ' if custom else ' STYLEREF 1 '
            if custom:p.add_run("Heading: ")
            if last:code+=' \\l '
            if complicated:code+=' \\n '
            if variant_diff and i==1 and j==1:code+=' \\l '
            field(p,code,"Afterword") # stale cache intentionally ignored
    d.save(path)


def rendered(path, *, wrong=False, multi=False,last=False,hidden=False,overpaint=False,
             duplicate_pdf=False,continuation=False,wrong_first_last=False,no_header=False,custom=False,white_header=False,white_body=False,wrong_continuation=False,unbound_continuation=False,missing_heading=False,boundary_extra=False,swap_body_anchors=False):
    d=fitz.open()
    n=8 if continuation else 3
    for i in range(n):
        p=d.new_page(width=612,height=792)
        if i==0:
            p.insert_text((72,160),"Anonymous cover")
            continue
        if continuation:
            heading={1:"Chapter one",4:"Chapter two",7:"Afterword"}.get(i)
        else:heading={1:"Chapter one",2:"Chapter two"}.get(i)
        if missing_heading and i==4:heading=None
        if boundary_extra and i==4:p.insert_text((72,120),"Unexpected body before chapter boundary")
        if heading:p.insert_text((72,160),heading,color=(1,1,1) if white_body and i==1 else (0,0,0))
        if multi and i==1:p.insert_text((72,300),"Chapter one later")
        if duplicate_pdf and i==2:p.insert_text((72,360),"Chapter one")
        body_page=(4 if i==2 else 3 if i==3 else i+1) if swap_body_anchors else i+1
        p.insert_text((72,400),"Unbound continuation" if unbound_continuation and i==2 else f"Anonymous body on physical page {body_page}")
        value=heading or ("Chapter one" if i<4 else "Chapter two")
        if multi and i==1 and (last != wrong_first_last):value="Chapter one later"
        if continuation and multi and i in (2,3):value="Chapter one later"
        if wrong and i==1:value="Afterword"
        if wrong_continuation and i==2:value="Afterword"
        if custom:value="Heading: "+value
        if not no_header:
            p.insert_text((72,44),value,render_mode=3 if hidden and i==1 else 0,
                          color=(1,1,1) if white_header and i==1 else (0,0,0))
        if overpaint and i==1:
            p.draw_rect(fitz.Rect(70,25,220,50),color=None,fill=(1,1,1),overlay=True)
    d.save(path);d.close()


class DynamicHeaderTests(unittest.TestCase):
    def case(self,source_args=None,pdf_args=None):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            source(d,**(source_args or {}));rendered(p,**(pdf_args or {}))
            from dynamic_styleref_header_gate import audit_styleref_headers
            return audit_styleref_headers(d,p,require_dynamic=True)

    def test_legal_chapters_and_equivalent_variants(self):
        result=self.case({"variants":True})
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual([row["expected_header"] for row in result["pages"] if row["status"]=="verified"],["Chapter one","Chapter two"])
        self.assertFalse(result["native_verified"])
        self.assertFalse(result["submission_ready"])

    def test_named_custom_style_with_fixed_prefix_and_mergeformat(self):
        result=self.case({"custom":True},{"custom":True})
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual(result["pages"][1]["actual_header"],"Heading: Chapter one")

    def test_eight_page_actual_wrong_afterword_and_verified_continuations(self):
        result=self.case({"continuation":True},{"continuation":True,"wrong":True})
        self.assertEqual(result["status"],"hold")
        self.assertIn("styleref_header_text_mismatch",[x["code"] for x in result["findings"]])
        self.assertTrue(all(result["pages"][n-1]["status"]=="verified" for n in (3,4,6,7)))
        self.assertTrue(all(result["pages"][n-1]["search_path"]=="preceding_last" for n in (3,4,6,7)))
        wrong=next(row for row in result["pages"] if row["physical_page"]==2)
        self.assertEqual((wrong["expected_header"],wrong["actual_header"]),("Chapter one","Afterword"))

    def test_default_first_and_l_last_on_same_page(self):
        for last in (False,True):
            with self.subTest(last=last):
                r=self.case({"multi":True,"last":last},{"multi":True,"last":last})
                self.assertEqual(r["status"],"verified",r)
                expected="Chapter one later" if last else "Chapter one"
                self.assertEqual(r["pages"][1]["expected_header"],expected)
                wrong=self.case({"multi":True,"last":last},{"multi":True,"last":last,"wrong_first_last":True})
                self.assertEqual(wrong["status"],"hold")
                self.assertIn("styleref_header_text_mismatch",[x["code"] for x in wrong["findings"]])

    def test_missing_or_complex_field_variant_and_geometry_hold(self):
        for arg in ({"missing":True},{"variants":True,"variant_diff":True},{"overlap":True},
                    {"complicated":True},{"duplicate_source":True}):
            with self.subTest(arg=arg):
                self.assertEqual(self.case(arg)["status"],"hold")

    def test_visible_header_and_unique_target_required(self):
        for arg in ({"hidden":True},{"overpaint":True},{"duplicate_pdf":True},{"no_header":True},{"white_header":True},{"white_body":True}):
            with self.subTest(arg=arg):
                self.assertEqual(self.case(pdf_args=arg)["status"],"hold")
