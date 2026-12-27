"""Header preparation must never carry a malformed section into a new file."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from lxml import etree as ET
from tests.test_section_header_write_scope import DOCUMENT, make_inputs, save_variant
from tests.test_bookmark_ref_header_candidate import fixture as bind_fixture, prepare as bind
from tests.test_chapter_styleref_candidate import fixture as chapter_fixture, prepare as chapter
from word_web_header_candidate import Q
from section_property_order import inspect_section_order

PATHS = ("split", "refresh", "ref", "bind", "chapter")


def inputs(folder, operation):
    if operation == "chapter":
        return chapter_fixture(folder, complex_header=True)[0], chapter
    if operation == "bind":
        return bind_fixture(folder, complex_header=True)[0], bind
    return make_inputs(folder, operation)


def sections(root):
    return list(root.iter(Q("sectPr")))


def move_first_footer(root):
    front = sections(root)[1]
    front.append(front.find(Q("footerReference")))


def move_body_header(root):
    last = sections(root)[-1]
    last.append(last.find(Q("headerReference")))


def move_page_format_after_grid(root):
    front = sections(root)[1]
    front.append(front.find(Q("pgNumType")))


def duplicate_front_grid(root):
    sec = sections(root)[0]
    sec.append(deepcopy(sec.find(Q("docGrid"))))


def extra_late_reference(root):
    # One of the slots left implicit at the front acquires a real, already
    # resolved relationship. Its placement after the margin/grid is invalid.
    cover, front = sections(root)[:2]
    cover.append(deepcopy(front.find(Q("footerReference"))))
    move_first_footer(root)


class SectionOrderForHeaderWrites(TestCase):
    def test_correctly_ordered_inputs_still_prepare(self):
        for operation in PATHS:
            with self.subTest(operation=operation), TemporaryDirectory() as td:
                root = Path(td)
                src, write = inputs(root, operation)
                dst = root / "control.docx"
                before = src.read_bytes()
                result = write(src, dst)
                self.assertEqual(src.read_bytes(), before)
                self.assertTrue(dst.exists(), result)
                self.assertFalse(result["submission_ready"])
                for p in (src, dst):
                    with ZipFile(p) as z:
                        for sec in sections(ET.fromstring(z.read(DOCUMENT))):
                            self.assertIsNone(inspect_section_order(sec)[1])

    def test_bad_input_is_retained_for_read_only_analysis(self):
        for operation in PATHS:
            with TemporaryDirectory() as td:
                src, write = inputs(Path(td), operation)
                for mutate, expected in (
                    (move_first_footer, ["2=section_property_order"]),
                    (move_body_header, ["last=section_property_order"]),
                    (move_page_format_after_grid, ["2=section_property_order"]),
                    (duplicate_front_grid, ["1=section_property_duplicate"]),
                    (extra_late_reference, ["1=section_property_order", "2=section_property_order"]),
                ):
                    with self.subTest(operation=operation, change=mutate.__name__), TemporaryDirectory() as work:
                        folder = Path(work)
                        original, dst = folder / "saved.docx", folder / "candidate.docx"
                        save_variant(src, original, {DOCUMENT: mutate})
                        raw = original.read_bytes()
                        with ZipFile(original) as z:
                            count = len(sections(ET.fromstring(z.read(DOCUMENT))))
                        result = write(original, dst)
                        self.assertEqual(raw, original.read_bytes())
                        self.assertFalse(result["submission_ready"])
                        self.assertEqual(result["status"], "hold", result.get("findings"))
                        self.assertEqual(set(folder.iterdir()), {original})
                        for label in expected:
                            self.assertIn(label.replace("last=", f"{count}="), " ".join(result["findings"]))
