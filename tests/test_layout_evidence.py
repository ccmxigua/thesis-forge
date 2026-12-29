"""Unrelated synthetic books test layout provenance, attribution, and line movement."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
import fitz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import layout_evidence as ev


class Book(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "source.docx"
        doc = Document()
        doc.add_paragraph("unrelated test")
        doc.save(self.source)
        self.job, self.folder = self.root / "job.json", self.root / "pages"
        self.reviews = self.root / "reviews.json"
        self.spec = {"mode": "formal", "profile": ev.PERSONAL, "version": "anonymous-v1",
                     "docx": ev.record(self.source), "routes": {}}
        for route in ev.ROUTES:
            self.spec["routes"][route] = {"pdf": self.render(route, count=2 if route == "wps_cloud" else 3)}
        self.save()

    def render(self, name, count=3, changed=None, linked=None):
        path = self.root / (name + ".pdf")
        with fitz.open() as doc:
            for n in range(1, count + 1):
                page = doc.new_page(width=170, height=180)
                page.insert_text((10, 45), "sample " + str(n))
                if changed == n:
                    page.draw_line((10, 50), (80, 50), color=(0, 1, 0))
            if linked:
                doc[linked - 1].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(10, 30, 70, 49),
                                              "page": 0, "to": fitz.Point(10, 44)})
            doc.set_metadata({"creator": "Microsoft Word" if name == "word_vm" else "WPS Office"})
            doc.save(path)
        return ev.record(path)

    def save(self):
        self.job.write_text(json.dumps(self.spec), encoding="utf8")

    def prepare(self):
        saved = ev.book(self.job, self.folder, True)
        entries = ev.strict_json_read(self.folder / "review-starter.json")
        for entry in entries:
            entry.update(printed="unprinted", reviewer="A", status="read",
                         opinion="Synthetic example at top left", checks={c: "sample" for c in ev.CHECKS})
        return saved, entries

    def audit(self, rows):
        self.reviews.write_text(json.dumps(rows), encoding="utf8")
        return ev.audit(self.folder, self.reviews)

    def test_untrusted_and_overlapping_reviewers(self):
        manifest, rows = self.prepare()
        self.assertEqual(len(manifest["provenance_gaps"]), 3)
        self.assertIn("word_vm: missing native export receipt", manifest["provenance_gaps"])
        result = self.audit([dict(rows[0], status="thumbnail"), *rows, dict(rows[0], reviewer="B")])
        self.assertEqual(result["reviewed"], 8)
        self.assertEqual(len(result["by_reviewer"]["B"]), 1)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["native_release"], "not_assessed")
        self.assertEqual(result["by_route"]["wps_cloud"]["available"], 2)

    def test_missing_stale_and_uncertain_pages(self):
        _, rows = self.prepare()
        rows[0]["version"] = "older"
        rows[1]["status"] = "uncertain"
        rows[2]["image_sha256"] = "1" * 64
        rows[3]["printed"] = ""
        rows[4]["checks"] = {}
        result = self.audit(rows[:-1])
        self.assertEqual(result["reviewed"], 2)
        self.assertEqual(len(result["missing"]), 6)
        self.assertEqual(len(result["rejected"]), 5)

    def test_tampered_page_cannot_supply_an_opinion(self):
        manifest, rows = self.prepare()
        page = manifest["routes"]["word_vm"]["pages"][0]["image"]
        Path(page["path"]).write_bytes(b"wrong image")
        with self.assertRaises(ValueError):
            self.audit(rows)

    def test_manifest_type_and_source_are_checked(self):
        manifest, rows = self.prepare()
        manifest["routes"]["word_vm"]["pages"][0]["physical"] = True
        (self.folder / "pages.json").write_text(json.dumps(manifest), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "prepared manifest"):
            self.audit(rows)
        self.source.write_bytes(b"placeholder")
        self.spec["docx"] = ev.record(self.source)
        self.save()
        with self.assertRaises(ev.native.BadZipFile):
            ev.book(self.job, self.folder, False)

    def test_monochrome_crossing_keeps_dashes(self):
        with fitz.open() as doc:
            page = doc.new_page(width=200, height=200)
            page.draw_line((30, 30), (150, 150), color=(1, 0, 0), width=2)
            page.draw_line((30, 150), (150, 30), color=(0, 0, 1), width=2, dashes="[8 5] 0")
            path = self.root / "crossing.png"
            ev.image_record(page, path, True, [15, 15, 170, 170], gray=True)
            with Image.open(path) as im:
                self.assertEqual(im.mode, "L")
                def sample(x, y):
                    return im.getpixel((round(x * 600 / 72) - 125, round(y * 600 / 72) - 125))
                self.assertLess(sample(90, 90), 190)
                self.assertLess(max(sample(i, i) for i in range(35, 85)), 190)
                self.assertGreater(max(sample(i, 180 - i) for i in range(35, 85)), 240)
                self.assertLess(min(sample(i, 180 - i) for i in range(35, 85)), 190)

    def test_three_origins_and_structured_hold(self):
        # Isolate coverage logic. This mock must never create release evidence.
        with patch.object(ev, "origin", side_effect=lambda route, *args: {"capture_id": route}):
            _, rows = self.prepare()
            self.assertEqual(self.audit(rows)["status"], "scope_documented")
            evidence = ev.pin(self.folder, "word_vm", 1, [5, 25, 100, 60], self.root / "crop.png", gray=True)
            with Image.open(evidence["crop"]["path"]) as im:
                self.assertEqual(im.mode, "L")
            rows[0].update(status="issue", issues=[{"where": "legend", "category": "grayscale",
                                                    "observation": "overlap", "evidence": evidence}])
            result = self.audit(rows + [dict(rows[0], status="read", issues=[], reviewer="B")])
            self.assertEqual(result["reviewed"], 8)
            self.assertEqual(len(result["findings"]), 1)
            self.assertEqual(result["status"], "review")
            evidence["physical"] = 2
            self.assertEqual(self.audit(rows)["reviewed"], 7)

    def test_locator_is_separate_replayable_and_marks_the_actual_page(self):
        manifest, _ = self.prepare()
        saved = manifest["routes"]["wps_mac"]
        item = ev.pin(self.folder, "wps_mac", 2, [12, 24, 101, 68], self.root / "legend.png")
        self.assertEqual(item["full"], saved["pages"][1]["image"])
        with Image.open(item["full"]["path"]) as raw, Image.open(item["marked"]["path"]) as marked:
            self.assertEqual(marked.size, raw.size)
            self.assertNotEqual(marked.getpixel((41, 130)), raw.getpixel((41, 130)))
            self.assertEqual(marked.crop((55, 102, 400, 265)).tobytes(),
                             raw.crop((55, 102, 400, 265)).tobytes())
        ev.check_pin(item, self.folder, "wps_mac", saved, 2)
        # A new hash for an unmarked original still cannot stand in for the locator.
        with self.assertRaisesRegex(ValueError, "raster"):
            ev.check_pin(dict(item, marked=item["full"]), self.folder, "wps_mac", saved, 2)

    def test_trial_detects_spillover_and_link_changes(self):
        self.spec.update(mode="trial", changes=["delta"])
        self.spec["routes"] = {"wps_mac": {"pdf": self.render("next", 7, changed=2, linked=6),
                                            "before_pdf": self.render("old", 8), "changed_pages": [2]}}
        self.save()
        manifest, rows = self.prepare()
        scope = manifest["routes"]["wps_mac"]["scope"]
        self.assertEqual(scope["changed"], [2, 6, 8])
        self.assertEqual(scope["review"], [1, 2, 3, 5, 6, 7])
        self.assertIn(8, scope["before"])
        self.assertTrue(self.audit(rows)["comparison_gaps"])
        evidence = {"outcome": "wrapped inside term; unchanged font, two lines"}
        for side in ("before", "after"):
            result = ev.pin(self.folder, "wps_mac", 2, [1, 10, 140, 80], self.root / (side + ".png"),
                            before=side == "before")
            path = self.root / (side + ".json")
            ev.write_new(path, result)
            evidence[side] = ev.record(path)
        ev.write_new(self.folder / "comparisons.json", {"delta": {"wps_mac": evidence}})
        self.assertFalse(self.audit(rows)["comparison_gaps"])

    def test_personal_audit_cannot_be_labeled_generic(self):
        self.spec.update(profile="generic", routes={"word_vm": self.spec["routes"]["word_vm"]})
        self.save()
        self.prepare()
        with self.assertRaisesRegex(ValueError, "three-renderer"):
            ev.audit(self.folder, self.reviews, personal=True)

    def test_formal_does_not_shrink_to_one_output(self):
        self.spec["routes"].pop("wps_cloud")
        self.save()
        m, _ = self.prepare()
        self.assertIn("wps_cloud: missing output", m["provenance_gaps"])
        self.spec["routes"]["web_preview"] = self.spec["routes"]["wps_mac"]
        self.save()
        with self.assertRaises(ValueError):
            ev.book(self.job, self.folder, False)

    def test_wps_desktop_cannot_supply_cloud(self):
        item = self.spec["routes"]["wps_cloud"]
        receipt = self.root / "mock.json"
        payload = {"protocol": "layout-export/v1", "route": "wps_mac", "system": "Darwin",
                   "operation": "native_pdf_export", "editor_version": "1.0", "docx": ev.record(self.source),
                   "pdf": item["pdf"], "pages": 2, "capture_id": "capture-a",
                   "observed_at": datetime.now(timezone.utc).isoformat(),
                   "docx_sha256_after_export": self.spec["docx"]["sha256"]}
        for i, label in enumerate(("open_snapshot", "export_snapshot")):
            snap = self.root / (label + ".png")
            Image.new("RGB", (30, 30), (i * 100, 10, 100)).save(snap)
            payload[label] = ev.record(snap)
        def update():
            receipt.write_text(json.dumps(payload), encoding="utf8")
            item["receipt"] = ev.record(receipt)
        update()
        with patch.object(ev.native, "_verified_observer", return_value={"method": "fixture", "key_id": "A"}):
            args = ("wps_cloud", item, self.root, self.spec["docx"], item["pdf"], 2)
            with self.assertRaises(ValueError):
                ev.origin(*args)
            payload.update(route="wps_cloud", system="Cloud")
            update()
            self.assertEqual(ev.origin(*args)["capture_id"], "capture-a")
            backup = payload["export_snapshot"]
            identical = self.root / "reencoded.png"
            with Image.open(payload["open_snapshot"]["path"]) as image:
                image.save(identical, compress_level=0)
            payload["export_snapshot"] = ev.record(identical)
            update()
            with self.assertRaisesRegex(ValueError, "identical pixels"):
                ev.origin(*args)
            payload["export_snapshot"] = backup
            payload["docx_sha256_after_export"] = "0" * 64
            update()
            with self.assertRaises(ValueError):
                ev.origin(*args)

    def test_readbacks_need_four_distinct_post_write_downloads(self):
        now = datetime.now(timezone.utc).isoformat()
        job = {"authorized": True, "expected": {}, "original_entries": {}, "readbacks": {}}
        for name in ("docx", "worklog"):
            path = self.root / name
            path.write_bytes(name.encode())
            job["expected"][name] = ev.record(path)
            for service in ("wps", "onedrive"):
                entry = service + name
                job["original_entries"].setdefault(service, {})[name] = entry
                out = self.root / entry
                out.write_bytes(name.encode())
                job["readbacks"].setdefault(service, {})[name] = {
                    "entry": entry, "file": ev.record(out), "written_at": now, "downloaded_at": now}
        self.spec = job
        self.save()
        self.assertEqual(ev.readbacks(self.job)["status"], "local_readbacks_match")
        job["readbacks"]["wps"]["docx"]["file"] = job["readbacks"]["onedrive"]["docx"]["file"]
        job["readbacks"]["onedrive"]["worklog"]["entry"] = "new-copy"
        self.save()
        self.assertEqual(len(ev.readbacks(self.job)["gaps"]), 2)
        job["authorized"] = False
        self.save()
        self.assertEqual(ev.readbacks(self.job)["status"], "not_checked")
