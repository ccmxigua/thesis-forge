"""Generated fixtures only. No live editor, production receipt or release assertion."""
import json
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from subprocess import run as execute
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from docx import Document
from tests.test_native_toc_folio_gate import docfile, pdffile, node
from tests.test_post_native_toc_candidate import receipt, run, sha
from native_toc_cache_diagnostic import compare

ROOT = Path(__file__).resolve().parents[1]
DOC = "word/document.xml"


def members(p):
    with ZipFile(p) as z:
        return {n:z.read(n) for n in z.namelist()}


def rewrite(p, transform):
    with ZipFile(BytesIO(p.read_bytes())) as old, ZipFile(p, "w") as new:
        for n in old.namelist():
            value = old.read(n)
            new.writestr(n, transform(value) if n == DOC else value)
        new.comment = b"fixture comment"


def row(name="a", title="Afterword", label="12", physical=8, footer="8"):
    return dict(anchor=name, heading=title, old_folio=label, physical_page=physical,
                printed_footer=footer)


class Fixture(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src, self.pdf, self.obs, self.dst, self.post, self.pre = [
            Path(folder.name)/name for name in ("source.docx", "paper.pdf", "map.json",
                                                 "candidate.docx", "copy.docx", "before.docx")]
        docfile(self.src)
        docfile(self.pre)
        pdffile(self.pdf)


class CacheBytesTests(Fixture):
    def attempt(self, *, rows=None, mode="cache_only"):
        self.attempts = getattr(self,"attempts",0) + 1
        self.dst = self.src.parent / f"output-{self.attempts}.docx"
        receipt(self.src, self.pdf, self.obs, rows=rows)
        before = self.src.read_bytes()
        result = run(self.src, self.pdf, self.obs, self.dst, mode=mode)
        self.assertEqual(self.src.read_bytes(), before)
        for k in ("native_verified", "native_refresh_pass", "submission_ready", "native_observer_authenticated"):
            self.assertIs(result[k], False)
        return result

    def expect_hold(self, mode="cache_only"):
        result = self.attempt(mode=mode)
        self.assertEqual(result["status"], "hold", result)
        self.assertTrue(result["findings"])
        self.assertFalse(self.dst.exists())

    def test_byte_delta_preserves_bom_attribute_spelling_and_archive_comment(self):
        def surface(raw):
            head = b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8" standalone="yes"?>\r\n'
            body = raw.split(b"?>",1)[1].lstrip()
            return head + body.replace(b"<w:t>12</w:t>", b"<w:t xml:space='preserve' >12</w:t>")
        rewrite(self.src, surface)
        a = members(self.src)
        r = self.attempt()
        self.assertEqual(r["status"], "candidate_requires_native_review", r)
        expected = a[DOC].replace(b" >12</w:t>", b" >8</w:t>")
        self.assertNotEqual(a[DOC], expected)
        self.assertEqual(members(self.dst)[DOC], expected)
        self.assertTrue(members(self.dst)=={**a, DOC:expected})
        with ZipFile(self.dst) as z:
            self.assertEqual(z.comment, b"fixture comment")
        self.assertEqual(r["cache_text_byte_edits"], 1)
        self.assertTrue(r["cache_text_bytes_only"])

    def test_native_local_namespace_alias_preserved_by_exact_cache_only_inverse(self):
        def local_alias(raw):
            target = raw.index(b"<w:t>Afterword</w:t>")
            start = raw.rfind(b"<w:p>", 0, target)
            self.assertGreaterEqual(start, 0)
            tag = (b'<w:p xmlns:wp14="http://schemas.microsoft.com/office/word/2010/wordml" '
                   b'wp14:textId="12345678">')
            return raw[:start] + tag + raw[start+len(b"<w:p>"):]
        rewrite(self.src, local_alias)
        before = members(self.src)
        result = self.attempt()
        self.assertEqual(result["status"], "candidate_requires_native_review", result)
        self.assertEqual(members(self.dst), {**before, DOC:before[DOC].replace(b">12</w:t>", b">8</w:t>",1)})
        self.assertTrue(result["cache_text_bytes_only"])
        # Structural replacement retains the stronger prior whole-row inverse.
        self.expect_hold(mode="split_hyperlinks")

    def test_cache_only_inverse_rejects_unrelated_mutation_even_with_row_in_scope(self):
        from unittest.mock import patch
        import post_native_toc_candidate as implementation
        original = implementation.inspect_nested_row
        def unintended(frame, toc, anchor):
            result = original(frame, toc, anchor)
            # Simulate an erroneous writer changing non-cache text in the same
            # TOC row. A complete-row reversal could hide this deviation.
            row = result[0]
            title = next(n for n in row.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")
                         if n.text == "Afterword")
            title.text = "Unauthorized alternative"
            return result
        with patch.object(implementation, "inspect_nested_row", side_effect=unintended):
            result=self.attempt()
        self.assertEqual(result["status"],"hold")
        self.assertIn("non_toc_document_changed", result["findings"])
        self.assertFalse(self.dst.exists())

    def test_same_token_in_ordinary_body_and_comment_is_not_a_target(self):
        d = Document(self.src)
        d.add_paragraph("12")
        d.save(self.src)
        rewrite(self.src, lambda b:b.replace(b"<w:body>", b"<w:body><!-- <w:t>12</w:t> -->", 1))
        xml = members(self.src)[DOC]
        self.assertEqual(xml.count(b"<w:t>12</w:t>"), 3)
        r = self.attempt()
        self.assertEqual(r["status"],"candidate_requires_native_review", r)
        left, first, target, last = xml.split(b"<w:t>12</w:t>")
        self.assertEqual(members(self.dst)[DOC],
                         left+b"<w:t>12</w:t>"+first+b"<w:t>8</w:t>"+target+b"<w:t>12</w:t>"+last)

    def test_same_cache_two_headings_only_wrong_entry_changes(self):
        docfile(self.src, page="8", second="8")
        pdffile(self.pdf, displayed="8", second="8")
        # The shared two-heading helper prints 8 on both target pages.
        # Make the first synthetic footer 7 and confirm the independent map.
        import fitz
        with fitz.open(stream=self.pdf.read_bytes(), filetype="pdf") as f:
            page=f[6]
            page.add_redact_annot((280,730,340,780))
            page.apply_redactions()
            page.insert_text((300,760),"7")
            self.pdf.write_bytes(f.tobytes())
        a = members(self.src)
        r = self.attempt(rows=[row(label="8",physical=7,footer="7"), row("b","Other chapter","8")])
        self.assertEqual(r["status"],"candidate_requires_native_review", r)
        self.assertEqual(r["cache_text_byte_edits"],1)
        self.assertEqual(r["changed_anchors"],["a"])
        self.assertEqual(members(self.dst)[DOC],a[DOC].replace(b"<w:t>8</w:t>",b"<w:t>7</w:t>",1))

    def test_multiple_changed_lengths_are_token_bound(self):
        docfile(self.src, page="123", second="4567", same_page=True)
        pdffile(self.pdf, displayed="123", second="4567", same_page=True)
        a = members(self.src)
        r = self.attempt(rows=[row(label="123"),row("b","Other chapter","4567")])
        self.assertEqual(r["status"],"candidate_requires_native_review",r)
        self.assertEqual(r["cache_text_byte_edits"],2)
        self.assertEqual(members(self.dst)[DOC],a[DOC].replace(b">123</w:t>",b">8</w:t>").replace(
            b">4567</w:t>",b">8</w:t>"))

    def test_entities_or_cdata_in_token_hold_without_partial_output(self):
        for value in (b"1&#50;", b"<![CDATA[12]]>", b"&#49;2", b"1<!--test-->2"):
            with self.subTest(value=value):
                docfile(self.src)
                rewrite(self.src, lambda b:b.replace(b">12</w:t>",b">"+value+b"</w:t>"))
                self.expect_hold()

    def test_protection_tracking_changes_and_permissions_hold_for_both_modes(self):
        for name, attrs in (("documentProtection", {"enforcement":"0"}),("documentProtection",{"enforcement":"1"}),
                            ("writeProtection",{}),("trackRevisions",{}),("trackRevisions",{"val":"true"}),
                            ("trackRevisions",{"val":"maybe"}),("trackRevisions",{"val":"false","other":"1"}),
                            ("repeated",{}),("permission",{}),("change",{})):
            with self.subTest(name=name,attrs=attrs):
                docfile(self.src)
                d=Document(self.src)
                if name=="repeated":
                    for _ in range(2):d.settings.element.append(node("trackRevisions",val="false"))
                elif name=="permission":
                    d.paragraphs[2]._p.insert(0,node("permStart",id="72"))
                    d.paragraphs[2]._p.append(node("permEnd",id="72"))
                elif name=="change":
                    d.paragraphs[2]._p.get_or_add_pPr().append(node("pPrChange",id="1"))
                else:
                    d.settings.element.append(node(name,**attrs))
                d.save(self.src)
                for mode in ("cache_only","split_hyperlinks"):
                    self.expect_hold(mode)

    def test_preserve_the_existing_post_refresh_explicit_tracking_off_case(self):
        for val in ("0","false","off"):
            with self.subTest(val=val):
                docfile(self.src)
                d=Document(self.src)
                d.settings.element.append(node("trackRevisions",val=val))
                d.save(self.src)
                r=self.attempt()
                self.assertEqual(r["status"],"candidate_requires_native_review",r)
                self.assertEqual(members(self.src)["word/settings.xml"],members(self.dst)["word/settings.xml"])

    def test_lock_in_control_or_invisible_input_blocks(self):
        for choice in ("lock","vanish","inherited","missing","mapped","implicit"):
            with self.subTest(choice=choice):
                docfile(self.src)
                d=Document(self.src)
                if choice in ("lock","mapped"):
                    control,pr,content=node("sdt"),node("sdtPr"),node("sdtContent")
                    pr.append(node("lock",val="sdtContentLocked")if choice=="lock"else node("dataBinding"))
                    control.append(pr);control.append(content)
                    pp=d.paragraphs
                    pp[1]._p.addprevious(control)
                    for p in pp[1:3]:content.append(p._p)
                elif choice=="vanish":
                    d.paragraphs[-1].runs[0].font.hidden=True
                elif choice=="inherited":
                    d.styles["Heading 1"].font.hidden=True
                elif choice=="missing":
                    d.paragraphs[2]._p.get_or_add_pPr().insert(0,node("pStyle",val="NoStyle"))
                else:d.styles["Normal"].font.hidden=True
                d.save(self.src)
                self.expect_hold()

    def test_active_page_footer_must_be_visible_unlocked_and_current(self):
        from docx.oxml.ns import qn
        for state in ("locked", "dirty", "unknown", "dirty_end", "hidden_style", "simple_lock", "locked_control"):
            for mode in ("cache_only", "split_hyperlinks"):
                with self.subTest(state=state, mode=mode):
                    docfile(self.src)
                    d = Document(self.src)
                    para = d.sections[0].footer.paragraphs[0]
                    marks = list(para._p.iter(qn("w:fldChar")))
                    if state == "hidden_style":
                        d.styles["Footer"].font.hidden = True
                    elif state == "simple_lock":
                        para.clear()
                        simple = node("fldSimple", instr=" PAGE ", fldLock="true")
                        r = node("r")
                        t = node("t")
                        t.text = "8"
                        r.append(t)
                        simple.append(r)
                        para._p.append(simple)
                    elif state == "locked_control":
                        control, pr, content = node("sdt"), node("sdtPr"), node("sdtContent")
                        pr.append(node("lock", val="sdtContentLocked"))
                        control.append(pr)
                        control.append(content)
                        para._p.addprevious(control)
                        content.append(para._p)
                    else:
                        name = "w:fldLock" if state == "locked" else "w:dirty"
                        marks[-1 if state == "dirty_end" else 0].set(qn(name), "bogus" if state == "unknown" else "true")
                    d.save(self.src)
                    self.expect_hold(mode)

    def test_dormant_even_page_footer_is_preserved_without_using_its_result(self):
        doc = Document(self.src)
        p = doc.sections[0].even_page_footer.paragraphs[0]
        p._p.append(node("fldSimple", instr=" PAGE ", dirty="true"))
        doc.settings.element.append(node("evenAndOddHeaders", val="off"))
        doc.save(self.src)
        result = self.attempt()
        self.assertEqual(result["status"], "candidate_requires_native_review", result)
        before, after = members(self.src), members(self.dst)
        self.assertEqual([k for k in before if before[k] != after[k]], [DOC])

    def test_recovered_pdf_and_boundary_crossing_word_cannot_supply_the_printed_folio(self):
        import fitz
        for state in ("recovered", "crossing", "cropped"):
            with self.subTest(state=state):
                pdffile(self.pdf)
                if state == "recovered":
                    raw = self.pdf.read_bytes()
                    self.pdf.write_bytes(raw[:raw.rindex(b"startxref")])
                    with fitz.open(stream=self.pdf.read_bytes(), filetype="pdf") as file:
                        self.assertTrue(file.is_repaired)
                else:
                    with fitz.open(stream=self.pdf.read_bytes(), filetype="pdf") as file:
                        page = file[7]
                        if state == "crossing":
                            page.insert_text((82, 723), "Second lower-band word")
                            self.assertTrue(any(w[1] < 720 < w[3] for w in page.get_text("words")))
                        else:
                            page.set_mediabox(fitz.Rect(0, 0, 620, 792))
                            page.set_cropbox(fitz.Rect(0, 0, 612, 792))
                            self.assertNotEqual(page.rect, page.mediabox)
                        self.pdf.write_bytes(file.tobytes())
                self.expect_hold()

    def test_split_wrapper_does_not_claim_byte_only_edits(self):
        r=self.attempt(mode="split_hyperlinks")
        self.assertEqual(r["status"],"candidate_requires_native_review",r)
        self.assertIs(r["cache_text_bytes_only"],False)
        self.assertIsNone(r["cache_text_byte_edits"])


class BoundaryTests(Fixture):
    def compare(self, *, with_pdf=True, copy=True, **kwargs):
        if copy:copyfile(self.src,self.post)
        opts=dict(after_pdf=self.pdf,after_pdf_sha=sha(self.pdf),post_pdf_docx=self.post,
                  pdf_origin="print") if with_pdf else {}
        opts.update(kwargs)
        r=compare(self.pre,self.src,before_sha=sha(self.pre),after_sha=sha(self.src),target_boundaries=True,**opts)
        self.assertFalse(any(r[k]for k in ("submission_ready","native_verified","interactive_click_verified",
                                           "printed_folios_verified","whole_refresh_verified")))
        return r

    def read(self, **kwargs):
        r=self.compare(**kwargs)
        self.assertEqual(r["status"],"diagnostic_only",r.get("findings"))
        b=r["after"]["target_boundaries"]
        self.assertFalse(b["native_verified"] or b["submission_ready"] or b["same_revision_verified"])
        self.assertIsNone(b["suggested_offset"])
        return b["rows"]

    def test_direct_section_start_and_independent_physical_and_printed_facts(self):
        docfile(self.src,page="6",second="7")
        pdffile(self.pdf,displayed="6",second="7",footer="25")
        a,b=self.read()
        self.assertEqual((a["boundary"],b["boundary"]),("other_paragraph","section_end"))
        self.assertEqual(b["target_section"],2)
        self.assertEqual(b["pgNumType"],{"fmt":"decimal","start":"4"})
        self.assertEqual((b["physical_page"],b["printed_footer"],b["cached_folio"]),(8,"25","7"))
        self.assertIs(b["cached_equals_previous_physical_page"],True)
        self.assertIs(b["cached_equals_printed_footer"],False)
        self.assertIs(b["directly_after_section_end"],True)
        self.assertIsNone(b["editor_click"])

    def test_same_printed_page_distinct_rows(self):
        docfile(self.src,page="7",second="8",same_page=True)
        pdffile(self.pdf,displayed="7",second="8",same_page=True)
        a,b=self.read()
        self.assertEqual([v["physical_page"] for v in (a,b)],[8,8])
        self.assertEqual(a["same_page_other_anchors"],["b"])
        self.assertEqual(b["same_page_other_anchors"],["a"])
        self.assertEqual([v["cached_equals_physical_page"] for v in (a,b)],[False,True])
        self.assertEqual([v["cached_equals_printed_footer"]for v in (a,b)],[False,True])

    def test_adjacent_empty_paragraph_is_distinct_from_a_section_start(self):
        docfile(self.src,page="7",second="8")
        pdffile(self.pdf,displayed="7",second="8")
        d=Document(self.src)
        s=node("p");pr=node("pPr")
        pr.append(node("spacing",line="1",lineRule="exact",before="0",after="0"));s.append(pr)
        d.paragraphs[-1]._p.addprevious(s)
        d.save(self.src)
        row2=self.read()[1]
        self.assertEqual((row2["boundary"],row2["empty_paragraphs_before"]),("section_end",1))
        self.assertFalse(row2["directly_after_section_end"])
        self.assertTrue(row2["cached_equals_printed_footer"])

    def test_only_a_standalone_explicit_page_break_counts(self):
        for typ in ("page","textWrapping","column"):
            with self.subTest(typ=typ):
                docfile(self.src)
                d=Document(self.src)
                p=node("p");r=node("r");r.append(node("br",type=typ));p.append(r)
                d.paragraphs[-1]._p.addprevious(p);d.save(self.src)
                a=self.read(with_pdf=False)[0]
                self.assertEqual(a["boundary"],"page_break" if typ=="page"else "other_paragraph")
                self.assertIsNone(a["physical_page"])
                self.assertIsNone(a["cached_equals_printed_footer"])
                self.assertIsNone(a["same_page_other_anchors"])

    def test_preceding_bookmark_or_styled_blank_is_not_a_plain_empty_gap(self):
        for kind in ("bookmark","style","line","drawing","text"):
            with self.subTest(kind=kind):
                docfile(self.src)
                d=Document(self.src);p=node("p")
                if kind=="bookmark":
                    p.append(node("bookmarkStart",name="decoy",id="99"));p.append(node("bookmarkEnd",id="99"))
                elif kind=="style":
                    pr=node("pPr");pr.append(node("pStyle",val="Normal"));p.append(pr)
                else:
                    r=node("r");r.append(node({"line":"br","drawing":"drawing","text":"t"}[kind]));p.append(r)
                d.paragraphs[-1]._p.addprevious(p);d.save(self.src)
                a=self.read(with_pdf=False)[0]
                self.assertEqual((a["boundary"],a["empty_paragraphs_before"]),("other_paragraph",0))

    def test_strict_source_ambiguity_does_not_join_to_a_pdf(self):
        d=Document(self.src)
        for sid,label in [("A","TOC 1"),("B","toc 1")]:
            st=node("style",type="paragraph",styleId=sid);st.append(node("name",val=label))
            d.styles.element.append(st)
        d.save(self.src)
        a=self.read()[0]
        self.assertIsNone(a["physical_page"])
        self.assertIsNone(a["printed_footer"])
        self.assertTrue(a["issues"])

    def test_unobserved_footer_never_derived_from_page_or_old_cache(self):
        pdffile(self.pdf,duplicate_footer=True)
        a=self.read()[0]
        self.assertIsNone(a["printed_footer"])
        self.assertIsNone(a["cached_equals_printed_footer"])
        self.assertIn("footer_candidate_unresolved",a["issues"])

    def test_mismatched_pdf_row_never_links_wrong_cache_to_a_footer(self):
        pdffile(self.pdf,displayed="13")
        a=self.read()[0]
        self.assertIsNone(a["physical_page"])
        self.assertIsNone(a["printed_footer"])
        self.assertIn("pdf_label_cache_mismatch",a["issues"])

    def test_pdf_diagnostic_needs_named_origin_and_matching_post_download(self):
        for kw in [dict(pdf_origin="unspecified"),dict(post_pdf_docx=None),dict(post_pdf_docx=self.src)]:
            with self.subTest(kw=kw):
                self.assertEqual(self.compare(**kw)["status"],"hold")
        self.post.write_bytes(b"separate revision")
        self.assertEqual(self.compare(copy=False)["status"],"hold")

    def test_flag_is_opt_in_and_real_cli_is_packaged(self):
        r=compare(self.pre,self.src,before_sha=sha(self.pre),after_sha=sha(self.src))
        self.assertNotIn("target_boundaries",r["after"])
        p=ROOT/"scripts/native_toc_cache_diagnostic.py"
        opts=["--before-sha256",sha(self.pre),"--after-sha256",sha(self.src),"--target-boundaries"]
        proc=execute([sys.executable,"-B",str(p),str(self.pre),str(self.src),*opts],capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["after"]["target_boundaries"]["rows"][0]["anchor"],"a")
        policy=json.loads((ROOT/"skill-package.json").read_bytes())
        self.assertEqual(policy["entrypoints"]["native_toc_cache_diagnostic"],p.relative_to(ROOT).as_posix())
        self.assertIn("tests/test_toc_boundary_cache.py",policy["include"])
