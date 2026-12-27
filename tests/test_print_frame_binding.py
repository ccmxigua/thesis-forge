"""Synthetic print evidence only. Neither editor nor an approval is simulated."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from docx import Document
from docx.oxml.ns import qn
import fitz

from tests.test_dynamic_styleref_header_gate import source, rendered
from tests.test_native_toc_folio_gate import docfile, pdffile, node
from tests.test_post_native_toc_candidate import receipt, run, sha

import dynamic_styleref_header_gate as headers
import native_toc_folio_gate as folios
import section_story_diagnostic as stories


class PrintFrameBindingTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.raw, self.pdf, self.post = (
            self.root / n for n in ("input.docx", "fixture.pdf", "observed.pdf", "copy.docx"))

    def pair(self, kind):
        if kind == "header":
            source(self.src)
            rendered(self.raw)
        else:
            docfile(self.src, page="8")
            pdffile(self.raw, displayed="8")

    def change_page(self, index=-1, **fields):
        with fitz.open(self.raw) as pdf:
            page = pdf[index]
            for key, value in fields.items():
                pdf.xref_set_key(page.xref, key, value)
            pdf.save(self.pdf)

    def audit(self, kind):
        before = sha(self.src), sha(self.pdf)
        if kind == "header":
            result = headers.audit_styleref_headers(self.src, self.pdf, require_dynamic=True)
        else:
            result = folios.audit_toc_folios(self.src, self.pdf)
        self.assertEqual(before, (sha(self.src), sha(self.pdf)))
        self.assertFalse(result["native_verified"])
        self.assertFalse(result["submission_ready"])
        return result

    def assert_held(self, kind, reason):
        result = self.audit(kind)
        self.assertEqual(result["status"], "hold")
        self.assertEqual([f["code"] for f in result["findings"]], [reason])
        self.assertFalse(result.get("rows") or result.get("pages"))

    def test_physical_sheet_precedes_title_folio_and_header_matching(self):
        for kind in ("header", "toc"):
            self.pair(kind)
            for index in (0, 1, -1):
                with self.subTest(kind=kind, index=index):
                    self.change_page(index, MediaBox="[0 0 650 850]", CropBox="[0 0 612 792]")
                    with fitz.open(self.pdf) as pdf:
                        self.assertEqual(tuple(pdf[index].rect), (0, 0, 612, 792))
                        self.assertNotEqual(pdf[index].mediabox, pdf[index].cropbox)
                    self.assert_held(kind, "print_pdf_geometry_unresolved")

    def test_fallback_letter_size_and_normalized_values_are_not_evidence(self):
        for kind in ("header", "toc"):
            self.pair(kind)
            for fields in (dict(MediaBox="null"), dict(MediaBox="[612 792 0 0]"),
                           dict(Rotate="20"), dict(UserUnit="1.0005"),
                           dict(MediaBox="[-20 -20 592 772]"), dict(CropBox="[-20 -20 592 772]")):
                with self.subTest(kind=kind, fields=fields):
                    self.change_page(**fields)
                    self.assert_held(kind, "print_pdf_geometry_unresolved")

    def test_mismatched_interior_sheet_cannot_disappear_from_title_search(self):
        self.pair("toc")
        self.change_page(4, MediaBox="[0 0 595.3 841.9]")
        self.assert_held("toc", "print_pdf_geometry_unresolved")

    def test_each_section_requires_unambiguous_orientation(self):
        for kind in ("header", "toc"):
            self.pair(kind)
            self.change_page()
            original = self.src.read_bytes()
            for value in ("landscape", "unsupported", "duplicate", "foreign", "nested"):
                with self.subTest(kind=kind, value=value):
                    self.src.write_bytes(original)
                    doc = Document(self.src)
                    sp = doc.sections[1 if kind == "header" else 0]._sectPr
                    size = sp.find(qn("w:pgSz"))
                    if value == "nested":
                        sp.append(node("sectPrChange"))
                        sp[-1].append(node("pgSz", w="12240", h="15840"))
                    elif value in ("duplicate", "foreign"):
                        size.set("orient", "landscape")
                        if value == "duplicate":
                            size.set(qn("w:orient"), "portrait")
                    else:
                        size.set(qn("w:orient"), value)
                    doc.save(self.src)
                    self.assert_held(kind, "print_section_size_unresolved")

    def test_explicit_and_inherited_page_boxes_keep_valid_pairs(self):
        for kind in ("header", "toc"):
            self.pair(kind)
            doc = Document(self.src)
            for sec in doc.sections:
                sec._sectPr.find(qn("w:pgSz")).set(qn("w:orient"), "portrait")
            doc.save(self.src)
            for inherited in (False, True):
                with self.subTest(kind=kind, inherited=inherited):
                    if inherited:
                        from pypdf import PdfWriter
                        from pypdf.generic import NameObject
                        writer = PdfWriter(clone_from=self.raw)
                        for page in writer.pages:
                            key = NameObject("/MediaBox")
                            page["/Parent"][key] = page[key]
                            del page[key]
                        writer.write(self.pdf)
                        with fitz.open(self.pdf) as pdf:
                            self.assertEqual(len(pdf), 3 if kind == "header" else 8)
                            self.assertTrue(all("MediaBox" not in pdf.xref_get_keys(p.xref) for p in pdf))
                    else:
                        self.change_page(CropBox="[0 0 612 792]", UserUnit="1")
                    result = self.audit(kind)
                    self.assertEqual(result["status"], "verified", result["findings"])

    def test_pdf_reader_must_not_supply_a_missing_box_to_a_writer(self):
        for mode in ("cache_only", "split_hyperlinks"):
            for fields in (dict(MediaBox="null"), dict(Rotate="20")):
                with self.subTest(mode=mode, fields=fields):
                    docfile(self.src)
                    pdffile(self.raw)
                    self.change_page(**fields)
                    dst = self.root / f"{mode}-{next(iter(fields))}.docx"
                    obs = self.root / "observed.json"
                    receipt(self.src, self.pdf, obs)
                    before = sha(self.src), sha(self.pdf), sha(obs)
                    result = run(self.src, self.pdf, obs, dst, mode=mode)
                    self.assertEqual(before, (sha(self.src), sha(self.pdf), sha(obs)))
                    self.assertFalse(dst.exists())
                    self.assertEqual(result["status"], "hold")
                    self.assertEqual(result["findings"], ["page_map_geometry_unresolved"])

    def story(self, lower=730):
        self.post.write_bytes(self.src.read_bytes())
        return stories.observe_print(self.src, self.pdf, source_sha=sha(self.src), pdf_sha=sha(self.pdf),
                                     post_pdf_docx=self.post, section_first_pages=[1], body_y_pt=(60, lower),
                                     origin="print")

    def test_all_sheet_geometry_checked_before_any_story_text(self):
        self.pair("toc")
        for fields in (dict(MediaBox="null"), dict(MediaBox="[0 0 595.3 841.9]")):
            with self.subTest(fields=fields):
                self.change_page(**fields)
                with patch.object(stories, "_band_evidence", side_effect=AssertionError("read too soon")):
                    result = self.story()
                self.assertEqual(result["findings"], ["story_print_geometry_unresolved"])
                self.assertNotIn("pages", result)

    def test_valid_landscape_and_matching_millimetre_rounding(self):
        for width, height, w, h, orient in ((792, 612, 15840, 12240, "landscape"),
                                             (595.3, 841.9, 11906, 16838, "portrait")):
            with self.subTest(width=width):
                doc = Document()
                size = doc.sections[0]._sectPr.find(qn("w:pgSz"))
                size.set(qn("w:w"), str(w))
                size.set(qn("w:h"), str(h))
                size.set(qn("w:orient"), orient)
                doc.save(self.src)
                with fitz.open() as pdf:
                    pdf.new_page(width=width, height=height).insert_text((72, 98), "Body")
                    pdf.save(self.pdf)
                result = self.story(lower=550)
                self.assertEqual(result["status"], "diagnostic_only", result["findings"])
                self.assertFalse(result["native_verified"])
                self.assertFalse(result["submission_ready"])

    def test_diagnostic_rejects_synthesized_frame_before_reading_link_positions(self):
        from native_toc_cache_diagnostic import compare
        self.pair("toc")
        self.change_page(MediaBox="null")
        self.post.write_bytes(self.src.read_bytes())
        result = compare(self.src, self.post, before_sha=sha(self.src), after_sha=sha(self.post),
                         after_pdf=self.pdf, after_pdf_sha=sha(self.pdf))
        self.assertEqual(result["status"], "hold")
        self.assertIn("after_pdf_unresolved", result["findings"])
        self.assertNotIn("pdf_observations", result.get("after", {}))

    def test_bound_mechanical_consumers_stop_before_accepting_cropped_frames(self):
        from dual_native_release import _mechanical_styleref_evidence, _mechanical_toc_evidence, file_record
        for kind in ("header", "toc"):
            with self.subTest(kind=kind):
                self.pair(kind)
                self.change_page(MediaBox="[0 0 650 850]", CropBox="[0 0 612 792]")
                with self.assertRaisesRegex(ValueError, "print_pdf_geometry_unresolved"):
                    if kind == "header":
                        _mechanical_styleref_evidence(self.src, self.pdf, {}, file_record(self.src),
                            file_record(self.pdf), {"pages": [{"page_number": n} for n in (1, 2, 3)]})
                    else:
                        _mechanical_toc_evidence(self.src, self.pdf, {"toc": {"status":"passed"}},
                                                 file_record(self.src), file_record(self.pdf))
