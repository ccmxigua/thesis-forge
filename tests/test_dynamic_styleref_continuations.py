"""Same-document print search semantics; independently mapped synthetic PDFs."""
from pathlib import Path
import tempfile
import unittest
import fitz
from docx import Document
from docx.enum.section import WD_SECTION_START
from tests.test_native_toc_folio_gate import field
from tests.test_dynamic_styleref_header_gate import source,rendered
from dynamic_styleref_header_gate import audit_styleref_headers


def future_case(doc,pdf,last=False,no_match=False):
    d=Document()
    d.add_paragraph("Preface anchor")
    d.add_paragraph("Preface continuation source")
    d.add_section(WD_SECTION_START.NEW_PAGE)
    if no_match:d.add_paragraph("Chapter one")
    else:d.add_heading("Chapter one",1)
    for i in range(2):
        h=d.sections[i].header;h.is_linked_to_previous=False
        field(h.paragraphs[0]," STYLEREF 1 "+(" \\l " if last else ""),"stale cache")
    d.save(doc)
    f=fitz.open()
    for title in ("Preface anchor","Preface continuation source","Chapter one"):
        page=f.new_page(width=612,height=792)
        page.insert_text((72,44),"Chapter one")
        page.insert_text((72,160),title)
    f.save(pdf);f.close()


class PrintContinuationTests(unittest.TestCase):
    def case(self,s=None,p=None):
        with tempfile.TemporaryDirectory() as td:
            d,pdf=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            source(d,continuation=True,**(s or {}));rendered(pdf,continuation=True,**(p or {}))
            return audit_styleref_headers(d,pdf,require_dynamic=True)

    def test_cross_page_print_search_complete_sequence(self):
        for last in (False,True):
            with self.subTest(last=last):
                result=self.case({"last":last},{"last":last})
                self.assertEqual(result["status"],"verified",result)
                self.assertEqual([r["expected_header"] for r in result["pages"][1:]],
                                 ["Chapter one","Chapter one","Chapter one","Chapter two","Chapter two","Chapter two","Afterword"])
                for n in (3,4,6,7):
                    self.assertEqual(result["pages"][n-1]["search_path"],"preceding_last")
                self.assertFalse(result["native_verified"])

    def test_wrong_afterword_on_continuation_still_holds(self):
        result=self.case(p={"wrong_continuation":True})
        self.assertEqual(result["status"],"hold")
        row=result["pages"][2]
        self.assertEqual((row["expected_header"],row["actual_header"]),("Chapter one","Afterword"))
        self.assertEqual(row["search_path"],"preceding_last")

    def test_preceding_last_not_previous_pages_rendered_first(self):
        for last in (False,True):
            with self.subTest(last=last):
                result=self.case({"multi":True,"last":last},{"multi":True,"last":last})
                self.assertEqual(result["status"],"verified",result)
                self.assertEqual(result["pages"][1]["expected_header"],"Chapter one later" if last else "Chapter one")
                self.assertEqual(result["pages"][2]["expected_header"],"Chapter one later")

    def test_forward_only_when_no_preceding_title(self):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            for last in (False,True):
                with self.subTest(last=last):
                    future_case(d,p,last)
                    r=audit_styleref_headers(d,p,require_dynamic=True)
                    self.assertEqual(r["status"],"verified",r)
                    self.assertEqual([x["search_path"] for x in r["pages"][:2]],["following_first","following_first"])
                    self.assertEqual([x["expected_header"] for x in r["pages"]],["Chapter one"]*3)
            future_case(d,p,no_match=True)
            r=audit_styleref_headers(d,p,require_dynamic=True)
            self.assertEqual(r["status"],"hold")

    def test_unproved_continuation_boundary_and_missing_title_hold(self):
        result=self.case(p={"unbound_continuation":True})
        self.assertEqual(result["status"],"hold")
        self.assertIn("styleref_continuation_section_evidence_unresolved",[x["code"] for x in result["findings"]])
        for pd in ({"missing_heading":True},{"boundary_extra":True},{"duplicate_pdf":True},{"swap_body_anchors":True}):
            with self.subTest(pd=pd):
                self.assertEqual(self.case(p=pd)["status"],"hold")

    def test_default_implicit_style_is_not_incomplete_sequence_pass(self):
        with tempfile.TemporaryDirectory() as td:
            d,p=Path(td)/"anonymous.docx",Path(td)/"anonymous.pdf"
            future_case(d,p)
            doc=Document(d)
            for section in doc.sections:
                paragraph=section.header.paragraphs[0]; paragraph.clear()
                field(paragraph," STYLEREF Normal ","stale")
            doc.save(d)
            r=audit_styleref_headers(d,p,require_dynamic=True)
            self.assertEqual(r["status"],"hold")
            self.assertIn("styleref_implicit_default_style_unsupported",[x["code"] for x in r["findings"]])
