"""Anonymous release-independent cases for both STYLEREF preparation paths and REF controls."""
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from docx import Document
from lxml import etree as ET

from tests.test_word_web_header_candidate import make_source, status
from tests.test_word_web_header_cache_refresh import edit_fixture, run as refresh
from tests.test_bookmark_ref_header_cache import fixture as ref_fixture, run as ref_refresh
from word_web_header_candidate import Q

SETTINGS = "word/settings.xml"
STYLES = "word/styles.xml"
DOCUMENT = "word/document.xml"


def save_variant(src, dst, edits):
    with ZipFile(src) as original, ZipFile(dst, "x") as result:
        assert edits.keys() <= set(original.namelist())
        for member in original.infolist():
            data = original.read(member)
            if member.filename in edits:
                root = ET.fromstring(data)
                edits[member.filename](root)
                data = ET.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            result.writestr(copy(member), data)


def mark_tracking(root, value=None):
    mark = ET.SubElement(root, Q("trackRevisions"))
    if value is not None:
        mark.set(Q("val"), value)
    return mark


def hidden_style(root):
    style = ET.SubElement(root, Q("style"), {Q("type"): "character", Q("styleId"): "BlindRun"})
    ET.SubElement(style, Q("name"), {Q("val"): "Invisible test run"})
    ET.SubElement(ET.SubElement(style, Q("rPr")), Q("webHidden"))


def use_hidden_style(root):
    # One unambiguous literal run in a heading, header or footer.
    text = next(t for t in root.iter(Q("t")) if t.text in ("Second heading", "Second heading revised", "1"))
    run = text.getparent()
    props = run.find(Q("rPr"))
    if props is None:
        props = ET.Element(Q("rPr"))
        run.insert(0, props)
    props.insert(0, ET.Element(Q("rStyle"), {Q("val"): "BlindRun"}))


def hide_implicit(root):
    s = root.find(Q("style") + "[@" + Q("styleId") + "='DefaultParagraphFont']")
    p = s.find(Q("rPr"))
    if p is None:
        p = ET.SubElement(s, Q("rPr"))
    ET.SubElement(p, Q("vanish"))


def set_marker(root, kind, attr, value):
    matches = [f for f in root.iter(Q("fldChar")) if f.get(Q("fldCharType")) == kind]
    assert len(matches) == 1
    matches[0].set(Q(attr), value)


def make_inputs(root, path, parity=False):
    if path == "split":
        src = root / "source.docx"
        make_source(src, complex_header=True, odd_even=parity, even_dynamic=parity)
        return src, status
    if path == "refresh":
        return edit_fixture(root, complex_header=True, odd=parity, even_dynamic=parity), refresh
    return ref_fixture(root, complex=True), ref_refresh


def parts(src, even=False):
    sec = Document(src).sections[-1]
    stories = (sec.even_page_header, sec.even_page_footer) if even else (sec.header, sec.footer)
    return tuple(str(story.part.partname).lstrip("/") for story in stories)


