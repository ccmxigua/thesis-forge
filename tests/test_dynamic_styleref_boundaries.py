"""Source identity and geometric lower-bound probes, synthetic only."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from docx.shared import Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from dynamic_styleref_header_gate import audit_styleref_headers

def source(path, duplicate=False):
    d=Document()
    d.sections[0].header_distance=Pt(36)
    d.sections[0].top_margin=Pt(72)
    d.add_paragraph("Preface anchor")
    d.add_heading("Chapter one",1)
    if duplicate:
        d.add_paragraph("Chapter one")
    d.add_heading("Afterword",1)
    p=d.sections[0].header.paragraphs[0]
    n=OxmlElement("w:fldSimple")
    n.set(qn("w:instr")," STYLEREF 1 ")
    r=OxmlElement("w:r");t=OxmlElement("w:t");t.text="stale"
    r.append(t);n.append(r);p._p.append(n)
    d.save(path)

def render(path, baseline=44):
    f=fitz.open()
    for h,body in [("Chapter one","Preface anchor"),("Chapter one","Chapter one"),("Afterword","Afterword")]:
        p=f.new_page(width=612,height=792)
        p.insert_text((72,baseline),h)
        p.insert_text((72,150),body)
    f.save(path);f.close()

class HeaderBoundaryTests(unittest.TestCase):
    def case(self, duplicate=False, baseline=44):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anon.docx",Path(td)/"anon.pdf"
            source(d,duplicate);render(p,baseline)
            return audit_styleref_headers(d,p,require_dynamic=True)
    def test_ordinary_same_title_holds(self):
        r=self.case(duplicate=True)
        self.assertEqual(r["status"],"hold",r)
        self.assertIn("styleref_source_title_identity_ambiguous",[x["code"] for x in r["findings"]])
    def test_header_far_above_source_distance_holds(self):
        r=self.case(baseline=15)
        self.assertEqual(r["status"],"hold",r)
        self.assertEqual([x["physical_page"] for x in r["findings"] if x["code"]=="styleref_header_above_distance_bound"],[1,2,3])
    def test_small_glyph_bbox_overhang_is_not_rejected(self):
        r=self.case()
        self.assertEqual(r["status"],"verified",r)
        self.assertFalse(r["native_verified"])
        self.assertEqual([x["search_path"] for x in r["pages"]],["following_first","current_page_first","current_page_first"])
