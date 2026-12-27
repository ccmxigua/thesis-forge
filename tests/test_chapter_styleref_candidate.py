"""A reversible chapter-style probe is never a native header or TOC verdict."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json
import subprocess
import sys

from docx import Document
from docx.oxml.ns import qn
from lxml import etree as ET

from tests.test_bookmark_ref_header_candidate import digest, fixture as detached_fixture
from tests.test_native_toc_folio_gate import node
from tests.test_word_web_header_candidate import field, complex_field

ROOT = Path(__file__).resolve().parents[1]
BINDINGS = {3: "SectionThree", 4: "Chapter_Four"}


def fixture(root, *, complex_header=False, rename=False, shared=False, odd=False, extra_title=False):
    """Construct an independent pre-TOC specimen without any detached header stories."""
    src, dst = root / "anonymous.docx", root / "probe.docx"
    doc = Document()
    doc.settings.odd_and_even_pages_header_footer = odd
    doc.add_paragraph("Cover")
    front = doc.add_section()
    doc.add_paragraph("Front matter")
    front._sectPr.find(qn("w:cols")).addprevious(node("pgNumType", fmt="upperRoman", start="7"))
    front.footer.is_linked_to_previous = False
    field(front.footer.paragraphs[0], r" PAGE \* ROMAN ", "VII")
    for i, title in enumerate(("First heading", "Second heading"), 3):
        sec = doc.add_section()
        for item in sec._sectPr.xpath("./w:pgNumType"):
            sec._sectPr.remove(item)
        sec._sectPr.find(qn("w:cols")).addprevious(node("pgNumType", fmt="decimal", **({"start": "9"} if i == 3 else {})))
        if i == 3 or not shared:
            sec.header.is_linked_to_previous = False
            form = complex_field if complex_header else field
            form(sec.header.paragraphs[0], " STYLEREF 1 ", title)
        else:
            prior = doc.sections[2]._sectPr.xpath("./w:headerReference")[0]
            sec._sectPr.insert(0, deepcopy(prior))
        sec.footer.is_linked_to_previous = False
        field(sec.footer.paragraphs[0], " PAGE ", str(i+6))
        p = doc.add_heading(title + (" revised" if rename and i == 4 else ""), 1)
        p._p.insert(1, node("bookmarkStart", name=f"_Toc700{i}", id=str(i)))
        p._p.append(node("bookmarkEnd", id=str(i)))
        doc.add_paragraph("Body content")
    if extra_title:
        doc.add_heading("Another heading", 1)
    doc.save(src)
    return src, dst


def prepare(src, dst, **opts):
    from chapter_styleref_candidate import prepare_candidate
    values = {"anonymous_control": True, "bindings": BINDINGS, "expected_sha": digest(src), **opts}
    return prepare_candidate(src, dst, **values)


class ChapterStyleCandidateTests(TestCase):
    def assert_hold(self, src, dst, **opts):
        raw = src.read_bytes()
        result = prepare(src, dst, **opts)
        self.assertEqual(result["status"], "hold", result)
        self.assertTrue(result["findings"])
        self.assertFalse(result["submission_ready"])
        self.assertEqual(src.read_bytes(), raw)
        self.assertFalse(dst.exists())

    def test_inverse_restores_all_stories_and_preserves_original_headings(self):
        for complex_field in (False, True):
            with self.subTest(complex=complex_field), TemporaryDirectory() as td:
                src, dst = fixture(Path(td), complex_header=complex_field)
                doc = Document(src)
                # A front-matter heading of the same level must not be rebound.
                doc.paragraphs[2].style = "Heading 1"
                doc.save(src)
                with ZipFile(src, "a") as z:
                    z.comment = b"anonymous-probe"
                raw = src.read_bytes()
                result = prepare(src, dst)
                self.assertEqual(result["status"], "candidate_requires_native_review", result)
                self.assertEqual(result["source_sha256"], digest(src))
                self.assertEqual(result["candidate_sha256"], digest(dst))
                for flag in ("native_live_update_pass", "native_verified", "submission_ready", "toc_repair"):
                    self.assertFalse(result[flag])
                self.assertEqual(src.read_bytes(), raw)
                self.assertEqual(result["school_scope"], "diagnostic_only")
                saved = Document(dst)
                self.assertEqual(saved.paragraphs[2].style.style_id, "Heading1")
                self.assertEqual([p.text for p in saved.paragraphs], [p.text for p in doc.paragraphs])
                with ZipFile(src) as a, ZipFile(dst) as b:
                    self.assertEqual((a.comment, a.namelist()), (b.comment, b.namelist()))
                    expected = {"word/document.xml", "word/styles.xml"}
                    for index, name in BINDINGS.items():
                        section = saved.sections[index-1]
                        part = str(section.header.part.partname).lstrip("/")
                        expected.add(part)
                        self.assertEqual([p.text for p in saved.paragraphs if p.style.style_id == name],
                                         ["First heading" if index == 3 else "Second heading"])
                        self.assertEqual(saved.styles[name].base_style.style_id, "Heading1")
                        self.assertEqual(saved.styles[name].element.xpath("./w:pPr/w:outlineLvl/@w:val"), ["0"])
                        header = section.header.paragraphs[0]._p
                        self.assertEqual(header.xpath(".//w:fldSimple/@w:instr|.//w:instrText/text()"),
                                         [f' STYLEREF "{name}" '])
                        self.assertEqual(header.xpath(".//w:t/text()"),
                                         doc.sections[index-1].header.paragraphs[0]._p.xpath(".//w:t/text()"))
                    self.assertEqual({n for n in a.namelist() if a.read(n) != b.read(n)}, expected)
                    self.assertEqual(set(result["changed_parts"]), expected)
                    for part in expected:
                        root = ET.fromstring(b.read(part))
                        for element in list(root.iter()):
                            if element.tag == qn("w:pStyle") and element.get(qn("w:val")) in BINDINGS.values():
                                element.set(qn("w:val"), "Heading1")
                            if element.tag == qn("w:style") and element.get(qn("w:styleId")) in BINDINGS.values():
                                element.getparent().remove(element)
                            if element.tag == qn("w:instrText"):
                                element.text = " STYLEREF 1 "
                            if element.tag == qn("w:fldSimple"):
                                element.set(qn("w:instr"), " STYLEREF 1 ")
                        self.assertEqual(ET.tostring(root, method="c14n"),
                                         ET.tostring(ET.fromstring(a.read(part)), method="c14n"))

    def test_real_cli_explicit_opt_in_and_duplicate_binding(self):
        with TemporaryDirectory() as td:
            src, dst = fixture(Path(td), complex_header=True)
            cmd = [sys.executable, str(ROOT / "scripts/chapter_styleref_candidate.py"), str(src), str(dst),
                   "--source-sha256", digest(src), "--binding", "3:SectionThree", "--binding", "4:Chapter_Four"]
            for extra in ([], ["--anonymous-control", "--binding", "3:Override"]):
                proc = subprocess.run(cmd + extra, text=True, capture_output=True, timeout=60)
                self.assertNotEqual(proc.returncode, 0)
                self.assertFalse(dst.exists())
            proc = subprocess.run(cmd + ["--anonymous-control"], text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["candidate_sha256"], digest(dst))

    def test_scope_hash_collisions_and_dangling_link(self):
        with TemporaryDirectory() as td:
            src, dst = fixture(Path(td))
            for bindings in ({3: "Shared", 4: "shared"}, {4: "One"}, {3: "Valid", 5: "Invalid"},
                             {3: "_Toc", 4: "Other"}, {3: "Normal", 4: "Other"},
                             {3: "HEADING1", 4: "Other"}, {3: "Other", 4: "A"*41},
                             {True: "X", 2: "Y"}, {}, None):
                with self.subTest(bindings=bindings):
                    self.assert_hold(src, dst, bindings=bindings)
            for flag in (False, 1, None):
                self.assert_hold(src, dst, anonymous_control=flag)
            self.assert_hold(src, dst, expected_sha="0"*64)
            dst.symlink_to(dst.with_name("missing.docx"))
            self.assert_hold(src, dst)
            self.assertTrue(dst.is_symlink())
            dst.unlink()
            dst.write_bytes(b"existing")
            self.assertEqual(prepare(src, dst)["status"], "hold")
            self.assertEqual(dst.read_bytes(), b"existing")
            before = digest(src)
            self.assertEqual(prepare(src, src)["status"], "hold")
            self.assertEqual(digest(src), before)

    def test_detached_styleref_story_never_ignored(self):
        with TemporaryDirectory() as td:
            src, dst = detached_fixture(Path(td))
            self.assert_hold(src, dst)
            self.assertIn("pre_toc_field_scope_unresolved", prepare(src, dst)["findings"])

    def test_ambiguous_topology_or_stale_cache_never_converted(self):
        for opts in ({"shared": True}, {"extra_title": True}, {"odd": True}, {"rename": True}):
            with self.subTest(opts=opts), TemporaryDirectory() as td:
                self.assert_hold(*fixture(Path(td), **opts))

    def test_independent_boundary_challenges(self):
        for case in ("custom-base", "toc-row-id", "latent-compact", "effect-autoupdate",
                     "doc-default-numbering", "doc-default-page-break", "template-restyle",
                     "drawing", "dangling-anchor", "extra-style-name", "alias-label", "named-style"):
            with self.subTest(case=case), TemporaryDirectory() as td:
                src, dst = fixture(Path(td))
                doc = Document(src)
                opts = {}
                style = doc.styles["Heading 1"].element
                if case == "custom-base":
                    style.set(qn("w:customStyle"), "1")
                elif case == "toc-row-id":
                    opts["bindings"] = {3: "TOC1", 4: "Other"}
                elif case == "latent-compact":
                    doc.styles.element.xpath("./w:latentStyles")[0].append(node("lsdException", name="Chapter Four"))
                    opts["bindings"] = {3: "Valid", 4: "ChapterFour"}
                elif case == "effect-autoupdate":
                    style.append(node("autoRedefine"))
                elif case.startswith("doc-default"):
                    v = doc.styles.element.xpath("./w:docDefaults/w:pPrDefault/w:pPr")[0]
                    v.append(node("numPr" if case.endswith("numbering") else "pageBreakBefore"))
                elif case == "template-restyle":
                    doc.settings.element.append(node("linkStyles"))
                elif case == "drawing":
                    doc.paragraphs[0].runs[0]._r.append(node("drawing"))
                elif case == "dangling-anchor":
                    doc.paragraphs[0]._p.append(node("hyperlink", anchor="_Missing"))
                elif case == "extra-style-name":
                    style.append(node("name", val="Alternate heading"))
                elif case == "alias-label":
                    doc.styles["Title"].element.append(node("aliases", val="Heading 1"))
                else:
                    for sec in list(doc.sections)[-2:]:
                        sec.header.paragraphs[0]._p.xpath("./w:fldSimple")[0].set(qn("w:instr"), ' STYLEREF "heading 1" ')
                doc.save(src)
                if case == "named-style":
                    self.assertEqual(prepare(src, dst)["status"], "candidate_requires_native_review")
                else:
                    self.assert_hold(src, dst, **opts)

    def test_no_capture_no_fields_no_format_or_section_ambiguity(self):
        for mode in ("alias", "latent", "basedOn", "orphan-style", "character-ref", "front-ref",
                     "toc", "other-field", "protected", "revision", "locked", "switch", "numPr",
                     "hidden", "hidden-base", "body-break", "no-outline", "outline-override", "body-outline",
                     "extra-heading", "missing-footer", "restart", "odd-section", "title-page", "partial",
                     "foreign-operand", "not-a-paragraph", "dirty-page", "duplicate-style", "text-space"):
            with self.subTest(mode=mode), TemporaryDirectory() as td:
                src, dst = fixture(Path(td))
                doc = Document(src)
                p = next(p for p in doc.paragraphs if p.text == "Second heading")
                style = doc.styles["Heading 1"].element
                sec = doc.sections[-1]
                code = sec.header.paragraphs[0]._p.xpath(".//w:fldSimple")[0]
                if mode == "alias":
                    style.append(node("aliases", val="Unused, CHAPTER_FOUR"))
                elif mode == "latent":
                    doc.styles.element.xpath("./w:latentStyles")[0].append(node("lsdException", name="Chapter_Four"))
                elif mode == "basedOn":
                    doc.styles["Title"].element.xpath("./w:basedOn")[0].set(qn("w:val"), "Chapter_Four")
                elif mode == "orphan-style":
                    doc.paragraphs[0]._p.get_or_add_pPr().append(node("pStyle", val="sectionthree"))
                elif mode == "character-ref":
                    doc.paragraphs[0].runs[0]._r.get_or_add_rPr().append(node("rStyle", val="Chapter_Four"))
                elif mode == "front-ref":
                    field(doc.sections[0].header.paragraphs[0], " STYLEREF 1 ", "Front")
                elif mode == "toc":
                    field(doc.paragraphs[0], r' TOC \o "1-3" \h \u ', "Table")
                elif mode == "other-field":
                    field(doc.paragraphs[0], " PAGE ", "1")
                elif mode in ("protected", "revision"):
                    doc.settings.element.append(node("documentProtection" if mode == "protected" else "trackRevisions"))
                elif mode == "locked":
                    code.set(qn("w:fldLock"), "1")
                elif mode == "switch":
                    code.set(qn("w:instr"), r" STYLEREF 1 \l ")
                elif mode == "numPr":
                    style.xpath("./w:pPr")[0].append(node("numPr"))
                elif mode == "hidden":
                    p.runs[0].font.hidden = True
                elif mode == "hidden-base":
                    doc.styles["Normal"].font.hidden = True
                elif mode == "body-break":
                    p.paragraph_format.page_break_before = True
                elif mode == "no-outline":
                    style.xpath("./w:pPr")[0].remove(style.xpath("./w:pPr/w:outlineLvl")[0])
                elif mode == "outline-override":
                    p._p.get_or_add_pPr().append(node("outlineLvl", val="9"))
                elif mode == "body-outline":
                    doc.paragraphs[-1]._p.get_or_add_pPr().append(node("outlineLvl", val="0"))
                elif mode == "extra-heading":
                    doc.add_heading("Another level one", 1)
                elif mode == "missing-footer":
                    sec.footer.paragraphs[0]._p.clear_content()
                elif mode == "restart":
                    sec._sectPr.append(node("pgNumType", start="10"))
                elif mode == "odd-section":
                    sec._sectPr.append(node("type", val="oddPage"))
                elif mode == "title-page":
                    sec.different_first_page_header_footer = True
                elif mode == "partial":
                    p._p.xpath("./w:bookmarkStart")[0].set(qn("w:colFirst"), "0")
                elif mode == "foreign-operand":
                    code.set(qn("w:instr"), ' STYLEREF "Normal" ')
                elif mode == "not-a-paragraph":
                    style.set(qn("w:type"), "character")
                elif mode == "dirty-page":
                    sec.footer.paragraphs[0]._p.xpath(".//w:fldSimple")[0].set(qn("w:dirty"), "1")
                elif mode == "duplicate-style":
                    style.set(qn("w:styleId"), "Normal")
                elif mode == "text-space":
                    p.runs[0].text = "Second heading "
                doc.save(src)
                self.assert_hold(src, dst)
