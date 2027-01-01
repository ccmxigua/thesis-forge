#!/usr/bin/env python3
"""Deterministically apply format-spec.json to a DOCX and verify attributes."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import tempfile
import zipfile
from fractions import Fraction
from io import BytesIO
from math import isfinite
from pathlib import Path
from typing import Any, NamedTuple

from host_adapters.codex import resolve_reasoning_effort
from settings_property_order import (
    active_story_variants, apply_header_parity, check_settings_protection, even_pages_active,
    existing_settings, first_page_active, plan_header_parity, story_override,
)

from docx import Document
from docx.table import Table, _Cell
from docx.enum.section import WD_ORIENT
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor, Twips
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from equation_geometry import has_math_ink, verify_equation
import equation_reflow
import equation_compat

from artifact_io import atomic_write_text, commit_files, sibling_temp
from continued_table_acceptance import (
    continuation_geometry_diagnostic, header_flags as continuation_header_flags,
)
from document_text_font import apply_document_font, audit_document_font, document_font_safe_roles
from font_declarations import set_explicit_faces
from drawing_line_box import effective_line_spacing, inline_drawing_geometry, line_box_assessment
from source_role_binding import build_source_role_bindings
from visible_instance_format import collect_visible_instance_format, declared_line_spacing
from word_text_color import first_fixed_rgb, set_editable_run_rgb, set_fixed_rgb
from docx_semantics import (
    all_body_paragraphs,
    all_story_paragraphs,
    all_table_paragraphs,
    dominant_structural_style,
    fixed_text_sha256,
    has_drawing,
    has_visible_or_object_content,
    is_abstract_title_zh,
    is_display_equation,
    has_toc_field,
    matches_structural_detector,
    iter_document_nodes,
)
from existing_requirement_contract import SCOPED_EXISTING_BINDING
from format_spec_validation import load_and_validate
from header_scope import (
    compile_header_scope_plan, compile_header_scope_rules,
    prepare_header_scope_boundaries,
)
from header_scope_audit import audit_scoped_headers, build_header_scope_review_ledger
from semantic_contract import evidence_payload, sha256_json, strict_json_loads, strict_json_read
from source_literal_binding import (
    SourceFragmentBindingError,
    compose_source_fragments,
    normalize_clause_literal,
)
from source_paper_spacing_contract import compile_source_paper_spacing
from source_table_contract import (
    compile_source_table_contract,
    resolve_bound_requirement_docx,
)
from source_obligation_inventory_input import load_bound_scope_inventory
from source_scope_binding import (
    VERIFIED_ORDERED_SCOPE_BINDINGS,
    ordered_scope_binding_sha256,
    resolve_ordered_field_targets,
    source_ordered_section_boundary,
    validate_source_scope_binding,
)
from source_binding_report import build_source_binding_report
from manual_review import (
    add_manual_review_items,
    filter_manual_marker_ledger,
    review_draft_conflicts_have_exact_markers,
    review_draft_unresolved_clauses_have_markers,
    validate_manual_review_ledger_ingress,
    write_manual_review_ledger,
)
from manual_review_display import (
    MANUAL_REVIEW_STYLE, MANUAL_REVIEW_PLACEHOLDER_STYLE,
    ensure_manual_review_styles, mark_manual_review_paragraph,
    insert_inline_manual_review_markers, append_manual_review_markers,
    audit_manual_review_markers,
)
from native_semantic_review import (
    NativeSemanticReviewError,
    run_native_semantic_review,
)
from current_session_semantic_review import (
    build_semantic_review_request,
    CurrentSessionSemanticReviewError,
    validate_current_session_semantic_review_response,
)
from draft_scorecard import build_scorecard, append_scorecard, audit_scorecard
from semantic_issue_confirmation import validate_bound_ledger_for_spec
from compliance import annotate_satisfied_inputs, finalize_records, historical_clause_snapshot, report as compliance_report
from role_registry import find_existing_style, generated_style, role_config, role_names, structural_detector, style_aliases
from resource_registry import resource_items
from submission_audit import audit_docx as audit_submission_docx
from section_executor import (
    _page_field_runs as _section_page_field_runs,
    add_page_field as _section_add_page_field,
    all_story_paragraphs,
    execute_section_plan,
    normalize_section_property_order,
    remove_page_fields,
    unlink_story_preserving_content,
)
from section_model import audit_plan_against_docx, compile_section_plan
from property_receipts import (
    audit_property_receipts,
    build_property_receipts,
    expected_receipt_ids,
    required_role_actuals,
    same_named_multiple,
    spacing_value_matches,
    flatten,
)
from offline_review_receipt import validate_offline_merge_receipt
from responsibility_ledger import validate_requirement_evaluation_units

ROLE_STYLES = {role: style_aliases(role) for role in role_names()}
ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER,
         "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
         "distributed": WD_ALIGN_PARAGRAPH.DISTRIBUTE}
LINE = {"exact": WD_LINE_SPACING.EXACTLY, "at_least": WD_LINE_SPACING.AT_LEAST,
        "single": WD_LINE_SPACING.SINGLE, "one_point_five": WD_LINE_SPACING.ONE_POINT_FIVE,
        "double": WD_LINE_SPACING.DOUBLE, "multiple": WD_LINE_SPACING.MULTIPLE}

# A missing thesis section is an input gap, not a reason to abandon the
# formatting run.  Keep the placeholder deliberately neutral and make the
# pending state explicit in validation-report.json instead of treating it as
# real thesis content.
NEUTRAL_CONTENT_PLACEHOLDER = "——"
PLACEHOLDER_CONTENT_ROLES = {
    "heading_1", "heading_2", "heading_3", "heading_4",
    "heading_acknowledgments", "heading_appendix", "heading_conclusion",
    "heading_publications", "heading_references",
    "body_text", "abstract_body_zh", "abstract_body_en",
    "keywords_zh", "keywords_en", "bibliography_heading", "bibliography_entry",
}
PLACEHOLDER_CONTENT_LABELS = {
    "heading_1": "一级章节标题",
    "heading_2": "二级章节标题",
    "heading_3": "三级章节标题",
    "heading_4": "四级章节标题",
    "heading_acknowledgments": "致谢/后记章节标题",
    "heading_appendix": "附录章节标题",
    "heading_conclusion": "结论章节标题",
    "heading_publications": "学术成果章节标题",
    "heading_references": "参考文献章节标题",
    "body_text": "论文正文",
    "abstract_body_zh": "中文摘要正文",
    "abstract_body_en": "英文摘要正文",
    "keywords_zh": "中文关键词",
    "keywords_en": "英文关键词",
    "bibliography_heading": "参考文献标题",
    "bibliography_entry": "参考文献条目",
}


def load_json(path: Path) -> dict[str, Any]:
    data = strict_json_read(path)
    if not isinstance(data, dict): raise ValueError(f"{path} must contain an object")
    return data


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _checked_pipeline_file_record(record: Any, label: str) -> tuple[str | None, str | None]:
    if not isinstance(record, dict) or not isinstance(record.get("path"), str):
        return None, f"pipeline_{label}_record_missing"
    path = Path(record["path"]).expanduser()
    try:
        resolved = path.resolve(strict=True)
        digest = _file_sha256(resolved)
        byte_count = resolved.stat().st_size
    except OSError:
        return None, f"pipeline_{label}_record_file_unavailable"
    if record.get("sha256") != digest or record.get("bytes") != byte_count:
        return None, f"pipeline_{label}_record_hash_mismatch"
    return digest, None


def _validate_current_file_record(record: Any, path: Path, label: str) -> list[str]:
    """Check that a manifest record names and hashes this exact current artifact."""
    if not isinstance(record, dict) or not isinstance(record.get("path"), str):
        return [f"{label}_record_missing"]
    try:
        expected_path = Path(record["path"]).expanduser().resolve(strict=True)
        actual_path = path.expanduser().resolve(strict=True)
        actual_sha = _file_sha256(actual_path)
        actual_bytes = actual_path.stat().st_size
    except OSError:
        return [f"{label}_artifact_unavailable"]
    errors = []
    if expected_path != actual_path:
        errors.append(f"{label}_path_mismatch")
    if record.get("sha256") != actual_sha:
        errors.append(f"{label}_sha256_mismatch")
    if record.get("bytes") != actual_bytes:
        errors.append(f"{label}_byte_count_mismatch")
    return errors


def validate_capability_report_for_apply(
    report: Any,
    *,
    report_path: Path,
    format_spec_path: Path,
    spec: dict[str, Any],
    compliance_mode: str,
    source_clauses_path: Path | None = None,
    pipeline_manifest: dict[str, Any] | None = None,
) -> list[str]:
    """Validate capability evidence and enforce its mode-specific hard gate.

    A report is usable only for the exact serialized format spec and run. The
    pipeline manifest adds a second artifact binding when this is a pipeline
    invocation; a direct CLI caller may still use the self-bound report for
    diagnostics, but cannot obtain submission readiness without that manifest.
    """
    if not isinstance(report, dict):
        return ["capability_report_must_be_object"]
    errors: list[str] = []
    if report.get("stage") != "capability_preflight":
        errors.append("capability_report_stage_mismatch")
    if report.get("compliance_mode") != compliance_mode:
        errors.append("capability_report_compliance_mode_mismatch")
    provenance = report.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("stage") != "capability_preflight":
        errors.append("capability_report_provenance_missing")
        provenance = {}
    if provenance.get("run_id") != spec.get("run_id"):
        errors.append("capability_report_run_id_mismatch")
    errors.extend(_validate_current_file_record(
        provenance.get("format_spec"), format_spec_path, "capability_report_format_spec",
    ))
    if source_clauses_path is not None:
        errors.extend(_validate_current_file_record(
            provenance.get("clauses"), source_clauses_path,
            "capability_report_source_clauses",
        ))
    try:
        expected_spec_path = Path(str(provenance.get("format_spec", {}).get("path"))).resolve(strict=True)
        actual_spec_path = format_spec_path.resolve(strict=True)
        if expected_spec_path != actual_spec_path:
            errors.append("capability_report_format_spec_path_mismatch")
    except (OSError, AttributeError, TypeError):
        # The file-record helper above already reports a missing or unreadable
        # path; this branch only keeps malformed nested values fail-closed.
        pass

    findings = report.get("findings")
    if not isinstance(findings, list) or any(not isinstance(item, dict) for item in findings):
        errors.append("capability_report_findings_invalid")
        findings = []
    else:
        from pipeline_finding import integrity_findings
        try:
            if integrity_findings(findings):
                errors.append("capability_report_integrity_failure")
        except ValueError:
            errors.append("capability_report_integrity_failure")
    has_blockers = any(item.get("blocking") is True for item in findings)
    execution_ready = report.get("execution_ready")
    if not isinstance(execution_ready, bool):
        errors.append("capability_report_execution_ready_invalid")
    elif execution_ready == has_blockers:
        errors.append("capability_report_execution_ready_inconsistent")
    if compliance_mode == "full" and has_blockers:
        errors.append("capability_report_full_mode_blocked")

    if pipeline_manifest is not None:
        if pipeline_manifest.get("run_id") != spec.get("run_id"):
            errors.append("pipeline_manifest_run_id_mismatch")
        errors.extend(_validate_current_file_record(
            pipeline_manifest.get("format_spec_record"), format_spec_path,
            "pipeline_format_spec",
        ))
        errors.extend(_validate_current_file_record(
            pipeline_manifest.get("capability_preflight_record"), report_path,
            "pipeline_capability_report",
        ))
        recorded_report_path = pipeline_manifest.get("capability_preflight")
        if not isinstance(recorded_report_path, str):
            errors.append("pipeline_capability_report_path_missing")
        else:
            try:
                if Path(recorded_report_path).resolve(strict=True) != report_path.resolve(strict=True):
                    errors.append("pipeline_capability_report_path_mismatch")
            except OSError:
                errors.append("pipeline_capability_report_unavailable")
    return errors


def validate_current_evaluation_units(
    spec: dict[str, Any],
    *,
    pipeline_manifest: dict[str, Any] | None,
    source_clauses_path: Path | None,
    source_extraction_manifest_path: Path | None = None,
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    """Load and verify evaluation units against manifest-bound source evidence."""
    has_units = any(
        isinstance(requirement, dict) and "evaluation_units" in requirement
        for requirement in spec.get("requirements", [])
    )
    # Review-draft specs do not necessarily declare evaluation-unit projections.
    # In that case there is no projection to authenticate against the semantic
    # ledger; deriving units here would turn an optional analysis artifact into
    # a new requirement and reject otherwise valid drafts.
    if not has_units:
        return [], {}
    if pipeline_manifest is None:
        return ["evaluation_units_require_pipeline_manifest"], {}
    host_receipts = pipeline_manifest.get("host_review_receipts")
    expected_response_sha256: str | None = None
    if isinstance(host_receipts, dict):
        ledger_record = host_receipts.get("semantic_review_ledger")
        expected_response_sha256 = host_receipts.get("aggregate_sha256")
    else:
        offline = pipeline_manifest.get("offline_review_receipt")
        if not isinstance(offline, dict):
            return (["evaluation_units_host_review_receipt_missing"] if has_units else []), {}
        if (offline.get("status") != "offline_merged_without_independent_review"
                or offline.get("submission_ready") is not False
                or source_extraction_manifest_path is None
                or not source_extraction_manifest_path.is_file()):
            return (["evaluation_units_offline_review_receipt_invalid"] if has_units else []), {}
        try:
            extraction_manifest = strict_json_read(source_extraction_manifest_path)
            work_value = pipeline_manifest.get("work_dir")
            if not isinstance(work_value, str) or not work_value:
                raise ValueError("offline pipeline work directory is missing")
            response_value = offline.get("response")
            receipt_value = offline.get("merge_receipt")
            if (not isinstance(response_value, dict) or not isinstance(response_value.get("path"), str)
                    or not isinstance(receipt_value, dict) or not isinstance(receipt_value.get("path"), str)):
                raise ValueError("offline response or merge receipt path is missing")
            verified = validate_offline_merge_receipt(
                response_path=Path(response_value["path"]),
                receipt_path=Path(receipt_value["path"]),
                extraction_manifest=extraction_manifest,
                work=Path(work_value),
            )
            if any(offline.get(key) != verified.get(key) for key in (
                "status", "submission_ready", "response", "merge_receipt",
                "semantic_review_ledger", "merge_commit_marker", "run_id",
                "request_body_sha256", "aggregate_sha256",
            )):
                raise ValueError("offline receipt record differs from current verified artifacts")
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            return ([f"evaluation_units_offline_review_receipt_invalid:{exc}"] if has_units else []), {}
        ledger_record = verified.get("semantic_review_ledger")
        expected_response_sha256 = verified.get("aggregate_sha256")
    if ledger_record is None and not has_units:
        return [], {}
    if not isinstance(ledger_record, dict) or not isinstance(ledger_record.get("path"), str):
        return ["evaluation_units_semantic_ledger_receipt_missing"], {}
    if source_clauses_path is None:
        return ["evaluation_units_current_source_clauses_missing"], {}

    errors = _validate_current_file_record(
        pipeline_manifest.get("source_clause_record"), source_clauses_path,
        "pipeline_source_clauses",
    )
    ledger_path = Path(ledger_record["path"])
    errors.extend(_validate_current_file_record(
        ledger_record, ledger_path, "pipeline_semantic_review_ledger",
    ))
    if errors:
        return errors, {}
    try:
        semantic_ledger = load_json(ledger_path)
        clauses_value = strict_json_read(source_clauses_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [f"evaluation_units_artifact_unreadable:{exc}"], {}
    source_clauses = (
        clauses_value if isinstance(clauses_value, list)
        else clauses_value.get("clauses") if isinstance(clauses_value, dict)
        else None
    )
    if not isinstance(source_clauses, list):
        return ["evaluation_units_source_clauses_invalid"], {}
    return validate_requirement_evaluation_units(
        spec, semantic_ledger, source_clauses,
        expected_run_id=pipeline_manifest.get("run_id"),
        expected_response_sha256=expected_response_sha256,
    )


def _current_manual_review_binding(
    args: argparse.Namespace, spec: dict[str, Any], pipeline_manifest: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Recompute the ledger binding from the live pipeline and source artifacts."""
    errors: list[str] = []
    inputs = pipeline_manifest.get("inputs")
    if not isinstance(inputs, dict):
        return None, ["pipeline_input_records_missing"]
    requirements_sha, requirements_error = _checked_pipeline_file_record(
        inputs.get("requirements"), "requirements",
    )
    source_input_sha, source_error = _checked_pipeline_file_record(
        inputs.get("source"), "source_input",
    )
    errors.extend(error for error in (requirements_error, source_error) if error)
    if any(path is None for path in (
        args.source_clauses, args.source_evidence,
        args.source_evidence_context, args.source_extraction_manifest,
    )):
        errors.append("manual_review_requires_current_extraction_artifacts")
        return None, errors
    try:
        clauses_data = strict_json_read(args.source_clauses)
        clauses = (
            clauses_data if isinstance(clauses_data, list)
            else clauses_data.get("clauses", []) if isinstance(clauses_data, dict)
            else None
        )
        evidence_doc = load_json(args.source_evidence)
        evidence_context = load_json(args.source_evidence_context)
        extraction_manifest = load_json(args.source_extraction_manifest)
        if not isinstance(clauses, list):
            errors.append("source_clauses_must_be_array")
            return None, errors
        source_clause_sha = _file_sha256(args.source_clauses)
        source_evidence_sha = _file_sha256(args.source_evidence)
        source_context_sha = _file_sha256(args.source_evidence_context)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return None, errors + [f"manual_review_source_artifact_unreadable:{exc}"]

    if extraction_manifest.get("status") != "completed":
        errors.append("manual_review_extraction_manifest_not_completed")
    if extraction_manifest.get("cache_reused") is not False:
        errors.append("manual_review_extraction_manifest_not_fresh")
    run_id = extraction_manifest.get("run_id")
    if not isinstance(run_id, str) or not run_id or spec.get("run_id") != run_id:
        errors.append("manual_review_run_id_mismatch")
    if extraction_manifest.get("source_sha256") != requirements_sha:
        errors.append("manual_review_requirements_source_hash_mismatch")
    for key, digest in (
        ("requirement_clauses_sha256", source_clause_sha),
        ("document_evidence_sha256", source_evidence_sha),
        ("evidence_sha256", source_context_sha),
    ):
        if extraction_manifest.get(key) != digest:
            errors.append(f"manual_review_extraction_{key}_mismatch")

    provenance = spec.get("semantic_review_provenance")
    manifest_provenance = extraction_manifest.get("semantic_review_provenance")
    if provenance is not None or manifest_provenance is not None:
        if not isinstance(provenance, dict) or provenance != manifest_provenance:
            errors.append("manual_review_semantic_provenance_mismatch")
        else:
            if provenance.get("run_id") != run_id:
                errors.append("manual_review_semantic_provenance_run_mismatch")
            if provenance.get("source_sha256") != extraction_manifest.get("source_sha256"):
                errors.append("manual_review_semantic_provenance_source_mismatch")
            if provenance.get("clause_sha256") != sha256_json(clauses):
                errors.append("manual_review_semantic_provenance_clause_mismatch")
            if provenance.get("evidence_sha256") != sha256_json(evidence_payload(evidence_doc)):
                errors.append("manual_review_semantic_provenance_evidence_mismatch")
    elif spec.get("analysis_mode") == "llm_primary":
        errors.append("manual_review_llm_primary_provenance_missing")

    official_record = inputs.get("official_template_evidence")
    official_template_sha: str | None = None
    if official_record is not None:
        official_template_sha, template_error = _checked_pipeline_file_record(
            official_record, "official_template",
        )
        if template_error:
            errors.append(template_error)
        if args.official_template is None:
            errors.append("manual_review_official_template_argument_missing")
        else:
            try:
                if _file_sha256(args.official_template) != official_template_sha:
                    errors.append("manual_review_official_template_argument_mismatch")
            except OSError:
                errors.append("manual_review_official_template_argument_unavailable")
    elif args.official_template is not None:
        errors.append("manual_review_unregistered_official_template_argument")

    semantic_provenance = provenance if isinstance(provenance, dict) else {}
    case_id = pipeline_manifest.get("case_id") or "standalone"
    if (args.case_id or "standalone") != case_id:
        errors.append("manual_review_case_id_mismatch")
    binding = {
        "case_id": case_id,
        "run_id": run_id,
        "source_sha256": semantic_provenance.get(
            "source_sha256", source_input_sha
        ),
        "clause_sha256": semantic_provenance.get("clause_sha256", source_clause_sha),
        "evidence_sha256": semantic_provenance.get("evidence_sha256", source_context_sha),
        "request_sha256": semantic_provenance.get("request_sha256"),
        "requirements_sha256": requirements_sha,
        "input_source_sha256": source_input_sha,
        "format_spec_sha256": _file_sha256(args.format_spec),
        "official_template_sha256": official_template_sha,
        "official_template_source": inputs.get("official_template_source"),
    }
    return (binding if not errors else None), errors


def format_spec_blockers(
    spec: dict[str, Any], compliance_mode: str = "full",
    confirmed_semantic_issue_ids: set[str] | None = None,
    *, review_draft_manual_ledger: dict[str, Any] | None = None,
    allow_source_bound_review_draft_conflicts: bool = False,
) -> list[str]:
    """Identify concrete apply-time blockers for the selected compliance mode."""
    confirmed_semantic_issue_ids = confirmed_semantic_issue_ids or set()
    completeness = spec.get("completeness") if isinstance(spec.get("completeness"), dict) else {}
    unresolved_clause_ids = set(completeness.get("unresolved_clause_ids") or [])
    relief_ids = confirmed_semantic_issue_ids if compliance_mode == "supported_subset" else set()
    remaining_unresolved = unresolved_clause_ids - relief_ids
    blockers = []
    if spec.get("status") == "needs_clarification" and (
        compliance_mode == "full" or remaining_unresolved
    ):
        blockers.append("status_needs_clarification")
    if remaining_unresolved: blockers.append("unresolved_clauses")
    if completeness.get("missing_clause_ids"): blockers.append("missing_clauses")
    if spec.get("blocking_errors") and not (
        allow_source_bound_review_draft_conflicts
        and compliance_mode == "supported_subset"
        and review_draft_conflicts_have_exact_markers(spec, review_draft_manual_ledger)
    ):
        blockers.append("blocking_errors")
    if compliance_mode == "full" and confirmed_semantic_issue_ids:
        blockers.append("confirmed_semantic_issues")
    if compliance_mode == "full" and completeness.get("unsupported_items"):
        blockers.append("unsupported_items")
    records = spec.get("clause_compliance") if isinstance(spec.get("clause_compliance"), list) else []
    if compliance_mode == "full":
        if not records: blockers.append("missing_clause_compliance")
        elif not compliance_report(records, "full", "analysis")["execution_ready"]:
            blockers.append("full_compliance_analysis_failed")
    return blockers
def canonicalize_docx_zip(path: Path) -> None:
    """Remove wall-clock ZIP metadata so identical OOXML yields identical DOCX bytes."""
    temporary = path.with_suffix(path.suffix + ".canonical")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(temporary, "w") as target:
        for name in source.namelist():
            original = source.getinfo(name)
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = original.compress_type
            info.comment = original.comment
            info.extra = b""
            info.internal_attr = original.internal_attr
            info.external_attr = original.external_attr
            info.create_system = original.create_system
            target.writestr(info, source.read(name))
    temporary.replace(path)


def style_names(doc: Document) -> set[str]:
    return {s.name for s in doc.styles}


def ensure_paragraph_style(doc: Document, name: str, base: str = "Normal"):
    if name in style_names(doc):
        return doc.styles[name]
    style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    if base in style_names(doc): style.base_style = doc.styles[base]
    return style


def _insert_paragraph_before(anchor: Paragraph, text: str, style_name: str) -> Paragraph:
    paragraph = anchor._parent.add_paragraph(text, style=style_name)
    anchor._p.addprevious(paragraph._p)
    return paragraph


def _insert_paragraph_after(anchor: Paragraph, text: str, style_name: str) -> Paragraph:
    """Insert a paragraph after an XML paragraph, including inside table cells."""
    element = OxmlElement("w:p")
    anchor._p.addnext(element)
    paragraph = Paragraph(element, anchor._parent)
    paragraph.style = style_name
    paragraph.add_run(text)
    return paragraph


def insert_missing_content_placeholders(doc: Document, spec: dict[str, Any],
                                        mappings: dict[str, Any], *,
                                        review_draft: bool = False) -> list[dict[str, Any]]:
    """Fill missing executable content roles with auditable placeholders.

    Structural mapping failures remain failures: if a table cell or semantic
    object exists but was assigned to the wrong role, silently adding a dummy
    paragraph would hide a formatting bug.  Only genuine ``content_missing``
    coverage gaps receive ``——``.  Existing placeholders are reported too, so
    a second run cannot accidentally turn a pending document into a ready one.
    """
    if review_draft:
        ensure_manual_review_styles(doc)
    body = list(all_body_paragraphs(doc))
    pending: dict[str, dict[str, Any]] = {}

    for role in PLACEHOLDER_CONTENT_ROLES:
        mapping = mappings.get(role)
        if not mapping:
            continue
        matching = [paragraph for paragraph in body
                    if paragraph.style.name == mapping["style_name"]
                    and paragraph.text.strip() == NEUTRAL_CONTENT_PLACEHOLDER]
        count = len(matching)
        if count:
            if review_draft:
                for paragraph in matching:
                    mark_manual_review_paragraph(paragraph)
            pending[role] = {
                "role": role,
                "label": PLACEHOLDER_CONTENT_LABELS.get(role, role),
                "category": "thesis_content",
                "status": "pending_user_content",
                "placeholder": NEUTRAL_CONTENT_PLACEHOLDER,
                "style": mapping["style_name"],
                "count": count,
                "origin": "existing_placeholder",
            }

    coverage = role_coverage(doc, spec.get("roles", {}), mappings)
    for item in coverage:
        role = item["role"]
        if role not in PLACEHOLDER_CONTENT_ROLES:
            continue
        if item.get("expectation") != "required" or item.get("status") != "missing":
            continue
        # A structural match with the wrong style is a role-migration problem,
        # not absent thesis content.  The semantic-priority pass handles the
        # known heading/keyword case; other mapping failures must stay visible.
        if item.get("failure_type") != "content_missing":
            continue
        if role in pending:
            continue
        mapping = mappings.get(role)
        if not mapping:
            continue
        marker_text = (
            f"【待补充：{PLACEHOLDER_CONTENT_LABELS.get(role, role)}】"
            if review_draft else NEUTRAL_CONTENT_PLACEHOLDER
        )
        marker_style = MANUAL_REVIEW_PLACEHOLDER_STYLE if review_draft else mapping["style_name"]
        paragraph = doc.add_paragraph(style=marker_style)
        paragraph.add_run(marker_text)
        if review_draft:
            mark_manual_review_paragraph(paragraph)
        pending[role] = {
            "role": role,
            "label": PLACEHOLDER_CONTENT_LABELS.get(role, role),
            "category": "thesis_content",
            "status": "pending_user_content",
            "placeholder": marker_text,
            "style": marker_style,
            "count": 1,
            "origin": "inserted_document_end",
            "reason": "required content role had no source content mapped",
            "source_structural_count": item.get("structural_count", 0),
            "paragraph_text": paragraph.text,
        }
        body.append(paragraph)
    return [pending[role] for role in sorted(pending)]


def _abstract_anchor(doc: Document) -> Paragraph | None:
    return next((p for p in doc.paragraphs if is_abstract_title_zh(p)), None)


def _document_start_anchor(doc: Document) -> tuple[Paragraph, bool]:
    """Return a body anchor at the absolute document start.

    A cover is a document-level front-matter region, not content that belongs
    next to the first abstract.  The synthetic-anchor path also handles source
    fragments whose first body item is a table rather than a paragraph.
    """
    body = doc._body._element
    first = next((child for child in body if child.tag != qn("w:sectPr")), None)
    if first is not None and first.tag == qn("w:p"):
        return Paragraph(first, doc._body), False
    anchor = doc.add_paragraph()
    body.remove(anchor._p)
    if first is None:
        body.insert(0, anchor._p)
    else:
        first.addprevious(anchor._p)
    return anchor, True


def _paragraph_has_page_break(paragraph: Paragraph) -> bool:
    return bool(paragraph._p.xpath('.//w:br[@w:type="page"]'))


def _remove_generated_paragraphs(doc: Document, style_names_to_remove: set[str]) -> int:
    removed = 0
    for paragraph in list(doc.paragraphs):
        if paragraph.style.name in style_names_to_remove:
            paragraph._element.getparent().remove(paragraph._element); removed += 1
    return removed


def _generated_cover_block(doc: Document, institution: str) -> list[Paragraph]:
    """Return the bounded front-matter block produced by the cover compiler."""
    paragraphs = list(doc.paragraphs)
    institution_styles = {"Thesis Cover Institution"}
    start = next(
        (index for index, paragraph in enumerate(paragraphs)
         if paragraph.style.name in institution_styles
         and paragraph.text.strip() == str(institution or "").strip()),
        None,
    )
    if start is None:
        return []
    end = next(
        (index for index in range(start, len(paragraphs))
         if _paragraph_has_page_break(paragraphs[index])),
        None,
    )
    if end is None:
        return []
    return paragraphs[start:end + 1]


class _CoverOwnershipError(ValueError):
    """A prior compiler marker is present but the removable range is uncertain."""


def _prior_cover_block(
    doc: Document, institution: str, allowed: set[str],
    styles: dict[str, str] | None, fields: list[dict[str, Any]] | None,
) -> list[Paragraph]:
    """Prove a contiguous, literal compiler block before removing a single node."""
    markers = [p for p in doc.paragraphs if p.style.name == "Thesis Cover Institution"]
    if not markers:
        return []
    block = _generated_cover_block(doc, institution)
    body = doc._body._element
    if len(markers) != 1 or not block or block[0]._p is not body[0]:
        raise _CoverOwnershipError("missing or ambiguous starting marker or terminal break")
    for index, p in enumerate(block):
        if p._p is not body[index] or p.style.name not in allowed:
            raise _CoverOwnershipError("an intervening item has no generated cover role")
        if (any(c.tag not in {qn("w:pPr"), qn("w:r")} for c in p._p)
                or p._p.xpath(".//w:sectPr|.//w:pPrChange|.//w:rPrChange")):
            raise _CoverOwnershipError("structural content in the prior cover")
        for run in p.runs:
            if any(c.tag not in {qn("w:rPr"), qn("w:t"), qn("w:br")} for c in run._r):
                raise _CoverOwnershipError("non-literal content in the prior cover")
        breaks = list(p._p.iter(qn("w:br")))
        if index == len(block) - 1:
            # The compiler appends an independent final run. A later break
            # in body text must never stand in for a damaged cover ending.
            last = p._p[-1]
            if (len(breaks) != 1 or last.tag != qn("w:r")
                    or [n for n in last if n.tag != qn("w:rPr")] != breaks):
                raise _CoverOwnershipError("the final page break is not an isolated terminal run")
        elif breaks:
            raise _CoverOwnershipError("unexpected break within the prior cover")
    if styles is not None and fields is not None:
        # Values may legitimately have changed since the previous compilation.
        # Bind old paragraphs by field order, role and compiler-owned prefixes.
        cursor = 1
        for field in fields:
            kind = field["id"] if field["id"] in {"title_zh", "title_en"} else "value"
            candidates = {styles[kind]}
            if kind != "value":
                candidates.add(generated_style("thesis_" + kind))
            prefix = _cover_field_prefix(field)
            if cursor < len(block):
                p = block[cursor]
                if (p.style.name in candidates and p.text.startswith(prefix)
                        and (not field["required"] or p.text[len(prefix):].strip())):
                    cursor += 1
                    continue
            if field["required"] or field.get("label_display_policy") == "always":
                raise _CoverOwnershipError("missing or unexpected required field in the prior cover")
        if cursor != len(block):
            raise _CoverOwnershipError("unmatched paragraphs in the prior cover")
    return block


def _remove_generated_cover_block(doc: Document, style_names_to_remove: set[str],
                                  institution: str, *, retired: set[Any] | None = None,
                                  styles: dict[str, str] | None = None,
                                  fields: list[dict[str, Any]] | None = None) -> int:
    """Remove only a previously generated cover block.

    ``Title`` and ``English Title`` are legitimate source-document styles, so
    removing every paragraph carrying a mapped title style would delete the
    thesis titles before the cover compiler runs.  A generated cover has a
    stable institution anchor and an explicit page break; use that bounded
    block as the idempotent cleanup scope instead of treating a semantic style
    name as an ownership marker.
    """
    block = _prior_cover_block(doc, institution, style_names_to_remove, styles, fields)
    removed = 0
    for paragraph in block:
        if paragraph.style.name in style_names_to_remove:
            paragraph._element.getparent().remove(paragraph._element)
            if retired is not None:
                retired.add(paragraph._p)
            removed += 1
    return removed


def _metadata_value(metadata: dict[str, Any], field_id: str) -> str:
    value = metadata.get(field_id)
    if (field_id in {"first_discipline", "second_discipline"}
            and value is not None and not isinstance(value, str)):
        raise ValueError(f"cover metadata {field_id} must be a string")
    if field_id == "co_supervisors" and isinstance(value, list):
        return "、".join(str(item.get("name", "")) for item in value if isinstance(item, dict))
    return "" if value is None else str(value)


def _trusted_cover_metadata(profile: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    metadata = profile.get("cover_metadata", {})
    if not isinstance(metadata, dict):
        return {}, False
    trust = metadata.get("trust", {})
    trusted = (isinstance(trust, dict) and trust.get("confirmed") is True and
               trust.get("source") in {"user_confirmed", "source_document", "authoritative_record"})
    return (metadata if trusted else {}), trusted


def _cover_field_value(cover: dict[str, Any], metadata: dict[str, Any], field: dict[str, Any]) -> tuple[str, bool]:
    value = _metadata_value(metadata, field["id"])
    if value.strip():
        return value, False
    if field.get("display_policy") == "required":
        return str(cover.get("missing_value_placeholder") or "——"), True
    return "", False


def _cover_field_text(field: dict[str, Any], value: str) -> str | None:
    """Keep label visibility distinct from missing/optional instance values."""
    if not value and field.get("label_display_policy", "with_value") != "always":
        return None
    return _cover_field_prefix(field) + value


def _cover_field_prefix(field: dict[str, Any]) -> str:
    if (field.get("id") in {"title_zh", "title_en"}
            and field.get("label_display_policy", "with_value") != "always"):
        return ""
    label = str(field.get("label", ""))
    return label if label.endswith(("：", ":")) else label + "："


def _compile_non_public_administration(cover: dict[str, Any], profile: dict[str, Any],
                                       metadata: dict[str, Any], trusted: bool) -> dict[str, Any] | None:
    administration = cover.get("non_public_administration")
    if not isinstance(administration, dict):
        return None
    security_level = profile.get("security_level")
    declared_approval_status = profile.get("approval_status")
    approval_status = declared_approval_status or "unknown"
    approval_status_origin = (
        "legacy_absent" if declared_approval_status is None
        else "explicit_unknown" if declared_approval_status == "unknown"
        else "declared"
    )
    publication_default_policy = administration.get("publication_default_policy")
    policy_implies_public = (
        publication_default_policy == "unapproved_is_public"
        and approval_status == "not_approved"
    )
    effective_security_level = (
        "public" if policy_implies_public and security_level is None
        else security_level
    )
    fields: list[dict[str, Any]] = []
    for field in sorted(administration.get("fields", []), key=lambda item: item.get("order", 0)):
        value = _metadata_value(metadata, field.get("id", "")) if trusted else ""
        fields.append({
            "id": field.get("id"), "label": field.get("label"), "order": field.get("order"),
            "value": value if value.strip() else "",
            "value_kind": "trusted" if value.strip() else "omitted",
            "source": field.get("value_from"),
            "display_policy": field.get("display_policy"),
        })
    if (policy_implies_public
            and security_level in {"restricted", "classified"}):
        status = "conflicting_external_evidence"
    elif effective_security_level == "public":
        status = "blank_public"
    elif (security_level in {"restricted", "classified"}
          and approval_status == "approved"
          and all(item["value_kind"] == "trusted" for item in fields)):
        status = "provided_unverified"
    else:
        status = "pending_external_approval"
    return {
        "applicability": administration.get("applicability"),
        "public_policy": administration.get("public_policy"),
        "publication_default_policy": publication_default_policy,
        "approval_status": approval_status,
        "approval_status_origin": approval_status_origin,
        "approval_status_verified": False,
        "effective_security_level": effective_security_level,
        "security_level_derivation": (
            "source_policy_and_explicit_not_approved" if policy_implies_public
            and security_level is None else "declared_or_unknown"
        ),
        "source_region": administration.get("source_region"),
        "security_marking_options": copy.deepcopy(
            administration.get("security_marking_options") or []
        ),
        "security_level": security_level,
        "status": status,
        "fields": fields,
    }


def _shared_embargo_range_label_ids(fields: Any) -> frozenset[str]:
    """Identify the one source label that binds the ordered embargo date range.

    BSU's source row has one visible ``保密期限`` label followed by a date
    range.  The executable contract keeps the two endpoints distinct, but the
    linear review-draft cover should render that shared label only once.  Keep
    this projection narrow: it applies only when both endpoint IDs, source
    metadata paths, identical labels, and source order are all present.
    """
    if not isinstance(fields, list):
        return frozenset()
    pair = [
        field for field in fields
        if isinstance(field, dict)
        and field.get("id") in {"embargo_start", "embargo_until"}
    ]
    if len(pair) != 2:
        return frozenset()
    by_id = {field.get("id"): field for field in pair}
    start = by_id.get("embargo_start")
    end = by_id.get("embargo_until")
    if not isinstance(start, dict) or not isinstance(end, dict):
        return frozenset()
    start_order = start.get("order")
    end_order = end.get("order")
    if (
        start.get("label_display_policy") != "always"
        or end.get("label_display_policy") != "always"
        or not isinstance(start.get("label"), str)
        or not start.get("label")
        or start.get("label") != end.get("label")
        or start.get("value_from") != "thesis_profile.cover_metadata.embargo_start"
        or end.get("value_from") != "thesis_profile.cover_metadata.embargo_until"
        or isinstance(start_order, bool) or not isinstance(start_order, int)
        or isinstance(end_order, bool) or not isinstance(end_order, int)
        or start_order >= end_order
    ):
        return frozenset()
    return frozenset({"embargo_start", "embargo_until"})


def compile_cover_contract(cover: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Compile written requirements and trusted instance data into an executable contract."""
    metadata, trusted = _trusted_cover_metadata(profile)
    fields = []
    for field in sorted(cover.get("fields", []), key=lambda item: item["order"]):
        value, placeholder = _cover_field_value(cover, metadata, field)
        fields.append({
            "id": field["id"], "label": field["label"], "order": field["order"],
            "required": field.get("display_policy") == "required", "value": value,
            "label_display_policy": field.get("label_display_policy", "with_value"),
            "value_kind": "placeholder" if placeholder else ("trusted" if value else "omitted"),
            "source": field.get("value_from"),
            "style_role": field["id"] if field["id"] in {"title_zh", "title_en"} else "cover_field_value",
        })
    contract = {
        "schema_version": "1.0", "institution": cover.get("institution"),
        # Normalize the legacy abstract-relative declaration to the actual
        # executable contract: every generated cover starts the document.
        "before_role": "document_start",
        "metadata_status": "trusted" if trusted else "pending",
        "missing_value_policy": cover.get("missing_value_policy", "placeholder"),
        "missing_value_placeholder": cover.get("missing_value_placeholder", "——"),
        "layout_id": cover.get("layout_id", "linear"),
        "fields": fields,
    }
    administration = _compile_non_public_administration(cover, profile, metadata, trusted)
    if administration is not None:
        contract["non_public_administration"] = administration
        # An explicitly source-required printed label is not an approval or
        # security value. Keep it in source order even when values remain
        # blank/pending; never synthesize or render administrative completion.
        admin_fields = cover["non_public_administration"].get("fields", [])
        shared_embargo_label_ids = _shared_embargo_range_label_ids(admin_fields)
        for field in admin_fields:
            if field.get("label_display_policy") == "always":
                if (field.get("id") == "embargo_until"
                        and shared_embargo_label_ids):
                    continue
                fields.append({"id": field["id"], "label": field["label"], "order": field["order"],
                    "required": False, "value": "", "value_kind": "label_only",
                    "label_display_policy": "always", "source": "source_label_only",
                    "style_role": "cover_field_value"})
        fields.sort(key=lambda item: item["order"])
    return contract


_LINEAR_COVER_ROLES = frozenset({
    "thesis_title_zh", "thesis_title_en", "cover_field_label", "cover_field_value",
})


class _CoverSpan(NamedTuple):
    role: str
    paragraph: Paragraph
    text: str
    start: int
    end: int


def _format_generated_cover_field(
    paragraph: Paragraph, field: dict[str, Any], text: str,
    role_specs: dict[str, Any], targets: list[_CoverSpan] | None,
) -> None:
    """Use the compiler's exact prefix and value boundary, never search a source paragraph."""
    value = field["value"]
    prefix = text[:len(text) - len(value)]
    title = field["id"] in {"title_zh", "title_en"}
    value_role = "thesis_" + field["id"] if title else "cover_field_value"
    spans = [("cover_field_label", prefix, 0), (value_role, value, len(prefix))]
    active = [(role, part, start) for role, part, start in spans if part]
    if title:
        # Preserve the historical fallback for unspecified title properties.
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if not any(role_specs.get(role) for role, _, _ in active):
        run = paragraph.add_run(text)
        if title:
            _cover_title_defaults(run, field["id"])
    else:
        for role, part, start in active:
            run = paragraph.add_run(part)
            if title and role == value_role:
                _cover_title_defaults(run, field["id"])
            props = role_specs.get(role, {})
            if props.get("font"):
                _apply_editable_run_font(run, props["font"])
            # Placeholders cannot witness the presence of trusted metadata.
            if props and targets is not None and (
                role == "cover_field_label" or field["value_kind"] == "trusted"
            ):
                targets.append(_CoverSpan(role, paragraph, text, start, start + len(part)))
        # A single paragraph has one set of layout properties. Conflicting
        # role declarations remain observable, with no arbitrary winner.
        layouts = [role_specs[role]["paragraph"] for role, _, _ in active
                   if role_specs.get(role, {}).get("paragraph")]
        if layouts and all(item == layouts[0] for item in layouts):
            apply_direct_format(paragraph, {"paragraph": layouts[0]})
    # The sole terminal break belongs to the compiler, never to an interior
    # field's inherited style. An incompatible rule will disagree on readback.
    paragraph.paragraph_format.page_break_before = False


def _cover_title_defaults(run: Run, field_id: str) -> None:
    if field_id == "title_zh":
        run.font.name = "SimHei"
        run.font.size = Pt(22)
    else:
        run.font.name = "Times New Roman"
        run.font.size = Pt(16)
        run.bold = True


def apply_cover(doc: Document, cover: dict[str, Any], profile: dict[str, Any],
                contract: dict[str, Any] | None = None,
                mappings: dict[str, Any] | None = None, *,
                role_specs: dict[str, Any] | None = None,
                generated_targets: list[_CoverSpan] | None = None,
                retired_targets: set[Any] | None = None) -> dict[str, Any]:
    counts: dict[str, Any] = {"removed_generated_paragraphs": 0, "fields_written": 0,
                              "trusted_fields_written": 0, "placeholder_fields_written": 0,
                              "label_only_fields_written": 0,
                              "metadata_status": "not_applicable", "metadata_pending_fields": []}
    if not cover: return counts
    contract = contract or compile_cover_contract(cover, profile)
    if "official_template_regions" in (cover.get("layout_id"), contract.get("layout_id")):
        raise ValueError(
            "cover layout official_template_regions must be assembled from a verified official "
            "DOCX template before style application; synthetic cover drawing is prohibited"
        )
    counts["metadata_status"] = contract["metadata_status"]
    mappings = mappings or {}
    styles = {
        "institution": "Thesis Cover Institution",
        "title_zh": mappings.get("thesis_title_zh", {}).get("style_name") or generated_style("thesis_title_zh") or "Thesis Cover Title ZH",
        "title_en": mappings.get("thesis_title_en", {}).get("style_name") or generated_style("thesis_title_en") or "Thesis Cover Title EN",
        "label": generated_style("cover_field_label") or "Thesis Cover Field Label",
        "value": generated_style("cover_field_value") or "Thesis Cover Field Value",
    }
    # A newly resolved title style may differ from the compiler's previous
    # default. Recognize those exact generated styles only inside the same
    # institution block with a terminal break. Never expand to all aliases.
    owned_styles = set(styles.values()) | {
        name for role in _LINEAR_COVER_ROLES if (name := generated_style(role))
    }
    counts["removed_generated_paragraphs"] = _remove_generated_cover_block(
        doc, owned_styles, cover.get("institution", ""), retired=retired_targets,
        styles=styles, fields=contract["fields"],
    )
    for name in styles.values(): ensure_paragraph_style(doc, name)
    anchor, synthetic_anchor = _document_start_anchor(doc)
    institution = _insert_paragraph_before(anchor, cover["institution"], styles["institution"])
    institution.alignment = WD_ALIGN_PARAGRAPH.CENTER
    last_cover_paragraph = institution
    for field in contract["fields"]:
        value = field["value"]; placeholder = field["value_kind"] == "placeholder"
        text = _cover_field_text(field, value)
        if text is None: continue
        style = styles["value"]
        if field["id"] == "title_zh": style = styles["title_zh"]
        elif field["id"] == "title_en": style = styles["title_en"]
        paragraph = _insert_paragraph_before(anchor, "", style)
        _format_generated_cover_field(paragraph, field, text, role_specs or {}, generated_targets)
        last_cover_paragraph = paragraph
        counts["fields_written"] += 1
        if placeholder:
            counts["placeholder_fields_written"] += 1
            counts["metadata_pending_fields"].append(field["id"])
        elif value:
            counts["trusted_fields_written"] += 1
        else:
            counts["label_only_fields_written"] += 1
    # A generated cover is an independent front-matter page even when the
    # input is only a chapter/body fragment and contains no abstract at all.
    last_cover_paragraph.add_run().add_break(WD_BREAK.PAGE)
    if synthetic_anchor:
        anchor._element.getparent().remove(anchor._element)
    counts["placement"] = "document_start"
    counts["page_break_written"] = 1
    administration = contract.get("non_public_administration")
    if isinstance(administration, dict):
        counts["non_public_administration_status"] = administration.get("status")
        counts["non_public_administration_policy_decision"] = {
            "publication_default_policy": administration.get("publication_default_policy"),
            "approval_status": administration.get("approval_status"),
            "approval_status_origin": administration.get("approval_status_origin"),
            "approval_status_verified": administration.get("approval_status_verified"),
            "declared_security_level": administration.get("security_level"),
            "effective_security_level": administration.get("effective_security_level"),
            "derivation": administration.get("security_level_derivation"),
        }
        counts["non_public_administration_pending_fields"] = [
            item.get("id") for item in administration.get("fields", [])
            if isinstance(item, dict) and item.get("value_kind") != "trusted"
        ]
        # Public theses deliberately keep this region blank.  Non-public
        # administration is not drawn into a generic linear cover: without a
        # verified official region, writing it here would recreate the
        # original R00138 semantic/layout error.
    return counts


def _declaration_anchor(doc: Document, before_role: str) -> tuple[Paragraph | None, bool]:
    """Resolve the current run's declaration insertion anchor by semantic role."""
    if before_role == "document_start":
        return _document_start_anchor(doc)
    detector = structural_detector(before_role)
    if detector:
        return next((p for p in doc.paragraphs if matches_structural_detector(p, detector)), None), False
    aliases = set(style_aliases(before_role))
    return next((p for p in doc.paragraphs if p.style.name in aliases), None), False


def _declaration_styles() -> dict[str, str]:
    roles = {
        "heading": "declaration_heading",
        "body": "declaration_body",
        "author": "signature_line_author",
        "supervisor": "signature_line_supervisor",
        "date": "signature_date_line",
    }
    return {
        key: generated_style(role) or f"Thesis {role.replace('_', ' ').title()}"
        for key, role in roles.items()
    }


def _resource_body_parts(resource: dict[str, Any]) -> list[str]:
    parts = resource.get("body_parts")
    if isinstance(parts, list):
        return [part for part in parts if isinstance(part, str) and part.strip()]
    body = resource.get("body")
    return [body] if isinstance(body, str) and body.strip() else []


def apply_declarations(doc: Document, declarations: dict[str, Any],
                       resources: dict[str, dict[str, Any]] | None = None) -> dict[str, int]:
    counts = {"removed_generated_paragraphs": 0, "items_written": 0, "placeholders_written": 0}
    if not declarations: return counts
    anchor, synthetic_anchor = _declaration_anchor(doc, str(declarations.get("before_role", "document_start")))
    if anchor is None: return counts
    styles = _declaration_styles()
    generated_styles = set(styles.values())
    counts["removed_generated_paragraphs"] = _remove_generated_paragraphs(doc, generated_styles)
    for name in generated_styles: ensure_paragraph_style(doc, name)
    resources = resources or {}
    for item in declarations.get("items", []):
        resource_id = item.get("resource_id")
        resource = resources.get(resource_id) if isinstance(resource_id, str) else None
        if not isinstance(resource, dict):
            raise ValueError(f"declaration resource {resource_id!r} is not registered in this run")
        if ("source_signature_lines" in item
                and item["source_signature_lines"] != (resource.get("source_signature_lines") or [])):
            raise ValueError("declaration signature lines differ from bound resource")
        body_parts = _resource_body_parts(resource)
        if not body_parts:
            raise ValueError(f"declaration resource {resource_id!r} has no fixed body text")
        heading = _insert_paragraph_before(anchor, resource["heading"], styles["heading"])
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for body in body_parts:
            _insert_paragraph_before(anchor, body, styles["body"])
        counts["items_written"] += 1
        source_lines = resource.get("source_signature_lines") or []
        if source_lines:
            for line in source_lines:
                _insert_paragraph_before(anchor, line["text"], styles["author"])
                counts["placeholders_written"] += 1
        for placeholder in item.get("signature_placeholders", []):
            if source_lines and re.sub(r"\s+", "", placeholder["label"]) in re.sub(
                    r"\s+", "", "".join(line["text"] for line in source_lines)):
                continue
            role = placeholder["role"]
            style = styles[role]
            _insert_paragraph_before(anchor, f"{placeholder['label']}：________________", style)
            counts["placeholders_written"] += 1
    if synthetic_anchor:
        anchor._element.getparent().remove(anchor._element)
    return counts


def audit_cover(doc: Document, cover: dict[str, Any], profile: dict[str, Any],
                mappings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if not cover: return []
    findings: list[dict[str, Any]] = []
    metadata, _trusted = _trusted_cover_metadata(profile); mappings = mappings or {}
    paragraphs = doc.paragraphs
    nonempty = [(i, p) for i, p in enumerate(paragraphs) if p.text.strip()]
    first_content_index = nonempty[0][0] if nonempty else None
    if cover.get("layout_id") == "official_template_regions":
        # The style applier cannot verify protected-package fidelity; the
        # assembly executor must supply fixed-region hash evidence.
        findings.append({"role": "cover", "property": "assembly_evidence",
                         "template_value": "not supplied to style applier",
                         "required_value": "verified official-template fixed-region hashes"})
        return findings
    cover_block = _generated_cover_block(doc, cover.get("institution", ""))
    institution_matches = [p for p in cover_block
                           if p.text.strip() == cover.get("institution", "").strip()]
    if len(institution_matches) != 1:
        findings.append({"role": "cover", "property": "institution", "template_value": len(institution_matches),
                         "required_value": "exactly one institution at document start"})
    elif (institution_matches[0]._p.getroottree().getpath(institution_matches[0]._p)
          != nonempty[0][1]._p.getroottree().getpath(nonempty[0][1]._p)):
        findings.append({"role": "cover", "property": "placement", "template_value": "not_first_content",
                         "required_value": "first content-bearing paragraph in the document"})
    generated_cover_styles = {
        "Thesis Cover Institution",
        mappings.get("thesis_title_zh", {}).get("style_name") or generated_style("thesis_title_zh") or "Thesis Cover Title ZH",
        mappings.get("thesis_title_en", {}).get("style_name") or generated_style("thesis_title_en") or "Thesis Cover Title EN",
        generated_style("cover_field_value") or "Thesis Cover Field Value",
    }
    generated_cover = [p for p in cover_block if p.style.name in generated_cover_styles]
    if not generated_cover or not _paragraph_has_page_break(generated_cover[-1]):
        findings.append({"role": "cover", "property": "page_break", "template_value": False,
                         "required_value": "explicit page break after generated cover"})
    def check_field(field: dict[str, Any], *, label_only: bool = False) -> None:
        value, placeholder = (("", False) if label_only
                              else _cover_field_value(cover, metadata, field))
        expected = _cover_field_text(field, value)
        if expected is None:
            return
        expected_style = {"title_zh": mappings.get("thesis_title_zh", {}).get("style_name") or generated_style("thesis_title_zh") or "Thesis Cover Title ZH",
                          "title_en": mappings.get("thesis_title_en", {}).get("style_name") or generated_style("thesis_title_en") or "Thesis Cover Title EN"}.get(
            field["id"], generated_style("cover_field_value") or "Thesis Cover Field Value")
        matches = [p for p in cover_block if p.text.strip() == expected and p.style.name == expected_style]
        if len(matches) != 1:
            requirement = ("exactly one source label on the generated cover" if not value else
                           "exactly one neutral placeholder on the generated cover" if placeholder else
                           "exactly one trusted metadata value on the generated cover")
            findings.append({"role": "cover", "property": f"fields.{field['id']}", "template_value": len(matches), "required_value": requirement})

    for field in cover.get("fields", []):
        if isinstance(field, dict):
            check_field(field)

    label_fields = [field for field in cover.get("non_public_administration", {}).get("fields", [])
                    if isinstance(field, dict) and field.get("label_display_policy") == "always"]
    shared_embargo_label_ids = _shared_embargo_range_label_ids(label_fields)
    label_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for field in label_fields:
        expected = _cover_field_text(field, "")
        if expected is None:
            continue
        expected_style = generated_style("cover_field_value") or "Thesis Cover Field Value"
        label_groups.setdefault((expected, expected_style), []).append(field)
    for (expected, expected_style), fields_for_label in label_groups.items():
        ids = [str(field.get("id") or "") for field in fields_for_label]
        shared_ids_in_group = set(ids) & set(shared_embargo_label_ids)
        expected_count = len(fields_for_label) - max(0, len(shared_ids_in_group) - 1)
        matches = [p for p in cover_block if p.text.strip() == expected and p.style.name == expected_style]
        if len(matches) != expected_count:
            if shared_embargo_label_ids and shared_ids_in_group == set(shared_embargo_label_ids):
                property_name = "fields.embargo_start/embargo_until"
                requirement = "exactly one shared source label for the ordered embargo date range"
            elif len(ids) == 1:
                property_name = f"fields.{ids[0]}"
                requirement = "exactly one source label on the generated cover"
            else:
                property_name = "fields.shared_label." + "/".join(ids)
                requirement = f"exactly {expected_count} source label instances on the generated cover"
            findings.append({"role": "cover", "property": property_name,
                             "template_value": len(matches), "required_value": requirement})
    administration = compile_cover_contract(cover, profile).get("non_public_administration")
    if isinstance(administration, dict):
        if administration.get("status") == "blank_public":
            # A public thesis must not receive approval placeholders or
            # ordinary-cover substitutions.  The generated cover compiler
            # never writes this region; its explicit status is the evidence.
            pass
        else:
            findings.append({
                "role": "cover",
                "property": "non_public_administration",
                "template_value": administration.get("status"),
                "required_value": "verified_official_region_and_external_approval",
                "failure_type": "external_or_official_region_required",
            })
    return findings


def audit_declarations(doc: Document, declarations: dict[str, Any],
                       resources: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    if not declarations: return []
    findings: list[dict[str, Any]] = []
    resources = resources or {}; paragraphs = doc.paragraphs
    before_role = str(declarations.get("before_role", "document_start"))
    anchor, _synthetic = _declaration_anchor(doc, before_role)
    if anchor is None:
        return [{"role": "declarations", "property": "before_role", "template_value": False,
                 "required_value": before_role}]
    # ``Document.paragraphs`` creates wrapper objects on each access.  The
    # anchor returned by ``_declaration_anchor`` may therefore represent the
    # same XML node as an item in this list without being the same Python
    # object; ``list.index(anchor)`` is not a stable document-order lookup.
    anchor_element = anchor._p
    boundary = next(
        (index for index, paragraph in enumerate(paragraphs)
         if paragraph._p is anchor_element),
        len(paragraphs),
    )
    for item in declarations.get("items", []):
        resource_id = item.get("resource_id")
        resource = resources.get(resource_id) if isinstance(resource_id, str) else None
        if not isinstance(resource, dict):
            findings.append({"role": "declarations", "property": f"{item.get('id', 'unknown')}.resource_id",
                             "template_value": resource_id, "required_value": "registered current-run resource"})
            continue
        body_parts = _resource_body_parts(resource)
        if item.get("version") != resource.get("version") or item.get("sha256") != resource.get("sha256"):
            findings.append({"role": "declarations", "property": f"{item['id']}.resource_version",
                             "template_value": [resource.get('version'), resource.get('sha256')],
                             "required_value": [item.get('version'), item.get('sha256')]})
        matches: list[tuple[int, list[int]]] = []
        for heading_index, paragraph in enumerate(paragraphs[:boundary]):
            if paragraph.text.strip() != str(resource.get("heading", "")).strip():
                continue
            body_indices: list[int] = []
            cursor = heading_index + 1
            for body in body_parts:
                found = next((index for index in range(cursor, boundary)
                              if fixed_text_sha256(paragraphs[index].text) == fixed_text_sha256(body)), None)
                if found is None:
                    body_indices = []
                    break
                body_indices.append(found)
                cursor = found + 1
            if body_indices:
                for line in resource.get("source_signature_lines") or []:
                    if cursor >= boundary or paragraphs[cursor].text != line["text"]:
                        body_indices = []
                        break
                    body_indices.append(cursor)
                    cursor += 1
            if body_indices:
                matches.append((heading_index, body_indices))
        if len(matches) != 1:
            findings.append({"role": "declarations", "property": f"{item['id']}.fixed_text",
                             "template_value": len(matches),
                             "required_value": "exactly one heading followed by all source body paragraphs"})
        elif matches[0][1][-1] >= boundary:
            findings.append({"role": "declarations", "property": f"{item['id']}.order",
                             "template_value": [matches[0][0], *matches[0][1], boundary],
                             "required_value": "fixed text must precede the declared anchor role"})
    before_texts = [p.text.strip() for p in paragraphs[:boundary]]
    expected_placeholders = []
    for item in declarations.get("items", []):
        resource = resources.get(item.get("resource_id"), {})
        lines = resource.get("source_signature_lines") or []
        expected_placeholders.extend(line["text"].strip() for line in lines)
        compact = re.sub(r"\s+", "", "".join(line["text"] for line in lines))
        expected_placeholders.extend(f"{p['label']}：________________"
            for p in item.get("signature_placeholders", [])
            if not lines or re.sub(r"\s+", "", p["label"]) not in compact)
    for text in sorted(set(expected_placeholders)):
        expected_count = expected_placeholders.count(text)
        actual_count = before_texts.count(text)
        if actual_count != expected_count:
            findings.append({"role": "declarations", "property": "signature_placeholders",
                             "template_value": {"text": text, "count": actual_count},
                             "required_value": {"attestation_scope": "placeholder_presence_only", "text": text,
                                                "count": expected_count}})
    return findings


def resolve_style(doc: Document, role: str, explicit: dict[str, str], claimed: dict[str, str]) -> tuple[str, bool]:
    names = style_names(doc)
    requested = explicit.get(role)
    if requested and requested in names and requested not in claimed: return requested, False
    existing = find_existing_style(role, names - set(claimed))
    if existing: return existing, False
    name = requested or f"Thesis {role.replace('_', ' ').title()}"
    if name in names and name in claimed:
        name = f"Thesis {role.replace('_', ' ').title()}"
    if name not in names:
        created = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        base_name = requested if requested in names else next((n for n in ROLE_STYLES.get(role, []) if n in names), None)
        if base_name:
            created.base_style = doc.styles[base_name]
    return name, True


def structural_source_style(doc: Document, role: str) -> str | None:
    """Infer a source style when Word structure is stronger than its name."""
    if role == "table_text":
        paragraphs = all_table_paragraphs(doc)
    elif role == "equation":
        paragraphs = all_body_paragraphs(doc)
    else:
        return None
    return dominant_structural_style(paragraphs, structural_detector(role))


def _new_role_style(doc: Document, role: str, source_name: str | None = None) -> str:
    """Create or reuse a neutral role style without mutating a shared style."""
    name = generated_style(role) or f"Thesis {role.replace('_', ' ').title()}"
    if name not in style_names(doc):
        created = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        if source_name and source_name in style_names(doc):
            created.base_style = doc.styles[source_name]
    return name


def _style_inherits(style, source_name: str) -> bool:
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        if style.name == source_name:
            return True
        style = style.base_style
    return False


def _mark_role_style(style, role: str) -> None:
    # Standard OOXML alias records the semantic intent of generated scoped
    # styles for later applications without relying on a name prefix.
    alias = "Body Text" if role == "body_text" else next(iter(style_aliases(role)), None)
    if alias:
        node = style.element.find(qn("w:aliases"))
        if node is None:
            node = OxmlElement("w:aliases")
            style.element.insert(1 if style.element.find(qn("w:name")) is not None else 0, node)
        values = [v.strip() for v in (node.get(qn("w:val")) or "").split(",") if v.strip()]
        if alias not in values:
            values.append(alias)
        node.set(qn("w:val"), ",".join(values))


def _style_consumer_inventory(doc: Document) -> list[Paragraph]:
    """Conservatively inspect every existing Word XML part for shared styles.

    This broad safety inventory is NOT a role selector. SDTs, nested text boxes,
    notes and unknown stories remain protected unless the narrow source binder
    separately proves their role. Accessing existing package parts creates no
    story parts and does not rewrite generic XML parts.
    """
    from docx.oxml import parse_xml
    result, seen = [], set()
    for part in doc.part.package.parts:
        if not str(part.partname).startswith('/word/'):
            continue
        root = getattr(part, '_element', None)
        if root is None:
            if not str(part.partname).endswith('.xml'):
                continue
            try:
                root = parse_xml(part.blob)
            except Exception as exc:
                raise ValueError(f"shared-style consumer inventory unreadable: {part.partname}") from exc
        for node in root.iter(qn('w:p')):
            if node not in seen:
                seen.add(node)
                # Only .style is consumed here; resolve it against document
                # styles even for generic footnote/endnote OPC parts.
                result.append(Paragraph(node, doc._body))
    return result


def _style_consumer_bound(source_bindings, role: str, paragraph: Paragraph) -> bool:
    # Story-specific roles are applied by their existing dedicated executors,
    # not the narrow main-document binder. Never treat body text styled Header
    # or Footer as belonging to those stories.
    if role in {'header', 'footer'}:
        wanted = qn('w:hdr' if role == 'header' else 'w:ftr')
        return any(node.tag == wanted for node in paragraph._p.iterancestors())
    return source_bindings.bound(role, paragraph)


def _isolated_role_style(doc: Document, role: str, source_name: str,
                         claimed: dict[str, str], source_bindings) -> str:
    """Keep protected consumers of a shared style byte-for-byte unchanged."""
    base = ("Thesis Body Text" if role == "body_text" else
            generated_style(role) or f"Thesis {role.replace('_', ' ').title()}")
    if (base == source_name or any(st.style_id == base.replace(" ", "")
            and st.name != base for st in doc.styles)):
        base += " Scoped"
    name, suffix = base, 2
    while (name in style_names(doc) or any(st.style_id == name.replace(" ", "") for st in doc.styles)):
        if name not in style_names(doc):
            name = f"{base} {suffix}"
            suffix += 1
            continue
        # An existing unconsumed role style can be reused without changing
        # protected paragraphs, including a later idempotent application.
        consumers = [p for p in _style_consumer_inventory(doc) if _style_inherits(p.style, name)]
        if name not in claimed and all(_style_consumer_bound(source_bindings, role, p) for p in consumers):
            _mark_role_style(doc.styles[name], role)
            return name
        name = f"{base} {suffix}"
        suffix += 1
    style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = doc.styles[source_name]
    _mark_role_style(style, role)
    return name


def inherited_style_value(style, getter):
    """Resolve a style property through its Word base-style chain."""
    seen = set()
    current = style
    while current is not None and current.style_id not in seen:
        if current.type != style.type:
            return None
        seen.add(current.style_id)
        value = getter(current)
        if value is not None:
            return value
        current = current.base_style
    return None


def _theme_latin_typeface(doc: Document | None, theme_reference: str) -> str | None:
    """Resolve Word's ascii/hAnsi theme token against the package theme part."""
    if doc is None or not isinstance(theme_reference, str):
        return None
    if theme_reference.startswith("major"):
        scheme = "majorFont"
    elif theme_reference.startswith("minor"):
        scheme = "minorFont"
    else:
        return None
    # python-docx and OOXML Transitional packages use the package relationship
    # URI below. Match the relationship suffix so other supported OOXML
    # namespaces are accepted without relying on a non-standard URI.
    for relationship in doc.part.rels.values():
        if not relationship.reltype.endswith("/theme"):
            continue
        try:
            root = parse_xml(relationship.target_part.blob)
            node = root.find(
                ".//{http://schemas.openxmlformats.org/drawingml/2006/main}"
                + scheme
                + "/{http://schemas.openxmlformats.org/drawingml/2006/main}latin"
            )
        except (AttributeError, KeyError, TypeError):
            return None
        return node.get("typeface") if node is not None else None
    return None


def _rfonts_latin_slot(rfonts, slot: str, doc: Document | None) -> tuple[bool, str | None]:
    if rfonts is None:
        return False, None
    direct_key = qn("w:" + slot)
    theme_key = qn("w:" + slot + "Theme")
    if theme_key in rfonts.attrib:
        return True, _theme_latin_typeface(doc, rfonts.get(theme_key))
    if direct_key in rfonts.attrib:
        return True, rfonts.get(direct_key)
    return False, None


def effective_style_latin_font(style, doc: Document | None) -> str | None:
    """Resolve ascii and hAnsi through style inheritance, docDefaults and theme.

    A role style with no rFonts is not fontless: Word falls back to document
    defaults and often a theme. Return a single Latin font only when both
    script slots resolve to the same concrete typeface.
    """
    resolved: list[str | None] = []
    for slot in ("ascii", "hAnsi"):
        seen: set[str] = set()
        current = style
        found = False
        while current is not None and current.style_id not in seen:
            seen.add(current.style_id)
            rpr = current.element.rPr
            rfonts = rpr.rFonts if rpr is not None else None
            declared, value = _rfonts_latin_slot(rfonts, slot, doc)
            if declared:
                resolved.append(value)
                found = True
                break
            current = current.base_style
        if found:
            continue
        defaults = None
        if doc is not None:
            style_root = doc.styles.element
            doc_defaults = style_root.find(qn("w:docDefaults"))
            default_rpr = doc_defaults.find(qn("w:rPrDefault")) if doc_defaults is not None else None
            default_rpr = default_rpr.find(qn("w:rPr")) if default_rpr is not None else None
            defaults = default_rpr.rFonts if default_rpr is not None else None
        declared, value = _rfonts_latin_slot(defaults, slot, doc)
        resolved.append(value if declared else None)
    if len(resolved) == 2 and resolved[0] and resolved[0] == resolved[1]:
        return resolved[0]
    return None


def style_snapshot(style, doc: Document | None = None) -> dict[str, Any]:
    reverse_align = {value: key for key, value in ALIGN.items()}
    def cjk(item):
        rpr = item.element.rPr
        fonts = rpr.rFonts if rpr is not None else None
        return fonts.get(qn("w:eastAsia")) if fonts is not None else None
    size = inherited_style_value(style, lambda item: item.font.size)
    color_source = inherited_style_value(style, lambda item: item.element.rPr
        if item.element.rPr is not None and item.element.rPr.find(qn("w:color")) is not None else None)
    color = first_fixed_rgb([color_source])
    alignment = inherited_style_value(style, lambda item: item.paragraph_format.alignment)
    outline_level = inherited_style_value(
        style,
        lambda item: (
            int(item.element.pPr.outlineLvl.get(qn("w:val"))) + 1
            if item.element.pPr is not None and item.element.pPr.outlineLvl is not None
            else None
        ),
    )
    line_spacing = declared_line_spacing(style, doc)
    points = lambda value: round(value.pt, 3) if value is not None else None
    return {
        # A theme font is a conditional fallback for Latin glyphs, not a
        # direct style property that can be compared against every role when
        # its text contains no Latin characters. Concrete serialized Latin
        # runs are resolved separately by _serialized_run_latin_font().
        "font": {"latin": inherited_style_value(style, lambda item: item.font.name),
                 "cjk": inherited_style_value(style, cjk),
                 "size_pt": round(size.pt, 3) if size else None,
                 "bold": inherited_style_value(style, lambda item: item.font.bold),
                 "italic": inherited_style_value(style, lambda item: item.font.italic),
                 **({"color": color} if color is not None else {})},
        "paragraph": {"alignment": reverse_align.get(alignment),
                      "first_line_indent_pt": points(inherited_style_value(style, lambda item: item.paragraph_format.first_line_indent)),
                      "left_indent_pt": points(inherited_style_value(style, lambda item: item.paragraph_format.left_indent)),
                      "right_indent_pt": points(inherited_style_value(style, lambda item: item.paragraph_format.right_indent)),
                      "space_before_pt": points(inherited_style_value(style, lambda item: item.paragraph_format.space_before)) or 0,
                      "space_after_pt": points(inherited_style_value(style, lambda item: item.paragraph_format.space_after)) or 0,
                      **{"space_" + side + "_lines": inherited_style_value(style, lambda item, side=side:
                          float(item.element.pPr.spacing.get(qn("w:" + side + "Lines"))) / 100
                          if item.element.pPr is not None and item.element.pPr.spacing is not None
                          and item.element.pPr.spacing.get(qn("w:" + side + "Lines")) is not None else None)
                         for side in ("before", "after")},
                      "line_spacing": line_spacing,
                      "outline_level": outline_level,
                      "page_break_before": inherited_style_value(style, lambda item: item.paragraph_format.page_break_before),
                      "keep_with_next": inherited_style_value(style, lambda item: item.paragraph_format.keep_with_next)},
    }


def merge_role_style_defaults(defaults: dict[str, Any], requirement: dict[str, Any]) -> dict[str, Any]:
    """Overlay written role requirements on complete official style defaults."""
    result = {
        key: ({nested_key: copy.deepcopy(nested_value)
               for nested_key, nested_value in value.items() if nested_value is not None}
              if isinstance(value, dict) else copy.deepcopy(value))
        for key, value in defaults.items() if value is not None
    }
    for key, value in requirement.items():
        # JSON null means the written source did not specify this property; it
        # must not erase an observable official-template fallback.
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_role_style_defaults(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    # Relative paragraph measurements and their concrete point equivalents are
    # alternate representations of the same property.  A written requirement
    # must replace, rather than coexist with, an official-template fallback;
    # otherwise set_paragraph() gives the stale point value precedence while
    # validation expects the character/line-derived value.
    paragraph = result.get("paragraph")
    required_paragraph = requirement.get("paragraph")
    if isinstance(paragraph, dict) and isinstance(required_paragraph, dict):
        aliases = (
            ("first_line_indent_chars", "first_line_indent_pt"),
            ("space_before_lines", "space_before_pt"),
            ("space_after_lines", "space_after_pt"),
        )
        for relative, absolute in aliases:
            if required_paragraph.get(relative) is not None:
                paragraph.pop(absolute, None)
            elif required_paragraph.get(absolute) is not None:
                paragraph.pop(relative, None)
    return result


def official_role_defaults(docx: Path, mappings: dict[str, str]) -> dict[str, dict[str, Any]]:
    doc = Document(docx)
    names = style_names(doc)
    return {role: style_snapshot(doc.styles[name], doc) for role, name in mappings.items() if name in names}


def _property_only_role_spec(role_spec: dict[str, Any]) -> bool:
    """Formatting leaves do not authorize replacing a paragraph's source style."""
    return bool(role_spec) and set(role_spec) <= {"font", "paragraph"}


def _color_only_role_spec(role_spec: dict[str, Any]) -> bool:
    return set(role_spec) == {"font"} and set(role_spec["font"]) == {"color"}


def _without_run_color(role_spec: dict[str, Any]) -> dict[str, Any]:
    if "color" not in role_spec.get("font", {}):
        return role_spec
    return {**role_spec, "font": {key: value for key, value in role_spec["font"].items() if key != "color"}}


def _header_execution_projection(spec: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], set[str]]:
    """Withhold a header source unit whose content duty is still unresolved.

    Shared evidence is not proof that an accepted fragment is independently
    executable. Preserve the full affected requirement, including its font
    leaves, as unverified. Only separate, nonconflicting requirement evidence
    can retain leaves in the execution projection; the input spec stays intact.
    """
    unresolved = {"unresolved", "unsupported_backend"}
    records = [record for record in spec.get("clause_compliance", [])
               if record.get("scope") == "docx" and (
                   record.get("status") in unresolved or any(
                       item.get("status") in unresolved for item in record.get("obligations", [])))]
    header_requirements = [req for req in spec.get("requirements", []) if req.get("role") == "header"]

    def linked(req, record):
        return bool(set(req.get("evidence_ids", [])) & set(record.get("evidence_ids", []))
                    or record.get("clause_id") in req.get("clause_ids", [])
                    or req.get("id") in record.get("requirement_ids", []))

    affected = [record for record in records if any(
        linked(req, record) and (req.get("properties", {}).get("text") is not None
                                or req.get("properties", {}).get("header_content"))
        for req in header_requirements)]
    blocked = [req for req in header_requirements if any(linked(req, record) for record in affected)]
    if not blocked:
        return spec, [], set()
    # Projection must not hide an invalid persisted scope rule or otherwise
    # bypass the existing source/scope compiler's fail-closed checks.
    _, original_scope_findings = compile_header_scope_rules(spec)
    if any(item.get("severity") == "error" for item in original_scope_findings):
        return spec, [], set()
    blocked_ids = {req["id"] for req in blocked}
    independent = [req for req in header_requirements if req["id"] not in blocked_ids]
    header = {}
    for path, value in flatten(spec.get("roles", {}).get("header", {})).items():
        if any(path in flatten(req["properties"]) and flatten(req["properties"])[path] == value
               for req in independent):
            _receipt_put(header, path, copy.deepcopy(value))
    projection = copy.deepcopy(spec)
    projection["roles"]["header"] = header
    projection["requirements"] = [req for req in projection["requirements"] if req.get("id") not in blocked_ids]
    if "header_scope_rules" in projection:
        projection.pop("header_scope_rules")
        projection["header_scope_rules"], _ = compile_header_scope_rules(projection)
    deferrals = [{
        "code": "header_content_source_unresolved_preserved", "role": "header", "stage": "role_format",
        "severity": "warning", "blocking": False,
        "message": "Header source content is unresolved; the entire same-source requirement was deferred without partial execution.",
        "requirement_ids": [req["id"]],
        "clause_ids": sorted({record["clause_id"] for record in affected if linked(req, record)}),
        "evidence_ids": list(req.get("evidence_ids", [])),
        "deferred_properties": copy.deepcopy(req["properties"]),
    } for req in blocked]
    return projection, deferrals, blocked_ids


def set_font(style, spec: dict[str, Any]) -> None:
    font = style.font
    if spec.get("size_pt") is not None: font.size = Pt(float(spec["size_pt"]))
    if spec.get("bold") is not None: font.bold = bool(spec["bold"])
    if spec.get("italic") is not None: font.italic = bool(spec["italic"])
    rpr = style.element.get_or_add_rPr()
    if spec.get("color") is not None:
        set_fixed_rgb(rpr, spec["color"])
    if spec.get("cjk") or spec.get("latin"):
        fonts = rpr.get_or_add_rFonts()
        set_explicit_faces(fonts, cjk=spec.get("cjk"), latin=spec.get("latin"))


def set_paragraph(style, spec: dict[str, Any]) -> None:
    p = style.paragraph_format
    if spec.get("alignment") in ALIGN: p.alignment = ALIGN[spec["alignment"]]
    if spec.get("left_indent_pt") is not None: p.left_indent = Pt(float(spec["left_indent_pt"]))
    if spec.get("right_indent_pt") is not None: p.right_indent = Pt(float(spec["right_indent_pt"]))
    # The first-line setter removes/reinserts attributes. Use the same order
    # on the first pass and on subsequent passes for byte-stable OOXML.
    if spec.get("first_line_indent_pt") is not None: p.first_line_indent = Pt(float(spec["first_line_indent_pt"]))
    elif spec.get("first_line_indent_chars") is not None:
        size = style.font.size.pt if style.font.size else 12
        p.first_line_indent = Pt(float(spec["first_line_indent_chars"]) * size)
    if spec.get("space_before_pt") is not None: p.space_before = Pt(float(spec["space_before_pt"]))
    if spec.get("space_after_pt") is not None: p.space_after = Pt(float(spec["space_after_pt"]))
    line_pt = float(spec.get("spacing_line_height_pt") or (style.font.size.pt if style.font.size else 12))
    for side in ("before", "after"):
        lines = spec.get("space_" + side + "_lines")
        if lines is not None:
            # Word's line-unit and automatic spacing override its point value,
            # including inherited attributes. Write the authorized unit itself.
            setattr(p, "space_" + side, Pt(float(lines) * line_pt))
            spacing = style.element.get_or_add_pPr().get_or_add_spacing()
            spacing.set(qn("w:" + side + "Lines"), str(round(float(lines) * 100)))
            spacing.set(qn("w:" + side + "Autospacing"), "0")
    ls = spec.get("line_spacing")
    if isinstance(ls, dict):
        typ, value = ls.get("type"), float(ls.get("value", 1))
        if typ in {"exact", "at_least"}: p.line_spacing = Pt(value)
        else: p.line_spacing = value
        if typ in LINE: p.line_spacing_rule = LINE[typ]
    if spec.get("outline_level") is not None:
        ppr = style.element.get_or_add_pPr()
        outline = ppr.find(qn("w:outlineLvl"))
        if outline is None:
            outline = OxmlElement("w:outlineLvl")
            ppr.append(outline)
        outline.set(qn("w:val"), str(int(spec["outline_level"]) - 1))
    if spec.get("page_break_before") is not None: p.page_break_before = bool(spec["page_break_before"])
    if spec.get("keep_with_next") is not None: p.keep_with_next = bool(spec["keep_with_next"])


def normalized_expected(style, role_spec: dict[str, Any]) -> dict[str, Any]:
    """Normalize character indents while retaining Word's native spacing units."""
    expected = {k: dict(v) if isinstance(v, dict) else v for k, v in role_spec.items() if k in {"font", "paragraph"}}
    para = dict(expected.get("paragraph", {})); expected["paragraph"] = para
    size = float(expected.get("font", {}).get("size_pt") or (style.font.size.pt if style.font.size else 12))
    para.pop("spacing_line_height_pt", None)
    if "first_line_indent_chars" in para:
        para["first_line_indent_pt"] = float(para.pop("first_line_indent_chars")) * size
    for side in ("before", "after"):
        if "space_" + side + "_lines" in para:
            # Native line spacing is not a point measurement; audit its real unit.
            para.pop("space_" + side + "_pt", None)
    return expected


def diff_expected(actual: dict[str, Any], expected: dict[str, Any], prefix="") -> list[dict[str, Any]]:
    out = []
    for key, val in expected.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(val, dict): out.extend(diff_expected(actual.get(key, {}) if isinstance(actual.get(key), dict) else {}, val, path))
        else:
            old = actual.get(key)
            if prefix == "paragraph.line_spacing" and key == "type" and same_named_multiple(actual, expected):
                continue
            if prefix == "paragraph.line_spacing" and key == "value":
                equal = spacing_value_matches(old, val)
            else:
                equal = old == val or (isinstance(old, (int, float)) and isinstance(val, (int, float))
                                        and abs(old-val) < .02)
            if not equal:
                out.append({"property": path, "template_value": old, "required_value": val})
    return out


def _paragraph_runs_including_nested(paragraph: Paragraph) -> list[Run]:
    """Return direct and hyperlink/field-contained runs in document order."""
    return [Run(node, paragraph) for node in paragraph._p.iter(qn("w:r"))]


def _keyword_font_span(paragraph: Paragraph, role: str) -> list[int] | None:
    """Bind only a plain, explicitly labelled keyword value; never guess a label."""
    allowed = {qn("w:" + tag) for tag in ("pPr", "r", "rPr", "t", "hyperlink",
        "bookmarkStart", "bookmarkEnd", "proofErr")}
    # Formatting children inside properties are not paragraph content.
    content = [node for node in paragraph._p.iterdescendants()
               if not any(parent.tag in {qn("w:pPr"), qn("w:rPr")}
                          for parent in node.iterancestors())]
    if any(node.tag not in allowed for node in content):
        return None
    text = "".join(run.text for run in _paragraph_runs_including_nested(paragraph))
    label = r"关\s*键\s*词" if role == "keywords_zh" else r"key\s*words?"
    match = re.match(r"^\s*" + label + r"\s*[:：]\s*", text, re.I)
    if not match or not text[match.end():].strip():
        return None
    visible = collect_visible_instance_format(paragraph.part.document, {"keyword": [paragraph]})
    observation = visible["instance_evidence"]["keyword"][0]
    if observation.get("reason") or observation["text"] != text:
        return None
    return [match.end(), len(text)]


def _apply_keyword_font(paragraph: Paragraph, role: str, font_spec: dict[str, Any]) -> None:
    span = _keyword_font_span(paragraph, role)
    if span is None or not font_spec:
        return
    offset = 0
    for run in _paragraph_runs_including_nested(paragraph):
        text = run.text
        end = offset + len(text)
        if offset < span[0] < end:
            # The binder permits only plain text runs here. Clone their full
            # rPr and retain the original label fragment in its original parent.
            value = copy.deepcopy(run._r)
            run._r.addnext(value)
            tail = Run(value, paragraph)
            run.text = text[:span[0] - offset]
            tail.text = text[span[0] - offset:]
            _apply_editable_run_font(tail, font_spec)
        elif offset >= span[0] and text:
            _apply_editable_run_font(run, font_spec)
        offset = end


def apply_direct_format(paragraph, role_spec: dict[str, Any], *, role: str | None = None) -> None:
    """Eliminate direct-formatting overrides on paragraphs governed by a role."""
    font_spec = role_spec.get("font", {})
    # ``Paragraph.runs`` omits runs nested under ``w:hyperlink`` and several
    # field containers.  Styling only that property leaves visible text
    # instances with stale direct formatting even though the shared style
    # audit passes.  Walk the underlying XML and wrap each run instead.
    if role in {"keywords_zh", "keywords_en"}:
        _apply_keyword_font(paragraph, role, font_spec)
    else:
        for run in _paragraph_runs_including_nested(paragraph):
            _apply_editable_run_font(run, font_spec)
    # Direct paragraph properties are set to the same values as the style.
    pseudo = type("ParagraphStyleProxy", (), {"paragraph_format": paragraph.paragraph_format,
                                               "font": paragraph.style.font,
                                               "element": paragraph._p})()
    set_paragraph(pseudo, role_spec.get("paragraph", {}))



def heading_paragraph_sha256(paragraph: Paragraph) -> str:
    from lxml import etree
    return hashlib.sha256(etree.tostring(paragraph._p, method="c14n")).hexdigest()


def apply_heading_keep_with_next(
    doc: Document, bindings: list[dict[str, Any]], *, enabled: bool,
) -> list[dict[str, Any]]:
    """Apply only explicitly source-bound heading pagination, never infer titles.

    The caller supplies bindings from its already validated source/role parser.
    Validate the whole batch before changing any paragraph. Text, runs, styles,
    page breaks, OLE and mathematical content are not changed by this operation.
    """
    if enabled is not True:
        return []
    paragraphs = list(doc.paragraphs)
    pending = []
    seen = set()
    for binding in bindings:
        if not isinstance(binding, dict) or set(binding) != {
            "paragraph_index", "expected_xml_sha256", "role", "rule_source"
        }:
            raise ValueError("heading binding fields are invalid")
        index, role, rule = binding["paragraph_index"], binding["role"], binding["rule_source"]
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(paragraphs) or index in seen:
            raise ValueError("heading paragraph identity is invalid or duplicated")
        if not isinstance(role, str) or not role.startswith("heading_") or role not in ROLE_STYLES:
            raise ValueError("paragraph is not a source-confirmed heading role")
        if not isinstance(rule, dict) or set(rule) != {
            "requirement_id", "clause_ids", "evidence_ids", "source_text", "keep_with_next"
        } or not isinstance(rule.get("keep_with_next"), bool):
            raise ValueError("heading pagination rule is invalid")
        if not all(isinstance(rule.get(k), str) and rule[k].strip() for k in ("requirement_id", "source_text")):
            raise ValueError("heading rule source is missing")
        if not all(isinstance(rule.get(k), list) and rule[k] and all(isinstance(x, str) and x for x in rule[k]) for k in ("clause_ids", "evidence_ids")):
            raise ValueError("heading rule evidence is missing")
        paragraph = paragraphs[index]
        if heading_paragraph_sha256(paragraph) != binding["expected_xml_sha256"]:
            raise ValueError("heading source paragraph bytes changed")
        seen.add(index)
        pending.append((paragraph, binding))
    receipts = []
    for paragraph, binding in pending:
        before = paragraph.paragraph_format.keep_with_next
        value = binding["rule_source"]["keep_with_next"]
        paragraph.paragraph_format.keep_with_next = value
        receipts.append({"paragraph_index": binding["paragraph_index"], "role": binding["role"],
                         "rule_source": copy.deepcopy(binding["rule_source"]), "before": before,
                         "after": value, "before_sha256": binding["expected_xml_sha256"],
                         "after_sha256": heading_paragraph_sha256(paragraph)})
    return receipts


def _heading_pagination_rule(spec: dict[str, Any], role: str, role_spec: dict[str, Any]) -> dict[str, Any] | None:
    value = role_spec.get("paragraph", {}).get("keep_with_next")
    if not role.startswith("heading_") or not isinstance(value, bool):
        return None
    for requirement in spec.get("requirements", []):
        if (requirement.get("role") == role
                and requirement.get("properties", {}).get("paragraph", {}).get("keep_with_next") is value
                and requirement.get("id") and requirement.get("clause_ids")
                and requirement.get("evidence_ids") and requirement.get("source_text")):
            return {"requirement_id": requirement["id"], "clause_ids": requirement["clause_ids"],
                    "evidence_ids": requirement["evidence_ids"], "source_text": requirement["source_text"],
                    "keep_with_next": value}
    return None


def _apply_editable_run_font(run, font_spec: dict[str, Any]) -> None:
    if font_spec.get("size_pt") is not None: run.font.size = Pt(float(font_spec["size_pt"]))
    if font_spec.get("bold") is not None: run.font.bold = bool(font_spec["bold"])
    if font_spec.get("italic") is not None: run.font.italic = bool(font_spec["italic"])
    if font_spec.get("color") is not None: set_editable_run_rgb(run._r, font_spec["color"])
    if font_spec.get("cjk") or font_spec.get("latin"):
        fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
        set_explicit_faces(fonts, cjk=font_spec.get("cjk"), latin=font_spec.get("latin"))


def chinese_number(value: int) -> str:
    digits = "零一二三四五六七八九"
    if value < 10: return digits[value]
    if value < 20: return "十" + (digits[value % 10] if value % 10 else "")
    if value < 100: return digits[value // 10] + "十" + (digits[value % 10] if value % 10 else "")
    return str(value)


def _prepend_text(paragraph, text: str) -> None:
    run = OxmlElement("w:r"); node = OxmlElement("w:t")
    if text[:1].isspace() or text[-1:].isspace(): node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    node.text = text; run.append(node)
    ppr = paragraph._p.pPr
    paragraph._p.insert(1 if ppr is not None else 0, run)


def apply_numbering(doc: Document, mappings: dict[str, Any], roles: dict[str, Any],
                    bound_roles: dict[Any, str] | None = None) -> tuple[dict[str, int], list[dict[str, Any]]]:
    changed = {}; issues = []; counters = {"heading_1": 0, "heading_2": 0, "heading_3": 0}
    for paragraph in doc.paragraphs:
        role = (bound_roles.get(paragraph._p) if bound_roles is not None else
                next((r for r in counters if r in mappings and paragraph.style.name == mappings[r]["style_name"]), None))
        if role not in counters:
            continue
        if not role or not paragraph.text.strip() or not roles.get(role, {}).get("numbering"): continue
        level = int(role[-1]); counters[role] += 1
        if level == 1: counters["heading_2"] = counters["heading_3"] = 0
        elif level == 2: counters["heading_3"] = 0
        numbering = roles[role]["numbering"]
        numpr = paragraph._p.find("w:pPr/w:numPr", {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"})
        if numpr is not None:
            issues.append({"role": role, "property": "numbering", "reason": "native Word numbering preserved; static prefix not added"})
            continue
        fmt = numbering.get("format", "{chapter}")
        replacements = {"{chapter_cn}": chinese_number(counters["heading_1"]), "{chapter}": str(counters["heading_1"]),
                        "{section}": str(counters["heading_2"]), "{subsection}": str(counters["heading_3"]), "%1": str(counters["heading_1"])}
        prefix = fmt
        for token, value in replacements.items(): prefix = prefix.replace(token, value)
        if not re.match(r"^(?:" + re.escape(prefix) + r"|第[一二三四五六七八九十百\d]+章|\d+(?:\.\d+){0,2})(?:\s|$)", paragraph.text):
            _prepend_text(paragraph, prefix + (roles[role].get("separator") or "  "))
            _apply_editable_run_font(paragraph.runs[0], roles[role].get("font", {}))
            changed[role] = changed.get(role, 0) + 1
    return changed, issues


def add_page_number(paragraph, fmt: str) -> None:
    """Compatibility wrapper; new code must execute a compiled SectionPlan."""
    instructions = list(paragraph._p.xpath('.//w:fldSimple/@w:instr'))
    instructions.extend(paragraph._p.xpath('.//w:instrText/text()'))
    if any(_field_opcode(instruction) == "PAGE" for instruction in instructions):
        return
    switch = "ROMAN" if fmt == "roman_upper" else "roman" if fmt == "roman" else "ARABIC"
    _section_add_page_field(paragraph, switch)


def _field_opcode(instruction: str) -> str | None:
    match = re.match(r"\s*([A-Za-z]+)\b", instruction or "")
    return match.group(1).upper() if match else None


def set_page_number_format(section, fmt: str, start: int | None = None) -> None:
    """Compatibility wrapper; new code must execute a compiled SectionPlan."""
    from section_executor import _set_page_number_format
    mapped = {"roman": "lowerRoman", "roman_upper": "upperRoman", "decimal": "decimal"}.get(fmt, fmt)
    _set_page_number_format(section, mapped, start)


def _paragraph_section_indices(doc: Document) -> dict[Any, int]:
    """Map body and table-cell paragraph XML elements to their zero-based section."""
    indices: dict[Any, int] = {}; current = 0
    for child in list(doc._body._element):
        for paragraph in child.iter(qn("w:p")):
            indices[paragraph] = current
        if child.tag == qn("w:p"):
            ppr = child.find(qn("w:pPr"))
            if ppr is not None and ppr.find(qn("w:sectPr")) is not None:
                current += 1
    return indices


def _find_body_start_paragraph(doc: Document, selector: dict[str, Any], mappings: dict[str, Any]):
    # Use the same explicit/inherited TOC style evidence as the pure compiler.
    # A cached TOC label can match the body regex but must never create a section.
    from page_field_ops import _style_toc_ids
    from lxml import etree
    toc_ids = _style_toc_ids(etree.fromstring(etree.tostring(doc.styles.element)))
    eligible = [p for p in doc.paragraphs if p.style.style_id not in toc_ids]
    strategy = selector.get("strategy")
    if strategy == "first_heading_1":
        style = mappings.get("heading_1", {}).get("style_name")
        candidate_styles = [style] if style else ROLE_STYLES["heading_1"]
        matches = [p for p in eligible if p.style.name in candidate_styles and p.text.strip()]
    elif strategy == "heading_text":
        pattern = selector.get("heading_text_pattern")
        if not pattern: raise ValueError("body selector heading_text requires heading_text_pattern")
        try: matches = [p for p in eligible if re.search(pattern, p.text.strip())]
        except re.error as exc: raise ValueError(f"invalid body heading_text_pattern: {exc}") from exc
    else:
        raise ValueError(f"unsupported semantic body-start strategy: {strategy!r}")
    if not matches:
        raise ValueError(f"body-start selector {strategy!r} matched no paragraph")
    if len(matches) != 1:
        raise ValueError(f"body-start selector {strategy!r} is ambiguous: {len(matches)} paragraphs")
    return matches[0]


def _paragraph_starts_section(doc: Document, paragraph) -> bool:
    target = paragraph._p; substantive_since_boundary = False
    for child in list(doc._body._element):
        if child is target: return not substantive_since_boundary
        if child.tag == qn("w:p"):
            ppr = child.find(qn("w:pPr"))
            if ppr is not None and ppr.find(qn("w:sectPr")) is not None:
                substantive_since_boundary = False; continue
            if "".join(child.itertext()).strip() or child.xpath(".//w:drawing"):
                substantive_since_boundary = True
        elif child.tag == qn("w:tbl"):
            substantive_since_boundary = True
    raise ValueError("body-start selector matched a paragraph outside the document body")


def _insert_section_before(doc: Document, paragraph) -> None:
    body = doc._body._element; children = list(body); target_index = children.index(paragraph._p)
    previous = next((node for node in reversed(children[:target_index]) if node.tag == qn("w:p")), None)
    if previous is None:
        previous = OxmlElement("w:p"); body.insert(target_index, previous)
    ppr = previous.find(qn("w:pPr"))
    if ppr is None:
        ppr = OxmlElement("w:pPr"); previous.insert(0, ppr)
    if ppr.find(qn("w:sectPr")) is not None: return
    current = list(doc.sections)[_paragraph_section_indices(doc).get(paragraph._p, 0)]._sectPr
    # Move the current section properties to the preceding paragraph.  Copying
    # relationship ids would make both sections share the same header/footer
    # stories and prevents independent front/body numbering.
    sectpr = copy.deepcopy(current); ppr.append(sectpr)
    for child in list(current):
        if child.tag not in {qn("w:pgSz"), qn("w:pgMar"), qn("w:cols"), qn("w:docGrid")}:
            current.remove(child)
    section_type = sectpr.find(qn("w:type"))
    if section_type is None:
        section_type = OxmlElement("w:type"); sectpr.insert(0, section_type)
    section_type.set(qn("w:val"), "nextPage")


def ensure_page_number_sections(doc: Document, page_num: dict[str, Any], mappings: dict[str, Any]) -> bool:
    front, body = page_num.get("front_matter_format"), page_num.get("body_format")
    if not front or not body or front == body: return False
    selector = page_num.get("body_start_selector")
    if not selector: raise ValueError("front/body page-number formats differ but body_start_selector is missing")
    if selector.get("strategy") == "section_index":
        resolve_body_start_section(doc, page_num, mappings); return False
    paragraph = _find_body_start_paragraph(doc, selector, mappings)
    if _paragraph_starts_section(doc, paragraph): return False
    if page_num.get("section_boundary_policy", "create_if_missing") == "require_existing":
        raise ValueError("body-start paragraph is not at an existing section boundary and automatic section creation is disabled")
    _insert_section_before(doc, paragraph); return True


def resolve_body_start_section(doc: Document, page_num: dict[str, Any], mappings: dict[str, Any]) -> int:
    sections = list(doc.sections)
    selector = page_num.get("body_start_selector")
    if not selector:
        front, body = page_num.get("front_matter_format"), page_num.get("body_format")
        if front and body and front != body:
            raise ValueError("front/body page-number formats differ but body_start_selector is missing")
        return 0
    strategy = selector.get("strategy")
    if strategy == "section_index":
        index = int(selector.get("section_index", 0)) - 1
        if 0 <= index < len(sections): return index
        raise ValueError(f"body section_index is outside 1..{len(sections)}")
    paragraph = _find_body_start_paragraph(doc, selector, mappings)
    return min(_paragraph_section_indices(doc).get(paragraph._p, 0), len(sections) - 1)


def _unlink_story_preserving_content(story, force_clone: bool = False) -> None:
    """Compatibility wrapper around the shared story adapter."""
    unlink_story_preserving_content(story, force_clone=force_clone)


def _footer_variants(doc: Document, section, page: dict[str, Any]) -> list[tuple[str, Any, bool]]:
    """Return all footer stories and whether each one is active for rendering."""
    active = active_story_variants(doc, section, page)
    return [
        ("default", section.footer, True),
        ("first", section.first_page_footer, active["first"]),
        ("even", section.even_page_footer, active["even"]),
    ]


def _clear_paragraph_content(paragraph: Paragraph) -> None:
    """Clear runs/fields while retaining pPr, which carries style and borders."""
    for node in list(paragraph._p):
        if node.tag != qn("w:pPr"):
            paragraph._p.remove(node)


def _add_text_run(paragraph: Paragraph, text: str) -> None:
    if text:
        paragraph.add_run(text)


def _add_styleref_field(paragraph: Paragraph, style_name: str) -> None:
    """Add a dynamic STYLEREF field using the actual mapped heading style name."""
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), f'STYLEREF "{style_name}" \\* MERGEFORMAT')
    run = OxmlElement("w:r"); text = OxmlElement("w:t"); text.text = style_name
    run.append(text); field.append(run); paragraph._p.append(field)


def _set_header_tabs(paragraph: Paragraph) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    old = ppr.find(qn("w:tabs"))
    if old is not None: ppr.remove(old)
    tabs = OxmlElement("w:tabs")
    for align, pos in (("center", "4680"), ("right", "9360")):
        tab = OxmlElement("w:tab"); tab.set(qn("w:val"), align); tab.set(qn("w:pos"), pos); tabs.append(tab)
    ppr.append(tabs)


def _set_bottom_border(paragraph: Paragraph, border: dict[str, Any]) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
    else:
        # Re-append after tabs so repeated application has canonical child order.
        ppr.remove(borders)
    for old in list(borders):
        if old.tag == qn("w:bottom"): borders.remove(old)
    bottom = OxmlElement("w:bottom")
    ooxml_style = {"single": "single", "thin_thick": "thinThickMediumGap",
                   "thick_thin": "thickThinMediumGap"}[border["style"]]
    bottom.set(qn("w:val"), ooxml_style)
    bottom.set(qn("w:sz"), str(round(float(border["width_pt"]) * 8)))
    bottom.set(qn("w:space"), str(round(float(border.get("space_pt", 0)))))
    bottom.set(qn("w:color"), border.get("color", "000000").upper())
    borders.append(bottom)
    ppr.append(borders)


def apply_header_content(paragraph: Paragraph, header_spec: dict[str, Any], mappings: dict[str, Any]) -> None:
    content = header_spec.get("header_content")
    if content:
        _clear_paragraph_content(paragraph)
        _set_header_tabs(paragraph)
        _add_text_run(paragraph, str(content.get("left_text", "")))
        if content.get("right_field") == "styleref_heading_1":
            heading_style = mappings.get("heading_1", {}).get("style_name")
            if not heading_style:
                raise ValueError("header STYLEREF requires a heading_1 style mapping")
            _add_text_run(paragraph, "\t")
            _add_styleref_field(paragraph, heading_style)
    elif header_spec.get("text") is not None:
        paragraph.text = str(header_spec["text"])
    if header_spec.get("bottom_border"):
        _set_bottom_border(paragraph, header_spec["bottom_border"])


def page_field_count(story) -> int:
    return sum(len(p._p.xpath('.//w:fldSimple[contains(translate(@w:instr,"page","PAGE"),"PAGE")]'))
               + len(p._p.xpath('.//w:instrText[contains(translate(text(),"page","PAGE"),"PAGE")]'))
               for p in all_story_paragraphs(story))


def expected_page_locations(doc: Document, page: dict[str, Any], body_start: int) -> dict[tuple[int, str], bool]:
    """Resolve where PAGE fields belong, preserving established template locations by default.

    If a numbering zone has no existing PAGE fields, populate all active footer variants
    in that zone so a plain document can still receive page numbers.
    """
    page_num = page.get("page_number", {})
    raw: dict[tuple[int, str], bool] = {}
    active: dict[tuple[int, str], bool] = {}
    for index, section in enumerate(doc.sections):
        for footer_type, story, is_active in _footer_variants(doc, section, page):
            active[index, footer_type] = is_active
            raw[index, footer_type] = is_active and page_field_count(story) > 0
    preserve = page_num.get("preserve_existing_locations")
    if preserve is False:
        return active
    if preserve is True:
        # Preserve optional first/even placement, but an explicit numbering rule
        # must always win over a historically missing or malformed default
        # footer.  Ordinary pages render through the default story, so every
        # numbered section needs one independently verifiable PAGE field there.
        resolved = dict(raw)
        for index in range(len(doc.sections)):
            fmt = (page_num.get("front_matter_format") if index < body_start
                   else page_num.get("body_format", "decimal"))
            if fmt and fmt != "none":
                resolved[index, "default"] = True
        return resolved
    resolved = dict(raw)
    for start, end in ((0, body_start), (body_start, len(doc.sections))):
        if not any(raw.get((i, kind), False) for i in range(start, end) for kind in ("default", "first", "even")):
            for i in range(start, end):
                for kind in ("default", "first", "even"):
                    resolved[i, kind] = active.get((i, kind), False)
    return resolved


def apply_scoped_headers(doc: Document, header_scope_plan: dict[str, Any],
                         header_spec: dict[str, Any], mappings: dict[str, Any]) -> dict[str, int]:
    counts = {"headers": 0}
    variants = {"default": "header", "first": "first_page_header", "even": "even_page_header"}
    planned_sections = header_scope_plan.get("sections", [])
    if len(planned_sections) != len(doc.sections):
        raise ValueError(
            "source-scoped header topology changed during formatting: "
            f"planned={len(planned_sections)}, actual={len(doc.sections)}"
        )

    # Materialize every source story before changing any text. If a later
    # section is linked to the first, cloning it after the TOC header has been
    # applied would copy that newly formatted value and destroy its original
    # chapter/appendix header. The plan already checked the source topology;
    # this first pass preserves those source-authored bytes in independent
    # stories before any fixed scoped value is written.
    for expected in planned_sections:
        section_index = int(expected.get("section_index", 0))
        if not 1 <= section_index <= len(doc.sections):
            raise ValueError(
                f"header scope section mapping is out of range: planned={section_index}, actual={len(doc.sections)}"
            )
        section = doc.sections[section_index - 1]
        for variant, attribute in variants.items():
            contract = expected.get("variants", {}).get(variant, {})
            if not contract.get("active"):
                continue
            story = getattr(section, attribute)
            unlink_story_preserving_content(
                story,
                force_clone=(section_index > 1 or variant != "default"),
            )

    for expected in planned_sections:
        section_index = int(expected.get("section_index", 0))
        section = doc.sections[section_index - 1]
        for variant, attribute in variants.items():
            contract = expected.get("variants", {}).get(variant, {})
            if not contract.get("active"):
                continue
            story = getattr(section, attribute)
            paragraph = story.paragraphs[0] if story.paragraphs else story.add_paragraph()
            if "Header" in style_names(doc):
                paragraph.style = "Header"
            content_mode = contract.get("content_mode")
            if content_mode == "fixed":
                scoped_spec = copy.deepcopy(header_spec)
                scoped_spec.pop("text", None)
                scoped_spec["header_content"] = copy.deepcopy(contract.get("header_content", {}))
                apply_header_content(paragraph, scoped_spec, mappings)
            elif content_mode == "preserve_source":
                style_only_spec = copy.deepcopy(header_spec)
                style_only_spec.pop("header_content", None)
                style_only_spec.pop("text", None)
                apply_header_content(paragraph, style_only_spec, mappings)
            else:
                raise ValueError(
                    f"unsupported header scope content mode at section {section_index}/{variant}: {content_mode!r}"
                )
            apply_direct_format(paragraph, header_spec)
            counts["headers"] += 1
    return counts


def _existing_active_story_paragraphs(doc: Document, kind: str, page=None) -> list[Paragraph]:
    """Read active story content without materializing or unlinking any part."""
    result = []
    seen = set()
    for section in doc.sections:
        flags = active_story_variants(doc, section, page or {})
        variants = [("", True), ("first_page_", flags["first"]), ("even_page_", flags["even"])]
        for prefix, active in variants:
            if not active:
                continue
            for paragraph in all_story_paragraphs(getattr(section, prefix + kind)):
                if paragraph._p not in seen:
                    seen.add(paragraph._p)
                    result.append(paragraph)
    return result


def _preflight_story_edits(doc, page, kinds, scope):
    """Reject ambiguous switches and shared inactive targets before formatting any story."""
    if not kinds:
        return
    check_settings_protection(existing_settings(doc))
    planned = scope.get("sections", []) if scope and scope.get("scoped") else None
    if planned is not None and len(planned) != len(doc.sections):
        raise ValueError("source-scoped header topology changed during formatting")
    for kind in kinds:
        inherited = {}
        writable, inactive = set(), set()
        for index, section in enumerate(doc.sections):
            active = active_story_variants(doc, section, page)
            if kind == "header" and planned is not None:
                active = {v: planned[index]["variants"][v]["active"] for v in active}
                if any(type(v) is not bool for v in active.values()) or not active["default"]:
                    raise ValueError("invalid scoped header activation")
            for variant, prefix in (("default", ""), ("first", "first_page_"), ("even", "even_page_")):
                story = getattr(section, prefix + kind)
                if not story.is_linked_to_previous:
                    inherited[variant] = str(story._definition.partname)
                    if not active[variant]:
                        inactive.add(inherited[variant])
                if active[variant] and variant in inherited:
                    writable.add(inherited[variant])
        if writable & inactive:
            raise ValueError(f"content write would mutate a shared inactive {kind}")


def apply_headers_footers(doc: Document, roles: dict[str, Any], page: dict[str, Any],
                          mappings: dict[str, Any], locations: dict[tuple[int, str], bool],
                          header_scope_plan: dict[str, Any] | None = None,
                          *, preserve_source_styles: bool = False,
                          preserve_page_paragraph_layout: bool = False,
                          property_deferrals: list[dict[str, Any]] | None = None) -> dict[str, int]:
    if page.get("page_number"):
        raise ValueError("pagination must be applied through execute_section_plan")
    counts = {"headers": 0, "footers": 0, "page_numbers": 0, "page_fields_removed": 0}
    header_spec, footer_spec = roles.get("header", {}), roles.get("footer", {})
    kinds = []
    if header_spec or (header_scope_plan and header_scope_plan.get("scoped")):
        kinds.append("header")
    if footer_spec:
        kinds.append("footer")
    _preflight_story_edits(doc, page, kinds, header_scope_plan)
    # A leaf-only draft rule applies to existing active content, including
    # nested table paragraphs. It cannot create stories, break links, or
    # replace their styles. Explicit content/scoped operations retain their
    # separate existing routing below.
    for role, role_spec in (("header", header_spec), ("footer", footer_spec)):
        if ((preserve_source_styles or _color_only_role_spec(role_spec)) and _property_only_role_spec(role_spec)
                and not (role == "header" and header_scope_plan and header_scope_plan.get("scoped"))):
            for paragraph in _existing_active_story_paragraphs(doc, role, page):
                paragraph_spec = role_spec
                if (role == "footer" and preserve_page_paragraph_layout
                        and _section_page_field_runs(paragraph) and role_spec.get("paragraph")):
                    # Paragraph properties are shared by PAGE and ordinary
                    # text in the same paragraph. Do not move/split content
                    # or override the SectionPlan's layout to satisfy a
                    # competing role-wide rule. Font leaves still apply to
                    # every authorized run, including links and field results.
                    paragraph_spec = {key: value for key, value in role_spec.items() if key != "paragraph"}
                    if property_deferrals is not None:
                        property_deferrals.append({
                            "code": "footer_page_paragraph_properties_preserved",
                            "role": "footer", "stage": "role_format", "severity": "warning", "blocking": False,
                            "message": "PAGE paragraph layout remains owned by SectionPlan; conflicting footer paragraph properties are not applied to this paragraph.",
                            "node_locator": str(paragraph.part.partname) + "#" + paragraph._p.getroottree().getpath(paragraph._p),
                            "requested_properties": copy.deepcopy(role_spec["paragraph"]),
                        })
                if paragraph_spec:
                    apply_direct_format(paragraph, paragraph_spec)
                    counts[role + "s"] += 1
            if role == "header":
                header_spec = {}
            else:
                footer_spec = {}
    seen_headers = set(); seen_footers = set(); sections = list(doc.sections)
    if header_scope_plan and header_scope_plan.get("scoped"):
        counts.update(apply_scoped_headers(doc, header_scope_plan, header_spec, mappings))
    elif header_spec:
        for index, section in enumerate(sections):
            # Every later section gets an explicit independent story.  Object-id
            # based shared-part detection is not reliable across python-docx
            # relationship mutations, especially for the last shared section.
            _unlink_story_preserving_content(section.header, force_clone=index > 0)
    for index, section in enumerate(sections):
        if (not header_scope_plan or not header_scope_plan.get("scoped")) and header_spec and id(section.header._element) not in seen_headers:
            seen_headers.add(id(section.header._element))
            p = section.header.paragraphs[0]
            if "Header" in style_names(doc): p.style = "Header"
            apply_header_content(p, header_spec, mappings)
            apply_direct_format(p, header_spec); counts["headers"] += 1
        if footer_spec:
            variants = _footer_variants(doc, section, page)
            for footer_type, story, active in variants:
                if not active:
                    continue
                marker = id(story._element)
                if marker in seen_footers: continue
                seen_footers.add(marker)
                p = story.paragraphs[0] if story.paragraphs else story.add_paragraph()
                if "Footer" in style_names(doc): p.style = "Footer"
                if footer_spec.get("text") is not None: p.text = str(footer_spec["text"])
                if footer_spec: apply_direct_format(p, footer_spec)
                counts["footers"] += 1
    normalize_section_property_order(doc)
    return counts


def audit_page_numbering(docx_path: Path, page: dict[str, Any], expected_body_start: int,
                         locations: dict[tuple[int, str], bool]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    page_num = page.get("page_number", {})
    if not page_num: return findings
    with zipfile.ZipFile(docx_path) as zf:
        names = set(zf.namelist()); rels = {}
        rel_path = "word/_rels/document.xml.rels"
        if rel_path in names:
            from lxml import etree
            rr = etree.fromstring(zf.read(rel_path))
            rels = {}
            for r in rr:
                target = r.get("Target", "")
                rels[r.get("Id")] = target.lstrip("/") if target.startswith("/word/") else "word/" + target.lstrip("/")
        from lxml import etree
        document = etree.fromstring(zf.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
              "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
        sectprs = document.xpath("//w:sectPr", namespaces=ns)
        expected_map = {"roman": "lowerRoman", "roman_upper": "upperRoman", "decimal": "decimal"}
        front_reset = next((i for i in range(expected_body_start)
                            if any(locations.get((i, kind), False) for kind in ("default", "first", "even"))), None)
        settings = etree.fromstring(zf.read("word/settings.xml")) if "word/settings.xml" in names else None
        odd_even = even_pages_active(settings)
        for index, sectpr in enumerate(sectprs):
            fmt = page_num.get("front_matter_format") if index < expected_body_start else page_num.get("body_format", "decimal")
            expected_fmt = expected_map.get(fmt, fmt)
            pg = sectpr.find("w:pgNumType", namespaces=ns)
            actual_fmt = pg.get(qn("w:fmt")) if pg is not None else None
            reset_here = index == expected_body_start or (index < expected_body_start and index == front_reset)
            start_value = page_num.get("front_matter_start", 1) if index < expected_body_start else page_num.get("body_start", 1)
            expected_start = int(start_value) if reset_here else None
            actual_start = int(pg.get(qn("w:start"))) if pg is not None and pg.get(qn("w:start")) else None
            if fmt != "none" and (actual_fmt != expected_fmt or actual_start != expected_start):
                findings.append({"role": "page", "property": f"sections[{index+1}].page_number",
                                 "template_value": {"format": actual_fmt, "start": actual_start},
                                 "required_value": {"format": expected_fmt, "start": expected_start}})
            refs = sectpr.findall("w:footerReference", namespaces=ns)
            refs_by_type = {r.get(qn("w:type"), "default"): r for r in refs}
            title_page = first_page_active(sectpr)
            active_types = {"default"}
            if title_page: active_types.add("first")
            if odd_even: active_types.add("even")
            for footer_type in ("default", "first", "even"):
                ref = refs_by_type.get(footer_type)
                part = rels.get(ref.get(qn("r:id"))) if ref is not None else None
                expected_count = 1 if fmt != "none" and footer_type in active_types and locations.get((index, footer_type), False) else 0
                if footer_type in active_types and (not part or part not in names):
                    findings.append({"role": "page", "property": f"sections[{index+1}].{footer_type}_footer",
                                     "template_value": None, "required_value": f"explicit {footer_type} footer with {expected_count} PAGE field"})
                    continue
                if not part or part not in names: continue
                footer = etree.fromstring(zf.read(part))
                simple = footer.xpath('.//w:fldSimple[contains(translate(@w:instr,"page","PAGE"),"PAGE")]', namespaces=ns)
                complex_instr = footer.xpath('.//w:instrText[contains(translate(text(),"page","PAGE"),"PAGE")]', namespaces=ns)
                count = len(simple) + len(complex_instr)
                if count != expected_count:
                    findings.append({"role": "page", "property": f"sections[{index+1}].{footer_type}_page_field_count",
                                     "template_value": count, "required_value": expected_count, "footer_part": part})
    return findings


def audit_headers(docx_path: Path, roles: dict[str, Any], mappings: dict[str, Any]) -> list[dict[str, Any]]:
    """Audit serialized header text, STYLEREF instruction and paragraph border."""
    header_spec = roles.get("header", {})
    if not header_spec:
        return []
    findings: list[dict[str, Any]] = []
    content = header_spec.get("header_content", {})
    border = header_spec.get("bottom_border")
    expected_style = mappings.get("heading_1", {}).get("style_name")
    expected_border = {"single": "single", "thin_thick": "thinThickMediumGap",
                       "thick_thin": "thickThinMediumGap"}.get(border.get("style")) if border else None
    with zipfile.ZipFile(docx_path) as zf:
        from lxml import etree
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
              "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
        document = etree.fromstring(zf.read("word/document.xml"))
        relroot = etree.fromstring(zf.read("word/_rels/document.xml.rels"))
        rels = {r.get("Id"): r.get("Target") for r in relroot}
        settings = etree.fromstring(zf.read("word/settings.xml")) if "word/settings.xml" in zf.namelist() else None
        even_and_odd = even_pages_active(settings)
        parts = []
        for sectpr in document.xpath("//w:sectPr", namespaces=ns):
            active_types = {"default"}
            if first_page_active(sectpr):
                active_types.add("first")
            if even_and_odd:
                active_types.add("even")
            for ref in sectpr.xpath("./w:headerReference", namespaces=ns):
                header_type = ref.get(qn("w:type"), "default")
                if header_type not in active_types:
                    continue
                target = rels.get(ref.get(qn("r:id")))
                if target:
                    part = target.lstrip("/") if target.startswith("/word/") else "word/" + target.lstrip("/")
                    if part not in parts: parts.append(part)
        if not parts:
            return [{"role": "header", "property": "header_part", "template_value": None,
                     "required_value": "at least one serialized header part"}]
        for part in parts:
            root = etree.fromstring(zf.read(part))
            matches = []
            for paragraph in root.xpath(".//w:p", namespaces=ns):
                visible = "".join(paragraph.xpath(".//w:t/text()", namespaces=ns))
                instructions = [value.strip() for value in paragraph.xpath(".//w:fldSimple/@w:instr", namespaces=ns)]
                instructions += [value.strip() for value in paragraph.xpath(".//w:instrText/text()", namespaces=ns)]
                if not content or str(content.get("left_text", "")) in visible:
                    matches.append((paragraph, instructions))
            if not matches:
                findings.append({"role": "header", "property": f"{part}.left_text", "template_value": None,
                                 "required_value": content.get("left_text")})
                continue
            paragraph, instructions = matches[0]
            if content.get("right_field") == "styleref_heading_1":
                expected_instr = f'STYLEREF "{expected_style}" \\* MERGEFORMAT'
                if instructions.count(expected_instr) != 1:
                    findings.append({"role": "header", "property": f"{part}.styleref",
                                     "template_value": instructions, "required_value": [expected_instr]})
            if border:
                bottoms = paragraph.xpath("./w:pPr/w:pBdr/w:bottom", namespaces=ns)
                actual = None if not bottoms else {
                    "style": bottoms[0].get(qn("w:val")),
                    "width_eighths": int(bottoms[0].get(qn("w:sz"), "0")),
                    "color": bottoms[0].get(qn("w:color")),
                }
                required = {"style": expected_border, "width_eighths": round(float(border["width_pt"]) * 8),
                            "color": border.get("color", "000000").upper()}
                if actual != required:
                    findings.append({"role": "header", "property": f"{part}.bottom_border",
                                     "template_value": actual, "required_value": required})
    return findings


def _paper_size_twips(size: Any) -> tuple[int, int] | None:
    """An explicit width/height pair in mm, or the established A4 alias."""
    if isinstance(size, str):
        if size.upper() != "A4":
            return None  # Preserve existing behavior for unmapped legacy names.
        size = [210, 297]
    if size is None:
        return None
    if not isinstance(size, list) or len(size) != 2 or any(
        type(x) not in (int, float) or not isfinite(x) or not 0.009 <= x <= 558.8 for x in size
    ):
        raise ValueError("page size must be an explicit pair of finite width/height values in millimeters")
    return tuple(int(Fraction(str(x)) * Fraction(7200, 127) + Fraction(1, 2)) for x in size)


def _oriented_size(pair: tuple[int, int], orientation: str | None) -> tuple[int, int]:
    w, h = pair
    if (orientation == "landscape" and w < h) or (orientation == "portrait" and w > h):
        return h, w
    return w, h


def apply_page(doc: Document, page: dict[str, Any]) -> None:
    margins = page.get("margins_pt", {})
    size = _paper_size_twips(page.get("size"))
    orientation = page.get("orientation")
    explicit = _oriented_size(size, orientation) if size else None
    parity = story_override(page, "different_odd_even")
    first = story_override(page, "different_first_page")
    if first is not None:
        # A malformed switch in a later section must stop an earlier margin write.
        for section in doc.sections:
            first_page_active(section._sectPr)
    settings = existing_settings(doc) if first is not None or parity is not None else None
    check_settings_protection(settings)
    if parity and settings is None:
        settings = doc.settings.element
    if parity is not None and settings is not None:
        prepared = plan_header_parity(settings, parity)
    for section in doc.sections:
        if explicit:
            w, h = explicit
            section.page_width, section.page_height = Twips(w), Twips(h)
            section.orientation = WD_ORIENT.LANDSCAPE if w > h or orientation == "landscape" else WD_ORIENT.PORTRAIT
            pg_size = section._sectPr.pgSz
            pg_size.attrib.pop(qn("w:code"), None)
        elif orientation in {"landscape", "portrait"}:
            section.orientation = WD_ORIENT.LANDSCAPE if orientation == "landscape" else WD_ORIENT.PORTRAIT
            w, h = section.page_width, section.page_height
            if w is not None and h is not None and _oriented_size((w, h), orientation) != (w, h):
                section.page_width, section.page_height = h, w
        for key, attr in (("top", "top_margin"), ("bottom", "bottom_margin"), ("left", "left_margin"),
                          ("right", "right_margin"), ("header", "header_distance"), ("footer", "footer_distance"), ("gutter", "gutter")):
            if key in margins: setattr(section, attr, Pt(float(margins[key])))
        if first is not None:
            section.different_first_page_header_footer = first
    if parity is not None and settings is not None:
        apply_header_parity(settings, prepared)


def paragraph_has_drawing(p) -> bool:
    return has_drawing(p)


def paragraph_has_role_content(paragraph) -> bool:
    """Treat visible text and non-text Word objects as coverage-bearing content."""
    return has_visible_or_object_content(paragraph)


_CONTENT_SOURCE_BOUNDARY_PUNCTUATION = re.compile(
    r"^[\s，,、：:;；。！？!?…“”‘’（）()【】\[\]{}]*$"
)


def _literal_text_matches_source_span(
    text: str, source_text: str, span_start: int, span_end: int,
) -> bool:
    """Match a literal only within its exact source span (allowing edge punctuation)."""
    search_from = 0
    while True:
        occurrence = source_text.find(text, search_from)
        if occurrence < 0:
            return False
        occurrence_end = occurrence + len(text)
        left_fringe = source_text[occurrence:span_start] if occurrence < span_start else ""
        right_fringe = source_text[span_end:occurrence_end] if occurrence_end > span_end else ""
        if (
            occurrence < span_end and occurrence_end > span_start
            and len(left_fringe) <= 8 and len(right_fringe) <= 8
            and _CONTENT_SOURCE_BOUNDARY_PUNCTUATION.fullmatch(left_fringe)
            and _CONTENT_SOURCE_BOUNDARY_PUNCTUATION.fullmatch(right_fringe)
        ):
            return True
        search_from = occurrence + 1


def validate_content_instance_source_bindings(
    spec: dict[str, Any], clauses: list[dict[str, Any]], evidence_doc: dict[str, Any],
    extraction_manifest: dict[str, Any], evidence_context: dict[str, Any], *,
    clause_artifact_sha256: str, document_evidence_artifact_sha256: str,
    evidence_context_artifact_sha256: str,
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    """Rebind executable literal selectors to one complete extraction run."""
    if "content_instances" in spec and "cover_field_instances" in spec:
        return ["content_instances_and_legacy_cover_field_instances_are_mutually_exclusive"], {}
    instances = spec.get("content_instances", spec.get("cover_field_instances", []))
    if not isinstance(instances, list):
        return ["content_instances_must_be_array"], {}
    if not instances:
        if (isinstance(extraction_manifest, dict)
                and extraction_manifest.get(VERIFIED_ORDERED_SCOPE_BINDINGS)):
            return ["ordered_scope_confirmation_instances_missing"], {}
        return [], {}
    if (
        not isinstance(clauses, list) or not isinstance(evidence_doc, dict)
        or not isinstance(extraction_manifest, dict) or not isinstance(evidence_context, dict)
    ):
        return ["current_extraction_source_artifacts_required"], {}

    errors: list[str] = []
    manifest_run_id = extraction_manifest.get("run_id")
    if extraction_manifest.get("status") != "completed":
        errors.append("extraction_manifest_not_completed")
    if extraction_manifest.get("cache_reused") is not False:
        errors.append("extraction_manifest_must_be_fresh")
    if not isinstance(manifest_run_id, str) or not manifest_run_id:
        errors.append("extraction_manifest_run_id_missing")
    manifest_source_sha256 = extraction_manifest.get("source_sha256")
    if (
        not isinstance(manifest_source_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", manifest_source_sha256)
    ):
        errors.append("extraction_manifest_source_sha256_invalid")
    if not isinstance(spec.get("run_id"), str) or spec.get("run_id") != manifest_run_id:
        errors.append("format_spec_run_id_mismatch")
    source_document = spec.get("source_document")
    manifest_source_document = extraction_manifest.get("source_document")
    try:
        same_source_document = (
            isinstance(source_document, str) and source_document
            and isinstance(manifest_source_document, str) and manifest_source_document
            and Path(source_document).expanduser().resolve()
            == Path(manifest_source_document).expanduser().resolve()
        )
    except (OSError, RuntimeError, ValueError):
        same_source_document = False
    if not same_source_document:
        errors.append("format_spec_source_document_mismatch")
    elif same_source_document:
        try:
            current_source_sha256 = hashlib.sha256(
                Path(manifest_source_document).expanduser().resolve().read_bytes()
            ).hexdigest()
        except OSError:
            current_source_sha256 = None
        if current_source_sha256 != manifest_source_sha256:
            errors.append("extraction_source_document_hash_mismatch")
    try:
        locator_source_document = (
            str(Path(manifest_source_document).expanduser().resolve())
            if isinstance(manifest_source_document, str) and manifest_source_document
            else None
        )
    except (OSError, RuntimeError, ValueError):
        locator_source_document = None
    locator_source_record = {
        "source_document": locator_source_document,
        "source_document_sha256": manifest_source_sha256,
    }

    manifest_clause_sha = extraction_manifest.get("requirement_clauses_sha256")
    if not isinstance(manifest_clause_sha, str) or manifest_clause_sha != clause_artifact_sha256:
        errors.append("extraction_manifest_clause_artifact_mismatch")
    manifest_document_evidence_sha = extraction_manifest.get("document_evidence_sha256")
    if (
        not isinstance(manifest_document_evidence_sha, str)
        or manifest_document_evidence_sha != document_evidence_artifact_sha256
    ):
        errors.append("extraction_manifest_document_evidence_artifact_mismatch")
    manifest_evidence_context_sha = extraction_manifest.get("evidence_sha256")
    if (
        not isinstance(manifest_evidence_context_sha, str)
        or manifest_evidence_context_sha != evidence_context_artifact_sha256
    ):
        errors.append("extraction_manifest_evidence_context_artifact_mismatch")

    expected_evidence_context = evidence_payload(evidence_doc)
    if evidence_context != expected_evidence_context:
        errors.append("evidence_context_does_not_match_source_evidence")

    provenance = spec.get("semantic_review_provenance")
    manifest_provenance = extraction_manifest.get("semantic_review_provenance")
    if provenance is None and manifest_provenance is None:
        # Rule-only/known-template extraction has no model-review provenance.
        # LLM-primary specs must never silently lose both copies.
        if spec.get("analysis_mode") == "llm_primary":
            errors.append("llm_primary_semantic_review_provenance_missing")
    elif not isinstance(provenance, dict) or not isinstance(manifest_provenance, dict):
        errors.append("semantic_review_provenance_missing_from_spec_or_manifest")
    else:
        if provenance != manifest_provenance:
            errors.append("semantic_review_provenance_manifest_mismatch")
        if provenance.get("run_id") != manifest_run_id:
            errors.append("semantic_review_provenance_run_id_mismatch")
        if provenance.get("source_sha256") != manifest_source_sha256:
            errors.append("semantic_review_provenance_source_sha256_mismatch")
        if provenance.get("clause_sha256") != sha256_json(clauses):
            errors.append("semantic_review_provenance_clause_sha256_mismatch")
        current_evidence_sha256 = sha256_json(expected_evidence_context)
        if (
            provenance.get("evidence_sha256") != current_evidence_sha256
            or provenance.get("evidence_sha256") != sha256_json(evidence_context)
        ):
            errors.append("semantic_review_provenance_evidence_sha256_mismatch")
        if spec.get("semantic_review_provenance_valid") is not True:
            errors.append("semantic_review_provenance_not_valid")

    raw_evidence = evidence_doc.get("evidence", [])
    if not isinstance(raw_evidence, list):
        return errors + ["source_evidence_must_be_array"], {}
    structure_projection = evidence_doc.get("structure_source_document_evidence")
    manifest_sources = extraction_manifest.get("sources")
    manifest_structure_source = (
        manifest_sources.get("structure_source")
        if isinstance(manifest_sources, dict) else None
    )
    structure_clauses: list[dict[str, Any]] = []
    structure_evidence: list[dict[str, Any]] = []
    if structure_projection is not None:
        if not isinstance(structure_projection, dict):
            errors.append("structure_source_projection_malformed")
        else:
            projection_source = structure_projection.get("source")
            structure_clauses_raw = structure_projection.get("clauses")
            structure_evidence_raw = structure_projection.get("evidence")
            if not isinstance(manifest_structure_source, dict):
                errors.append("structure_source_manifest_record_missing")
            elif projection_source != manifest_structure_source:
                errors.append("structure_source_projection_manifest_mismatch")
            if not isinstance(structure_clauses_raw, list):
                errors.append("structure_source_clauses_malformed")
            else:
                structure_clauses = structure_clauses_raw
            if not isinstance(structure_evidence_raw, list):
                errors.append("structure_source_evidence_malformed")
            else:
                structure_evidence = structure_evidence_raw
            if isinstance(manifest_structure_source, dict):
                structure_path = manifest_structure_source.get("path")
                structure_size = manifest_structure_source.get("bytes")
                structure_sha = manifest_structure_source.get("sha256")
                if (manifest_structure_source.get("kind") != "target_thesis_structure_docx"
                        or manifest_structure_source.get("same_artifact_as_requirements_source") is not False
                        or not isinstance(structure_path, str)
                        or not isinstance(structure_size, int)
                        or not isinstance(structure_sha, str)
                        or not re.fullmatch(r"[0-9a-f]{64}", structure_sha)):
                    errors.append("structure_source_manifest_record_invalid")
                else:
                    try:
                        structure_file = Path(structure_path).expanduser().resolve()
                        requirements_file = Path(str(manifest_source_document)).expanduser().resolve()
                        structure_bytes = structure_file.read_bytes()
                    except OSError:
                        structure_file = None
                        requirements_file = None
                        structure_bytes = None
                    if structure_bytes is None:
                        errors.append("structure_source_file_missing")
                    elif (len(structure_bytes) != structure_size
                          or hashlib.sha256(structure_bytes).hexdigest() != structure_sha):
                        errors.append("structure_source_file_hash_mismatch")
                    if structure_file is not None and structure_file == requirements_file:
                        errors.append("structure_source_must_be_distinct_from_requirements_source")
                projected_sha = sha256_json({
                    "evidence": structure_evidence,
                    "clauses": structure_clauses,
                })
                if manifest_structure_source.get("projection_sha256") != projected_sha:
                    errors.append("structure_source_projection_hash_mismatch")
    elif (isinstance(manifest_structure_source, dict)
          and manifest_structure_source.get("same_artifact_as_requirements_source") is not True):
        errors.append("structure_source_projection_missing")
    combined_clauses = [*clauses, *structure_clauses]
    combined_evidence = [*raw_evidence, *structure_evidence]
    structure_locator_source_record: dict[str, Any] | None = None
    if isinstance(manifest_structure_source, dict):
        try:
            structure_locator_path = str(Path(
                str(manifest_structure_source.get("path") or "")
            ).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            structure_locator_path = None
        structure_locator_source_record = {
            "source_document": structure_locator_path,
            "source_document_sha256": manifest_structure_source.get("sha256"),
        }
    clauses_by_id = {
        str(item.get("id")): item for item in combined_clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    evidence_by_id = {
        str(item.get("id")): item for item in combined_evidence
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    def locator_for_clause(clause: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        source_path = clause.get("source_document")
        source_sha = clause.get("source_document_sha256")
        if source_path is None and source_sha is None:
            return locator_source_record, raw_evidence
        if not isinstance(source_path, str) or not source_path or not isinstance(source_sha, str):
            return None, []
        if structure_locator_source_record is None:
            return None, []
        try:
            same_path = Path(source_path).expanduser().resolve() == Path(
                str(structure_locator_source_record.get("source_document") or "")
            ).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            same_path = False
        if (not same_path
                or source_sha != structure_locator_source_record.get("source_document_sha256")):
            return None, []
        return structure_locator_source_record, structure_evidence

    requirements = spec.get("requirements", [])
    if not isinstance(requirements, list):
        requirements = []
    if len(clauses_by_id) != len(combined_clauses):
        errors.append("source_clause_ids_must_be_unique_objects")
    if len(evidence_by_id) != len(combined_evidence):
        errors.append("source_evidence_ids_must_be_unique_objects")
    instance_ids = [
        item.get("id") for item in instances if isinstance(item, dict) and item.get("id")
    ]
    if len(instance_ids) != len(instances) or len(set(instance_ids)) != len(instance_ids):
        errors.append("content_instance_ids_must_be_unique")
    bindings: dict[str, list[dict[str, Any]]] = {}
    for index, instance in enumerate(instances):
        label = f"content_instances[{index}]"
        if not isinstance(instance, dict):
            errors.append(f"{label}:must_be_object")
            continue
        instance_id = instance.get("id")
        text = instance.get("text")
        clause_ids = instance.get("clause_ids")
        evidence_ids = instance.get("evidence_ids")
        if (
            not isinstance(instance_id, str) or not instance_id
            or not isinstance(text, str) or not text
            or not isinstance(clause_ids, list) or not clause_ids
            or any(not isinstance(value, str) or not value for value in clause_ids)
            or len(set(clause_ids)) != len(clause_ids)
            or not isinstance(evidence_ids, list) or not evidence_ids
            or any(not isinstance(value, str) or not value for value in evidence_ids)
            or len(set(evidence_ids)) != len(evidence_ids)
        ):
            errors.append(f"{label}:malformed_literal_or_source_references")
            continue
        instance_bindings: list[dict[str, Any]] = []
        expected_evidence_ids: set[str] = set()
        text_is_source_backed = False
        expected_source_texts: list[str] = []
        expected_fragment_binding: dict[str, Any] | None = None
        source_fragment_clause_ids = instance.get("source_fragment_clause_ids")
        stored_source_fragments = instance.get("source_fragments")
        if source_fragment_clause_ids is not None:
            try:
                expected_fragment_binding = compose_source_fragments(
                    source_fragment_clause_ids,
                    clauses_by_id,
                    evidence_by_id,
                    requirement_clause_ids=clause_ids,
                    requirement_evidence_ids=evidence_ids,
                    literal_role=instance.get("role"),
                )
            except SourceFragmentBindingError as exc:
                errors.append(f"{label}:source_fragment_binding_invalid:{exc}")
            else:
                if expected_fragment_binding["text"] != text:
                    errors.append(f"{label}:source_fragment_literal_mismatch")
                if stored_source_fragments != expected_fragment_binding["source_fragments"]:
                    errors.append(f"{label}:source_fragment_receipt_mismatch")
                text_is_source_backed = True
                for item in expected_fragment_binding["source_fragments"]:
                    fragment_clause = clauses_by_id.get(str(item["clause_id"]))
                    source_record, _fragment_evidence = (
                        locator_for_clause(fragment_clause)
                        if isinstance(fragment_clause, dict) else (None, [])
                    )
                    if source_record is None:
                        errors.append(f"{label}:source_fragment_document_binding_invalid:{item['clause_id']}")
                        continue
                    instance_bindings.append({
                        "clause_id": item["clause_id"],
                        "evidence_id": item["evidence_id"],
                        "start_offset": item["start_offset"],
                        "end_offset": item["end_offset"],
                        "source_sha256": item["source_sha256"],
                        "text": item["text"],
                        "source_kind": item["source_kind"],
                        "location": copy.deepcopy(item["location"]),
                        "separator_before": item["separator_before"],
                        **source_record,
                    })
        for clause_id in clause_ids:
            clause = clauses_by_id.get(clause_id)
            clause_locator_source_record, clause_source_evidence = (
                locator_for_clause(clause)
                if isinstance(clause, dict) else (None, [])
            )
            span = clause.get("source_span") if isinstance(clause, dict) else None
            span_evidence_id = span.get("evidence_id") if isinstance(span, dict) else None
            evidence = evidence_by_id.get(span_evidence_id) if isinstance(span_evidence_id, str) else None
            raw_source = evidence.get("text") if isinstance(evidence, dict) else None
            start = span.get("start_offset") if isinstance(span, dict) else None
            end = span.get("end_offset") if isinstance(span, dict) else None
            span_text = span.get("text") if isinstance(span, dict) else None
            clause_evidence_ids = clause.get("evidence_ids") if isinstance(clause, dict) else None
            clause_text = clause.get("text") if isinstance(clause, dict) else None
            if (
                not isinstance(clause, dict)
                or clause_locator_source_record is None
                or not isinstance(span, dict)
                or not isinstance(span_evidence_id, str)
                or not isinstance(raw_source, str)
                or isinstance(start, bool) or not isinstance(start, int)
                or isinstance(end, bool) or not isinstance(end, int)
                or not 0 <= start < end <= len(raw_source)
                or not isinstance(span_text, str)
                or raw_source[start:end] != span_text
                or hashlib.sha256(raw_source.encode("utf-8")).hexdigest() != span.get("source_sha256")
                or not isinstance(clause_evidence_ids, list)
                or not clause_evidence_ids
                or any(not isinstance(value, str) or not value for value in clause_evidence_ids)
                or len(set(clause_evidence_ids)) != len(clause_evidence_ids)
                or span_evidence_id not in clause_evidence_ids
                or not isinstance(clause_text, str)
                or normalize_clause_literal(span_text) != normalize_clause_literal(clause_text)
            ):
                errors.append(f"{label}:clause_source_binding_invalid:{clause_id}")
                continue
            expected_evidence_ids.update(str(value) for value in clause_evidence_ids)
            if not set(clause_evidence_ids) <= set(evidence_by_id):
                errors.append(f"{label}:clause_references_unknown_evidence:{clause_id}")
                continue
            if not (set(evidence_ids) & set(clause_evidence_ids)):
                errors.append(f"{label}:instance_evidence_not_bound_to_clause:{clause_id}")
            if span_evidence_id not in evidence_ids:
                errors.append(f"{label}:clause_primary_span_evidence_not_cited:{clause_id}")
            full_source = clause.get("source_evidence_text")
            if full_source is not None and full_source != raw_source:
                errors.append(f"{label}:clause_evidence_text_mismatch:{clause_id}")
                continue
            expected_source_texts.append(
                full_source if isinstance(full_source, str) else span_text
            )
            literal_matches_span = (
                expected_fragment_binding is None
                and _literal_text_matches_source_span(text, raw_source, start, end)
            )
            if literal_matches_span and span_evidence_id in evidence_ids:
                text_is_source_backed = True
                binding_location = copy.deepcopy(
                    span.get("location")
                    or (evidence.get("location") if isinstance(evidence, dict) else None)
                    or clause.get("location")
                )
                binding_record = {
                    "clause_id": clause_id,
                    "evidence_id": span_evidence_id,
                    "start_offset": start,
                    "end_offset": end,
                    "source_sha256": span["source_sha256"],
                    "text": span_text,
                    "source_kind": evidence.get("kind") if isinstance(evidence, dict) else clause.get("source_kind"),
                    "location": binding_location,
                    **clause_locator_source_record,
                }
                table_index = binding_location.get("table_child_index") if isinstance(binding_location, dict) else None
                if (type(table_index) is int
                        and binding_record.get("source_kind") == "table_cell"):
                    binding_record["table_context_sha256"] = _source_table_context_sha256(
                        clause_source_evidence, table_index,
                    )
                instance_bindings.append({
                    **binding_record,
                })
        if not set(evidence_ids) <= expected_evidence_ids:
            errors.append(f"{label}:evidence_ids_not_supported_by_clause_sources")
        if not text_is_source_backed:
            errors.append(f"{label}:literal_not_backed_by_current_source")
        supplied_source_text = instance.get("source_text")
        expected_source_text = " | ".join(expected_source_texts)
        if supplied_source_text is not None and supplied_source_text != expected_source_text:
            errors.append(f"{label}:source_text_projection_mismatch")
        compatible_requirement = any(
            isinstance(requirement, dict)
            and instance_id in (requirement.get("field_instance_ids") or [])
            and requirement.get("role") == instance.get("role")
            and isinstance(requirement.get("properties"), dict)
            and (
                (
                    requirement["properties"].get("text") == text
                    and set(clause_ids) == set(requirement.get("clause_ids") or [])
                    and set(evidence_ids) == set(requirement.get("evidence_ids") or [])
                    and source_fragment_clause_ids == requirement.get("source_fragment_clause_ids")
                )
                or (
                    isinstance(requirement.get("source_scope"), dict)
                    and instance_id in (requirement.get("field_instance_ids") or [])
                    and bool(set(clause_ids) & set(
                        requirement["source_scope"].get("target_clause_ids") or []
                    ))
                )
            )
            for requirement in requirements
        )
        if not compatible_requirement:
            errors.append(f"{label}:no_matching_source_bound_requirement")
        if instance_bindings:
            bindings[instance_id] = instance_bindings
    scope_confirmations = extraction_manifest.get(VERIFIED_ORDERED_SCOPE_BINDINGS, {})
    if not isinstance(scope_confirmations, dict):
        errors.append("ordered_scope_confirmation_manifest_invalid")
        scope_confirmations = {}
    known_scoped_ids = [item["id"] for item in requirements
                        if isinstance(item, dict) and isinstance(item.get("id"), str)
                        and "source_scope" in item]
    if not scope_confirmations.keys() <= set(known_scoped_ids):
        errors.append("ordered_scope_confirmation_manifest_has_unbound_requirements")
    authoritative_scope_confirmations: dict[str, dict[str, Any]] = {}
    if scope_confirmations and not errors:
        # Reparse the exact bytes before treating a stored hash as authority.
        # The extraction engine reproduces the normative styles as well as
        # the selected cells in the separate target.
        from requirements_engine import reproduce_runtime_ordered_scope_confirmations
        live_errors, authoritative_scope_confirmations = reproduce_runtime_ordered_scope_confirmations(
            extraction_manifest, evidence_doc, clauses,
        )
        errors.extend(live_errors)
    current_authority_verified = not errors
    normative_by_id = {item["id"]: item for item in clauses
                       if isinstance(item, dict) and isinstance(item.get("id"), str)}
    structure_ids = {item["id"] for item in structure_clauses
                     if isinstance(item, dict) and isinstance(item.get("id"), str)}
    for requirement in requirements:
        if not isinstance(requirement, dict) or "source_scope" not in requirement:
            continue
        requirement_id = str(requirement.get("id") or "")
        role = str(requirement.get("role") or "")
        cited_ids = requirement.get("clause_ids") or []
        if not isinstance(cited_ids, list) or any(not isinstance(cid, str) for cid in cited_ids):
            errors.append(f"requirement:{requirement_id}:source_scope_citations_invalid")
            continue
        allowed_citations = set(cited_ids)
        scope = requirement.get("source_scope")
        confirmation = scope_confirmations.get(requirement_id)
        normative_clause = None
        field_list_clause_ids: list[str] = []
        if requirement_id in scope_confirmations:
            # Only a current, code-issued receipt may bridge normative
            # citations to a separate verified structural target.
            normative_clause = normative_by_id.get(cited_ids[0]) if len(cited_ids) == 1 else None
            if (not isinstance(confirmation, str) or not re.fullmatch(r"[0-9a-f]{64}", confirmation)
                    or not isinstance(manifest_structure_source, dict)
                    or spec.get("analysis_mode") != "llm_primary"
                    or spec.get("semantic_review_provenance_valid") is not True
                    or not current_authority_verified or known_scoped_ids.count(requirement_id) != 1
                    or normative_clause is None or cited_ids[0].startswith("STRUCT-")
                    or requirement.get("source_text") != normative_clause.get("text")
                    or requirement.get("evidence_ids") != normative_clause.get("evidence_ids")):
                errors.append(f"requirement:{requirement_id}:ordered_scope_confirmation_invalid_current_source")
                continue
            resolved = resolve_ordered_field_targets(normative_clause, combined_clauses, role)
            targets = resolved.get("target_clause_ids") or []
            if (resolved.get("status") != "resolved" or not targets
                    or not set(targets) <= structure_ids
                    or any(not value.startswith("STRUCT-") for value in targets)
                    or resolved.get("source_document") != manifest_structure_source.get("path")
                    or resolved.get("source_document_sha256") != manifest_structure_source.get("sha256")
                    or scope != {"kind": "explicit_clause_set", "anchor_clause_ids": [],
                                 "target_clause_ids": targets}):
                errors.append(f"requirement:{requirement_id}:ordered_scope_confirmation_invalid_current_target")
                continue
            authority = authoritative_scope_confirmations.get(requirement_id)
            if (authority is None
                    or authority["host"].get(SCOPED_EXISTING_BINDING) != confirmation):
                errors.append(f"requirement:{requirement_id}:ordered_scope_confirmation_digest_mismatch")
                continue
            field_list_clause_ids = resolved["field_list_clause_ids"]
            allowed_citations.update(targets)
        scope_errors, scope_projection = validate_source_scope_binding(
            scope, clauses_by_id.values(), cited_clause_ids=allowed_citations,
        )
        if scope_errors or scope_projection is None:
            errors.extend(
                f"requirement:{requirement_id}:{error}" for error in scope_errors
            )
            continue
        requested_instance_ids = requirement.get("field_instance_ids")
        if (not isinstance(requested_instance_ids, list) or not requested_instance_ids
                or any(not isinstance(value, str) or not value for value in requested_instance_ids)
                or len(requested_instance_ids) != len(set(requested_instance_ids))):
            errors.append(f"requirement:{requirement_id}:source_scope_field_instance_ids_required")
            continue
        selected_ids: set[str] = set()
        target_clause_id_set = set(scope_projection["target_clause_ids"])
        for target_clause_id in scope_projection["target_clause_ids"]:
            candidates = [
                instance for instance in instances
                if isinstance(instance, dict) and instance.get("role") == role
                and target_clause_id in set(instance.get("clause_ids") or [])
            ]
            if any(
                not set(instance.get("clause_ids") or []) <= target_clause_id_set
                for instance in candidates
            ):
                errors.append(
                    f"requirement:{requirement_id}:source_scope_target_instance_contains_unselected_clause:{target_clause_id}"
                )
            if len(candidates) != 1:
                errors.append(
                    f"requirement:{requirement_id}:source_scope_target_instance_count:"
                    f"{target_clause_id}:{len(candidates)}"
                )
                continue
            selected_ids.add(str(candidates[0].get("id")))
        if set(requested_instance_ids) != selected_ids:
            errors.append(f"requirement:{requirement_id}:source_scope_instance_projection_mismatch")
            if confirmation is not None:
                continue
        if confirmation is not None:
            instance_map = {item["id"]: item for item in instances
                            if isinstance(item, dict) and isinstance(item.get("id"), str)}
            if (not all(instance_id in bindings and instance_id in instance_map
                        for instance_id in requested_instance_ids)
                    or ordered_scope_binding_sha256(
                        requirement, normative_clause, manifest_structure_source,
                        scope_projection, field_list_clause_ids,
                        [instance_map[instance_id] for instance_id in requested_instance_ids],
                    ) != confirmation):
                errors.append(f"requirement:{requirement_id}:ordered_scope_confirmation_digest_mismatch")
                continue
        scope_digest_payload = {
            "source_scope": scope_projection,
            "source_document_sha256": manifest_source_sha256,
            "clause_artifact_sha256": clause_artifact_sha256,
            "document_evidence_artifact_sha256": document_evidence_artifact_sha256,
            "evidence_context_artifact_sha256": evidence_context_artifact_sha256,
            "target_source_document": (
                copy.deepcopy(manifest_structure_source)
                if any(str(value).startswith("STRUCT-")
                       for value in scope_projection["target_clause_ids"])
                else None
            ),
        }
        scope_receipt = {
            "source_scope_requirement_id": requirement_id,
            "source_scope_binding_sha256": sha256_json(scope_digest_payload),
            "source_scope_kind": scope_projection["kind"],
            "source_scope_target_clause_ids": list(scope_projection["target_clause_ids"]),
            "source_scope_source_document_sha256": manifest_source_sha256,
            "source_scope_target_document": (
                copy.deepcopy(manifest_structure_source)
                if any(str(value).startswith("STRUCT-")
                       for value in scope_projection["target_clause_ids"])
                else None
            ),
        }
        for instance_id in selected_ids:
            for binding in bindings.get(instance_id, []):
                binding.update(copy.deepcopy(scope_receipt))
                if confirmation is not None:
                    binding["verified_ordered_instance_sha256"] = sha256_json(instance_map[instance_id])
    return errors, bindings


def _content_instance_paragraphs(doc: Document) -> list[Paragraph]:
    """Return each body/header/footer paragraph once for instance matching."""
    paragraphs: list[Paragraph] = []
    seen: set[Any] = set()
    stories = [all_body_paragraphs(doc)]
    for section in doc.sections:
        stories.extend([
            all_story_paragraphs(section.header),
            all_story_paragraphs(section.first_page_header),
            all_story_paragraphs(section.even_page_header),
            all_story_paragraphs(section.footer),
            all_story_paragraphs(section.first_page_footer),
            all_story_paragraphs(section.even_page_footer),
        ])
    for story in stories:
        for paragraph in story:
            marker = paragraph._p
            if marker in seen:
                continue
            seen.add(marker)
            paragraphs.append(paragraph)
    return paragraphs


def _source_table_context_sha256(evidence: list[dict[str, Any]], table_index: int) -> str | None:
    """Hash the complete extracted text/coordinate projection of one table."""
    projection = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        if location.get("table_child_index") != table_index:
            continue
        row, column, paragraph = (
            location.get("row"), location.get("column"), location.get("paragraph"),
        )
        if not all(type(value) is int for value in (row, column, paragraph)):
            return None
        projection.append({
            "row": row, "column": column, "paragraph": paragraph,
            "text": str(item.get("text") or ""),
        })
    if not projection:
        return None
    projection.sort(key=lambda item: (item["row"], item["column"], item["paragraph"]))
    return sha256_json(projection)


def _paragraph_at_source_location(doc: Document, binding: dict[str, Any]) -> Paragraph | None:
    """Resolve an extracted source locator to one current DOCX paragraph."""
    location = binding.get("location")
    if not isinstance(location, dict):
        return None
    source_kind = binding.get("source_kind")
    part = location.get("part")
    body = doc._body

    if source_kind == "paragraph" and part == "document":
        child_index = location.get("child_index")
        children = list(body._element.iterchildren())
        if (isinstance(child_index, int) and not isinstance(child_index, bool)
                and 0 <= child_index < len(children)
                and children[child_index].tag == qn("w:p")):
            return Paragraph(children[child_index], body)
        return None

    if source_kind == "table_cell" and part == "document":
        indexes = tuple(location.get(key) for key in (
            "table_child_index", "row", "column", "paragraph",
        ))
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in indexes):
            return None
        table_index, row_index, column_index, paragraph_index = indexes
        children = list(body._element.iterchildren())
        if table_index >= len(children) or children[table_index].tag != qn("w:tbl"):
            return None
        table = Table(children[table_index], body)
        rows = children[table_index].findall(qn("w:tr"))
        if row_index >= len(rows):
            return None
        cells = rows[row_index].findall(qn("w:tc"))
        if column_index >= len(cells):
            return None
        paragraphs = cells[column_index].findall(qn("w:p"))
        if paragraph_index >= len(paragraphs):
            return None
        return Paragraph(paragraphs[paragraph_index], _Cell(cells[column_index], table))

    if source_kind == "header_footer" and isinstance(part, str):
        paragraph_index = location.get("paragraph")
        if isinstance(paragraph_index, bool) or not isinstance(paragraph_index, int) or paragraph_index < 0:
            return None
        for section in doc.sections:
            for story in (
                section.header, section.first_page_header, section.even_page_header,
                section.footer, section.first_page_footer, section.even_page_footer,
            ):
                if str(story.part.partname).lstrip("/") != part.lstrip("/"):
                    continue
                paragraphs = story._element.xpath(".//w:p")
                if paragraph_index < len(paragraphs):
                    return Paragraph(paragraphs[paragraph_index], story)
        return None

    if source_kind == "textbox" and part == "document":
        textbox_index = location.get("textbox")
        paragraph_index = location.get("paragraph")
        textboxes = doc._element.xpath(".//w:txbxContent")
        if (isinstance(textbox_index, bool) or not isinstance(textbox_index, int)
                or textbox_index < 0 or textbox_index >= len(textboxes)
                or isinstance(paragraph_index, bool) or not isinstance(paragraph_index, int)
                or paragraph_index < 0):
            return None
        paragraphs = textboxes[textbox_index].xpath(".//w:p")
        if paragraph_index < len(paragraphs):
            return Paragraph(paragraphs[paragraph_index], body)
    return None


def _validate_source_binding_paragraph(paragraph: Paragraph, binding: dict[str, Any]) -> None:
    """Require a source locator to identify one exact, unique span in its paragraph.

    Extraction offsets are relative to the trimmed paragraph text emitted by
    ``extract_document_evidence``. Paragraph-level style overrides must not
    proceed when the current target paragraph no longer matches that source or
    when the exact source literal occurs more than once in it.
    """
    source_text = paragraph.text.strip()
    source_sha256 = binding.get("source_sha256")
    start = binding.get("start_offset")
    end = binding.get("end_offset")
    literal = binding.get("text")
    if (
        not isinstance(source_sha256, str)
        or hashlib.sha256(source_text.encode("utf-8")).hexdigest() != source_sha256
    ):
        raise ValueError("source location paragraph does not match its bound evidence hash")
    if (
        not isinstance(literal, str) or not literal
        or isinstance(start, bool) or not isinstance(start, int)
        or isinstance(end, bool) or not isinstance(end, int)
        or not 0 <= start < end <= len(source_text)
        or source_text[start:end] != literal
    ):
        raise ValueError("source location offsets do not select the exact bound literal")
    occurrences: list[int] = []
    search_from = 0
    while True:
        position = source_text.find(literal, search_from)
        if position < 0:
            break
        occurrences.append(position)
        search_from = position + 1
    if occurrences != [start]:
        raise ValueError("source location literal is not unique within its target paragraph")


class _OrderedTargetAnchor(NamedTuple):
    paragraph: Paragraph
    table: Any
    cover_heading: Any
    cover_heading_sha256: str
    binding_sha256: str


def _ordered_scope_instance_ids(
    spec: dict[str, Any], source_bindings: dict[str, list[dict[str, Any]]],
) -> set[str]:
    ids = {
        instance_id for requirement in spec.get("requirements", [])
        if isinstance(requirement, dict) and isinstance(requirement.get("source_scope"), dict)
        and any(str(cid).startswith("STRUCT-") and cid not in (requirement.get("clause_ids") or [])
                for cid in requirement["source_scope"].get("target_clause_ids", []))
        for instance_id in (requirement.get("field_instance_ids") or [])
    }
    ids.update(instance_id for instance_id, bindings in source_bindings.items()
               if any(isinstance(binding, dict) and "verified_ordered_instance_sha256" in binding
                      for binding in bindings))
    return ids


def _ordered_cover_heading(doc: Document, table: Any) -> tuple[Any, str] | None:
    from requirements_engine import _text

    anchor = None
    for child in doc._body._element:
        if child is table:
            return anchor
        if child.tag == qn("w:p"):
            text = _text(child)
            has_boundary, section = source_ordered_section_boundary(text)
            if has_boundary:
                anchor = (child, hashlib.sha256(text.encode("utf-8")).hexdigest()) if section == "cover" else None
    return None


def _verified_ordered_target_anchors(
    doc: Document, spec: dict[str, Any], source_bindings: dict[str, list[dict[str, Any]]],
    target_source_path: Path | None, target_source_sha256: str | None,
    *, retained: dict[tuple[str, int], _OrderedTargetAnchor] | None = None,
) -> dict[tuple[str, int], _OrderedTargetAnchor]:
    """Capture exact XML objects before edits; then recheck attachment, scope and text."""
    ordered_ids = _ordered_scope_instance_ids(spec, source_bindings)
    raw_instances = spec.get("content_instances", spec.get("cover_field_instances", []))
    targets: dict[tuple[str, int], _OrderedTargetAnchor] = {}
    body = doc._body
    headings: dict[Any, tuple[Any, str] | None] = {}
    for instance_id in sorted(ordered_ids):
        instances = [item for item in raw_instances if isinstance(item, dict) and item.get("id") == instance_id]
        bindings = source_bindings.get(instance_id) or []
        if len(instances) != 1 or target_source_path is None or not target_source_sha256 or not bindings:
            raise ValueError(f"ordered scope requires the exact verified target: {instance_id}")
        for index, binding in enumerate(bindings):
            if (not isinstance(binding, dict) or not isinstance(binding.get("location"), dict)
                    or binding.get("source_kind") != "table_cell"
                    or binding.get("source_document") != str(target_source_path)
                    or binding.get("source_document_sha256") != target_source_sha256):
                raise ValueError(f"ordered scope requires the exact verified target: {instance_id}")
            if binding.get("verified_ordered_instance_sha256") != sha256_json(instances[0]):
                raise ValueError(f"ordered scope properties differ from verified source: {instance_id}")
            key = (instance_id, index)
            fingerprint = sha256_json(binding)
            current_binding = dict(binding)
            prior = retained.get(key) if retained is not None else None
            if retained is None:
                paragraph = _paragraph_at_source_location(doc, binding)
                if paragraph is None:
                    raise ValueError(f"ordered scope requires the exact verified target: {instance_id}")
                table = paragraph._p.getparent().getparent().getparent()
            else:
                if (prior is None or prior.binding_sha256 != fingerprint
                        or prior.table.getparent() is not body._element):
                    raise ValueError(f"ordered scope no longer resolves to the original cover paragraph: {instance_id}")
                table = prior.table
                current_binding["location"] = {
                    **binding["location"], "table_child_index": body._element.index(table),
                }
                paragraph = _paragraph_at_source_location(doc, current_binding)
                if paragraph is None or paragraph._p is not prior.paragraph._p:
                    raise ValueError(f"ordered scope no longer resolves to the original cover paragraph: {instance_id}")
            if table not in headings:
                headings[table] = _ordered_cover_heading(doc, table)
            heading = headings[table]
            if heading is None or (prior is not None and (
                heading[0] is not prior.cover_heading or heading[1] != prior.cover_heading_sha256
            )):
                raise ValueError(f"ordered scope no longer resolves to the original cover heading: {instance_id}")
            if (prior is None and binding.get("table_context_sha256") !=
                    _serialized_table_context_sha256(Table(table, body))):
                raise ValueError(f"ordered scope original cover table text disagrees with verified source: {instance_id}")
            _validate_source_binding_paragraph(paragraph, binding)
            targets[key] = _OrderedTargetAnchor(paragraph, table, *heading, fingerprint)
    if retained is not None and retained.keys() != targets.keys():
        raise ValueError("ordered scope retained target inventory differs from the verified bindings")
    return targets


def apply_content_instance_overrides(
    doc: Document, spec: dict[str, Any], mappings: dict[str, Any],
    source_bindings: dict[str, list[dict[str, Any]]],
    *, target_source_document: Path | None = None,
    source_paragraphs: list[Paragraph] | None = None,
    ordered_scope_anchors: dict[tuple[str, int], _OrderedTargetAnchor] | None = None,
) -> list[dict[str, Any]]:
    """Apply per-instance style overrides without merging literal text into roles.

    ``roles`` supplies the shared/default style. A content instance may add a
    narrower override to paragraphs proven by source locations. Legacy source
    records without a locator are accepted only when their literal is unique.
    Missing literals are reported as an auditable input/content gap, but are
    not synthesized: arbitrary labels and values must remain school-specific
    cover data rather than guessed DOCX content.
    """
    if "content_instances" in spec and "cover_field_instances" in spec:
        raise ValueError(
            "content_instances and cover_field_instances are mutually exclusive"
        )
    raw_instances = spec.get("content_instances", spec.get("cover_field_instances", []))
    if not isinstance(raw_instances, list) or not raw_instances:
        return []
    # Match against the source document's original paragraph elements. The
    # formatting pipeline may have inserted editable placeholders before this
    # point; those generated nodes cannot satisfy a source-bound literal.
    paragraphs = (
        source_paragraphs if source_paragraphs is not None
        else _content_instance_paragraphs(doc)
    )
    target_source_path = (
        target_source_document.expanduser().resolve()
        if isinstance(target_source_document, Path) else None
    )
    target_source_sha256 = None
    if target_source_path is not None:
        try:
            target_source_sha256 = hashlib.sha256(target_source_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError(f"cannot verify content-instance target source: {exc}") from exc

    def location_belongs_to_target(binding: dict[str, Any]) -> bool:
        binding_source = binding.get("source_document")
        if binding_source is None:
            # Keep strict behavior for legacy callers without file provenance;
            # their locator is treated as explicitly bound to the target.
            return True
        if not isinstance(binding_source, str) or not binding_source:
            raise ValueError("content-instance locator source document is malformed")
        if target_source_path is None:
            return False
        try:
            same_path = Path(binding_source).expanduser().resolve() == target_source_path
        except (OSError, RuntimeError, ValueError):
            return False
        if not same_path:
            return False
        expected_file_sha256 = binding.get("source_document_sha256")
        if (not isinstance(expected_file_sha256, str)
                or expected_file_sha256 != target_source_sha256):
            raise ValueError("content-instance target source bytes differ from locator source")
        return True

    # All scoped anchors are rechecked before the first write. Never switch a
    # source-bound cell to another paragraph because the text looks similar.
    ordered_targets = _verified_ordered_target_anchors(
        doc, spec, source_bindings, target_source_path, target_source_sha256,
        retained=ordered_scope_anchors,
    )
    ordered_instance_ids = {item[0] for item in ordered_targets}

    # Unlocated heading literals identify main-story headings, not identical
    # running heads, table examples, or field-cache text. Intersect with the
    # original source inventory below so generated paragraphs remain ineligible.
    from toc_refresh import toc_result_paragraphs
    body_heading_elements = {p._p for p in doc.paragraphs} - toc_result_paragraphs(doc)

    def literal_candidates(role: str, literal: str) -> list[Paragraph]:
        heading_role = role.startswith("heading_") or role in {
            "abstract_title_zh", "abstract_title_en", "bibliography_heading", "toc_title",
        }
        return [p for p in paragraphs if p.text == literal
                and (not heading_role or p._p in body_heading_elements)]

    records: list[dict[str, Any]] = []
    for instance in raw_instances:
        if not isinstance(instance, dict):
            continue
        instance_id = str(instance.get("id") or "")
        role = str(instance.get("role") or "")
        text = str(instance.get("text") or "")
        mapping = mappings.get(role) if isinstance(mappings, dict) else None
        style_properties = instance.get("style_properties")
        if not isinstance(style_properties, dict):
            style_properties = {}
        bindings = source_bindings.get(instance_id, [])
        matches: list[Paragraph] = []
        seen_paragraphs: set[Any] = set()
        binding_by_paragraph: dict[Any, dict[str, Any]] = {}
        for index, binding in enumerate(bindings):
            if not isinstance(binding, dict):
                raise ValueError(f"content instance {instance_id!r} has malformed source binding")
            fragment_text = binding.get("text")
            if not isinstance(fragment_text, str) or not fragment_text:
                raise ValueError(f"content instance {instance_id!r} source binding lacks exact text")
            target = ordered_targets.get((instance_id, index))
            if target is not None:
                paragraph = target.paragraph
            elif (isinstance(binding.get("location"), dict)
                    and location_belongs_to_target(binding)):
                paragraph = _paragraph_at_source_location(doc, binding)
                if paragraph is None:
                    raise ValueError(
                        f"content instance {instance_id!r} source location does not resolve to its literal"
                    )
                try:
                    _validate_source_binding_paragraph(paragraph, binding)
                except ValueError as exc:
                    raise ValueError(
                        f"content instance {instance_id!r} source location is not exact: {exc}"
                    ) from exc
            else:
                # A requirements-file locator proves the formatting rule, not
                # the paragraph index or full sentence in the target thesis.
                # Match its evidenced instance literal (e.g. "Abstract") while
                # retaining fragment matching for explicitly composed literals.
                target_literal = fragment_text
                if (binding.get("source_document") is not None
                        and not location_belongs_to_target(binding)
                        and text and text in fragment_text):
                    target_literal = text
                candidates = literal_candidates(role, target_literal)
                if len(candidates) > 1:
                    raise ValueError(
                        f"content instance {instance_id!r} has ambiguous unlocated source literal"
                    )
                paragraph = candidates[0] if candidates else None
            if paragraph is not None and paragraph._p not in seen_paragraphs:
                seen_paragraphs.add(paragraph._p)
                matches.append(paragraph)
                binding_by_paragraph[paragraph._p] = binding
        if not bindings:
            candidates = literal_candidates(role, text)
            if len(candidates) > 1:
                raise ValueError(f"content instance {instance_id!r} has ambiguous unbound literal")
            matches = candidates
        applied = 0
        target_locators: list[dict[str, Any]] = []
        for paragraph in matches:
            target_index = next((index for index, candidate in enumerate(paragraphs)
                                 if candidate._p is paragraph._p or candidate._p == paragraph._p), None)
            if target_index is not None:
                locator = {
                    "inventory_index": target_index,
                    "text": paragraph.text,
                    "text_sha256": hashlib.sha256(paragraph.text.encode("utf-8")).hexdigest(),
                }
                binding = binding_by_paragraph.get(paragraph._p)
                if isinstance(binding, dict) and isinstance(binding.get("location"), dict):
                    locator.update({
                        "source_location": copy.deepcopy(binding["location"]),
                        "source_kind": binding.get("source_kind"),
                        "table_context_sha256": binding.get("table_context_sha256"),
                    })
                target_locators.append(locator)
            if mapping and mapping.get("style_name") and paragraph.style.name != mapping["style_name"]:
                paragraph.style = mapping["style_name"]
            if style_properties:
                apply_direct_format(paragraph, style_properties)
            applied += 1
        if not matches:
            status = "not_present"
        elif style_properties:
            status = "applied"
        else:
            status = "shared_style_present"
        records.append({
            "instance_id": instance_id,
            "field_key": instance.get("field_key"),
            "role": role,
            "text": text,
            "style_properties": copy.deepcopy(style_properties),
            "source_bindings": copy.deepcopy(source_bindings.get(instance_id, [])),
            "target_locators": target_locators,
            "match_count": len(matches),
            "applied_count": applied,
            "binding_policy": (
                "verified_ordered_scope_exact_target_only" if instance_id in ordered_instance_ids
                else "source_file_bound_location_or_unique_target_literal"
            ),
            "status": status,
            "reason": ("literal content was matched and its instance style was applied"
                       if status == "applied" else
                       "literal content exists with the shared role style"
                       if status == "shared_style_present" else
                       "literal content was not present in the generated/source DOCX; no text was synthesized"),
        })
    return records


def _serialized_paragraph_instance_snapshot(
    paragraph: Paragraph, doc: Document, literal: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Read effective/direct formatting for the exact serialized literal target."""
    paragraph_text = paragraph.text
    if not isinstance(literal, str) or not literal or literal not in paragraph_text:
        return None, "target_literal_not_present_in_serialized_paragraph"
    if paragraph_text.count(literal) != 1:
        return None, "target_literal_not_unique_in_serialized_paragraph"
    result = style_snapshot(paragraph.style, doc)
    paragraph_format = paragraph.paragraph_format
    reverse_align = {value: key for key, value in ALIGN.items()}
    direct_paragraph = {
        "alignment": (reverse_align.get(paragraph_format.alignment)
                      if paragraph_format.alignment is not None else None),
        "first_line_indent_pt": paragraph_format.first_line_indent,
        "left_indent_pt": paragraph_format.left_indent,
        "right_indent_pt": paragraph_format.right_indent,
        "space_before_pt": paragraph_format.space_before,
        "space_after_pt": paragraph_format.space_after,
        "page_break_before": paragraph_format.page_break_before,
        "keep_with_next": paragraph_format.keep_with_next,
    }
    for key, value in direct_paragraph.items():
        if value is None:
            continue
        if key.endswith("_pt"):
            value = round(float(value.pt), 3)
        result["paragraph"][key] = value
    result["paragraph"]["line_spacing"] = declared_line_spacing(paragraph.style, doc, paragraph)

    start = paragraph_text.find(literal)
    end = start + len(literal)
    cursor = 0
    relevant_runs: list[Run] = []
    for run in _paragraph_runs_including_nested(paragraph):
        run_start, run_end = cursor, cursor + len(run.text)
        if run_start < end and run_end > start:
            relevant_runs.append(run)
        cursor = run_end
    if not relevant_runs:
        return None, "target_literal_has_no_serialized_text_runs"
    base_font = result.get("font", {})
    values_by_key: dict[str, list[Any]] = {key: [] for key in ("latin", "cjk", "size_pt", "bold", "italic", "color")}
    for run in relevant_runs:
        rpr = run._element.rPr
        rfonts = rpr.rFonts if rpr is not None else None
        direct = {
            "latin": run.font.name,
            "cjk": rfonts.get(qn("w:eastAsia")) if rfonts is not None else None,
            "size_pt": round(float(run.font.size.pt), 3) if run.font.size is not None else None,
            "bold": run.font.bold,
            "italic": run.font.italic,
            "color": first_fixed_rgb([rpr]),
        }
        for key, value in direct.items():
            direct_color = key == "color" and rpr is not None and rpr.find(qn("w:color")) is not None
            values_by_key[key].append(base_font.get(key) if value is None and not direct_color else value)
    for key, values in values_by_key.items():
        unique = list(dict.fromkeys(values))
        result["font"][key] = unique[0] if len(unique) == 1 else {"values": unique}
    return result, None


def _serialized_table_context_sha256(table: Any) -> str:
    """Hash table cell text and coordinates without depending on its body index."""
    projection: list[dict[str, Any]] = []
    for row_index, row in enumerate(table._tbl.findall(qn("w:tr"))):
        for column_index, cell in enumerate(row.findall(qn("w:tc"))):
            for paragraph_index, paragraph in enumerate(cell.findall(qn("w:p"))):
                text = "".join(node.text or "" for node in paragraph.iter(qn("w:t"))).strip()
                if not text:
                    continue
                projection.append({
                    "row": row_index, "column": column_index,
                    "paragraph": paragraph_index, "text": text,
                })
    projection.sort(key=lambda item: (item["row"], item["column"], item["paragraph"]))
    return sha256_json(projection)


def _paragraph_at_table_context_locator(
    doc: Document, location: dict[str, Any], expected_table_sha256: str,
) -> tuple[Paragraph | None, str | None]:
    """Resolve one cell by its full table text projection after serialization."""
    coordinates = tuple(location.get(key) for key in ("row", "column", "paragraph"))
    if any(type(value) is not int or value < 0 for value in coordinates):
        return None, "serialized_target_table_coordinates_invalid"
    candidates: list[Table] = []
    for child in list(doc._body._element.iterchildren()):
        if child.tag != qn("w:tbl"):
            continue
        table = Table(child, doc._body)
        if _serialized_table_context_sha256(table) == expected_table_sha256:
            candidates.append(table)
    if len(candidates) != 1:
        return None, (
            "serialized_target_table_missing" if not candidates
            else "serialized_target_table_ambiguous"
        )
    row_index, column_index, paragraph_index = coordinates
    rows = candidates[0]._tbl.findall(qn("w:tr"))
    if row_index >= len(rows):
        return None, "serialized_target_table_row_missing"
    cells = rows[row_index].findall(qn("w:tc"))
    if column_index >= len(cells):
        return None, "serialized_target_table_cell_missing"
    paragraphs = cells[column_index].findall(qn("w:p"))
    if paragraph_index >= len(paragraphs):
        return None, "serialized_target_table_paragraph_missing"
    return Paragraph(paragraphs[paragraph_index], _Cell(cells[column_index], candidates[0])), None


def audit_serialized_content_instance_targets(
    doc: Document, instance_audit: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Re-resolve source-bound targets after serialization and read their formatting."""
    paragraphs = _content_instance_paragraphs(doc)
    actual_by_instance: dict[str, dict[str, Any]] = {}
    locator_groups: dict[tuple[str, str], list[tuple[int, int, int]]] = {}
    stable_locator_keys: set[tuple[int, int]] = set()
    for record_index, record in enumerate(instance_audit):
        if not isinstance(record, dict):
            continue
        locators = record.get("target_locators") if isinstance(record.get("target_locators"), list) else []
        for locator_index, locator in enumerate(locators):
            if not isinstance(locator, dict):
                continue
            text, text_sha, inventory_index = (
                locator.get("text"), locator.get("text_sha256"), locator.get("inventory_index"),
            )
            if (isinstance(text, str) and text
                    and isinstance(text_sha, str)
                    and hashlib.sha256(text.encode("utf-8")).hexdigest() == text_sha
                    and type(inventory_index) is int and inventory_index >= 0):
                locator_groups.setdefault((text, text_sha), []).append(
                    (record_index, locator_index, inventory_index)
                )
                source_location = locator.get("source_location")
                table_sha256 = locator.get("table_context_sha256")
                if (isinstance(source_location, dict)
                        and type(source_location.get("table_child_index")) is int
                        and isinstance(table_sha256, str)
                        and re.fullmatch(r"[0-9a-f]{64}", table_sha256)):
                    stable_locator_keys.add((record_index, locator_index))
    # Review markers and scorecards may add paragraphs before source text. If
    # identical literals occur more than once, preserve their source order only
    # when every serialized occurrence is accounted for by one unique original
    # locator. An extra unbound duplicate makes the mapping ambiguous.
    resolved_locator_indexes: dict[tuple[int, int], int] = {}
    unresolved_locator_keys: dict[tuple[int, int], str] = {}
    for record_index, record in enumerate(instance_audit):
        if not isinstance(record, dict):
            continue
        locators = record.get("target_locators") if isinstance(record.get("target_locators"), list) else []
        for locator_index, locator in enumerate(locators):
            key = (record_index, locator_index)
            if key not in stable_locator_keys:
                continue
            selected, error = _paragraph_at_table_context_locator(
                doc, locator["source_location"], locator["table_context_sha256"],
            )
            if error or selected is None:
                unresolved_locator_keys[key] = error or "serialized_target_table_unresolved"
                continue
            serialized_index = next((index for index, paragraph in enumerate(paragraphs)
                                     if paragraph._p is selected._p or paragraph._p == selected._p), None)
            if serialized_index is None:
                unresolved_locator_keys[key] = "serialized_target_table_paragraph_not_in_inventory"
                continue
            resolved_locator_indexes[key] = serialized_index
    for key, locator_rows in locator_groups.items():
        locator_rows = [row for row in locator_rows if (row[0], row[1]) not in stable_locator_keys]
        if not locator_rows:
            continue
        candidate_indexes = [
            index for index, paragraph in enumerate(paragraphs)
            if paragraph.text == key[0]
            and hashlib.sha256(paragraph.text.encode("utf-8")).hexdigest() == key[1]
        ]
        original_indexes = [row[2] for row in locator_rows]
        if (candidate_indexes and len(candidate_indexes) == len(locator_rows)
                and len(set(original_indexes)) == len(original_indexes)):
            for row, candidate_index in zip(
                sorted(locator_rows, key=lambda item: item[2]), candidate_indexes,
            ):
                resolved_locator_indexes[(row[0], row[1])] = candidate_index
        else:
            error = "serialized_target_locator_missing" if not candidate_indexes else \
                "serialized_target_locator_ambiguous"
            for record_index, locator_index, _original_index in locator_rows:
                unresolved_locator_keys[(record_index, locator_index)] = error
    for record_index, record in enumerate(instance_audit):
        if not isinstance(record, dict):
            continue
        instance_id = str(record.get("instance_id") or "")
        locators = record.get("target_locators") if isinstance(record.get("target_locators"), list) else []
        observations: list[dict[str, Any]] = []
        errors: list[str] = []
        for locator_index, locator in enumerate(locators):
            if not isinstance(locator, dict):
                errors.append("serialized_target_locator_malformed")
                continue
            text = locator.get("text")
            text_sha = locator.get("text_sha256")
            original_index = locator.get("inventory_index")
            key = (record_index, locator_index)
            if key in unresolved_locator_keys:
                errors.append(unresolved_locator_keys[key])
                continue
            serialized_index = resolved_locator_indexes.get(key)
            if serialized_index is None or not 0 <= serialized_index < len(paragraphs):
                errors.append("serialized_target_locator_missing")
                continue
            selected = paragraphs[serialized_index]
            if (selected.text != text
                    or hashlib.sha256(selected.text.encode("utf-8")).hexdigest() != text_sha):
                errors.append("serialized_target_locator_projection_mismatch")
                continue
            actual, error = _serialized_paragraph_instance_snapshot(
                selected, doc, str(record.get("text") or ""),
            )
            if error:
                errors.append(error)
                continue
            observations.append({
                "inventory_index": original_index,
                "serialized_inventory_index": serialized_index,
                "paragraph_text_sha256": text_sha,
                "actual": actual,
                "verification_method": "serialized_docx_exact_content_instance",
            })
        record["serialized_target_observations"] = observations
        record["serialized_target_status"] = "verified" if observations and not errors else "unverified"
        if errors:
            record["serialized_target_errors"] = errors
        if observations and not errors:
            actual_by_instance[instance_id] = observations[0]["actual"]
    return actual_by_instance


def role_coverage(doc: Document, roles: dict[str, Any], mappings: dict[str, Any]) -> list[dict[str, Any]]:
    """Return an explicit required/present vs optional/not-applicable role matrix.

    Every backend-supported role declared by the format specification is
    required. Supported roles not declared by the specification are retained
    in the report as optional/not-applicable so a zero is never confused with
    successful coverage.
    """
    body = list(all_body_paragraphs(doc))
    stories = {
        "header": [p for section in doc.sections for story in
                   (section.header, section.first_page_header, section.even_page_header)
                   for p in all_story_paragraphs(story)],
        "footer": [p for section in doc.sections for story in
                   (section.footer, section.first_page_footer, section.even_page_footer)
                   for p in all_story_paragraphs(story)],
    }
    coverage = []
    for role in dict.fromkeys([*ROLE_STYLES, *roles]):
        declared = role in roles
        mapping = mappings.get(role)
        if not declared:
            coverage.append({"role": role, "expectation": "optional", "status": "not_applicable",
                             "present": False, "count": 0,
                             "reason": "the role is not declared by this format specification"})
            continue
        if mapping is None:
            coverage.append({"role": role, "expectation": "optional", "status": "not_applicable",
                             "present": False, "count": 0,
                             "reason": "the declared role is not executable by this backend"})
            continue
        paragraphs = stories.get(role, body)
        if role in {"header", "footer"}:
            # Header/footer content can be entirely fields; a styled story
            # paragraph is executable coverage even when visible text is empty.
            count = sum(1 for paragraph in paragraphs if paragraph.style.name == mapping["style_name"])
        elif role == "toc":
            # The TOC heading is structural chrome and is covered by toc_title.
            # Coverage for toc must come from the actual field paragraph; an
            # empty field is still executable content before Word refreshes its
            # cached entries.
            count = sum(1 for paragraph in paragraphs if has_toc_field(paragraph))
            # Preserve coverage for legacy/static documents that represent the
            # TOC as a styled placeholder rather than a Word field.  A real
            # field is authoritative and need not inherit the template's
            # heading style (converters commonly emit it as Normal).
            if not count:
                count = sum(1 for paragraph in paragraphs
                            if paragraph.style.name == mapping["style_name"]
                            and paragraph_has_role_content(paragraph))
        else:
            count = sum(1 for paragraph in paragraphs
                        if paragraph.style.name == mapping["style_name"] and paragraph_has_role_content(paragraph))
        detector = structural_detector(role)
        structural_count = sum(1 for paragraph in paragraphs if matches_structural_detector(paragraph, detector))
        failure_type = None
        evidence = []
        # Some rules (for example a global Latin font) legitimately declare
        # formatting for conditional roles such as footnotes, bibliography or
        # cover fields even when the particular thesis contains none.  The
        # registry distinguishes universally required content from conditional
        # content.  Conditional roles become required only when their structure
        # is actually observed in this document.
        required = bool(role_config(role).get("required_content")) or bool(structural_count)
        if not required and not count:
            coverage.append({"role": role, "expectation": "optional", "status": "not_applicable",
                             "present": False, "count": 0, "style": mapping["style_name"],
                             "structural_count": structural_count, "failure_type": None,
                             "evidence": [],
                             "reason": "the conditional role is declared but no matching content exists"})
            continue
        if not count:
            if structural_count:
                failure_type = "role_mapping_missing"
                evidence.append(f"{structural_count} paragraphs matched structural detector {detector}")
            else:
                failure_type = "content_missing"
        coverage.append({"role": role, "expectation": "required",
                         "status": "present" if count else "missing", "present": bool(count),
                         "count": count, "style": mapping["style_name"],
                         "structural_count": structural_count,
                         "failure_type": failure_type, "evidence": evidence})
    return coverage


def _drawing_relationship_ids(element: Any) -> list[str]:
    return [node.get(qn("r:embed")) for node in element.iter(qn("a:blip")) if node.get(qn("r:embed"))]


def _caption_number(text: str) -> str | None:
    match = re.match(r"^(?:图|表|Figure|Table)\s*([0-9]+(?:[.．-][0-9]+)*)", text.strip(), re.I)
    return match.group(1).replace("．", ".").replace("-", ".") if match else None


_CAPTION_PREFIX_SEPARATOR = re.compile(
    r"^((?:图|表|Figure|Table)\s*[0-9]+(?:[.．-][0-9]+)*)([\t \u00a0\u3000]+)(?=\S)",
    re.I,
)


def _replace_caption_separator_in_one_run(paragraph: Paragraph, start: int, end: int,
                                         replacement: str) -> bool:
    """Replace a caption separator only when its complete span belongs to one text run."""
    runs = list(paragraph.runs)
    if "".join(run.text or "" for run in runs) != paragraph.text:
        return False
    if any(node.tag not in {qn("w:pPr"), qn("w:r"), qn("w:bookmarkStart"),
                            qn("w:bookmarkEnd"), qn("w:proofErr")} for node in paragraph._p):
        return False
    for run in runs:
        if any(node.tag not in {qn("w:rPr"), qn("w:t")} for node in run._r):
            return False
    offset = 0
    for run in runs:
        value = run.text or ""
        run_start, run_end = offset, offset + len(value)
        if run_start <= start and end <= run_end:
            local_start, local_end = start - run_start, end - run_start
            run.text = value[:local_start] + replacement + value[local_end:]
            return True
        offset = run_end
    return False


def normalize_caption_separators(doc: Document, roles: dict[str, Any],
                                 mappings: dict[str, Any]) -> list[dict[str, Any]]:
    repairs: list[dict[str, Any]] = []
    for role in ("figure_caption", "table_caption"):
        role_spec = roles.get(role)
        if not isinstance(role_spec, dict) or not isinstance(role_spec.get("separator"), str):
            continue
        expected = role_spec["separator"]
        for paragraph in _role_paragraphs(doc, role, mappings):
            text = paragraph.text
            match = _CAPTION_PREFIX_SEPARATOR.match(text)
            if not match:
                continue
            actual = match.group(2)
            if actual == expected:
                continue
            if _replace_caption_separator_in_one_run(paragraph, match.start(2), match.end(2), expected):
                repairs.append({"role": role, "caption_number": _caption_number(text),
                                "before": text, "after": paragraph.text,
                                "expected_separator": expected, "actual_separator_before": actual,
                                "status": "normalized"})
            else:
                repairs.append({"role": role, "caption_number": _caption_number(text),
                                "before": text, "after": text,
                                "expected_separator": expected, "actual_separator_before": actual,
                                "status": "not_materialized",
                                "reason": "separator spans multiple runs or paragraph contains non-text XML"})
    return repairs


def audit_caption_separators(doc: Document, roles: dict[str, Any],
                             mappings: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for role in ("figure_caption", "table_caption"):
        role_spec = roles.get(role)
        if not isinstance(role_spec, dict) or not isinstance(role_spec.get("separator"), str):
            continue
        expected = role_spec["separator"]
        for index, paragraph in enumerate(_role_paragraphs(doc, role, mappings), 1):
            text = paragraph.text
            match = _CAPTION_PREFIX_SEPARATOR.match(text)
            if match and match.group(2) == expected:
                continue
            actual = match.group(2) if match else None
            findings.append({"role": role, "property": f"caption[{index}].separator",
                             "caption_number": _caption_number(text),
                             "template_value": actual, "required_value": expected,
                             "failure_type": "caption_separator_not_materialized",
                             "reason": ("caption label/title separator does not exactly match the source-bound role contract"
                                        if match else "caption label and title boundary could not be uniquely parsed")})
    return findings


def caption_separator_observations(doc: Document, roles: dict[str, Any],
                                   mappings: dict[str, Any]) -> list[dict[str, Any]]:
    observations = []
    for role in ("figure_caption", "table_caption"):
        role_spec = roles.get(role)
        if not isinstance(role_spec, dict) or not isinstance(role_spec.get("separator"), str):
            continue
        expected = role_spec["separator"]
        for index, paragraph in enumerate(_role_paragraphs(doc, role, mappings), 1):
            match = _CAPTION_PREFIX_SEPARATOR.match(paragraph.text)
            actual = match.group(2) if match else None
            observations.append({
                "role": role, "index": index, "caption_number": _caption_number(paragraph.text),
                "text": paragraph.text, "actual_separator": actual,
                "expected_separator": expected,
                "status": "passed" if actual == expected else "failed",
            })
    return observations


def _paragraph_for_element(doc: Document, element: Any) -> Paragraph | None:
    return next((paragraph for paragraph in doc.paragraphs
                 if paragraph._p is element or paragraph._p == element), None)


def _captioned_table_scope(doc: Document, mappings: dict[str, Any] | None,
                           caption_position: str | None) -> tuple[list[Table], list[dict[str, Any]], list[dict[str, Any]]]:
    """Select tables with one adjacent, structurally mapped table caption."""
    caption_style = (mappings or {}).get("table_caption", {}).get("style_name")
    if not caption_style or caption_position not in {"above", "below"}:
        return [], [{"role": "table", "property": "tables.scope", "failure_type": "table_scope_unresolved",
                     "reason": "captioned_tables scope requires a mapped style and source-resolved caption position"}], []
    children = list(doc._body._element)
    selected: list[Table] = []
    findings: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    for index, table in enumerate(doc.tables, 1):
        try:
            body_index = children.index(table._tbl)
        except ValueError:
            findings.append({"role": "table", "property": f"tables[{index}].scope",
                             "failure_type": "table_scope_unresolved", "reason": "table is not a top-level body child"})
            continue
        captions: list[Paragraph] = []
        for step in ((-1,) if caption_position == "above" else (1,)):
            cursor = body_index + step
            blanks = 0
            while 0 <= cursor < len(children):
                node = children[cursor]
                if node.tag != qn("w:p"):
                    break
                paragraph = _paragraph_for_element(doc, node)
                if paragraph is None:
                    break
                if not paragraph.text.strip() and not paragraph._p.xpath(".//w:drawing|.//m:oMath|.//w:br"):
                    blanks += 1
                    if blanks > 3:
                        break
                    cursor += step
                    continue
                if paragraph.style.name == caption_style and _caption_number(paragraph.text):
                    captions.append(paragraph)
                break
        unique = {paragraph._p for paragraph in captions}
        if len(unique) == 1:
            selected.append(table)
        elif len(unique) == 0:
            exclusions.append({"table_index": index,
                               "reason": "no mapped caption on the source-declared side"})
        else:
            findings.append({"role": "table", "property": f"tables[{index}].scope",
                             "failure_type": "table_scope_unresolved",
                             "template_value": len(unique), "required_value": "exactly one adjacent table caption",
                             "reason": "the source-bound table contract cannot select this table uniquely"})
    if not selected:
        findings.append({"role": "table", "property": "tables.scope",
                         "failure_type": "table_scope_unresolved",
                         "template_value": 0, "required_value": ">=1 uniquely captioned table",
                         "reason": "no table matches the compiled captioned_tables source scope"})
    return selected, findings, exclusions


def _review_table_execution_spec(
    doc: Document, spec: dict[str, Any], mappings: dict[str, Any],
    source_contract: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], set[str]]:
    """Withhold table mutation until the requested population is resolved.

    Layout/fill-in tables and unbound data tables are not an implicit all-table
    population. Keep the original requirements intact for unverified receipts;
    this projection is used by execution and serialized verification alike.
    """
    table_spec = copy.deepcopy(spec.get("tables", {}))
    if not table_spec:
        return table_spec, [], set()
    reason = None
    scope_findings = []
    if source_contract.get("status") == "blocked":
        reason = "The source table contract is blocked; no fallback table population was inferred."
    elif table_spec.get("scope") not in {"all_tables", "captioned_tables"}:
        reason = "The table requirement has no explicit resolved scope; source tables were preserved."
    elif table_spec.get("scope") == "captioned_tables":
        _selected, scope_findings, _excluded = _captioned_table_scope(
            doc, mappings, table_spec.get("caption_position"),
        )
        if scope_findings:
            reason = "The captioned table population is unresolved; source tables were preserved."
    if reason is None:
        return table_spec, [], set()
    requirements = [item for item in spec.get("requirements", [])
                    if isinstance(item, dict) and item.get("role") == "table"]
    identifiers = {item["id"] for item in requirements if item.get("id")}
    deferral = {
        "code": "table_scope_unresolved", "role": "table", "stage": "table_format",
        "severity": "warning", "blocking": False, "message": reason,
        "requirement_ids": sorted(identifiers),
        "clause_ids": sorted({cid for item in requirements for cid in item.get("clause_ids", [])}),
        "deferred_properties": table_spec,
        "source_contract_status": source_contract.get("status"),
        "scope_findings": copy.deepcopy(scope_findings),
    }
    return {}, [deferral], identifiers


def apply_drawing_line_box_safety(doc: Document) -> list[dict[str, Any]]:
    """Repair only observed restrictive exact inline lines, not rendered layout."""
    audit = []
    for index, paragraph in enumerate(all_body_paragraphs(doc), 1):
        if not has_drawing(paragraph):
            continue
        geometry = inline_drawing_geometry(paragraph._p)
        before = effective_line_spacing(paragraph._p, doc.styles._element)
        assessment = line_box_assessment(geometry, before)
        changed = assessment == "restrictive_exact"
        if changed:
            paragraph.paragraph_format.line_spacing = Twips(geometry["minimum_twips"])
            paragraph.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        audit.append({"paragraph_index": index, "drawing_extent_pt": geometry["height_pt"],
                      "geometry": geometry, "assessment_before": assessment,
                      "effective_line_spacing_before": before, "changed": changed,
                      "effective_line_spacing_after": effective_line_spacing(paragraph._p, doc.styles._element),
                      "rendered_verified": False})
    return audit


def audit_drawing_line_boxes(doc: Document) -> list[dict[str, Any]]:
    """Separate restrictive exact lines from unobservable geometry/spacing."""
    findings = []
    for index, paragraph in enumerate(all_body_paragraphs(doc), 1):
        if not has_drawing(paragraph):
            continue
        geometry = inline_drawing_geometry(paragraph._p)
        spacing = effective_line_spacing(paragraph._p, doc.styles._element)
        assessment = line_box_assessment(geometry, spacing)
        common = {"role": "objects", "property": f"drawings[{index}].line_box",
                  "geometry": geometry, "rendered_verified": False}
        if assessment == "unverified":
            findings.append({**common, "failure_type": "drawing_line_box_geometry_unverified",
                             "status": "unverified", "template_value": spacing,
                             "reason": "inline bounds or effective spacing are unobservable; no repair is authorized"})
        elif assessment == "restrictive_exact":
            findings.append({**common, "failure_type": "drawing_line_box_clips_object", "status": "failed",
                             "template_value": spacing,
                             "required_value": {"rule": "at_least", "minimum_pt": geometry["minimum_twips"] / 20.0},
                             "reason": "observed inline bounds exceed the fixed exact line height; rendered placement is unverified"})
    return findings


def reposition_captions(doc: Document, role: str, style_name: str, position: str) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
    """Bind and reposition captions using an explicit local object graph.

    Empty layout paragraphs are transparent.  A caption is moved only when a
    unique object group exists on one side; competing groups are retained as
    an auditable ambiguity rather than guessed.
    """
    moved = 0; issues = []; graph = []
    body = doc._body._element
    children = list(body)
    for i, child in enumerate(children):
        if child.tag != qn("w:p"): continue
        style = child.find(qn("w:pPr")); sid = None
        if style is not None:
            ps = style.find(qn("w:pStyle")); sid = ps.get(qn("w:val")) if ps is not None else None
        para = next((p for p in doc.paragraphs if p._p is child), None)
        if para is None or para.style.name != style_name: continue
        is_target = (lambda x: x.tag == qn("w:p") and bool(x.xpath(".//w:drawing"))) if role == "figure_caption" else (lambda x: x.tag == qn("w:tbl"))
        is_blank = lambda x: x.tag == qn("w:p") and not "".join(x.itertext()).strip() and not x.xpath(
            ".//w:drawing|.//m:oMath|.//w:br|.//w:sectPr")

        def group_on_side(step: int) -> tuple[list[Any], list[int]]:
            j = i + step; blanks = []
            while 0 <= j < len(children) and is_blank(children[j]) and len(blanks) < 3:
                blanks.append(j); j += step
            if not (0 <= j < len(children)) or not is_target(children[j]):
                return [], blanks
            group = [children[j]]
            # Consecutive image paragraphs form one multi-panel/combined figure.
            # Consecutive tables are retained too, but rejected below because a
            # single table caption cannot be bound to either one deterministically.
            k = j + step
            while 0 <= k < len(children) and is_target(children[k]):
                group.append(children[k]); k += step
            return sorted(group, key=lambda node: children.index(node)), blanks

        before, before_blanks = group_on_side(-1)
        after, after_blanks = group_on_side(1)
        candidates = [group for group in (before, after) if group]
        number = _caption_number(para.text)
        references = []
        if number:
            reference_re = re.compile(rf"(?:图|表|Figure|Table)\s*{re.escape(number)}(?:\D|$)", re.I)
            references = [index for index, p in enumerate(doc.paragraphs)
                          if p._p is not child and reference_re.search(p.text)]
        graph_item = {
            "role": role, "caption_node_id": f"body-child-{i}", "caption": para.text[:240],
            "caption_number": number, "requested_position": position,
            "before": [{"node_id": f"body-child-{children.index(node)}",
                        "relationship_ids": _drawing_relationship_ids(node)} for node in before],
            "after": [{"node_id": f"body-child-{children.index(node)}",
                       "relationship_ids": _drawing_relationship_ids(node)} for node in after],
            "blank_paragraphs_before": before_blanks, "blank_paragraphs_after": after_blanks,
            "references_in_text": references,
        }
        if len(candidates) != 1 or (role == "table_caption" and candidates and len(candidates[0]) != 1):
            graph_item.update({"status": "ambiguous", "confidence": 0.0})
            graph.append(graph_item)
            issues.append({"role": role, "property": "position", "failure_type": "needs_clarification",
                           "reason": "caption/object graph has zero or competing candidate groups; paragraph was not moved",
                           "caption_node_id": graph_item["caption_node_id"], "text": para.text[:120]})
            continue
        target_group = candidates[0]
        graph_item.update({"status": "bound", "confidence": 1.0,
                           "selected": [f"body-child-{children.index(node)}" for node in target_group]})
        graph.append(graph_item)
        first_target, last_target = target_group[0], target_group[-1]
        desired_anchor = last_target if position == "below" else first_target
        desired = children.index(desired_anchor) + (1 if position == "below" else 0)
        already = (position == "below" and i == children.index(last_target) + 1) or (
            position == "above" and i == children.index(first_target) - 1)
        if i != desired and not already:
            body.remove(child); idx_now = list(body).index(desired_anchor)
            body.insert(idx_now + (1 if position == "below" else 0), child); moved += 1
            children = list(body)
    return moved, issues, graph


def _border_node(container, side: str, width_pt: float | None) -> None:
    old = container.find(qn(f"w:{side}"))
    if old is not None: container.remove(old)
    node = OxmlElement(f"w:{side}")
    if width_pt is None or float(width_pt) <= 0:
        node.set(qn("w:val"), "nil")
    else:
        node.set(qn("w:val"), "single")
        node.set(qn("w:sz"), str(round(float(width_pt) * 8)))
        node.set(qn("w:space"), "0")
        node.set(qn("w:color"), "000000")
    container.append(node)


def apply_table_rules(doc: Document, table_spec: dict[str, Any],
                      mappings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply deterministic three-line-table and pagination controls."""
    counts = {"tables": 0, "rows_no_split": 0, "header_rows_repeated": 0,
              "ambiguous_header_declarations": 0,
              "explicit_borders_applied": 0, "continuation_contracts": 0,
              "selected_table_count": 0, "scope_findings": [], "scope_exclusions": []}
    if not table_spec: return counts
    scope_findings: list[dict[str, Any]] = []
    scope_exclusions: list[dict[str, Any]] = []
    tables = doc.tables
    if table_spec.get("scope") == "captioned_tables":
        tables, scope_findings, scope_exclusions = _captioned_table_scope(
            doc, mappings, table_spec.get("caption_position"),
        )
    explicit = table_spec.get("border_widths_pt") if isinstance(table_spec.get("border_widths_pt"), dict) else {}
    continuation = table_spec.get("continuation") if isinstance(table_spec.get("continuation"), dict) else {}
    border_map = {
        "top": "top", "bottom": "bottom", "left": "left", "right": "right",
        "inside_h": "insideH", "inside_v": "insideV",
    }
    for table in tables:
        counts["tables"] += 1
        if table_spec.get("style") == "three_line" or explicit:
            tblpr = table._tbl.tblPr
            borders = tblpr.find(qn("w:tblBorders"))
            if borders is None:
                borders = OxmlElement("w:tblBorders"); tblpr.append(borders)
            if table_spec.get("style") == "three_line":
                _border_node(borders, "top", float(table_spec.get("top_border_pt", 1.5)))
                _border_node(borders, "bottom", float(table_spec.get("bottom_border_pt", 1.5)))
                for side in ("left", "right", "insideV"):
                    _border_node(borders, side, None if table_spec.get("remove_vertical_borders", True) else 0.5)
                _border_node(borders, "insideH", None)
            for key, side in border_map.items():
                if key in explicit:
                    _border_node(borders, side, float(explicit[key]))
                    counts["explicit_borders_applied"] += 1
            header_width = explicit.get("header", table_spec.get("header_border_pt", .75))
            if table.rows:
                if table_spec.get("style") == "three_line":
                    # Direct cell borders override table-level nil edges. Clear
                    # those overrides, then add only the required header rule.
                    for row in table.rows:
                        for cell in row.cells:
                            tcpr = cell._tc.get_or_add_tcPr()
                            cell_borders = tcpr.find(qn("w:tcBorders"))
                            if cell_borders is not None:
                                tcpr.remove(cell_borders)
                for cell in table.rows[0].cells:
                    tcpr = cell._tc.get_or_add_tcPr()
                    cell_borders = tcpr.find(qn("w:tcBorders"))
                    if cell_borders is None:
                        cell_borders = OxmlElement("w:tcBorders"); tcpr.append(cell_borders)
                    if table_spec.get("style") == "three_line" or "header" in explicit:
                        _border_node(cell_borders, "bottom", float(header_width))
                        if "header" in explicit:
                            counts["explicit_borders_applied"] += 1
        for index, row in enumerate(table.rows):
            trpr = row._tr.get_or_add_trPr()
            cant = trpr.find(qn("w:cantSplit"))
            if table_spec.get("allow_row_split") is False:
                if cant is None: trpr.append(OxmlElement("w:cantSplit"))
                counts["rows_no_split"] += 1
            elif cant is not None:
                trpr.remove(cant)
            # Only the explicit table-level OOXML instruction enables the
            # automatic writer. Nested continuation rules require repeated
            # visible content but do not choose a Word/WPS implementation.
            if index == 0 and table_spec.get("repeat_header_row") is True:
                _top, _ignored, ambiguous = continuation_header_flags([row._tr])
                if ambiguous:
                    counts["ambiguous_header_declarations"] += 1
                    continue
                header = trpr.find(qn("w:tblHeader"))
                if header is None:
                    trpr.append(OxmlElement("w:tblHeader"))
                elif header.get(qn("w:val")) in {"0", "false", "off"}:
                    header.set(qn("w:val"), "1")
                counts["header_rows_repeated"] += 1
        if continuation:
            # The continuation contract is intentionally declarative.  Word
            # decides whether a table crosses a page. Nested visible rules
            # never write flags, fabricate a caption, or guess a page break.
            counts["continuation_contracts"] += 1
    counts["scope_findings"] = scope_findings
    counts["scope_exclusions"] = scope_exclusions
    counts["selected_table_count"] = len(tables)
    return counts


def apply_object_pagination(doc: Document, mappings: dict[str, Any], object_spec: dict[str, Any],
                            table_spec: dict[str, Any]) -> dict[str, int]:
    counts = {"figures_kept_with_captions": 0, "table_captions_kept_with_tables": 0}
    children = list(doc._body._element)
    paragraphs = {p._p: p for p in doc.paragraphs}
    figure_style = mappings.get("figure_caption", {}).get("style_name")
    table_style = mappings.get("table_caption", {}).get("style_name")
    for i, child in enumerate(children):
        if child.tag == qn("w:p") and child.xpath(".//w:drawing") and object_spec.get("keep_figure_with_caption"):
            next_node = children[i + 1] if i + 1 < len(children) else None
            next_para = paragraphs.get(next_node)
            if next_para is not None and figure_style and next_para.style.name == figure_style:
                paragraphs[child].paragraph_format.keep_with_next = True
                counts["figures_kept_with_captions"] += 1
        if child.tag == qn("w:p") and table_style and object_spec.get("keep_table_with_caption"):
            para = paragraphs.get(child)
            next_node = children[i + 1] if i + 1 < len(children) else None
            if para is not None and para.style.name == table_style and next_node is not None and next_node.tag == qn("w:tbl"):
                para.paragraph_format.keep_with_next = True
                counts["table_captions_kept_with_tables"] += 1
    return counts


def _is_structural_nonprose(paragraph: Paragraph, mappings: dict[str, Any]) -> bool:
    """Return whether a paragraph is a heading/caption rather than explanation."""
    for role in ("figure_caption", "table_caption", "heading_1", "heading_2", "heading_3",
                 "heading_4", "heading_acknowledgments", "heading_appendix",
                 "heading_conclusion", "heading_publications", "heading_references"):
        mapping = mappings.get(role, {})
        if mapping.get("style_name") == paragraph.style.name:
            return True
        detector = structural_detector(role)
        if detector and matches_structural_detector(paragraph, detector):
            return True
    return False


def audit_object_order_constraints(doc: Document, object_spec: dict[str, Any],
                                   mappings: dict[str, Any]) -> list[dict[str, Any]]:
    """Audit explicit prose-before-object contracts without inventing prose.

    The contract is deliberately structural: a non-empty prose paragraph must
    occur immediately before the object, ignoring blank layout paragraphs.  A
    caption, heading, another object, or missing paragraph is not silently
    reinterpreted as explanatory prose.
    """
    constraints = object_spec.get("order_constraints", []) if isinstance(object_spec, dict) else []
    if not isinstance(constraints, list):
        return []
    body_children = list(doc._body._element)
    paragraphs = {paragraph._p: paragraph for paragraph in doc.paragraphs}
    findings: list[dict[str, Any]] = []
    for ci, constraint in enumerate(constraints, 1):
        if not isinstance(constraint, dict) or constraint.get("preceding_prose_required") is not True:
            continue
        object_type = constraint.get("object_type")
        for target_index, child in enumerate(body_children):
            is_figure = child.tag == qn("w:p") and bool(child.xpath(".//w:drawing"))
            is_table = child.tag == qn("w:tbl")
            if (object_type == "figure" and not is_figure) or (object_type == "table" and not is_table):
                continue
            previous_text = None
            previous_kind = "missing"
            j = target_index - 1
            while j >= 0:
                previous = body_children[j]
                if previous.tag == qn("w:sectPr"):
                    j -= 1
                    continue
                if previous.tag == qn("w:tbl") or (previous.tag == qn("w:p") and previous.xpath(".//w:drawing")):
                    previous_kind = "object"
                    break
                paragraph = paragraphs.get(previous)
                if paragraph is None or not paragraph.text.strip():
                    j -= 1
                    continue
                previous_text = paragraph.text[:240]
                previous_kind = "structural" if _is_structural_nonprose(paragraph, mappings) else "prose"
                break
            if previous_kind != "prose":
                findings.append({
                    "role": "objects",
                    "property": f"order_constraints[{ci}].{object_type}.preceding_prose",
                    "template_value": {"previous_kind": previous_kind, "previous_text": previous_text},
                    "required_value": "non-empty explanatory prose paragraph immediately before object",
                    "failure_type": "object_order_violation",
                    "reason": "the document does not contain an unambiguous prose paragraph before this object; no text was synthesized",
                })
    return findings


def audit_table_rules(doc: Document, table_spec: dict[str, Any],
                      render_report: dict[str, Any] | None = None,
                      mappings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    findings = []
    if not table_spec: return findings
    explicit = table_spec.get("border_widths_pt") if isinstance(table_spec.get("border_widths_pt"), dict) else {}
    # Retain the caller signature; appendix/pagination evidence is never a
    # serialized structural finding here. The public diagnostic is separate.
    border_map = {
        "top": "top", "bottom": "bottom", "left": "left", "right": "right",
        "inside_h": "insideH", "inside_v": "insideV",
    }
    tables = doc.tables
    if table_spec.get("scope") == "captioned_tables":
        tables, scope_findings, _scope_exclusions = _captioned_table_scope(
            doc, mappings, table_spec.get("caption_position"),
        )
        findings.extend(scope_findings)
    for ti, table in enumerate(tables, 1):
        tblpr = table._tbl.tblPr; borders = tblpr.find(qn("w:tblBorders"))
        def border(side: str):
            return borders.find(qn(f"w:{side}")) if borders is not None else None
        def actual_width(node):
            if node is None or node.get(qn("w:val")) in {"nil", "none"}:
                return 0.0
            raw = node.get(qn("w:sz"))
            return round(float(raw) / 8, 3) if raw else None
        def border_matches(node, expected):
            actual = actual_width(node)
            return ((expected == 0 and actual == 0)
                    or (expected > 0 and actual is not None and abs(actual - float(expected)) <= .01
                        and node is not None and node.get(qn("w:val")) == "single"
                        and (table_spec.get("style") != "three_line" or (
                            node.get(qn("w:color"), "").upper() == "000000"
                            and all(node.get(qn(f"w:{key}")) is None
                                    for key in ("themeColor", "themeShade", "themeTint"))
                        ))))
        if table_spec.get("style") == "three_line":
            expected_sides = {
                "top": explicit.get("top", table_spec.get("top_border_pt", 1.5)),
                "bottom": explicit.get("bottom", table_spec.get("bottom_border_pt", 1.5)),
            }
            if table_spec.get("remove_vertical_borders", True):
                expected_sides.update({
                    "left": explicit.get("left", 0),
                    "right": explicit.get("right", 0),
                    "insideV": explicit.get("inside_v", 0),
                })
            for side, expected in expected_sides.items():
                node = border(side); actual = actual_width(node)
                if not border_matches(node, float(expected)):
                    findings.append({"role": "table", "property": f"tables[{ti}].{side}_border_pt",
                                     "template_value": actual, "required_value": expected})
            if "inside_h" in explicit:
                node = border("insideH")
                if not border_matches(node, float(explicit["inside_h"])):
                    findings.append({"role": "table", "property": f"tables[{ti}].insideH_border_pt",
                                     "template_value": actual_width(node), "required_value": explicit["inside_h"]})
        elif explicit:
            for key, side in border_map.items():
                if key not in explicit:
                    continue
                node = border(side)
                if not border_matches(node, float(explicit[key])):
                    findings.append({"role": "table", "property": f"tables[{ti}].{key}_border_pt",
                                     "template_value": actual_width(node), "required_value": explicit[key]})
        if table.rows and (table_spec.get("style") == "three_line" or "header" in explicit):
            expected_header = float(explicit.get("header", table_spec.get("header_border_pt", .75)))
            for ci, cell in enumerate(table.rows[0].cells, 1):
                tcpr = cell._tc.get_or_add_tcPr(); cell_borders = tcpr.find(qn("w:tcBorders"))
                node = cell_borders.find(qn("w:bottom")) if cell_borders is not None else None
                if not border_matches(node, expected_header):
                    findings.append({"role": "table", "property": f"tables[{ti}].header_cells[{ci}].bottom_border_pt",
                                     "template_value": actual_width(node), "required_value": expected_header})
        if table_spec.get("style") == "three_line":
            expected_header = float(explicit.get("header", table_spec.get("header_border_pt", .75)))
            for ri, row in enumerate(table.rows, 1):
                for ci, cell in enumerate(row.cells, 1):
                    tcpr = cell._tc.get_or_add_tcPr()
                    cell_borders = tcpr.find(qn("w:tcBorders"))
                    if cell_borders is None:
                        continue
                    for side in ("top", "bottom", "left", "right", "insideH", "insideV"):
                        node = cell_borders.find(qn(f"w:{side}"))
                        if node is None or actual_width(node) == 0:
                            continue
                        allowed_header_edge = (ri == 1 and side == "bottom"
                                               and border_matches(node, expected_header))
                        if not allowed_header_edge:
                            findings.append({
                                "role": "table",
                                "property": f"tables[{ti}].rows[{ri}].cells[{ci}].{side}_border_override_pt",
                                "template_value": actual_width(node),
                                "required_value": 0,
                                "failure_type": "three_line_table_cell_override",
                                "reason": "a direct cell border overrides the source-bound three-line table topology",
                            })
        for ri, row in enumerate(table.rows, 1):
            trpr = row._tr.get_or_add_trPr()
            if table_spec.get("allow_row_split") is False and trpr.find(qn("w:cantSplit")) is None:
                findings.append({"role": "table", "property": f"tables[{ti}].rows[{ri}].allow_split", "template_value": True, "required_value": False})
        if table_spec.get("repeat_header_row") is True:
            top, _ignored, ambiguous = continuation_header_flags([row._tr for row in table.rows])
            if not top or ambiguous:
                findings.append({"role": "table", "property": f"tables[{ti}].repeat_header", "template_value": False, "required_value": True})
    return findings


def table_border_observations(doc: Document, table_spec: dict[str, Any],
                              mappings: dict[str, Any] | None = None, *,
                              expected_table_indices: list[int] | None = None) -> dict[str, Any]:
    """Return actual serialized edge widths per selected table, independently of counters."""
    if not table_spec:
        return {"status": "not_applicable", "tables": [], "scope_findings": [],
                "scope_exclusions": []}
    tables = doc.tables
    scope_findings: list[dict[str, Any]] = []
    scope_exclusions: list[dict[str, Any]] = []
    if table_spec.get("scope") == "captioned_tables":
        tables, scope_findings, scope_exclusions = _captioned_table_scope(
            doc, mappings, table_spec.get("caption_position"),
        )

    def actual(node: Any) -> float | None:
        if node is None:
            return None
        if node.get(qn("w:val")) in {"nil", "none"}:
            return 0.0
        raw = node.get(qn("w:sz"))
        try:
            return round(float(raw) / 8, 3) if raw else None
        except (TypeError, ValueError):
            return None

    observations = []
    document_table_indices = {table._tbl: index for index, table in enumerate(doc.tables, 1)}
    selected_table_indices = [document_table_indices[table._tbl] for table in tables]
    # Review markers and scorecards add paragraphs, never tables. Preserve the
    # pre-marker population: a surviving subset cannot certify the lost tables.
    if expected_table_indices is not None and selected_table_indices != expected_table_indices:
        scope_findings.append({
            "role": "table", "property": "tables.scope",
            "failure_type": "table_scope_changed_after_review_markers",
            "expected_table_indices": expected_table_indices,
            "actual_table_indices": selected_table_indices,
            "reason": "the final captioned table population differs from the executed population",
        })
    children = list(doc._body._element)
    caption_style = (mappings or {}).get("table_caption", {}).get("style_name")
    for index, table in enumerate(tables, 1):
        tblpr = table._tbl.tblPr
        borders = tblpr.find(qn("w:tblBorders"))
        edges = {}
        for key, side in (("top", "top"), ("bottom", "bottom"), ("left", "left"),
                          ("right", "right"), ("inside_h", "insideH"), ("inside_v", "insideV")):
            node = borders.find(qn(f"w:{side}")) if borders is not None else None
            edges[key] = actual(node)
        header_widths = []
        if table.rows:
            for cell in table.rows[0].cells:
                tcpr = cell._tc.get_or_add_tcPr()
                cell_borders = tcpr.find(qn("w:tcBorders"))
                node = cell_borders.find(qn("w:bottom")) if cell_borders is not None else None
                header_widths.append(actual(node))
        edges["header"] = (header_widths[0] if header_widths and len(set(header_widths)) == 1
                            else header_widths if header_widths else None)
        cell_overrides = []
        for row_index, row in enumerate(table.rows, 1):
            for cell_index, cell in enumerate(row.cells, 1):
                tcpr = cell._tc.get_or_add_tcPr()
                cell_borders = tcpr.find(qn("w:tcBorders"))
                if cell_borders is None:
                    continue
                for side in ("top", "bottom", "left", "right", "insideH", "insideV"):
                    node = cell_borders.find(qn(f"w:{side}"))
                    width = actual(node)
                    if width not in (None, 0.0):
                        cell_overrides.append({"row": row_index, "cell": cell_index,
                                               "side": side, "width_pt": width})
        caption = None
        try:
            body_index = children.index(table._tbl)
            for step in (-1, 1):
                cursor = body_index + step
                while 0 <= cursor < len(children):
                    node = children[cursor]
                    if node.tag != qn("w:p"):
                        break
                    paragraph = _paragraph_for_element(doc, node)
                    if paragraph is None:
                        break
                    if not paragraph.text.strip():
                        cursor += step
                        continue
                    if caption_style and paragraph.style.name == caption_style:
                        caption = {"text": paragraph.text, "number": _caption_number(paragraph.text)}
                    break
        except ValueError:
            pass
        observations.append({"table_index_in_scope": index, "caption": caption,
                             "row_count": len(table.rows), "column_count": len(table.columns),
                             "border_widths_pt": edges,
                             "nonzero_direct_cell_border_overrides": cell_overrides})
    return {"status": "blocked" if scope_findings else "observed",
            "scope": table_spec.get("scope", "all_tables"),
            "table_count": len(observations), "tables": observations,
            "selected_table_indices": selected_table_indices,
            "scope_findings": scope_findings,
            "scope_exclusions": scope_exclusions}


def table_border_receipt_actuals(observations: dict[str, Any]) -> dict[str, Any]:
    rows = observations.get("tables", []) if isinstance(observations, dict) else []
    keys = sorted({key for row in rows for key in row.get("border_widths_pt", {})})
    actual: dict[str, Any] = {}
    for key in keys:
        values = [row.get("border_widths_pt", {}).get(key) for row in rows]
        actual[key] = values[0] if values and all(value == values[0] for value in values) else values
    return {"border_widths_pt": actual} if actual else {}


def _role_paragraphs(doc: Document, role: str, mappings: dict[str, Any]) -> list[Paragraph]:
    style = mappings.get(role, {}).get("style_name")
    candidate_styles = set(style_aliases(role))
    if style: candidate_styles.add(style)
    detector = structural_detector(role)
    if detector:
        return [p for p in doc.paragraphs if matches_structural_detector(p, detector)]
    return [p for p in doc.paragraphs if p.style.name in candidate_styles]


def _keyword_values(text: str, language: str) -> list[str]:
    payload = re.sub(r"^(?:关\s*键\s*词|key\s*words?)\s*[：:]\s*", "", text.strip(), flags=re.I)
    splitter = r"[，,；;]" if language == "zh" else r"[,;]"
    return [item.strip() for item in re.split(splitter, payload) if item.strip()]


def normalize_keyword_separators(
    doc: Document, constraints: dict[str, Any], mappings: dict[str, Any],
) -> list[dict[str, Any]]:
    """Normalize only keyword delimiters when the source list is unambiguous.

    The text of each keyword is preserved byte-for-byte; only recognized list
    separators change.  Runs are updated in-place by character offsets so
    paragraph/run formatting is retained.  If the paragraph contains non-text
    run content or the parsed values cannot be preserved exactly, leave it
    unchanged and let the deterministic audit fail closed.
    """
    expected_glyph = {
        ("zh", "chinese_comma"): "，",
        ("en", "english_comma"): ",",
        ("zh", "semicolon"): "；",
        ("en", "semicolon"): ";",
    }
    delimiter_pattern = re.compile(r"[，,；;]")
    repairs: list[dict[str, Any]] = []
    for key, role, language in (
        ("keywords_zh", "keywords_zh", "zh"),
        ("keywords_en", "keywords_en", "en"),
    ):
        rule = constraints.get(key, {})
        if not isinstance(rule, dict):
            continue
        target = expected_glyph.get((language, str(rule.get("separator") or "")))
        if target is None:
            continue
        for paragraph in _role_paragraphs(doc, role, mappings):
            runs = list(paragraph.runs)
            before = "".join(run.text or "" for run in runs)
            # Rewriting Run.text reconstructs the run's XML children. Refuse
            # paragraphs with hyperlinks, fields, tabs, breaks, drawings, or
            # other non-text nodes so a mechanical delimiter change cannot
            # erase or relocate semantic Word content.
            if before != paragraph.text:
                continue
            if any(
                child.tag not in {qn("w:pPr"), qn("w:r"), qn("w:bookmarkStart"),
                                  qn("w:bookmarkEnd"), qn("w:proofErr")}
                for child in paragraph._p
            ):
                continue
            if any(
                node.tag not in {qn("w:rPr"), qn("w:t")}
                for run in runs for node in run._r
            ):
                continue
            values_before = _keyword_values(before, language)
            if len(values_before) <= 1:
                continue
            after = delimiter_pattern.sub(target, before)
            if after == before:
                continue
            values_after = _keyword_values(after, language)
            if values_after != values_before:
                continue
            # A delimiter may not cross XML run boundaries after flattening;
            # replacements have equal code-point width, so offsets remain
            # stable and existing run properties survive.
            offset = 0
            for run in runs:
                value = run.text or ""
                end = offset + len(value)
                run.text = after[offset:end]
                offset = end
            if offset != len(after):
                # Defensive check: do not claim a repair if the run projection
                # did not cover the complete paragraph text.
                raise ValueError("keyword separator normalization lost paragraph text")
            repairs.append({
                "role": role,
                "expected_separator": rule.get("separator"),
                "separator_glyph": target,
                "before": before,
                "after": after,
                "keyword_values_preserved": True,
            })
    return repairs


def _section_paragraphs(doc: Document, heading_role: str, mappings: dict[str, Any]) -> list[Paragraph]:
    """Return body paragraphs belonging to each occurrence of a heading role."""
    paragraphs = list(doc.paragraphs)
    positions = {paragraph._p: index for index, paragraph in enumerate(paragraphs)}
    headings = _role_paragraphs(doc, heading_role, mappings)
    if not headings:
        return []
    heading_roles = (
        "heading_1", "heading_2", "heading_3", "heading_4", "heading_acknowledgments",
        "heading_appendix", "heading_conclusion", "heading_publications", "heading_references",
    )
    all_headings = {
        paragraph._p for role in heading_roles
        for paragraph in _role_paragraphs(doc, role, mappings)
    }
    result: list[Paragraph] = []
    for heading in headings:
        start = positions.get(heading._p)
        if start is None:
            continue
        end = min((positions[node] for node in all_headings
                   if node in positions and positions[node] > start), default=len(paragraphs))
        result.extend(paragraphs[start + 1:end])
    return result


def _content_metric(text: str, metric: str | None, language: str) -> int:
    """Count content with the explicitly declared unit.

    The old checker silently treated every ``max_chars`` value as a
    whitespace-stripped code-point count.  That made a Chinese ``字`` rule,
    an English ``words`` rule, and a mixed-language Unicode rule appear
    interchangeable.  The contract now names the metric and this helper is
    the single implementation used by output audits and receipts.
    """
    normalized = re.sub(r"\s+", "", str(text or ""))
    if metric == "words":
        return len(re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", str(text or "")))
    if metric == "cjk_characters":
        return len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", normalized))
    return len(normalized)


def _abstract_has_embedded_object(paragraphs: list[Paragraph], object_kind: str) -> bool:
    """Detect objects physically embedded in the selected abstract paragraphs."""
    if object_kind == "figures":
        return any(p._p.xpath(".//w:drawing | .//wp:inline | .//wp:anchor") for p in paragraphs)
    if object_kind == "tables":
        return any(p._p.xpath("ancestor::w:tbl") for p in paragraphs)
    return False


def _document_has_comments(doc: Document) -> bool:
    """Return whether the package contains a Word comments part."""
    return any(str(getattr(part, "partname", "")).endswith("comments.xml")
               for part in getattr(doc.part.package, "parts", []))


def manual_review_constraint_items(constraints: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe only unresolved targets that no semantic reviewer can infer.

    These are deliberately derived from the current format spec rather than
    being a global list of clause IDs.  The resulting visible markers are
    therefore tied to this run's actual constraints and cannot silently
    migrate to another school or source.
    """
    items: list[dict[str, Any]] = []
    for key in ("abstract_zh", "abstract_en"):
        rule = constraints.get(key, {})
        if not isinstance(rule, dict):
            continue
        if rule.get("target") == "unresolved":
            items.append({
                "source_type": "format_constraint",
                "category": "runtime_manual_unverifiable",
                "source_text": f"{key}.target",
                "reason": "摘要语言目标仍未由确定性规则解析。",
                "action": "请人工确认目标语言和适用条款，再回填并重跑提交模式。",
                "clause_ids": [], "requirement_ids": [], "question_ids": [], "evidence_ids": [],
                "original_blocking": True,
            })
    return items


def _source_scoped_receipt_roles(requirements: list[Any]) -> set[str]:
    """Include roles backed by explicit source-bound content instances in receipts."""
    result: set[str] = set()
    for item in requirements:
        if (isinstance(item, dict)
                and isinstance(item.get("source_scope"), dict)
                and isinstance(item.get("field_instance_ids"), list)
                and item["field_instance_ids"]
                and isinstance(item.get("role"), str)
                and item["role"]):
            result.add(item["role"])
    return result


def current_expected_property_receipt_ids(doc: Any, spec: dict[str, Any], mappings: dict[str, Any]) -> set[str]:
    """Reconstruct receipt identities from current requirements, not a report."""
    coverage = role_coverage(doc, spec.get("roles", {}), mappings)
    applicable = {item["role"] for item in coverage
                  if item.get("status") == "present" or item.get("expectation") == "required"}
    for key, role in (("page", "page"), ("tables", "table"), ("objects", "objects"),
                      ("document_structure", "document_structure"), ("appendices", "appendices"),
                      ("equations", "equations"), ("cover", "cover"), ("declarations", "declarations")):
        if spec.get(key):
            applicable.add(role)
    if spec.get("content_constraints") or spec.get("conditional_constraints"):
        applicable.update({"content_constraints", "conditional_constraints"})
    requirements = []
    for source in spec.get("requirements", []):
        if not isinstance(source, dict):
            raise ValueError("current requirement inventory is invalid")
        item = copy.deepcopy(source)
        mapping = mappings.get(item.get("role"))
        if mapping and isinstance(item.get("properties"), dict):
            item["properties"] = normalized_expected(doc.styles[mapping["style_name"]], item["properties"])
        requirements.append(item)
    applicable.update(_source_scoped_receipt_roles(requirements))
    return expected_receipt_ids(requirements, applicable_roles=applicable)


def build_semantic_content_checks(
    doc: Document,
    spec: dict[str, Any],
    constraints: dict[str, Any],
    mappings: dict[str, Any],
) -> list[dict[str, Any]]:
    """Compile evidence-bound abstract checks for a read-only native reviewer."""
    checks: list[dict[str, Any]] = []
    semantic_properties = (
        "require_third_person", "third_person_guidance", "required_sections",
        "quality_guidance", "prohibit_commentary",
    )
    for key, role in (("abstract_zh", "abstract_body_zh"), ("abstract_en", "abstract_body_en")):
        rule = constraints.get(key, {})
        if not isinstance(rule, dict) or rule.get("target") == "unresolved":
            continue
        paragraphs = _role_paragraphs(doc, role, mappings)
        document_text = "\n".join(paragraph.text for paragraph in paragraphs).strip()
        if not document_text:
            continue
        relevant: list[dict[str, Any]] = []
        for requirement in spec.get("requirements", []):
            if not isinstance(requirement, dict) or requirement.get("role") != "content_constraints":
                continue
            properties = requirement.get("properties")
            scoped = properties.get(key) if isinstance(properties, dict) else None
            if not isinstance(scoped, dict):
                continue
            if not any(name in scoped for name in semantic_properties) and not any(
                kind in {"chemical_equations", "nonpublic_symbols_and_terminology"}
                for kind in (scoped.get("prohibited_objects") or [])
            ):
                continue
            relevant.append({
                "requirement_id": requirement.get("id"),
                "clause_ids": list(requirement.get("clause_ids") or []),
                "evidence_ids": list(requirement.get("evidence_ids") or []),
                "source_text": requirement.get("source_text"),
                "properties": copy.deepcopy(scoped),
            })
        source_by_clause = {
            str(item.get("clause_id")): item
            for item in spec.get("clause_compliance", [])
            if isinstance(item, dict) and item.get("clause_id")
        }
        source_by_requirement = {
            str(item.get("id")): item
            for item in spec.get("requirements", [])
            if isinstance(item, dict) and item.get("id")
        }
        evidence_records: list[dict[str, Any]] = []
        for requirement in relevant:
            for clause_id in requirement["clause_ids"]:
                record = source_by_clause.get(str(clause_id), {})
                evidence_records.append({
                    "clause_id": clause_id,
                    "requirement_id": requirement["requirement_id"],
                    "evidence_ids": requirement["evidence_ids"],
                    "source_text": requirement["source_text"],
                    "source_reason": record.get("reason"),
                    "requirement_reason": source_by_requirement.get(
                        str(requirement["requirement_id"]), {}
                    ).get("reason"),
                })
        for property_name in semantic_properties:
            value = rule.get(property_name)
            if not value:
                continue
            checks.append({
                "check_id": f"{key}.{property_name}",
                "role": role,
                "property": property_name,
                "rule": copy.deepcopy(value),
                "document_text": document_text,
                "source_requirements": [
                    item for item in relevant
                    if property_name in item["properties"]
                ],
                "source_evidence": evidence_records,
            })
        prohibited = rule.get("prohibited_objects", [])
        if isinstance(prohibited, list):
            for kind in prohibited:
                if kind not in {"chemical_equations", "nonpublic_symbols_and_terminology"}:
                    continue
                checks.append({
                    "check_id": f"{key}.prohibited_objects.{kind}",
                    "role": role,
                    "property": f"prohibited_objects.{kind}",
                    "rule": kind,
                    "document_text": document_text,
                    "source_requirements": [
                        item for item in relevant
                        if kind in (item["properties"].get("prohibited_objects") or [])
                    ],
                    "source_evidence": evidence_records,
                })
    return checks


def semantic_content_review_items(
    review: dict[str, Any], checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Red-mark only semantic checks the declared reviewer cannot resolve."""
    checks_by_id = {str(item["check_id"]): item for item in checks}
    items: list[dict[str, Any]] = []
    for result in review.get("results", []) if isinstance(review.get("results"), list) else []:
        if not isinstance(result, dict) or result.get("verdict") != "uncertain":
            continue
        check = checks_by_id.get(str(result.get("check_id")))
        if check is None:
            raise ValueError(f"semantic review result has no current check: {result.get('check_id')}")
        requirements = check.get("source_requirements", [])
        clause_ids = sorted({
            str(value) for item in requirements if isinstance(item, dict)
            for value in item.get("clause_ids", []) if value
        })
        requirement_ids = sorted({
            str(item.get("requirement_id")) for item in requirements
            if isinstance(item, dict) and item.get("requirement_id")
        })
        evidence_ids = sorted({
            str(value) for item in requirements if isinstance(item, dict)
            for value in item.get("evidence_ids", []) if value
        })
        source_texts = sorted({
            str(item.get("source_text")).strip()
            for item in requirements
            if isinstance(item, dict) and isinstance(item.get("source_text"), str)
            and item.get("source_text").strip()
        })
        check_id = str(result["check_id"])
        if not clause_ids or not evidence_ids or not source_texts:
            raise ValueError(
                f"semantic review check lacks run-bound clause/evidence/source context: {check_id}"
            )
        source_code = f"semantic_review:{check_id}"
        verdict = str(result.get("verdict"))
        quotes = result.get("evidence_quotes") or []
        current_session = review.get("review_mode") == "current_session"
        reviewer_label = "当前会话 Agent" if current_session else "原生宿主 Agent"
        items.append({
            "source_type": "current_session_semantic_review" if current_session else "native_semantic_review",
            "source_code": source_code,
            "source_codes": [source_code],
            "category": "semantic_content_review",
            "clause_ids": clause_ids,
            "requirement_ids": requirement_ids,
            "question_ids": [],
            "evidence_ids": evidence_ids,
            "source_text": "\n".join(source_texts),
            "reason": (
                f"{reviewer_label}判定 {verdict}：{result.get('rationale')}；"
                f"原文证据：{' / '.join(str(value) for value in quotes)}"
            ),
            "action": (
                "请依据原条款人工修改摘要内容后重新运行；系统不会自动改写论文正文。"
                if verdict == "noncompliant" else
                f"{reviewer_label}无法可靠判断此项；请人工对照权威条款核实后重新运行。"
            ),
            "placeholder_text": f"【待人工处理：{check_id}】",
            "original_blocking": True,
            "release_gate": True,
        })
    return items


def semantic_content_review_findings(
    review: dict[str, Any], checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep confident semantic violations as findings, not human TODO markers."""
    checks_by_id = {str(item["check_id"]): item for item in checks}
    findings: list[dict[str, Any]] = []
    for result in review.get("results", []) if isinstance(review.get("results"), list) else []:
        if not isinstance(result, dict) or result.get("verdict") != "noncompliant":
            continue
        check = checks_by_id.get(str(result.get("check_id")))
        if check is None:
            raise ValueError(f"semantic review result has no current check: {result.get('check_id')}")
        requirements = check.get("source_requirements", [])
        current_session = review.get("review_mode") == "current_session"
        findings.append({
            "role": "content_constraints",
            "property": f"{result['check_id']}.semantic_compliance",
            "template_value": "noncompliant",
            "required_value": "satisfied",
            "failure_type": ("current_session_semantic_noncompliance" if current_session
                              else "native_semantic_noncompliance"),
            "reason": str(result.get("rationale") or "当前文本未满足绑定的语义约束。"),
            "evidence_quotes": list(result.get("evidence_quotes") or []),
            "clause_ids": sorted({
                str(value) for item in requirements if isinstance(item, dict)
                for value in item.get("clause_ids", []) if value
            }),
            "requirement_ids": sorted({
                str(item.get("requirement_id")) for item in requirements
                if isinstance(item, dict) and item.get("requirement_id")
            }),
            "verification": "current_session_semantic" if current_session else "native_semantic",
        })
    return findings


def manual_review_validation_items(
    findings: list[dict[str, Any]], spec: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Convert post-application findings into explicit draft-only review items.

    Only checks explicitly requiring a human semantic decision become red
    markers. Deterministic and confidently detected failures remain in the
    validation report and keep format/submission gates closed.
    """
    items: list[dict[str, Any]] = []
    for finding in findings:
        if not isinstance(finding, dict) or finding.get("verification") != "human_decision":
            continue
        fingerprint = hashlib.sha256(
            json.dumps(finding, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:16]
        role = str(finding.get("role") or "document")
        property_name = str(finding.get("property") or finding.get("failure_type") or "validation")
        reason = str(finding.get("reason") or "该项未通过当前运行的确定性后验检查。")
        actual = finding.get("template_value")
        expected = finding.get("required_value")
        declared_properties = finding.get("declared_by")
        property_roots = (
            [str(value) for value in declared_properties if value]
            if isinstance(declared_properties, list) and declared_properties
            else [property_name.split(".", 1)[0].split("[", 1)[0]]
        )
        requirements = [
            item for item in (spec or {}).get("requirements", [])
            if isinstance(item, dict)
            and item.get("role") == "content_constraints"
            and isinstance(item.get("properties"), dict)
            and any(root in item["properties"] for root in property_roots)
        ]
        clause_ids = sorted({
            str(value) for item in requirements
            for value in item.get("clause_ids", []) if value
        })
        requirement_ids = sorted({
            str(item.get("id")) for item in requirements if item.get("id")
        })
        evidence_ids = sorted({
            str(value) for item in requirements
            for value in item.get("evidence_ids", []) if value
        })
        source_texts = sorted({
            str(item.get("source_text")).strip()
            for item in requirements
            if isinstance(item.get("source_text"), str) and item["source_text"].strip()
        })
        if not clause_ids or not evidence_ids or not source_texts:
            raise ValueError(
                "human-decision marker lacks run-bound source context: "
                f"{role}.{property_name}"
            )
        source_text = "\n".join(source_texts)
        if actual is not None or expected is not None:
            reason += f"（实际={actual!r}；要求={expected!r}）"
        items.append({
            "source_type": "human_semantic_verification",
            "source_code": f"validation_finding:{fingerprint}",
            "source_codes": [f"validation_finding:{fingerprint}"],
            "category": "semantic_content_review",
            "clause_ids": clause_ids,
            "requirement_ids": requirement_ids,
            "question_ids": [],
            "evidence_ids": evidence_ids,
            "source_text": source_text,
            "reason": reason,
            "action": "请人工核对该项；修正源文档或格式规则后，以 submission 模式重新开始一轮新运行。",
            "placeholder_text": f"【待人工处理：{role}.{property_name}】",
            "original_blocking": True,
            "release_gate": True,
        })
    return items


def manual_review_receipt_items(
    receipts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Property receipts are deterministic diagnostics, never human markers."""
    del receipts
    return []


def audit_content_constraints(doc: Document, constraints: dict[str, Any], mappings: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    positions = {p._p: i for i, p in enumerate(doc.paragraphs)}
    for key, role, language in (("abstract_zh", "abstract_body_zh", "zh"), ("abstract_en", "abstract_body_en", "en")):
        rule = constraints.get(key, {})
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = "".join(p.text.strip() for p in paragraphs)
        if rule.get("required") and not text:
            findings.append({"role": "content_constraints", "property": f"{key}.required", "template_value": False, "required_value": True})
        default_metric = "words" if key == "abstract_en" else "unicode_codepoints"
        metric = rule.get("length_metric", default_metric)
        actual_length = _content_metric(text, metric, language)
        if rule.get("min_chars") is not None and actual_length < int(rule["min_chars"]):
            findings.append({"role": "content_constraints", "property": f"{key}.min_chars", "template_value": actual_length, "required_value": rule["min_chars"], "metric": metric})
        if rule.get("max_chars") is not None and actual_length > int(rule["max_chars"]):
            findings.append({"role": "content_constraints", "property": f"{key}.max_chars", "template_value": actual_length, "required_value": rule["max_chars"], "metric": metric})
        if rule.get("min_words") is not None:
            actual_words = _content_metric(text, rule.get("length_metric", "words"), language)
            if actual_words < int(rule["min_words"]):
                findings.append({"role": "content_constraints", "property": f"{key}.min_words", "template_value": actual_words, "required_value": rule["min_words"], "metric": rule.get("length_metric", "words")})
        if rule.get("max_words") is not None:
            actual_words = _content_metric(text, rule.get("length_metric", "words"), language)
            if actual_words > int(rule["max_words"]):
                findings.append({"role": "content_constraints", "property": f"{key}.max_words", "template_value": actual_words, "required_value": rule["max_words"], "metric": rule.get("length_metric", "words")})
        if rule.get("target") and rule.get("target") != key:
            findings.append({"role": "content_constraints", "property": f"{key}.target", "template_value": key, "required_value": rule["target"]})
        if rule.get("prohibit_comments"):
            if _document_has_comments(doc):
                findings.append({"role": "content_constraints", "property": f"{key}.prohibit_comments", "template_value": True, "required_value": False})
        for object_kind in rule.get("prohibited_objects", []) if isinstance(rule.get("prohibited_objects"), list) else []:
            if object_kind in {"figures", "tables"} and _abstract_has_embedded_object(paragraphs, object_kind):
                findings.append({"role": "content_constraints", "property": f"{key}.prohibited_objects.{object_kind}", "template_value": True, "required_value": False})
    acknowledgments = constraints.get("acknowledgments", {})
    if isinstance(acknowledgments, dict) and acknowledgments.get("max_chars") is not None:
        section = _section_paragraphs(doc, "heading_acknowledgments", mappings)
        text = "".join(paragraph.text.strip() for paragraph in section)
        actual_chars = len(re.sub(r"\s+", "", text))
        if section and actual_chars > int(acknowledgments["max_chars"]):
            findings.append({"role": "content_constraints", "property": "acknowledgments.max_chars",
                             "template_value": actual_chars, "required_value": acknowledgments["max_chars"]})
    keyword_counts: dict[str, int] = {}
    for key, role, language in (("keywords_zh", "keywords_zh", "zh"), ("keywords_en", "keywords_en", "en")):
        rule = constraints.get(key, {})
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = " ".join(p.text.strip() for p in paragraphs)
        values = _keyword_values(text, language) if text else []
        keyword_counts[key] = len(values)
        if rule.get("required") and not values:
            findings.append({"role": "content_constraints", "property": f"{key}.required", "template_value": False, "required_value": True})
        for bound, op in (("min_count", lambda n, v: n < v), ("max_count", lambda n, v: n > v)):
            if rule.get(bound) is not None and op(len(values), int(rule[bound])):
                findings.append({"role": "content_constraints", "property": f"{key}.{bound}", "template_value": len(values), "required_value": rule[bound]})
        expected_sep = rule.get("separator")
        payload = re.sub(r"^(?:关\s*键\s*词|key\s*words?)\s*[：:]\s*", "", text, flags=re.I)
        if len(values) > 1 and expected_sep:
            expected_glyph = {
                ("zh", "chinese_comma"): "，",
                ("en", "english_comma"): ",",
                ("zh", "semicolon"): "；",
                ("en", "semicolon"): ";",
            }.get((language, str(expected_sep)))
            delimiters = re.findall(r"[，,；;]", payload)
            if expected_glyph is None or not delimiters or any(
                delimiter != expected_glyph for delimiter in delimiters
            ):
                findings.append({"role": "content_constraints", "property": f"{key}.separator", "template_value": text, "required_value": expected_sep})
        if rule.get("max_item_chars") is not None:
            metric = rule.get("item_length_metric", "cjk_characters" if language == "zh" else "words")
            for item_index, item in enumerate(values):
                actual_item_length = _content_metric(item, metric, language)
                if actual_item_length > int(rule["max_item_chars"]):
                    findings.append({
                        "role": "content_constraints",
                        "property": f"{key}.max_item_chars[{item_index}]",
                        "template_value": actual_item_length,
                        "required_value": rule["max_item_chars"],
                        "metric": metric,
                        "item": item,
                        "verification": "human_decision",
                        "reason": (
                            "该关键词超过字数上限；系统可以检测长度，但不能擅自删改或替换作者的学术术语。"
                        ),
                    })
        after_role = rule.get("require_after_role")
        if after_role and paragraphs:
            before = _role_paragraphs(doc, after_role, mappings)
            if not before or max(positions.get(p._p, -1) for p in before) >= min(positions.get(p._p, 10**9) for p in paragraphs):
                findings.append({"role": "content_constraints", "property": f"{key}.require_after_role", "template_value": False, "required_value": after_role})
    matched_keyword_languages = [
        key for key in ("keywords_zh", "keywords_en")
        if constraints.get(key, {}).get("match_other_language_count") is True
    ]
    if matched_keyword_languages and keyword_counts.get("keywords_en") != keyword_counts.get("keywords_zh"):
        findings.append({
            "role": "content_constraints",
            "property": "keywords.match_other_language_count",
            "template_value": keyword_counts,
            "required_value": "equal",
            "declared_by": matched_keyword_languages,
            "verification": "human_decision",
            "reason": (
                "中英文关键词数量不一致；系统不能确定应补充、删除或如何翻译哪一个关键词。"
            ),
        })
    return findings


def resolve_profile_constraints(spec: dict[str, Any]) -> dict[str, Any]:
    constraints = copy.deepcopy(spec.get("content_constraints", {}))
    profile = spec.get("thesis_profile", {})
    conditional = spec.get("conditional_constraints", {})
    degree = profile.get("degree_level")
    if degree and isinstance(conditional.get("abstract_zh_max_chars_by_degree"), dict):
        value = conditional["abstract_zh_max_chars_by_degree"].get(degree)
        if value is not None: constraints.setdefault("abstract_zh", {})["max_chars"] = value
    if profile.get("writing_language") == "en":
        if conditional.get("require_zh_abstract_for_english_thesis"):
            constraints.setdefault("abstract_zh", {})["required"] = True
        if conditional.get("require_zh_keywords_for_english_thesis"):
            constraints.setdefault("keywords_zh", {})["required"] = True
    return constraints


def audit_nonblocking_guidance(
    doc: Document, constraints: dict[str, Any], mappings: dict[str, Any],
) -> list[dict[str, Any]]:
    """Report soft source guidance as measured advice, never as a compliance finding."""
    advisories: list[dict[str, Any]] = []
    for key, role, language in (
        ("abstract_zh", "abstract_body_zh", "zh"),
        ("abstract_en", "abstract_body_en", "en"),
    ):
        rule = constraints.get(key, {})
        guidance = rule.get("length_guidance") if isinstance(rule, dict) else None
        if not isinstance(guidance, dict):
            continue
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = "".join(paragraph.text.strip() for paragraph in paragraphs)
        metric = guidance.get("length_metric", "unicode_codepoints")
        actual = _content_metric(text, metric, language) if text else None
        minimum, maximum = guidance.get("min_chars"), guidance.get("max_chars")
        advisories.append({
            "property": f"{key}.length_guidance",
            "policy": "non_blocking_general_guidance",
            "actual": actual,
            "required_range": {"min": minimum, "max": maximum, "metric": metric},
            "within_guidance": (
                None if actual is None
                else (minimum is None or actual >= int(minimum))
                and (maximum is None or actual <= int(maximum))
            ),
            "exception_text": guidance.get("exception_text", ""),
        })
    for key, role, language in (
        ("keywords_zh", "keywords_zh", "zh"),
        ("keywords_en", "keywords_en", "en"),
    ):
        rule = constraints.get(key, {})
        guidance = rule.get("count_guidance") if isinstance(rule, dict) else None
        if not isinstance(guidance, dict):
            continue
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = " ".join(paragraph.text.strip() for paragraph in paragraphs)
        actual = len(_keyword_values(text, language)) if text else None
        minimum, maximum = guidance.get("min_count"), guidance.get("max_count")
        advisories.append({
            "property": f"{key}.count_guidance",
            "policy": "non_blocking_general_guidance",
            "actual": actual,
            "required_range": {"min": minimum, "max": maximum, "metric": "keyword_items"},
            "within_guidance": (
                None if actual is None
                else (minimum is None or actual >= int(minimum))
                and (maximum is None or actual <= int(maximum))
            ),
        })
    return advisories


def audit_document_structure(doc: Document, structure: dict[str, Any], mappings: dict[str, Any],
                             *, role_presence: dict[str, bool | None] | None = None) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    positions = {p._p: i for i, p in enumerate(doc.paragraphs)}
    role_positions: dict[str, list[int]] = {}
    ordered_groups = structure.get("ordered_role_groups", []) if isinstance(structure.get("ordered_role_groups"), list) else []
    sequences = []
    if isinstance(structure.get("ordered_roles"), list) and structure.get("ordered_roles"):
        sequences.append(structure["ordered_roles"])
    sequences.extend(group for group in ordered_groups if isinstance(group, list) and group)
    for role in set(structure.get("required_roles", [])) | {
        role for sequence in sequences for role in sequence
    }:
        role_positions[role] = [positions[p._p] for p in _role_paragraphs(doc, role, mappings)]
    for role in structure.get("required_roles", []):
        if (role_presence.get(role) is False if role_presence is not None else not role_positions.get(role)):
            findings.append({"role": "document_structure", "property": f"required_roles.{role}", "template_value": False, "required_value": True})
    for sequence_index, sequence in enumerate(sequences):
        previous = -1
        for role in sequence:
            if not role_positions.get(role):
                continue
            current = min(role_positions[role])
            if current < previous:
                findings.append({"role": "document_structure", "property": "ordered_roles" if sequence_index == 0 else f"ordered_role_groups[{sequence_index - 1}]", "template_value": role, "required_value": sequence})
            previous = max(previous, current)
    max_depth = structure.get("max_heading_depth")
    if max_depth is not None:
        for depth in range(int(max_depth) + 1, 10):
            if any(p.style.name in {f"Heading {depth}", f"Heading{depth}", f"标题 {depth}"} for p in doc.paragraphs):
                findings.append({"role": "document_structure", "property": "max_heading_depth", "template_value": depth, "required_value": max_depth})
    toc_depth = structure.get("toc_depth")
    if toc_depth is not None:
        instructions = " ".join(n.text or "" for p in doc.paragraphs for n in p._p.xpath('.//w:instrText[contains(text(), "TOC")]'))
        if instructions:
            match = re.search(r'\\o\s+"1-(\d+)"', instructions)
            actual = int(match.group(1)) if match else None
            if actual != int(toc_depth): findings.append({"role": "document_structure", "property": "toc_depth", "template_value": actual, "required_value": toc_depth})
        elif _role_paragraphs(doc, "toc", mappings):
            findings.append({"role": "document_structure", "property": "toc_depth", "template_value": "no TOC field", "required_value": toc_depth})
    return findings


def set_toc_depth(doc: Document, depth: int | None) -> int:
    if depth is None: return 0
    changed = 0
    for paragraph in doc.paragraphs:
        for node in paragraph._p.xpath('.//w:instrText[contains(text(), "TOC")]'):
            text = node.text or ""
            updated, count = re.subn(r'\\o\s+"1-\d+"', rf'\\o "1-{int(depth)}"', text)
            if not count: updated = text.rstrip() + f' \\o "1-{int(depth)}" '
            if updated != text:
                node.text = updated; changed += 1
    return changed


_APPENDIX_HEADING_RE = re.compile(
    r"^(?:(?:第[一二三四五六七八九十百千万\d]+章)|(?:\d+(?:\.\d+)*))?\s*"
    r"附\s*录(?:\s*([A-ZＡ-Ｚ]))?\s*(?:[:：-]\s*)?(.*)$",
    re.IGNORECASE,
)


def _appendix_heading_match(text: str) -> re.Match[str] | None:
    return _APPENDIX_HEADING_RE.match((text or "").strip())


def _appendix_headings(doc: Document) -> list[Paragraph]:
    from toc_refresh import toc_result_paragraphs
    cached = toc_result_paragraphs(doc)
    return [p for p in doc.paragraphs if p._p not in cached and _appendix_heading_match(p.text)]


def _normalize_appendix_label(paragraph: Paragraph, prefix: str, label: str) -> bool:
    """Edit only the label/separators, retaining title runs and native anchors.

    Assigning Paragraph.text destroys bookmarks (including TOC destinations),
    character styles and embedded objects. Admit plain text runs and inert
    range markers only; unfamiliar/field content stays untouched for review.
    """
    allowed = {qn('w:' + name) for name in (
        'pPr', 'r', 'bookmarkStart', 'bookmarkEnd', 'commentRangeStart',
        'commentRangeEnd', 'proofErr',
    )}
    if any(child.tag not in allowed for child in paragraph._p):
        return False
    runs = list(paragraph.runs)
    if any(child.tag not in {qn('w:rPr'), qn('w:t')}
           for run in runs for child in run._r):
        return False
    nodes = [child for run in runs for child in run._r if child.tag == qn('w:t')]
    text = paragraph.text
    if ''.join(node.text or '' for node in nodes) != text:
        return False
    match = _appendix_heading_match(text)
    if match is None or not nodes:
        return False
    title = match.group(2).strip()
    title_start = len(text) - len(text.lstrip()) + match.start(2)
    title_start += len(match.group(2)) - len(match.group(2).lstrip())
    title_end = title_start + len(title)
    edits = [(0, title_start, f'{prefix} {label}  '), (title_end, len(text), '')] if title else [
        (0, len(text), f'{prefix} {label}')]
    # Apply back-to-front so offsets from the original source remain valid.
    for start, end, replacement in reversed(edits):
        if start == end and not replacement:
            continue
        offset = 0
        inserted = False
        for node in nodes:
            value = node.text or ''
            node_end = offset + len(value)
            if offset < end and node_end > start:
                left, right = max(0, start - offset), min(len(value), end - offset)
                value = value[:left] + (replacement if not inserted else '') + value[right:]
                inserted = True
                node.text = value
                if value and (value[0].isspace() or value[-1].isspace()):
                    node.set(qn('xml:space'), 'preserve')
            offset = node_end
    return True


def apply_appendix_rules(doc: Document, appendix_spec: dict[str, Any]) -> dict[str, int]:
    """Normalize explicit appendix headings without manufacturing appendix content."""
    counts = {"headings": 0, "labels_normalized": 0, "page_breaks_set": 0,
              "titles_missing": 0, "labels_unresolved": 0}
    if not appendix_spec:
        return counts
    prefix = str(appendix_spec.get("label_prefix", "附录"))
    for index, paragraph in enumerate(_appendix_headings(doc)):
        counts["headings"] += 1
        if appendix_spec.get("label_style") == "alpha_upper":
            label = chr(ord("A") + index)
            match = _appendix_heading_match(paragraph.text)
            title = match.group(2).strip() if match else ""
            normalized = f"{prefix} {label}" + (f"  {title}" if title else "")
            if paragraph.text.strip() != normalized:
                if _normalize_appendix_label(paragraph, prefix, label):
                    counts["labels_normalized"] += 1
                else:
                    counts["labels_unresolved"] += 1
        if appendix_spec.get("page_break_each") and paragraph.paragraph_format.page_break_before is not True:
            paragraph.paragraph_format.page_break_before = True
            counts["page_breaks_set"] += 1
        if appendix_spec.get("per_appendix_title_required"):
            title = re.sub(r"^附\s*录(?:\s*[A-ZＡ-Ｚ])?\s*[:：-]?\s*", "", paragraph.text.strip()).strip()
            if not title:
                counts["titles_missing"] += 1
    return counts


def audit_appendix_rules(doc: Document, appendix_spec: dict[str, Any], profile: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if not appendix_spec:
        return findings
    headings = _appendix_headings(doc)
    if (appendix_spec.get("required_when_profile_has_appendices")
            and profile.get("has_appendices") and not headings):
        findings.append({"role": "appendices", "property": "required", "template_value": False, "required_value": True})
    for index, paragraph in enumerate(headings):
        expected = chr(ord("A") + index)
        match = _appendix_heading_match(paragraph.text)
        label = match.group(1).upper() if match and match.group(1) else None
        if appendix_spec.get("label_style") == "alpha_upper" and label != expected:
            findings.append({"role": "appendices", "property": f"headings[{index + 1}].label",
                             "template_value": label if label else paragraph.text.strip(),
                             "required_value": expected})
        if appendix_spec.get("label_style") == "alpha_upper":
            title = match.group(2).strip() if match else ""
            normalized = f"{appendix_spec.get('label_prefix', '附录')} {expected}" + (f"  {title}" if title else "")
            if paragraph.text.strip() != normalized:
                findings.append({"role": "appendices", "property": f"headings[{index + 1}].normalized_label",
                                 "template_value": paragraph.text, "required_value": normalized,
                                 "failure_type": "appendix_label_normalization_unresolved",
                                 "reason": "The label was not normalized; preserve native content and review its structure."})
        if appendix_spec.get("page_break_each") and paragraph.paragraph_format.page_break_before is not True:
            findings.append({"role": "appendices", "property": f"headings[{index + 1}].page_break_before",
                             "template_value": paragraph.paragraph_format.page_break_before, "required_value": True})
        if appendix_spec.get("per_appendix_title_required"):
            title = match.group(2).strip() if match else ""
            if not title:
                findings.append({"role": "appendices", "property": f"headings[{index + 1}].title",
                                 "template_value": "", "required_value": "non-empty appendix title",
                                 "failure_type": "appendix_title_missing",
                                 "reason": "appendix label is present but no title is attached; no title was synthesized"})
    return findings


def _receipt_put(target: dict[str, Any], path: str, value: Any) -> None:
    """Set a dotted property path in a nested receipt-evidence object."""
    parts = path.split(".")
    cursor = target
    for part in parts[:-1]:
        child = cursor.get(part)
        if not isinstance(child, dict):
            child = {}
            cursor[part] = child
        cursor = child
    cursor[parts[-1]] = value


def _instance_xml_sha256(paragraph: Paragraph) -> str:
    """Prefix-independent, complete paragraph identity across serialization."""
    def tree(node):
        return [node.tag, sorted(node.attrib.items()), node.text or "",
                [tree(child) for child in node]]
    return sha256_json(tree(paragraph._p))


def _format_instance_inventory(doc: Document) -> list[tuple[str, Paragraph]]:
    """Read body and existing story paragraphs without creating story parts."""
    from section_executor import all_story_paragraphs as existing_story_paragraphs
    result = [(node.node_id, node.paragraph) for node in iter_document_nodes(doc)]
    seen = {paragraph._p for _, paragraph in result}
    for section_index, section in enumerate(doc.sections):
        for kind in ("header", "footer"):
            for prefix in ("", "first_page_", "even_page_"):
                story = getattr(section, prefix + kind)
                for index, paragraph in enumerate(existing_story_paragraphs(story)):
                    if paragraph._p in seen:
                        continue
                    seen.add(paragraph._p)
                    result.append((f"section-{section_index}-{prefix}{kind}-paragraph-{index}", paragraph))
    return result


def _capture_role_instance_targets(
    doc: Document, paragraphs_by_role: dict[str, list[Paragraph]], *,
    cover_spans: list[_CoverSpan] | None = None,
    measure_toc: bool = True, toc_application: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Bind intended visible targets before writing, never to unused styles.

    Complete XML hashes preserve duplicate paragraph identity in document order.
    A later prefix report may shift indexes; a changed duplicate count must not
    silently retarget a requirement to another equal-looking paragraph.
    """
    inventory = _format_instance_inventory(doc)
    grouped: dict[tuple[str, str], list[tuple[str, Paragraph]]] = {}
    for locator, paragraph in inventory:
        key = (str(paragraph.part.partname), _instance_xml_sha256(paragraph))
        grouped.setdefault(key, []).append((locator, paragraph))
    spans = {(s.role, s.paragraph._p): s for s in cover_spans or ()}
    result = {}
    for role, paragraphs in paragraphs_by_role.items():
        toc = None
        if role == "toc" and measure_toc:
            from toc_style_contract import saved_toc_binding
            toc = saved_toc_binding(doc, paragraphs, toc_application)
            if not toc:
                result[role] = []
                continue
            paragraphs = toc["entries"]
            digest = sha256_json([_instance_xml_sha256(p) for p in toc["interval"]])
        records = []
        seen = set()
        for paragraph in paragraphs:
            if paragraph._p in seen:
                continue
            seen.add(paragraph._p)
            key = (str(paragraph.part.partname), _instance_xml_sha256(paragraph))
            matches = grouped.get(key, [])
            occurrence = next((i for i, (_, p) in enumerate(matches) if p._p == paragraph._p), None)
            records.append({"part": key[0], "xml_sha256": key[1], "occurrence": occurrence,
                            "match_count": len(matches),
                            "node_locator": matches[occurrence][0] if occurrence is not None else "missing_source_target"})
            if toc:
                records[-1]["toc_result"] = {**toc["results"][len(records)-1], "range_sha256": digest}
            span = spans.get((role, paragraph._p))
            if span is not None:
                records[-1]["font_text_span"] = [span.start, span.end]
                records[-1]["font_scope_text"] = span.text
            elif role in {"keywords_zh", "keywords_en"}:
                records[-1]["font_text_span"] = _keyword_font_span(paragraph, role)
                records[-1]["font_scope_text"] = "".join(run.text for run in _paragraph_runs_including_nested(paragraph))
        result[role] = records
    return result


def _resolve_role_instance_targets(
    doc: Document, targets: dict[str, list[dict[str, Any]]], *, measure_toc: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[tuple[str, str], list[tuple[str, Paragraph]]] = {}
    for locator, paragraph in _format_instance_inventory(doc):
        key = (str(paragraph.part.partname), _instance_xml_sha256(paragraph))
        grouped.setdefault(key, []).append((locator, paragraph))
    result = {}
    for role, records in targets.items():
        bound = []
        for record in records:
            matches = grouped.get((record["part"], record["xml_sha256"]), [])
            index = record.get("occurrence")
            valid = (isinstance(index, int) and len(matches) == record["match_count"]
                     and 0 <= index < len(matches))
            bound.append({"paragraph": matches[index][1] if valid else None,
                          "node_locator": matches[index][0] if valid else record["node_locator"]})
            if "font_text_span" in record:
                bound[-1].update({key: copy.deepcopy(record[key]) for key in ("font_text_span", "font_scope_text")})
        if role == "toc" and records and measure_toc:
            from toc_style_contract import bound_saved_toc
            toc = bound_saved_toc(doc)
            if toc and len(bound) == len(toc["entries"]):
                digest = sha256_json([_instance_xml_sha256(p) for p in toc["interval"]])
                for item, record, p, row in zip(bound, records, toc["entries"], toc["results"]):
                    if (item["paragraph"] is None or item["paragraph"]._p is not p._p
                            or record.get("toc_result") != {**row, "range_sha256": digest}):
                        bound = []
                        break
                    item["toc_controls"] = toc["controls"]
                    item["toc_result"] = copy.deepcopy(record["toc_result"])
            else:
                bound = []
        result[role] = bound
    return result


def _required_role_presence(doc: Document, targets: dict[str, list[dict[str, Any]]]) -> dict[str, bool | None]:
    """Positive source witnesses survive serialization; a failed lookup is unknown."""
    return {role: True if any(binding["paragraph"] is not None and
                has_visible_or_object_content(binding["paragraph"]) for binding in bindings) else None
            for role, bindings in _resolve_role_instance_targets(doc, targets, measure_toc=False).items()}


def _receipt_requested_paths(requirements: list[dict[str, Any]]) -> dict[tuple[str, str], Any]:
    requested: dict[tuple[str, str], Any] = {}
    for requirement in requirements:
        role = str(requirement.get("role") or "")
        properties = requirement.get("properties")
        if not role or not isinstance(properties, dict):
            continue
        for property_path, expected in flatten(properties).items():
            requested.setdefault((role, property_path), expected)
    return requested


def _receipt_keyword_separator(text: str, language: str, values: list[str]) -> str | None:
    if len(values) <= 1:
        return None
    payload = re.sub(r"^(?:关\s*键\s*词|key\s*words?)\s*[：: ]*", "", text.strip(), flags=re.I)
    delimiters = re.findall(r"[，,；;]", payload)
    if not delimiters or len(set(delimiters)) != 1:
        return None
    delimiter = delimiters[0]
    if language == "zh" and delimiter == "，":
        return "chinese_comma"
    if language == "en" and delimiter == ",":
        return "english_comma"
    if (language == "zh" and delimiter == "；") or (language == "en" and delimiter == ";"):
        return "semicolon"
    return None


def _serialized_run_latin_font(run, paragraph: Paragraph, doc: Document) -> Any:
    """Resolve a Latin run's concrete font from run/character/paragraph styles."""
    run_rpr = run._r.rPr
    run_fonts = run_rpr.rFonts if run_rpr is not None else None
    character_style = run.style
    character_fonts = None
    if character_style is not None and character_style.type == WD_STYLE_TYPE.CHARACTER:
        style_rpr = character_style.element.rPr
        character_fonts = style_rpr.rFonts if style_rpr is not None else None
    values = []
    for slot in ("ascii", "hAnsi"):
        declared, value = _rfonts_latin_slot(run_fonts, slot, doc)
        if not declared:
            declared, value = _rfonts_latin_slot(character_fonts, slot, doc)
        if not declared:
            value = effective_style_latin_font(paragraph.style, doc)
        if not isinstance(value, str) or not value:
            return None
        values.append(value)
    return values[0] if values[0] == values[1] else {"ascii": values[0], "hAnsi": values[1]}


def _receipt_semantic_actuals(
    doc: Document,
    spec: dict[str, Any],
    mappings: dict[str, Any],
    requirements: list[dict[str, Any]],
    applied_section_plan: dict[str, Any],
    section_findings: list[dict[str, Any]],
    cover_contract: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    """Build post-serialization evidence for non-style requirement properties.

    The old receipt builder only had shared-style snapshots.  That was sound
    for font/paragraph properties but left page, cover, content-order, table,
    appendix, and section-numbering contracts as ``unverified`` even when the
    final OOXML already contained direct evidence.  This adapter deliberately
    derives only values that can be inspected from the serialized document or
    from a section plan whose serialized audit passed.  Missing evidence is
    left absent so the receipt remains ``unverified`` rather than being
    converted into a guessed success.
    """
    requested = _receipt_requested_paths(requirements)
    actual: dict[str, dict[str, Any]] = {}
    methods: dict[str, str] = {}
    role_observability: dict[str, dict[str, dict[str, Any]]] = {}
    role_font_actuals: dict[str, Any] = {}

    def put(role: str, path: str, value: Any, method: str = "serialized_docx_semantic") -> None:
        if (role, path) not in requested:
            return
        _receipt_put(actual.setdefault(role, {}), path, value)
        methods[role] = method

    # Page size, margins, and header/footer distances are direct section XML
    # properties.  A4 is recognized by its serialized portrait dimensions.
    if doc.sections:
        section = doc.sections[0]
        page_spec = spec.get("page") or {}
        declared_size = page_spec.get("size")
        prescribed = _paper_size_twips(declared_size)
        if prescribed and all(
            item.page_width is not None and item.page_height is not None
            and (item.page_width.twips, item.page_height.twips) == _oriented_size(prescribed, page_spec.get("orientation"))
            for item in doc.sections
        ):
            put("page", "size", "A4" if isinstance(declared_size, str) else declared_size)
        for key, attr in (
            ("top", "top_margin"), ("bottom", "bottom_margin"),
            ("left", "left_margin"), ("right", "right_margin"),
            ("header", "header_distance"), ("footer", "footer_distance"),
        ):
            if hasattr(section, attr):
                put("page", f"margins_pt.{key}", round(float(getattr(section, attr).pt), 3))

    # SectionPlan is compiled from the selected heading evidence and then
    # audited against the serialized DOCX.  Its values are therefore accepted
    # as section-level OOXML evidence, including the selector provenance.
    if applied_section_plan and not section_findings:
        planned = {}
        for item in applied_section_plan.get("sections", []):
            if item.get("page_properties_policy") == "preserve_existing":
                continue
            # Restart belongs to the first executed section of each zone,
            # not the last continuation. Preserved values are not compliance.
            planned.setdefault(item.get("zone"), item)
        front = planned.get("front")
        body = planned.get("body")
        if isinstance(front, dict):
            put("page", "page_number.front_matter_format", front.get("format"), "serialized_docx_section_plan")
            put("page", "page_number.front_matter_start", front.get("start"), "serialized_docx_section_plan")
        if isinstance(body, dict):
            put("page", "page_number.body_format", body.get("format"), "serialized_docx_section_plan")
            put("page", "page_number.body_start", body.get("start"), "serialized_docx_section_plan")
        page_number = spec.get("page", {}).get("page_number", {})
        for key, selector_key in (
            ("front_matter_start_selector", "front_matter_start_selector"),
            ("body_start_selector", "body_start_selector"),
        ):
            selector = page_number.get(selector_key)
            if isinstance(selector, dict):
                for child_key, child_value in flatten({key: selector}).items():
                    put("page", f"page_number.{child_key}", child_value,
                        "serialized_docx_section_plan")

    # Content constraints are checked from the final paragraph order and text,
    # using the same role detectors as the corresponding audits.
    constraints = resolve_profile_constraints(spec)
    positions = {paragraph._p: index for index, paragraph in enumerate(doc.paragraphs)}
    for key, role, language in (
        ("abstract_zh", "abstract_body_zh", "zh"),
        ("abstract_en", "abstract_body_en", "en"),
    ):
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = "".join(paragraph.text.strip() for paragraph in paragraphs)
        put("content_constraints", f"{key}.required", bool(text))
        rule = constraints.get(key, {}) if isinstance(constraints.get(key), dict) else {}
        metric = rule.get("length_metric", "words" if key == "abstract_en" else "unicode_codepoints")
        measured = _content_metric(text, metric, language)
        put("content_constraints", f"{key}.length", measured, metric)
    for key, role, language in (("keywords_zh", "keywords_zh", "zh"), ("keywords_en", "keywords_en", "en")):
        paragraphs = _role_paragraphs(doc, role, mappings)
        text = " ".join(paragraph.text.strip() for paragraph in paragraphs)
        values = _keyword_values(text, language) if text else []
        put("content_constraints", f"{key}.required", bool(values))
        put("content_constraints", f"{key}.min_count", len(values))
        put("content_constraints", f"{key}.max_count", len(values))
        separator = _receipt_keyword_separator(text, language, values)
        if separator is not None:
            put("content_constraints", f"{key}.separator", separator)
        rule = constraints.get(key, {}) if isinstance(constraints.get(key), dict) else {}
        if rule.get("max_item_chars") is not None:
            metric = rule.get("item_length_metric", "cjk_characters" if language == "zh" else "words")
            lengths = [_content_metric(item, metric, language) for item in values]
            put("content_constraints", f"{key}.max_item_chars", max(lengths, default=0), metric)
        after_role = constraints.get(key, {}).get("require_after_role")
        if after_role:
            before = _role_paragraphs(doc, after_role, mappings)
            valid_order = bool(before and paragraphs and
                               max(positions.get(item._p, -1) for item in before) <
                               min(positions.get(item._p, 10**9) for item in paragraphs))
            put("content_constraints", f"{key}.require_after_role",
                after_role if valid_order else False)

    # TOC depth is read from the actual TOC field instruction.
    toc_depth = None
    for paragraph in doc.paragraphs:
        for node in paragraph._p.xpath('.//w:instrText[contains(text(), "TOC")]'):
            match = re.search(r'\\o\s+"1-(\d+)"', node.text or "")
            if match:
                toc_depth = int(match.group(1))
                break
        if toc_depth is not None:
            break
    if toc_depth is not None:
        put("document_structure", "toc_depth", toc_depth)
    required_roles = spec.get("document_structure", {}).get("required_roles", [])
    if required_roles:
        present = [role for role in required_roles
                   if _role_paragraphs(doc, role, mappings)]
        if len(present) == len(required_roles):
            put("document_structure", "required_roles", list(required_roles))

    # Cover evidence is bounded to the generated cover block; source titles
    # elsewhere in the thesis must not be mistaken for cover duplicates.
    cover = spec.get("cover", {})
    if cover:
        block = _generated_cover_block(doc, cover.get("institution", ""))
        nonempty = [(i, paragraph) for i, paragraph in enumerate(doc.paragraphs)
                    if paragraph.text.strip()]
        institution = [paragraph for paragraph in block
                       if paragraph.text.strip() == str(cover.get("institution", "")).strip()]
        first = nonempty[0][1] if nonempty else None
        if len(institution) == 1 and first is not None:
            same_path = (institution[0]._p.getroottree().getpath(institution[0]._p) ==
                         first._p.getroottree().getpath(first._p))
            if same_path:
                put("cover", "before_role", "document_start")
                put("cover", "institution", cover.get("institution"))
        if block and cover_contract:
            contract_by_id = {item.get("id"): item for item in cover_contract.get("fields", [])}
            for field in cover.get("fields", []):
                field_id = field.get("id")
                contract = contract_by_id.get(field_id)
                if not contract:
                    break
                expected_text = _cover_field_text(contract, contract.get("value", ""))
                if expected_text is None:
                    continue
                if any(paragraph.text.strip() == expected_text for paragraph in block):
                    continue
                break
            else:
                # The requirement may intentionally list a subset of the
                # executable cover fields (for example, title_en is separately
                # tracked as a structural role).  Validate that subset only.
                # This is the exact generated cover field set just checked
                # against serialized text. Do not reuse the first requirement's
                # field list as an apparent actual for every source cover area.
                if isinstance(cover.get("fields"), list):
                    put("cover", "fields", copy.deepcopy(cover["fields"]))
            placeholder = cover.get("missing_value_placeholder")
            if placeholder == cover_contract.get("missing_value_placeholder", placeholder):
                put("cover", "missing_value_placeholder", placeholder)
            policy = cover.get("missing_value_policy")
            if policy == cover_contract.get("missing_value_policy", policy):
                put("cover", "missing_value_policy", policy)

    # Read exactly the executed table population. A cover's fill-in borders
    # cannot disprove (or certify) a separately scoped data-table requirement.
    table_spec = spec.get("tables", {})
    tables = list(doc.tables) if table_spec else []
    if table_spec.get("scope") == "captioned_tables":
        tables, table_scope_findings, _excluded = _captioned_table_scope(
            doc, mappings, table_spec.get("caption_position"),
        )
        if table_scope_findings:
            tables = []
    if tables:
        def border_width(table, side: str) -> float:
            borders = table._tbl.tblPr.find(qn("w:tblBorders"))
            node = borders.find(qn(f"w:{side}")) if borders is not None else None
            if node is None or node.get(qn("w:val")) in {"nil", "none"}:
                return 0.0
            raw = node.get(qn("w:sz"))
            return round(float(raw) / 8, 3) if raw else 0.0
        no_vertical = all(
            border_width(table, side) == 0.0
            for table in tables for side in ("left", "right", "insideV")
        )
        three_line = all(
            border_width(table, "top") > 0 and border_width(table, "bottom") > 0 and
            border_width(table, side) == 0.0
            for table in tables for side in ("left", "right", "insideV")
        )
        header_blocks = [continuation_header_flags([row._tr for row in table.rows]) for table in tables]
        repeated = all(top > 0 and not ambiguous for top, _ignored, ambiguous in header_blocks)
        put("table", "remove_vertical_borders", no_vertical)
        put("table", "style", "three_line" if three_line else None)
        put("table", "repeat_header_row", repeated)

    # Appendix labels are verified against the actual serialized headings.
    appendix_spec = spec.get("appendices", {})
    headings = _appendix_headings(doc)
    if headings:
        labels = []
        for paragraph in headings:
            match = _appendix_heading_match(paragraph.text)
            labels.append(match.group(1).upper() if match and match.group(1) else None)
        if all(label == chr(ord("A") + index) for index, label in enumerate(labels)):
            put("appendices", "label_prefix", appendix_spec.get("label_prefix", "附录"))
            put("appendices", "label_style", "alpha_upper")
        profile = spec.get("thesis_profile", {})
        if profile.get("has_appendices") is True:
            put("appendices", "required_when_profile_has_appendices", True)

    font_roles = {
        str(requirement.get("role"))
        for requirement in requirements
        if isinstance(requirement, dict)
        and isinstance(requirement.get("properties"), dict)
        and "font.latin" in flatten(requirement["properties"])
        and requirement.get("role")
    }
    for role in font_roles:
        paragraphs = _role_paragraphs(doc, role, mappings)
        latin_runs = [
            (paragraph, run) for paragraph in paragraphs for run in paragraph.runs
            if re.search(r"[A-Za-z]", run.text or "")
        ]
        if not latin_runs:
            style = paragraphs[0].style if paragraphs else None
            if style is None:
                style_name = (mappings.get(role) or {}).get("style_name")
                try:
                    style = doc.styles[style_name] if style_name else None
                except KeyError:
                    style = None
            latent_fallback = effective_style_latin_font(style, doc) if style is not None else None
            if latent_fallback is not None:
                role_font_actuals[role] = latent_fallback
            role_observability.setdefault(role, {})["font.latin"] = {
                "observed": False,
                "reason": (
                    "no Latin letters occur in this role's serialized text; "
                    + (f"latent inherited fallback is {latent_fallback}, " if latent_fallback else "inherited fallback is unresolved, ")
                    + "so style fallback alone does not establish a current text mismatch"
                ),
                "verification_method": "serialized_docx_role_text_inventory",
            }
            continue
        observed_fonts = [_serialized_run_latin_font(run, paragraph, doc)
                          for paragraph, run in latin_runs]
        if any(value is None for value in observed_fonts):
            role_observability.setdefault(role, {})["font.latin"] = {
                "observed": False,
                "reason": "at least one Latin run has no resolvable serialized font",
                "verification_method": "serialized_docx_role_latin_runs",
            }
            continue
        distinct = {json.dumps(value, ensure_ascii=False, sort_keys=True) for value in observed_fonts}
        role_font_actuals[role] = observed_fonts[0] if len(distinct) == 1 else observed_fonts
        role_observability.setdefault(role, {})["font.latin"] = {
            "observed": True,
            "verification_method": "serialized_docx_role_latin_runs",
        }
    return actual, methods, role_observability, role_font_actuals


def _equation_tab_position_twips(doc: Document, paragraph: Paragraph,
                                 equation_spec: dict[str, Any]) -> int | None:
    explicit = equation_spec.get("right_tab_twips")
    if not isinstance(explicit, int) or explicit <= 0:
        explicit = None
    cells = paragraph._p.xpath("ancestor::w:tc[1]")
    if cells:
        tc = cells[0]
        tcpr = tc.find(qn("w:tcPr"))
        tcw = tcpr.find(qn("w:tcW")) if tcpr is not None else None
        table = tc.getparent().getparent()
        fixed_layout, grid_width = _fixed_table_cell_grid_width_twips(table, tc)
        if fixed_layout:
            # For fixed-layout tables the grid defines the rendered columns.
            # Cell tcW can be stale or inconsistent with tblGrid (some DOCX
            # producers leave the default cell width behind after changing
            # the grid); using it can put a right tab in the next cell, where
            # the equation number is clipped. If the fixed grid cannot be
            # resolved unambiguously, fail closed.
            if grid_width is None:
                return None
            if tcw is not None and tcw.get(qn("w:type"), "dxa") != "dxa":
                return None
            width = grid_width
        else:
            if tcw is None or tcw.get(qn("w:type"), "dxa") != "dxa":
                return None
            try:
                width = int(tcw.get(qn("w:w"), "0"))
            except (TypeError, ValueError):
                return None
            # Under automatic table layout, conflicting preferred-cell and
            # grid widths do not identify the rendered cell width uniquely.
            # Do not guess a tab stop that may hide a label in a neighboring
            # cell.
            if grid_width is not None and grid_width != width:
                return None
        margins = _effective_table_cell_margins_twips(doc, table, tc)
        if margins is None:
            return None
        width -= margins["left"] + margins["right"]
    else:
        section_index = _paragraph_section_indices(doc).get(paragraph._p, 0)
        if not doc.sections:
            return None
        section = doc.sections[min(section_index, len(doc.sections) - 1)]
        width = section.page_width.twips
        width -= section.left_margin.twips + section.right_margin.twips
        if section.gutter is not None:
            width -= section.gutter.twips
        cols = section._sectPr.find(qn("w:cols"))
        if cols is not None:
            try:
                count = int(cols.get(qn("w:num"), "1"))
                gap = int(cols.get(qn("w:space"), "720"))
                if count < 1 or gap < 0 or cols.findall(qn("w:col")):
                    return None
                if count > 1:
                    if cols.get(qn("w:equalWidth"), "1") in {"0", "false", "off"} or cols.findall(qn("w:col")):
                        # Unequal columns need a rendered current-column map.
                        return None
                    width = (width - gap * (count - 1)) // count
            except (TypeError, ValueError):
                return None
    # Word tab coordinates use the container's text origin, not the indented
    # paragraph origin. The right stop therefore subtracts only right indent.
    right = _equation_effective_indent(paragraph, "right_indent")
    if right is not None:
        width -= right.twips
    if width <= 0:
        return None
    if explicit is not None:
        # A global tab coordinate may not fit a narrower table cell.  Do not
        # silently let it spill into adjacent content.
        return explicit if explicit <= width else None
    return width



def _fixed_table_cell_grid_width_twips(table, cell) -> tuple[bool, int | None]:
    """Resolve a cell's grid-track width and report the layout mode.

    The position is based on the cell's grid column and gridSpan, including
    gridBefore. A missing, malformed, or out-of-range grid returns a missing
    width so fixed-layout callers can fail closed and automatic-layout callers
    can reject a conflicting preferred cell width.
    """
    tblpr = table.find(qn("w:tblPr"))
    layout = tblpr.find(qn("w:tblLayout")) if tblpr is not None else None
    fixed_layout = layout is not None and layout.get(qn("w:type")) == "fixed"
    grid = table.find(qn("w:tblGrid"))
    grid_columns = grid.findall(qn("w:gridCol")) if grid is not None else []
    if not grid_columns:
        return fixed_layout, None
    widths: list[int] = []
    try:
        widths = [int(column.get(qn("w:w"), "0")) for column in grid_columns]
    except (TypeError, ValueError):
        return fixed_layout, None
    if any(width <= 0 for width in widths):
        return fixed_layout, None

    row = cell.getparent()
    row_pr = row.find(qn("w:trPr"))
    grid_before_node = row_pr.find(qn("w:gridBefore")) if row_pr is not None else None
    try:
        grid_column = int(grid_before_node.get(qn("w:val"), "0")) if grid_before_node is not None else 0
    except (TypeError, ValueError):
        return fixed_layout, None
    if grid_column < 0:
        return fixed_layout, None
    for previous in row.findall(qn("w:tc")):
        if previous is cell:
            break
        previous_pr = previous.find(qn("w:tcPr"))
        previous_span_node = previous_pr.find(qn("w:gridSpan")) if previous_pr is not None else None
        try:
            previous_span = int(previous_span_node.get(qn("w:val"), "1")) if previous_span_node is not None else 1
        except (TypeError, ValueError):
            return fixed_layout, None
        if previous_span <= 0:
            return fixed_layout, None
        grid_column += previous_span
    else:
        return fixed_layout, None

    cell_pr = cell.find(qn("w:tcPr"))
    span_node = cell_pr.find(qn("w:gridSpan")) if cell_pr is not None else None
    try:
        span = int(span_node.get(qn("w:val"), "1")) if span_node is not None else 1
    except (TypeError, ValueError):
        return fixed_layout, None
    if span <= 0 or grid_column < 0 or grid_column + span > len(widths):
        return fixed_layout, None
    return fixed_layout, sum(widths[grid_column:grid_column + span])



def _cell_margin_declaration(margins, edge: str) -> tuple[bool, int | None]:
    """Return whether an edge is declared and its twips value.

    None means the margin is declared in an unsupported unit, so callers must
    fail closed instead of silently reverting to a wider tab-stop coordinate.
    """
    if margins is None:
        return False, None
    candidates = [edge]
    if edge in {"left", "right"}:
        candidates.append("start" if edge == "left" else "end")
    for name in candidates:
        node = margins.find(qn(f"w:{name}"))
        if node is None:
            continue
        unit = node.get(qn("w:type"), "dxa")
        if unit == "nil":
            return True, 0
        if unit != "dxa":
            return True, None
        try:
            value = int(node.get(qn("w:w"), "0"))
            return True, value if value >= 0 else None
        except (TypeError, ValueError):
            return True, None
    return False, None



def _effective_table_cell_margins_twips(doc: Document, table, cell) -> dict[str, int] | None:
    """Resolve cell margins from document defaults, table style, table, then cell.

    Paragraph tab stops inside a cell are measured from the text area, not the
    cell's outer grid width.  Ignoring margins inherited from a table style can
    push an equation number into the neighboring cell.
    """
    effective = {"left": 0, "right": 0, "top": 0, "bottom": 0}
    styles_root = doc.styles.element
    defaults = styles_root.find(qn("w:docDefaults"))
    if defaults is not None:
        tbl_defaults = defaults.find(qn("w:tblPrDefault"))
        default_tblpr = tbl_defaults.find(qn("w:tblPr")) if tbl_defaults is not None else None
        default_margins = default_tblpr.find(qn("w:tblCellMar")) if default_tblpr is not None else None
        for edge in effective:
            declared, value = _cell_margin_declaration(default_margins, edge)
            if declared:
                if value is None:
                    return None
                effective[edge] = value

    tblpr = table.find(qn("w:tblPr"))
    style_node = tblpr.find(qn("w:tblStyle")) if tblpr is not None else None
    style_id = style_node.get(qn("w:val")) if style_node is not None else None
    styles = list(styles_root.findall(qn("w:style")))
    by_id = {style.get(qn("w:styleId")): style for style in styles}
    if style_id is None:
        style_id = next((style.get(qn("w:styleId")) for style in styles
                         if style.get(qn("w:type")) == "table"
                         and style.get(qn("w:default")) in {"1", "true"}), None)
    chain = []
    seen = set()
    current = style_id
    while current and current in by_id and current not in seen:
        seen.add(current)
        style = by_id[current]
        chain.append(style)
        based_on = style.find(qn("w:basedOn"))
        current = based_on.get(qn("w:val")) if based_on is not None else None
    for style in reversed(chain):
        style_tblpr = style.find(qn("w:tblPr"))
        style_margins = style_tblpr.find(qn("w:tblCellMar")) if style_tblpr is not None else None
        for edge in effective:
            declared, value = _cell_margin_declaration(style_margins, edge)
            if declared:
                if value is None:
                    return None
                effective[edge] = value

    table_margins = tblpr.find(qn("w:tblCellMar")) if tblpr is not None else None
    for edge in effective:
        declared, value = _cell_margin_declaration(table_margins, edge)
        if declared:
            if value is None:
                return None
            effective[edge] = value

    tcpr = cell.find(qn("w:tcPr"))
    cell_margins = tcpr.find(qn("w:tcMar")) if tcpr is not None else None
    for edge in effective:
        declared, value = _cell_margin_declaration(cell_margins, edge)
        if declared:
            if value is None:
                return None
            effective[edge] = value
    return effective



def _equation_center_tab_position_twips(doc: Document, paragraph: Paragraph,
                                        equation_spec: dict[str, Any]) -> int | None:
    explicit = equation_spec.get("center_tab_twips")
    right = _equation_tab_position_twips(doc, paragraph, equation_spec)
    if isinstance(explicit, int) and explicit > 0:
        return explicit if right is not None and explicit <= right else None
    left = _equation_effective_indent(paragraph, "left_indent")
    origin = left.twips if left is not None else 0
    return round((origin + right) / 2) if right is not None and origin < right else None


def _equation_effective_indent(paragraph: Paragraph, name: str):
    value = getattr(paragraph.paragraph_format, name)
    if value is not None:
        return value
    return inherited_style_value(paragraph.style, lambda style: getattr(style.paragraph_format, name))



def _default_equation_indents(paragraph: Paragraph, paragraph_spec: dict[str, Any]) -> int:
    """Neutralize incidental asymmetric source indents for body-centered math.

    Source-declared indent values remain untouched; otherwise the display block
    uses the full paragraph text area.  Explicit template alignment and
    paragraph properties still take precedence through ``paragraph_spec``.
    """
    changed = 0
    for attribute, keys in (
        ("left_indent", {"left_indent_pt"}),
        ("right_indent", {"right_indent_pt"}),
        ("first_line_indent", {"first_line_indent_pt", "first_line_indent_chars"}),
    ):
        if any(paragraph_spec.get(key) is not None for key in keys):
            continue
        current = getattr(paragraph.paragraph_format, attribute)
        if current is None or current.twips != 0:
            setattr(paragraph.paragraph_format, attribute, Twips(0))
            changed += 1
        ind = paragraph._p.get_or_add_pPr().find(qn("w:ind"))
        if ind is not None:
            aliases = {"left_indent": ("leftChars", "start"),
                       "right_indent": ("rightChars", "end"),
                       "first_line_indent": ("firstLineChars", "hangingChars")}[attribute]
            for name in aliases:
                ind.attrib.pop(qn("w:" + name), None)
    return changed



_EQUATION_NUMBER = re.compile(r"[（(]\s*\d+(?:[.．-]\d+)*\s*[）)]")


def _equation_run_text(run) -> str:
    return "".join("\t" if child.tag == qn("w:tab") else child.text or ""
                   for child in run if child.tag in {qn("w:t"), qn("w:tab")})


def _equation_layout_parts(paragraph: Paragraph) -> dict[str, Any] | None:
    """Preflight the entire edit; fields, drawings and ambiguous tails stay intact."""
    nodes = paragraph._p.xpath("./m:oMathPara|./m:oMath")
    if len(nodes) != 1:
        return None
    children = list(paragraph._p)
    index = children.index(nodes[0])
    anchors = {qn(f"w:{name}") for name in (
        "bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd", "proofErr",
    )}
    before, after = [], []
    for position, child in enumerate(children):
        if child is nodes[0] or child.tag in anchors or child.tag == qn("w:pPr"):
            continue
        if child.tag != qn("w:r") or any(
                item.tag not in {qn("w:rPr"), qn("w:t"), qn("w:tab")} for item in child):
            return None
        (before if position < index else after).append(child)
    prefix = "".join(_equation_run_text(run) for run in before)
    tail = "".join(_equation_run_text(run) for run in after)
    if prefix.strip() or (tail.strip() and not _EQUATION_NUMBER.fullmatch(tail.strip())):
        return None
    return {"math": nodes[0], "before": before, "after": after,
            "prefix": prefix, "tail": tail, "label": tail.strip() or None}


def _materialize_equation_padding(paragraph: Paragraph, runs: list[Any],
                                  padding: str, target) -> int:
    """Replace only separator whitespace, keeping math, label runs and anchors."""
    old_xml = paragraph._p.xml
    tab_run = None
    remaining = len(padding)
    for run in runs:
        value = _equation_run_text(run)
        if tab_run is None and value and not value.strip() and len(value) <= remaining:
            tab_run = run
        for child in list(run):
            if not remaining:
                break
            if child.tag == qn("w:tab"):
                run.remove(child)
                remaining -= 1
            elif child.tag == qn("w:t"):
                take = min(remaining, len(child.text or ""))
                value = (child.text or "")[take:]
                if value:
                    child.text = value
                else:
                    run.remove(child)
                remaining -= take
    if tab_run is None:
        tab_run = OxmlElement("w:r")
        # Put a new centering tab outside starts immediately enclosing math.
        index = paragraph._p.index(target)
        while index > 0 and paragraph._p[index - 1].tag in {
                qn("w:bookmarkStart"), qn("w:commentRangeStart")}:
            index -= 1
        paragraph._p.insert(index, tab_run)
    tab_run.append(OxmlElement("w:tab"))
    return int(paragraph._p.xml != old_xml)


def _set_equation_tab_stop(paragraph: Paragraph, alignment: str, position: int) -> int:
    ppr = paragraph._p.get_or_add_pPr()
    tabs = ppr.find(qn("w:tabs"))
    if tabs is None:
        tabs = OxmlElement("w:tabs")
        ppr.append(tabs)
    old_xml = tabs.xml
    matches = [tab for tab in tabs if tab.get(qn("w:val")) == alignment]
    if matches:
        tab = matches[0]
        for duplicate in matches[1:]:
            tabs.remove(duplicate)
    else:
        tab = OxmlElement("w:tab")
        tab.set(qn("w:val"), alignment)
        tabs.append(tab)
    tab.set(qn("w:pos"), str(position))
    tab.attrib.pop(qn("w:leader"), None)
    return int(tabs.xml != old_xml)


def _trim_equation_label_padding(runs):
    for run in reversed(runs):
        for child in reversed(list(run)):
            if child.tag == qn("w:tab"):
                run.remove(child)
            elif child.tag == qn("w:t"):
                value = (child.text or "").rstrip()
                if value:
                    child.text = value
                    return
                run.remove(child)


def _effective_equation_tabs(paragraph: Paragraph) -> dict[int, str]:
    """Include inherited explicit stops, which can intercept a formula's tabs."""
    chain, seen = [], set()
    style = paragraph.style
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        chain.append(style.element)
        style = style.base_style
    tabs = {}
    for node in [*reversed(chain), paragraph._p]:
        for tab in node.xpath("./w:pPr/w:tabs/w:tab"):
            position = int(tab.get(qn("w:pos")))
            value = tab.get(qn("w:val"), "left")
            if value == "clear":
                tabs.pop(position, None)
            else:
                tabs[position] = value
    return tabs


def _equation_render_observation(doc, paragraph, equation_spec, alignment, *, evidence_dir=None):
    if not has_math_ink(paragraph):
        return {"status": "empty_placeholder", "findings": [], "probe_geometry_verified": False}
    def unresolved(code):
        return {"status": "manual_review_required", "probe_geometry_verified": False,
                "findings": [{"code": code, "requires_manual_review": True}]}
    parts = _equation_layout_parts(paragraph)
    if parts is None:
        return unresolved("equation_structure_ambiguous")
    first = _equation_effective_indent(paragraph, "first_line_indent")
    if first is not None and first.twips:
        return unresolved("equation_first_line_indent_requires_review")
    # Resolve each inherited attribute before deciding whether it is unknown.
    # A derived Equation style commonly sets firstLineChars=0 over a Normal
    # style's firstLineChars=200; the base value is then not active geometry.
    effective_indents = {}
    sources = [style.element for style in reversed(_equation_style_chain(paragraph))]
    for source in [*sources, paragraph._p]:
        ind = source.find(qn("w:pPr"))
        ind = ind.find(qn("w:ind")) if ind is not None else None
        if ind is not None:
            effective_indents.update(ind.attrib)
    if any(effective_indents.get(qn("w:"+key)) not in {None, "0"}
           for key in ("leftChars", "rightChars", "firstLineChars", "hangingChars", "start", "end")):
        return unresolved("equation_character_or_directional_indent_requires_review")
    right_indent = _equation_effective_indent(paragraph, "right_indent")
    left_indent = _equation_effective_indent(paragraph, "left_indent")
    left = left_indent.twips if left_indent is not None else 0
    rindent = right_indent.twips if right_indent is not None else 0
    available = _equation_tab_position_twips(doc, paragraph, {})
    right = _equation_tab_position_twips(doc, paragraph, equation_spec)
    center = _equation_center_tab_position_twips(doc, paragraph, equation_spec)
    if available is None or right is None or center is None or left < 0 or rindent < 0:
        return unresolved("equation_container_or_indent_unresolved")
    width = available + rindent
    section_index = _paragraph_section_indices(doc).get(paragraph._p, 0)
    section = doc.sections[min(section_index, len(doc.sections)-1)]
    height = section.page_height.twips-section.top_margin.twips-section.bottom_margin.twips
    cells = paragraph._p.xpath("ancestor::w:tc[1]")
    if cells:
        cell = cells[0]; table = cell.getparent().getparent()
        fixed, _grid = _fixed_table_cell_grid_width_twips(table, cell)
        if not fixed:
            return unresolved("equation_autofit_table_requires_review")
        # The isolated paragraph probe cannot reproduce conditional table
        # fonts/margins or an automatic outer table's eventual track widths.
        # Do not promote those unknown containers to measured geometry.
        for ancestor_cell in paragraph._p.xpath("ancestor::w:tc"):
            ancestor_table = ancestor_cell.getparent().getparent()
            ancestor_fixed, _ = _fixed_table_cell_grid_width_twips(ancestor_table, ancestor_cell)
            if not ancestor_fixed:
                return unresolved("equation_autofit_outer_table_requires_review")
            if ancestor_table.xpath("./w:tblPr/w:tblpPr|./w:tblPr/w:bidiVisual"):
                return unresolved("equation_positioned_or_rtl_table_requires_review")
            style_ids = ancestor_table.xpath("./w:tblPr/w:tblStyle/@w:val")
            seen = set()
            while style_ids and style_ids[0] not in seen:
                style_id = style_ids[0]; seen.add(style_id)
                style = next((s for s in doc.styles.element.findall(qn("w:style"))
                              if s.get(qn("w:styleId")) == style_id), None)
                if style is None:
                    return unresolved("equation_table_style_unresolved")
                if style.xpath("./w:rPr|./w:pPr|./w:tblStylePr//w:rPr|./w:tblStylePr//w:pPr|./w:tblStylePr//w:tcMar|./w:tblStylePr//w:tblCellMar"):
                    return unresolved("equation_contextual_table_style_requires_review")
                style_ids = style.xpath("./w:basedOn/@w:val")
        tblpr = table.find(qn("w:tblPr"))
        preferred = tblpr.find(qn("w:tblW")) if tblpr is not None else None
        if preferred is not None and preferred.get(qn("w:type"), "auto") not in {"auto", "nil"}:
            grid = table.find(qn("w:tblGrid"))
            try:
                total = sum(int(n.get(qn("w:w"))) for n in grid)
                if preferred.get(qn("w:type")) != "dxa" or int(preferred.get(qn("w:w"))) != total:
                    return unresolved("equation_table_preferred_width_conflicts_with_grid")
            except (TypeError, ValueError):
                return unresolved("equation_table_width_unresolved")
        rowpr = cell.getparent().find(qn("w:trPr"))
        rowheight = rowpr.find(qn("w:trHeight")) if rowpr is not None else None
        if rowheight is not None and rowheight.get(qn("w:hRule")) == "exact":
            if len(cell.findall(qn("w:p"))) != 1 or cell.find(qn("w:tbl")) is not None:
                return unresolved("equation_exact_row_shared_height_requires_review")
            margins = _effective_table_cell_margins_twips(doc, table, cell)
            try:
                height = min(height, int(rowheight.get(qn("w:val")))-margins["top"]-margins["bottom"])
            except (TypeError, ValueError):
                return unresolved("equation_table_row_height_unresolved")
    return verify_equation(doc, paragraph, width=width, height=height, left=left, right=right,
                           center=center, label=parts["label"], alignment=alignment, evidence_dir=evidence_dir)


def _equation_style_chain(paragraph):
    chain, seen = [], set(); style = paragraph.style
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id); chain.append(style); style = style.base_style
    return chain


def _equation_native_centering(parts, alignment, equation_spec):
    if alignment != "center" or parts["label"] or equation_spec.get("center_tab_twips") is not None:
        return False
    if parts["math"].tag != qn("m:oMathPara"):
        return False
    pr = parts["math"].find(qn("m:oMathParaPr"))
    jc = pr.find(qn("m:jc")) if pr is not None else None
    return jc is None or jc.get(qn("m:val")) in {"center", "centerGroup"}


def _try_additive_equation_reflow(doc, paragraph, equation_spec, alignment,
                                  observation, math_index, *, evidence_dir=None):
    if alignment != "center" or equation_spec.get("wrap_simple_sums") is False:
        return None
    codes = {finding["code"] for finding in observation["findings"]}
    if not codes.intersection({"equation_too_wide", "equation_number_has_no_clearance"}):
        return None
    # Unsupported geometry must stay blocking; wrapping cannot cure an unknown
    # container, clipping from a fixed row height, or an unavailable renderer.
    if any("unresolved" in code or "unavailable" in code or "requires_review" in code for code in codes):
        return None
    natural_width = observation.get("math_width_pt")
    if not isinstance(natural_width, (int, float)):
        return None
    parts = _equation_layout_parts(paragraph)
    if parts is None:
        return None
    center = _equation_center_tab_position_twips(doc, paragraph, equation_spec)
    right = _equation_tab_position_twips(doc, paragraph, equation_spec)
    left_indent = _equation_effective_indent(paragraph, "left_indent")
    left = left_indent.twips if left_indent is not None else 0
    if center is None or right is None:
        return None
    label_width = observation.get("label_width_pt") or 0
    gap = max(1.0, (observation.get("label_height_pt") or 0)/2) if parts["label"] else 0
    target = min((center-left)/20, (right-center)/20-label_width-gap)*2
    if target <= 0:
        return None
    source_node = parts["math"]
    # Preserve the complete source namespace context for exact staged replay.
    from lxml import etree
    source = etree.fromstring(equation_reflow.canonical(source_node))
    parent = source_node.getparent(); current = source_node; attempts = []
    for cuts in equation_reflow.candidate_breaks(source, natural_width, target):
        candidate = equation_reflow.reflow(source, cuts)
        parent.replace(current, candidate); current = candidate
        try:
            record = equation_reflow.proof(source, candidate, cuts, math_index)
        except ValueError:
            parent.replace(current, source_node)
            observation["findings"].append({"code": "equation_reflow_integrity_unproven",
                                             "requires_manual_review": True})
            return None
        result = _equation_render_observation(doc, paragraph, equation_spec, alignment,
                                              evidence_dir=evidence_dir)
        attempts.append({"rows": len(cuts)+1, "break_offsets": cuts, "geometry": result})
        if not result["findings"]:
            return {"observation": result, "proof": record,
                    "attempts": attempts, "initial_geometry": observation}
    if current is not source_node:
        parent.replace(current, source_node)
    if attempts:
        observation["reflow_attempts"] = attempts
        observation["findings"].append({"code": "equation_reflow_no_safe_partition",
                                         "attempted_rows": [attempt["rows"] for attempt in attempts],
                                         "requires_manual_review": True})
    return None


def apply_equation_layout(doc: Document, equation_spec: dict[str, Any], *,
                          paragraph_spec: dict[str, Any] | None = None,
                          font_spec: dict[str, Any] | None = None, evidence_dir=None) -> dict[str, Any]:
    paragraph_spec = paragraph_spec or {}
    alignment = equation_spec.get("alignment", paragraph_spec.get("alignment") or "center")
    counts = {"equations": 0, "tabs_set": 0, "borders_removed": 0,
              "center_tabs_materialized": 0, "number_tabs_materialized": 0,
              "equation_tab_layout_unresolved": 0, "manual_review_items": [], "geometry_checks": [],
              "layout_repairs": [], "reflow_evidence": []}
    math_nodes = _equation_math_nodes(doc)
    for paragraph in all_body_paragraphs(doc):
        if not is_display_equation(paragraph):
            continue
        counts["equations"] += 1
        before = copy.deepcopy(paragraph._p)
        before_counts = {key: counts[key] for key in ("tabs_set", "center_tabs_materialized", "number_tabs_materialized", "borders_removed")}
        parts = _equation_layout_parts(paragraph)
        if parts is None:
            counts["equation_tab_layout_unresolved"] += 1
            continue
        if alignment == "center":
            _default_equation_indents(paragraph, paragraph_spec)
        center = _equation_center_tab_position_twips(doc, paragraph, equation_spec)
        right = _equation_tab_position_twips(doc, paragraph, equation_spec)
        if (alignment == "center" and center is None) or (parts["label"] and right is None):
            paragraph._p.clear(); paragraph._p.attrib.update(before.attrib); paragraph._p.extend(list(before))
            counts["equation_tab_layout_unresolved"] += 1
            counts["manual_review_items"].append({"equation_index": counts["equations"],
                                                "status": "manual_review_required",
                                                "findings": [{"code": "equation_container_width_unresolved"}]})
            continue
        native_center = _equation_native_centering(parts, alignment, equation_spec)
        paragraph.alignment = ALIGN["center" if native_center else "left" if alignment == "center" else alignment]
        paragraph.paragraph_format.keep_together = True
        if paragraph_spec.get("line_spacing") is None:
            # A fixed line height inherited from body text can hide n-ary
            # limits or overlap tall math. Let an unspecified display line
            # grow to its native object height. An explicit requirement is
            # retained and must pass the same rendered completeness checks.
            paragraph.paragraph_format.line_spacing = 1.0
        if native_center:
            # Native unnumbered centerGroup already uses the paragraph's
            # measure. A preceding center tab would center it a second time.
            # Remove only external padding; leave the entire OMML unchanged.
            for run in parts["before"]:
                for child in list(run):
                    if child.tag in {qn("w:t"), qn("w:tab")}:
                        run.remove(child)
        elif alignment == "center":
            counts["tabs_set"] += _set_equation_tab_stop(paragraph, "center", center)
            counts["center_tabs_materialized"] += _materialize_equation_padding(
                paragraph, parts["before"], parts["prefix"], parts["math"],
            )
        if parts["label"]:
            _trim_equation_label_padding(parts["after"])
            counts["tabs_set"] += _set_equation_tab_stop(paragraph, "right", right)
            tail = parts["tail"]
            padding = tail[:len(tail) - len(tail.lstrip())]
            label_run = next(run for run in parts["after"] if _equation_run_text(run).strip())
            counts["number_tabs_materialized"] += _materialize_equation_padding(
                paragraph, parts["after"], padding, label_run,
            )
        if equation_spec.get("no_lines"):
            ppr = paragraph._p.get_or_add_pPr()
            borders = ppr.find(qn("w:pBdr"))
            if borders is not None:
                ppr.remove(borders)
                counts["borders_removed"] += 1
        if font_spec:
            for run in paragraph.runs:
                _apply_editable_run_font(run, font_spec)
        # Make only the standard, already-true growth default explicit. This
        # never substitutes fonts or changes an author's grow=0 / shape choice.
        # Publish its reversible proof only after the real layout probe passes.
        math_index = next((i for i, node in enumerate(math_nodes) if node is parts["math"]), None)
        compatibility_proof = None
        if math_index is not None:
            normalized = equation_compat.materialize_growth(parts["math"])
            if equation_compat.canonical(normalized) != equation_compat.canonical(parts["math"]):
                compatibility_proof = equation_compat.proof(parts["math"], normalized, math_index)
                parts["math"].getparent().replace(parts["math"], normalized)
                parts["math"] = normalized
        geometry = _equation_render_observation(doc, paragraph, equation_spec, alignment, evidence_dir=evidence_dir)
        if geometry["findings"]:
            if math_index is not None:
                repair = _try_additive_equation_reflow(doc, paragraph, equation_spec, alignment,
                    geometry, math_index, evidence_dir=evidence_dir)
                if repair is not None:
                    counts["layout_repairs"].append(repair["proof"])
                    counts["reflow_evidence"].append({"equation_index": counts["equations"], **repair})
                    geometry = repair["observation"]
        counts["geometry_checks"].append(geometry)
        if not geometry["findings"] and compatibility_proof is not None:
            counts["layout_repairs"].append(compatibility_proof)
        if geometry["findings"]:
            # Restore the original paragraph in place; keep caller and receipt
            # element identities stable and never publish a clipped candidate.
            paragraph._p.clear(); paragraph._p.attrib.update(before.attrib)
            paragraph._p.extend(list(before))
            counts.update(before_counts)
            counts["equation_tab_layout_unresolved"] += 1
            counts["manual_review_items"].append({"equation_index": counts["equations"], **geometry})
    return counts


def audit_equation_layout(doc: Document, equation_spec: dict[str, Any], *,
                          paragraph_spec: dict[str, Any] | None = None, evidence_dir=None) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    paragraph_spec = paragraph_spec or {}
    alignment = equation_spec.get("alignment", paragraph_spec.get("alignment") or "center")
    display = (p for p in all_body_paragraphs(doc) if is_display_equation(p))
    for index, paragraph in enumerate(display, 1):
        def finding(prop, actual, required):
            findings.append({"role": "equations", "property": f"equations[{index}].{prop}",
                             "template_value": actual, "required_value": required})

        parts = _equation_layout_parts(paragraph)
        if parts is None:
            finding("layout_structure", "ambiguous", "standalone math and supported numeric label")
            continue
        native_center = _equation_native_centering(parts, alignment, equation_spec)
        expected = ALIGN["center" if native_center else "left" if alignment == "center" else alignment]
        if paragraph.alignment != expected:
            finding("paragraph.alignment", str(paragraph.alignment), str(expected))
        tab_nodes = paragraph._p.xpath("./w:pPr/w:tabs/w:tab")
        try:
            tabs = {(kind, pos) for pos, kind in _effective_equation_tabs(paragraph).items()}
        except (TypeError, ValueError):
            finding("tab_stops", "malformed", "integer positions")
            continue
        for kind, needed, position, used, runs in (
            ("center", alignment == "center" and not native_center,
             _equation_center_tab_position_twips(doc, paragraph, equation_spec),
             parts["prefix"], parts["before"]),
            ("right", bool(parts["label"]),
             _equation_tab_position_twips(doc, paragraph, equation_spec),
             parts["tail"][:len(parts["tail"]) - len(parts["tail"].lstrip())], parts["after"]),
        ):
            if not needed:
                continue
            if position is None:
                finding(f"{kind}_tab_position", None, "unambiguous body or cell text width")
            elif (kind, position) not in tabs:
                finding(f"{kind}_tab", sorted(tabs), position)
            actual_tabs = sum(len(run.findall(qn("w:tab"))) for run in runs)
            if used != "\t" or actual_tabs != 1:
                finding("center_tab_usage" if kind == "center" else "tab_usage", used, "one real tab")
            lower = 0 if kind == "center" or alignment != "center" else (
                _equation_center_tab_position_twips(doc, paragraph, equation_spec) or 0)
            if position is not None and any(lower < pos < position for _, pos in tabs):
                finding(f"{kind}_tab_preempted", sorted(tabs), "no intervening tab stop")
        if native_center and parts["prefix"]:
            finding("native_center_prefix", parts["prefix"], "no external padding")
        if equation_spec.get("number_parentheses") and not parts["label"]:
            finding("number_parentheses", paragraph.text, "(number)")
        if equation_spec.get("same_line") and (not parts["label"] or "\n" in paragraph.text):
            finding("same_line", False, True)
        if equation_spec.get("no_lines"):
            if paragraph._p.xpath("./w:pPr/w:pBdr/*[not(@w:val='nil') and not(@w:val='none')]"):
                finding("no_lines", False, True)
            if any(node.get(qn("w:leader")) not in {None, "none"} for node in tab_nodes):
                finding("tab_leader", "visible", "none")
        geometry = _equation_render_observation(doc, paragraph, equation_spec, alignment, evidence_dir=evidence_dir)
        for item in geometry["findings"]:
            findings.append({"role": "equations", "property": f"equations[{index}].rendered_geometry",
                             "failure_type": item["code"], "template_value": item,
                             "required_value": "complete visible math and noncolliding same-line number",
                             "requires_manual_review": True})
    return findings



def _equation_math_nodes(doc):
    return doc._element.xpath(".//m:oMathPara|.//m:oMath[not(ancestor::m:oMathPara)]")


def _equation_math_signature(doc):
    from lxml import etree
    return [hashlib.sha256(etree.tostring(node, method="c14n")).hexdigest()
            for node in _equation_math_nodes(doc)]


def _equation_blocked_report(args, changes, findings):
    manual_items = changes.get("manual_review_items") or [
        {"code": item.get("failure_type", item.get("property", "equation_geometry_unresolved")),
         "requires_manual_review": True, "evidence": item} for item in findings]
    report = {"valid": False, "pipeline_valid": False, "supported_subset_valid": False,
              "format_ready": False, "submission_ready": False, "review_draft_ready": False,
              "diagnostic_draft_generated": False, "overall_status": "manual_review_required",
              "failure_type": "equation_layout_unsafe_or_unverifiable",
              "output_policy": args.output_policy, "output_docx": None,
              "requested_output_docx": str(args.output), "output_updated": False,
              "existing_output_preserved": args.output.exists(),
              "source_docx_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
              "equation_layout_changes": changes, "findings": findings,
              "manual_review_items": manual_items,
              "reason": "Formula layout cannot be safely accepted; source and existing output are preserved. Review equation geometry evidence before choosing a layout."}
    for name in ("equation-layout-review.json", "validation-report.json"):
        atomic_write_text(args.out_dir/name, json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps(report, ensure_ascii=False))
    return 1


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path); p.add_argument("format_spec", type=Path); p.add_argument("output", type=Path)
    p.add_argument("--scoped-profile", action="store_true",
                   help="explicit source-bound scope profile instead of a role-wide format spec; non-release, no legacy fallback")
    p.add_argument("--out-dir", type=Path, required=True); p.add_argument("--style-map", type=Path)
    p.add_argument("--official-template", type=Path,
                   help="source-bound official DOCX resources; style defaults do not authorize unspecified properties")
    p.add_argument("--neutral-reference", action="store_true",
                   help="apply a school-neutral reference style map using structural/source-style fallback")
    p.add_argument("--require-coverage", action="store_true",
                   help="treat zero matched paragraphs for critical roles as a validation error")
    p.add_argument("--compliance-mode", choices=["full", "supported_subset"], default=None,
                   help="override the format spec compliance mode")
    p.add_argument("--output-policy", choices=["review_draft", "submission"], default="submission",
                   help="review_draft permits visible manual-review markers; submission remains strict")
    p.add_argument("--render-report", type=Path,
                   help="optional accepted Word/PDF render evidence JSON for submission readiness")
    p.add_argument("--require-submission-ready", action="store_true",
                   help="fail unless serialized and rendered submission evidence both pass")
    p.add_argument("--capability-report", type=Path,
                   help="capability-preflight report used to distinguish supplied inputs from missing inputs")
    p.add_argument("--preview-placeholders", action="store_true",
                   help="opt-in supported-subset preview: continue past unresolved requirement semantics while keeping submission_ready false")
    p.add_argument("--manual-review-items", type=Path,
                   help="run-bound manual-review ledger used to append red draft markers")
    p.add_argument("--obligation-scope-inventory", type=Path,
                   help="explicit source-bound object/condition inventory for scoped coverage; incomplete legacy scope stays unscored")
    p.add_argument("--pipeline-manifest", type=Path,
                   help="current pipeline invocation manifest binding the manual-review input ledger")
    p.add_argument("--source-clauses", type=Path,
                   help="current run's extracted requirement clauses for literal-instance provenance")
    p.add_argument("--source-evidence", type=Path,
                   help="current run's extracted source evidence for literal-instance provenance")
    p.add_argument("--source-evidence-context", type=Path,
                   help="current run's canonical evidence-context artifact")
    p.add_argument("--source-extraction-manifest", type=Path,
                   help="completed extraction manifest binding the spec and source artifacts")
    p.add_argument("--semantic-issue-ledger", type=Path,
                   help="run-bound user acknowledgement ledger for unresolved semantic clauses")
    p.add_argument("--semantic-review-runtime", choices=["codex", "openclaw"],
                   help="explicit current host runtime for read-only abstract semantic review")
    p.add_argument("--semantic-review-model",
                   help="explicit model route for the current host's semantic review")
    p.add_argument("--current-session-semantic-review-response", type=Path,
                   help="source/input-bound response from this conversation; review_draft only, never native or release evidence")
    p.add_argument("--semantic-review-reasoning-effort", type=resolve_reasoning_effort,
                   help="explicit native Codex reasoning effort; no model-support claim")
    p.add_argument("--semantic-review-timeout", type=int, default=900)
    p.add_argument("--semantic-review-agent-id", default="main")
    p.add_argument("--semantic-review-runner", choices=["exec", "gateway"], default="exec")
    p.add_argument("--semantic-review-bin")
    p.add_argument("--semantic-review-config", type=Path)
    p.add_argument("--prepare-semantic-review-only", action="store_true")
    p.add_argument("--case-id", help="stable case identity bound into semantic-content review")
    args = p.parse_args(argv)
    if args.scoped_profile:
        # This is a deliberately separate scope-only adapter. Mixing a native
        # release/semantic/legacy configuration into it would widen authority.
        if any(token.startswith("--") and token.split("=", 1)[0] not in
               {"--out-dir", "--scoped-profile"} for token in argv):
            p.error("--scoped-profile cannot be mixed with legacy, semantic or release options")
        from scoped_template_profile import apply_profile
        try:
            result = apply_profile(args.input, args.format_spec, args.output,
                                   args.out_dir / "scoped-template-report.json")
        except (ValueError, OSError) as exc:
            raise SystemExit(f"scoped template application failed; no legacy fallback: {exc}") from exc
        print(json.dumps({"status":result["status"], "output_sha256":result["output_sha256"],
                          "submission_ready":False}, ensure_ascii=False))
        return 0
    if args.prepare_semantic_review_only:
        stage = args.out_dir.resolve()
        if (args.output_policy != "review_draft" or args.require_submission_ready
                or args.current_session_semantic_review_response or args.semantic_review_runtime
                or args.semantic_review_model or not args.pipeline_manifest
                or args.output.resolve() != stage / "private-semantic-stage.docx" or stage.exists()):
            p.error("semantic request preparation requires a fresh private review_draft stage without a reviewer")
        manifest_for_stage = load_json(args.pipeline_manifest)
        if (manifest_for_stage.get("output_policy") != "review_draft"
                or manifest_for_stage.get("semantic_request_only") is not True
                or args.pipeline_manifest.resolve().parent != stage.parent
                or (args.manual_review_items and not args.manual_review_items.resolve().is_relative_to(stage.parent))):
            p.error("semantic request preparation is not bound to its isolated parent workspace")
    if args.manual_review_items and not args.pipeline_manifest:
        p.error("--manual-review-items requires --pipeline-manifest")
    if args.obligation_scope_inventory and (
        args.output_policy != "review_draft" or not args.manual_review_items or not args.pipeline_manifest
    ):
        p.error("--obligation-scope-inventory requires review_draft, a current manual-review ledger and pipeline manifest")
    if bool(args.semantic_review_runtime) != bool(args.semantic_review_model):
        p.error("--semantic-review-runtime and --semantic-review-model must be supplied together")
    if args.current_session_semantic_review_response:
        if args.output_policy != "review_draft":
            p.error("--current-session-semantic-review-response is review_draft-only")
        if args.semantic_review_runtime or args.semantic_review_model:
            p.error("current-session semantic response cannot be mixed with a native runtime/model")
        if not args.current_session_semantic_review_response.is_file():
            p.error("current-session semantic response file does not exist")
    if args.semantic_review_reasoning_effort is not None and args.semantic_review_runtime != "codex":
        p.error("--semantic-review-reasoning-effort requires --semantic-review-runtime codex")
    if args.semantic_review_timeout <= 0:
        p.error("--semantic-review-timeout must be positive")
    spec = load_json(args.format_spec)
    validation_errors = load_and_validate(
        spec,
        Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json",
        allow_missing_required_metadata=args.output_policy == "review_draft",
    )
    if validation_errors: raise SystemExit("invalid format spec:\n" + "\n".join(validation_errors))
    source_projection_validation_record: dict[str, Any] = {
        "status": "not_required",
        "reason": "the format spec has no deterministic source projection",
    }
    source_projection = spec.get("source_projection")
    deterministic_mode = spec.get("analysis_mode") in {"rule_only", "known_template"}
    if source_projection is not None and args.output_policy != "review_draft":
        raise SystemExit(
            "deterministic source-projection specs are review_draft-only and cannot be used for submission"
        )
    manifest_binds_deterministic_spec = False
    if deterministic_mode and args.source_extraction_manifest is not None:
        try:
            manifest_probe = load_json(args.source_extraction_manifest)
        except (OSError, ValueError, json.JSONDecodeError):
            manifest_probe = None
        manifest_binds_deterministic_spec = (
            isinstance(manifest_probe, dict)
            and isinstance(manifest_probe.get("format_spec_sha256"), str)
        )
    validate_deterministic_lineage = (
        source_projection is not None
        or (deterministic_mode and manifest_binds_deterministic_spec
            and args.source_extraction_manifest is not None and args.source_clauses is not None)
    )
    if validate_deterministic_lineage:
        if args.source_extraction_manifest is None or args.source_clauses is None:
            raise SystemExit(
                "deterministic source lineage requires the current extraction manifest and requirement clauses"
            )
        bound_source, lineage_record = resolve_bound_requirement_docx(
            args.source_extraction_manifest, args.source_clauses, args.format_spec,
            pipeline_manifest_path=args.pipeline_manifest,
        )
        if bound_source is None or lineage_record.get("status") != "verified":
            lineage_findings = lineage_record.get("findings", [])
            raise SystemExit(
                "deterministic source projection lineage failed: "
                + "; ".join(
                    (
                        f"{item.get('code')}: {item.get('reason')}"
                        if item.get("code") and item.get("reason")
                        else str(item.get("code") or item.get("reason") or "invalid lineage")
                    )
                    for item in lineage_findings if isinstance(item, dict)
                )
            )
        source_projection_validation_record = {
            **lineage_record,
            "source_document": str(bound_source.resolve()),
            "projection_sha256": hashlib.sha256(args.format_spec.read_bytes()).hexdigest(),
            "format_spec_artifact": str(args.format_spec.resolve()),
        }
    source_clauses: list[dict[str, Any]] = []
    source_table_contract: dict[str, Any] = {"status": "not_applicable", "contract": None, "findings": []}
    source_table_contract_findings: list[dict[str, Any]] = []
    paper_spacing_contract: dict[str, Any] = {"status":"not_applicable"}
    paper_spacing_findings: list[dict[str, Any]] = []
    obligation_scope_inventory = None
    obligation_scope_inventory_sha256 = None
    if args.obligation_scope_inventory:
        try:
            obligation_scope_inventory = load_json(args.obligation_scope_inventory)
            obligation_scope_inventory_bytes = args.obligation_scope_inventory.read_bytes()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"cannot read obligation scope inventory: {exc}") from exc
        scope_schema_errors = load_and_validate(
            obligation_scope_inventory,
            Path(__file__).resolve().parents[1] / "schema" / "source-obligation-scope-inventory.schema.json",
        )
        if scope_schema_errors:
            raise SystemExit("invalid obligation scope inventory schema:\n" + "\n".join(scope_schema_errors))
        obligation_scope_inventory_sha256 = hashlib.sha256(obligation_scope_inventory_bytes).hexdigest()
    pipeline_manifest = None
    if args.pipeline_manifest:
        try:
            pipeline_manifest = load_json(args.pipeline_manifest)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"invalid pipeline manifest: {exc}") from exc
    pipeline_scope_record = (
        pipeline_manifest.get("inputs", {}).get("obligation_scope_inventory")
        if isinstance(pipeline_manifest, dict)
        and isinstance(pipeline_manifest.get("inputs"), dict) else None
    )
    if args.obligation_scope_inventory:
        if not isinstance(pipeline_scope_record, dict):
            raise SystemExit("pipeline manifest does not record the supplied obligation scope inventory")
        try:
            recorded_scope_path = Path(str(pipeline_scope_record.get("path") or "")).resolve()
            supplied_scope_path = args.obligation_scope_inventory.resolve()
            supplied_scope_bytes = supplied_scope_path.read_bytes()
        except OSError as exc:
            raise SystemExit(f"cannot verify obligation scope inventory file record: {exc}") from exc
        if (recorded_scope_path != supplied_scope_path
                or pipeline_scope_record.get("bytes") != len(supplied_scope_bytes)
                or pipeline_scope_record.get("sha256") != hashlib.sha256(supplied_scope_bytes).hexdigest()):
            raise SystemExit("pipeline manifest obligation scope inventory file record is stale or mismatched")
    elif pipeline_scope_record is not None:
        raise SystemExit("pipeline manifest records an obligation scope inventory that apply did not receive")
    if args.current_session_semantic_review_response:
        code_record = pipeline_manifest.get("code_fingerprint") if isinstance(pipeline_manifest, dict) else None
        if (not isinstance(code_record, dict)
                or not isinstance(code_record.get("sha256"), str)
                or re.fullmatch(r"[0-9a-f]{64}", code_record["sha256"]) is None):
            raise SystemExit(
                "current-session semantic response requires a pipeline manifest with a code fingerprint"
            )
    manual_review_ledger = None
    manual_review_ingress_record: dict[str, Any] | None = None
    if args.manual_review_items:
        try:
            ledger_bytes = args.manual_review_items.read_bytes()
            manual_review_ledger = strict_json_loads(ledger_bytes.decode("utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"invalid manual-review ledger: {exc}") from exc
        if not isinstance(manual_review_ledger, dict):
            raise SystemExit("invalid manual-review ledger: expected a JSON object")
        ledger_errors = load_and_validate(
            manual_review_ledger,
            Path(__file__).resolve().parents[1] / "schema" / "manual-review-ledger.schema.json",
        )
        if ledger_errors:
            raise SystemExit("invalid manual-review ledger schema:\n" + "\n".join(ledger_errors))
        expected_binding, current_binding_errors = _current_manual_review_binding(
            args, spec, pipeline_manifest,
        )
        if args.obligation_scope_inventory:
            if current_binding_errors or not isinstance(expected_binding, dict):
                raise SystemExit(
                    "cannot bind obligation scope inventory to current extraction artifacts: "
                    + ";".join(current_binding_errors)
                )
            try:
                obligation_scope_inventory, scope_file_record = load_bound_scope_inventory(
                    args.obligation_scope_inventory,
                    expected_binding=expected_binding,
                    schema_path=(Path(__file__).resolve().parents[1]
                                 / "schema" / "source-obligation-scope-inventory.schema.json"),
                    expected_file_record=pipeline_scope_record,
                )
            except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
                raise SystemExit(f"invalid bound obligation scope inventory: {exc}") from exc
            if scope_file_record["sha256"] != obligation_scope_inventory_sha256:
                raise SystemExit("obligation scope inventory changed between reads")
        input_sha256 = hashlib.sha256(ledger_bytes).hexdigest()
        host_receipts = pipeline_manifest.get("host_review_receipts")
        semantic_ledger_receipt = (
            host_receipts.get("semantic_review_ledger")
            if isinstance(host_receipts, dict) else None
        )
        expected_semantic_ledger_sha256 = (
            semantic_ledger_receipt.get("sha256")
            if isinstance(semantic_ledger_receipt, dict) else None
        )
        ingress_errors = current_binding_errors + validate_manual_review_ledger_ingress(
            manual_review_ledger,
            expected_binding=expected_binding,
            expected_ledger_sha256=pipeline_manifest.get("manual_review_ledger_input_sha256"),
            actual_ledger_sha256=input_sha256,
            expected_semantic_review_ledger_sha256=expected_semantic_ledger_sha256,
        )
        if ingress_errors:
            raise SystemExit(
                "invalid manual-review current-run binding:\n" + "\n".join(ingress_errors)
            )
        manual_review_ingress_record = {
            "status": "validated",
            "case_id": expected_binding["case_id"],
            "run_id": expected_binding["run_id"],
            "ledger_input_sha256": input_sha256,
            "binding": copy.deepcopy(expected_binding),
        }
        manual_review_ledger = filter_manual_marker_ledger(manual_review_ledger)
    raw_content_instances = spec.get("content_instances", spec.get("cover_field_instances", []))
    content_instance_source_bindings: dict[str, list[dict[str, Any]]] = {}
    content_instance_source_binding_record: dict[str, Any] = {"status": "not_required", "count": 0}
    if isinstance(raw_content_instances, list) and raw_content_instances:
        required_source_artifacts = (
            args.source_clauses, args.source_evidence,
            args.source_evidence_context, args.source_extraction_manifest,
        )
        if any(path is None for path in required_source_artifacts):
            raise SystemExit(
                "content-instance application requires current clauses, evidence, "
                "evidence-context, and extraction-manifest artifacts"
            )
        try:
            clause_data = strict_json_read(args.source_clauses)
            source_clauses = (
                clause_data if isinstance(clause_data, list)
                else clause_data.get("clauses", []) if isinstance(clause_data, dict)
                else None
            )
            source_evidence_doc = load_json(args.source_evidence)
            source_evidence_context = load_json(args.source_evidence_context)
            source_extraction_manifest = load_json(args.source_extraction_manifest)
            binding_errors, content_instance_source_bindings = validate_content_instance_source_bindings(
                spec, source_clauses, source_evidence_doc,
                source_extraction_manifest, source_evidence_context,
                clause_artifact_sha256=hashlib.sha256(args.source_clauses.read_bytes()).hexdigest(),
                document_evidence_artifact_sha256=hashlib.sha256(
                    args.source_evidence.read_bytes()
                ).hexdigest(),
                evidence_context_artifact_sha256=hashlib.sha256(
                    args.source_evidence_context.read_bytes()
                ).hexdigest(),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"cannot validate content-instance source artifacts: {exc}") from exc
        if binding_errors:
            raise SystemExit(
                "invalid content-instance source binding:\n" + "\n".join(binding_errors)
            )
        content_instance_source_binding_record = {
            "status": "validated",
            "count": len(content_instance_source_bindings),
            "source_clauses": str(args.source_clauses.resolve()),
            "source_clauses_sha256": hashlib.sha256(args.source_clauses.read_bytes()).hexdigest(),
            "source_evidence": str(args.source_evidence.resolve()),
            "source_evidence_sha256": hashlib.sha256(args.source_evidence.read_bytes()).hexdigest(),
            "source_evidence_context": str(args.source_evidence_context.resolve()),
            "source_evidence_context_sha256": hashlib.sha256(
                args.source_evidence_context.read_bytes()
            ).hexdigest(),
            "source_extraction_manifest": str(args.source_extraction_manifest.resolve()),
            "source_extraction_run_id": source_extraction_manifest.get("run_id"),
            "source_extraction_manifest_sha256": hashlib.sha256(
                args.source_extraction_manifest.read_bytes()
            ).hexdigest(),
        }
    elif raw_content_instances not in ([], None):
        raise SystemExit("invalid content_instances container")
    if args.source_clauses:
        try:
            clause_data = strict_json_read(args.source_clauses)
            source_clauses = (
                clause_data if isinstance(clause_data, list)
                else clause_data.get("clauses", []) if isinstance(clause_data, dict)
                else None
            )
            if not isinstance(source_clauses, list):
                raise ValueError("source clauses must be a JSON array")
            table_clause_present = any(
                isinstance(clause, dict) and isinstance(clause.get("text"), str)
                and re.search(r"三线表|外边框线|内边框线", clause["text"])
                for clause in source_clauses
            )
            if table_clause_present:
                if args.source_extraction_manifest is None:
                    requirement_source = None
                    source_binding = {
                        "status": "blocked",
                        "findings": [{
                            "code": "requirements_extraction_manifest_missing",
                            "reason": "source-derived table rules require the current extraction manifest",
                        }],
                    }
                else:
                    requirement_source, source_binding = resolve_bound_requirement_docx(
                        args.source_extraction_manifest, args.source_clauses, args.format_spec,
                        pipeline_manifest_path=args.pipeline_manifest,
                    )
                source_table_contract = compile_source_table_contract(
                    requirement_source or args.input, source_clauses, spec,
                    source_binding=source_binding,
                    official_template_docx=args.official_template,
                )
            else:
                source_table_contract = compile_source_table_contract(
                    args.input, source_clauses, spec,
                    official_template_docx=args.official_template,
                )
            source_table_contract_findings = [
                {"role": "table", "property": item.get("code", "source_table_contract"),
                 "failure_type": item.get("code", "source_table_contract"),
                 "template_value": item, "required_value": "source-bound executable table contract",
                 "reason": item.get("reason", "source table contract compilation failed")}
                for item in source_table_contract.get("findings", [])
            ]
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            source_table_contract = {"status": "blocked", "contract": None,
                                     "findings": [{"code": "source_table_contract_input_invalid",
                                                   "reason": f"{type(exc).__name__}: {exc}"}]}
            source_table_contract_findings = [{
                "role": "table", "property": "source_table_contract_input_invalid",
                "failure_type": "source_table_contract_input_invalid",
                "required_value": "source-bound executable table contract",
                "reason": f"{type(exc).__name__}: {exc}",
            }]
        if source_table_contract.get("status") == "compiled":
            effective_errors = load_and_validate(
                spec,
                Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json",
                allow_missing_required_metadata=args.output_policy == "review_draft",
            )
            if effective_errors:
                raise SystemExit("compiled source table contract is invalid:\n" + "\n".join(effective_errors))
    if args.source_clauses and args.source_extraction_manifest:
        try:
            requirement_source, paper_source_binding = resolve_bound_requirement_docx(
                args.source_extraction_manifest, args.source_clauses, args.format_spec,
                pipeline_manifest_path=args.pipeline_manifest,
            )
            paper_spacing_contract = compile_source_paper_spacing(
                requirement_source or args.input, source_clauses, spec, source_binding=paper_source_binding,
            )
        except (OSError, ValueError, TypeError, UnboundLocalError) as exc:
            paper_spacing_contract = {"status":"blocked","reason":str(exc)}
        if paper_spacing_contract.get("status") == "compiled_pending_execution":
            effective_errors = load_and_validate(
                spec,
                Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json",
                allow_missing_required_metadata=args.output_policy == "review_draft",
            )
            if effective_errors:
                raise SystemExit("compiled source paper and spacing contract is invalid:\n" + "\n".join(effective_errors))
        if paper_spacing_contract.get("status") == "blocked":
            paper_spacing_findings.append({
                "role":"page", "property":"source_paper_spacing_contract",
                "template_value":paper_spacing_contract, "required_value":"unambiguous exact source binding",
                "reason":paper_spacing_contract.get("reason"),
            })
    explicit_raw = load_json(args.style_map) if args.style_map else {}
    source_mappings = explicit_raw.get("mappings", explicit_raw)
    explicit = {role: value.get("style_name") if isinstance(value, dict) else value
                for role, value in source_mappings.items()}
    # The style analyzer ranks target styles using samples. A winning style
    # may be shared by different source roles, such as chapter and reference
    # headings. Only caller-declared mappings add source role authority.
    source_explicit = {
        role: name for role, name in explicit.items()
        if not (isinstance(source_mappings[role], dict)
                and source_mappings[role].get("resolved_by") == "rule")
    }
    # The execution spec is already filtered by source/capability scope.
    # A template's complete style snapshot must not fill missing properties
    # (or empty unsupported roles) with new execution authority.
    header_execution_spec, header_source_deferrals, deferred_header_requirement_ids = (
        _header_execution_projection(spec) if args.output_policy == "review_draft" else (spec, [], set())
    )
    effective_roles = {
        role: merge_role_style_defaults({}, role_spec)
        for role, role_spec in header_execution_spec.get("roles", {}).items() if role_spec
    }
    effective_roles = document_font_safe_roles(spec, effective_roles)
    requested_compliance_mode = args.compliance_mode or spec.get("compliance_mode", "supported_subset")
    compliance_mode = (
        "supported_subset" if args.output_policy == "review_draft"
        else requested_compliance_mode
    )
    semantic_issue_ledger = None
    confirmed_semantic_issue_ids: set[str] = set()
    semantic_issue_confirmations: list[dict[str, Any]] = []
    semantic_issue_binding: dict[str, Any] | None = None
    if args.semantic_issue_ledger:
        try:
            semantic_issue_ledger = load_json(args.semantic_issue_ledger)
            confirmed_semantic_issue_ids = validate_bound_ledger_for_spec(
                semantic_issue_ledger, spec,
            )
            semantic_issue_confirmations = copy.deepcopy(
                semantic_issue_ledger.get("confirmations", [])
            )
            semantic_issue_binding = copy.deepcopy(semantic_issue_ledger.get("binding"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"invalid semantic issue ledger: {exc}") from exc
    blockers = format_spec_blockers(
        spec, compliance_mode, confirmed_semantic_issue_ids,
        review_draft_manual_ledger=(
            manual_review_ledger if args.output_policy == "review_draft" else None
        ),
        allow_source_bound_review_draft_conflicts=(args.output_policy == "review_draft"),
    )
    preview_bypassed_blockers = []
    preview_mode = args.preview_placeholders or args.output_policy == "review_draft"
    if preview_mode:
        if compliance_mode != "supported_subset":
            raise SystemExit("review-draft placeholders require supported-subset application mode")
        if args.output_policy == "review_draft":
            if review_draft_unresolved_clauses_have_markers(
                spec, manual_review_ledger, confirmed_semantic_issue_ids,
            ):
                preview_bypassed_blockers = sorted(set(blockers) & {
                    "status_needs_clarification", "unresolved_clauses",
                })
        else:
            preview_bypassed_blockers = sorted(set(blockers) & {
                "status_needs_clarification", "unresolved_clauses", "open_questions",
            })
        blockers = [item for item in blockers if item not in preview_bypassed_blockers]
    if blockers:
        raise SystemExit(f"refusing to apply a blocked format spec: {', '.join(blockers)}")
    capability_report = None
    capability_report_validated = False
    if args.capability_report:
        try:
            capability_report = load_json(args.capability_report)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise SystemExit(f"cannot read capability preflight report: {exc}") from exc
        capability_errors = validate_capability_report_for_apply(
            capability_report,
            report_path=args.capability_report,
            format_spec_path=args.format_spec,
            spec=spec,
            compliance_mode=compliance_mode,
            source_clauses_path=args.source_clauses,
            pipeline_manifest=pipeline_manifest,
        )
        if capability_errors:
            raise SystemExit(
                "capability preflight is invalid or blocks this application:\n"
                + "\n".join(capability_errors)
            )
        capability_report_validated = True
    elif args.require_submission_ready:
        raise SystemExit("--require-submission-ready requires a current capability report")
    if args.require_submission_ready and pipeline_manifest is None:
        raise SystemExit("--require-submission-ready requires a current pipeline manifest")
    evaluation_unit_errors, expected_evaluation_units_by_requirement = (
        validate_current_evaluation_units(
            spec, pipeline_manifest=pipeline_manifest,
            source_clauses_path=args.source_clauses,
            source_extraction_manifest_path=args.source_extraction_manifest,
        )
    )
    if evaluation_unit_errors:
        raise SystemExit(
            "evaluation-unit source integrity validation failed:\n"
            + "\n".join(evaluation_unit_errors)
    )
    ordered_scope_anchors = None
    if _ordered_scope_instance_ids(spec, content_instance_source_bindings):
        # Bind the same verified bytes as the in-memory Document before any
        # header, appendix, cover or declaration operation can move nodes.
        scoped_input = args.input.read_bytes()
        doc = Document(BytesIO(scoped_input))
        ordered_scope_anchors = _verified_ordered_target_anchors(
            doc, spec, content_instance_source_bindings, args.input.resolve(),
            hashlib.sha256(scoped_input).hexdigest(),
        )
        del scoped_input
    else:
        doc = Document(args.input)
    from toc_refresh import cache_preserved_row_style_snapshot, assert_cache_preserved_row_styles
    preserved_toc_row_styles = cache_preserved_row_style_snapshot(doc)
    if preserved_toc_row_styles and effective_roles.get("toc"):
        raise SystemExit("toc_cache_preserved_style_mutation_forbidden: explicit TOC role conflicts with ambiguous preserved identities")
    source_drawing_baseline = audit_drawing_line_boxes(doc)
    # TOC compatibility must use early ownership; the separate 1.0.3
    # execution snapshot below is taken after section/cover preparation.
    from toc_heading_fonts import bound_heading_plan, compact_toc_heading_fonts, audit_toc_heading_fonts
    toc_source_bindings = build_source_role_bindings(doc, explicit_mappings=source_explicit)
    toc_heading_plan = bound_heading_plan(doc, toc_source_bindings)
    original_style_ids = {style.style_id for style in doc.styles}
    preserved_source_style_roles: set[str] = set()
    source_math_signature = _equation_math_signature(doc)
    prepared_header_layout = prepare_header_scope_boundaries(doc, header_execution_spec)
    original_source_paragraphs = _content_instance_paragraphs(doc)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    header_scope_plan = compile_header_scope_plan(
        args.input, header_execution_spec, args.format_spec,
        document=doc, prepared_layout=prepared_header_layout,
    )
    header_scope_schema = Path(__file__).resolve().parents[1] / "schema" / "header-scope-plan.schema.json"
    header_scope_schema_errors = load_and_validate(header_scope_plan, header_scope_schema)
    if header_scope_schema_errors:
        raise SystemExit("invalid compiled header scope plan:\n" + "\n".join(header_scope_schema_errors))
    atomic_write_text(
        args.out_dir / "header-scope-plan.json",
        json.dumps(header_scope_plan, ensure_ascii=False, indent=2) + "\n",
    )
    if not header_scope_plan.get("valid"):
        raise SystemExit("header scope application blocked:\n" + json.dumps(
            header_scope_plan.get("findings", []), ensure_ascii=False, indent=2,
        ))
    if args.manual_review_items and isinstance(manual_review_ledger, dict):
        write_manual_review_ledger(args.manual_review_items, manual_review_ledger)
    # Keep the report field explicit for non-review-draft output policies too;
    # the serialized diagnostics below are shared by both paths.
    draft_scorecard: dict[str, Any] | None = None
    if args.output_policy == "review_draft":
        ensure_manual_review_styles(doc)
    mappings = {}; conflicts = []; created = []; claimed = {}
    page_num = spec.get("page", {}).get("page_number", {})
    selector_mappings = ({"heading_1": {"style_name": explicit["heading_1"]}}
                         if explicit.get("heading_1") else {})
    try:
        section_created = ensure_page_number_sections(doc, page_num, selector_mappings) if page_num else False
        preliminary_body_start = resolve_body_start_section(doc, page_num, selector_mappings) if page_num else 0
    except ValueError as exc:
        raise SystemExit(f"page-number application blocked: {exc}") from exc
    section_indices = _paragraph_section_indices(doc)
    source_role_bindings = build_source_role_bindings(doc, explicit_mappings=source_explicit)
    intended_role_paragraphs = {role: [p for p in all_body_paragraphs(doc)
        if source_role_bindings.bound(role, p)] for role in effective_roles}
    direct_story_property_roles = {
        role for role in ("header", "footer")
        if args.output_policy == "review_draft" and _property_only_role_spec(effective_roles.get(role, {}))
        and not (role == "header" and header_scope_plan.get("scoped"))
    }
    if spec.get("cover"):
        # Generated labels and values can share a paragraph. Changing its
        # shared font style would leak a value-only request to every label.
        direct_story_property_roles.update({"cover_field_label", "cover_field_value"} & effective_roles.keys())
    # Keyword fonts cover value spans, not their separately formatted labels.
    direct_story_property_roles.update({"keywords_zh", "keywords_en"} & effective_roles.keys())
    for role, role_spec in effective_roles.items():
        if role not in ROLE_STYLES and role not in explicit: continue
        structural_fallback = role not in explicit
        name, was_created = resolve_style(doc, role, explicit, claimed)
        # A mapped target is not source evidence. In particular, chapter text
        # in a header cannot make a header style the base of body headings.
        # Use the actual bound heading's style, irrespective of its display name.
        source_targets = intended_role_paragraphs.get(role, [])
        if (role in {"heading_1", "heading_2", "heading_3", "heading_4"}
                and source_targets and not any(_style_inherits(p.style, name) for p in source_targets)):
            name, was_created = source_targets[0].style.name, False
        source_name = name
        # Normal is shared by body prose, empty layout paragraphs, and often
        # table cells.  A semantic table rule must never shrink or otherwise
        # mutate Normal globally; route table content through its own style.
        if role == "table_text" and name == "Normal":
            name = _new_role_style(doc, role, source_name)
            was_created = name != source_name
        # A template may reuse Normal on covers, declarations, TOC and body. Do not
        # mutate that shared style globally when the requirement is body-scoped.
        if role == "body_text":
            used_before = any(p.style.name == source_name and section_indices.get(p._p, 0) < preliminary_body_start
                              for p in all_body_paragraphs(doc))
            if source_name == "Normal" or used_before:
                scoped_name = "Thesis Body Text"
                if scoped_name in style_names(doc):
                    name = scoped_name; was_created = False
                else:
                    scoped = doc.styles.add_style(scoped_name, WD_STYLE_TYPE.PARAGRAPH)
                    scoped.base_style = doc.styles[source_name]
                    name = scoped_name; was_created = True
        # A source style can be inherited by protected front/backmatter or
        # another semantic role. Isolate the target before mutating the shared
        # definition, not merely before relabelling direct paragraphs.
        protected_consumers = [p for p in _style_consumer_inventory(doc)
            if _style_inherits(p.style, name) and not _style_consumer_bound(source_role_bindings, role, p)]
        if protected_consumers:
            name = _isolated_role_style(doc, role, source_name, claimed, source_role_bindings)
            was_created = True
        if name != source_name:
            _mark_role_style(doc.styles[name], role)
        claimed[name] = role; style = doc.styles[name]
        before = style_snapshot(doc.styles[source_name], doc); expected = normalized_expected(style, role_spec)
        for item in diff_expected(before, expected): conflicts.append({"type": "template_requirement_conflict", "role": role, "style": source_name, **item})
        # Header/Footer styles can also be inherited by inactive variants.
        # Direct, active-instance execution below must not mutate that shared
        # style and thereby grant authority over an inactive source story.
        if role not in direct_story_property_roles:
            # Color is applied to authorized instances, since a style also
            # affects revisions and other content inheriting that definition.
            style_font = _without_run_color(role_spec).get("font")
            if style_font: set_font(style, style_font)
            if role_spec.get("paragraph"): set_paragraph(style, role_spec["paragraph"])
        mappings[role] = {"style_name": name, "source_style_name": source_name, "created": was_created,
                          "structural_fallback": structural_fallback,
                          "scope_start_section": preliminary_body_start if role == "body_text" else 0,
                          "before": before, "after": style_snapshot(style, doc)}
        if was_created: created.append(name)
    applied_paragraphs = {}
    execution_receipts: list[dict[str, Any]] = []
    heading_pagination_receipts: list[dict[str, Any]] = []
    body_paragraph_indices = {p._p: i for i, p in enumerate(doc.paragraphs)}
    nodes_by_element = {node.paragraph._p: node for node in iter_document_nodes(doc)}
    # More specific roles must claim paragraphs before broad body prose.  A
    # body style such as Normal is frequently shared by converter-emitted
    # captions; applying body_text first would relabel them and make both the
    # receipt and caption-object contracts internally contradictory.
    role_priority = {
        "thesis_title_zh": 5, "thesis_title_en": 5,
        "figure_caption": 10, "table_caption": 10,
        "toc_title": 10, "bibliography_heading": 10,
        # Semantic headings and keyword lines must claim a converter-emitted
        # generic Heading 1/Normal paragraph before broad roles do.
        "heading_acknowledgments": 15, "heading_appendix": 15,
        "heading_conclusion": 15, "heading_publications": 15,
        "heading_references": 15,
        "keywords_zh": 15, "keywords_en": 15,
        "equation": 20, "toc": 20, "table_text": 30, "body_text": 100,
    }
    from toc_refresh import toc_result_paragraphs
    toc_cached_elements = toc_result_paragraphs(doc)
    claimed_elements: set[Any] = set()
    for role, mapping in sorted(mappings.items(), key=lambda item: (role_priority.get(item[0], 50), item[0])):
        if role in {"header", "footer"}:
            applied_paragraphs[role] = 0
            continue
        count = 0
        role_spec = effective_roles[role]
        paragraphs = all_table_paragraphs(doc) if role == "table_text" else all_body_paragraphs(doc)
        for paragraph in paragraphs:
            if role != "toc" and paragraph._p in toc_cached_elements:
                continue
            if paragraph._p in claimed_elements:
                continue
            # Source semantics are immutable even after shared styles change.
            # Broad Normal/table rules must not consume protected structures.
            # Auxiliary captions and annotation text retain their own source
            # typography. A broad role or stale automatic caption-style map is
            # not permission to consume these unresolved specialized targets.
            protected_auxiliary_reasons = {
                "table_annotation_role_unresolved", "subfigure_caption_role_unresolved",
                "continued_table_caption_role_unresolved",
            }
            if (role in {"body_text", "table_text", "figure_caption", "table_caption"}
                    and protected_auxiliary_reasons.intersection(source_role_bindings.reason(paragraph))):
                continue
            if role_spec.get("font", {}).get("color") and role in {"figure_caption", "table_caption"}:
                other_caption = "table_caption" if role == "figure_caption" else "figure_caption"
                if matches_structural_detector(paragraph, other_caption):
                    continue
            if role == "body_text" and not source_role_bindings.body_allowed(paragraph):
                continue
            if role == "table_text" and not source_role_bindings.table_allowed(paragraph):
                continue
            if role in {"heading_1", "heading_2", "heading_3", "heading_4", "bibliography_entry"} and not source_role_bindings.bound(role, paragraph):
                continue
            section_index = section_indices.get(paragraph._p, 0)
            if role == "body_text" and section_index < mapping.get("scope_start_section", 0):
                continue
            eligible_styles = {mapping.get("source_style_name", mapping["style_name"]), mapping["style_name"]}
            # Unstyled table cells normally inherit Normal and are legitimate table
            # body candidates.  Do not, however, seize cells explicitly assigned a
            # different semantic style (for example Body Text), because that would
            # manufacture coverage for a missing declared table_text role.
            detector = structural_detector(role)
            # Converter-emitted semantic content can legitimately carry a
            # source style that differs from an official template's explicit
            # target style.  Only narrow detectors are allowed to bridge that
            # gap.  Table cells need an extra guard: Normal/untyped cells are
            # eligible, while cells already assigned another semantic style
            # must not be seized merely because they live inside a table.
            narrow_structural_roles = {
                "thesis_title_zh", "thesis_title_en",
                "figure_caption", "table_caption", "equation", "keywords_zh", "keywords_en",
                "heading_acknowledgments", "heading_appendix", "heading_conclusion",
                "heading_publications", "heading_references", "bibliography_heading", "toc_title",
            }
            detector_match = bool(detector and matches_structural_detector(paragraph, detector))
            if role == "toc":
                # Do not map the visible “目录” heading to the executable TOC
                # role.  Map only the real field paragraph; its cached result
                # may legitimately be empty until Word/WPS updates fields.
                structural_candidate = has_toc_field(paragraph)
            elif role == "table_text":
                # Location is the authoritative discriminator for ordinary
                # table-cell prose.  Exclude explicit nested semantics, but do
                # not require the cell's inherited style to match the style
                # selected from the official template: many converters emit a
                # named Body Text style in every cell.
                source_style = paragraph.style.name
                # Known converter defaults are safe to migrate.  Unknown named
                # styles remain protected because they may encode a nested
                # semantic role not represented by the current specification.
                generic_table_styles = {"Normal", "Compact"}
                nested_semantic = (is_display_equation(paragraph)
                                   or matches_structural_detector(paragraph, "figure_caption")
                                   or matches_structural_detector(paragraph, "table_caption"))
                structural_candidate = detector_match and not nested_semantic and (
                    source_style in eligible_styles | generic_table_styles
                )
            else:
                structural_candidate = detector_match and (
                    mapping.get("structural_fallback") or role in narrow_structural_roles or args.neutral_reference
                )
            if args.neutral_reference and role == "body_text" and paragraph.style.name in {"Normal", "Body Text"}:
                structural_candidate = True
            eligible_candidate = paragraph.style.name in eligible_styles
            if role == "toc":
                eligible_candidate = has_toc_field(paragraph)
            if ((role != "table_text" and source_role_bindings.bound(role, paragraph)) or structural_candidate
                    or (role not in {"table_text", "equation"} and eligible_candidate)):
                intended_role_paragraphs.setdefault(role, []).append(paragraph)
                old_style = paragraph.style.name
                heading_rule = _heading_pagination_rule(spec, role, role_spec)
                if heading_rule is not None and paragraph._p in body_paragraph_indices:
                    heading_pagination_receipts.extend(apply_heading_keep_with_next(doc, [{
                        "paragraph_index": body_paragraph_indices[paragraph._p],
                        "expected_xml_sha256": heading_paragraph_sha256(paragraph),
                        "role": role, "rule_source": heading_rule,
                    }], enabled=True))
                mapped_style = doc.styles[mapping["style_name"]]
                source_based_style = (
                    mapped_style.style_id not in original_style_ids
                    and mapped_style.base_style is not None
                    and mapped_style.base_style.style_id == paragraph.style.style_id
                )
                preserve_source_style = (
                    _color_only_role_spec(role_spec) or (
                    args.output_policy == "review_draft"
                    and (_property_only_role_spec(role_spec)
                         or (role.startswith("heading_") and not _style_inherits(paragraph.style, mapping["source_style_name"])))
                    and not source_based_style
                    )
                )
                if preserve_source_style:
                    preserved_source_style_roles.add(role)
                if not preserve_source_style and mapping["style_name"] != paragraph.style.name:
                    paragraph.style = mapping["style_name"]
                # TOC color is applied separately to complete field-result
                # paragraphs only; a TOC instruction can share a paragraph.
                direct_spec = _without_run_color(role_spec) if role == "toc" else role_spec
                apply_direct_format(paragraph, direct_spec, role=role); count += 1
                node = nodes_by_element.get(paragraph._p)
                execution_receipts.append({
                    "operation": "apply_role_format", "role": role,
                    "node_id": node.node_id if node else None,
                    "story": node.story if node else "document",
                    "container": node.container if node else "body",
                    "xml_order": node.xml_order if node else None,
                    "source_style_name": old_style,
                    "style_name": paragraph.style.name,
                    "value_kind": "object" if has_drawing(paragraph) else "text",
                    "value": paragraph.text[:240],
                    "_element": paragraph._p,
                })
                claimed_elements.add(paragraph._p)
        applied_paragraphs[role] = count
    numbering_changed, numbering_issues = apply_numbering(doc, mappings, effective_roles,
        {receipt["_element"]: receipt["role"] for receipt in execution_receipts
         if receipt["role"] in {"heading_1", "heading_2", "heading_3"}})
    apply_page(doc, spec.get("page", {}))
    try:
        # Compile only after semantic boundary creation, so the plan describes
        # the exact section topology that will be serialized.  The executor is
        # the sole PAGE-field and pgNumType mutator; header content remains a
        # separate story-content operation until its plan schema is introduced.
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            doc.save(handle.name)
            applied_section_plan = compile_section_plan(
                spec, handle.name,
                preserve_unresolved_front=args.output_policy == "review_draft",
            )
        if not applied_section_plan.get("valid"):
            raise ValueError("compiled SectionPlan is invalid: " + json.dumps(
                applied_section_plan.get("findings", []), ensure_ascii=False))
        scope_execution_deferrals = copy.deepcopy(header_source_deferrals) + [
            copy.deepcopy(item) for item in applied_section_plan.get("findings", [])
            if item.get("code") == "front_selector_unresolved_preserved"]
        section_execution = execute_section_plan(
            doc, applied_section_plan,
            alignment=spec.get("page", {}).get("page_number", {}).get("alignment"),
            footer_font=effective_roles.get("footer", {}).get("font"),
        )
        expected_body_start = int(applied_section_plan["body_start_section"] or 1) - 1
        # Header/footer text formatting is intentionally invoked without a
        # page-number rule; pagination has already been applied from the plan.
        # PAGE-field placement/alignment belongs exclusively to the compiled
        # SectionPlan.  Do not let the generic footer role overwrite the
        # executor's centered footer paragraph with body-style alignment.
        story_roles = dict(effective_roles)
        if not (args.output_policy == "review_draft"
                and _property_only_role_spec(story_roles.get("footer", {}))):
            footer_color = story_roles.pop("footer", {}).get("font", {}).get("color")
            if footer_color is not None:
                story_roles["footer"] = {"font": {"color": footer_color}}
        header_footer_changed = apply_headers_footers(
            doc, story_roles, {}, mappings, {}, header_scope_plan=header_scope_plan,
            preserve_source_styles=args.output_policy == "review_draft",
            preserve_page_paragraph_layout=bool(page_num),
            property_deferrals=scope_execution_deferrals,
        )
        if args.output_policy == "review_draft":
            for role in ("header", "footer"):
                if (_property_only_role_spec(story_roles.get(role, {}))
                        and not (role == "header" and header_scope_plan.get("scoped"))):
                    preserved_source_style_roles.add(role)
        # Stable report compatibility: these counters now come from the
        # SectionPlan execution evidence rather than a second pagination path.
        pagination_stories = section_execution.get("stories", [])
        header_footer_changed["page_fields_removed"] = sum(
            int(item.get("removed_page_fields", 0)) for item in pagination_stories
        )
        header_footer_changed["page_numbers"] = sum(
            1 for section in applied_section_plan.get("sections", []) if section.get("numbered")
        )
    except ValueError as exc:
        raise SystemExit(f"page-number application blocked: {exc}") from exc
    moved = {}; caption_graph: list[dict[str, Any]] = []
    for role in ("figure_caption", "table_caption"):
        pos = spec.get("roles", {}).get(role, {}).get("position")
        if pos and role in mappings:
            moved[role], position_issues, role_graph = reposition_captions(
                doc, role, mappings[role]["style_name"], pos)
            numbering_issues.extend(position_issues)
            caption_graph.extend(role_graph)
    caption_separator_repairs = normalize_caption_separators(doc, spec.get("roles", {}), mappings)
    table_execution_spec, table_scope_deferrals, deferred_table_requirement_ids = (
        _review_table_execution_spec(doc, spec, mappings, source_table_contract)
        if args.output_policy == "review_draft" else (spec.get("tables", {}), [], set())
    )
    scope_execution_deferrals.extend(table_scope_deferrals)
    table_changes = apply_table_rules(doc, table_execution_spec, mappings)
    pagination_changes = apply_object_pagination(doc, mappings, spec.get("objects", {}), spec.get("tables", {}))
    toc_fields_updated = set_toc_depth(doc, spec.get("document_structure", {}).get("toc_depth"))
    appendix_changes = apply_appendix_rules(doc, spec.get("appendices", {}))
    equation_paragraph_spec = effective_roles.get("equation", {}).get("paragraph", {})
    equation_changes = apply_equation_layout(
        doc, spec.get("equations", {}), paragraph_spec=equation_paragraph_spec,
        font_spec=effective_roles.get("equation", {}).get("font", {}),
        evidence_dir=args.out_dir/"equation-geometry",
    )
    if equation_changes["equation_tab_layout_unresolved"]:
        equation_findings = audit_equation_layout(doc, spec.get("equations", {}),
            paragraph_spec=equation_paragraph_spec, evidence_dir=args.out_dir/"equation-geometry")
        return _equation_blocked_report(args, equation_changes, equation_findings)
    cover_contract = compile_cover_contract(spec.get("cover", {}), spec.get("thesis_profile", {})) if spec.get("cover") else {}
    cover_spans: list[_CoverSpan] = []
    retired_cover_targets: set[Any] = set()
    try:
        cover_changes = apply_cover(
            doc, spec.get("cover", {}), spec.get("thesis_profile", {}), cover_contract, mappings,
            role_specs=effective_roles, generated_targets=cover_spans,
            retired_targets=retired_cover_targets,
        )
    except _CoverOwnershipError as exc:
        report = {
            "valid": False, "pipeline_valid": False, "supported_subset_valid": False,
            "format_ready": False, "submission_ready": False, "review_draft_ready": False,
            "diagnostic_draft_generated": False, "overall_status": "manual_review_required",
            "failure_type": "cover_ownership_unresolved", "reason": str(exc),
            "output_policy": args.output_policy, "output_docx": None,
            "requested_output_docx": str(args.output), "output_updated": False,
            "existing_output_preserved": args.output.exists(),
            "source_docx_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
            "findings": [{"role": "cover", "property": "ownership", "reason": str(exc)}],
        }
        atomic_write_text(args.out_dir / "validation-report.json",
                          json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False))
        return 1
    # Retain all live source bindings, including equal text beyond the cover.
    for role in _LINEAR_COVER_ROLES.intersection(intended_role_paragraphs):
        intended_role_paragraphs[role] = [
            p for p in intended_role_paragraphs[role] if p._p not in retired_cover_targets
        ]
    for span in cover_spans:
        intended_role_paragraphs.setdefault(span.role, []).append(span.paragraph)
    declaration_changes = apply_declarations(
        doc, spec.get("declarations", {}), resource_items(spec)
    )
    content_instance_audit = apply_content_instance_overrides(
        doc, spec, mappings, content_instance_source_bindings,
        target_source_document=args.input,
        source_paragraphs=original_source_paragraphs,
        ordered_scope_anchors=ordered_scope_anchors,
    )
    pending_content = insert_missing_content_placeholders(
        doc, spec, mappings, review_draft=args.output_policy == "review_draft",
    )
    keyword_separator_repairs = normalize_keyword_separators(
        doc, resolve_profile_constraints(spec), mappings,
    )
    drawing_line_box_changes = apply_drawing_line_box_safety(doc)
    manual_review_document_ledger = manual_review_ledger
    if args.output_policy == "review_draft":
        pending_cover_fields = cover_changes.get("metadata_pending_fields", [])
        if pending_cover_fields:
            if manual_review_document_ledger is None:
                raise SystemExit(
                    "review-draft cover markers require a current-run-bound manual-review ledger; "
                    "provide --manual-review-items and --pipeline-manifest"
                )
            cover_items = []
            for field_id in sorted(set(pending_cover_fields)):
                source_code = f"missing_cover_metadata:{field_id}"
                cover_items.append({
                    "source_type": "input_prerequisite",
                    "source_code": source_code,
                    "source_codes": [source_code],
                    "category": "input_prerequisite",
                    "clause_ids": [],
                    "requirement_ids": [],
                    "question_ids": [],
                    "evidence_ids": [],
                    "source_text": f"封面字段 {field_id} 缺少已确认的 metadata",
                    "reason": (
                        f"当前运行没有提供 thesis_profile.cover_metadata.{field_id}；"
                        "草稿使用中性占位符。"
                    ),
                    "action": "补充或确认该字段后，以 submission 模式重新开始一轮新运行。",
                    "placeholder_text": f"【待提供：{field_id}】",
                    "original_blocking": True,
                    "release_gate": True,
                })
            manual_review_document_ledger = add_manual_review_items(
                copy.deepcopy(manual_review_document_ledger), cover_items,
            )
            if args.manual_review_items:
                write_manual_review_ledger(
                    args.manual_review_items, manual_review_document_ledger,
                )
        constraint_items = manual_review_constraint_items(
            resolve_profile_constraints(spec)
        )
        if constraint_items:
            normalized_constraint_items = []
            for item in constraint_items:
                normalized = copy.deepcopy(item)
                source_code = f"format_constraint:{normalized.get('source_text', 'unknown')}"
                normalized.setdefault("source_code", source_code)
                normalized.setdefault("source_codes", [source_code])
                normalized.setdefault(
                    "placeholder_text",
                    f"【待人工处理：{normalized.get('source_text', '格式语义约束')}】",
                )
                normalized["release_gate"] = True
                normalized_constraint_items.append(normalized)
            if manual_review_document_ledger is not None:
                manual_review_document_ledger = add_manual_review_items(
                    copy.deepcopy(manual_review_document_ledger), normalized_constraint_items,
                )
                # These constraints are discovered from the exact current
                # format-spec during application.  Keep the authoritative
                # sidecar in sync with the visible red markers.
                if args.manual_review_items:
                    write_manual_review_ledger(
                        args.manual_review_items, manual_review_document_ledger,
                    )
            else:
                raise SystemExit(
                    "review-draft format-constraint markers require a current-run-bound "
                    "manual-review ledger; provide --manual-review-items and --pipeline-manifest"
                )
    # Findings are collected against the document before review markers are
    # appended.  This prevents the marker page itself from manufacturing role
    # coverage or changing the semantic audit.  The complete ledger and its
    # visible red page are added after all post-serialization findings are
    # known below.
    manual_review_markers: list[dict[str, Any]] = []
    manual_review_marker_audit: dict[str, Any] = {}
    # Structural generators can insert content before already formatted
    # paragraphs.  Resolve stable node ids only after all such mutations.
    # lxml may hand out distinct Python proxy objects for the same underlying
    # paragraph, so a dictionary keyed by the proxy can miss after body
    # insertions.  Resolve by XML-element equality after generators finish;
    # this keeps positional node_ids synchronized with the serialized body.
    final_nodes = list(iter_document_nodes(doc))
    consumed_node_ids: set[str] = set()
    for receipt in execution_receipts:
        element = receipt.pop("_element")
        if element in retired_cover_targets and receipt["role"] in _LINEAR_COVER_ROLES:
            # Do this before matching identical text. A replacement must not
            # consume another live paragraph's serialized receipt.
            receipt.update({"node_id": None, "xml_order": None, "superseded": True,
                            "superseded_by": "cover_compiler"})
            continue
        node = next((candidate for candidate in final_nodes
                     if candidate.node_id not in consumed_node_ids
                     and candidate.paragraph._p is element), None)
        if node is None:
            # Element proxy identity is not stable across every lxml traversal.
            # Fall back to the receipt's serialized semantic signature and
            # consume matches in document order, preserving duplicate text.
            node = next((candidate for candidate in final_nodes
                         if candidate.node_id not in consumed_node_ids
                         and candidate.paragraph.style.name == receipt["style_name"]
                         and candidate.paragraph.text[:240] == receipt["value"]
                         and ("object" if has_drawing(candidate.paragraph) else "text") == receipt["value_kind"]), None)
        if node:
            consumed_node_ids.add(node.node_id)
            receipt.update({"node_id": node.node_id, "story": node.story,
                            "container": node.container, "xml_order": node.xml_order})
    staged_output = sibling_temp(args.output)
    try:
        document_font_execution = apply_document_font(doc, spec)
        for role in ("header", "footer"):
            if role in effective_roles:
                inventory = (
                    _existing_active_story_paragraphs(doc, role)
                    if role in preserved_source_style_roles else
                    [p for _, p in _format_instance_inventory(doc)]
                )
                intended_role_paragraphs[role] = [p for p in inventory
                    if str(p.part.partname).startswith("/word/" + role)
                    and p._p.xpath(".//w:t[normalize-space()]|.//w:fldSimple|.//w:instrText") ]
        # Bind all local required-role duties before report insertion. A stale
        # aggregate projection or diagnostic prose cannot supply/erase a witness.
        structural_roles = set(spec.get("document_structure", {}).get("required_roles", []))
        for requirement in spec.get("requirements", []):
            if requirement.get("role") == "document_structure":
                structural_roles.update(requirement.get("properties", {}).get("required_roles", []))
        structure_instance_targets = _capture_role_instance_targets(doc, {
            role: [p for p in all_body_paragraphs(doc) if source_role_bindings.bound(role, p)]
            for role in structural_roles}, measure_toc=False)
        # Layout changes invalidate cached TOC pages. Request native refresh;
        # never calculate page numbers from physical PDF offsets.
        from toc_style_contract import (bound_toc_style_rules, apply_toc_style_rules,
                                        bound_complex_toc_scope, audit_toc_style_rules,
                                        bound_written_toc_color, corroborate_written_toc_levels)
        # Cached-format appearance alone supplies no level-style authority.
        toc_style_contract = bound_toc_style_rules(args.official_template)
        # Never resolve a written/template authority conflict implicitly, even
        # when one leaf happens to match. A level-merging policy would require
        # separate source evidence and accounting for unsupported properties.
        written_toc = bool(spec.get('roles', {}).get('toc')) or any(
            item.get('role') == 'toc' and bool(item.get('properties'))
            for item in spec.get('requirements', []) if isinstance(item, dict))
        from requirements_engine import toc_level_subject
        written_toc = written_toc or any(
            toc_level_subject(str(c.get("text", ""))) for c in source_clauses if isinstance(c, dict)
        )
        corroborated_toc = None
        if written_toc and toc_style_contract['status'] == 'ready' and paper_spacing_contract.get('status') == 'compiled_pending_execution':
            toc_role = spec.get('roles', {}).get('toc', {})
            toc_reqs = [item.get('properties') for item in spec.get('requirements', [])
                        if isinstance(item, dict) and item.get('role') == 'toc' and item.get('properties')]
            if toc_reqs and all(props == toc_role for props in toc_reqs):
                corroborated_toc = corroborate_written_toc_levels(
                    doc, toc_style_contract, toc_role, source_clauses, requirement_source, paper_source_binding,
                )
        if corroborated_toc is not None:
            toc_style_contract = corroborated_toc
        elif written_toc and toc_style_contract['status'] == 'ready':
            toc_style_contract = copy.deepcopy(toc_style_contract)
            toc_style_contract['status'] = 'unhandled_preserved'
            toc_style_contract['rules'] = {}
            toc_style_contract['findings'].append({
                'code': 'toc_style_written_authority_present',
                'reason': 'Explicit written TOC properties take priority; template level extension not applied.'})
        toc_color = effective_roles.get("toc", {}).get("font", {}).get("color")
        level_contract = (
            bound_written_toc_color(doc, args.format_spec, toc_color) if toc_color else toc_style_contract
        )
        toc_style_application = apply_toc_style_rules(
            doc, level_contract, scope_resolver=bound_complex_toc_scope,
            set_font=set_font, set_paragraph=set_paragraph)
        if toc_color and toc_style_contract["status"] != "not_required":
            toc_style_application["template_level_contract"] = toc_style_contract
        level_colors = {
            item["style_id"]: item["properties"]["font"]["color"]
            for item in toc_style_application["changes"]
            if "color" in item["properties"].get("font", {})
        }
        if toc_color or level_colors:
            eligible, unresolved = bound_complex_toc_scope(doc, {"TOC"})
            if not unresolved:
                for paragraph in all_body_paragraphs(doc):
                    if paragraph._p not in eligible:
                        continue
                    color = toc_color or level_colors.get(paragraph.style.style_id)
                    if color:
                        for run in _paragraph_runs_including_nested(paragraph):
                            set_editable_run_rgb(run._r, color)
                        if toc_color:
                            intended_role_paragraphs.setdefault("toc", []).append(paragraph)
        toc_heading_fonts = compact_toc_heading_fonts(doc, toc_heading_plan, toc_style_application)
        from toc_refresh import request_toc_refresh
        toc_refresh_request = request_toc_refresh(
            doc, apply=True, request_document_update=False)
        # Bind after sanctioned formatting and dirty flags. Compare the entire
        # paragraph, including those flags, again on both serialized readbacks.
        role_instance_targets = _capture_role_instance_targets(
            doc, intended_role_paragraphs, cover_spans=cover_spans, toc_application=toc_style_application,
        )
        assert_cache_preserved_row_styles(doc,preserved_toc_row_styles)
        doc.save(staged_output)
        canonicalize_docx_zip(staged_output)
        staged_doc = Document(staged_output)
        assert_cache_preserved_row_styles(staged_doc,preserved_toc_row_styles)
        toc_serialized_sha = hashlib.sha256(staged_output.read_bytes()).hexdigest()
        toc_heading_fonts['serialized_docx_sha256'] = toc_serialized_sha
        toc_style_application['serialized_docx_sha256'] = toc_serialized_sha
        toc_heading_fonts['serialized_audit'] = audit_toc_heading_fonts(staged_doc, toc_heading_fonts)
        if not toc_heading_fonts['serialized_audit']['valid']:
            raise ValueError('serialized heading font compaction differs; refusing commit')
        toc_style_application['serialized_audit'] = audit_toc_style_rules(staged_doc, toc_style_application)
        if not toc_style_application['serialized_audit']['valid']:
            raise ValueError('serialized TOC style definitions differ; refusing commit')
        equation_findings = audit_equation_layout(staged_doc, spec.get("equations", {}),
            paragraph_spec=equation_paragraph_spec, evidence_dir=args.out_dir/"equation-geometry")
        if not equation_reflow.integrity_matches(source_math_signature,
                _equation_math_nodes(staged_doc), equation_changes.get("layout_repairs", [])):
            equation_findings.append({"role": "equations", "property": "math_content_integrity",
                                      "failure_type": "equation_math_content_changed",
                                      "requires_manual_review": True})
        if equation_findings:
            return _equation_blocked_report(args, equation_changes, equation_findings)
        commit_files([(staged_output, args.output)])
    finally:
        staged_output.unlink(missing_ok=True)
    write = lambda name, data: atomic_write_text(
        args.out_dir / name,
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
    )
    write("toc-refresh-request.json", toc_refresh_request)
    write("toc-style-application.json", toc_style_application)
    write("toc-heading-fonts.json", toc_heading_fonts)
    write("style-map.json", mappings); write("conflicts.json", conflicts)
    bound_role_receipt = {"schema_version": "1.0",
        "records": source_role_bindings.records, "findings": source_role_bindings.findings}
    write("source-role-bindings.json", bound_role_receipt)
    write("toc-source-role-bindings.json", {"schema_version": "1.0",
        "records": toc_source_bindings.records, "findings": toc_source_bindings.findings})
    write("role-instance-targets.json", {"schema_version": "1.0", "targets": role_instance_targets})
    write("section-plan-applied.json", applied_section_plan)
    write("scope-execution-deferrals.json", {"schema_version": "1.0", "findings": scope_execution_deferrals})
    write("section-execution.json", section_execution)
    write("caption-object-graph.json", {"schema_version": "1.0", "bindings": caption_graph})
    write("content-instance-audit.json", {
        "schema_version": "1.0",
        "policy": "match_existing_literal_text_only",
        "instances": content_instance_audit,
        "counts": {
            "total": len(content_instance_audit),
            "applied": sum(item.get("status") == "applied" for item in content_instance_audit),
            "shared_style_present": sum(item.get("status") == "shared_style_present" for item in content_instance_audit),
            "not_present": sum(item.get("status") == "not_present" for item in content_instance_audit),
        },
    })
    write("cover-contract.json", cover_contract)
    write("deterministic-content-repairs.json", {
        "schema_version": "1.1",
        "policy": "contract-bound_caption_and_keyword_separator_normalization_and_object-safe_line_boxes",
        "keyword_separator_repairs": keyword_separator_repairs,
        "caption_separator_repairs": caption_separator_repairs,
        "drawing_line_box_changes": drawing_line_box_changes,
    })
    if source_table_contract.get("status") != "not_applicable":
        write("source-table-contract.json", source_table_contract)
    if paper_spacing_contract.get("status") != "not_applicable":
        write("source-paper-spacing-contract.json", paper_spacing_contract)
    write("heading-pagination-receipts.json", {"schema_version": "1.0", "receipts": heading_pagination_receipts})
    write("execution-receipts.json", {"schema_version": "1.0", "receipts": execution_receipts})
    # Re-open the serialized file before validation to catch OOXML round-trip errors.
    check = Document(args.output); findings = []; coverage_warnings = []
    content_instance_actual_by_id = audit_serialized_content_instance_targets(
        check, content_instance_audit,
    )
    write("content-instance-audit.json", {
        "schema_version": "1.0",
        "policy": "match_existing_literal_text_only",
        "instances": content_instance_audit,
        "counts": {
            "total": len(content_instance_audit),
            "applied": sum(item.get("status") == "applied" for item in content_instance_audit),
            "shared_style_present": sum(item.get("status") == "shared_style_present" for item in content_instance_audit),
            "not_present": sum(item.get("status") == "not_present" for item in content_instance_audit),
            "serialized_target_verified": sum(
                item.get("serialized_target_status") == "verified" for item in content_instance_audit
            ),
        },
    })
    findings.extend(source_table_contract_findings)
    findings.extend(paper_spacing_findings)
    document_font_findings = audit_document_font(args.output, spec)
    findings.extend(document_font_findings)
    write("document-font-audit.json", {
        "schema_version": "1.0", "execution": document_font_execution,
        "serialized_docx_sha256": hashlib.sha256(args.output.read_bytes()).hexdigest(),
        "status": "failed" if document_font_findings else "passed",
        "findings": document_font_findings,
    })
    render_report = load_json(args.render_report) if args.render_report else None
    serialized_nodes = {node.node_id: node for node in iter_document_nodes(check)}
    receipt_audit = []
    for receipt in execution_receipts:
        node = serialized_nodes.get(receipt.get("node_id"))
        ok = bool(receipt.get("superseded") or
                  (node and node.paragraph.style.name == receipt["style_name"]))
        receipt_audit.append({**receipt, "serialized": ok,
                              "serialized_style_name": node.paragraph.style.name if node else None})
        if not ok:
            findings.append({
                "role": receipt["role"], "property": "execution_receipt",
                "node_id": receipt.get("node_id"), "failure_type": "serialization_mismatch",
                "template_value": node.paragraph.style.name if node else None,
                "required_value": receipt["style_name"],
                "reason": "the applied semantic operation was not found after DOCX serialization",
            })
    write("execution-receipt-audit.json", {"schema_version": "1.0",
          "valid": all(item["serialized"] for item in receipt_audit), "receipts": receipt_audit})
    for role, mapping in mappings.items():
        if role in direct_story_property_roles:
            # These roles intentionally leave shared styles unchanged; only
            # serialized active paragraph/run evidence can verify them.
            continue
        style = check.styles[mapping["style_name"]]
        actual = style_snapshot(style, check)
        expected = normalized_expected(style, _without_run_color(effective_roles[role]))
        for item in diff_expected(actual, expected):
            findings.append({"role": role, "style": mapping["style_name"], **item})
    coverage = role_coverage(check, spec.get("roles", {}), mappings)
    if deferred_header_requirement_ids and "header" not in mappings:
        for item in coverage:
            if item["role"] == "header":
                item.update(expectation="required", status="deferred", present=False, count=0,
                            reason="header execution is deferred by unresolved source evidence")
    # Preserved source styles are deliberately not the mapped style name.
    # Count exact serialized execution targets instead of manufacturing a
    # style migration merely to satisfy the old style-name coverage check.
    preserved_targets = _resolve_role_instance_targets(check, role_instance_targets)
    for item in coverage:
        if item["role"] in preserved_source_style_roles:
            if item["role"] in {"header", "footer"}:
                paragraphs = [binding["paragraph"] for binding in preserved_targets.get(item["role"], [])
                              if binding["paragraph"] is not None]
                # Paragraph.text omits field/hyperlink-contained runs. Use
                # the same real-content predicate as target capture above.
                count = sum(1 for paragraph in paragraphs
                            if paragraph._p.xpath(".//w:t[normalize-space()]|.//w:fldSimple|.//w:instrText"))
            else:
                executed_ids = {receipt.get("node_id") for receipt in execution_receipts
                                if receipt["role"] == item["role"] and not receipt.get("superseded")}
                paragraphs = [serialized_nodes[node_id].paragraph for node_id in executed_ids
                              if node_id in serialized_nodes]
                count = sum(1 for paragraph in paragraphs if paragraph_has_role_content(paragraph))
            item.update(count=count, present=bool(count), status="present" if count else "missing")
            if count:
                item.pop("failure_type", None)
    for item in coverage:
        if item["expectation"] == "required" and item["status"] == "missing":
            issue = {"role": item["role"], "style": item.get("style"), "property": "coverage",
                     "template_value": item["count"], "required_value": ">=1 content-bearing paragraph",
                     "expectation": "required", "status": "missing",
                     "failure_type": item.get("failure_type", "content_missing"),
                     "structural_count": item.get("structural_count", 0),
                     "evidence": item.get("evidence", []),
                     "reason": "the document contains no content mapped to this declared executable role"}
            (findings if args.require_coverage else coverage_warnings).append(issue)
    serialized_body = list(all_body_paragraphs(check))
    for item in pending_content:
        serialized_count = sum(
            1 for paragraph in serialized_body
            if paragraph.style.name == item["style"]
            and paragraph.text.strip() == item.get("placeholder", NEUTRAL_CONTENT_PLACEHOLDER)
        )
        item["serialized_count"] = serialized_count
        if serialized_count < int(item.get("count", 1)):
            findings.append({
                "role": item["role"], "property": "content_placeholder",
                "template_value": serialized_count,
                "required_value": item.get("count", 1),
                "failure_type": "placeholder_serialization_mismatch",
                "reason": "the neutral content placeholder was not preserved after DOCX serialization",
            })
    for item in pending_content:
        coverage_warnings.append({
            "role": item["role"], "style": item["style"],
            "property": "content_placeholder", "template_value": item["placeholder"],
            "required_value": "user-supplied thesis content",
            "expectation": "pending", "status": "pending_user_content",
            "failure_type": "content_placeholder_pending",
            "reason": "formatting continued with a neutral placeholder; submission remains blocked",
        })
    write("pending-content.json", {
        "schema_version": "1.0",
        "placeholder_policy": (
            "red_manual_review_placeholder"
            if args.output_policy == "review_draft" else "neutral_placeholder"
        ),
        "placeholder": NEUTRAL_CONTENT_PLACEHOLDER,
        "items": pending_content,
    })
    write("manual-review-markers.json", {
        "schema_version": "1.0",
        "policy": args.output_policy,
        "ledger": str(args.manual_review_items.resolve()) if args.manual_review_items else None,
        "ingress_binding": manual_review_ingress_record,
        "visual_policy": (
            manual_review_document_ledger.get("visual_policy")
            if isinstance(manual_review_document_ledger, dict) else None
        ),
        "markers": manual_review_markers,
    })
    findings.extend(numbering_issues)
    section_findings = audit_plan_against_docx(applied_section_plan, args.output)
    write("section-plan-audit.json", {
        "schema_version": "1.0", "valid": not section_findings, "findings": section_findings,
    })
    for item in section_findings:
        findings.append({
            "role": "page", "property": item["code"],
            "template_value": next((e.get("value") for e in item.get("evidence", []) if e.get("kind") == "actual"), None),
            "required_value": next((e.get("value") for e in item.get("evidence", []) if e.get("kind") == "expected"), None),
            "section_plan_finding": item,
        })
    header_audit_roles = copy.deepcopy(header_execution_spec.get("roles", {}))
    if header_scope_plan.get("scoped") and isinstance(header_audit_roles.get("header"), dict):
        header_audit_roles["header"].pop("header_content", None)
        if not header_audit_roles["header"]:
            header_audit_roles.pop("header", None)
    findings.extend(audit_headers(args.output, header_audit_roles, mappings))
    if header_scope_plan.get("scoped"):
        header_scope_audit = audit_scoped_headers(
            args.input, args.output, header_execution_spec, args.format_spec,
        )
        write("header-scope-audit.json", header_scope_audit)
        header_scope_review_ledger = build_header_scope_review_ledger(header_scope_audit)
        header_scope_review_schema = Path(__file__).resolve().parents[1] / "schema" / "header-scope-review-ledger.schema.json"
        header_scope_review_errors = load_and_validate(
            header_scope_review_ledger, header_scope_review_schema,
        )
        if header_scope_review_errors:
            raise SystemExit("invalid source-scoped header review ledger:\n" + "\n".join(header_scope_review_errors))
        write("header-scope-review-ledger.json", header_scope_review_ledger)
        for item in header_scope_audit.get("findings", []):
            if item.get("severity") != "error":
                continue
            findings.append({
                "role": "header",
                "property": item.get("code", "header_scope_audit"),
                "failure_type": item.get("code", "header_scope_audit"),
                "section_index": item.get("section_index"),
                "template_value": item.get("evidence"),
                "required_value": item.get("message"),
                "reason": item.get("message"),
                "source_scope_finding": item,
            })
    findings.extend(audit_object_order_constraints(check, spec.get("objects", {}), mappings))
    findings.extend(audit_table_rules(check, table_execution_spec, render_report, mappings))
    table_continuation_geometry = continuation_geometry_diagnostic(spec.get("tables", {}))
    findings.extend(audit_drawing_line_boxes(check))
    findings.extend(audit_caption_separators(check, spec.get("roles", {}), mappings))
    effective_content_constraints = resolve_profile_constraints(spec)
    findings.extend(audit_content_constraints(check, effective_content_constraints, mappings))
    guidance_advisories = audit_nonblocking_guidance(
        check, effective_content_constraints, mappings,
    )
    write("guidance-advisories.json", {
        "schema_version": "1.0",
        "policy": "general_guidance_is_non_blocking",
        "items": guidance_advisories,
    })
    structure_presence = _required_role_presence(check, structure_instance_targets)
    findings.extend(audit_document_structure(check, spec.get("document_structure", {}), mappings,
                                             role_presence=structure_presence))
    findings.extend(audit_appendix_rules(check, spec.get("appendices", {}), spec.get("thesis_profile", {})))
    findings.extend(audit_equation_layout(
        check, spec.get("equations", {}), paragraph_spec=equation_paragraph_spec,
        evidence_dir=args.out_dir/"equation-geometry",
    ))
    findings.extend(audit_cover(check, spec.get("cover", {}), spec.get("thesis_profile", {}), mappings))
    findings.extend(audit_declarations(
        check, spec.get("declarations", {}), resource_items(spec)
    ))
    semantic_checks = build_semantic_content_checks(
        check, spec, effective_content_constraints, mappings,
    )
    semantic_review_complete = not semantic_checks
    semantic_request = build_semantic_review_request(
        semantic_checks, case_id=args.case_id, run_id=spec.get("run_id"),
        source_path=args.input, format_spec_path=args.format_spec,
    )
    semantic_document_text_sha256 = semantic_request["document_text_sha256"]
    if args.prepare_semantic_review_only:
        staged_docx_sha256 = hashlib.sha256(args.output.read_bytes()).hexdigest()
        args.output.unlink()
        write("semantic-review-request-only.json", {
            "protocol": "thesis-semantic-request-only/v1",
            "request": semantic_request,
            "request_sha256": sha256_json(semantic_request),
            "staged_docx_sha256": staged_docx_sha256,
            "code_fingerprint_sha256": manifest_for_stage["code_fingerprint"]["sha256"],
            "submission_ready": False,
            "candidate_generated": False,
        })
        return 0
    semantic_review: dict[str, Any] = {
        "schema_version": "1.0",
        "protocol": "native_semantic_content_review_v1",
        "status": "not_required" if not semantic_checks else "not_configured",
        "case_id": args.case_id,
        "run_id": spec.get("run_id"),
        "source_sha256": semantic_request["source_sha256"],
        "format_spec_sha256": semantic_request["format_spec_sha256"],
        "document_text_sha256": semantic_document_text_sha256,
        "request_sha256": sha256_json(semantic_request),
        "checks": semantic_checks,
        "results": [],
        "response_sha256": None,
    }
    semantic_uncertainty_items: list[dict[str, Any]] = []
    current_session_semantic_receipt: dict[str, Any] | None = None
    if args.current_session_semantic_review_response and not semantic_checks:
        raise SystemExit(
            "current-session semantic response was supplied but the current document has no semantic checks"
        )
    if semantic_checks:
        if args.current_session_semantic_review_response:
            try:
                code_record = pipeline_manifest.get("code_fingerprint", {})
                semantic_review, current_session_semantic_receipt = (
                    validate_current_session_semantic_review_response(
                        args.current_session_semantic_review_response,
                        semantic_request,
                        code_fingerprint_sha256=code_record["sha256"],
                        output_policy=args.output_policy,
                        native_runtime=args.semantic_review_runtime,
                        native_model=args.semantic_review_model,
                    )
                )
                semantic_review_complete = semantic_review.get("status") == "completed"
                semantic_uncertainty_items = semantic_content_review_items(
                    semantic_review, semantic_checks,
                )
                findings.extend(semantic_content_review_findings(
                    semantic_review, semantic_checks,
                ))
            except (CurrentSessionSemanticReviewError, OSError, ValueError, TypeError) as exc:
                semantic_review = {
                    **semantic_review,
                    "protocol": "current_session_semantic_content_review_v1",
                    "review_mode": "current_session",
                    "provider_model_verified": False,
                    "native_invocation": False,
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                findings.append({
                    "role": "content_constraints",
                    "property": "current_session_semantic_review.execution",
                    "template_value": "failed",
                    "required_value": "completed exact-coverage source-bound current-session review",
                    "failure_type": "current_session_semantic_review_failed",
                    "reason": str(exc),
                })
        elif not args.semantic_review_runtime or not args.semantic_review_model:
            findings.append({
                "role": "content_constraints",
                "property": "native_semantic_review.configuration",
                "template_value": "not_configured",
                "required_value": "explicit native host runtime and model",
                "failure_type": "native_semantic_review_not_configured",
                "reason": "存在需要自然语言判断的摘要约束，但当前运行没有绑定原生宿主和模型。",
            })
        else:
            request = semantic_request
            if not request["run_id"]:
                findings.append({
                    "role": "content_constraints",
                    "property": "native_semantic_review.run_binding",
                    "template_value": None,
                    "required_value": "current run_id",
                    "failure_type": "native_semantic_review_run_binding_missing",
                    "reason": "摘要语义审查缺少当前运行身份，无法安全绑定模型响应。",
                })
            else:
                try:
                    semantic_review = run_native_semantic_review(
                        request,
                        output_dir=args.out_dir / "native-semantic-review",
                        host_runtime=args.semantic_review_runtime,
                        model=args.semantic_review_model,
                        timeout=args.semantic_review_timeout,
                        agent_id=args.semantic_review_agent_id,
                        runner=args.semantic_review_runner,
                        binary=args.semantic_review_bin,
                        config_path=args.semantic_review_config,
                        **({"reasoning_effort": args.semantic_review_reasoning_effort}
                           if args.semantic_review_reasoning_effort is not None else {}),
                    )
                    semantic_review_complete = semantic_review.get("status") == "completed"
                    semantic_uncertainty_items = semantic_content_review_items(
                        semantic_review, semantic_checks,
                    )
                    findings.extend(semantic_content_review_findings(
                        semantic_review, semantic_checks,
                    ))
                except (NativeSemanticReviewError, OSError, ValueError, TypeError) as exc:
                    semantic_review = {
                        **semantic_review,
                        "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    findings.append({
                        "role": "content_constraints",
                        "property": "native_semantic_review.execution",
                        "template_value": "failed",
                        "required_value": "completed exact-coverage review",
                        "failure_type": "native_semantic_review_failed",
                        "reason": str(exc),
                    })
    if semantic_review.get("review_mode") == "current_session":
        write("current-session-semantic-content-review.json", semantic_review)
        if current_session_semantic_receipt is not None:
            write("current-session-semantic-review-receipt.json", current_session_semantic_receipt)
    else:
        write("native-semantic-content-review.json", semantic_review)
    expected_page = spec.get("page", {})
    if expected_page:
        section = check.sections[0]
        for key, attr in (("top", "top_margin"), ("bottom", "bottom_margin"), ("left", "left_margin"), ("right", "right_margin")):
            if key in expected_page.get("margins_pt", {}):
                actual = round(getattr(section, attr).pt, 3); expected = expected_page["margins_pt"][key]
                if abs(actual-expected) > .05: findings.append({"role": "page", "property": f"margins_pt.{key}", "template_value": actual, "required_value": expected})
    raw_validation_findings = copy.deepcopy(findings)
    manual_review_findings: list[dict[str, Any]] = []
    manual_review_receipts: list[dict[str, Any]] = []
    missing_required = [item for item in coverage
                        if item["expectation"] == "required" and item["status"] == "missing"]
    serialized_docx_sha256 = hashlib.sha256(args.output.read_bytes()).hexdigest()
    receipt_requirements = []
    actual_by_role = {}
    pre_marker_table_indices = None
    if table_execution_spec:
        table_observations = table_border_observations(check, table_execution_spec, mappings)
        actual_by_role["table"] = table_border_receipt_actuals(table_observations)
        pre_marker_table_indices = table_observations["selected_table_indices"]
    for requirement in spec.get("requirements", []):
        if not isinstance(requirement, dict):
            continue
        item = copy.deepcopy(requirement)
        role = item.get("role")
        if (role in mappings and item.get("id") not in deferred_header_requirement_ids
                and isinstance(item.get("properties"), dict)):
            try:
                item["properties"] = normalized_expected(
                    check.styles[mappings[role]["style_name"]], item["properties"]
                )
            except KeyError:
                pass
        receipt_requirements.append(item)
    source_scope_actuals: dict[str, Any] = {}
    instance_audit_by_id = {
        str(item.get("instance_id")): item
        for item in content_instance_audit if isinstance(item, dict) and item.get("instance_id")
    }
    for requirement in receipt_requirements:
        if not isinstance(requirement, dict) or not isinstance(requirement.get("source_scope"), dict):
            continue
        requirement_id = str(requirement.get("id") or "")
        observations: list[dict[str, Any]] = []
        for instance_id in requirement.get("field_instance_ids", []):
            instance_record = instance_audit_by_id.get(str(instance_id), {})
            observations.append({
                "field_instance_id": str(instance_id),
                "actual": copy.deepcopy(content_instance_actual_by_id.get(str(instance_id))),
                "source_bindings": copy.deepcopy(instance_record.get("source_bindings", [])),
                "text": instance_record.get("text"),
                "serialized_target_status": instance_record.get("serialized_target_status"),
                "serialized_target_errors": copy.deepcopy(
                    instance_record.get("serialized_target_errors", [])
                ),
            })
        source_scope_actuals[requirement_id] = observations
    semantic_actuals, verification_methods, role_observability, role_font_actuals = _receipt_semantic_actuals(
        check, {**spec, "tables": table_execution_spec}, mappings, receipt_requirements, applied_section_plan,
        section_findings, cover_contract,
    )
    for role, evidence in semantic_actuals.items():
        actual_by_role.setdefault(role, {}).update(evidence)
    for role, observed_font in role_font_actuals.items():
        actual_by_role.setdefault(role, {}).setdefault("font", {})["latin"] = observed_font
    visible_format_paths = {}
    for (role, path), _ in _receipt_requested_paths(receipt_requirements).items():
        if path.startswith(("font.", "paragraph.")):
            visible_format_paths.setdefault(role, []).append(path)
    visible_format = collect_visible_instance_format(check,
        _resolve_role_instance_targets(check, role_instance_targets),
        property_paths_by_role=visible_format_paths)
    for role, values in visible_format["actual_by_role"].items():
        for path, value in flatten(values).items():
            _receipt_put(actual_by_role.setdefault(role, {}), path, value)
    for role, observations in visible_format["role_observability"].items():
        role_observability.setdefault(role, {}).update(observations)
    write("visible-instance-format.json", {"schema_version": "1.0",
        "serialized_docx_sha256": serialized_docx_sha256, **visible_format})
    # Role-level structural receipts are derived from the same post-serialization
    # findings used by clause finalization.  Compute the role result before
    # building receipts; otherwise ``__requirement__`` receipts default to
    # false even when the role is present and no finding targets it.
    finding_roles = {item.get("role") for item in findings if item.get("role")}
    role_results = {
        item["role"]: item.get("status") == "present" and item["role"] not in finding_roles
        for item in coverage if item.get("expectation") == "required"
    }
    if spec.get("page"):
        role_results["page"] = "page" not in finding_roles
    if spec.get("tables"):
        role_results["table"] = "table" not in finding_roles and bool(check.tables)
    if spec.get("objects"):
        role_results["objects"] = "objects" not in finding_roles
    if spec.get("content_constraints") or spec.get("conditional_constraints"):
        role_results["content_constraints"] = "content_constraints" not in finding_roles
        role_results["conditional_constraints"] = "content_constraints" not in finding_roles
    if spec.get("document_structure"):
        role_results["document_structure"] = "document_structure" not in finding_roles
    if spec.get("appendices"):
        role_results["appendices"] = "appendices" not in finding_roles
    if spec.get("equations"):
        role_results["equations"] = "equations" not in finding_roles
    if spec.get("cover"):
        role_results["cover"] = "cover" not in finding_roles
    if spec.get("declarations"):
        role_results["declarations"] = "declarations" not in finding_roles
    # Independently executed equal-valued leaves cannot certify the withheld
    # atomic requirement. Keep its original property inventory unverified.
    source_scope_actuals.update(required_role_actuals(receipt_requirements, structure_presence,
        structure_actuals=actual_by_role.get("document_structure", {})))
    source_scope_actuals.update({identifier: {} for identifier in deferred_header_requirement_ids})
    source_scope_actuals.update({identifier: {} for identifier in deferred_table_requirement_ids})
    property_receipts = build_property_receipts(
        receipt_requirements, mappings, actual_by_role,
        serialized_docx_sha256=serialized_docx_sha256,
        role_results=role_results,
        verification_methods=verification_methods,
        actual_by_requirement=source_scope_actuals,
        role_observability=role_observability,
        applicable_roles={
            item["role"] for item in coverage
            if item.get("status") == "present" or item.get("expectation") == "required"
        } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
    )
    property_receipt_audit = audit_property_receipts(
        property_receipts,
        expected_receipt_ids=expected_receipt_ids(
            receipt_requirements,
            applicable_roles={
                item["role"] for item in coverage
                if item.get("status") == "present" or item.get("expectation") == "required"
        } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
        ),
    )
    if args.output_policy == "review_draft":
        late_review_items = manual_review_validation_items(raw_validation_findings, spec)
        scoring_capability_findings = (
            capability_report.get("findings", []) if capability_report else []
        ) + scope_execution_deferrals
        late_review_items.extend(semantic_uncertainty_items)
        manual_review_receipts = manual_review_receipt_items(property_receipts)
        late_review_items.extend(manual_review_receipts)
        if late_review_items and manual_review_document_ledger is None:
            raise SystemExit(
                "review-draft manual markers require a current-run-bound manual-review ledger; "
                "provide --manual-review-items and --pipeline-manifest"
            )
        if manual_review_document_ledger is not None:
            manual_review_document_ledger = add_manual_review_items(
                copy.deepcopy(manual_review_document_ledger), late_review_items,
            )
            manual_review_document_ledger = filter_manual_marker_ledger(
                manual_review_document_ledger,
            )
            ledger_errors = load_and_validate(
                manual_review_document_ledger,
                Path(__file__).resolve().parents[1] / "schema" / "manual-review-ledger.schema.json",
            )
            if ledger_errors:
                raise SystemExit(
                    "invalid generated manual-review ledger schema:\n" + "\n".join(ledger_errors)
                )
            if args.manual_review_items:
                write_manual_review_ledger(args.manual_review_items, manual_review_document_ledger)
        inline_manual_review_locations = insert_inline_manual_review_markers(
            check, manual_review_document_ledger, mappings,
        )
        manual_review_markers = append_manual_review_markers(
            check, manual_review_document_ledger, inline_manual_review_locations,
        )
        if not isinstance(manual_review_document_ledger, dict):
            raise SystemExit("scored draft requires a current-run-bound manual ledger")
        # Manual markers and the scorecard can change caption adjacency.
        # Replace, rather than merge, table evidence from the exact final file;
        # otherwise pre-marker actuals could certify an unresolved population.
        marker_table_observations = table_border_observations(
            check, table_execution_spec, mappings,
            expected_table_indices=pre_marker_table_indices,
        )
        marker_table_actuals, _, _, _ = _receipt_semantic_actuals(
            check, {**spec, "tables": table_execution_spec}, mappings,
            [item for item in receipt_requirements if item.get("role") == "table"],
            applied_section_plan, section_findings, cover_contract,
        )
        actual_by_role["table"] = {}
        if marker_table_observations.get("status") == "observed":
            actual_by_role["table"].update(table_border_receipt_actuals(marker_table_observations))
            actual_by_role["table"].update(marker_table_actuals.get("table", {}))
        property_receipts = build_property_receipts(
            receipt_requirements, mappings, actual_by_role,
            serialized_docx_sha256=serialized_docx_sha256,
            role_results=role_results,
            verification_methods=verification_methods,
            actual_by_requirement=source_scope_actuals,
            role_observability=role_observability,
            applicable_roles={
                item["role"] for item in coverage
                if item.get("status") == "present" or item.get("expectation") == "required"
            } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
        )
        property_receipt_audit = audit_property_receipts(
            property_receipts,
            expected_receipt_ids=expected_receipt_ids(
                receipt_requirements,
                applicable_roles={
                    item["role"] for item in coverage
                    if item.get("status") == "present" or item.get("expectation") == "required"
            } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
            ),
        )
        draft_scorecard = build_scorecard(
            manual_review_document_ledger["binding"], property_receipt_audit,
            manual_review_document_ledger["items"], raw_validation_findings, scoring_capability_findings,
            evaluation_units_by_requirement=expected_evaluation_units_by_requirement,
            obligation_scope_inventory=obligation_scope_inventory,
            expected_docx_sha256=serialized_docx_sha256,
        )
        append_scorecard(check, draft_scorecard)
        staged_output = sibling_temp(args.output)
        try:
            check.save(staged_output)
            canonicalize_docx_zip(staged_output)
            # Audit the exact final review artifact, not the pre-scorecard file.
            final_toc_doc = Document(staged_output)
            assert_cache_preserved_row_styles(final_toc_doc,preserved_toc_row_styles)
            toc_heading_fonts['serialized_audit'] = audit_toc_heading_fonts(final_toc_doc, toc_heading_fonts)
            toc_style_application['serialized_audit'] = audit_toc_style_rules(final_toc_doc, toc_style_application)
            if not (toc_heading_fonts['serialized_audit']['valid'] and toc_style_application['serialized_audit']['valid']):
                raise ValueError('final review draft TOC formatting differs; refusing commit')
            final_toc_sha = hashlib.sha256(staged_output.read_bytes()).hexdigest()
            toc_heading_fonts['serialized_docx_sha256'] = final_toc_sha
            toc_style_application['serialized_docx_sha256'] = final_toc_sha
            manual_review_marker_audit = audit_manual_review_markers(
                staged_output, manual_review_document_ledger,
            )
            if not manual_review_marker_audit["valid"]:
                write("manual-review-marker-audit.json", manual_review_marker_audit)
                raise SystemExit("review draft marker coverage or visibility failed")
            draft_scorecard_audit = audit_scorecard(staged_output, draft_scorecard)
            if not draft_scorecard_audit["valid"]:
                raise SystemExit("scored draft report is missing, duplicated or invisible")
            commit_files([(staged_output, args.output)])
        finally:
            staged_output.unlink(missing_ok=True)
        write("toc-heading-fonts.json", toc_heading_fonts)
        write("toc-style-application.json", toc_style_application)
        write("manual-review-markers.json", {
            "schema_version": "1.0",
            "policy": args.output_policy,
            "ledger": str(args.manual_review_items.resolve()) if args.manual_review_items else None,
            "ingress_binding": manual_review_ingress_record,
            "visual_policy": manual_review_document_ledger.get("visual_policy"),
            "markers": manual_review_markers,
            "inline_marker_count": len(inline_manual_review_locations),
            "unlocated_marker_count": len(manual_review_markers) - len(inline_manual_review_locations),
            "serialized_marker_audit": manual_review_marker_audit,
            "format_constraint_findings": raw_validation_findings,
        })
        write("manual-review-marker-audit.json", manual_review_marker_audit)
        # The marker page is part of the final review artifact.  Rebind every
        # property receipt to that final serialized DOCX instead of leaving a
        # receipt that hashes only the pre-marker intermediate.
        serialized_docx_sha256 = hashlib.sha256(args.output.read_bytes()).hexdigest()
        final_check = Document(args.output)
        # The review scorecard is part of the final DOCX. Re-resolve scoped
        # content instances in that exact serialized file before issuing final
        # source-bound receipts; a prior in-memory paragraph is not evidence.
        content_instance_actual_by_id = audit_serialized_content_instance_targets(
            final_check, content_instance_audit,
        )
        write("content-instance-audit.json", {
            "schema_version": "1.0",
            "policy": "match_existing_literal_text_only",
            "instances": content_instance_audit,
            "counts": {
                "total": len(content_instance_audit),
                "applied": sum(item.get("status") == "applied" for item in content_instance_audit),
                "shared_style_present": sum(item.get("status") == "shared_style_present" for item in content_instance_audit),
                "not_present": sum(item.get("status") == "not_present" for item in content_instance_audit),
                "serialized_target_verified": sum(
                    item.get("serialized_target_status") == "verified" for item in content_instance_audit
                ),
            },
        })
        source_scope_actuals = {}
        for requirement in receipt_requirements:
            if not isinstance(requirement, dict) or not isinstance(requirement.get("source_scope"), dict):
                continue
            requirement_id = str(requirement.get("id") or "")
            observations = []
            for instance_id in requirement.get("field_instance_ids", []):
                instance_record = instance_audit_by_id.get(str(instance_id), {})
                observations.append({
                    "field_instance_id": str(instance_id),
                    "actual": copy.deepcopy(content_instance_actual_by_id.get(str(instance_id))),
                    "source_bindings": copy.deepcopy(instance_record.get("source_bindings", [])),
                    "text": instance_record.get("text"),
                    "serialized_target_status": instance_record.get("serialized_target_status"),
                    "serialized_target_errors": copy.deepcopy(
                        instance_record.get("serialized_target_errors", [])
                    ),
                })
            source_scope_actuals[requirement_id] = observations
        # Manual markers and the scorecard can change caption adjacency.
        # Replace, rather than merge, table evidence from the exact final file;
        # otherwise pre-marker actuals could certify an unresolved population.
        final_table_observations = table_border_observations(
            final_check, table_execution_spec, mappings,
            expected_table_indices=pre_marker_table_indices,
        )
        final_table_actuals, _, _, _ = _receipt_semantic_actuals(
            final_check, {**spec, "tables": table_execution_spec}, mappings,
            [item for item in receipt_requirements if item.get("role") == "table"],
            applied_section_plan, section_findings, cover_contract,
        )
        actual_by_role["table"] = {}
        if final_table_observations.get("status") == "observed":
            actual_by_role["table"].update(table_border_receipt_actuals(final_table_observations))
            actual_by_role["table"].update(final_table_actuals.get("table", {}))
        final_visible_format = collect_visible_instance_format(final_check,
            _resolve_role_instance_targets(final_check, role_instance_targets),
            property_paths_by_role=visible_format_paths)
        for role, values in final_visible_format["actual_by_role"].items():
            for path, value in flatten(values).items():
                _receipt_put(actual_by_role.setdefault(role, {}), path, value)
        for role, observations in final_visible_format["role_observability"].items():
            role_observability.setdefault(role, {}).update(observations)
        write("visible-instance-format.json", {"schema_version": "1.0",
            "serialized_docx_sha256": serialized_docx_sha256, **final_visible_format})
        source_scope_actuals.update(required_role_actuals(receipt_requirements,
            _required_role_presence(final_check, structure_instance_targets),
            structure_actuals=actual_by_role.get("document_structure", {})))
        source_scope_actuals.update({identifier: {} for identifier in deferred_header_requirement_ids})
        source_scope_actuals.update({identifier: {} for identifier in deferred_table_requirement_ids})
        property_receipts = build_property_receipts(
            receipt_requirements, mappings, actual_by_role,
            serialized_docx_sha256=serialized_docx_sha256,
            role_results=role_results,
            verification_methods=verification_methods,
            actual_by_requirement=source_scope_actuals,
            role_observability=role_observability,
            applicable_roles={
                item["role"] for item in coverage
                if item.get("status") == "present" or item.get("expectation") == "required"
            } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
        )
        property_receipt_audit = audit_property_receipts(
            property_receipts,
            expected_receipt_ids=expected_receipt_ids(
                receipt_requirements,
                applicable_roles={
                    item["role"] for item in coverage
                    if item.get("status") == "present" or item.get("expectation") == "required"
            } | set(role_results) | _source_scoped_receipt_roles(receipt_requirements),
            ),
        )
        property_receipt_audit["review_draft_diagnostic_only"] = True
        draft_scorecard = build_scorecard(
            manual_review_document_ledger["binding"], property_receipt_audit,
            manual_review_document_ledger["items"], raw_validation_findings, scoring_capability_findings,
            evaluation_units_by_requirement=expected_evaluation_units_by_requirement,
            obligation_scope_inventory=obligation_scope_inventory,
            expected_docx_sha256=serialized_docx_sha256,
        )
        serialized_format_audit = {
            "protocol": "serialized_format_repairs_audit_v1",
            "docx_sha256": serialized_docx_sha256,
            "source_docx_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
            "source_drawing_line_box_findings": source_drawing_baseline,
            "drawing_line_box_changes": drawing_line_box_changes,
            "drawing_line_box_findings": audit_drawing_line_boxes(final_check),
            "table_source_contract": source_table_contract,
            "table_border_observations": final_table_observations,
            "caption_separator_repairs": caption_separator_repairs,
            "caption_separator_observations": caption_separator_observations(
                final_check, spec.get("roles", {}), mappings,
            ),
        }
        serialized_format_audit["audit_sha256"] = sha256_json(serialized_format_audit)
        draft_scorecard["serialized_format_audit"] = serialized_format_audit
        draft_scorecard_audit = audit_scorecard(args.output, draft_scorecard)
        if not draft_scorecard_audit["valid"]:
            raise SystemExit("final scorecard does not reproduce from current receipts")
        write("draft-scorecard.json", draft_scorecard)
        write("draft-scorecard-audit.json", draft_scorecard_audit)
        write("obligation-assessment.json", draft_scorecard["obligation_assessment"])
        property_receipt_audit["review_draft_failed_or_unverified_ids"] = [
            str(item.get("receipt_id"))
            for item in property_receipts
            if item.get("status") != "verified"
        ]
        # Findings retain their original status and keep valid/format_ready
        # false. Only verification=human_decision checks appear in the red ledger.
        manual_review_findings = manual_review_validation_items(raw_validation_findings, spec)
    write("property-receipts.json", {
        "schema_version": "1.0", "receipts": property_receipts,
    })
    write("property-receipt-audit.json", property_receipt_audit)
    if compliance_mode == "full":
        for receipt in property_receipts:
            if receipt.get("status") != "verified":
                findings.append({
                    "role": receipt.get("role"),
                    "property": receipt.get("property_path"),
                    "target_locator": receipt.get("target_locator"),
                    "failure_type": "property_receipt_" + str(receipt.get("status")),
                    "template_value": receipt.get("actual"),
                    "required_value": receipt.get("expected"),
                    "reason": "every executable property requires a serialized DOCX receipt",
                })
        # Receipt findings are added after the original role snapshot above.
        # Reconcile them before clause finalization so a role cannot remain
        # successful merely because its failed/unverified receipt arrived late.
        finding_roles = {item.get("role") for item in findings if item.get("role")}
        for role in list(role_results):
            if role in finding_roles:
                role_results[role] = False
    source_clause_records = spec.get("clause_compliance", [])
    if capability_report:
        source_clause_records = annotate_satisfied_inputs(
            source_clause_records, capability_report.get("clauses", []))
    # Independent expected locator evidence comes from freshly read final
    # instances, never from the receipt being checked or a permissive prefix.
    current_role_observability = copy.deepcopy(role_observability)
    for observations in current_role_observability.values():
        for observation in observations.values():
            if observation.get("verification_method") == "serialized_docx_visible_instances":
                observation["serialized_docx_sha256"] = serialized_docx_sha256
    # Preserve immutable pre-finalization rows for later derived-DOCX audit.
    # The final clause report contains current_output_instance and cannot serve
    # as its own historical input after scorecard separation or rendering.
    write("historical-clause-compliance-report.json", historical_clause_snapshot(
        source_clause_records, compliance_mode,
        source_sha256=hashlib.sha256(args.input.read_bytes()).hexdigest(),
        format_spec_sha256=hashlib.sha256(args.format_spec.read_bytes()).hexdigest(),
    ))
    verified_clause_records = finalize_records(
        source_clause_records, spec.get("requirements", []), role_results, finding_roles,
        current_docx_sha256=serialized_docx_sha256,
        property_receipt_audit=property_receipt_audit,
        role_mappings=mappings,
        current_role_observability=current_role_observability,
    )
    compliance = compliance_report(verified_clause_records, compliance_mode, "validation")
    submission_audit = audit_submission_docx(
        args.output, spec, render_report, source_docx=args.input,
        require_obligation_assessment=bool(spec.get("semantic_review_provenance") or spec.get("clause_compliance")),
        obligation_scope_inventory=obligation_scope_inventory,
        evaluation_units_by_requirement=expected_evaluation_units_by_requirement,
        property_receipt_audit=property_receipt_audit,
        obligation_binding=(
            manual_review_document_ledger.get("binding", {})
            if isinstance(manual_review_document_ledger, dict) else {}
        ),
    )
    write("obligation-assessment-audit.json", submission_audit.get("obligation_assessment_gate", {}))
    cover_pending_fields = cover_changes.get("metadata_pending_fields", [])
    metadata_pending = bool(cover_pending_fields)
    content_pending = bool(pending_content)
    if content_pending:
        compliance["docx_fully_compliant"] = False
        if compliance.get("overall_status") in {"passed", "supported_subset_passed"}:
            compliance["overall_status"] = "content_pending"
    effective_submission_ready = bool(
        submission_audit["submission_ready"]
        and capability_report_validated
        and pipeline_manifest is not None
        and not metadata_pending
        and not content_pending
        and not confirmed_semantic_issue_ids
        and not manual_review_markers
        and args.output_policy == "submission"
    )
    legacy_role_coverage = not missing_required and not content_pending
    if compliance_mode == "supported_subset" and not source_clause_records:
        compliance["docx_fully_compliant"] = False
        compliance["overall_status"] = (
            "content_pending" if content_pending
            else ("supported_subset_passed" if not findings and legacy_role_coverage else "failed")
        )
    if confirmed_semantic_issue_ids:
        compliance["docx_fully_compliant"] = False
        compliance["overall_status"] = "confirmed_semantic_issues"
        compliance["confirmed_semantic_issues"] = sorted(confirmed_semantic_issue_ids)
        compliance["semantic_issue_binding"] = semantic_issue_binding
        compliance["semantic_issue_confirmations"] = semantic_issue_confirmations
    elif args.output_policy == "review_draft":
        compliance["docx_fully_compliant"] = False
        compliance["overall_status"] = "review_draft_pending"
    format_ready = bool(
        not findings and compliance.get("format_ready") and property_receipt_audit.get("valid")
    )
    diagnostic_draft_generated = bool(
        args.output_policy == "review_draft"
        and args.output.is_file()
        and args.output.stat().st_size > 0
        and manual_review_marker_audit.get("valid") is True
        and submission_audit.get("evidence", {}).get("opc_package_valid") is True
    )
    review_draft_ready = bool(
        diagnostic_draft_generated
        and semantic_review_complete
        and draft_scorecard_audit.get("valid") is True
        and all(property_receipt_audit.get(key) == 0 for key in ("missing_count", "unexpected_count", "duplicate_count"))
    )
    report = {"valid": not findings, "fully_covered": (compliance["docx_fully_compliant"] if source_clause_records else legacy_role_coverage),
              "pipeline_valid": not findings,
              "format_ready": format_ready,
              "supported_subset_valid": not findings and compliance["overall_status"] in {"passed", "supported_subset_passed", "input_pending", "confirmed_semantic_issues", "review_draft_pending"},
              "serialized_docx_valid": submission_audit["serialized_docx_valid"],
              "render_validation": submission_audit["render_validation"],
              "submission_ready": effective_submission_ready,
              "diagnostic_draft_generated": diagnostic_draft_generated,
              "review_draft_ready": review_draft_ready,
              "draft_scorecard": draft_scorecard if args.output_policy == "review_draft" else None,
              "draft_scorecard_audit": draft_scorecard_audit if args.output_policy == "review_draft" else None,
              "obligation_assessment": (
                  draft_scorecard.get("obligation_assessment")
                  if args.output_policy == "review_draft" and isinstance(draft_scorecard, dict) else None
              ),
              "obligation_scope_inventory_sha256": obligation_scope_inventory_sha256,
              "obligation_assessment_gate": submission_audit.get("obligation_assessment_gate"),
              "scoring_findings": raw_validation_findings if args.output_policy == "review_draft" else [],
              "review_draft_package_valid": bool(
                  submission_audit.get("evidence", {}).get("opc_package_valid") is True
              ),
              "submission_status": (
                  "confirmed_semantic_issues" if confirmed_semantic_issue_ids
                  else ("manual_review_required" if args.output_policy == "review_draft"
                  else ("content_pending" if content_pending
                        else ("cover_metadata_pending" if metadata_pending else submission_audit["status"])))
              ),
              "overall_status": compliance["overall_status"],
              "docx_fully_compliant": compliance["docx_fully_compliant"],
              "compliance_mode": compliance_mode,
              "requested_compliance_mode": requested_compliance_mode,
              "output_policy": args.output_policy,
              "compliance_summary": {k: v for k, v in compliance.items() if k not in {"records", "external_checklist"}},
              "property_receipt_audit": property_receipt_audit,
              "semantic_content_review": semantic_review,
              "native_semantic_content_review": (
                  semantic_review if semantic_review.get("review_mode") != "current_session" else None
              ),
              "current_session_semantic_content_review": (
                  semantic_review if semantic_review.get("review_mode") == "current_session" else None
              ),
              "findings": findings, "coverage_warnings": coverage_warnings, "styles_created": created,
              "role_coverage": coverage,
              "scope_execution_deferrals": scope_execution_deferrals,
              "content_placeholder_policy": {
                  "placeholder": NEUTRAL_CONTENT_PLACEHOLDER,
                  "pending": content_pending,
                  "items": pending_content,
              },
              "pending_content": pending_content,
              "manual_review_ledger": (
                  str(args.manual_review_items.resolve()) if args.manual_review_items else None
              ),
              "manual_review_markers": manual_review_markers,
              "manual_review_marker_audit": manual_review_marker_audit,
              "manual_review_findings": manual_review_findings,
              "guidance_advisories": guidance_advisories,
              "manual_review_receipts": manual_review_receipt_items(property_receipts)
              if args.output_policy == "review_draft" else [],
              "paragraphs_directly_formatted": applied_paragraphs,
              "numbered_paragraphs": numbering_changed, "header_footer_changes": header_footer_changed,
              "automatic_section_created": section_created,
              "caption_paragraphs_moved": moved,
              "table_changes": table_changes,
              "table_continuation_geometry": table_continuation_geometry,
              "object_pagination_changes": pagination_changes,
              "toc_fields_updated": toc_fields_updated,
              "appendix_changes": appendix_changes,
              "equation_layout_changes": equation_changes,
              "cover_changes": cover_changes,
              "content_instance_audit": content_instance_audit,
              "content_instance_source_binding": content_instance_source_binding_record,
              "format_spec_source_projection_validation": source_projection_validation_record,
              "deterministic_content_repairs": {
                  "keyword_separator_repairs": keyword_separator_repairs,
            "caption_separator_repairs": caption_separator_repairs,
            "drawing_line_box_changes": drawing_line_box_changes,
              },
        "source_table_contract": source_table_contract,
        "source_drawing_line_box_findings": source_drawing_baseline,
        "serialized_format_audit": draft_scorecard.get("serialized_format_audit")
        if isinstance(draft_scorecard, dict) else None,
              "cover_metadata": {"status": cover_changes.get("metadata_status", "not_applicable"),
                                   "pending_fields": cover_pending_fields},
              "declaration_changes": declaration_changes,
              "submission_audit": submission_audit,
              "capability_preflight": {
                  "status": "validated" if capability_report_validated else "missing",
                  "report": str(args.capability_report.resolve()) if args.capability_report else None,
                  "run_id": (capability_report or {}).get("provenance", {}).get("run_id")
                  if isinstance((capability_report or {}).get("provenance"), dict) else None,
                  "submission_gate_satisfied": bool(
                      capability_report_validated and pipeline_manifest is not None
                  ),
              },
              "unsupported_items": spec.get("completeness", {}).get("unsupported_items", []),
              "confirmed_semantic_issues": sorted(confirmed_semantic_issue_ids),
              "semantic_issue_binding": semantic_issue_binding,
              "semantic_issue_confirmations": semantic_issue_confirmations,
              "semantic_issue_ledger": (
                  str(args.semantic_issue_ledger.resolve()) if args.semantic_issue_ledger else None
              ),
              "preview_placeholders": bool(preview_mode),
              "preview_bypassed_blockers": preview_bypassed_blockers,
              "output_docx": str(args.output)}
    if args.output_policy == "review_draft":
        if not isinstance(manual_review_document_ledger, dict):
            raise SystemExit("source-binding report requires a current-run-bound manual ledger")
        source_binding_report = build_source_binding_report(
            manual_review_document_ledger["binding"],
            source_docx_sha256=hashlib.sha256(args.input.read_bytes()).hexdigest(),
            output_docx_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest(),
            questions=[{
                "question_id": (item.get("question_ids") or [None])[0],
                "clause_id": (item.get("clause_ids") or [None])[0],
                **({"source_scope_diagnosis": copy.deepcopy(item["source_scope_diagnosis"])}
                   if isinstance(item.get("source_scope_diagnosis"), dict) else {}),
                **({"source_scope_resolution": copy.deepcopy(item["source_scope_resolution"])}
                   if isinstance(item.get("source_scope_resolution"), dict) else {}),
            } for item in manual_review_document_ledger.get("items", [])
                if isinstance(item, dict) and (
                    isinstance(item.get("source_scope_diagnosis"), dict)
                    or isinstance(item.get("source_scope_resolution"), dict)
                )],
            content_instance_audit=content_instance_audit,
            property_receipts=property_receipts,
            manual_items=manual_review_document_ledger.get("items", []),
        )
        write("source-binding-report.json", source_binding_report)
        report["source_binding_report"] = {
            "path": str((args.out_dir / "source-binding-report.json").resolve()),
            "protocol": source_binding_report["protocol"],
            "summary": source_binding_report["summary"],
            "submission_ready": False,
        }
    write("clause-compliance-report.json", compliance)
    write("external-compliance-checklist.json", compliance["external_checklist"])
    write("submission-audit.json", submission_audit)
    write("validation-report.json", report); print(json.dumps(report, ensure_ascii=False))
    failed = (
        (args.output_policy != "review_draft" and bool(findings))
        or (args.output_policy != "review_draft"
            and compliance_mode == "full" and not report["format_ready"])
        or (args.output_policy == "review_draft" and not report["review_draft_ready"])
        or (args.require_submission_ready and not effective_submission_ready)
    )
    return 1 if failed else 0

if __name__ == "__main__": raise SystemExit(main(sys.argv[1:]))
