"""Synthetic print-band fixtures only. No native verification or automatic section inference."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math
import json
import subprocess
import shutil
import sys

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.oxml.ns import qn
import fitz

from tests.test_native_toc_folio_gate import node, field
from tests.test_section_story_diagnostic import sha
import section_story_diagnostic as story

ROOT = Path(__file__).resolve().parents[1]


class PrintedStoryTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.src, self.post, self.pdf = [self.root / v for v in ("before.docx","again.docx","output.pdf")]
        self.make_doc()
        self.make_print()

    def make_doc(self, first="off", even="true", two=False, continuous=False, identical=False, dynamic=False):
        d = Document()
        d.add_heading("New title",1)
        sec = d.sections[0]
        h = sec.header.paragraphs[0]
        if dynamic:
            field(h,' STYLEREF "Heading 1" ',"Old title")
        else:
            h.text = "Default"
        sec.even_page_header.paragraphs[0].text = "Even" if not identical else "Default"
        sec.first_page_header.paragraphs[0].text = "First"
        sec._sectPr.append(node("pgNumType",start="10",fmt="decimal"))
        if first is not None:
            sec._sectPr.append(node("titlePg",val=first))
        if even is not None:
            d.settings.element.append(node("evenAndOddHeaders",val=even))
        if two:
            d.add_section(WD_SECTION_START.CONTINUOUS if continuous else WD_SECTION_START.NEW_PAGE)
            d.add_heading("Second",1)
        d.save(self.src)
        shutil.copyfile(self.src,self.post)

    def make_print(self, titles=("Even","Default","Even"), hidden=False, extra=False, cross=False, rotated=False, footer_start=10):
        with fitz.open() as pdf:
            for i,t in enumerate(titles):
                pg = pdf.new_page(width=612,height=792)
                if t:
                    pg.insert_text((80,62 if cross else 45),t,render_mode=3 if hidden else 0)
                if extra:
                    pg.insert_text((90,25),"Another private line")
                pg.insert_text((70,120),"New title")
                pg.insert_text((72,165),"Private paragraph never output")
                pg.insert_text((302,750),str(i+footer_start))
                if rotated:
                    pg.set_rotation(90)
            pdf.save(self.pdf)

    def call(self, **changes):
        opts = dict(source_sha=sha(self.src), pdf_sha=sha(self.pdf), post_pdf_docx=self.post,
                    section_first_pages=[1], body_y_pt=(60,730), origin="print")
        opts.update(changes)
        before = {f.name:sha(f) for f in self.root.iterdir() if f.is_file()}
        r = story.observe_print(self.src,self.pdf,**opts)
        self.assertEqual(before,{f.name:sha(f) for f in self.root.iterdir() if f.is_file()})
        for v in [str(self.root),"Another private line","Private paragraph","New title","Old title"]:
            self.assertNotIn(v,json.dumps(r))
        for key in ("submission_ready","native_verified","interactive_click_verified",
                    "printed_folios_verified","native_live_update_pass","same_revision_verified",
                    "section_mapping_verified","whole_refresh_verified"):
            self.assertIs(r[key],False)
        return r

    def pages(self,**opts):
        r = self.call(**opts)
        self.assertEqual(r["status"],"diagnostic_only",r)
        return r["pages"]

    def blocked(self, **opts):
        r = self.call(**opts)
        self.assertEqual(r["status"],"hold",r)
        self.assertTrue(r["findings"])
        self.assertNotIn("pages",r)

    def test_page_ordinals_not_printed_numbers_and_no_toc_required(self):
        pages = self.pages()
        self.assertEqual([x["expected_variant"] for x in pages],["default","even","default"])
        self.assertEqual([x["lower_band"]["candidate"] for x in pages],["10","11","12"])
        self.assertEqual([x["matching_saved_variants"] for x in pages],[["even"],["default"],["even"]])
        self.assertEqual([x["expected_cache_relation"] for x in pages],["different"]*3)
        self.assertEqual([x["physical_page"] for x in pages],[1,2,3])

    def test_first_override_and_disabled_switches_are_independent(self):
        for first,even,expected in [("true","1",["first","even","default"]),("on","false",["first","default","default"]),
                                    ("0","off",["default"]*3),(None,None,["default"]*3)]:
            with self.subTest(first=first,even=even):
                self.make_doc(first,even)
                self.assertEqual([p["expected_variant"] for p in self.pages()],expected)

    def test_restart_ordinal_with_inherited_header_even_on_physical_page_two(self):
        self.make_doc(two=True)
        pages=self.pages(section_first_pages=[1,2])
        self.assertEqual([p["section_page"] for p in pages],[1,1,2])
        self.assertEqual([p["section"] for p in pages],[1,2,2])
        self.assertEqual([p["expected_variant"] for p in pages],["default","default","even"])
        self.assertEqual(pages[1]["expected_binding"],"inherited")
        self.assertEqual(pages[2]["expected_cache_relation"],"match")

    def test_ambiguous_visible_cache_keeps_all_matches(self):
        self.make_doc(identical=True)
        self.make_print(titles=("Default","Default"))
        self.assertEqual(self.pages()[0]["matching_saved_variants"],["default","even"])

    def test_dynamic_printed_change_is_separate_from_saved_cache(self):
        self.make_doc(even="0",dynamic=True)
        self.make_print(titles=("New title","Old title","Unrelated content"))
        changed,old,other=self.pages()
        self.assertEqual(changed["expected_cache_relation"],"different")
        self.assertTrue(changed["upper_equals_first_body_line"])
        self.assertEqual(old["expected_cache_relation"],"match")
        self.assertFalse(old["upper_equals_first_body_line"])
        self.assertEqual(other["matching_saved_variants"],[])
        self.assertNotIn("Unrelated content",json.dumps(other))

    def test_no_assumption_from_ambiguous_or_invisible_ink(self):
        for choice in [dict(extra=True),dict(hidden=True),dict(cross=True),dict(titles=(None,))]:
            with self.subTest(choice=choice):
                self.make_print(**choice)
                p=self.pages()[0]
                self.assertIsNotNone(p["upper_band"]["issue"])
                self.assertIsNone(p["upper_band"]["text_sha256"])
                self.assertIsNone(p["upper_equals_first_body_line"])
                self.assertEqual(p["matching_saved_variants"],[])
                self.assertEqual(p["expected_cache_relation"],"unresolved")

    def test_no_guessing_boundaries_or_sections(self):
        self.make_doc(two=True)
        for first in ([],[1],[2,3],[1,1],[1,4],[1,False],[1,2.0],[1,2,3],None):
            with self.subTest(first=first):
                self.blocked(section_first_pages=first)
        self.make_doc(two=True,continuous=True)
        self.blocked(section_first_pages=[1,2])
        self.make_doc()
        for b in [(0,730),(70,800),(False,730),(math.nan,730),(60,math.inf),(-1,730),(730,60),None]:
            with self.subTest(b=b):
                self.blocked(body_y_pt=b)

    def test_post_copy_and_print_identity_required(self):
        self.blocked(origin="export")
        self.blocked(source_sha="3"*64)
        self.blocked(pdf_sha="4"*64)
        self.blocked(post_pdf_docx=self.src)
        self.blocked(post_pdf_docx=None)
        self.post.write_bytes(b"other revision")
        self.blocked()
        shutil.copyfile(self.src,self.post)
        self.make_print(rotated=True)
        self.blocked()

    def set_starts(self, *starts):
        d = Document(self.src)
        for section, item in zip(d.sections, starts, strict=True):
            sp = section._sectPr
            pg = sp.find(qn("w:pgNumType"))
            if item is None:
                sp.remove(pg)
            elif item == "missing":
                del pg.attrib[qn("w:start")]
            elif item == "foreign":
                pg.set("start", "25")
            elif item == "nested":
                wrapper = node("sectPrChange")
                wrapper.append(node("pgNumType", start="25"))
                sp.append(wrapper)
            elif item == "duplicate":
                sp.append(node("pgNumType", start="25"))
            else:
                pg.set(qn("w:start"), item)
        d.save(self.src)
        shutil.copyfile(self.src, self.post)

    def test_explicit_word_parity_kept_separate_from_section_ordinal(self):
        for start in (25, 26, 0):
            with self.subTest(start=start):
                self.make_doc()
                self.set_starts(str(start))
                titles = ("Even", "Default", "Even") if start % 2 == 0 else ("Default", "Even", "Default")
                self.make_print(titles=titles, footer_start=start)
                pages = self.pages()
                self.assertEqual([p["section_page"] for p in pages], [1, 2, 3])
                self.assertEqual([p["lower_band"]["candidate"] for p in pages], [str(i+start) for i in range(3)])
                self.assertEqual([p["expected_variant"] for p in pages], ["default", "even", "default"])
                self.assertEqual([p["expected_cache_relation"] for p in pages],
                                 ["different" if start % 2 == 0 else "match"] * 3)
                self.assertEqual([p["ms_word_start"] for p in pages], [start] * 3)
                self.assertEqual([p["ms_word_start_expected_variant"] for p in pages], [t.lower() for t in titles])
                self.assertEqual([p["ms_word_start_cache_relation"] for p in pages], ["match"] * 3)

    def test_inherited_headers_do_not_copy_the_previous_explicit_start(self):
        self.make_doc(two=True)
        self.set_starts("025", "26")
        pages = self.pages(section_first_pages=[1, 2])
        self.assertEqual([p["ms_word_start"] for p in pages], [25, 26, 26])
        self.assertEqual([p["ms_word_start_expected_variant"] for p in pages], ["default", "even", "default"])
        self.assertEqual([p["expected_variant"] for p in pages], ["default", "default", "even"])
        self.assertEqual([p["lower_band"]["candidate"] for p in pages], ["10", "11", "12"])
        self.assertEqual(pages[1]["expected_binding"], "inherited")
        self.make_doc(two=True)
        self.set_starts("25", "missing")
        self.assertEqual([p["ms_word_start_expected_variant"] for p in self.pages(section_first_pages=[1, 2])],
                         ["default", None, None])

    def test_no_word_parity_from_a_printed_footer_or_missing_start(self):
        for start in (None, "missing"):
            for first, even, expected in [("true", "true", ["first", None, None]),
                                          ("off", "true", [None] * 3),
                                          ("1", "0", ["first", "default", "default"]),
                                          ("0", "off", ["default"] * 3)]:
                with self.subTest(start=start, first=first, even=even):
                    self.make_doc(first=first, even=even)
                    self.set_starts(start)
                    pages = self.pages()
                    self.assertEqual([p["ms_word_start"] for p in pages], [None] * 3)
                    self.assertEqual([p["ms_word_start_expected_variant"] for p in pages], expected)
                    for p, label in zip(pages, expected):
                        if label is None:
                            self.assertEqual(p["ms_word_start_cache_relation"], "unresolved")
                        else:
                            self.assertEqual(p["ms_word_start_cache_relation"], p["expected_cache_relation"])

    def test_first_override_does_not_reset_parity_or_change_disabled_switches(self):
        for first, even, expected in [("true", "true", ["first", "default", "even"]),
                                      ("on", "false", ["first", "default", "default"]),
                                      ("0", "off", ["default"] * 3), (None, None, ["default"] * 3)]:
            with self.subTest(first=first, even=even):
                self.make_doc(first=first, even=even)
                self.set_starts("26")
                self.assertEqual([p["ms_word_start_expected_variant"] for p in self.pages()], expected)

    def test_ambiguous_or_unsupported_start_holds_without_fabricating_a_slot(self):
        for bad in ("not-an-int", "", "-1", "26x", "２６", "9" * 512, "foreign", "nested", "duplicate"):
            with self.subTest(value=bad[:18]):
                self.make_doc()
                self.set_starts(bad)
                self.blocked()

    def test_equal_saved_text_or_invisible_ink_cannot_identify_a_variant(self):
        self.make_doc(identical=True)
        self.make_print(titles=("Default",))
        page = self.pages()[0]
        self.assertEqual(page["matching_saved_variants"], ["default", "even"])
        self.assertEqual(page["ms_word_start_expected_variant"], "even")
        self.assertEqual(page["ms_word_start_cache_relation"], "match")
        self.make_print(hidden=True)
        self.assertEqual(self.pages()[0]["ms_word_start_cache_relation"], "unresolved")

    def test_real_entrypoint(self):
        script=ROOT/"scripts/section_story_diagnostic.py"
        r=subprocess.run([sys.executable,"-B",str(script),str(self.src),str(self.pdf),
                          "--source-sha256",sha(self.src),"--pdf-sha256",sha(self.pdf),
                          "--post-pdf-docx",str(self.post),"--origin","print","--body-y-pt","60","730",
                          "--section-first-pages","1"],text=True,capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout),self.call())
        policy=json.loads((ROOT/"skill-package.json").read_text())
        self.assertEqual(policy["entrypoints"]["section_story_diagnostic"],"scripts/section_story_diagnostic.py")

    def make_chapters(self, caches=("New title","Other chapter"), *, code=' STYLEREF "Heading 1" ',
                      inherited=False, duplicate=False, additional=False, dirty=False, protection=False):
        d=Document()
        if protection:
            d.settings.element.append(node("documentProtection",enforcement="0"))
        for i,title in enumerate(("New title","New title" if duplicate else "Other chapter")):
            s=d.add_section(WD_SECTION_START.NEW_PAGE) if i else d.sections[0]
            d.add_heading(title,1)
            d.add_paragraph("Private paragraph "+str(i))
            if additional and not i:
                d.add_heading("Unexpected second match",1)
            if inherited and i:
                continue
            s.header.is_linked_to_previous=False
            p=s.header.paragraphs[0]
            field(p,code,caches[i])
            if dirty and i:
                p._p.xpath('.//w:fldChar')[0].set(qn('w:dirty'),'true')
        d.save(self.src)
        shutil.copyfile(self.src,self.post)

    def chapter_observation(self, **opts):
        r=self.call(section_first_pages=[1,3],chapter_start_section=opts.pop("start",1),**opts)
        self.assertNotIn("Other chapter",json.dumps(r))
        self.assertNotIn("Unexpected second match",json.dumps(r))
        return r

    def test_chapter_relations_require_explicit_opt_in(self):
        self.make_chapters()
        self.make_print(titles=("New title","New title","Other chapter"))
        self.assertNotIn("chapter_cache",self.call(section_first_pages=[1,3]))
        r=self.chapter_observation()
        self.assertEqual(r["status"],"diagnostic_only",r)
        report=r["chapter_cache"]
        self.assertEqual(report["chapter_start_section"],1)
        self.assertEqual([x["cache_relation"] for x in report["sections"]],["match"]*2)
        self.assertEqual([x["printed_title_relation"] for x in report["pages"]],["match"]*3)
        self.assertEqual([x["section"] for x in report["pages"]],[1,1,2])
        self.assertFalse(report["editor_observed"])
        self.assertFalse(report["mapping_verified"])

    def test_cross_chapter_cache_holds_even_when_printed_heading_is_correct(self):
        self.make_chapters(caches=("Other chapter","Other chapter"),code=" STYLEREF 1 ",protection=True)
        self.make_print(titles=("New title","New title","Other chapter"))
        r=self.chapter_observation()
        self.assertEqual(r["status"],"hold")
        self.assertEqual(r["findings"],["chapter_saved_cache_mismatch"])
        a,b=r["chapter_cache"]["sections"]
        self.assertEqual([a["cache_relation"],b["cache_relation"]],["different","match"])
        self.assertEqual([a["cache_matches_title_of_section"],b["cache_matches_title_of_section"]],[2,2])
        self.assertEqual([x["printed_title_relation"] for x in r["chapter_cache"]["pages"]],["match"]*3)
        self.assertEqual([x["expected_cache_relation"] for x in r["pages"]],["different","different","match"])

    def test_stale_word_result_and_privacy(self):
        self.make_chapters(caches=("New title","Old title"))
        self.make_print(titles=("New title","New title","Other chapter"))
        r=self.chapter_observation()
        self.assertEqual(r["status"],"hold")
        self.assertIsNone(r["chapter_cache"]["sections"][1]["cache_matches_title_of_section"])
        self.assertEqual(r["findings"],["chapter_saved_cache_mismatch"])

    def test_identical_print_and_cache_errors_are_not_title_evidence(self):
        self.make_chapters(caches=("Old title","Old title"))
        self.make_print(titles=("Old title",)*3)
        self.assertEqual([x["expected_cache_relation"] for x in self.pages(section_first_pages=[1,3])],["match"]*3)
        r=self.chapter_observation()
        self.assertEqual(r["status"],"hold")
        self.assertEqual(set(r["findings"]),{"chapter_saved_cache_mismatch","chapter_printed_title_mismatch"})
        self.assertTrue(all(p["printed_title_relation"]=="different" for p in r["chapter_cache"]["pages"]))

    def test_wrong_or_hidden_print_alone_holds_on_all_body_pages(self):
        self.make_chapters()
        for title,why in (("Different","chapter_printed_title_mismatch"),(None,"chapter_printed_title_unresolved")):
            with self.subTest(why=why):
                self.make_print(titles=("New title",title,"Other chapter"))
                r=self.chapter_observation()
                self.assertEqual(r["status"],"hold")
                self.assertEqual(r["findings"],[why])
                self.assertEqual(r["chapter_cache"]["pages"][1]["physical_page"],2)

    def test_chapter_binding_rejects_ambiguous_scope(self):
        for opts in (dict(duplicate=True),dict(additional=True),dict(inherited=True),dict(dirty=True),
                     dict(code=' STYLEREF "Unbound token" ')):
            with self.subTest(opts=opts):
                self.make_chapters(**opts)
                r=self.chapter_observation()
                self.assertEqual(r["status"],"hold")
                self.assertTrue(r["findings"])
                self.assertNotIn("chapter_cache",r)
                self.assertNotIn("Unbound token",json.dumps(r))
        self.make_chapters()
        for start in (0, True, 2, 3, 1.0, "1"):
            with self.subTest(start=start):
                self.assertEqual(self.chapter_observation(start=start)["status"],"hold")
        self.make_doc(first="true",even="1",two=True,dynamic=True)
        self.assertEqual(self.chapter_observation()["status"],"hold")

    def test_chapter_mode_still_requires_bound_print_pair(self):
        self.make_chapters()
        self.make_print(titles=("New title","New title","Other chapter"))
        for opts in (dict(origin="export"),dict(source_sha="0"*64),dict(pdf_sha="f"*64),
                     dict(post_pdf_docx=self.src)):
            with self.subTest(options=list(opts)):
                r=self.chapter_observation(**opts)
                self.assertEqual(r["status"],"hold")
                self.assertNotIn("chapter_cache",r)
        self.post.write_bytes(b"changed")
        self.assertEqual(self.chapter_observation()["findings"],["post_pdf_copy_sha256_mismatch"])

    def test_chapter_cli_returns_nonzero_for_stale_cache(self):
        self.make_chapters(caches=("Other chapter","Other chapter"))
        self.make_print(titles=("New title","New title","Other chapter"))
        args=[sys.executable,"-B",str(ROOT/"scripts/section_story_diagnostic.py"),str(self.src),
              str(self.pdf),"--source-sha256",sha(self.src),"--pdf-sha256",sha(self.pdf),
              "--post-pdf-docx",str(self.post),"--origin","print","--body-y-pt","60","730",
              "--section-first-pages","1","3","--chapter-start-section","1"]
        proc=subprocess.run(args,capture_output=True)
        self.assertEqual(proc.returncode,2)
        self.assertFalse(proc.stderr,proc.stderr.decode())
        result=json.loads(proc.stdout)
        self.assertEqual(result["findings"],["chapter_saved_cache_mismatch"])
        self.assertFalse(result["native_verified"] or result["submission_ready"])

    def test_read_only_chapter_check_rejects_ambiguous_style_sources(self):
        for cause in ("duplicate_name","duplicate_pstyle","foreign_heading_content","numeric_name",
                      "numeric_alias","level_custom","level_outline","shadow_style"):
            with self.subTest(cause=cause):
                self.make_chapters(code=" STYLEREF 1 ")
                doc=Document(self.src)
                if cause=="duplicate_name":
                    doc.styles["Heading 1"].element.append(node("name",val="Heading 2"))
                if cause=="duplicate_pstyle":
                    doc.paragraphs[0]._p.get_or_add_pPr().append(node("pStyle",val="Normal"))
                if cause=="foreign_heading_content":
                    doc.paragraphs[0]._p.append(node("subDoc"))
                if cause=="numeric_name":
                    doc.styles["Heading 2"].element.find(qn("w:name")).set(qn("w:val"),"1")
                if cause=="numeric_alias":
                    doc.styles["Heading 2"].element.append(node("aliases",val="Other, 1"))
                if cause=="level_custom":
                    doc.styles["Heading 1"].element.set(qn("w:customStyle"),"true")
                if cause=="level_outline":
                    doc.styles["Heading 1"].element.xpath("./w:pPr/w:outlineLvl")[0].set(qn("w:val"),"5")
                if cause=="shadow_style":
                    props=doc.paragraphs[1]._p.get_or_add_pPr()
                    props.append(node("pStyle",val="Normal"))
                    props.append(node("pStyle",val="Heading1"))
                doc.save(self.src)
                shutil.copyfile(self.src,self.post)
                self.make_print(titles=("New title","New title","Other chapter"))
                r=self.chapter_observation()
                self.assertEqual(r["status"],"hold")
                self.assertNotIn("chapter_cache",r)