class HeaderWriteScope(TestCase):
    def check_case(self, src, apply, edits, allowed=False):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            a, b = folder / "input.docx", folder / "output.docx"
            save_variant(src, a, edits)
            before = a.read_bytes()
            outcome = apply(a, b)
            self.assertEqual(a.read_bytes(), before)
            self.assertFalse(outcome["native_verified"])
            self.assertFalse(outcome["submission_ready"])
            self.assertEqual(outcome["status"], "candidate_requires_native_review" if allowed else "hold",
                             outcome.get("findings"))
            self.assertEqual(b.exists(), allowed)
            self.assertEqual(set(folder.iterdir()), {a, b} if allowed else {a})
            if allowed:
                with ZipFile(a) as original, ZipFile(b) as result:
                    self.assertIsNone(result.testzip())
                    self.assertEqual(original.read(SETTINGS), result.read(SETTINGS))
                    for name in original.namelist():
                        if name.startswith("word/footer"):
                            self.assertEqual(original.read(name), result.read(name))
            else:
                self.assertTrue(outcome["findings"])

    def test_protected_or_revised_package(self):
        for path in ("split", "refresh"):
            with TemporaryDirectory() as folder:
                src, apply = make_inputs(Path(folder), path)
                for case, edits in {
                    "write": {SETTINGS: lambda r: ET.SubElement(r, Q("writeProtection"))},
                    "protected": {SETTINGS: lambda r: ET.SubElement(r, Q("documentProtection"), {Q("enforcement"): "0"})},
                    "on": {SETTINGS: mark_tracking},
                    "active": {SETTINGS: lambda r: mark_tracking(r, "true")},
                    "ambiguous": {SETTINGS: lambda r: mark_tracking(r, "unknown")},
                    "twice": {SETTINGS: lambda r: (mark_tracking(r, "0"), mark_tracking(r, "0"))},
                    "nested": {SETTINGS: lambda r: mark_tracking(ET.SubElement(r, Q("compat")), "0")},
                    "wrong story": {DOCUMENT: lambda r: mark_tracking(r, "false")},
                    "extra attribute": {SETTINGS: lambda r: mark_tracking(r, "false").set(Q("id"), "1")},
                    "revision elsewhere": {DOCUMENT: lambda r: ET.SubElement(next(r.iter(Q("p"))), Q("ins"))},
                    "range elsewhere": {DOCUMENT: lambda r: ET.SubElement(next(r.iter(Q("p"))), Q("permStart"))},
                }.items():
                    with self.subTest(path=path, case=case):
                        self.check_case(src, apply, edits)

    def test_disabled_tracking_is_not_an_implicit_permission(self):
        for path in ("split", "refresh", "ref"):
            with TemporaryDirectory() as folder:
                src, apply = make_inputs(Path(folder), path)
                for value in ("off", "false", "0"):
                    with self.subTest(path=path, value=value):
                        # REF preparation rejects even the presence of this marker.
                        self.check_case(src, apply, {SETTINGS: lambda r: mark_tracking(r, value)}, path != "ref")
                with self.subTest(path=path, case="disabled plus actual revision"):
                    self.check_case(src, apply, {SETTINGS: lambda r: mark_tracking(r, "false"),
                                                DOCUMENT: lambda r: ET.SubElement(next(r.iter(Q("p"))), Q("rPrChange"))})

    def test_every_complex_header_control(self):
        for path in ("split", "refresh", "ref"):
            with TemporaryDirectory() as folder:
                src, apply = make_inputs(Path(folder), path)
                header, _ = parts(src)
                for kind in ("begin", "separate", "end"):
                    for flag in ("dirty", "fldLock"):
                        with self.subTest(path=path, marker=kind, flag=flag):
                            self.check_case(src, apply, {header: lambda r: set_marker(r, kind, flag, "on")})
                with self.subTest(path=path, case="explicitly disabled"):
                    self.check_case(src, apply, {header: lambda r: set_marker(r, "end", "dirty", "0")}, True)

    def test_hidden_heading_story_or_default(self):
        for path in ("split", "refresh"):
            with TemporaryDirectory() as folder:
                src, apply = make_inputs(Path(folder), path)
                header, footer = parts(src)
                for part in (DOCUMENT, header, footer):
                    with self.subTest(path=path, part=part):
                        self.check_case(src, apply, {STYLES: hidden_style, part: use_hidden_style})
                with self.subTest(path=path, scope="docDefaults"):
                    self.check_case(src, apply, {STYLES: lambda r: ET.SubElement(
                        r.find("./{*}docDefaults/{*}rPrDefault/{*}rPr"), Q("specVanish"))})
                with self.subTest(path=path, scope="implicit character style"):
                    self.check_case(src, apply, {STYLES: hide_implicit})

    def test_all_active_body_page_fields(self):
        for path in ("split", "refresh"):
            with TemporaryDirectory() as folder:
                src, apply = make_inputs(Path(folder), path, parity=True)
                for even in (False, True):
                    _, footer = parts(src, even)
                    for flag, value in (("dirty", "1"), ("fldLock", "true"), ("dirty", "unknown")):
                        with self.subTest(path=path, even=even, flag=flag, value=value):
                            self.check_case(src, apply, {footer: lambda r: next(r.iter(Q("fldSimple"))).set(Q(flag), value)})
                    with self.subTest(path=path, even=even, case="non-decimal PAGE"):
                        self.check_case(src, apply, {footer: lambda r: next(r.iter(Q("fldSimple"))).set(
                            Q("instr"), r" PAGE \* ROMAN ")})
                    with self.subTest(path=path, even=even, case="disabled dirty"):
                        self.check_case(src, apply, {footer: lambda r: next(r.iter(Q("fldSimple"))).set(Q("dirty"), "off")}, True)
