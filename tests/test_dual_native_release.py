"""Synthetic evidence through the formal audit entry point."""
from __future__ import annotations

import contextlib
import http.cookiejar
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from copy import deepcopy
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import fitz
from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt
from tests.test_native_toc_folio_gate import field, node
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dual_native_release as native  # noqa: E402
import post_render_acceptance as post_render  # noqa: E402
import render_attestation  # noqa: E402
import submission_audit  # noqa: E402
import visual_page_review as visual  # noqa: E402
from visual_page_review_human import HumanVisualReviewSession  # noqa: E402
from word_render_validate import inspect_pdf  # noqa: E402

LABELS = ("合成论文", "Contents: Chapter I", "x = 1")
FONT = "Droid Sans Fallback Regular"
EQUATION_NUMBER = "（1.1）"
ROMAN_FONT = "NimbusRoman-Regular"


def _write(path: Path, payload: dict | list) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _test_interaction(docx, pdf, capture, rows, headers=None):
    """Explicit TEST observations independent of the production planner and PDF parser."""
    checks = {"scope": "desktop_full_document", "capture_id": json.loads(capture.read_bytes())["capture_id"],
              "saved_docx_sha256": visual.sha256_file(docx), "reopened_docx_sha256": visual.sha256_file(docx),
              "pdf_sha256": visual.sha256_file(pdf), "closed_and_reopened": True,
              "fields_after_reopen": {}, "toc": {}, "headers": {}}
    if rows:
        checks["fields_after_reopen"].update(TOC="active", PAGE="active")
    for anchor, title, origin, displayed, target in rows:
        zones = ["title", "folio_center"]
        if len(displayed) > 1:
            zones += [f"folio_char_{i + 1}" for i in range(len(displayed))]
        checks["toc"][anchor] = {
            "source_physical_page": origin, "displayed_title": title, "displayed_folio": displayed,
            "clicks": {zone: {"gesture": "click", "target_title": title, "target_footer": displayed,
                              "target_physical_page": target} for zone in zones}}
    if headers:
        checks["fields_after_reopen"]["STYLEREF"] = "active"
        checks["headers"] = {str(n): {"opened": text, "reopened": text} for n, text in headers.items()}
    return checks


def _sign(path: Path, private_key: Path) -> Path:
    subprocess.run(
        ["/usr/bin/ssh-keygen", "-Y", "sign", "-f", str(private_key), "-n", native.SIGNATURE_NAMESPACE, str(path)],
        check=True, capture_output=True,
    )
    return path


def _browser_review(work: Path, renderer: str, applicability_pages=None) -> Path:
    session = HumanVisualReviewSession(
        work / "visual-review-manifest.json", reviewer_claim=f"{renderer} synthetic fixture",
        output_dir=work / "browser",
    )
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with ThreadingHTTPServer(("127.0.0.1", 0), session.handler()) as server:
        session.server = server
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_address[1]}"

        def get(endpoint: str, body: dict | None = None) -> bytes:
            if body is None:
                return opener.open(url + endpoint, timeout=5).read()
            return opener.open(urllib.request.Request(
                url + endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"},
            ), timeout=5).read()

        try:
            get(f"/?t={session.token}")
            for page in json.loads(get("/session"))["pages"]:
                number = page["page_number"]
                using = applicability_pages if applicability_pages is not None else {
                    "contents_entries_and_targets": 2, "equations_and_symbols": 3,
                    "tables_and_splits": 3, "figures_and_captions": 3}
                for image in page["images"]:
                    get(f"/image?page={number}&id=" + urllib.parse.quote(image["image_id"]))
                    get("/image-loaded", {key: image[key] for key in ("image_id", "width_px", "height_px")}
                        | {"page_number": number})
                get("/submit-page", {
                    "page_number": number,
                    "checklist": [{
                        "item_id": key,
                        "status": "not_applicable" if key in using and number not in (using[key] if isinstance(using[key],set) else {using[key]}) else "pass",
                        "observation": f"Synthetic {key} check on page {number}.",
                        "reason": "This synthetic page does not contain the checked object or section."
                                  if key in using and number not in (using[key] if isinstance(using[key],set) else {using[key]}) else None,
                        "evidence_image_ids": [f"p{number:04d}-full"],
                    } for key in visual.CHECKLIST_ITEMS],
                    "issues": [], "uncertainty_notes": [], "visual_summary": "Legible synthetic page.",
                    "loaded_image_ids": sorted(image["image_id"] for image in page["images"]),
                })
        finally:
            server.shutdown()
            worker.join(timeout=5)
    return work / "visual-review-human-manifest.json"


