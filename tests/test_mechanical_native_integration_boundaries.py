"""Preserve independent prerelease synthetic probes; no native evidence."""
import tempfile
import unittest
from pathlib import Path

import fitz
from docx import Document

from tests.test_native_toc_folio_gate import field, node
from dual_native_release import _mechanical_styleref_evidence, _mechanical_toc_evidence, file_record


def mixed_pair(docx, pdf, *, misdirect=False, wrong_footer=False, labels=True):
    """Synthetic 12-page pair. Two Roman pages, decimal reset and a title at the next body boundary."""
    from docx.enum.section import WD_SECTION_START
    doc = Document()
    doc.add_paragraph("CONTENTS")
    toc = doc.add_paragraph()
    field(toc, ' TOC \\o "1-3" \\h ')
    rows = (("Abstract", "II", "front", 2), ("Chapter A", "1", "alpha", 3), ("Chapter B", "10", "beta", 12))
    for title, folio, anchor, _ in rows:
        entry = doc.add_paragraph()
        field(entry, " HYPERLINK \\l " + anchor)
        entry.add_run(title)
        entry.add_run().add_tab()
        field(entry, " PAGEREF " + anchor + " \\h ", folio)
        entry.add_run()._r.append(node("fldChar", fldCharType="end"))
    entry.add_run()._r.append(node("fldChar", fldCharType="end"))
    for index, (title, _, anchor, physical) in enumerate(rows):
        if index:
            doc.add_section(WD_SECTION_START.NEW_PAGE)
        heading = doc.add_heading(title, 1 if index else 2)
        heading._p.insert(1, node("bookmarkStart", name=anchor, id=str(physical)))
        heading._p.append(node("bookmarkEnd", id=str(physical)))
        if index == 1:
            for page in range(4, 12):
                doc.add_paragraph(f"Continuation {page}").paragraph_format.page_break_before = True
    for index, section in enumerate(doc.sections):
        if index != 2:
            section._sectPr.append(node("pgNumType", fmt="decimal" if index else "upperRoman", start="1"))
        section.footer.is_linked_to_previous = False
        field(section.footer.paragraphs[0], " PAGE ", ("I", "1", "10")[index])
        if index:
            section.header.is_linked_to_previous = False
            field(section.header.paragraphs[0], " STYLEREF 1 ", rows[index][0])
    doc.save(docx)

    with fitz.open() as book:
        for number in range(1, 13):
            page = book.new_page(width=612, height=792)
            if number == 1:
                page.insert_text((72, 120), "CONTENTS")
                for k, (title, folio, _, _) in enumerate(rows):
                    page.insert_text((72, 155 + 35*k), f"{title} ........ {folio}")
            elif number == 2:
                page.insert_text((72, 90), "Abstract")
            else:
                chapter = "Chapter B" if number == 12 else "Chapter A"
                page.insert_text((72, 48), chapter)
                page.insert_text((72, 90), chapter if number in (3, 12) else f"Continuation {number}")
            printed = "I" if number == 1 else "II" if number == 2 else str(number - 2)
            page.insert_text((300, 760), "11" if wrong_footer and number == 12 else printed)
        for k, (_, _, _, target) in enumerate(rows):
            y = 155 + 35*k
            book[0].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(70, y-15, 260, y+5),
                                 "page": target - 1, "to": fitz.Point(72, 10 if misdirect and k == 2 else 85)})
        if labels:
            book.set_page_labels([{"startpage": 0, "prefix": "View-", "style": "D", "firstpagenum": 41}])
        book.set_metadata({"creator": "WPS 文字", "producer": "Synthetic fixture"})
        book.save(pdf)


