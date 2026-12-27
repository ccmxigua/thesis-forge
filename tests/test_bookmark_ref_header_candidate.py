"""Anonymous STYLEREF to stable REF conversion and later controlled cache refresh."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from lxml import etree as ET

from tests.test_word_web_header_cache_refresh import edit_fixture
from tests.test_native_toc_folio_gate import node

ROOT = Path(__file__).resolve().parents[1]
BINDINGS = {3: "StableAlphaHeading", 4: "StableBetaHeading"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fixture(root, **flags):
    source = edit_fixture(root, **{"rename": False, **flags})
    doc = Document(source)
    for i, p in enumerate([p for p in doc.paragraphs if p.style.name == "Heading 1"], 1):
        p._p.insert(1, node("bookmarkStart", name=f"_Toc7100{i}", id=str(i)))
        p._p.append(node("bookmarkEnd", id=str(i)))
    doc.save(source)
    return source, root / "bound.docx"


def prepare(p, out, **opts):
    from bookmark_ref_header_candidate import prepare_binding
    kwargs = {"expected_sha": digest(p), "bindings": BINDINGS, "first_id": 101, **opts}
    return prepare_binding(p, out, **kwargs)


class BookmarkHeaderCandidateTests(TestCase):
    def test_exact_new_bindings_keep_original_toc_and_page_structure(self):
        for complex_field in (False, True):
            with self.subTest(complex=complex_field), TemporaryDirectory() as td:
                src, out = fixture(Path(td), complex_header=complex_field)
                before = src.read_bytes()
                result = prepare(src, out)
                self.assertEqual(result["status"], "candidate_requires_native_review", result)
                for key in ("native_live_update_pass", "native_verified", "submission_ready", "toc_repair"):
                    self.assertFalse(result[key])
                self.assertEqual(src.read_bytes(), before)
                self.assertEqual(result["candidate_sha256"], digest(out))
                self.assertEqual(result["source_sha256"], digest(src))
                with ZipFile(src) as a, ZipFile(out) as b:
                    self.assertEqual(a.namelist(), b.namelist())
                    self.assertEqual({n for n in a.namelist() if a.read(n) != b.read(n)},
                                     set(result["changed_parts"]))
                    self.assertEqual(len(result["changed_parts"]), 3)
                    self.assertIn("word/document.xml", result["changed_parts"])
                    old, new = [ET.fromstring(x.read("word/document.xml")) for x in (a, b)]
                    for element in list(new.iter()):
                        if element.get(qn("w:id")) in ("101", "102"):
                            element.getparent().remove(element)
                    self.assertEqual(ET.tostring(old, method="c14n"), ET.tostring(new, method="c14n"))
                doc = Document(out)
                headings = [p for p in doc.paragraphs if p.style.name == "Heading 1"]
                for i, title in enumerate(headings, 3):
                    self.assertEqual(title._p.xpath("./w:bookmarkStart/@w:name"),
                                     [f"_Toc7100{i-2}", BINDINGS[i]])
                    self.assertEqual(title._p.xpath("./w:bookmarkEnd/@w:id"), [str(i+98), str(i-2)])
                    header = doc.sections[i-1].header.paragraphs[0]._p
                    self.assertEqual(header.xpath(".//w:fldSimple/@w:instr|.//w:instrText/text()"),
                                     [f" REF {BINDINGS[i]} "])
                    self.assertEqual(header.xpath(".//w:t/text()"), [title.text])

    def test_bind_is_exposed_through_real_cache_entry_point(self):
        with TemporaryDirectory() as td:
            src, out = fixture(Path(td))
            cmd = [sys.executable, str(ROOT / "scripts/bookmark_ref_header_cache.py"), "bind",
                   str(src), str(out), "--source-sha256", digest(src)]
            for index, name in BINDINGS.items():
                cmd += ["--binding", f"{index}:{name}"]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            receipt = json.loads(proc.stdout)
            self.assertEqual(receipt["candidate_sha256"], digest(out))
            self.assertEqual(receipt["bookmark_ids"], [3, 4])

    def test_later_edit_requires_explicit_recalculation_and_is_not_live_acceptance(self):
        from bookmark_ref_header_cache import diagnose, prepare_candidate
        with TemporaryDirectory() as td:
            src, out = fixture(Path(td))
            self.assertEqual(prepare(src, out)["status"], "candidate_requires_native_review")
            changed = out.with_name("renamed.docx")
            doc = Document(out)
            title = next(p for p in doc.paragraphs if p.text == "Second heading")
            title.runs[0].text = "Later chapter revision"
            doc.save(changed)
            diag = diagnose(changed, BINDINGS)
            self.assertEqual(diag["observations"][-1]["cached"], "Second heading")
            fixed = out.with_name("recalculated.docx")
            repaired = prepare_candidate(changed, fixed, expected_sha=digest(changed),
                                         bindings=BINDINGS, expected_stale=[4])
            self.assertEqual(repaired["status"], "candidate_requires_native_review", repaired)
            self.assertFalse(repaired["native_live_update_pass"])
            self.assertEqual(diagnose(fixed, BINDINGS)["observations"][-1]["cached"], "Later chapter revision")
            with ZipFile(changed) as a, ZipFile(fixed) as b:
                self.assertEqual(a.read("word/document.xml"), b.read("word/document.xml"))

    def test_invalid_identity_scope_and_protected_destination_hold(self):
        with TemporaryDirectory() as td:
            src, out = fixture(Path(td))
            for change in ({"first_id": 1}, {"first_id": -1}, {"first_id": True}, {"first_id": 2**31-1},
                           {"bindings": {3: "Same", 4: "same"}}, {"bindings": {4: "Alone"}},
                           {"bindings": {3: "_Tocbad", 4: "Valid"}},
                           {"bindings": {3: "Space invalid", 4: "Valid"}},
                           {"bindings": {2: "Front", 3: "One", 4: "Two"}}, {"expected_sha": "a" * 64}):
                with self.subTest(options=change):
                    self.assertEqual(prepare(src, out, **change)["status"], "hold")
                    self.assertFalse(out.exists())
            out.write_bytes(b"prior artifact")
            self.assertEqual(prepare(src, out)["status"], "hold")
            self.assertEqual(out.read_bytes(), b"prior artifact")

    def test_unsafe_topology_or_stale_cache_is_not_converted(self):
        for opts in ({"shared": True}, {"extra_title": True}, {"odd": True}, {"rename": True}):
            with self.subTest(options=opts), TemporaryDirectory() as td:
                src, out = fixture(Path(td), **opts)
                self.assertEqual(prepare(src, out)["status"], "hold")
                self.assertFalse(out.exists())

    def test_ambiguous_existing_structures_are_never_repurposed(self):
        for kind in ("duplicate", "protected", "tracked", "locked", "hidden", "dangling",
                     "wrong-style", "unresolved-link", "mixed-run", "missing-page", "column-bookmark"):
            with self.subTest(kind=kind), TemporaryDirectory() as td:
                src, out = fixture(Path(td))
                doc = Document(src)
                heading = next(p for p in doc.paragraphs if p.text == "Second heading")
                header = doc.sections[-1].header.paragraphs[0]._p
                field = header.xpath("./w:fldSimple")[0]
                if kind == "duplicate":
                    heading._p.xpath("./w:bookmarkStart")[0].set(qn("w:name"), "stablealphaheading")
                elif kind == "protected":
                    doc.settings.element.append(node("documentProtection", enforcement="0"))
                elif kind == "tracked":
                    doc.settings.element.append(node("trackRevisions"))
                elif kind == "locked":
                    field.set(qn("w:fldLock"), "1")
                elif kind == "hidden":
                    heading.runs[0].font.hidden = True
                elif kind == "dangling":
                    heading._p.remove(heading._p.xpath("./w:bookmarkEnd")[0])
                elif kind == "wrong-style":
                    field.set(qn("w:instr"), ' STYLEREF "Normal" ')
                elif kind == "unresolved-link":
                    doc.paragraphs[0]._p.append(node("hyperlink", anchor="StableBetaHeading"))
                elif kind == "mixed-run":
                    heading._p.append(node("proofErr", type="spellEnd"))
                elif kind == "missing-page":
                    footer = doc.sections[-1].footer.paragraphs[0]._p
                    footer.remove(footer.xpath("./w:fldSimple")[0])
                elif kind == "column-bookmark":
                    heading._p.xpath("./w:bookmarkStart")[0].set(qn("w:colFirst"), "1")
                doc.save(src)
                original = digest(src)
                self.assertEqual(prepare(src, out)["status"], "hold")
                self.assertFalse(out.exists())
                self.assertEqual(digest(src), original)

    def test_adjacent_field_instructions_do_not_mask_a_dangling_reference(self):
        from tests.test_native_toc_folio_gate import field
        with TemporaryDirectory() as td:
            src, out = fixture(Path(td))
            doc = Document(src)
            field(doc.paragraphs[0], "REF StableAlphaHeading", "unresolved")
            field(doc.paragraphs[0], "PAGE", "1")
            doc.save(src)
            result = prepare(src, out)
            self.assertEqual(result["status"], "hold")
            self.assertIn("preexisting_unresolved_reference", result["findings"])
            self.assertFalse(out.exists())

    def test_later_cache_recalculation_has_the_same_write_boundaries(self):
        from bookmark_ref_header_cache import prepare_candidate, diagnose
        for case in ("permission", "write-protection", "revision", "tracked", "nonnumeric", "alias"):
            with self.subTest(case=case), TemporaryDirectory() as td:
                src, bound = fixture(Path(td))
                self.assertEqual(prepare(src, bound)["status"], "candidate_requires_native_review")
                doc = Document(bound)
                chapter = next(p for p in doc.paragraphs if p.text == "Second heading")
                chapter.runs[0].text = "Renamed"
                if case == "permission":
                    doc.paragraphs[0]._p.append(node("permStart", id="1"))
                    doc.paragraphs[0]._p.append(node("permEnd", id="1"))
                elif case == "write-protection":
                    doc.settings.element.append(node("writeProtection"))
                elif case == "revision":
                    doc.paragraphs[0]._p.append(node("ins", id="19"))
                elif case == "tracked":
                    doc.settings.element.append(node("trackRevisions"))
                elif case == "nonnumeric":
                    for n in chapter._p.xpath("./w:bookmarkStart|./w:bookmarkEnd"):
                        if n.get(qn("w:id")) == "102":
                            n.set(qn("w:id"), "foo")
                else:
                    doc.paragraphs[0]._p.append(node("bookmarkStart", name="Existing", id="0102"))
                    doc.paragraphs[0]._p.append(node("bookmarkEnd", id="0102"))
                changed, result = bound.with_name("edited.docx"), bound.with_name("repair.docx")
                doc.save(changed)
                initial = digest(changed)
                diagnostic = diagnose(changed, BINDINGS)
                if case == "write-protection":
                    self.assertTrue(diagnostic["protection_markup_present"])
                report = prepare_candidate(changed, result, expected_sha=initial,
                                           bindings=BINDINGS, expected_stale=[4])
                self.assertEqual(report["status"], "hold")
                self.assertFalse(result.exists())
                self.assertEqual(digest(changed), initial)

    def test_hidden_style_invalid_heading_and_unusable_page_fields_block_writes(self):
        from docx.enum.style import WD_STYLE_TYPE
        from tests.test_native_toc_folio_gate import field
        for case in ("hidden-style", "missing-level", "locked", "dirty", "conditional", "missing-separator"):
            with self.subTest(case=case), TemporaryDirectory() as td:
                src, out = fixture(Path(td))
                d = Document(src)
                heading = next(p for p in d.paragraphs if p.text == "Second heading")
                footer = d.sections[-1].footer.paragraphs[0]
                simple = footer._p.xpath("./w:fldSimple")[0]
                if case == "hidden-style":
                    st = d.styles.add_style("Hidden test", WD_STYLE_TYPE.CHARACTER)
                    st.font.hidden = True
                    heading.runs[0].style = st
                elif case == "missing-level":
                    heading._p.get_or_add_pPr().append(node("outlineLvl"))
                elif case in ("locked", "dirty"):
                    simple.set(qn("w:fldLock" if case == "locked" else "w:dirty"), "1")
                else:
                    footer._p.remove(simple)
                    if case == "conditional":
                        field(footer, " IF 1 = 1 ")
                    field(footer, " PAGE ", "2")
                    if case == "conditional":
                        footer.add_run()._r.append(node("fldChar", fldCharType="end"))
                    else:
                        sep = footer._p.xpath(".//w:fldChar[@w:fldCharType='separate']")[0]
                        sep.getparent().remove(sep)
                d.save(src)
                self.assertEqual(prepare(src, out)["status"], "hold")
                self.assertFalse(out.exists())

    def test_complex_heading_text_must_never_drop_non_text_characters(self):
        from tests.test_bookmark_ref_header_cache import fixture as edited, run
        for tag in ("noBreakHyphen", "softHyphen", "cr", "sym", "br"):
            with self.subTest(tag=tag), TemporaryDirectory() as td:
                src = edited(Path(td))
                d = Document(src)
                heading = next(p for p in d.paragraphs if p.text == "Second heading revised")
                r = heading.runs[0]._r
                t = r.find(qn("w:t"))
                t.text = "Second"
                r.append(node(tag))
                tail = node("t")
                tail.text = " heading revised"
                r.append(tail)
                d.save(src)
                before = digest(src)
                target = src.with_name("recomputed.docx")
                report = run(src, target)
                self.assertEqual(report["status"], "hold", report)
                self.assertFalse(target.exists())
                self.assertEqual(digest(src), before)

    def test_default_hidden_and_other_revision_markup_prevent_writes(self):
        from tests.test_bookmark_ref_header_cache import fixture as edited, run
        for mode in ("prepare", "bind"):
            for tag in ("cellIns", "cellDel", "cellMerge", "tblPrExChange", "customXmlInsRangeStart",
                        "vanish", "webHidden", "specVanish", "default-character"):
                with self.subTest(mode=mode, tag=tag), TemporaryDirectory() as td:
                    if mode == "prepare":
                        src = edited(Path(td))
                        out = src.with_name("recomputed.docx")
                    else:
                        src, out = fixture(Path(td))
                    d = Document(src)
                    if tag in ("vanish", "webHidden", "specVanish"):
                        default = d.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr")[0]
                        default.append(node(tag))
                    elif tag == "default-character":
                        d.styles["Default Paragraph Font"].font.hidden = True
                    else:
                        cell = d.add_table(rows=1, cols=1).cell(0, 0)
                        cell._tc.get_or_add_tcPr().append(node(tag, id="20", author="Anonymous"))
                    d.save(src)
                    old = digest(src)
                    report = (run if mode == "prepare" else prepare)(src, out)
                    self.assertEqual(report["status"], "hold", report)
                    self.assertFalse(out.exists())
                    self.assertEqual(digest(src), old)

    def test_missing_input_also_returns_a_structured_diagnostic(self):
        from bookmark_ref_header_cache import diagnose
        with TemporaryDirectory() as td:
            result = diagnose(Path(td) / "missing.docx", BINDINGS)
            self.assertEqual(result["status"], "hold")
            self.assertFalse(result["native_verified"])
            self.assertFalse(result["observations"])
            self.assertTrue(result["findings"])

    def test_cache_recalculation_preserves_package_comment(self):
        from bookmark_ref_header_cache import prepare_candidate
        from tests.test_bookmark_ref_header_cache import fixture as edited
        with TemporaryDirectory() as td:
            src = edited(Path(td))
            with ZipFile(src, "a") as z:
                z.comment = b"synthetic package metadata"
            out = src.with_name("recomputed.docx")
            report = prepare_candidate(src, out, expected_sha=digest(src), expected_stale=[4],
                                       bindings={3: "StableHeading3", 4: "StableHeading4"})
            self.assertEqual(report["status"], "candidate_requires_native_review", report)
            with ZipFile(out) as z:
                self.assertEqual(z.comment, b"synthetic package metadata")