class _DualEvidence:
    windows = False

    @classmethod
    def setUpClass(cls) -> None:
        workspace = tempfile.TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.root = root = Path(workspace.name).resolve()
        cls.word_key = root / "word-export.key"
        for module in (render_attestation, native):
            key_patch = patch.object(module, "default_key_path", return_value=cls.word_key)
            cls.addClassCleanup(key_patch.stop)
            key_patch.start()
        cls.docx = root / "final.docx"
        doc = Document()
        doc.add_paragraph(LABELS[0])
        doc.sections[0].top_margin = doc.sections[0].bottom_margin = Inches(0.4)
        doc.sections[0].page_width, doc.sections[0].page_height = Pt(330), Pt(300)
        doc.sections[0].footer_distance = Inches(0.2)
        field(doc.sections[0].footer.paragraphs[0], " PAGE ", "3")
        doc.add_paragraph("CONTENTS")
        toc = doc.add_paragraph()
        field(toc, ' TOC \\o "1-3" \\h ')
        entry = doc.add_paragraph()
        field(entry, " HYPERLINK \\l _SyntheticTOC ")
        entry.add_run(LABELS[1])
        entry.add_run().add_tab()
        field(entry, " PAGEREF _SyntheticTOC \\h ", "3")
        for _ in range(2):
            entry.add_run()._r.append(node("fldChar", fldCharType="end"))
        doc.add_heading("Body start",1)
        paragraph = doc.add_paragraph(EQUATION_NUMBER)
        math = OxmlElement("m:oMath")
        run = OxmlElement("m:r")
        expression = OxmlElement("m:t")
        expression.text = "x = 1"
        run.append(expression)
        math.append(run)
        paragraph._p.append(math)
        prose = doc.add_paragraph("Body prose with an inline expression (2024)")
        prose._p.append(deepcopy(math))
        doc.add_table(1, 1).cell(0, 0).text = "Synthetic table"
        picture = root / "synthetic-figure.png"
        Image.new("RGB", (40, 15), "blue").save(picture)
        doc.add_picture(str(picture))
        caption = "Figure 1: Synthetic diagram"
        doc.add_paragraph(caption)
        heading = doc.add_heading(LABELS[1], 1)
        heading._p.insert(1, node("bookmarkStart", name="_SyntheticTOC", id="66"))
        heading._p.append(node("bookmarkEnd", id="66"))
        doc.save(cls.docx)
        samples = [
            ("R1", "cover_title", 1, LABELS[0]), ("R2", "toc_entry", 2, LABELS[1]),
            ("R3", "equation_number", 3, EQUATION_NUMBER), ("R4", "table_text", 3, "Synthetic table"),
            ("R5", "figure_caption", 3, caption), ("R6", "equation_number", 3, EQUATION_NUMBER),
        ]
        cls.spec = _write(root / "format-spec.json", {
            "schema_version": "1.0", "source_document": "synthetic.docx",
            "status": "semantic_resolved", "roles": {},
            "requirements": [{
                "id": rid, "role": role,
                "properties": {"font": {
                    "R1": {"cjk": "Droid Sans Fallback", "latin": "Times New Roman", "size_pt": 12},
                    "R3": {"cjk": "Droid Sans Fallback", "latin": "Nimbus Roman", "size_pt": 12},
                    "R6": {"cjk": "Droid Sans Fallback", "size_pt": 12},
                }.get(rid, {"latin": "Droid Sans Fallback", "size_pt": 12})},
                "evidence_ids": ["E1"], "resolved_by": "rule", "confidence": 0.9, "clause_ids": ["C1"],
            } for rid, role, _, _ in samples],
            "clause_compliance": [{
                "clause_id": "C1", "evidence_ids": ["E1"], "scope": "docx",
                "status": "generated_and_verified", "requirement_ids": [sample[0] for sample in samples],
                "reason": "Synthetic requirement.",
            }],
        })
        cls.clauses = _write(root / "requirement-clauses.json", [{
            "id": "C1", "text": "Show a legible cover. Use 12 pt Droid Sans Fallback in the synthetic pages.",
        }])
        cls.artifacts = {}
        for editor, creator, version in (("word", "Microsoft Word", "16.105.2"), ("wps", "WPS 文字", "12.1.29182")):
            vm = cls.windows and editor == "word"
            folder = root / editor
            folder.mkdir()
            private_key = folder / "private-fixture-key"
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(private_key)],
                           check=True, capture_output=True)
            public_fields = private_key.with_suffix(".pub").read_text().split()
            native._trust_path(editor).write_text(f"thesis-native-{editor} {' '.join(public_fields[:2])}\n")
            capture_request = folder / "capture-request.json"
            native.main(["prepare-capture", str(cls.docx), "--editor", editor, "--out", str(capture_request)])
            open_image = folder / "synthetic-open.png"
            export_image = folder / "synthetic-export.png"
            Image.new("RGB", (32, 24), "red" if editor == "word" else "yellow").save(open_image)
            Image.new("RGB", (32, 24), "green" if editor == "word" else "blue").save(export_image)
            pdf = folder / "render.pdf"
            with fitz.open() as rendered:
                for idx,text in enumerate(LABELS):
                    page = rendered.new_page(width=330, height=300)
                    page.insert_font(fontname="fixture", fontbuffer=fitz.Font("cjk").buffer)
                    page.insert_text((35 if editor == "word" else 37, 90 if idx==1 else 52), text, fontname="fixture", fontsize=12)
                font_names = {"fixture": fitz.Font("cjk"), "roman": fitz.Font("tiro")}
                page.insert_font(fontname="roman", fontbuffer=font_names["roman"].buffer)
                x = 220
                for part, name in (("（", "fixture"), ("1.1", "roman"), ("）", "fixture")):
                    page.insert_text((x, 52), part, fontname=name, fontsize=12)
                    x += font_names[name].text_length(part, fontsize=12)
                page.draw_rect(fitz.Rect(30, 80, 125, 103))
                page.insert_text((35, 95), "Synthetic table", fontname="fixture", fontsize=12)
                page.draw_rect(fitz.Rect(40, 121, 140, 157), color=(0, 0, 1))
                page.insert_text((35, 174), caption, fontname="fixture", fontsize=12)
                x0 = 35 if editor == "word" else 37
                rendered[1].insert_text((x0, 50), "CONTENTS", fontsize=12)
                rendered[1].insert_text((230, 90), "3", fontsize=12)
                rendered[1].insert_text((x0, 135), "Body start", fontsize=12)
                page.insert_text((x0, 220), LABELS[1], fontname="fixture", fontsize=12)
                page.insert_text((164, 290), "3")
                rendered[1].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(x0-1, 70, 260, 100),
                                         "page": 2, "to": fitz.Point(x0, 219)})
                rendered.set_metadata({"creator": creator, "producer": creator if vm else "macOS Quartz PDFContext"})
                rendered.save(pdf)
            render_report = folder / "render.json"
            if editor == "word":
                report = {
                    "schema_version": "1.0", "evidence_type": "microsoft_word_pdf_render",
                    "renderer": {"name": creator, "version": version},
                    "source_docx": visual.file_record(cls.docx), "rendered_pdf": inspect_pdf(pdf),
                    "word_export": {
                        "story_count": 1, "field_count": 0, "updated_count": 0, "failed_count": 0, "toc_count": 0,
                    },
                }
                report["attestation"] = {
                    "algorithm": "HMAC-SHA256", "scope": "local_word_export_v1",
                    "signature": render_attestation.sign(report, render_attestation.load_key(create=True)),
                }
                if vm:
                    report["operating_system"] = "Windows"
                    report["created_at"] = datetime.now(timezone.utc).isoformat()
                    report["rendered_verified"] = True
                    report["checks"] = {"pdf_readable": True, "pdf_has_extractable_text": True,
                                        "no_known_word_field_errors": True}
                    report["rendered_pdf"]["bytes"] = pdf.stat().st_size
                    report["vm_export"] = {
                        "bridge": "parallels_word_com_v1", "word_version": version, "system_version": "10.0.1",
                        "vm_id": "00000000-0000-4000-a000-000000000001",
                        "capture_id": json.loads(capture_request.read_bytes())["capture_id"],
                        "request_sha256": visual.sha256_file(capture_request), "pages": 3,
                        "docx_before": visual.sha256_file(cls.docx), "docx_after": visual.sha256_file(cls.docx),
                        "pdf_sha256": visual.sha256_file(pdf),
                    }
                    report["word_export"] = {"mode": "frozen_read_only", "field_refresh": "not_requested",
                                             "macros": "disabled", "closed_without_save": True}
                    report["attestation"]["scope"] = render_attestation.WINDOWS_SCOPE
                    report["attestation"]["signature"] = render_attestation.sign(
                        report, render_attestation.load_key(create=True, windows_vm=True))
                _write(render_report, report)
            else:
                native.main(["describe-wps-export", str(cls.docx), str(pdf), "--out", str(render_report),
                             "--version", version, "--system", "Darwin"])
            page_map = _write(folder / "pages.json", {
                "schema_version": "1.0",
                "source_docx_sha256": visual.sha256_file(cls.docx), "pdf_sha256": visual.sha256_file(pdf),
                "pages": [{
                    "physical_pdf_page": index, "section_id": kind, "chapter_or_appendix_anchor": kind,
                    "page_type": kind, "source_clause_ids": ["C1"],
                    "applicability": {"contents_entries_and_targets": kind == "contents"},
                } for index, kind in enumerate(("cover", "contents", "body"), 1)],
            })
            work = folder / "visual"
            visual.prepare_review(
                final_docx=cls.docx, pdf=pdf, render_report=render_report, work_dir=work,
                format_spec_path=cls.spec, source_clauses_path=cls.clauses, page_map_path=page_map,
            )
            review = _browser_review(work, editor)
            observation = _write(folder / "observed.json", {
                "status": "passed", "observer": "Synthetic review fixture",
                "source": native.CAPTURE_SOURCE, "observed_at": datetime.now(timezone.utc).isoformat(),
                "platform": ({"system": "Windows", "version": "10.0.1",
                              "vm_id": "00000000-0000-4000-a000-000000000001"} if vm else
                             {"system": "Darwin", "version": "27.2.1"}), "editor_version": version,
                "docx_sha256_before_open": visual.sha256_file(cls.docx),
                "docx_sha256_after_export": visual.sha256_file(cls.docx),
                "editor_interaction": _test_interaction(
                    cls.docx, pdf, capture_request, [("_SyntheticTOC", LABELS[1], 2, "3", 3)]),
                "fonts": [{
                    "page": index, "text": text, "font": FONT, "size_pt": 12,
                    "requirement_id": rid, "font_slot": "cjk" if rid == "R1" else "latin",
                    "status": "passed", "requirement": "Synthetic expected embedded font at 12 pt.",
                } for rid, _, index, text in samples if rid not in {"R3", "R6"}] + [{
                    "page": 3, "text": part, "formula_number": EQUATION_NUMBER, "font": font, "size_pt": 12,
                    "requirement_id": rid, "font_slot": slot, "status": "passed",
                    "requirement": "Synthetic formula label uses different font slots by glyph.",
                } for rid in ("R3", "R6")
                  for part, font, slot in (("（", FONT, "cjk"), ("1.1", ROMAN_FONT, "latin"), ("）", FONT, "cjk"))],
                "font_absences": [{
                    "requirement_id": "R1", "page": 1, "font_slot": "latin", "text": LABELS[0],
                    "source_paragraph": 1, "rendered_lines": [LABELS[0]],
                    "observation": "The full synthetic cover title contains only CJK glyphs.",
                }],
                "layout": {area: {"status": "passed", "pages": pages, "observation": f"Synthetic {area} checked."}
                           for area, pages in {"cover": [1], "toc": [2], "pagination": [1, 2, 3],
                                               "formula": [3], "table": [3], "figure_caption": [3]}.items()},
                "accepted_differences": ["The 2 pt change in left inset is allowed by this synthetic fixture."],
            })
            receipt = folder / "receipt.json"
            native.main([
                "draft-observation", str(cls.docx), str(pdf), "--editor", editor, "--render-report", str(render_report),
                "--visual-review", str(review), "--format-spec", str(cls.spec), "--source-clauses", str(cls.clauses),
                "--capture-request", str(capture_request), "--native-open-snapshot", str(open_image),
                "--native-export-snapshot", str(export_image), "--observation", str(observation), "--out", str(receipt),
            ])
            _sign(receipt, private_key)
            cls.artifacts[editor] = {
                "pdf": pdf, "render": render_report, "review": review, "receipt": receipt, "key": private_key,
            }

    def audit(
        self, *, word: bool = True, wps: bool = True, word_receipt: Path | None = None,
        wps_receipt: Path | None = None, output: Path | None = None,
    ) -> tuple[int, dict]:
        word_files, wps_files = self.artifacts["word"], self.artifacts["wps"]
        args = [
            str(self.docx), "--format-spec", str(self.spec), "--source-clauses", str(self.clauses),
            "--render-report", str(word_files["render"]), "--visual-review-report", str(word_files["review"]),
        ]
        if word:
            args += ["--word-native-receipt", str(word_receipt or word_files["receipt"])]
        if wps:
            args += ["--wps-native-receipt", str(wps_receipt or wps_files["receipt"])]
        if output:
            args += ["--out", str(output)]
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            code = submission_audit.main(args)
        return code, json.loads(stream.getvalue())


