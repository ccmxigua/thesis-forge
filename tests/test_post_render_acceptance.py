from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
import fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import batch_rerun_ten_schools as batch  # noqa: E402
import post_render_acceptance as post_render  # noqa: E402
from thesis_format_pipeline import runtime_code_fingerprint  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_valid_pdf(path: Path, text: str = "post-word") -> None:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(str(path))
    document.close()


class PostRenderAcceptanceTests(unittest.TestCase):
    def test_evidence_loader_rejects_duplicate_json_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "evidence.json"
            path.write_text('{"valid":true,"valid":false}', encoding="utf-8")
            self.assertIsNone(post_render.read_object(path))

    def _pre_render_fixture(self, root: Path) -> tuple[Path, Path, str]:
        source = root / "generated.docx"
        Document().save(source)
        digest = _sha256(source)
        validation = root / "validation-report.json"
        validation.write_text(json.dumps({
            "valid": True,
            "format_ready": True,
            "serialized_docx_valid": True,
            "output_policy": "submission",
            "compliance_mode": "full",
            "docx_fully_compliant": True,
            "output_docx": str(source),
            "property_receipt_audit": {
                "valid": True,
                "receipts": [{"serialized_docx_sha256": digest}],
            },
        }), encoding="utf-8")
        return source, validation, digest

    def _batch_fixture(self, root: Path) -> dict:
        case_dir = root / "case"
        work = case_dir / "work"
        requirements = work / "requirements"
        apply_dir = work / "application"
        requirements.mkdir(parents=True)
        apply_dir.mkdir(parents=True)
        output = case_dir / "generated.docx"
        Document().save(output)
        digest = _sha256(output)
        format_spec = requirements / "format-spec.json"
        format_spec.write_text("{}\n", encoding="utf-8")
        (requirements / "schema-validation.json").write_text(
            json.dumps({"valid": True, "errors": []}), encoding="utf-8"
        )
        capability = work / "capability-preflight.json"
        capability.write_text(json.dumps({"status": "passed", "findings": []}), encoding="utf-8")
        validation = apply_dir / "validation-report.json"
        validation.write_text(json.dumps({
            "valid": True,
            "format_ready": True,
            "serialized_docx_valid": True,
            "output_policy": "submission",
            "compliance_mode": "full",
            "docx_fully_compliant": True,
            "output_docx": str(output),
            "property_receipt_audit": {
                "valid": True,
                "receipts": [{"serialized_docx_sha256": digest}],
            },
        }), encoding="utf-8")
        comparison = apply_dir / "format-comparison.json"
        comparison.write_text(json.dumps({"status": "passed"}), encoding="utf-8")
        manifest = work / "pipeline-manifest.json"
        manifest.write_text(json.dumps({
            "status": "completed",
            "compliance_mode": "full",
            "case_id": "fixture-case",
            "inputs": {"baseline_authority": "fallback_input_not_official"},
            "requirements_extraction": {"run_id": "fresh-run"},
            "code_fingerprint": runtime_code_fingerprint(),
            "output": str(output),
            "format_spec": str(format_spec),
            "capability_preflight": str(capability),
            "capability_preflight_status": "passed",
            "validation_report": str(validation),
            "format_comparison": str(comparison),
        }), encoding="utf-8")
        return {
            "returncode": 0,
            "fresh_run": {
                "run_id": "fresh-run",
                "cache_reused": False,
                "pipeline_manifest": str(manifest),
            },
        }

    def test_pre_render_receipts_are_bound_to_the_pre_render_docx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            source, validation, digest = self._pre_render_fixture(Path(td))
            pending_word = json.loads(validation.read_text(encoding="utf-8"))
            pending_word.update(submission_ready=False, submission_status="not_submission_ready")
            validation.write_text(json.dumps(pending_word), encoding="utf-8")
            checks, blockers = post_render._pre_render_checks(source, validation)
            self.assertEqual(blockers, [])
            self.assertEqual(checks["pre_render_artifact"]["sha256"], digest)

            validation.write_text(validation.read_text(encoding="utf-8").replace(digest, "0" * 64), encoding="utf-8")
            _checks, blockers = post_render._pre_render_checks(source, validation)
            self.assertIn("pre_render_property_receipt_artifact_hash_mismatch", blockers)

    def test_pre_render_rejects_draft_and_unresolved_inputs_even_if_format_valid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            source, validation, _ = self._pre_render_fixture(Path(td))
            base = json.loads(validation.read_text(encoding="utf-8"))
            variants = (
                ({"output_policy": "review_draft"}, "pre_render_not_full_submission"),
                ({"compliance_mode": "supported_subset"}, "pre_render_not_full_submission"),
                ({"manual_review_findings": [{"id": "MR-1"}]}, "pre_render_manual_review_pending"),
                ({"manual_review_markers": [{"id": "MR-1"}]}, "pre_render_manual_review_pending"),
                ({"semantic_issue_confirmations": [{"clause_id": "C1"}]}, "pre_render_semantic_issues_pending"),
                ({"pending_content": [{"id": "C1"}]}, "pre_render_content_pending"),
                ({"docx_fully_compliant": False}, "pre_render_docx_not_fully_compliant"),
                ({"preview_placeholders": True}, "pre_render_preview_bypass_present"),
                ({"submission_ready": False, "submission_status": "manual_review_required"},
                 "pre_render_submission_blocked"),
                ({"submission_status": {"status": "passed"}},
                 "pre_render_submission_status_malformed"),
                ({"property_receipt_audit": {"valid": True, "receipts": [None]}},
                 "pre_render_property_receipts_malformed"),
            )
            for change, expected in variants:
                with self.subTest(change=change):
                    validation.write_text(json.dumps({**base, **change}), encoding="utf-8")
                    _, blockers = post_render._pre_render_checks(source, validation)
                    self.assertIn(expected, blockers)

    def test_post_render_outputs_cannot_alias_inputs_or_escape_case(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case"
            case.mkdir()
            source, validation, _ = self._pre_render_fixture(case)
            inputs = [case / name for name in ("spec.json", "official.docx", "official.json", "generated.json")]
            for path in inputs:
                path.write_text("{}", encoding="utf-8")
            base = [str(source), str(case / "final.docx"), str(case / "final.pdf"),
                    "--render-report", str(case / "render.json"),
                    "--visual-audit", str(case / "visual.json"),
                    "--format-spec", str(inputs[0]), "--pre-validation", str(validation),
                    "--submission-audit", str(case / "audit.json"),
                    "--format-comparison", str(case / "comparison.json"),
                    "--acceptance-out", str(case / "acceptance.json"),
                    "--official-template", str(inputs[1]),
                    "--official-style-map", str(inputs[2]),
                    "--generated-style-map", str(inputs[3])]
            for option, replacement in (
                ("--visual-audit", str(validation)),
                ("--format-comparison-markdown", str(root / "outside.md")),
            ):
                with self.subTest(option=option):
                    args = base.copy()
                    if option in args:
                        args[args.index(option) + 1] = replacement
                    else:
                        args.extend([option, replacement])
                    with self.assertRaises(SystemExit):
                        post_render.main(args)

    def test_pre_render_block_writes_explicit_stop_and_never_starts_word(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source, validation, _ = self._pre_render_fixture(root)
            report = json.loads(validation.read_text(encoding="utf-8"))
            report["output_policy"] = "review_draft"
            validation.write_text(json.dumps(report), encoding="utf-8")
            inputs = [root / name for name in ("spec.json", "official.docx", "official.json", "generated.json")]
            for path in inputs:
                path.write_text("{}", encoding="utf-8")
            acceptance = root / "acceptance.json"
            args = [str(source), str(root / "final.docx"), str(root / "final.pdf"),
                    "--render-report", str(root / "render.json"),
                    "--visual-audit", str(root / "visual.json"),
                    "--format-spec", str(inputs[0]), "--pre-validation", str(validation),
                    "--submission-audit", str(root / "audit.json"),
                    "--format-comparison", str(root / "comparison.json"),
                    "--acceptance-out", str(acceptance),
                    "--official-template", str(inputs[1]),
                    "--official-style-map", str(inputs[2]),
                    "--generated-style-map", str(inputs[3])]
            with patch.object(post_render, "run_step") as run_step:
                self.assertEqual(post_render.main(args), 2)
            run_step.assert_not_called()
            result = json.loads(acceptance.read_text(encoding="utf-8"))
            self.assertFalse(result["submission_ready"])
            self.assertFalse(result["word_render_executed"])
            self.assertEqual(result["stopped_at"], "pre_render_validation")

    def test_existing_word_render_reuse_binds_exact_pair_and_scope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            final = root / "final.docx"
            Document().save(final)
            pdf = root / "final.pdf"
            _write_valid_pdf(pdf)
            render_report = root / "render.json"
            render_report.write_text(json.dumps({
                "source_docx": {"path": str(final), "sha256": _sha256(final)},
                "rendered_pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
                "renderer": {"name": "Microsoft Word", "version": "16.105"},
                "attestation": {"algorithm": "HMAC-SHA256", "signature": "opaque-test-signature"},
                "case_id": "case-1", "run_id": "run-1",
            }), encoding="utf-8")
            valid = post_render._existing_word_render_check(
                final, pdf, render_report, case_id="case-1", run_id="run-1",
            )
            self.assertTrue(valid["valid"], valid)
            self.assertEqual(valid["renderer_scope"]["scope"], "word_delivery")
            self.assertTrue(valid["reuse_means_no_word_or_pdf_render_was_started"])

            changed_pdf = root / "changed.pdf"
            _write_valid_pdf(changed_pdf, "changed")
            mismatch = post_render._existing_word_render_check(
                final, changed_pdf, render_report, case_id="case-1", run_id="run-1",
            )
            self.assertFalse(mismatch["valid"])
            self.assertIn("existing_word_render_pdf_path_mismatch", mismatch["blockers"])
            self.assertIn("existing_word_render_pdf_hash_mismatch", mismatch["blockers"])

            lo_report = root / "lo-render.json"
            lo_report.write_text(json.dumps({
                "source_docx": {"path": str(final), "sha256": _sha256(final)},
                "rendered_pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
                "renderer": {"name": "LibreOffice", "version": "26.8"},
            }), encoding="utf-8")
            wrong_scope = post_render._existing_word_render_check(final, pdf, lo_report)
            self.assertFalse(wrong_scope["valid"])
            self.assertIn("existing_word_render_renderer_scope_not_word", wrong_scope["blockers"])
            self.assertIn("existing_word_render_attestation_missing", wrong_scope["blockers"])

    def test_human_review_report_can_resume_acceptance_without_rerendering(self) -> None:
        import visual_page_review  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case"
            case.mkdir()
            source, pre_validation, _ = self._pre_render_fixture(case)
            final = case / "final.docx"
            final_document = Document()
            final_document.add_paragraph("final word output")
            final_document.save(final)
            pdf = case / "final.pdf"
            _write_valid_pdf(pdf)
            render_report = case / "word-render-report.json"
            render_report.write_text(json.dumps({
                "source_docx": {"path": str(final), "sha256": _sha256(final)},
                "rendered_pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
                "renderer": {"name": "Microsoft Word", "version": "16.105"},
                "operating_system": "Darwin",
                "attestation": {"algorithm": "HMAC-SHA256", "signature": "test-only"},
                "case_id": "case-1", "run_id": "run-1",
            }), encoding="utf-8")
            format_spec = case / "format-spec.json"
            official_template = case / "official-template.docx"
            official_style_map = case / "official-style.json"
            generated_style_map = case / "generated-style.json"
            source_clauses = case / "source-clauses.json"
            visual_report = case / "visual-review.json"
            for path, body in (
                (format_spec, "{}\n"), (official_template, "template"),
                (official_style_map, "{}\n"), (generated_style_map, "{}\n"),
                (source_clauses, "{\"clauses\": []}\n"), (visual_report, "{}\n"),
            ):
                path.write_text(body, encoding="utf-8")
            outputs = {
                "visual_audit": case / "visual-audit.json",
                "submission_audit": case / "submission-audit.json",
                "comparison": case / "format-comparison.json",
            }

            def fake_run_step(command: list[str], *, timeout: int = 900) -> dict:
                command_text = " ".join(command)
                if "pdf_visual_audit.py" in command_text:
                    out = Path(command[command.index("--out") + 1])
                    out.write_text(json.dumps({
                        "status": "passed", "pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
                    }), encoding="utf-8")
                    outputs["visual_audit"] = out
                elif "submission_audit.py" in command_text:
                    out = Path(command[command.index("--out") + 1])
                    out.write_text(json.dumps({
                        "submission_ready": True, "artifact": str(final),
                        "render_validation": {"rendered_verified": True, "evidence": {
                            "source_docx_sha256": _sha256(final),
                            "rendered_pdf": {"sha256": _sha256(pdf)},
                        }},
                    }), encoding="utf-8")
                    outputs["submission_audit"] = out
                elif "post_generation_format_audit.py" in command_text:
                    out = Path(command[command.index("--out") + 1])
                    out.write_text(json.dumps({
                        "status": "passed", "inputs": {
                            "generated_docx": str(final), "generated_docx_sha256": _sha256(final),
                            "format_spec": str(format_spec),
                            "official_template": str(official_template),
                            "official_template_sha256": _sha256(official_template),
                            "official_style_map": str(official_style_map),
                            "generated_style_map": str(generated_style_map),
                        },
                    }), encoding="utf-8")
                    outputs["comparison"] = out
                else:
                    self.fail(f"unexpected command in reuse-only flow: {command_text}")
                return {"returncode": 0, "command": command, "stdout_tail": "", "stderr_tail": ""}

            acceptance = case / "acceptance.json"
            args = [
                str(source), str(final), str(pdf), "--render-report", str(render_report),
                "--visual-audit", str(outputs["visual_audit"]), "--format-spec", str(format_spec),
                "--source-clauses", str(source_clauses), "--visual-review-report", str(visual_report),
                "--reuse-existing-word-render", "--pre-validation", str(pre_validation),
                "--submission-audit", str(outputs["submission_audit"]),
                "--format-comparison", str(outputs["comparison"]), "--acceptance-out", str(acceptance),
                "--official-template", str(official_template),
                "--official-style-map", str(official_style_map),
                "--generated-style-map", str(generated_style_map),
                "--case-id", "case-1", "--run-id", "run-1",
            ]
            with patch.object(post_render, "run_step", side_effect=fake_run_step) as run_step, \
                    patch.object(visual_page_review, "verify_visual_review_report", return_value={
                        "valid": True, "status": "passed", "blockers": [],
                    }):
                self.assertEqual(post_render.main(args), 2)
            called_commands = [call.args[0] for call in run_step.call_args_list]
            self.assertEqual(len(called_commands), 3)
            self.assertFalse(any("word_render_export.py" in " ".join(command) for command in called_commands))
            result = json.loads(acceptance.read_text(encoding="utf-8"))
            self.assertFalse(result["submission_ready"])
            self.assertIn("dual_native_visual_release_not_passed", result["blockers"])
            self.assertFalse(result["word_render_executed"])
            self.assertTrue(result["render_reused"])

    def test_batch_acceptance_requires_per_page_visual_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case_result = self._batch_fixture(root)
            manifest_path = Path(case_result["fresh_run"]["pipeline_manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            pre_render = Path(manifest["output"])
            format_spec = Path(manifest["format_spec"])
            final = pre_render.with_name("final-word.docx")
            final_doc = Document()
            final_doc.add_paragraph("post-word")
            final_doc.save(final)
            final_digest = _sha256(final)
            acceptance = final.parent / "post-render-acceptance.json"
            comparison = final.parent / "final-format-comparison.json"
            pdf = final.parent / "final.pdf"
            _write_valid_pdf(pdf)
            render_report = final.parent / "word-render-report.json"
            render_report.write_text(json.dumps({
                "source_docx": {"path": str(final), "sha256": final_digest},
                "rendered_pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
                "case_id": "fixture-case",
                "run_id": "fresh-run",
            }), encoding="utf-8")
            submission_audit = final.parent / "final-submission-audit.json"
            submission_audit.write_text(json.dumps({
                "submission_ready": True,
                "artifact": str(final),
                "render_validation": {
                    "rendered_verified": True,
                    "evidence": {
                        "source_docx_sha256": final_digest,
                        "rendered_pdf": {"sha256": _sha256(pdf)},
                    },
                },
            }), encoding="utf-8")
            markdown = final.parent / "FINAL-FORMAT-COMPARISON.md"
            markdown.write_text("passed\n", encoding="utf-8")
            visual_audit = final.parent / "pdf-visual-audit.json"
            visual_audit.write_text(json.dumps({
                "status": "passed",
                "pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
            }), encoding="utf-8")
            comparison.write_text(json.dumps({
                "status": "passed",
                "inputs": {
                    "generated_docx": str(final),
                    "generated_docx_sha256": final_digest,
                    "format_spec": str(format_spec),
                    "official_template": None,
                    "official_template_sha256": None,
                },
            }), encoding="utf-8")
            acceptance.write_text(json.dumps({
                "status": "accepted",
                "blockers": [],
                "case_id": "fixture-case",
                "run_id": "fresh-run",
                "pre_render_docx_sha256": _sha256(pre_render),
                "post_render_docx": str(final),
                "post_render_docx_sha256": final_digest,
                "rendered_pdf": str(pdf),
                "rendered_pdf_sha256": _sha256(pdf),
                "render_report": str(render_report),
                "visual_audit": str(visual_audit),
                "visual_page_review": None,
                "submission_audit": str(submission_audit),
                "format_comparison": str(comparison),
            }), encoding="utf-8")
            manifest.update({
                "pre_render_output": str(pre_render),
                "post_render_status": "accepted",
                "post_render_acceptance": str(acceptance),
                "post_word_render": {
                    "pre_render_docx": str(pre_render),
                    "final_docx": str(final),
                    "pdf": str(pdf),
                    "render_report": str(render_report),
                    "visual_audit": str(visual_audit),
                    "visual_page_review": str(final.parent / "visual-page-review" / "visual-review-manifest.json"),
                    "submission_audit": str(submission_audit),
                    "format_comparison": str(comparison),
                    "format_comparison_markdown": str(markdown),
                    "requirements_only": True,
                },
                "output": str(final),
                "format_comparison": str(comparison),
            })
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            historical_acceptance = acceptance.read_bytes()
            accepted = batch.case_acceptance(case_result, root=root)
            self.assertFalse(accepted["accepted"], accepted)
            self.assertIn("dual_native_visual_release_not_passed", accepted["blockers"])
            self.assertEqual(acceptance.read_bytes(), historical_acceptance)
            self.assertIn("post_word_render_visual_page_review_missing", accepted["blockers"])
            self.assertIn("independent_visual_page_review_not_passed", accepted["blockers"])
            self.assertNotEqual(_sha256(pre_render), final_digest)

    def test_batch_acceptance_rejects_final_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case_result = self._batch_fixture(root)
            manifest_path = Path(case_result["fresh_run"]["pipeline_manifest"])
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            pre_render = Path(manifest["output"])
            final = pre_render.with_name("final-word.docx")
            final_doc = Document()
            final_doc.add_paragraph("post-word")
            final_doc.save(final)
            acceptance = final.parent / "post-render-acceptance.json"
            comparison = final.parent / "final-format-comparison.json"
            pdf = final.parent / "final.pdf"
            _write_valid_pdf(pdf)
            render_report = final.parent / "word-render-report.json"
            render_report.write_text(json.dumps({
                "source_docx": {"path": str(final), "sha256": _sha256(final)},
                "rendered_pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
            }), encoding="utf-8")
            submission_audit = final.parent / "final-submission-audit.json"
            submission_audit.write_text(json.dumps({
                "submission_ready": True,
                "render_validation": {"rendered_verified": True},
            }), encoding="utf-8")
            markdown = final.parent / "FINAL-FORMAT-COMPARISON.md"
            markdown.write_text("passed\n", encoding="utf-8")
            visual_audit = final.parent / "pdf-visual-audit.json"
            visual_audit.write_text(json.dumps({
                "status": "passed",
                "pdf": {"path": str(pdf), "sha256": _sha256(pdf)},
            }), encoding="utf-8")
            comparison.write_text(json.dumps({
                "status": "passed",
                "inputs": {"generated_docx_sha256": _sha256(final)},
            }), encoding="utf-8")
            acceptance.write_text(json.dumps({
                "status": "accepted",
                "blockers": [],
                "pre_render_docx_sha256": _sha256(pre_render),
                "post_render_docx": str(final),
                "post_render_docx_sha256": "0" * 64,
                "rendered_pdf": str(pdf),
                "rendered_pdf_sha256": _sha256(pdf),
                "render_report": str(render_report),
                "visual_audit": str(visual_audit),
                "submission_audit": str(submission_audit),
                "format_comparison": str(comparison),
            }), encoding="utf-8")
            manifest.update({
                "pre_render_output": str(pre_render),
                "post_render_status": "accepted",
                "post_render_acceptance": str(acceptance),
                "post_word_render": {
                    "pre_render_docx": str(pre_render),
                    "final_docx": str(final),
                    "pdf": str(pdf),
                    "render_report": str(render_report),
                    "visual_audit": str(visual_audit),
                    "submission_audit": str(submission_audit),
                    "format_comparison": str(comparison),
                    "format_comparison_markdown": str(markdown),
                },
                "output": str(final),
                "format_comparison": str(comparison),
            })
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            accepted = batch.case_acceptance(case_result, root=root)
            self.assertFalse(accepted["accepted"])
            self.assertIn("post_render_acceptance_artifact_hash_mismatch", accepted["blockers"])


if __name__ == "__main__":
    unittest.main()
