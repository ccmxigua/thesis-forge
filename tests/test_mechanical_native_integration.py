"""Formal release entry tests with anonymous PDF/DOCX, temporary TEST keys only.

These fixtures are NOT native observations or release evidence for any user.
"""
from datetime import datetime,timezone
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import fitz
from PIL import Image
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.shared import Pt

from tests.test_native_toc_folio_gate import field,node
from tests.test_dual_native_release import _browser_review,_write,_sign,_test_interaction,FONT
import dual_native_release as native
import render_attestation
import visual_page_review as visual
from word_render_validate import inspect_pdf


def synthetic_source(path, *, field_present=True):
    doc=Document()
    doc.add_paragraph("CONTENTS")
    p=doc.add_paragraph();field(p,' TOC \\o "1-3" \\h ')
    for title,label,anchor in (("Chapter one","2","a"),("Chapter two","3","b")):
        p=doc.add_paragraph();field(p," HYPERLINK \\l "+anchor)
        p.add_run(title);p.add_run().add_tab();field(p," PAGEREF "+anchor+" \\h ",label)
        p.add_run()._r.append(node("fldChar",fldCharType="end"))
    p.add_run()._r.append(node("fldChar",fldCharType="end"))
    doc.add_heading("Body start",2)
    for i,(title,anchor) in enumerate((("Chapter one","a"),("Chapter two","b")),1):
        doc.add_section(WD_SECTION_START.NEW_PAGE)
        heading=doc.add_heading(title,1)
        heading._p.insert(1,node("bookmarkStart",name=anchor,id=str(i)))
        heading._p.append(node("bookmarkEnd",id=str(i)))
        doc.add_paragraph(f"Synthetic paragraph {i}")
    for i in (1,2):
        section=doc.sections[i]
        section.header_distance=Pt(36)
        if field_present:
            section.header.is_linked_to_previous=False
            field(section.header.paragraphs[0]," STYLEREF 1 ","stale")
        else:
            section.header.is_linked_to_previous=False
            section.header.paragraphs[0].text="Chapter one" if i==1 else "Chapter two"
        section.footer.is_linked_to_previous=False
        field(section.footer.paragraphs[0]," PAGE ",str(i+1))
    doc.save(path)


def synthetic_pdf(path,editor,*,wrong_header=False):
    f=fitz.open()
    x=72 if editor=="word" else 74
    for i in range(1,4):
        p=f.new_page(width=612,height=792)
        p.insert_font(fontname="fixture",fontbuffer=fitz.Font("cjk").buffer)
        def text(position,value):p.insert_text(position,value,fontname="fixture",fontsize=12)
        if i==1:
            text((x,120),"CONTENTS")
            text((x,155),"Chapter one");text((480,155),"2")
            text((x,190),"Chapter two");text((480,190),"3")
            text((x,260),"Body start")
        else:
            title="Chapter one" if i==2 else "Chapter two"
            text((x,54),"Afterword" if wrong_header and i==3 else title)
            text((x,160),title);text((x,220),f"Synthetic paragraph {i-1}")
            text((300,760),str(i))
    for i,y in enumerate((155,190),1):
        for box in (fitz.Rect(x-1,y-15,x+180,y+5),fitz.Rect(475,y-15,500,y+5)):
            f[0].insert_link({"kind":fitz.LINK_GOTO,"from":box,"page":i,"to":fitz.Point(x,155)})
    f.set_metadata({"creator":"Microsoft Word" if editor=="word" else "WPS 文字",
                    "producer":"macOS Quartz PDFContext"})
    f.save(path);f.close()


class MechanicalNativeIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        td=tempfile.TemporaryDirectory();cls.addClassCleanup(td.cleanup)
        cls.root=Path(td.name).resolve()
        cls.word_key=cls.root/"synthetic-word-test.key"
        for module in (native,render_attestation):
            binding=patch.object(module,"default_key_path",return_value=cls.word_key)
            cls.addClassCleanup(binding.stop);binding.start()
        cls.keys={}
        for editor in ("word","wps"):
            key=cls.root/f"{editor}-TEST-identity"
            subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)],check=True,capture_output=True)
            public=key.with_suffix(".pub").read_text().split()
            native._trust_path(editor).write_text(f"thesis-native-{editor} {' '.join(public[:2])}\n")
            cls.keys[editor]=key
        cls.docx=cls.root/"anonymous.docx";synthetic_source(cls.docx)
        cls.no_field=cls.root/"anonymous-no-field.docx";synthetic_source(cls.no_field,field_present=False)
        cls.spec=_write(cls.root/"format-spec.json",{
            "schema_version":"1.0","source_document":"anonymous.docx","status":"semantic_resolved",
            "roles":{"header":{"header_content":{"right_field":"styleref_heading_1"}}},
            "requirements":[{"id":"R1","role":"body_text","properties":{"font":{"latin":"Droid Sans Fallback","size_pt":12}},
                             "evidence_ids":["E1"],"clause_ids":["C1"],"resolved_by":"rule","confidence":.9}],
            "clause_compliance":[{"clause_id":"C1","evidence_ids":["E1"],"scope":"docx",
                                  "status":"generated_and_verified","requirement_ids":["R1"],"reason":"Synthetic"}]})
        cls.clauses=_write(cls.root/"clauses.json",[{"id":"C1","text":"Synthetic 12pt body and chapter-style header."}])
        cls.word=cls.capture("word","word-good")
        cls.wps_good=cls.capture("wps","wps-good")
        cls.wps_wrong=cls.capture("wps","wps-wrong-header",wrong_header=True)
        cls.wps_wrong_map=cls.capture("wps","wps-wrong-map",wrong_map=True)
        cls.wps_missing=cls.capture("wps","wps-no-field",docx=cls.no_field)

    @classmethod
    def capture(cls,editor,name,*,wrong_header=False,wrong_map=False,docx=None):
        docx=docx or cls.docx
        folder=cls.root/name;folder.mkdir()
        pdf=folder/"anonymous-synthetic.pdf";synthetic_pdf(pdf,editor,wrong_header=wrong_header)
        report=folder/"render.json"
        version="16.105.2" if editor=="word" else "12.1.29182"
        if editor=="word":
            body={"schema_version":"1.0","evidence_type":"microsoft_word_pdf_render",
                  "renderer":{"name":"Microsoft Word","version":version},
                  "source_docx":visual.file_record(docx),"rendered_pdf":inspect_pdf(pdf),
                  "word_export":{"story_count":1,"field_count":0,"updated_count":0,"failed_count":0,"toc_count":0}}
            body["attestation"]={"algorithm":"HMAC-SHA256","scope":"local_word_export_v1",
                                 "signature":render_attestation.sign(body,render_attestation.load_key(create=True))}
            _write(report,body)
        else:native.main(["describe-wps-export",str(docx),str(pdf),"--out",str(report),"--version",version,"--system","Darwin"])
        capture=folder/"capture.json";native.main(["prepare-capture",str(docx),"--editor",editor,"--out",str(capture)])
        open_image=folder/"synthetic-open.png";export_image=folder/"synthetic-export.png"
        Image.new("RGB",(32,24), "red" if editor=="word" else "blue").save(open_image)
        Image.new("RGB",(32,24), "green" if editor=="word" else "yellow").save(export_image)
        declared={2} if wrong_map else {1}
        checks={1,2} if wrong_map else {1}  # target-page checklist may include a body page
        page_map=_write(folder/"pages.json",{
            "schema_version":"1.0","source_docx_sha256":visual.sha256_file(docx),"pdf_sha256":visual.sha256_file(pdf),
            "pages":[{"physical_pdf_page":i,"section_id":f"source-{i}",
                      "chapter_or_appendix_anchor":None if i==1 else "Chapter one" if i==2 else "Chapter two",
                      "page_type":"contents" if i in declared else "body",
                      "source_clause_ids":["C1"],"applicability":{"contents_entries_and_targets":i in checks}} for i in range(1,4)]})
        work=folder/"visual"
        visual.prepare_review(final_docx=docx,pdf=pdf,render_report=report,work_dir=work,
            format_spec_path=cls.spec,source_clauses_path=cls.clauses,page_map_path=page_map)
        review=_browser_review(work,editor,{"contents_entries_and_targets":checks,
            "equations_and_symbols":set(),"tables_and_splits":set(),"figures_and_captions":set()})
        observation={"status":"passed","observer":"Synthetic TEST-only witness","source":native.CAPTURE_SOURCE,
            "observed_at":datetime.now(timezone.utc).isoformat(),"platform":{"system":"Darwin","version":"27.2.1"},
            "editor_version":version,"docx_sha256_before_open":visual.sha256_file(docx),
            "docx_sha256_after_export":visual.sha256_file(docx),
            "editor_interaction":_test_interaction(docx, pdf, capture,
                [("a", "Chapter one", 1, "2", 2), ("b", "Chapter two", 1, "3", 3)],
                {2: "Chapter one", 3: "Chapter two"}),
            "fonts":[{"page":i,"text":text,"font":FONT,"size_pt":12,"requirement_id":"R1","font_slot":"latin",
                      "status":"passed","requirement":"Synthetic test source font."}
                     for i,text in enumerate(("CONTENTS","Chapter one","Chapter two"),1)],
            "layout":{area:{"status":"passed","pages":pages,"observation":"Synthetic test layout."}
                      for area,pages in {"toc":sorted(checks),"pagination":[1,2,3]}.items()}|
                     {area:{"status":"not_applicable","pages":[],"observation":"No such synthetic object."}
                      for area in ("cover","formula","table","figure_caption")},
            "accepted_differences":[]}
        paths={"docx":docx,"pdf":pdf,"render_report":report,"visual_review":review,
               "capture_request":capture,"native_open_snapshot":open_image,"native_export_snapshot":export_image}
        payload={"protocol":native.PROTOCOL,"editor":editor,"observation":observation,
                 "files":{key:native.file_record(value) for key,value in paths.items()}}
        # Intentionally sign the TEST fixture bytes directly, not using the
        # native issuance path; a trusted TEST witness claim must not evade
        # the real formal release verifier's independently recomputed gates.
        receipt=_sign(_write(folder/"TEST-receipt.json",payload),cls.keys[editor])
        return {"pdf":pdf,"report":report,"review":review,"receipt":receipt}

    def verify(self,wps,docx=None,word=True):
        return native.verify_release(docx or self.docx,native.ReleaseInputs(
            self.word["receipt"] if word else None,wps["receipt"],self.word["report"] if word else None,
            self.word["review"] if word else None,self.spec,self.clauses))

    def test_signed_desktop_rows_cannot_use_other_modes_or_wrong_targets(self):
        for index, (field_path, wrong, reason) in enumerate((
                (("scope",), "web_review", "scope"),
                (("scope",), "selected_pages", "scope"),
                (("capture_id",), "other", "binding"),
                (("saved_docx_sha256",), "0" * 64, "binding"),
                (("reopened_docx_sha256",), "1" * 64, "binding"),
                (("pdf_sha256",), "2" * 64, "binding"),
                (("closed_and_reopened",), 1, "reopen"),
                (("fields_after_reopen", "STYLEREF"), "static", "fields"),
                (("fields_after_reopen", "PAGE"), "cached", "fields"),
                (("toc", "a", "source_physical_page"), True, "source"),
                (("toc", "b", "displayed_folio"), "2", "source"),
                (("toc", "a", "clicks", "title", "gesture"), "outline", "click"),
                (("toc", "a", "clicks", "folio_center", "target_physical_page"), 3, "click"),
                (("toc", "b", "clicks", "title", "target_title"), "Chapter one", "click"),
                (("toc", "a", "clicks", "title", "target_footer"), "3", "click"),
                (("headers", "3", "reopened"), "Chapter one", "header"),
                (("headers", "2", "opened"), "Chapter two", "header"),
                (("headers", "3"), None, "header"),
                (("toc", "b"), None, "toc"),
                (("toc", "b", "clicks", "folio_center"), None, "click"))):
            with self.subTest(field=field_path, value=wrong):
                payload = native.strict_json_read(self.wps_good["receipt"])
                branch = payload["observation"]["editor_interaction"]
                for name in field_path[:-1]:
                    branch = branch[name]
                if wrong is None:
                    del branch[field_path[-1]]
                else:
                    branch[field_path[-1]] = wrong
                new = _sign(_write(self.root/f"witness-{index}.json", payload), self.keys["wps"])
                result = self.verify({"receipt": new}, word=False)["editors"]["wps"]
                self.assertEqual(result["status"], "blocked")
                self.assertIn("editor_interaction_" + reason, result["reason"])

    def test_signed_visual_only_cannot_supply_editor_interactions(self):
        payload = native.strict_json_read(self.wps_good["receipt"])
        payload["observation"].pop("editor_interaction", None)
        new = _sign(_write(self.root/"visual-only.json", payload), self.keys["wps"])
        release = self.verify({"receipt": new})
        self.assertEqual(release["status"], "hold")
        self.assertIn("editor_interaction_missing", release["editors"]["wps"]["reason"])

    def test_review_only_switch_cannot_reuse_old_folios_and_pdf(self):
        from native_toc_folio_gate import audit_toc_folios
        from docx.oxml.ns import qn
        doc = Document(self.docx)
        toc = next(doc._element.body.iter(qn("w:instrText")))
        self.assertIn("TOC ", toc.text)
        # Retain the old, matching PAGEREF cache and PDF on purpose.
        toc.text += "\\n "
        other = self.root/"suppressed.docx"
        doc.save(other)
        report = audit_toc_folios(other, self.wps_good["pdf"])
        self.assertEqual(report["status"], "hold")
        self.assertIn("toc_folios_suppressed", {x["code"] for x in report["findings"]})

    def test_valid_dual_fixture_reports_both_mechanical_checks(self):
        r=self.verify(self.wps_good)
        self.assertEqual(r["status"],"passed",r)
        for editor in ("word","wps"):
            self.assertEqual(r["editors"][editor]["mechanical_styleref"]["status"],"verified")
            self.assertFalse(r["editors"][editor]["mechanical_styleref"]["native_verified"])
            self.assertEqual(r["editors"][editor]["mechanical_toc_folio"]["page_map_binding"]["status"],"verified")

    def test_wrong_dynamic_header_signed_claim_still_holds(self):
        r=self.verify(self.wps_wrong)
        self.assertEqual(r["status"],"hold",r)
        self.assertIn("styleref_header_text_mismatch",r["editors"]["wps"]["reason"])

    def test_conflicting_independent_contents_map_holds(self):
        r=self.verify(self.wps_wrong_map)
        self.assertEqual(r["status"],"hold",r)
        self.assertIn("toc_page_map_scope_mismatch",r["editors"]["wps"]["reason"])

    def test_missing_required_field_holds_even_with_visible_correct_header(self):
        r=self.verify(self.wps_missing,docx=self.no_field,word=False)
        self.assertEqual(r["editors"]["wps"]["status"],"blocked",r)
        self.assertIn("styleref_required_field_missing",r["editors"]["wps"]["reason"])

    def test_non_dynamic_continuous_section_not_applicable(self):
        from dynamic_styleref_header_gate import audit_styleref_headers
        from docx import Document
        from docx.enum.section import WD_SECTION_START
        with tempfile.TemporaryDirectory() as td:
            d=Document();d.add_paragraph("Anonymous chapter");d.add_section(WD_SECTION_START.CONTINUOUS)
            d.add_paragraph("More content")
            f=Path(td)/"static.docx";d.save(f)
            result=audit_styleref_headers(f,self.wps_good["pdf"])
            self.assertEqual(result["status"],"not_applicable_no_dynamic_header",result)
            self.assertFalse(result["native_verified"])

    def test_unknown_dynamic_applicability_requires_field_but_excluded_does_not(self):
        spec={"roles": {}, "requirements": [{"role": "header", "properties":
            {"header_content": {"right_field": "styleref_heading_1"}},
            "applicability": {"status": "conditional", "conditions": [
                {"fact": "thesis_profile.unknown_scope", "operator": "equals", "value": "yes"}]}}]}
        final=self.no_field;pdf=self.wps_missing["pdf"]
        args=(final,pdf,spec,native.file_record(final),native.file_record(pdf),{})
        with self.assertRaisesRegex(ValueError,"styleref_required_field_missing"):
            native._mechanical_styleref_evidence(*args)
        spec["requirements"][0]["applicability"]={"status":"excluded"}
        result=native._mechanical_styleref_evidence(*args)
        self.assertEqual(result["status"],"not_applicable_no_dynamic_header")