class WindowsNativeReleaseTests(_DualEvidence, unittest.TestCase):
    windows = True

    def test_layout_book_replays_three_distinct_synthetic_signed_origins(self):
        import layout_evidence as layout
        word = self.artifacts["word"]
        wps = self.artifacts["wps"]
        docx = native.file_record(self.docx)
        routes = {"word_vm": {"pdf": native.file_record(word["pdf"]),
                              "receipt": native.file_record(word["render"]),
                              "request": native.file_record(word["pdf"].parent / "capture-request.json")}}
        cloud = self.root / "cloud-layout.pdf"
        with fitz.open() as pages:
            for text in ("Test cover", "Different pagination"):
                pages.new_page(width=200, height=190).insert_text((14, 60), text)
            pages.set_metadata({"creator": "WPS Writer"})
            pages.save(cloud)
        for i, (route, system, pdf, count) in enumerate((("wps_mac", "Darwin", wps["pdf"], 3),
                                                         ("wps_cloud", "Cloud", cloud, 2))):
            payload = {"protocol": "layout-export/v1", "operation": "native_pdf_export",
                       "route": route, "system": system, "pages": count, "capture_id": "fixture-" + route,
                       "docx": docx, "docx_sha256_after_export": docx["sha256"], "pdf": native.file_record(pdf),
                       "editor_version": "12.3", "observed_at": datetime.now(timezone.utc).isoformat()}
            for j, field_name in enumerate(("open_snapshot", "export_snapshot")):
                image = self.root / f"{route}-{field_name}.png"
                Image.new("RGB", (50, 50), (120 * i, 130 * j, 40)).save(image)
                payload[field_name] = native.file_record(image)
            proof = _sign(_write(self.root / f"{route}.json", payload), wps["key"])
            routes[route] = {"pdf": payload["pdf"], "receipt": native.file_record(proof)}
        job = _write(self.root / "layout-job.json", {"mode": "formal", "profile": "personal-three",
                                                      "docx": docx, "routes": routes, "version": "synthetic"})
        folder = self.root / "three-origins"
        inventory = layout.book(job, folder, True)
        self.assertEqual(inventory["provenance_gaps"], [])
        starter = folder / "review-starter.json"
        unread = layout.audit(folder, starter, personal=True)
        self.assertEqual((unread["requested"], unread["reviewed"], unread["status"]), (8, 0, "review"))
        for route in routes:
            self.assertIsNotNone(unread["by_route"][route]["origin"])
        # Fully signed exports still do not prove visual inspection.
        self.assertEqual(unread["native_release"], "not_assessed")
        routes["wps_cloud"]["receipt"] = routes["wps_mac"]["receipt"]
        with self.assertRaisesRegex(ValueError, "changed|stale"):
            _write(job, {**json.loads(job.read_bytes()), "routes": routes})
            layout.audit(folder, starter, personal=True)

    def test_frozen_word_requires_both_independent_observers(self):
        code, report = self.audit()
        self.assertEqual(code, 0, report["dual_native_release"])
        self.assertTrue(report["submission_ready"])
        self.assertFalse(self.audit(word=False)[1]["submission_ready"])
        self.assertFalse(self.audit(wps=False)[1]["submission_ready"])

    def test_resigned_observation_cannot_substitute_platform_or_request(self):
        files = self.artifacts["word"]
        for variant in ("os", "version", "new-request", "different-guest"):
            data = json.loads(files["receipt"].read_bytes())
            platform = data["observation"]["platform"]
            if variant == "new-request":
                path = self.root / "replaced-request.json"
                native.main(["prepare-capture", str(self.docx), "--editor", "word", "--out", str(path)])
                data["files"]["capture_request"] = native.file_record(path)
            elif variant == "os":
                platform["system"] = "Darwin"
            elif variant == "different-guest":
                platform["vm_id"] = "00000000-0000-4000-a000-000000000002"
            else:
                platform["version"] = "10.5"
            fake = _sign(_write(self.root / f"{variant}-receipt.json", data), files["key"])
            code, report = self.audit(word_receipt=fake)
            self.assertEqual(code, 2, variant)
            self.assertEqual(report["dual_native_release"]["editors"]["word"]["status"], "blocked")

    def test_host_seal_includes_the_full_vm_report(self):
        original = json.loads(self.artifacts["word"]["render"].read_bytes())
        key = render_attestation.load_key(windows_vm=True)
        self.assertFalse(render_attestation.verify(original, render_attestation.load_key()))
        for field in ("system_version", "vm_id", "capture_id", "request_sha256", "docx_after", "pdf_sha256"):
            altered = deepcopy(original)
            altered["vm_export"][field] += "1"
            self.assertFalse(render_attestation.verify(altered, key), field)
        forged = deepcopy(original)
        forged["vm_export"]["docx_after"] = "0" * 64
        forged["attestation"]["signature"] = render_attestation.sign(forged, key)
        self.assertFalse(render_attestation.verify(forged, key))


