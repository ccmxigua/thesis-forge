"""Anonymous section variants and source-story red-team fixtures, no native claims."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches
from docx.oxml.ns import qn
from tests.test_native_toc_folio_gate import node, field
from native_toc_folio_gate import audit_toc_folios


def section_doc(path, *, unsafe=None):
    d=Document()
    d.add_paragraph("Anonymous unnumbered cover")
    d.add_section(WD_SECTION_START.NEW_PAGE)
    d.add_paragraph("CONTENTS")
    p=d.add_paragraph(); field(p,' TOC \\o "1-3" \\h ')
    for title,label,anchor in (("Abstract","II","abstract"),("Chapter one","1","chapter")):
        p=d.add_paragraph()
        field(p," HYPERLINK \\l "+anchor)
        p.add_run(title); p.add_run().add_tab()
        field(p," PAGEREF "+anchor+" \\h ",label)
        p.add_run()._r.append(node("fldChar",fldCharType="end"))
    p.add_run()._r.append(node("fldChar",fldCharType="end"))
    heading=d.add_heading("Abstract",1)
    heading._p.insert(1,node("bookmarkStart",name="abstract",id="1"))
    heading._p.append(node("bookmarkEnd",id="1"))
    d.add_section(WD_SECTION_START.CONTINUOUS if unsafe=="continuous" else WD_SECTION_START.NEW_PAGE)
    heading=d.add_heading("Chapter one",1)
    heading._p.insert(1,node("bookmarkStart",name="chapter",id="2"))
    heading._p.append(node("bookmarkEnd",id="2"))
    d.sections[0].footer_distance=Inches(0)
    d.settings.odd_and_even_pages_header_footer=True
    for idx in (1,2):
        sec=d.sections[idx]
        sec.top_margin=Inches(.9 if idx==1 else .8)
        sec.bottom_margin=Inches(1 if idx==1 else .85)
        sec.footer_distance=Inches(.5 if idx==1 else .45)
        sec.different_first_page_header_footer=True
        sec._sectPr.append(node("pgNumType",fmt="upperRoman" if idx==1 else "decimal",start="1"))
        for footer,alignment in ((sec.footer,WD_ALIGN_PARAGRAPH.CENTER),(sec.first_page_footer,WD_ALIGN_PARAGRAPH.RIGHT),
                                 (sec.even_page_footer,WD_ALIGN_PARAGRAPH.LEFT)):
            footer.is_linked_to_previous=False
            footer.paragraphs[0].alignment=alignment
            field(footer.paragraphs[0]," PAGE ","I")
        if unsafe=="blank_first" and idx==2:
            sec.first_page_footer.paragraphs[0].clear()
        if unsafe=="different_switch" and idx==2:
            sec.even_page_footer.paragraphs[0].clear()
            field(sec.even_page_footer.paragraphs[0]," PAGE \\* ROMAN ","I")
        if unsafe=="hidden_page" and idx==2:
            sec.first_page_footer.paragraphs[0].runs[0].font.hidden=True
        if unsafe=="overlap" and idx==2:
            sec.footer_distance=Inches(1.2)
    d.save(path)


def section_pdf(path, *, wrong_footer=False, same_page=False, reverse_sections=False, duplicate_title=False):
    d=fitz.open()
    for i in range(4):
        p=d.new_page(width=612,height=792)
        if i==0:p.insert_text((72,160),"Anonymous unnumbered cover")
        elif i==1:
            p.insert_text((72,120),"CONTENTS")
            p.insert_text((72,155),"Abstract ........ II")
            p.insert_text((72,190),"Chapter one ........ 1")
            p.insert_text((300,758),"I")
        elif i==2:
            p.insert_text((72,160),"Chapter one" if reverse_sections else "Abstract")
            p.insert_text((510 if reverse_sections else 70,758),"1" if reverse_sections else "II")
            if same_page: p.insert_text((72,300),"Chapter one")
        elif not same_page:
            p.insert_text((72,160),"Abstract" if reverse_sections else "Chapter one")
            p.insert_text((70 if reverse_sections else 510,758),"II" if reverse_sections else "2" if wrong_footer else "1")
            if duplicate_title: p.insert_text((72,300),"Abstract")
    d[1].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,250,160),"page":3 if reverse_sections else 2,"to":fitz.Point(72,155)})
    d[1].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,175,250,195),"page":2 if same_page or reverse_sections else 3,
                      "to":fitz.Point(72,295 if same_page else 155)})
    d.save(path);d.close()


class SourceSections(unittest.TestCase):
    def run_case(self,unsafe=None,**pdf):
        with tempfile.TemporaryDirectory() as td:
            doc,p=Path(td)/"synthetic.docx",Path(td)/"synthetic.pdf"
            section_doc(doc,unsafe=unsafe);section_pdf(p,**pdf)
            return audit_toc_folios(doc,p)

    def test_blank_cover_roman_arabic_and_equivalent_footer_variants(self):
        result=self.run_case()
        self.assertEqual(result["status"],"verified",result)
        self.assertEqual([r["target_footer"] for r in result["rows"]],["II","1"])
        self.assertEqual([r["target_section_index"] for r in result["rows"]],[1,2])
        self.assertFalse(result["native_verified"])

    def test_wrong_actual_footer_still_holds(self):
        result=self.run_case(wrong_footer=True)
        self.assertEqual(result["status"],"hold")
        self.assertIn("toc_visible_footer_mismatch",[f["code"] for f in result["findings"]])

    def test_ambiguous_page_variant_and_overlap_hold(self):
        for bad in ("blank_first","different_switch","overlap","continuous","hidden_page"):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_case(unsafe=bad)["status"],"hold")
        self.assertEqual(self.run_case(same_page=True)["status"],"hold")
        result=self.run_case(reverse_sections=True)
        self.assertEqual(result["status"],"hold")
        # Reversed chapters make the only Chapter one text land INSIDE the
        # proved directory range (p3, while Abstract terminates it at p4).
        # The stronger R2d body-target exclusion rejects it before the old
        # section-order comparison; the erroneous candidate still HOLDs.
        self.assertIn("toc_rendered_target_title_unresolved",[f["code"] for f in result["findings"]])
        self.assertTrue(any(region["physical_page"]==3 for scope in result["toc_scope_bindings"] for region in scope["regions"]))
        self.assertEqual(self.run_case(duplicate_title=True)["status"],"hold")

    def test_unbound_styled_row_with_existing_toc_holds(self):
        with tempfile.TemporaryDirectory() as td:
            doc,p=Path(td)/"synthetic.docx",Path(td)/"synthetic.pdf"
            section_doc(doc);section_pdf(p)
            d=Document(doc)
            row=d.add_paragraph("Unbound stale row 7")
            row._p.get_or_add_pPr().append(node("pStyle",val="TOC1"))
            d.save(doc)
            result=audit_toc_folios(doc,p)
            self.assertEqual(result["status"],"hold")
            self.assertIn("toc_styled_row_outside_field",[f["code"] for f in result["findings"]])

    def test_toc_other_story_or_static_gallery_not_na(self):
        with tempfile.TemporaryDirectory() as td:
            doc,p=Path(td)/"synthetic.docx",Path(td)/"synthetic.pdf"
            section_pdf(p)
            for kind in ("header_complex","footer_simple","gallery_without_field","body_simple","textbox_complex"):
                d=Document();d.add_paragraph("Synthetic body")
                if kind=="header_complex":
                    field(d.sections[0].header.paragraphs[0],' TOC \\o "1-3" \\h ',"synthetic cache")
                elif kind=="footer_simple":
                    d.sections[0].footer.paragraphs[0]._p.append(node("fldSimple",instr="TOC"))
                elif kind=="body_simple":
                    d.paragraphs[0]._p.append(node("fldSimple",instr="TOC"))
                elif kind=="textbox_complex":
                    box=node("txbxContent");p=d.add_paragraph()
                    field(p,' TOC \\o "1-3" \\h ',"synthetic cache")
                    box.append(p._p);d.paragraphs[0]._p.append(box)
                else:
                    sdt=node("sdt"); props=node("sdtPr"); part=node("docPartObj")
                    part.append(node("docPartGallery",val="Table of Contents"));props.append(part)
                    sdt.append(props);sdt.append(node("sdtContent"));d._element.body.insert(0,sdt)
                d.save(doc)
                with self.subTest(kind=kind):
                    self.assertEqual(audit_toc_folios(doc,p)["status"],"hold")
