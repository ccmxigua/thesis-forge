import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from current_session_semantic_review import build_semantic_review_request, current_session_binding
from semantic_contract import sha256_json


class SemanticReviewRequestBridge(TestCase):
    def test_native_canonical_parity_including_order_and_unicode(self):
        with TemporaryDirectory() as scratch:
            source, spec = (Path(scratch) / x for x in ("input.docx", "spec.json"))
            source.write_bytes(b"synthetic application DOCX bytes")
            spec.write_bytes(b'{"ordered":1}\n')
            checks = [{"check_id":"C00039", "document_text":"摘要：数量 164"}, {"check_id":"C1","document_text":"ab\nü"}]
            def create():
                return build_semantic_review_request(checks, case_id="synth", run_id="run-synth", source_path=source,format_spec_path=spec)
            r=create()
            expected=hashlib.sha256(json.dumps([(x["check_id"],x["document_text"]) for x in checks],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
            self.assertEqual(r["document_text_sha256"],expected)
            checks.reverse()
            self.assertNotEqual(create()["document_text_sha256"],expected)
            self.assertEqual(r["checks"][0]["check_id"],"C00039")
            b=current_session_binding(r,code_fingerprint_sha256="a"*64)
            self.assertEqual(b["request_sha256"],sha256_json(r))
            spec.write_bytes(b'{"ordered":1}')
            self.assertNotEqual(create()["format_spec_sha256"],r["format_spec_sha256"])

    def test_empty_check_path_never_mints_an_authorizing_binding(self):
        with TemporaryDirectory() as scratch:
            f=Path(scratch)/"fixture"; f.write_bytes(b"x")
            r=build_semantic_review_request([],case_id="synth",run_id=None,source_path=f,format_spec_path=f)
            self.assertEqual(r["document_text_sha256"],sha256_json([]))
            with self.assertRaisesRegex(ValueError,"non-empty checks"):
                current_session_binding(r,code_fingerprint_sha256="a"*64)