class DualNativeReleaseTests(_DualEvidence, unittest.TestCase):
    def test_mac_export_cannot_be_relabeled_as_windows(self):
        files = self.artifacts["word"]
        data = json.loads(files["receipt"].read_bytes())
        data["observation"]["platform"]["system"] = "Windows"
        path = _sign(_write(self.root / "relabeled.json", data), files["key"])
        code, report = self.audit(word_receipt=path)
        self.assertEqual(code, 2)
        self.assertIn("operating system disagree", report["dual_native_release"]["editors"]["word"]["reason"])

    def test_formal_entry_rejects_signed_visual_only_observation(self):
        wps = self.artifacts["wps"]
        data = json.loads(wps["receipt"].read_bytes())
        del data["observation"]["editor_interaction"]
        other = _sign(_write(self.root / "no-interaction.json", data), wps["key"])
        code, report = self.audit(wps_receipt=other)
        self.assertEqual(code, 2)
        self.assertFalse(report["submission_ready"])
        self.assertIn("editor_interaction_missing", report["dual_native_release"]["editors"]["wps"]["reason"])

    def test_matching_native_evidence_releases_with_allowed_render_difference(self) -> None:
        code, report = self.audit()
        self.assertEqual(code, 0, report["dual_native_release"])
        self.assertTrue(report["submission_ready"])
        release = report["dual_native_release"]
        self.assertEqual(release["final_docx_sha256"], visual.sha256_file(self.docx))
        self.assertEqual({value["page_count"] for value in release["editors"].values()}, {3})
        self.assertNotEqual(release["editors"]["word"]["files"]["pdf"]["sha256"],
                            release["editors"]["wps"]["files"]["pdf"]["sha256"])
        self.assertEqual(release["editors"]["wps"]["font_inventory"][0]["fonts"], [{"font": FONT, "size_pt": 12}])

    def test_either_missing_holds_with_independent_structural_and_word_evidence(self) -> None:
        for missing, options in (("word", {"word": False}), ("wps", {"wps": False})):
            with self.subTest(missing=missing):
                code, report = self.audit(**options)
                self.assertEqual(code, 2)
                self.assertTrue(report["serialized_docx_valid"])
                self.assertTrue(report["render_validation"]["rendered_verified"])
                self.assertEqual(report["dual_native_release"]["blockers"], [f"{missing}_native_receipt_missing"])

    def test_pdf_normalization_cannot_drop_source_bound_cjk_bracket_slots(self) -> None:
        numbers, slots = native._source_formula_numbers(native._source_paragraphs(self.docx))
        self.assertEqual(numbers, {"(1.1)": 1})
        # Some PDF extractors normalize fullwidth brackets to ASCII.
        ascii_pdf_span = {"text": "(1.1)", "font": ROMAN_FONT}
        pieces = native._pdf_formula_numbers([[ascii_pdf_span]], slots)["(1.1)"][0]
        self.assertEqual([(row["text"], row["slot"]) for row in pieces],
                         [("(", "cjk"), ("1.1", "latin"), (")", "cjk")])

    def test_invalid_edited_unobserved_and_failing_claims_hold(self) -> None:
        files = self.artifacts["wps"]
        original = json.loads(files["receipt"].read_bytes())
        observations = original["observation"]
        alternatives = [
            ("source", "unobserved"), ("status", "failed"), ("status", "pending"),
            ("fonts", observations["fonts"][:-1]),
            ("fonts", [observations["fonts"][0] | {"font": "SimSun"}, *observations["fonts"][1:]]),
            ("fonts", [font | {"text": "Synthetic table"} if font["requirement_id"] == "R3" else font
                       for font in observations["fonts"]]),
            ("font_absences", []),
            ("layout", observations["layout"] | {"formula": observations["layout"]["formula"] | {"pages": []}}),
            ("docx_sha256_before_open", "0" * 64),
        ]
        for index, (field, value) in enumerate(alternatives):
            with self.subTest(field=field, value=value):
                edited = deepcopy(original)
                edited["observation"][field] = value
                fake = _sign(_write(self.root / f"wrong-{index}.json", edited), files["key"])
                code, report = self.audit(wps_receipt=fake)
                self.assertEqual(code, 2)
                self.assertEqual(report["dual_native_release"]["status"], "hold")
                self.assertEqual(report["dual_native_release"]["editors"]["wps"]["status"], "blocked")

    def test_word_failed_and_unsigned_or_untrusted_witness_hold(self) -> None:
        word, wps = self.artifacts["word"], self.artifacts["wps"]
        failed = json.loads(word["receipt"].read_bytes())
        failed["observation"]["status"] = "failed"
        failed_word = _sign(_write(self.root / "word-failed.json", failed), word["key"])
        self.assertEqual(self.audit(word_receipt=failed_word)[0], 2)
        candidate = _write(self.root / "untrusted.json", json.loads(wps["receipt"].read_bytes()))
        code, report = self.audit(wps_receipt=candidate)
        self.assertEqual(code, 2)
        self.assertIn("signature is missing", report["dual_native_release"]["editors"]["wps"]["reason"])
        _sign(candidate, word["key"])
        self.assertEqual(self.audit(wps_receipt=candidate)[0], 2)
        altered = _sign(_write(self.root / "edited.json", json.loads(wps["receipt"].read_bytes())), wps["key"])
        with altered.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(self.audit(wps_receipt=altered)[0], 2)

    def test_word_receipt_cannot_be_reused_as_wps_evidence(self) -> None:
        code, report = self.audit(wps_receipt=self.artifacts["word"]["receipt"])
        self.assertEqual(code, 2)
        self.assertIn("signature", report["dual_native_release"]["editors"]["wps"]["reason"])

    def test_renamed_word_pdf_cannot_stand_in_for_wps(self) -> None:
        copied = self.root / "wps-copy.pdf"
        copied.write_bytes(self.artifacts["word"]["pdf"].read_bytes())
        wps = self.artifacts["wps"]
        receipt = json.loads(wps["receipt"].read_bytes())
        receipt["files"]["pdf"] = visual.file_record(copied)
        code, report = self.audit(wps_receipt=_sign(_write(self.root / "reused-proof.json", receipt), wps["key"]))
        self.assertEqual(code, 2)
        self.assertIn("PDF creator does not identify WPS", report["dual_native_release"]["editors"]["wps"]["reason"])

    def test_audit_output_cannot_overwrite_nested_review_bytes(self) -> None:
        review = json.loads(self.artifacts["wps"]["review"].read_bytes())
        page = Path(review["pages"][0]["image"]["path"])
        alias = self.root / "output-alias.json"
        alias.hardlink_to(page)
        before = page.read_bytes()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            self.audit(output=alias)
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(page.read_bytes(), before)
        self.assertEqual(alias.read_bytes(), before)

    def test_revoked_word_witness_pin_during_wps_scan_holds(self) -> None:
        pin = native._trust_path("word")
        original = pin.read_bytes()
        verify_observer = native._verified_observer

        def revoke_after_word(editor: str, receipt: Path, payload: bytes) -> dict:
            if editor == "wps":
                pin.write_bytes(original + b"\n")
            return verify_observer(editor, receipt, payload)

        try:
            with patch.object(native, "_verified_observer", side_effect=revoke_after_word):
                code, report = self.audit()
        finally:
            pin.write_bytes(original)
        self.assertEqual(code, 2)
        self.assertIn("native_evidence_changed_during_verification", report["dual_native_release"]["blockers"])

    def test_byte_drift_in_final_or_page_image_holds(self) -> None:
        review = json.loads(self.artifacts["wps"]["review"].read_bytes())
        page = Path(review["pages"][0]["image"]["path"])
        for target in (self.docx, page):
            with self.subTest(target=target.name):
                original = target.read_bytes()
                try:
                    target.write_bytes(original + b"changed")
                    code, report = self.audit()
                    self.assertEqual(code, 2)
                    self.assertEqual(report["dual_native_release"]["status"], "hold")
                finally:
                    target.write_bytes(original)

    def test_post_render_resume_coordinator_rechecks_dual_evidence(self) -> None:
        source = self.root / "pre-render.docx"
        Document().save(source)
        validation = _write(self.root / "pre-validation.json", {
            "valid": True, "format_ready": True, "serialized_docx_valid": True,
            "output_policy": "submission", "compliance_mode": "full", "docx_fully_compliant": True,
            "output_docx": str(source), "property_receipt_audit": {"valid": True, "receipts": []},
        })
        official = self.root / "synthetic-template.docx"
        Document().save(official)
        word, wps = self.artifacts["word"], self.artifacts["wps"]
        acceptance = self.root / "post-render-acceptance.json"
        args = [
            str(source), str(self.docx), str(word["pdf"]), "--render-report", str(word["render"]),
            "--format-spec", str(self.spec), "--source-clauses", str(self.clauses),
            "--visual-review-report", str(word["review"]), "--reuse-existing-word-render",
            "--visual-audit", str(self.root / "pdf-audit.json"), "--pre-validation", str(validation),
            "--submission-audit", str(self.root / "submission-audit.json"),
            "--format-comparison", str(self.root / "comparison.json"), "--acceptance-out", str(acceptance),
            "--official-template", str(official), "--requirements-only",
            "--official-style-map", str(_write(self.root / "official-styles.json", {})),
            "--generated-style-map", str(_write(self.root / "generated-styles.json", {})),
            "--word-native-receipt", str(word["receipt"]),
        ]
        real_step = post_render.run_step

        def run_with_fixture_key(command: list[str], **kwargs: object) -> dict:
            if Path(command[1]).name == "submission_audit.py":
                with contextlib.redirect_stdout(io.StringIO()):
                    return {"returncode": submission_audit.main(command[2:])}
            return real_step(command, **kwargs)

        with (
            patch.object(post_render, "run_step", side_effect=run_with_fixture_key),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            code = post_render.main(args + ["--wps-native-receipt", str(wps["receipt"])])
            payload = json.loads(acceptance.read_bytes())
            self.assertEqual(code, 0, payload["blockers"])
            self.assertTrue(payload["submission_ready"])
            self.assertEqual(post_render.main(args), 2)
            payload = json.loads(acceptance.read_bytes())
            self.assertIn("dual_native_visual_release_not_passed", payload["blockers"])
