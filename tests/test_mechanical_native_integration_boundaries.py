"""Preserve independent prerelease synthetic probes; no native evidence."""
import tempfile
import unittest
from pathlib import Path

import fitz
from docx import Document

from tests.test_native_toc_folio_gate import field, node
from dual_native_release import _mechanical_styleref_evidence, _mechanical_toc_evidence, file_record


class MechanicalIntegrationBoundaryTests(unittest.TestCase):
    def test_explicit_heading1_requires_correct_style_identity(self):
        spec={"roles":{},"requirements":[{"role":"header","properties":{"header_content":
             {"right_field":"styleref_heading_1"}},"applicability":{"status":"conditional","conditions":[
             {"fact":"thesis_profile.unknown_scope","operator":"equals","value":"yes"}]}}]}
        with tempfile.TemporaryDirectory() as td:
            for operand in (2,1):
                with self.subTest(operand=operand):
                    d=Document();d.add_heading("Chapter one",1);d.add_heading("Subsection A",2)
                    displayed="Subsection A" if operand==2 else "Chapter one"
                    field(d.sections[0].header.paragraphs[0],f" STYLEREF {operand} ",displayed)
                    source=Path(td)/f"anonymous-{operand}.docx";d.save(source)
                    f=fitz.open();p=f.new_page(width=612,height=792)
                    p.insert_text((72,44),displayed)
                    p.insert_text((72,150),"Chapter one");p.insert_text((72,210),"Subsection A")
                    pdf=Path(td)/f"anonymous-{operand}.pdf";f.save(pdf);f.close()
                    args=(source,pdf,spec,file_record(source),file_record(pdf),{"pages":[{"page_number":1}]})
                    if operand==2:
                        with self.assertRaisesRegex(ValueError,"styleref_required_style_mismatch"):
                            _mechanical_styleref_evidence(*args)
                    else:
                        r=_mechanical_styleref_evidence(*args)
                        self.assertEqual(r["status"],"verified")
                        self.assertFalse(r["native_verified"])

    def test_title_only_contents_page_is_required_terminator_not_required(self):
        with tempfile.TemporaryDirectory() as td:
            d=Document();d.add_paragraph("CONTENTS");p=d.add_paragraph();field(p,' TOC \\o "1-3" \\h ')
            p=d.add_paragraph();field(p," HYPERLINK \\l a");p.add_run("Afterword");p.add_run().add_tab()
            field(p," PAGEREF a \\h ","8")
            p.add_run()._r.append(node("fldChar",fldCharType="end"))
            p.add_run()._r.append(node("fldChar",fldCharType="end"))
            p=d.add_heading("Afterword",1);p._p.insert(1,node("bookmarkStart",name="a",id="1"))
            p._p.append(node("bookmarkEnd",id="1"));field(d.sections[0].footer.paragraphs[0]," PAGE ","8")
            source=Path(td)/"anonymous.docx";d.save(source)
            f=fitz.open();p=f.new_page(width=612,height=792);p.insert_text((72,120),"CONTENTS")
            p=f.new_page(width=612,height=792);p.insert_text((72,155),"Afterword ........ 8")
            p=f.new_page(width=612,height=792);p.insert_text((72,160),"Afterword");p.insert_text((300,760),"8")
            f[1].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,250,160),"page":2,"to":fitz.Point(72,155)})
            pdf=Path(td)/"anonymous.pdf";f.save(pdf);f.close()
            for declared in ({2},{1,2}):
                with self.subTest(declared=declared):
                    review={"pages":[{"page_number":i,"page_map":{"page_type":"contents" if i in declared else "body"}}
                       for i in (1,2,3)]}
                    args=(source,pdf,{"toc":{"status":"passed"}},file_record(source),file_record(pdf),review)
                    if declared=={2}:
                        with self.assertRaisesRegex(ValueError,"toc_page_map_scope_mismatch"):
                            _mechanical_toc_evidence(*args)
                    else:
                        r=_mechanical_toc_evidence(*args)
                        self.assertEqual(r["status"],"verified")
                        self.assertFalse(r["native_verified"])
