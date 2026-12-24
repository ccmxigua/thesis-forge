"""R2b independent synthetic regressions: styles, case-sensitive format, ink."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from tests.test_native_toc_folio_gate import node, field, docfile, pdffile
from native_toc_folio_gate import audit_toc_folios


class RedTeamFolio(unittest.TestCase):
    def paths(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        return Path(td.name)/"synthetic.docx",Path(td.name)/"synthetic.pdf"

    def test_unbound_contents_style_id_name_and_inheritance(self):
        for kind in ("direct","name","inherited"):
            with self.subTest(kind=kind):
                d,p=self.paths();docfile(d,page="8");pdffile(p,displayed="8")
                doc=Document(d)
                row=doc.add_paragraph("Stale section 99")
                if kind=="direct":
                    row._p.get_or_add_pPr().append(node("pStyle",val="Contents1"))
                else:
                    style=doc.styles.add_style("Contents 1",WD_STYLE_TYPE.PARAGRAPH)
                    style.element.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId","IndependentOpaqueId")
                    if kind=="inherited":
                        derived=doc.styles.add_style("Opaque derived",WD_STYLE_TYPE.PARAGRAPH)
                        derived.base_style=style;style=derived
                    row.style=style
                doc.save(d)
                with fitz.open(p) as pdf:
                    pdf[0].insert_text((72,190),"Stale section ........ 99")
                    pdf.saveIncr()
                result=audit_toc_folios(d,p)
                self.assertEqual(result["status"],"hold",result)
                self.assertIn("toc_styled_row_outside_field",[f["code"] for f in result["findings"]])

    def test_roman_switch_case_overrides_source_format(self):
        for switch,label in (("roman","iv"),("ROMAN","IV"),("","iv")):
            with self.subTest(switch=switch,label=label):
                d,p=self.paths();docfile(d,page=label);pdffile(p,displayed=label,footer=label)
                doc=Document(d)
                doc.sections[0]._sectPr.append(node("pgNumType",fmt="lowerRoman",start="1"))
                footer=doc.sections[0].footer.paragraphs[0];footer.clear()
                field(footer," PAGE "+(" \\* "+switch if switch else ""),label)
                doc.save(d)
                result=audit_toc_folios(d,p)
                self.assertEqual(result["status"],"verified",result)

    def test_unknown_mixed_roman_switch_holds_and_arabic_switch_overrides(self):
        for switch,label,expected in (("Roman","IV","hold"),("Arabic","8","verified")):
            with self.subTest(switch=switch):
                d,p=self.paths();docfile(d,page=label);pdffile(p,displayed=label,footer=label)
                doc=Document(d)
                doc.sections[0]._sectPr.append(node("pgNumType",fmt="lowerRoman",start="1"))
                footer=doc.sections[0].footer.paragraphs[0];footer.clear()
                field(footer," PAGE \\* "+switch,label);doc.save(d)
                self.assertEqual(audit_toc_folios(d,p)["status"],expected)

    def test_shared_style_classifier_recognizes_titles_without_row_mutation(self):
        from toc_refresh import toc_style_kind,toc_style_definitions,toc_result_paragraphs
        from dual_native_release import _docx_layout
        d,p=self.paths();doc=Document()
        title=doc.add_paragraph("Contents")
        title._p.get_or_add_pPr().append(node("pStyle",val="ContentsHeading"))
        row=doc.add_paragraph("Entry 8")
        style=doc.styles.add_style("Contents 1",WD_STYLE_TYPE.PARAGRAPH)
        style.element.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId","OpaqueId")
        row.style=style;doc.save(d)
        defs=toc_style_definitions(doc.styles.element)
        self.assertEqual(toc_style_kind("ContentsHeading",defs),"heading")
        self.assertEqual(toc_style_kind("OpaqueId",defs),"row")
        self.assertIn(row._p,toc_result_paragraphs(doc))
        self.assertNotIn(title._p,toc_result_paragraphs(doc))
        self.assertIn("toc",_docx_layout(d))

    def test_overpainted_glyph_holds(self):
        d,p=self.paths();docfile(d,page="8");pdffile(p,displayed="8")
        with fitz.open(p) as pdf:
            pdf[7].draw_rect(fitz.Rect(70,140,180,170),color=None,fill=(1,1,1),overlay=True)
            pdf.saveIncr()
        result=audit_toc_folios(d,p)
        self.assertEqual(result["status"],"hold",result)
        self.assertIn("toc_pdf_ink_overpaint_unresolved",[f["code"] for f in result["findings"]])

    def test_white_on_white_rejected_but_white_on_dark_not_misclassified(self):
        for region,dark in (("title",False),("footer",False),("title",True),("footer",True)):
            with self.subTest(region=region,dark=dark):
                d,p=self.paths();docfile(d,page="8")
                pdf=fitz.open()
                for i in range(1,9):
                    page=pdf.new_page(width=612,height=792)
                    if i==1:
                        page.insert_text((72,120),"CONTENTS");page.insert_text((72,155),"Afterword ........ 8")
                    elif i==8:
                        if region=="title" and dark:page.draw_rect(fitz.Rect(65,140,180,170),color=None,fill=(0,0,0))
                        page.insert_text((72,160),"Afterword",color=(1,1,1) if region=="title" else (0,0,0))
                    else:
                        if i==2:page.insert_text((72,120),"Body start")
                        page.insert_text((72,160),f"Unrelated page {i}")
                    if i==8 and region=="footer" and dark:page.draw_rect(fitz.Rect(290,740,320,770),color=None,fill=(0,0,0))
                    page.insert_text((300,760),str(i),color=(1,1,1) if i==8 and region=="footer" else (0,0,0))
                pdf[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,250,160),
                                    "page":7,"to":fitz.Point(72,155)})
                pdf.save(p);pdf.close()
                result=audit_toc_folios(d,p)
                self.assertEqual(result["status"],"verified" if dark else "hold",result)
