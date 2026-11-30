#!/usr/bin/env python3
"""Run and independently accept the post-Word release stage.

The deterministic pipeline produces a pre-render DOCX.  Microsoft Word may
rewrite that package while updating fields and exporting PDF, so the final
artifact needs a separate evidence chain.  This command keeps the two stages
explicit:

    pre-render DOCX -> trusted Word export -> final DOCX/PDF/report
                    -> final submission audit -> final format comparison

It never rewrites a pre-render receipt to the post-Word hash.  The resulting
JSON records both hashes and fails closed when any evidence is missing or
bound to the wrong artifact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from artifact_io import atomic_write_text, paths_alias
from dual_native_release import ReleaseInputs, receipt_dependencies, verify_release
from process_runner import run_process
from semantic_contract import strict_json_dumps, strict_json_read

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    return {"path": str(resolved), "bytes": resolved.stat().st_size, "sha256": sha256(resolved)}


def inspect_docx(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            bad_member = archive.testzip()
        missing = sorted({"[Content_Types].xml", "word/document.xml"} - names)
        return {
            **file_record(path),
            "opc_package_valid": not missing and bad_member is None,
            "missing_members": missing,
            "corrupt_member": bad_member,
        }
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        return {
            "path": str(path.resolve()),
            "bytes": path.stat().st_size if path.exists() else 0,
            "sha256": sha256(path) if path.is_file() else None,
            "opc_package_valid": False,
            "missing_members": [],
            "corrupt_member": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def read_object(path: Path) -> dict[str, Any] | None:
    try:
        value = strict_json_read(path)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def run_step(command: list[str], *, timeout: int = 900) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    try:
        result = run_process(command, cwd=ROOT, timeout=timeout)
        return {
            "returncode": result.returncode,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "command": command,
            "stdout_tail": result.stdout[-3000:],
            "stderr_tail": result.stderr[-3000:],
        }
    except OSError as exc:
        return {
            "returncode": 127,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "command": command,
            "stdout_tail": "",
            "stderr_tail": f"{type(exc).__name__}: {exc}",
        }


def _path(value: Path) -> Path:
    return value.expanduser().resolve()


def _reported_path(value: Any) -> Path | None:
    """Resolve a report path only when the report actually declares one."""
    if not isinstance(value, str) or not value.strip():
        return None
    return _path(Path(value))


def _write(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(path, strict_json_dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _pre_render_checks(source: Path, validation_path: Path) -> tuple[dict[str, Any], list[str]]:
    checks: dict[str, Any] = {}
    blockers: list[str] = []
    source = _path(source)
    validation_path = _path(validation_path)
    source_artifact = inspect_docx(source) if source.is_file() else {
        "path": str(source), "opc_package_valid": False,
    }
    checks["pre_render_artifact"] = source_artifact
    if not source_artifact.get("opc_package_valid"):
        blockers.append("pre_render_docx_not_valid_opc")
    validation = read_object(validation_path)
    checks["pre_render_validation_report"] = str(validation_path)
    if validation is None:
        blockers.append("pre_render_validation_missing_or_invalid")
        return checks, blockers
    checks["pre_render_validation"] = {
        "valid": validation.get("valid"),
        "format_ready": validation.get("format_ready"),
        "serialized_docx_valid": validation.get("serialized_docx_valid"),
        "output_policy": validation.get("output_policy"),
        "compliance_mode": validation.get("compliance_mode"),
    }
    if validation.get("output_policy") != "submission" or validation.get("compliance_mode") != "full":
        blockers.append("pre_render_not_full_submission")
    if validation.get("docx_fully_compliant") is not True:
        blockers.append("pre_render_docx_not_fully_compliant")
    # The pre-render DOCX can legitimately be not_submission_ready until Word
    # supplies independent render evidence. Do not mistake that for a human or
    # semantic blocker, and do not treat it as an approval either.
    submission_status = validation.get("submission_status")
    if submission_status is not None and not isinstance(submission_status, str):
        blockers.append("pre_render_submission_status_malformed")
    elif submission_status in {
        "manual_review_required", "confirmed_semantic_issues",
        "content_pending", "cover_metadata_pending",
    }:
        blockers.append("pre_render_submission_blocked")
    if any(validation.get(key) for key in (
        "manual_review_ledger", "manual_review_findings", "manual_review_markers",
        "manual_review_receipts",
    )):
        blockers.append("pre_render_manual_review_pending")
    if any(validation.get(key) for key in (
        "semantic_issue_confirmations", "semantic_issue_ledger", "semantic_issue_binding",
    )):
        blockers.append("pre_render_semantic_issues_pending")
    pending = validation.get("pending_content")
    placeholder_policy = validation.get("content_placeholder_policy")
    if pending or (isinstance(placeholder_policy, dict) and placeholder_policy.get("pending")):
        blockers.append("pre_render_content_pending")
    if validation.get("preview_placeholders") or validation.get("preview_bypassed_blockers"):
        blockers.append("pre_render_preview_bypass_present")
    cover_metadata = validation.get("cover_metadata")
    if isinstance(cover_metadata, dict) and cover_metadata.get("pending_fields"):
        blockers.append("pre_render_cover_metadata_pending")
    reported_output = validation.get("output_docx")
    if _reported_path(reported_output) != source:
        blockers.append("pre_render_validation_output_path_mismatch")
    if validation.get("valid") is not True or validation.get("format_ready") is not True:
        blockers.append("pre_render_validation_not_passed")
    if validation.get("serialized_docx_valid") is not True:
        blockers.append("pre_render_serialized_docx_not_verified")
    receipt_audit = validation.get("property_receipt_audit")
    if not isinstance(receipt_audit, dict) or receipt_audit.get("valid") is not True:
        blockers.append("pre_render_property_receipts_not_verified")
    else:
        receipts = receipt_audit.get("receipts")
        if not isinstance(receipts, list):
            blockers.append("pre_render_property_receipts_malformed")
        else:
            if any(not isinstance(item, dict) for item in receipts):
                blockers.append("pre_render_property_receipts_malformed")
            receipt_hashes = {
                str(item.get("serialized_docx_sha256"))
                for item in receipts if isinstance(item, dict)
            }
            if receipt_hashes and receipt_hashes != {source_artifact.get("sha256")}:
                blockers.append("pre_render_property_receipt_artifact_hash_mismatch")
            checks["pre_render_property_receipt_hashes"] = sorted(receipt_hashes)
    return checks, blockers


def _existing_word_render_check(
    final_docx: Path, pdf: Path, render_report: Path, *,
    case_id: str | None = None, run_id: str | None = None,
) -> dict[str, Any]:
    """Verify a completed Word render set before allowing audit-only reuse.

    This does not replace the signed render validation performed by
    submission_audit.py. It prevents an audit-only continuation from silently
    consuming a missing, stale, differently scoped, or path/hash-mismatched
    render set.
    """
    from visual_review_protocol import renderer_scope

    final_docx = _path(final_docx)
    pdf = _path(pdf)
    render_report = _path(render_report)
    blockers: list[str] = []
    docx_record = inspect_docx(final_docx) if final_docx.is_file() else {
        "path": str(final_docx), "bytes": 0, "sha256": None, "opc_package_valid": False,
    }
    pdf_record = file_record(pdf) if pdf.is_file() and pdf.stat().st_size > 0 else {
        "path": str(pdf), "bytes": pdf.stat().st_size if pdf.is_file() else 0,
        "sha256": sha256(pdf) if pdf.is_file() else None,
    }
    report = read_object(render_report)
    if not docx_record.get("opc_package_valid"):
        blockers.append("existing_word_render_docx_invalid")
    if not pdf.is_file() or pdf.stat().st_size <= 0:
        blockers.append("existing_word_render_pdf_missing")
    if report is None:
        blockers.append("existing_word_render_report_missing_or_invalid")
        report = {}
    source_record = report.get("source_docx") if isinstance(report.get("source_docx"), dict) else {}
    rendered_record = report.get("rendered_pdf") if isinstance(report.get("rendered_pdf"), dict) else {}
    if _reported_path(source_record.get("path")) != final_docx:
        blockers.append("existing_word_render_docx_path_mismatch")
    if source_record.get("sha256") != docx_record.get("sha256"):
        blockers.append("existing_word_render_docx_hash_mismatch")
    if _reported_path(rendered_record.get("path")) != pdf:
        blockers.append("existing_word_render_pdf_path_mismatch")
    if rendered_record.get("sha256") != pdf_record.get("sha256"):
        blockers.append("existing_word_render_pdf_hash_mismatch")
    scope = renderer_scope(report, str(pdf_record.get("sha256")))
    if scope.get("scope") != "word_delivery":
        blockers.append("existing_word_render_renderer_scope_not_word")
    if scope.get("word_attestation_present") is not True:
        blockers.append("existing_word_render_attestation_missing")
    attestation = report.get("attestation") if isinstance(report.get("attestation"), dict) else {}
    if attestation.get("algorithm") != "HMAC-SHA256" or not isinstance(attestation.get("signature"), str):
        blockers.append("existing_word_render_attestation_malformed")
    if case_id and report.get("case_id") != case_id:
        blockers.append("existing_word_render_case_id_mismatch")
    if run_id and report.get("run_id") != run_id:
        blockers.append("existing_word_render_run_id_mismatch")
    if not render_report.is_file():
        blockers.append("existing_word_render_report_missing")
    return {
        "valid": not blockers,
        "blockers": sorted(set(blockers)),
        "final_docx": docx_record,
        "pdf": pdf_record,
        "render_report": file_record(render_report) if render_report.is_file() else {
            "path": str(render_report), "bytes": 0, "sha256": None,
        },
        "renderer_scope": scope,
        "reuse_means_no_word_or_pdf_render_was_started": True,
        "signed_attestation_is_independently_verified_by_submission_audit": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_docx", type=Path, help="pre-Word DOCX produced by the deterministic pipeline")
    parser.add_argument("final_docx", type=Path, help="post-Word final DOCX; must differ from source_docx")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--render-report", type=Path, required=True)
    parser.add_argument("--visual-audit", type=Path, required=True,
                        help="independent raster visual-sanity report for the final PDF")
    parser.add_argument("--format-spec", type=Path, required=True)
    parser.add_argument("--source-clauses", type=Path,
                        help="current extracted requirement-clauses.json bound to the format spec")
    parser.add_argument("--visual-review-report", type=Path,
                        help="completed native image-based per-page visual review report")
    parser.add_argument("--word-native-receipt", type=Path, help="trusted Word native observation receipt")
    parser.add_argument("--wps-native-receipt", type=Path, help="trusted WPS native observation receipt")
    parser.add_argument("--reuse-existing-word-render", action="store_true",
                        help=("reuse the exact existing final DOCX/PDF/Word render report; "
                              "requires a completed --visual-review-report and never starts Word"))
    parser.add_argument("--run-visual-model-review", action="store_true",
                        help="explicitly invoke native Codex once for every rendered PDF page")
    parser.add_argument("--visual-review-dir", type=Path,
                        help="new empty case-local directory for page images, prompts, and receipts")
    parser.add_argument("--codex-bin", help="native Codex binary; the model remains the project default")
    parser.add_argument("--codex-model", help="explicit native Codex model override")
    parser.add_argument("--codex-reasoning-effort",
                        help="explicit Codex effort value; model support is not inferred")
    parser.add_argument("--visual-page-timeout", type=int, default=180)
    parser.add_argument("--pre-validation", type=Path, required=True)
    parser.add_argument("--submission-audit", type=Path, required=True)
    parser.add_argument("--format-comparison", type=Path, required=True)
    parser.add_argument("--format-comparison-markdown", type=Path)
    parser.add_argument("--acceptance-out", type=Path, required=True)
    parser.add_argument("--official-template", type=Path, required=True)
    parser.add_argument("--official-style-map", type=Path, required=True)
    parser.add_argument("--generated-style-map", type=Path, required=True)
    parser.add_argument("--template-profile", type=Path)
    parser.add_argument("--thesis-profile", type=Path)
    parser.add_argument("--case-id", help="fresh batch case identity bound to this render")
    parser.add_argument("--run-id", help="fresh requirements run identity bound to this render")
    parser.add_argument("--toc-target-map", type=Path,
                        help="trusted source-derived TOC/PAGEREF map for the pre-render DOCX")
    parser.add_argument("--requirements-only", action="store_true")
    parser.add_argument("--word-open-timeout", type=int, default=45)
    parser.add_argument("--word-timeout", type=int, default=180)
    args = parser.parse_args(argv)

    source = _path(args.source_docx)
    final = _path(args.final_docx)
    pdf = _path(args.pdf)
    render_report = _path(args.render_report)
    visual_audit = _path(args.visual_audit)
    pre_validation = _path(args.pre_validation)
    submission_audit = _path(args.submission_audit)
    comparison = _path(args.format_comparison)
    comparison_markdown = _path(args.format_comparison_markdown) if args.format_comparison_markdown else None
    acceptance_out = _path(args.acceptance_out)
    format_spec = _path(args.format_spec)
    source_clauses = _path(args.source_clauses) if args.source_clauses else None
    visual_review_report = _path(args.visual_review_report) if args.visual_review_report else None
    word_receipt = _path(args.word_native_receipt) if args.word_native_receipt else None
    wps_receipt = _path(args.wps_native_receipt) if args.wps_native_receipt else None
    visual_review_dir = _path(args.visual_review_dir) if args.visual_review_dir else None
    official_template = _path(args.official_template)
    official_style_map = _path(args.official_style_map)
    generated_style_map = _path(args.generated_style_map)
    toc_target_map = _path(args.toc_target_map) if args.toc_target_map else None

    case_root = source.parent.resolve()
    output_scope = {
        "final_docx": final,
        "pdf": pdf,
        "render_report": render_report,
        "visual_audit": visual_audit,
        "submission_audit": submission_audit,
        "format_comparison": comparison,
        "acceptance_out": acceptance_out,
    }
    if comparison_markdown:
        output_scope["format_comparison_markdown"] = comparison_markdown
    for label, path in output_scope.items():
        if path == case_root or case_root not in path.parents:
            parser.error(f"{label} must remain inside the case output directory: {path}")
    if toc_target_map is not None and (toc_target_map == case_root or case_root not in toc_target_map.parents):
        parser.error(f"toc target map must remain inside the case output directory: {toc_target_map}")

    if not source.is_file():
        parser.error(f"pre-Word DOCX does not exist: {source}")
    for label, path in (
        ("format spec", format_spec), ("pre-render validation", pre_validation),
        ("official template", official_template), ("official style map", official_style_map),
        ("generated style map", generated_style_map),
    ):
        if not path.is_file():
            parser.error(f"{label} does not exist: {path}")
    output_paths = [source, final, pdf, render_report, visual_audit,
                    submission_audit, comparison, acceptance_out]
    if visual_review_dir:
        output_paths.append(visual_review_dir)
    if comparison_markdown:
        output_paths.append(comparison_markdown)
    input_paths = [pre_validation, format_spec, official_template, official_style_map, generated_style_map]
    if source_clauses:
        input_paths.append(source_clauses)
    if visual_review_report:
        input_paths.append(visual_review_report)
    input_paths.extend(path for path in (word_receipt, wps_receipt) if path)
    if args.template_profile:
        input_paths.append(_path(args.template_profile))
    if args.thesis_profile:
        input_paths.append(_path(args.thesis_profile))
    if toc_target_map:
        input_paths.append(toc_target_map)
    if paths_alias(output_paths + input_paths):
        parser.error("source DOCX, final DOCX, PDF, reports, and acceptance output must be distinct")
    native_dependencies = receipt_dependencies(word_receipt, "word") | receipt_dependencies(wps_receipt, "wps")
    written_outputs = [visual_audit, submission_audit, comparison, acceptance_out]
    if comparison_markdown:
        written_outputs.append(comparison_markdown)
    if not args.reuse_existing_word_render:
        written_outputs.extend([final, pdf, render_report])
    if any(paths_alias((path, output)) for path in native_dependencies for output in written_outputs):
        parser.error("post-render output aliases an input from a native evidence receipt")
    if source == final:
        parser.error("final DOCX must differ from source DOCX")

    if args.run_visual_model_review and visual_review_report:
        parser.error("choose either --run-visual-model-review or --visual-review-report")
    if args.reuse_existing_word_render and args.run_visual_model_review:
        parser.error("--reuse-existing-word-render requires a completed --visual-review-report; it cannot start model review")
    if args.reuse_existing_word_render and visual_review_report is None:
        parser.error("--reuse-existing-word-render requires --visual-review-report")
    if args.run_visual_model_review and (source_clauses is None or visual_review_dir is None):
        parser.error("--run-visual-model-review requires --source-clauses and --visual-review-dir")
    if not args.run_visual_model_review and any((args.codex_bin, args.codex_model, args.codex_reasoning_effort)):
        parser.error("Codex binary/model/effort options require --run-visual-model-review")
    if visual_review_report and source_clauses is None:
        parser.error("--visual-review-report requires --source-clauses for independent verification")
    if source_clauses and (source_clauses == case_root or case_root not in source_clauses.parents):
        parser.error(f"source clauses must remain inside the case output directory: {source_clauses}")
    if visual_review_report and (visual_review_report == case_root or case_root not in visual_review_report.parents):
        parser.error(f"visual review report must remain inside the case output directory: {visual_review_report}")
    if visual_review_dir and (visual_review_dir == case_root or case_root not in visual_review_dir.parents):
        parser.error(f"visual review directory must remain inside the case output directory: {visual_review_dir}")
    if visual_review_dir and visual_review_dir.exists():
        parser.error(f"visual review directory must be new and empty: {visual_review_dir}")
    if args.visual_page_timeout <= 0:
        parser.error("--visual-page-timeout must be a positive integer")

    checks, blockers = _pre_render_checks(source, pre_validation)
    if blockers:
        payload = {
            "schema_version": "1.0",
            "status": "blocked",
            "artifact_stage": "post_word_render",
            "submission_ready": False,
            "stopped_at": "pre_render_validation",
            "word_render_executed": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "pre_render_docx": str(source),
            "pre_render_docx_sha256": checks.get("pre_render_artifact", {}).get("sha256"),
            "case_id": args.case_id,
            "run_id": args.run_id,
            "blockers": sorted(set(blockers)),
            "checks": checks,
        }
        _write(acceptance_out, payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    if args.reuse_existing_word_render:
        reuse_check = _existing_word_render_check(final, pdf, render_report, case_id=args.case_id, run_id=args.run_id)
        checks["existing_word_render"] = reuse_check
        if reuse_check.get("valid") is not True:
            payload = {
                "schema_version": "1.0",
                "status": "blocked",
                "artifact_stage": "post_word_render",
                "submission_ready": False,
                "stopped_at": "existing_word_render_binding",
                "word_render_executed": False,
                "render_reused": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "pre_render_docx": str(source),
                "pre_render_docx_sha256": checks.get("pre_render_artifact", {}).get("sha256"),
                "case_id": args.case_id,
                "run_id": args.run_id,
                "blockers": reuse_check.get("blockers", ["existing_word_render_invalid"]),
                "checks": checks,
            }
            _write(acceptance_out, payload)
            print(json.dumps(payload, ensure_ascii=False))
            return 2

    if args.reuse_existing_word_render:
        render_step = {
            "returncode": 0,
            "reused": True,
            "command": None,
            "stdout_tail": "",
            "stderr_tail": "",
            "existing_render_binding": checks["existing_word_render"],
        }
    else:
        render_cmd = [
            sys.executable, str(ROOT / "scripts" / "word_render_export.py"),
            str(source), str(final), str(pdf), "--report", str(render_report),
            "--open-timeout", str(args.word_open_timeout), "--word-timeout", str(args.word_timeout),
        ]
        if args.case_id:
            render_cmd += ["--case-id", args.case_id]
        if args.run_id:
            render_cmd += ["--run-id", args.run_id]
        if toc_target_map:
            render_cmd += ["--toc-target-map", str(toc_target_map)]
        render_step = run_step(render_cmd)
    checks["word_render"] = render_step
    if render_step["returncode"] != 0:
        blockers.append("word_render_failed")

    if render_step["returncode"] == 0:
        visual_cmd = [
            sys.executable, str(ROOT / "scripts" / "pdf_visual_audit.py"),
            str(pdf), "--out", str(visual_audit),
        ]
        visual_step = run_step(visual_cmd)
        checks["pdf_visual_audit_step"] = visual_step
        if visual_step["returncode"] != 0:
            blockers.append("pdf_visual_audit_failed")

    if render_step["returncode"] == 0 and args.run_visual_model_review:
        try:
            from pypdf import PdfReader
            page_count = len(PdfReader(str(pdf)).pages)
        except (OSError, ValueError, TypeError) as exc:
            page_count = 0
            checks["visual_page_count_preflight"] = {"status": "blocked", "error": f"{type(exc).__name__}: {exc}"}
        if page_count <= 0:
            blockers.append("visual_page_count_preflight_failed")
        visual_review_cmd = [
            sys.executable, str(ROOT / "scripts" / "visual_page_review.py"),
            str(final), str(pdf), "--render-report", str(render_report),
            "--format-spec", str(format_spec), "--source-clauses", str(source_clauses),
            "--work-dir", str(visual_review_dir), "--auto-host-agent", "--host-runtime", "codex",
            "--page-timeout", str(args.visual_page_timeout),
        ]
        if args.codex_bin:
            visual_review_cmd.extend(["--codex-bin", args.codex_bin])
        if args.codex_model:
            visual_review_cmd.extend(["--codex-model", args.codex_model])
        if args.codex_reasoning_effort:
            visual_review_cmd.extend(["--codex-reasoning-effort", args.codex_reasoning_effort])
        if page_count > 0:
            visual_review_step = run_step(
                visual_review_cmd,
                timeout=max(300, args.visual_page_timeout * page_count + 120),
            )
        else:
            visual_review_step = {"returncode": 2, "error": "rendered PDF page count is unavailable"}
        checks["visual_page_review_step"] = visual_review_step
        visual_review_report = visual_review_dir / "visual-review-manifest.json"
        if visual_review_step["returncode"] not in {0, 2}:
            blockers.append("visual_page_review_execution_failed")

    if render_step["returncode"] == 0:
        if visual_review_report is None or source_clauses is None:
            checks["visual_page_review"] = {
                "status": "missing", "valid": False,
                "blockers": ["visual_page_review_missing"],
            }
            blockers.append("visual_page_review_missing")
        elif not visual_review_report.is_file() or not source_clauses.is_file():
            checks["visual_page_review"] = {
                "status": "blocked", "valid": False,
                "blockers": ["visual_page_review_inputs_missing"],
            }
            blockers.append("visual_page_review_inputs_missing")
        else:
            from visual_page_review import verify_visual_review_report
            visual_validation = verify_visual_review_report(
                visual_review_report, final_docx=final, pdf=pdf, render_report=render_report,
                format_spec_path=format_spec, source_clauses_path=source_clauses,
            )
            checks["visual_page_review"] = visual_validation
            if visual_validation.get("valid") is not True:
                blockers.append("visual_page_review_not_passed")

    if render_step["returncode"] == 0:
        audit_cmd = [
            sys.executable, str(ROOT / "scripts" / "submission_audit.py"), str(final),
            "--format-spec", str(format_spec), "--source-docx", str(source),
            "--render-report", str(render_report),
            "--out", str(submission_audit),
        ]
        if visual_review_report and source_clauses:
            audit_cmd.extend([
                "--visual-review-report", str(visual_review_report),
                "--source-clauses", str(source_clauses),
            ])
        if word_receipt:
            audit_cmd.extend(["--word-native-receipt", str(word_receipt)])
        if wps_receipt:
            audit_cmd.extend(["--wps-native-receipt", str(wps_receipt)])
        if args.template_profile:
            audit_cmd += ["--template-profile", str(_path(args.template_profile))]
        if args.thesis_profile:
            audit_cmd += ["--thesis-profile", str(_path(args.thesis_profile))]
        audit_step = run_step(audit_cmd)
        checks["submission_audit_step"] = audit_step
        if audit_step["returncode"] not in {0, 2}:
            blockers.append("post_render_submission_audit_execution_failed")

        comparison_cmd = [
            sys.executable, str(ROOT / "scripts" / "post_generation_format_audit.py"), str(final),
            "--official-template", str(official_template), "--format-spec", str(format_spec),
            "--official-style-map", str(official_style_map),
            "--generated-style-map", str(generated_style_map),
            "--out", str(comparison), "--strict",
        ]
        if comparison_markdown:
            comparison_cmd += ["--markdown", str(comparison_markdown)]
        if args.requirements_only:
            comparison_cmd.append("--requirements-only")
        comparison_step = run_step(comparison_cmd)
        checks["post_render_format_comparison_step"] = comparison_step
        if comparison_step["returncode"] != 0:
            blockers.append("post_render_format_comparison_failed")

    final_artifact = inspect_docx(final) if final.is_file() else {
        "path": str(final), "opc_package_valid": False, "sha256": None,
    }
    checks["post_render_artifact"] = final_artifact
    if not final_artifact.get("opc_package_valid"):
        blockers.append("post_render_docx_not_valid_opc")
    dual_native = verify_release(final, ReleaseInputs(
        word_receipt, wps_receipt, render_report, visual_review_report, format_spec, source_clauses,
    ))
    checks["dual_native_release"] = dual_native
    if (dual_native["status"] != "passed"
            or dual_native["final_docx_sha256"] != final_artifact.get("sha256")):
        blockers.append("dual_native_visual_release_not_passed")
    pdf_artifact = file_record(pdf) if pdf.is_file() else {
        "path": str(pdf), "bytes": 0, "sha256": None,
    }
    checks["post_render_pdf"] = pdf_artifact
    if not pdf.is_file() or pdf.stat().st_size <= 0:
        blockers.append("post_render_pdf_missing")

    render = read_object(render_report)
    checks["render_report"] = str(render_report)
    if not isinstance(render, dict):
        blockers.append("render_report_missing_or_invalid")
    else:
        source_record = render.get("source_docx") if isinstance(render.get("source_docx"), dict) else {}
        rendered_record = render.get("rendered_pdf") if isinstance(render.get("rendered_pdf"), dict) else {}
        if _reported_path(source_record.get("path")) != final:
            blockers.append("render_report_final_docx_path_mismatch")
        if _reported_path(rendered_record.get("path")) != pdf:
            blockers.append("render_report_pdf_path_mismatch")
        if source_record.get("sha256") != final_artifact.get("sha256"):
            blockers.append("render_report_final_docx_hash_mismatch")
        if rendered_record.get("sha256") != (sha256(pdf) if pdf.is_file() else None):
            blockers.append("render_report_pdf_hash_mismatch")
        if args.case_id and render.get("case_id") != args.case_id:
            blockers.append("render_report_case_id_mismatch")
        if args.run_id and render.get("run_id") != args.run_id:
            blockers.append("render_report_run_id_mismatch")

    visual = read_object(visual_audit)
    checks["pdf_visual_audit"] = str(visual_audit)
    if not isinstance(visual, dict):
        blockers.append("pdf_visual_audit_missing_or_invalid")
    else:
        if visual.get("status") != "passed":
            blockers.append("pdf_visual_audit_not_passed")
        visual_pdf = visual.get("pdf") if isinstance(visual.get("pdf"), dict) else {}
        if visual_pdf.get("sha256") != (sha256(pdf) if pdf.is_file() else None):
            blockers.append("pdf_visual_audit_hash_mismatch")

    audit = read_object(submission_audit)
    checks["post_render_submission_audit"] = str(submission_audit)
    if not isinstance(audit, dict):
        blockers.append("post_render_submission_audit_missing_or_invalid")
    else:
        if audit.get("submission_ready") is not True:
            blockers.append("post_render_submission_not_ready")
        if dual_native["status"] == "passed" and audit.get("dual_native_release") != dual_native:
            blockers.append("post_render_submission_dual_native_evidence_mismatch")
        if _reported_path(audit.get("artifact")) != final:
            blockers.append("post_render_submission_artifact_path_mismatch")
        render_validation = audit.get("render_validation")
        if not isinstance(render_validation, dict) or render_validation.get("rendered_verified") is not True:
            blockers.append("post_render_trusted_render_not_verified")
        else:
            evidence = render_validation.get("evidence") if isinstance(render_validation.get("evidence"), dict) else {}
            if evidence.get("source_docx_sha256") != final_artifact.get("sha256"):
                blockers.append("post_render_submission_docx_hash_mismatch")
            rendered_evidence = evidence.get("rendered_pdf") if isinstance(evidence.get("rendered_pdf"), dict) else {}
            if rendered_evidence.get("sha256") != (sha256(pdf) if pdf.is_file() else None):
                blockers.append("post_render_submission_pdf_hash_mismatch")

    final_comparison = read_object(comparison)
    checks["post_render_format_comparison"] = str(comparison)
    if not isinstance(final_comparison, dict):
        blockers.append("post_render_format_comparison_missing_or_invalid")
    else:
        if final_comparison.get("status") != "passed":
            blockers.append("post_render_format_comparison_not_passed")
        generated_inputs = final_comparison.get("inputs") if isinstance(final_comparison.get("inputs"), dict) else {}
        if generated_inputs.get("generated_docx_sha256") != final_artifact.get("sha256"):
            blockers.append("post_render_comparison_artifact_hash_mismatch")
        if _reported_path(generated_inputs.get("generated_docx")) != final:
            blockers.append("post_render_comparison_docx_path_mismatch")
        if _reported_path(generated_inputs.get("format_spec")) != format_spec:
            blockers.append("post_render_comparison_format_spec_path_mismatch")
        if _reported_path(generated_inputs.get("official_style_map")) != official_style_map:
            blockers.append("post_render_comparison_official_style_map_path_mismatch")
        if _reported_path(generated_inputs.get("generated_style_map")) != generated_style_map:
            blockers.append("post_render_comparison_generated_style_map_path_mismatch")
        if args.requirements_only:
            if generated_inputs.get("official_template") not in (None, ""):
                blockers.append("requirements_only_official_template_evidence_present")
            if generated_inputs.get("official_template_sha256") not in (None, ""):
                blockers.append("requirements_only_official_template_hash_present")
        else:
            if _reported_path(generated_inputs.get("official_template")) != official_template:
                blockers.append("post_render_comparison_official_template_path_mismatch")
            if generated_inputs.get("official_template_sha256") != (sha256(official_template) if official_template.is_file() else None):
                blockers.append("post_render_comparison_official_template_hash_mismatch")

    payload = {
        "schema_version": "1.0",
        "status": "accepted" if not blockers else "blocked",
        "artifact_stage": "post_word_render",
        "submission_ready": not blockers,
        "stopped_at": None if not blockers else "post_render_validation",
        "word_render_executed": not args.reuse_existing_word_render,
        "render_reused": args.reuse_existing_word_render,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pre_render_docx": str(source),
        "pre_render_docx_sha256": checks.get("pre_render_artifact", {}).get("sha256"),
        "case_id": args.case_id,
        "run_id": args.run_id,
        "post_render_docx": str(final),
        "post_render_docx_sha256": final_artifact.get("sha256"),
        "rendered_pdf": str(pdf),
        "rendered_pdf_sha256": pdf_artifact.get("sha256"),
        "render_report": str(render_report),
        "visual_audit": str(visual_audit),
        "visual_page_review": str(visual_review_report) if visual_review_report else None,
        "word_native_receipt": str(word_receipt) if word_receipt else None,
        "wps_native_receipt": str(wps_receipt) if wps_receipt else None,
        "submission_audit": str(submission_audit),
        "format_comparison": str(comparison),
        "blockers": sorted(set(blockers)),
        "checks": checks,
        "policy": {
            "pre_render_receipts_are_not_final_receipts": True,
            "final_docx_requires_independent_word_render_and_post_audit": True,
            "reused_word_render_requires_exact_existing_hash_bound_word_receipt": True,
            "final_acceptance_requires_hash_bound_full_page_visual_review": True,
            "same_final_docx_requires_independent_wps_and_word_visual_passes": True,
            "visual_model_review_cannot_authorize_submission_by_itself": True,
            "fail_closed": True,
        },
    }
    _write(acceptance_out, payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["status"] == "accepted" else 2


if __name__ == "__main__":
    raise SystemExit(main())
