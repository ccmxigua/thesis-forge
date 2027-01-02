"""Read-only comparison of a saved complex PAGEREF with a supplied render."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

import fitz
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tests.bookmark_recovery_fixture import field, heading
import native_body_pageref_diagnostic as diagnostic


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class NativeBodyPageRefDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source = root / "source.docx"
        self.pdf = root / "render.pdf"
        self.doc = Document()
        field(self.doc.add_paragraph("Reference item: ")._p, " PAGEREF PortableHeading \\h ", "8")
        heading(self.doc, "Unique destination", "PortableHeading", 1)
        field(self.doc.sections[0].footer.paragraphs[0]._p, " PAGE ", "1")
        self.doc.save(self.source)

    def render(self, value="2", *, duplicate=False, wrong_target=False,
               footer="2", wrong_sheet=False, no_link=False, tight=False, covered=False, header_duplicate=False, wrong_point=False):
        pdf = fitz.open()
        page = pdf.new_page(width=595 if wrong_sheet else 612, height=792)
        page.insert_text((90,100),"Reference item:" + ("" if tight else " ") + value)
        if covered:
            page.draw_rect(fitz.Rect(85,80,220,112),color=None,fill=(1,1,1))
        if duplicate:
            page.insert_text((90,145),"Reference item: "+value)
        if header_duplicate:
            page.insert_text((90,30),"Reference item: "+value)
        pdf.new_page(width=612,height=792)
        page=pdf[1]
        page.insert_text((90,100),"Unique destination")
        page.insert_text((300,755),footer)
        page=pdf[0]
        if not no_link:
            rect=page.search_for(value)[0]
            page.insert_link({"kind":fitz.LINK_GOTO,"from":rect,"page":0 if wrong_target else 1,"to":fitz.Point(90,240 if wrong_point else 95)})
        pdf.save(self.pdf)
        pdf.close()

    def run_diagnostic(self, **overrides):
        source, pdf = self.source.read_bytes(), self.pdf.read_bytes()
        args=dict(docx_sha256=sha(self.source), pdf_sha256=sha(self.pdf),
                  export_before_sha256=sha(self.source), export_after_sha256=sha(self.source))
        args.update(overrides)
        result=diagnostic.inspect(self.source,self.pdf,**args)
        self.assertFalse(result["native_verified"])
        self.assertFalse(result["submission_ready"])
        self.assertFalse(result["native_live_update_pass"])
        self.assertFalse(result["cache_candidate_allowed"])
        self.assertEqual(source,self.source.read_bytes())
        self.assertEqual(pdf,self.pdf.read_bytes())
        return result

    def test_stale_saved_cache_observed(self):
        self.render()
        result=self.run_diagnostic()
        self.assertEqual(result["status"],"diagnostic_only",result)
        row=result["rows"][0]
        self.assertEqual((row["saved_cache"],row["rendered_result"],row["target_visible_footer"]),("8","2","2"))
        self.assertEqual(row["cache_comparison"],"different")
        self.assertEqual(row["target_physical_page"],2)
        self.assertEqual(row["link_status"],"same_target_page")
        self.assertEqual(row["footer_status"],"matches_rendered_result")

    def test_matching_cache_not_native_pass(self):
        self.render("8",footer="8")
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["cache_comparison"],"same")

    def test_hash_and_revision_guards(self):
        self.render()
        for bad in ("docx_sha256","pdf_sha256","export_before_sha256","export_after_sha256"):
            with self.subTest(bad=bad):
                result=self.run_diagnostic(**{bad:"0"*64})
                self.assertEqual(result["status"],"hold")
                self.assertEqual(result["rows"],[])

    def test_duplicate_rendered_context(self):
        self.render(duplicate=True)
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_duplicate_outside_body_is_ambiguous(self):
        self.render(header_duplicate=True)
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_wrong_point_on_correct_page_is_not_heading_proof(self):
        self.render(wrong_point=True)
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["link_status"],"same_target_page")
        self.assertFalse(row["all_gotos_inside_heading_rect"])

    def test_wrong_link_is_not_positive(self):
        self.render(wrong_target=True)
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["link_status"],"hold")
        self.assertEqual(row["cache_comparison"],"different")

    def test_missing_link_is_not_positive(self):
        self.render(no_link=True)
        self.assertEqual(self.run_diagnostic()["rows"][0]["link_status"],"hold")

    def test_wrong_footer_is_not_positive(self):
        self.render(footer="3")
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["footer_status"],"differs_from_rendered_result")

    def test_footer_overlap_remains_hold(self):
        self.doc.sections[0].footer_distance=self.doc.sections[0].bottom_margin
        self.doc.save(self.source);self.render()
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["cache_comparison"],"different")
        self.assertEqual(row["footer_status"],"hold")
        self.assertIsNone(row["target_visible_footer"])

    def test_inactive_protection_reported_without_write(self):
        p=OxmlElement("w:documentProtection");p.set(qn("w:enforcement"),"0")
        self.doc.settings.element.append(p);self.doc.save(self.source);self.render()
        result=self.run_diagnostic()
        self.assertIn("documentProtection",result["write_restriction_markers"])
        self.assertEqual(result["document_protection_declaration"],"explicitly_inactive_marker")
        self.assertEqual(result["rows"][0]["cache_comparison"],"different")

    def test_native_words_join_context_and_result(self):
        self.render(tight=True)
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["rendered_result"],"2")
        self.assertEqual(row["link_status"],"same_target_page")

    def test_covered_result_not_visible_comparison(self):
        self.render(covered=True)
        row=self.run_diagnostic()["rows"][0]
        self.assertEqual(row["cache_comparison"],"different")
        self.assertEqual(row["source_ink"]["status"],"hold")
        self.assertEqual(row["visibility_comparison"],"hold")

    def test_duplicate_source_context(self):
        self.doc.add_paragraph("Reference item: 2")
        self.doc.save(self.source);self.render()
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_duplicate_source_heading(self):
        self.doc.add_paragraph("Unique destination")
        self.doc.save(self.source);self.render()
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_malformed_package(self):
        self.source.write_bytes(b"not a DOCX")
        self.render()
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_partial_target_range(self):
        target=self.doc.paragraphs[1]._p
        from tests.bookmark_recovery_fixture import plain
        plain(target," appended")
        self.doc.save(self.source);self.render()
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_wrong_sheet(self):
        self.render(wrong_sheet=True)
        self.assertEqual(self.run_diagnostic()["status"],"hold")

    def test_locked_field(self):
        self.doc.paragraphs[0]._p.xpath(".//w:fldChar")[0].set(qn("w:fldLock"),"1")
        self.doc.save(self.source);self.render()
        self.assertEqual(self.run_diagnostic()["status"],"hold")

if __name__ == "__main__":
    unittest.main()
