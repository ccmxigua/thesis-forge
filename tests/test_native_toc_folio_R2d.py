"""Actual RED/GREEN for complete contents regions and leaderless stale rows."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from tests.test_native_toc_folio_gate import field,node,docfile
from native_toc_folio_gate import audit_toc_folios


def source(path, *, boundary=True, two=False, stale=False, same_page=False, no_title=False):
    d=Document()
    if not no_title:d.add_paragraph("CONTENTS")
    p=d.add_paragraph();field(p,' TOC \\o "1-3" \\h ')
    entries=[("Afterword","8","a")]
    if two:entries.append(("Other chapter","9","b"))
    for title,num,anchor in entries:
        p=d.add_paragraph();field(p," HYPERLINK \\l "+anchor)
        p.add_run(title);p.add_run().add_tab();field(p," PAGEREF "+anchor+" \\h ",num)
        p.add_run()._r.append(node("fldChar",fldCharType="end"))
    p.add_run()._r.append(node("fldChar",fldCharType="end"))
    if stale:
        p=d.add_paragraph("Stale section");p.add_run().add_tab();p.add_run("99")
    if boundary:d.add_heading("Body start",1)
    if same_page:d.add_paragraph("Ordinary body text 99")
    for i,(title,_,anchor) in enumerate(entries):
        h=d.add_heading(title,1)
        h._p.insert(1,node("bookmarkStart",name=anchor,id=str(i+1)));h._p.append(node("bookmarkEnd",id=str(i+1)))
    field(d.sections[0].footer.paragraphs[0]," PAGE ","1")
    d.save(path)


def rendered(path, *, stale=False, orphan=False, two=False, boundary=True,
             same_page=False, no_title=False, duplicate_boundary=False, unbound_link=False):
    d=fitz.open()
    n=4 if two else 3
    for i in range(1,n+1):
        p=d.new_page(width=612,height=792)
        if i==1:
            if not no_title:p.insert_text((72,120),"CONTENTS")
            p.insert_text((72,155),"Afterword");p.insert_text((480,155),"8")
            if stale:
                p.insert_text((72,190),"Stale section");p.insert_text((480,190),"99")
            if same_page:
                if boundary:p.insert_text((72,250),"Body start")
                p.insert_text((72,300),"Ordinary body text 99")
        elif i==2 and (orphan or two):
            if orphan:
                p.insert_text((72,120),"CONTENTS continued")
                p.insert_text((72,155),"Stale section");p.insert_text((480,155),"99")
            if two:
                p.insert_text((72,190),"Other chapter");p.insert_text((480,190),"9")
        elif i==2:
            if boundary and not same_page:p.insert_text((72,120),"Body start")
            p.insert_text((72,220),"Ordinary body")
        elif i==3:
            if (orphan or two) and boundary:p.insert_text((72,120),"Body start")
            p.insert_text((72,220),"Afterword")
            if duplicate_boundary:p.insert_text((72,300),"Body start")
        else:p.insert_text((72,220),"Other chapter")
        p.insert_text((300,760),"8" if i==3 else "9" if i==4 else str(i))
    d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,140,120,160),"page":2,"to":fitz.Point(72,215)})
    d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(475,140,500,160),"page":2,"to":fitz.Point(72,215)})
    if two:
        for rect in (fitz.Rect(70,175,170,195),fitz.Rect(475,175,500,195)):
            d[1].insert_link({"kind":fitz.LINK_GOTO,"from":rect,"page":3,"to":fitz.Point(72,215)})
    if same_page:
        d[0].insert_link({"kind":fitz.LINK_GOTO,"from":fitz.Rect(70,285,220,305),
                          "page":2,"to":fitz.Point(72,215)})
    if unbound_link:
        d[0].insert_link({"kind":fitz.LINK_URI,"from":fitz.Rect(70,210,120,225),
                          "uri":"https://example.invalid/"})
    d.save(path);d.close()


class R2dCoverage(unittest.TestCase):
    def run_case(self,s=None,p=None):
        with tempfile.TemporaryDirectory() as td:
            d,pdf=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            source(d,**(s or {}));rendered(pdf,**(p or {}))
            return audit_toc_folios(d,pdf)

    def test_original_plain_style_external_stale_no_leader_holds(self):
        result=self.run_case({"stale":True},{"stale":True})
        self.assertEqual(result["status"],"hold",result)

    def test_original_orphan_contents_continued_page_holds(self):
        result=self.run_case(p={"orphan":True})
        self.assertEqual(result["status"],"hold",result)

    def test_proven_delimited_single_and_multi_page(self):
        single=self.run_case()
        self.assertEqual(single["status"],"verified",single)
        multi=self.run_case({"two":True},{"two":True})
        self.assertEqual(multi["status"],"verified",multi)
        self.assertEqual([r["source_physical_page"] for r in multi["rows"]],[1,2])
        self.assertEqual([r["target_physical_page"] for r in multi["rows"]],[3,4])

    def test_extra_leaderless_row_in_proven_scope_and_ordinary_same_page_body(self):
        r=self.run_case(p={"stale":True})
        self.assertEqual(r["status"],"hold",r)
        r=self.run_case({"same_page":True},{"same_page":True})
        self.assertEqual(r["status"],"verified",r)

    def test_unbound_link_inside_scope_not_body_link_after_boundary(self):
        r=self.run_case(p={"unbound_link":True})
        self.assertEqual(r["status"],"hold")
        self.assertIn("toc_scope_unattributed_or_crossing_link",[f["code"] for f in r["findings"]])
        self.assertEqual(self.run_case({"same_page":True},{"same_page":True})["status"],"verified")

    def test_unbound_directory_title_and_source_terminator_absence_hold(self):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            source(d);rendered(p)
            doc=Document(d);doc.add_paragraph("List of figures");doc.save(d)
            r=audit_toc_folios(d,p)
            self.assertEqual(r["status"],"hold")
            self.assertIn("toc_scope_unbound_directory_title",[f["code"] for f in r["findings"]])
            source(d);doc=Document(d)
            # Move real source bookmark paragraph and body heading before TOC:
            # the field is now last and has no terminating source anchor.
            body=doc._element.body
            for p0 in list(doc.paragraphs)[-2:]:body.insert(0,p0._p)
            doc.save(d)
            r=audit_toc_folios(d,p)
            self.assertEqual(r["status"],"hold")
            self.assertIn("toc_scope_boundary_source_unresolved",[f["code"] for f in r["findings"]])

    def test_missing_duplicate_title_or_end_boundary_holds(self):
        for s,p in (({"boundary":False},{"boundary":False}),({"no_title":True},{"no_title":True}),({},{"duplicate_boundary":True})):
            with self.subTest(s=s,p=p):
                self.assertEqual(self.run_case(s,p)["status"],"hold")
