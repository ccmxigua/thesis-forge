"""Exercise the Parallels host without opening any native application."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import uuid

from docx import Document
import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import windows_word_export as host
import render_attestation as attestation


class Guest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = root = Path(tmp.name).resolve()
        self.source, self.request, self.work = root / "draft.docx", root / "request.json", root / "run"
        doc = Document()
        doc.add_paragraph("Sample")
        doc.save(self.source)
        self.capture = str(uuid.uuid4())
        self.vm = str(uuid.uuid4())
        self.request.write_text(json.dumps({
            "protocol": host.CAPTURE_REQUEST, "editor": "word", "capture_id": self.capture,
            "docx": host.file_record(self.source), "created_at": datetime.now(timezone.utc).isoformat()
        }), encoding="utf8")
        for obj, attr, value in ((host, "PRLCTL", __file__), (host.platform, "system", lambda: "Darwin"),
                                 (attestation, "default_key_path", lambda: root / "word.key"),
                                 (Path, "home", lambda: root)):
            p = patch.object(obj, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def run_guest(self, corrupt=None):
        def guest(argv, **kwargs):
            self.assertEqual(argv[2], "{" + self.vm + "}")
            self.assertNotIn(str(self.source), argv[-1])
            if corrupt == "timeout":
                return SimpleNamespace(returncode=124, stdout="", stderr="timed out")
            shared = self.work / "frozen.docx"
            (self.work / "guest-readback.docx").write_bytes(b"changed" if corrupt == "copy" else shared.read_bytes())
            pdf = self.work / "export.pdf"
            with fitz.open() as doc:
                doc.new_page().insert_text((50, 100), "extractable text")
                doc.set_metadata({"creator": "Other" if corrupt == "creator" else "Microsoft Word"})
                doc.save(pdf)
            event = {"pages": 1, "word_version": "16.1", "system_version": "10.0.23",
                     "capture_id": self.capture, "pdf_sha256": host.sha256_file(pdf),
                     "docx_before": host.sha256_file(shared), "docx_after": host.sha256_file(shared)}
            if corrupt == "request":
                self.request.write_text("{}", encoding="utf8")
            if corrupt in event:
                event[corrupt] = 2 if corrupt == "pages" else "changed"
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(event))
        with patch.object(host, "run_process", guest):
            return host.export(self.source, self.request, self.work, self.vm, 30)

    def test_frozen_receipt_is_bound_to_readback(self):
        report = self.run_guest()
        key = attestation.load_key(windows_vm=True)
        self.assertTrue(attestation.verify(report, key))
        self.assertEqual(report["renderer"]["version"], "16.1")
        self.assertIsNone(attestation.load_key())
        report["renderer"]["version"] = "17.0"
        self.assertFalse(attestation.verify(report, key))

    def test_stale_malformed_and_changed_output(self):
        for case in ("copy", "pages", "docx_before", "docx_after", "creator", "capture_id", "pdf_sha256",
                     "system_version", "timeout", "request"):
            with self.subTest(case=case):
                self.work = self.home / case
                with self.assertRaises((ValueError, RuntimeError)):
                    self.run_guest(case)
                self.assertFalse((self.work / "render.json").exists())

    def test_protect_existing_and_reject_foreign_requests(self):
        self.work.mkdir()
        with self.assertRaises(FileExistsError):
            self.run_guest()
        self.source.write_bytes(b"different")
        with self.assertRaises(ValueError):
            self.run_guest()

    def test_literal_shared_directory_and_canonical_vm_id(self):
        self.work = self.home / "do'not-use"
        with self.assertRaises(ValueError):
            self.run_guest()
        self.vm = "not a uuid"
        with self.assertRaises(ValueError):
            self.run_guest()

    def test_invalid_modes(self):
        key = self.home / "word-windows-vm-export.key"
        key.write_bytes(b"x" * 32)
        key.chmod(0o644)
        with self.assertRaises(PermissionError):
            attestation.load_key(windows_vm=True)
        self.assertFalse(attestation.verify({"attestation": []}, b"x" * 32))