class ReviewRoute(unittest.TestCase):
    def test_mixed_boundaries_optional_viewer_label_and_independent_destinations(self):
        from native_toc_folio_gate import audit_toc_folios
        from dynamic_styleref_header_gate import audit_styleref_headers
        with tempfile.TemporaryDirectory() as td:
            docx, pdf = Path(td)/"test.docx", Path(td)/"test.pdf"
            for labels in (False, True):
                with self.subTest(labels=labels):
                    mixed_pair(docx, pdf, labels=labels)
                    toc = audit_toc_folios(docx, pdf)
                    self.assertEqual(toc["status"], "verified", toc["findings"])
                    headers = audit_styleref_headers(docx, pdf, require_dynamic=True, require_heading1=True)
                    self.assertEqual(headers["status"], "verified", headers["findings"])
                    self.assertEqual([h.get("actual_header") for h in headers["pages"]],
                                     [None, None] + ["Chapter A"]*9 + ["Chapter B"])
                    self.assertEqual([(x["target_physical_page"], x["printed_folio"], x["target_footer"])
                                      for x in toc["rows"]], [(2, "II", "II"), (3, "1", "1"), (12, "10", "10")])
                    self.assertEqual(toc["rows"][2]["target_viewer_label"], "View-52" if labels else None)
            for defect, expected in (("wrong_footer", "toc_visible_footer_mismatch"),
                                     ("misdirect", "toc_pdf_goto_target_unresolved")):
                with self.subTest(defect=defect):
                    mixed_pair(docx, pdf, **{defect: True})
                    toc = audit_toc_folios(docx, pdf)
                    self.assertEqual(toc["status"], "hold")
                    self.assertIn(expected, {x["code"] for x in toc["findings"]})

    def test_dynamic_claim_cannot_override_a_locked_saved_field(self):
        from docx.oxml.ns import qn
        from native_toc_folio_gate import audit_toc_folios
        with tempfile.TemporaryDirectory() as td:
            docx, pdf = Path(td)/"mixed.docx", Path(td)/"mixed.pdf"
            mixed_pair(docx, pdf)
            for name, value in (("TOC", "true"), ("PAGE", "on"), ("PAGEREF", "1"), ("PAGE", "false")):
                with self.subTest(field=name, value=value):
                    doc = Document(docx)
                    story = doc.sections[2].footer._element if name == "PAGE" else doc._element.body
                    instruction = next(x for x in story.iter(qn("w:instrText")) if x.text.strip().split()[0] == name)
                    begin = instruction.getparent().getprevious().find(qn("w:fldChar"))
                    self.assertEqual(begin.get(qn("w:fldCharType")), "begin")
                    begin.set(qn("w:fldLock"), value)
                    copy = Path(td)/f"{name}-{value}.docx"
                    doc.save(copy)
                    toc = audit_toc_folios(copy, pdf)
                    if value == "false":
                        self.assertEqual(toc["status"], "verified")
                    else:
                        self.assertEqual(toc["status"], "hold")
                        self.assertIn("toc_locked_" + name.lower(), {x["code"] for x in toc["findings"]})

    def test_roman_and_multidigit_need_all_clicks_on_the_reopened_copy(self):
        import dual_native_release as native
        from tests.test_dual_native_release import _test_interaction
        from native_toc_folio_gate import audit_toc_folios
        from dynamic_styleref_header_gate import audit_styleref_headers
        with tempfile.TemporaryDirectory() as td:
            docx, pdf, capture = [Path(td)/s for s in ("mixed.docx", "mixed.pdf", "req.json")]
            mixed_pair(docx, pdf)
            native.main(["prepare-capture", str(docx), "--editor", "wps", "--out", str(capture)])
            key = native.strict_json_read(capture)["capture_id"]
            toc = audit_toc_folios(docx, pdf)
            headers = audit_styleref_headers(docx, pdf, require_dynamic=True)
            rows = [("front", "Abstract", 1, "II", 2), ("alpha", "Chapter A", 1, "1", 3),
                    ("beta", "Chapter B", 1, "10", 12)]
            pages = {i: "Chapter A" if i < 12 else "Chapter B" for i in range(3, 13)}
            def check(record):
                return native._editor_interaction({"editor_interaction": record}, key,
                    file_record(docx)["sha256"], file_record(pdf)["sha256"], toc, headers)
            good = _test_interaction(docx, pdf, capture, rows, pages)
            self.assertEqual(check(good)["status"], "witnessed")
            self.assertFalse(check(good)["live_update_verified"] or check(good)["web_verified"])
            for anchor in ("front", "beta"):
                for zone in ("title", "folio_center", "folio_char_1", "folio_char_2"):
                    with self.subTest(anchor=anchor, zone=zone):
                        bad = _test_interaction(docx, pdf, capture, rows, pages)
                        bad["toc"][anchor]["clicks"][zone]["target_footer"] = "View-52"
                        with self.assertRaisesRegex(ValueError, "editor_interaction_click_"):
                            check(bad)
            self.assertEqual([c["declared_number_start"] for c in toc["section_contracts"]], ["1", "1", None])

    def test_wrong_destinations_do_not_mask_independent_footer_checks(self):
        from native_toc_folio_gate import audit_toc_folios
        with tempfile.TemporaryDirectory() as td:
            docx, pdf = Path(td)/"mixed.docx", Path(td)/"mixed.pdf"
            for wrong in (False, True):
                with self.subTest(wrong=wrong):
                    mixed_pair(docx, pdf, misdirect=True, wrong_footer=wrong)
                    toc = audit_toc_folios(docx, pdf)
                    row = toc["rows"][-1]
                    self.assertEqual(toc["status"], "hold")
                    self.assertEqual(row.get("target_footer"), "11" if wrong else "10")
                    self.assertEqual(row["folio_status"], "hold" if wrong else "verified")
                    self.assertEqual(row["goto_status"], "hold")
                    self.assertEqual(row["goto_annotations"][0]["target_physical_page"], 12)
                    self.assertFalse(row["goto_annotations"][0]["inside_target_title"])
                    self.assertEqual(row["goto_annotations"][0]["point"], [72, 10])
                    reasons = {x["code"] for x in toc["findings"]}
                    self.assertIn("toc_pdf_goto_target_unresolved", reasons)
                    self.assertEqual("toc_visible_footer_mismatch" in reasons, wrong)

    def test_pairstudy_keeps_mixed_hold_and_never_emits_a_passable_template(self):
        import dual_native_release as native
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docx, pdf = root/"test.docx", root/"test.pdf"
            mixed_pair(docx, pdf, misdirect=True)
            req, render, spec, out = [root/f"{s}.json" for s in ("req", "render", "spec", "sheet")]
            spec.write_text('{"roles":{},"requirements":[]}')
            def invoke(*args):
                return native.main(list(map(str, args)))
            invoke("prepare-capture", docx, "--editor", "wps", "--out", req)
            invoke("describe-wps-export", docx, pdf, "--version", "12.1.0", "--system", "Darwin", "--out", render)
            self.assertEqual(invoke("review-route", docx, "--pdf", pdf, "--capture-request", req,
                                    "--render-report", render, "--format-spec", spec, "--out", out), 2)
            sheet = native.strict_json_read(out)
            self.assertNotIn("editor_interaction_template", sheet)
            self.assertEqual(sheet["formal_status"], "hold")
            self.assertEqual(sheet["mechanical_toc_folio"]["status"], "hold")
            self.assertEqual(sheet["mechanical_styleref"]["status"], "verified")
            self.assertEqual([p["physical_pdf_page"] for p in sheet["page_facts"]], list(range(1, 13)))
            self.assertEqual(sheet["page_facts"][-1]["pdf_page_label"], "View-52")
            self.assertEqual(sheet["page_facts"][-1]["visible_folio_text_candidates"], ["10"])
            self.assertEqual(sheet["page_facts"][-1]["visible_folio_status"], "candidate_text_only_unconfirmed")

    def test_web_route_and_blank_witness_never_assert_pass_or_change_input(self):
        import dual_native_release as native
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docx, pdf = root/"test.docx", root/"test.pdf"
            mixed_pair(docx, pdf)
            pins = [file_record(x) for x in (docx, pdf)]
            out, capture, render, spec, paired = [root/f"{key}.json" for key in ("route", "req", "render", "spec", "paired")]
            spec.write_text('{"roles":{},"requirements":[]}')
            def invoke(*args):
                return native.main(list(map(str, args)))
            self.assertEqual(invoke("review-route", docx, "--out", out), 0)
            report = native.strict_json_read(out)
            self.assertEqual(report["web_review"]["mode"], "original_navigation")
            self.assertEqual(report["web_review"]["word"], ["导航", "标题"])
            self.assertEqual(report["web_review"]["wps"], ["视图", "大纲"])
            self.assertNotIn("editor_interaction_template", report)
            invoke("prepare-capture", docx, "--editor", "wps", "--out", capture)
            invoke("describe-wps-export", docx, pdf, "--version", "12.1.0", "--system", "Darwin", "--out", render)
            args = ("review-route", docx, "--pdf", pdf, "--capture-request", capture, "--render-report", render,
                    "--format-spec", spec)
            self.assertEqual(invoke(*args, "--out", paired), 0)
            plan = native.strict_json_read(paired)
            for obj in (report, plan):
                self.assertEqual(obj["formal_status"], "hold")
                self.assertFalse(obj["submission_ready"] or obj["native_verified"] or obj["web_verified"])
            blank = plan["editor_interaction_template"]
            self.assertIsNone(blank["reopened_docx_sha256"])
            self.assertIsNone(blank["headers"]["12"]["reopened"])
            clicks = blank["toc"]["beta"]["clicks"]
            self.assertEqual(set(clicks), {"title", "folio_center", "folio_char_1", "folio_char_2"})
            self.assertTrue(all(value is None for click in clicks.values() for value in click.values()))
            self.assertEqual(plan["mechanical_toc_folio"]["rows"][-1]["target_viewer_label"], "View-52")
            self.assertEqual(pins, [file_record(x) for x in (docx, pdf)])
            with self.assertRaises(SystemExit):
                invoke(*args, "--out", docx)
            self.assertEqual(pins, [file_record(x) for x in (docx, pdf)])
            with pdf.open("ab") as stream:
                stream.write(b"\n% A different file")
            with self.assertRaisesRegex(SystemExit, "2"):
                invoke(*args, "--out", root/"changed.json")
            self.assertFalse((root/"changed.json").exists())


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
