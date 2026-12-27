#!/usr/bin/env python3
"""Run the auditable LaTeX/DOCX requirement-to-format pipeline as one safe command."""
from __future__ import annotations
from unresolved_label_assessment import validate_unresolved_label_assessments
from source_inventory_dispute import validate_inventory_existence_disputes
from source_classification_dispute import validate_informational_uncertainty_disputes

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from host_adapters.codex import resolve_reasoning_effort
from review_limits import DEFAULT_HOST_REVIEW_CHUNK_SIZE

from compliance import report as compliance_report
from docx import Document
from format_spec_validation import load_and_validate
from host_review_contract import (
    SUPPORTED_HOST_REVIEW_CONTRACTS,
    HOST_REVIEW_CONTRACT_V3,
    validate_response as validate_host_review_response,
)
from pipeline_finding import evidence, finding
from region_graph import compile_region_graph
from section_model import compile_section_plan
from semantic_contract import (
    request_body_sha256, request_envelope_sha256,
    sha256_file, sha256_json, strict_json_dumps, strict_json_loads,
    validate_response_provenance,
)
from semantic_issue_confirmation import (
    bind_confirmations,
    build_confirmation_receipt,
    confirmed_clause_ids,
)
from manual_review import (
    HUMAN_MARKER_CATEGORIES,
    add_manual_review_items,
    build_manual_review_ledger,
    review_draft_conflicts_have_exact_markers,
    review_draft_unresolved_clauses_have_markers,
    write_manual_review_ledger,
)
from question_contract import bind_question_records
from native_semantic_review import (
    OBLIGATION_COVERAGE_SCHEMA,
    EmptyInventoryVerdictError,
    empty_inventory_retry_feedback_is_bound,
    UnsafeUncertaintyVerdictError,
    unsafe_uncertainty_retry_feedback_is_bound,
    TypedSourceAtomAlignmentError,
    typed_alignment_retry_feedback_is_bound,
    OBLIGATION_COVERAGE_PROTOCOL,
    build_obligation_coverage_request,
    validate_obligation_coverage_response,
    validate_draft_dispute_envelope,
)
from offline_review_receipt import (
    validate_offline_merge_receipt,
    validate_offline_parent_merge_receipt,
)
from profile_confirmation_migration import validate_profile_confirmation_migration
from obligation_workflow import OBLIGATION_ANALYSIS_LEDGER_PROTOCOL, work_type_for_disposition
from responsibility_ledger import canonical_review_atom
from semantic_source_references import (
    REFERENCE_PROTOCOL,
    bind_validated_source_reference_selections,
    build_source_reference_packet,
    compile_source_reference_response,
)
from requirements_engine import (
    _chunk_projection,
    validate_host_review_chunk_source_projection,
)
from artifact_io import atomic_write_text, paths_alias
from process_runner import run_process
from source_obligation_compiler import compile_source_content_verification_codes
from source_obligation_inventory_input import load_bound_scope_inventory
from table_source_context import TABLE_CONTEXT_RETRY_CODE, table_retry_feedback_is_source_bound
from pending_source_work import compile_pending_source_work, pending_work_action

ROOT = Path(__file__).resolve().parents[1]


def _runtime_code_files() -> list[Path]:
    """Return the tracked/runtime inputs whose drift invalidates a stage.

    Generated ``build`` artifacts and tests are deliberately excluded.  The
    fingerprint covers the executable pipeline, schemas, capability registry,
    skill contract, conversion wrapper, and CI/dependency declarations that
    define the meaning of an existing run.
    """
    candidates: list[Path] = []
    for relative in ("SKILL.md", "Makefile", "pytest.ini", "convert.sh"):
        path = ROOT / relative
        if path.is_file():
            candidates.append(path)
    for relative in ("requirements.txt", "requirements-test.txt", "requirements-runtime.txt", "skill-package.json", "reference.docx", "pyproject.toml"):
        path = ROOT / relative
        if path.is_file():
            candidates.append(path)
    for directory in ("scripts", "schema", "resources", "filters", "csl", "template_profiles", "prompts", "references", "agents", ".github/workflows"):
        root = ROOT / directory
        if not root.is_dir():
            continue
        candidates.extend(
            path for path in root.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and path.suffix not in {".pyc", ".tmp"}
        )
    return sorted(set(candidates), key=lambda path: path.relative_to(ROOT).as_posix())


def runtime_code_fingerprint() -> dict[str, Any]:
    """Compute a deterministic code/runtime fingerprint for stage binding."""
    records: list[dict[str, Any]] = []
    digest = hashlib.sha256()
    for path in _runtime_code_files():
        relative = path.relative_to(ROOT).as_posix()
        record = file_record(path)
        records.append({"path": relative, "bytes": record["bytes"], "sha256": record["sha256"]})
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(record["sha256"].encode("ascii"))
        digest.update(b"\n")
    return {
        "algorithm": "sha256(path\\0file_sha256\\n)",
        "sha256": digest.hexdigest(),
        "files": records,
    }


def validate_semantic_review_configuration(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Fail before conversion when the requested compliance contract is impossible.

    Full compliance is a claim about every freshly extracted clause.  It must
    therefore never silently fall back to the deterministic baseline.  The
    baseline modes remain available for explicit supported-subset development
    and compatibility runs only.  An offline response is limited to a red
    review draft and can never satisfy a release or submission-ready gate.
    """
    if args.prepare_host_review and args.llm_response:
        parser.error("choose exactly one semantic-review stage: --prepare-host-review or --llm-response")
    if bool(args.host_agent_audit) != bool(args.merge_receipt):
        parser.error("--host-agent-audit and --merge-receipt must be supplied together")
    if (args.host_agent_audit or args.merge_receipt) and not args.llm_response:
        parser.error("host-agent receipts require --llm-response")
    if args.allow_offline_review and (
        args.output_policy != "review_draft"
        or args.require_submission_ready
        or args.strict_release
    ):
        parser.error(
            "--allow-offline-review is non-release only: it requires "
            "--output-policy review_draft and cannot satisfy "
            "--require-submission-ready or --strict-release"
        )
    if args.offline_merge_receipt and (
        not args.allow_offline_review or not args.llm_response
        or args.host_agent_audit or args.merge_receipt
    ):
        parser.error(
            "--offline-merge-receipt requires --allow-offline-review and --llm-response, "
            "and cannot be combined with native host-agent receipts"
        )
    if args.offline_parent_merge_receipt:
        if (
            args.output_policy != "review_draft"
            or args.require_submission_ready
            or args.strict_release
            or not args.run_id
            or not (args.prepare_host_review or (
                args.llm_response and args.offline_merge_receipt and args.allow_offline_review
            ))
        ):
            parser.error(
                "--offline-parent-merge-receipt requires an explicit --run-id and either "
                "--prepare-host-review or a non-release offline review_draft continuation"
            )
        if args.host_agent_audit or args.merge_receipt:
            parser.error("append-only offline parent lineage cannot be combined with native receipts")
    current_session_response = getattr(args, "current_session_semantic_review_response", None)
    if current_session_response and (
        not args.llm_response
        or not args.allow_offline_review
        or not args.offline_merge_receipt
        or args.prepare_host_review
        or args.output_policy != "review_draft"
        or args.require_submission_ready
        or args.strict_release
        or args.semantic_review_runtime
        or args.semantic_review_model
        or args.semantic_review_reasoning_effort is not None
        or args.host_agent_audit
        or args.merge_receipt
    ):
        parser.error(
            "--current-session-semantic-review-response requires a non-release offline "
            "--llm-response continuation and cannot be mixed with native review"
        )
    profile_migration = getattr(args, "profile_confirmation_migration", None)
    if profile_migration:
        if (
            not args.offline_parent_merge_receipt
            or not args.thesis_profile
            or Path(args.input).suffix.lower() != ".docx"
            or args.output_policy != "review_draft"
            or args.require_submission_ready
            or args.strict_release
        ):
            parser.error(
                "--profile-confirmation-migration requires an offline parent receipt, "
                "an explicit thesis profile, fixed DOCX input, and non-release review_draft"
            )
    if (
        args.compliance_mode == "full"
        and args.llm_response
        and not (args.host_agent_audit and args.merge_receipt)
        and not args.allow_offline_review
    ):
        parser.error(
            "full compliance requires a host-agent audit and merge receipt bound to the "
            "current response; use --allow-offline-review only for an explicit non-release test"
        )
    if args.compliance_mode == "full" and args.analysis_mode != "llm_primary":
        parser.error(
            "--compliance-mode full requires --analysis-mode llm_primary; "
            "rule_only/known_template are supported-subset development modes"
        )
    if args.compliance_mode == "full" and not (args.prepare_host_review or args.llm_response):
        parser.error(
            "full compliance requires a fresh complete host-Agent clause review: "
            "first run --prepare-host-review, or supply --llm-response"
        )
    if args.prepare_host_review and args.analysis_mode != "llm_primary":
        parser.error("--prepare-host-review requires --analysis-mode llm_primary")
    if args.strict_release:
        if args.output_policy != "submission":
            parser.error("--strict-release requires --output-policy submission")
        if args.compliance_mode != "full":
            parser.error("--strict-release requires --compliance-mode full")
        if not args.template_profile:
            parser.error("--strict-release requires --template-profile")
        if not args.render_report:
            parser.error("--strict-release requires accepted --render-report evidence")
        if not args.require_submission_ready:
            parser.error("--strict-release requires --require-submission-ready")
        if args.allow_unresolved or args.preview_placeholders:
            parser.error("--strict-release cannot use unresolved or preview bypasses")
        if args.allow_offline_review:
            parser.error("--strict-release cannot use --allow-offline-review")
        if not args.prepare_host_review and not (args.host_agent_audit and args.merge_receipt):
            parser.error(
                "--strict-release requires host-agent-run.json and merge-receipt.json "
                "bound to the supplied response"
            )
    if args.llm_response:
        if not args.llm_response.is_file():
            parser.error(f"LLM response does not exist: {args.llm_response}")
        try:
            response = strict_json_loads(args.llm_response.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            parser.error(f"cannot read LLM response JSON: {exc}")
        complete = (
            isinstance(response, dict)
            and response.get("contract_version") in SUPPORTED_HOST_REVIEW_CONTRACTS
            and isinstance(response.get("requirements"), list)
            and isinstance(response.get("clause_reviews"), list)
        )
        if args.compliance_mode == "full" and not complete:
            parser.error(
                "full compliance requires a complete host review contract "
                f"({', '.join(sorted(SUPPORTED_HOST_REVIEW_CONTRACTS))})"
            )


def read_json(path: Path) -> Any:
    return strict_json_loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path,
        strict_json_dumps(value, ensure_ascii=False, indent=2) + "\n",
    )


def file_record(path: Path) -> dict[str, Any]:
    """Return an auditable identity record for an input or generated artifact."""
    resolved = path.resolve()
    digest = hashlib.sha256()
    with resolved.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": str(resolved), "bytes": resolved.stat().st_size, "sha256": digest.hexdigest()}


def bind_scope_inventory_for_apply(
    path: Path | None,
    *,
    manifest: dict[str, Any],
    apply_cmd: list[str],
    expected_binding: dict[str, Any],
) -> dict[str, Any] | None:
    """Record and pass a source-first scope inventory to the scoring stage."""
    if path is None:
        manifest["obligation_scope_inventory"] = {
            "status": "not_supplied",
            "reason": "source_obligation_scope_inventory_missing",
            "submission_ready": False,
        }
        return None
    inventory, record = load_bound_scope_inventory(
        path,
        expected_binding=expected_binding,
        schema_path=ROOT / "schema" / "source-obligation-scope-inventory.schema.json",
    )
    manifest.setdefault("inputs", {})["obligation_scope_inventory"] = record
    manifest["obligation_scope_inventory"] = {
        "status": "bound",
        "input": copy.deepcopy(record),
        "inventory_complete": inventory.get("inventory_complete") is True,
        "scope_count": len(inventory.get("scopes", [])),
        "submission_ready": False,
    }
    apply_cmd.extend(["--obligation-scope-inventory", record["path"]])
    return inventory


def validate_explicit_thesis_profile(
    profile: Any, *, source_record: dict[str, Any], profile_path: Path,
) -> list[str]:
    """Validate a user-supplied profile without inferring missing semantics.

    A profile may resolve fields that the source extractor cannot determine,
    but it must still be a complete schema object, explicitly confirmed, and
    bound to the exact current source bytes.  This keeps a profile an
    auditable input rather than an untracked override or a model guess.
    """
    errors = load_and_validate(profile, ROOT / "schema" / "thesis-profile.schema.json")
    if errors:
        return errors
    if not isinstance(profile, dict):
        return ["explicit thesis profile must be a JSON object"]
    provenance = profile.get("provenance")
    if not isinstance(provenance, dict):
        return ["explicit thesis profile requires provenance bound to the current source"]
    if provenance.get("source_sha256") != source_record.get("sha256"):
        return [
            "explicit thesis profile provenance.source_sha256 does not match "
            f"the current source ({profile_path.resolve()})"
        ]
    trust = provenance.get("trust")
    if not isinstance(trust, dict) or trust.get("confirmed") is not True:
        return ["explicit thesis profile provenance.trust.confirmed must be true"]
    if trust.get("source") != "user_confirmed":
        return [
            "explicit thesis profile provenance.trust.source must be user_confirmed; "
            "source-derived metadata cannot silently become a user override"
        ]
    return []


def _path_under(path: Path, root: Path, *, label: str) -> Path:
    resolved = path.expanduser().resolve()
    root = root.resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError(f"{label} must remain inside the work directory: {resolved}")
    return resolved


def _audit_artifact_path(root: Path, value: Any, *, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} path is missing")
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return _path_under(path, root, label=label)


def _validate_independent_obligation_receipts(
    *, audit: dict[str, Any], review_root: Path, expected_run_id: str,
    expected_request_body_sha: str, expected_request_envelope_sha: str | None,
    expected_request_file_sha: str | None, output_policy: str = "submission",
) -> list[dict[str, Any]]:
    """Revalidate each source-first audit and its raw native request/response bytes."""
    chunk_runs = audit.get("chunk_runs")
    chunk_count = audit.get("chunk_count")
    if (
        isinstance(chunk_count, bool) or not isinstance(chunk_count, int) or chunk_count <= 0
        or not isinstance(chunk_runs, list) or len(chunk_runs) != chunk_count
    ):
        raise ValueError("host-agent audit must contain one independent review for every chunk")
    lifecycle = audit.get("chunk_lifecycle")
    if not isinstance(lifecycle, list) or len(lifecycle) != chunk_count:
        raise ValueError("host-agent lifecycle does not cover every independently reviewed chunk")
    lifecycle_by_index: dict[int, dict[str, Any]] = {}
    for item in lifecycle:
        if not isinstance(item, dict):
            raise ValueError("host-agent lifecycle contains an invalid chunk record")
        index = item.get("chunk_index")
        if isinstance(index, bool) or not isinstance(index, int) or index in lifecycle_by_index:
            raise ValueError("host-agent lifecycle has a missing or duplicate chunk index")
        lifecycle_by_index[index] = item
    expected_indexes = set(range(1, chunk_count + 1))
    if set(lifecycle_by_index) != expected_indexes:
        raise ValueError("host-agent lifecycle chunk indexes are incomplete")

    manifest_path = _audit_artifact_path(
        review_root, "host-agent-review-manifest.json",
        label="host-agent review manifest",
    )
    manifest = strict_json_loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("protocol") != "host_agent_semantic_review":
        raise ValueError("independent obligation reviews have no valid host-agent source manifest")
    request_path = _audit_artifact_path(
        review_root, manifest.get("request_path", "llm-request.json"),
        label="host-agent source request",
    )
    chunks_path = _audit_artifact_path(
        review_root, manifest.get("request_chunks_path", "llm-request-chunks.json"),
        label="host-agent source request chunks",
    )
    full_request = strict_json_loads(request_path.read_text(encoding="utf-8"))
    request_chunks = strict_json_loads(chunks_path.read_text(encoding="utf-8"))
    if (
        not isinstance(full_request, dict)
        or not isinstance(request_chunks, list)
        or len(request_chunks) != chunk_count
        or request_body_sha256(full_request) != expected_request_body_sha
        or manifest.get("request_body_sha256") != expected_request_body_sha
        or (expected_request_envelope_sha is not None
            and (request_envelope_sha256(full_request) != expected_request_envelope_sha
                 or manifest.get("request_envelope_sha256") != expected_request_envelope_sha))
        or (expected_request_file_sha is not None
            and sha256_file(request_path) != expected_request_file_sha)
    ):
        raise ValueError("independent obligation source request does not match the fresh extraction")
    full_provenance = full_request.get("provenance")
    if not isinstance(full_provenance, dict) or full_provenance.get("run_id") != expected_run_id:
        raise ValueError("independent obligation source request run_id does not match the fresh run")
    validate_host_review_chunk_source_projection(full_request, request_chunks, manifest)
    declared_projection_sha = manifest.get("chunk_projection_sha256")
    if (
        not isinstance(declared_projection_sha, str)
        or declared_projection_sha != sha256_json(_chunk_projection(request_chunks))
    ):
        raise ValueError("independent obligation source chunk projection does not match its manifest")
    packets_by_index: dict[int, dict[str, Any]] = {}
    for packet in request_chunks:
        batch = packet.get("batch") if isinstance(packet, dict) else None
        index = batch.get("index") if isinstance(batch, dict) else None
        if (
            isinstance(index, bool) or not isinstance(index, int)
            or index not in expected_indexes or index in packets_by_index
        ):
            raise ValueError("independent obligation source packets have missing or duplicate chunk indexes")
        packets_by_index[index] = packet
    if set(packets_by_index) != expected_indexes:
        raise ValueError("independent obligation source packets do not cover every chunk")

    seen_indexes: set[int] = set()
    validated: list[dict[str, Any]] = []
    allowed_review_statuses = {"completed", "completed_with_disputes"} if output_policy == "review_draft" else {"completed"}
    for chunk_audit in chunk_runs:
        if not isinstance(chunk_audit, dict):
            raise ValueError("host-agent audit contains an invalid chunk audit")
        index = chunk_audit.get("chunk_index")
        if (
            isinstance(index, bool) or not isinstance(index, int)
            or index not in expected_indexes or index in seen_indexes
        ):
            raise ValueError("host-agent audit has a missing or duplicate chunk index")
        seen_indexes.add(index)
        lifecycle_item = lifecycle_by_index[index]
        if (
            lifecycle_item.get("status") != "completed"
            or lifecycle_item.get("remote_operation_state") != "completed"
        ):
            raise ValueError(f"host-agent chunk {index} lifecycle is not completed")

        chunk_response_path = _audit_artifact_path(
            review_root, chunk_audit.get("response_path"),
            label=f"accepted chunk response {index}",
        )
        chunk_response = read_json(chunk_response_path)
        candidate_sha = sha256_json(chunk_response)
        if chunk_audit.get("accepted_response_sha256") != candidate_sha:
            raise ValueError(f"accepted chunk response {index} does not match its recorded hash")
        provenance = chunk_response.get("provenance") if isinstance(chunk_response, dict) else None
        independent = chunk_audit.get("independent_obligation_review")
        if (
            not isinstance(independent, dict)
            or independent.get("status") not in allowed_review_statuses
            or independent.get("protocol") != OBLIGATION_COVERAGE_PROTOCOL
            or independent.get("run_id") != expected_run_id
            or independent.get("chunk_index") != index
            or independent.get("candidate_response_sha256") != candidate_sha
        ):
            raise ValueError(f"host-agent chunk {index} has no response-bound independent review")

        envelope_path = _audit_artifact_path(
            review_root, independent.get("audit_path"),
            label=f"independent obligation audit {index}",
        )
        if not envelope_path.is_file() or sha256_file(envelope_path) != independent.get("audit_sha256"):
            raise ValueError(f"independent obligation audit {index} bytes do not match its receipt")
        envelope = read_json(envelope_path)
        review_audit = envelope.get("review_audit") if isinstance(envelope, dict) else None
        if (
            not isinstance(envelope, dict)
            or envelope.get("protocol") != OBLIGATION_COVERAGE_PROTOCOL
            or envelope.get("status") not in allowed_review_statuses
            or envelope.get("status") != independent.get("status")
            or envelope.get("run_id") != expected_run_id
            or envelope.get("chunk_index") != index
            or envelope.get("candidate_response_sha256") != candidate_sha
            or envelope.get("provenance") != provenance
            or independent.get("candidate_response_sha256") != candidate_sha
            or not isinstance(review_audit, dict)
            or review_audit.get("status") != "completed"
            or review_audit.get("protocol") != OBLIGATION_COVERAGE_PROTOCOL
            or review_audit.get("adapter_id") != audit.get("adapter_id")
            or review_audit.get("host_runtime") != audit.get("host_runtime")
        ):
            raise ValueError(f"independent obligation audit {index} is not bound to the current native run")

        request_path = _audit_artifact_path(
            review_root, review_audit.get("request_path"),
            label=f"independent obligation request {index}",
        )
        reviewer_response_path = _audit_artifact_path(
            review_root, review_audit.get("response_path"),
            label=f"independent obligation response {index}",
        )
        review_request = read_json(request_path)
        review_response = read_json(reviewer_response_path)
        request_sha = sha256_json(review_request)
        response_file_sha = sha256_file(reviewer_response_path)
        provider_attempt = review_request.get("provider_attempt", 1) if isinstance(review_request, dict) else None
        retry_feedback = review_request.get("retry_feedback") if isinstance(review_request, dict) else None
        allowed_retry_feedback_codes = {
            "external_compliance_unrepresented_obligation",
            "missing_source_obligation_inventory",
            EmptyInventoryVerdictError.code,
            UnsafeUncertaintyVerdictError.code,
            TypedSourceAtomAlignmentError.code,
            "independent_obligation_review_incomplete",
            TABLE_CONTEXT_RETRY_CODE,
        }
        if (
            request_sha != review_audit.get("request_sha256")
            or request_sha != envelope.get("review_request_sha256")
            or request_sha != independent.get("review_request_sha256")
            or response_file_sha != review_audit.get("response_sha256")
            or response_file_sha != envelope.get("review_response_sha256")
            or response_file_sha != independent.get("review_response_sha256")
            or not isinstance(review_request, dict)
            or review_request.get("protocol") != OBLIGATION_COVERAGE_PROTOCOL
            or review_request.get("run_id") != expected_run_id
            or review_request.get("chunk_index") != index
            or review_request.get("provenance") != provenance
            or isinstance(provider_attempt, bool)
            or not isinstance(provider_attempt, int)
            or provider_attempt <= 0
            or (retry_feedback is not None and (
                not isinstance(retry_feedback, dict)
                or retry_feedback.get("code") not in allowed_retry_feedback_codes
            ))
            or envelope.get("retry_feedback") != retry_feedback
            or independent.get("retry_feedback") != retry_feedback
            or (isinstance(retry_feedback, dict) and retry_feedback.get("code") == EmptyInventoryVerdictError.code
                and (not empty_inventory_retry_feedback_is_bound(review_request)
                     or retry_feedback.get("candidate_response_sha256") != candidate_sha))
            or (isinstance(retry_feedback, dict) and retry_feedback.get("code") == UnsafeUncertaintyVerdictError.code
                and (not unsafe_uncertainty_retry_feedback_is_bound(review_request)
                     or retry_feedback.get("candidate_response_sha256") != candidate_sha))
            or (isinstance(retry_feedback, dict) and retry_feedback.get("code") == TypedSourceAtomAlignmentError.code
                and (not typed_alignment_retry_feedback_is_bound(review_request)
                     or retry_feedback.get("candidate_response_sha256") != candidate_sha))
            or (isinstance(retry_feedback, dict) and retry_feedback.get("code") == TABLE_CONTEXT_RETRY_CODE
                and not table_retry_feedback_is_source_bound(review_request))
        ):
            raise ValueError(f"independent obligation request/response {index} failed byte or identity validation")
        checks = review_request.get("checks")
        clause_reviews = chunk_response.get("clause_reviews")
        expected_clause_ids = [
            str(item.get("clause_id")) for item in clause_reviews
            if isinstance(item, dict) and isinstance(item.get("clause_id"), str)
        ] if isinstance(clause_reviews, list) else []
        check_ids = [
            item.get("check_id") for item in checks if isinstance(item, dict)
        ] if isinstance(checks, list) else []
        if (
            not isinstance(checks, list)
            or len(checks) != len(expected_clause_ids)
            or len(check_ids) != len(checks)
            or len(set(check_ids)) != len(check_ids)
            or set(check_ids) != set(expected_clause_ids)
        ):
            raise ValueError(f"independent obligation review {index} does not cover every accepted clause")
        attempt = review_request.get("attempt")
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt <= 0:
            raise ValueError(f"independent obligation review {index} has an invalid attempt number")
        expected_review_request = build_obligation_coverage_request(
            chunk_response, packets_by_index[index],
            run_id=expected_run_id, chunk_index=index,
            wire_schema_policy=review_request.get("native_wire_schema_policy"),
            partition_policy=review_request.get("native_review_partition_policy"),
        )
        expected_review_request["attempt"] = attempt
        expected_review_request["provider_attempt"] = provider_attempt
        if review_request.get("output_policy") is not None:
            if review_request["output_policy"] != output_policy:
                raise ValueError("independent review output policy mismatch")
            expected_review_request["output_policy"] = output_policy
        if retry_feedback is not None:
            expected_review_request["retry_feedback"] = copy.deepcopy(retry_feedback)
        if sha256_json(review_request) != sha256_json(expected_review_request):
            raise ValueError(
                f"independent obligation review {index} request is not reconstructed "
                "from the canonical source packet and accepted response"
            )
        normalized_results = validate_obligation_coverage_response(
            review_response, checks, allow_draft_disputes=output_policy == "review_draft",
            review_request=review_request,
        )
        validate_draft_dispute_envelope(envelope, review_request, output_policy=output_policy)
        if (
            normalized_results != envelope.get("results")
            or normalized_results != review_audit.get("results")
            or (output_policy != "review_draft" and any(item.get("verdict") == "incomplete" for item in normalized_results))
        ):
            raise ValueError(f"independent obligation review {index} is incomplete or inconsistent")

        ledger_pointer = envelope.get("obligation_analysis_ledger")
        if (
            not isinstance(ledger_pointer, dict)
            or ledger_pointer.get("protocol") != OBLIGATION_ANALYSIS_LEDGER_PROTOCOL
            or ledger_pointer.get("status") != "analysis_only"
            or ledger_pointer.get("submission_ready") is not False
            or ledger_pointer.get("path") != independent.get("obligation_analysis_ledger_path")
            or ledger_pointer.get("sha256") != independent.get("obligation_analysis_ledger_sha256")
        ):
            raise ValueError(f"independent obligation review {index} has no bound analysis-only ledger")
        ledger_path = _audit_artifact_path(
            review_root, ledger_pointer.get("path"),
            label=f"obligation analysis ledger {index}",
        )
        if not ledger_path.is_file() or sha256_file(ledger_path) != ledger_pointer.get("sha256"):
            raise ValueError(f"obligation analysis ledger {index} bytes do not match its receipt")
        ledger = read_json(ledger_path)
        compilation_path = _audit_artifact_path(
            review_root, review_audit.get("source_reference_compilation_path"),
            label=f"source-reference compilation {index}",
        )
        if (
            not compilation_path.is_file()
            or sha256_file(compilation_path) != review_audit.get("source_reference_compilation_sha256")
        ):
            raise ValueError(f"source-reference compilation {index} bytes do not match its receipt")
        compilation = read_json(compilation_path)
        if not isinstance(compilation, dict):
            raise ValueError(f"source-reference compilation {index} is malformed")
        source_packet = build_source_reference_packet(review_request)
        source_packet_path = _audit_artifact_path(
            review_root, review_audit.get("source_reference_packet_path"),
            label=f"source-reference packet {index}",
        )
        raw_response_path = _audit_artifact_path(
            review_root, review_audit.get("raw_response_path"),
            label=f"raw independent response {index}",
        )
        compiled_response_path = _audit_artifact_path(
            review_root, review_audit.get("compiled_response_path"),
            label=f"compiled independent response {index}",
        )
        if (
            review_audit.get("source_reference_protocol") != REFERENCE_PROTOCOL
            or not source_packet_path.is_file()
            or sha256_file(source_packet_path) != review_audit.get("source_reference_packet_sha256")
            or not raw_response_path.is_file()
            or sha256_file(raw_response_path) != review_audit.get("raw_response_file_sha256")
            or not compiled_response_path.is_file()
            or sha256_file(compiled_response_path) != review_audit.get("compiled_response_sha256")
        ):
            raise ValueError(f"independent source-reference artifacts {index} do not match their receipts")
        persisted_source_packet = read_json(source_packet_path)
        raw_review_response = read_json(raw_response_path)
        persisted_compiled_response = read_json(compiled_response_path)
        from independent_retry_scope import validate_persisted_empty_inventory_scope
        validate_persisted_empty_inventory_scope(review_request, request_path.parent, raw_review_response, review_audit)
        from independent_review_partition import validate_partition_receipt
        validate_partition_receipt(review_request, request_path.parent, raw_review_response, review_audit)
        if persisted_source_packet != source_packet:
            raise ValueError(f"independent source-reference packet {index} does not match the canonical request")
        reconstructed_response, reconstructed_compilation = compile_source_reference_response(
            raw_review_response, review_request, OBLIGATION_COVERAGE_SCHEMA, coverage=True,
            provider_nullable_optionals=review_audit.get("adapter_id") == "codex",
        )
        if persisted_compiled_response != reconstructed_response:
            raise ValueError(
                f"pre-validation source-reference response {index} does not reproduce from the persisted raw response"
            )
        if compilation.get("canonicalization_protocol") == "validated_source_reference_projection_v1":
            canonical_replay = copy.deepcopy(reconstructed_response)
            canonical_results = validate_obligation_coverage_response(
                canonical_replay, checks, allow_draft_disputes=output_policy == "review_draft",
                review_request=review_request,
            )
            reconstructed_compilation = bind_validated_source_reference_selections(
                reconstructed_compilation, reconstructed_response, canonical_replay,
                review_request,
            )
            if (
                canonical_replay != review_response
                or review_audit.get("canonical_response_sha256") != sha256_json(canonical_replay)
                or canonical_results != normalized_results
                or reconstructed_compilation != compilation
            ):
                raise ValueError(
                    f"validated source-reference projection {index} does not reproduce from the persisted raw response"
                )
        elif reconstructed_response != review_response or reconstructed_compilation != compilation:
            raise ValueError(
                f"source-reference compilation {index} does not reproduce from the persisted raw response"
            )
        source_checks = {
            str(item.get("check_id")): item for item in source_packet.get("checks", [])
            if isinstance(item, dict) and isinstance(item.get("check_id"), str)
        }
        selections = {
            str(item.get("check_id")): item for item in compilation.get("selections", [])
            if isinstance(item, dict) and isinstance(item.get("check_id"), str)
        } if isinstance(compilation, dict) else {}
        if compilation.get("canonicalization_protocol") == "validated_source_reference_projection_v1":
            canonical_selections = compilation.get("canonical_selections")
            if not isinstance(canonical_selections, list):
                raise ValueError(f"obligation analysis ledger {index} has no canonical source selections")
            selections = {
                str(item.get("check_id")): item for item in canonical_selections
                if isinstance(item, dict) and isinstance(item.get("check_id"), str)
            }
        ledger_items = ledger.get("obligations") if isinstance(ledger, dict) else None
        if (
            not isinstance(ledger, dict)
            or ledger.get("protocol") != OBLIGATION_ANALYSIS_LEDGER_PROTOCOL
            or ledger.get("status") != "analysis_only"
            or ledger.get("run_id") != expected_run_id
            or ledger.get("case_id") != review_request.get("case_id")
            or ledger.get("chunk_index") != index
            or ledger.get("attempt") != attempt
            or ledger.get("candidate_response_sha256") != candidate_sha
            or ledger.get("review_request_sha256") != request_sha
            or ledger.get("review_response_sha256") != response_file_sha
            or ledger.get("provenance") != provenance
            or ledger.get("source_reference_protocol") != "semantic_source_references_v2"
            or ledger.get("source_reference_compilation_sha256")
            != review_audit.get("source_reference_compilation_sha256")
            or ledger.get("submission_ready") is not False
            or not isinstance(ledger_items, list)
            or ledger_pointer.get("obligation_count") != len(ledger_items)
            or not isinstance(compilation, dict)
            or compilation.get("protocol") != "semantic_source_references_v2"
            or compilation.get("run_id") != expected_run_id
            or compilation.get("request_sha256") != request_sha
            or compilation.get("packet_sha256") != sha256_json(source_packet)
            or set(selections) != set(source_checks)
        ):
            raise ValueError(f"obligation analysis ledger {index} is not bound to the current review")
        expected_ledger_items: list[dict[str, Any]] = []
        expected_identity_by_obligation_id: dict[str, dict[str, Any]] = {}
        expected_obligation_by_check_index: dict[tuple[str, int], tuple[dict[str, Any], dict[str, Any]]] = {}
        for result in normalized_results:
            check_id = str(result.get("check_id"))
            selected = selections.get(check_id)
            selected_obligations = selected.get("obligations") if isinstance(selected, dict) else None
            identified = result.get("identified_obligations")
            if not isinstance(selected_obligations, list) or not isinstance(identified, list) or (
                len(selected_obligations) != len(identified)
            ):
                raise ValueError(f"obligation analysis ledger {index} source selections are incomplete")
            span_catalog = {
                item.get("ref_id"): item
                for item in source_checks[check_id].get("source_spans", [])
                if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
            }
            for obligation_index, (obligation, selection) in enumerate(zip(identified, selected_obligations)):
                span = selection.get("span") if isinstance(selection, dict) else None
                source_ref = selection.get("source_ref") if isinstance(selection, dict) else None
                if (
                    not isinstance(span, dict)
                    or selection.get("obligation_index") != obligation_index
                    or span_catalog.get(source_ref) != span
                    or obligation.get("source_quote") != span.get("text")
                ):
                    raise ValueError(f"obligation analysis ledger {index} has an invalid source-span selection")
                identity = {
                    "protocol": OBLIGATION_ANALYSIS_LEDGER_PROTOCOL,
                    "run_id": expected_run_id,
                    "case_id": review_request.get("case_id"),
                    "chunk_index": index,
                    "attempt": attempt,
                    "candidate_response_sha256": candidate_sha,
                    "review_request_sha256": request_sha,
                    "review_response_sha256": response_file_sha,
                    "check_id": check_id,
                    "obligation_index": obligation_index,
                    "source_ref": source_ref,
                    "source_sha256": span.get("source_sha256"),
                    "start": span.get("start"),
                    "end": span.get("end"),
                }
                analysis_obligation_id = "AO-" + sha256_json(identity)[:24]
                if analysis_obligation_id in expected_identity_by_obligation_id:
                    raise ValueError(
                        f"obligation analysis ledger {index} has a duplicate deterministic obligation ID"
                    )
                expected_identity_by_obligation_id[analysis_obligation_id] = identity
                expected_item = {
                    "source_atom": copy.deepcopy(obligation),
                    **canonical_review_atom(
                        provenance.get("source_sha256"), check_id, span, obligation),
                    "analysis_obligation_id": analysis_obligation_id,
                    "check_id": check_id,
                    "source_ref": source_ref,
                    "source_quote": span.get("text"),
                    "source_start": span.get("start"),
                    "source_end": span.get("end"),
                    "source_text_sha256": span.get("source_sha256"),
                    "obligation_summary": obligation.get("obligation_summary") or span.get("text"),
                    **({"pending_work_code": obligation["pending_work_code"]} if obligation.get("pending_work_code") is not None else {}),
                    "disposition": obligation.get("disposition"),
                    "work_type": work_type_for_disposition(obligation.get("disposition")),
                    "scope_dependency_codes": copy.deepcopy(obligation.get("scope_dependency_codes") or []),
                    "scope_dependency_dimensions": copy.deepcopy(
                        obligation.get("scope_dependency_dimensions") or []
                    ),
                    "requirement_refs": copy.deepcopy(obligation.get("requirement_refs") or []),
                    "execution_authorized": False,
                }
                expected_ledger_items.append(expected_item)
                expected_obligation_by_check_index[(check_id, obligation_index)] = (
                    expected_item, identity,
                )
        if ledger_items != expected_ledger_items:
            raise ValueError(f"obligation analysis ledger {index} does not match the reviewed source obligations")
        validate_unresolved_label_assessments(ledger, checks, normalized_results)
        inventory_disputes = validate_inventory_existence_disputes(ledger, checks, normalized_results)
        classification_disputes = validate_informational_uncertainty_disputes(
            ledger, checks, normalized_results, request=review_request,
        )
        checks_by_id = {
            str(item.get("check_id")): item for item in checks
            if isinstance(item, dict) and isinstance(item.get("check_id"), str)
        }
        code_owned_source_verification_clause_ids = sorted({
            check_id for check_id, check in checks_by_id.items()
            if isinstance(check.get("review_context"), dict)
            and check["review_context"].get("source_content_verification_codes")
        })
        manual_review_clause_ids = enforce_obligation_review_output_policy(
            normalized_results, output_policy=output_policy,
            source_inventory_disputes=inventory_disputes,
            source_classification_disputes=classification_disputes,
            code_owned_source_content_verification_clause_ids=(
                code_owned_source_verification_clause_ids
            ),
        )
        source_content_pending_items: list[dict[str, Any]] = []
        source_content_verification_items: list[dict[str, Any]] = []
        mixed_external_items: list[dict[str, Any]] = []
        scope_unresolved_items: list[dict[str, Any]] = []
        backend_unsupported_items: list[dict[str, Any]] = []
        packet_clauses = {
            str(item.get("id")): item
            for item in packets_by_index[index].get("clauses", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        for result in normalized_results:
            if result.get("verdict") == "backend_unsupported":
                backend_unsupported_items.append({
                    "clause_id": str(result.get("check_id") or ""),
                    "source_quotes": [
                        str(item.get("source_quote"))
                        for item in result.get("identified_obligations", [])
                        if isinstance(item, dict)
                        and item.get("disposition") == "backend_unsupported"
                        and isinstance(item.get("source_quote"), str)
                    ],
                    "reason": str(result.get("rationale") or ""),
                })
            if result.get("verdict") != "source_content_pending":
                continue
            check_id = str(result.get("check_id") or "")
            check = checks_by_id.get(check_id)
            context = check.get("review_context") if isinstance(check, dict) else None
            cited_evidence = (
                context.get("cited_evidence")
                if isinstance(context, dict) and isinstance(context.get("cited_evidence"), dict)
                else {}
            )
            obligations = result.get("identified_obligations")
            pending_indexes = [
                obligation_index
                for obligation_index, item in enumerate(obligations or [])
                if isinstance(item, dict)
                and item.get("disposition") == "authoring_content_pending"
            ]
            if (
                not check_id
                or not pending_indexes
                or not cited_evidence
                or any(
                    not isinstance(evidence_id, str) or not evidence_id.strip()
                    or not isinstance(evidence_item, dict)
                    for evidence_id, evidence_item in cited_evidence.items()
                )
            ):
                raise ValueError(
                    "source-content pending receipt has no exact clause, authoring quote, "
                    "or valid cited evidence"
                )
            source_clause = packet_clauses.get(check_id)
            source_span = source_clause.get("source_span") if isinstance(source_clause, dict) else None
            document_text = check.get("document_text") if isinstance(check, dict) else None
            span_evidence_id = source_span.get("evidence_id") if isinstance(source_span, dict) else None
            span_start = source_span.get("start_offset") if isinstance(source_span, dict) else None
            span_text = source_span.get("text") if isinstance(source_span, dict) else None
            span_sha = source_span.get("source_sha256") if isinstance(source_span, dict) else None
            if (
                not isinstance(source_span, dict)
                or not isinstance(document_text, str)
                or span_text != document_text
                or not isinstance(span_evidence_id, str)
                or span_evidence_id not in cited_evidence
                or isinstance(span_start, bool) or not isinstance(span_start, int)
                or span_start < 0
                or not isinstance(span_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", span_sha)
            ):
                raise ValueError(
                    "source-content pending receipt has no exact current-source span/evidence binding"
                )
            for obligation_index in pending_indexes:
                selected_pair = expected_obligation_by_check_index.get((check_id, obligation_index))
                if selected_pair is None:
                    raise ValueError("source-content pending receipt references an unknown obligation index")
                obligation, obligation_identity = selected_pair
                quote = obligation.get("source_quote")
                start, end = obligation.get("source_start"), obligation.get("source_end")
                obligation_id = obligation.get("analysis_obligation_id")
                if (
                    obligation.get("disposition") != "authoring_content_pending"
                    or obligation.get("work_type") != "authoring_content"
                    or not isinstance(quote, str) or not quote
                    or isinstance(start, bool) or not isinstance(start, int)
                    or isinstance(end, bool) or not isinstance(end, int)
                    or not 0 <= start < end <= len(span_text)
                    or span_text[start:end] != quote
                    or obligation.get("source_text_sha256") != sha256_json(span_text)
                    or not isinstance(obligation_identity, dict)
                    or not isinstance(obligation_id, str)
                    or "AO-" + sha256_json(obligation_identity)[:24] != obligation_id
                ):
                    raise ValueError(
                        "source-content pending obligation is not an exact current source selection"
                    )
                source_location = {
                    "evidence_id": span_evidence_id,
                    "start_offset": span_start + start,
                    "end_offset": span_start + end,
                    "source_sha256": span_sha,
                }
                source_content_pending_items.append({
                    **copy.deepcopy(obligation),
                    "clause_id": check_id,
                    "analysis_obligation_identity": copy.deepcopy(obligation_identity),
                    "evidence_ids": [span_evidence_id],
                    "reason": str(obligation.get("obligation_summary") or result.get("rationale") or quote),
                    "source_location": source_location,
                    "execution_authorized": False,
                })
        result_by_check = {
            str(item.get("check_id")): item for item in normalized_results
            if isinstance(item, dict) and isinstance(item.get("check_id"), str)
        }
        for obligation in ledger_items:
            if not isinstance(obligation, dict) or obligation.get("work_type") not in {
                "existing_content_verification", "external_action",
            }:
                continue
            check_id = obligation.get("check_id")
            external_action = obligation.get("work_type") == "external_action"
            review_verdict = result_by_check.get(str(check_id), {}).get("verdict")
            external_mixed = external_action and review_verdict == "mixed_execution_external_pending"
            if external_action and (
                review_verdict not in {
                    "mixed_execution_external_pending", "external_compliance_pending",
                }
                or obligation.get("disposition") != "external_action_pending"
            ):
                raise ValueError("external-action ledger item is not bound to a pending independent review")
            check = checks_by_id.get(str(check_id)) if isinstance(check_id, str) else None
            context = check.get("review_context") if isinstance(check, dict) else None
            cited_evidence = (
                context.get("cited_evidence")
                if isinstance(context, dict) and isinstance(context.get("cited_evidence"), dict)
                else {}
            )
            source_clause = packet_clauses.get(str(check_id))
            source_span = source_clause.get("source_span") if isinstance(source_clause, dict) else None
            document_text = check.get("document_text") if isinstance(check, dict) else None
            start, end = obligation.get("source_start"), obligation.get("source_end")
            source_quote = obligation.get("source_quote")
            source_location = None
            if (
                isinstance(source_span, dict)
                and isinstance(document_text, str)
                and source_span.get("text") == document_text
                and obligation.get("source_text_sha256") == sha256_json(document_text)
                and isinstance(start, int) and not isinstance(start, bool)
                and isinstance(end, int) and not isinstance(end, bool)
                and 0 <= start < end <= len(document_text)
                and document_text[start:end] == source_quote
                and isinstance(source_span.get("evidence_id"), str)
                and source_span["evidence_id"] in cited_evidence
                and isinstance(source_span.get("start_offset"), int)
                and isinstance(source_span.get("source_sha256"), str)
            ):
                source_location = {
                    "evidence_id": source_span["evidence_id"],
                    "start_offset": source_span["start_offset"] + start,
                    "end_offset": source_span["start_offset"] + end,
                    "source_sha256": source_span["source_sha256"],
                }
            if (
                not isinstance(check_id, str) or not check_id
                or not isinstance(obligation.get("analysis_obligation_id"), str)
                or not re.fullmatch(r"AO-[0-9a-f]{24}", obligation["analysis_obligation_id"])
                or not isinstance(source_quote, str) or not source_quote
                or not isinstance(cited_evidence, dict) or not cited_evidence
                or source_location is None
            ):
                raise ValueError(
                    "existing-content verification receipt is not bound to one exact current-source obligation"
                )
            analysis_identity = expected_identity_by_obligation_id.get(
                obligation["analysis_obligation_id"]
            )
            if not isinstance(analysis_identity, dict):
                raise ValueError(
                    "existing-content verification receipt has no reconstructed current-run obligation identity"
                )
            pending_item = {
                **copy.deepcopy(obligation),
                "clause_id": check_id,
                "analysis_obligation_identity": copy.deepcopy(analysis_identity),
                "evidence_ids": [source_span["evidence_id"]],
                "reason": str(obligation.get("obligation_summary") or source_quote),
                "source_location": source_location,
                "execution_authorized": False,
            }
            if external_mixed:
                mixed_external_items.append(pending_item)
            else:
                source_content_verification_items.append(pending_item)
        for obligation in ledger_items:
            if not isinstance(obligation, dict) or obligation.get("disposition") != "scope_unresolved":
                continue
            check_id = obligation.get("check_id")
            check = checks_by_id.get(str(check_id)) if isinstance(check_id, str) else None
            context = check.get("review_context") if isinstance(check, dict) else None
            cited_evidence = (
                context.get("cited_evidence")
                if isinstance(context, dict) and isinstance(context.get("cited_evidence"), dict)
                else {}
            )
            source_clause = packet_clauses.get(str(check_id))
            source_span = source_clause.get("source_span") if isinstance(source_clause, dict) else None
            source_location = None
            document_text = check.get("document_text") if isinstance(check, dict) else None
            if (
                isinstance(source_span, dict)
                and isinstance(document_text, str)
                and source_span.get("text") == document_text
                and isinstance(source_span.get("evidence_id"), str)
                and source_span.get("evidence_id") in cited_evidence
                and isinstance(source_span.get("start_offset"), int)
                and not isinstance(source_span.get("start_offset"), bool)
                and isinstance(source_span.get("source_sha256"), str)
            ):
                source_location = {
                    "evidence_id": source_span["evidence_id"],
                    "start_offset": source_span["start_offset"] + obligation["source_start"],
                    "end_offset": source_span["start_offset"] + obligation["source_end"],
                    "source_sha256": source_span["source_sha256"],
                }
            if (
                not isinstance(check_id, str) or not check_id
                or not isinstance(cited_evidence, dict) or not cited_evidence
                or any(
                    not isinstance(evidence_id, str) or not evidence_id
                    or not isinstance(evidence_item, dict)
                    or not isinstance(evidence_item.get("text"), str)
                    for evidence_id, evidence_item in cited_evidence.items()
                )
            ):
                raise ValueError("scope-unresolved receipt has no exact clause and cited evidence")
            obligation_id = obligation.get("analysis_obligation_id")
            analysis_identity = expected_identity_by_obligation_id.get(obligation_id)
            if not isinstance(analysis_identity, dict):
                raise ValueError(
                    "scope-unresolved receipt has no reconstructed current-run obligation identity"
                )
            scope_unresolved_items.append({
                "source_atom": copy.deepcopy(obligation.get("source_atom")),
                **{k: copy.deepcopy(obligation[k]) for k in ("canonical_obligation_key", "evaluation_unit_id") if k in obligation},
                "analysis_obligation_id": obligation_id,
                "analysis_obligation_identity": copy.deepcopy(analysis_identity),
                "work_type": obligation.get("work_type"),
                "clause_id": check_id,
                "source_ref": obligation.get("source_ref"),
                "source_quote": obligation.get("source_quote"),
                "source_start": obligation.get("source_start"),
                "source_end": obligation.get("source_end"),
                "source_text_sha256": obligation.get("source_text_sha256"),
                "obligation_summary": obligation.get("obligation_summary"),
                "scope_dependency_codes": copy.deepcopy(
                    obligation.get("scope_dependency_codes") or []
                ),
                "scope_dependency_dimensions": copy.deepcopy(
                    obligation.get("scope_dependency_dimensions") or []
                ),
                "evidence_ids": sorted(str(key) for key in cited_evidence),
                "source_location": source_location,
                "execution_authorized": False,
            })
        validated.append({
            "chunk_index": index,
            "coverage_disputes": [copy.deepcopy(item) for item in normalized_results if item.get("verdict") == "incomplete"],
            "source_inventory_disputes": copy.deepcopy(inventory_disputes),
            "source_classification_disputes": copy.deepcopy(classification_disputes),
            "run_id": expected_run_id,
            "case_id": review_request.get("case_id"),
            "attempt": attempt,
            "candidate_response_sha256": candidate_sha,
            "review_request_sha256": request_sha,
            "review_response_sha256": response_file_sha,
            "audit_sha256": independent.get("audit_sha256"),
            "manual_review_required_clause_ids": manual_review_clause_ids,
            "submission_blocked_by_manual_review": bool(manual_review_clause_ids),
            "backend_unsupported_clause_ids": sorted({
                item["clause_id"] for item in backend_unsupported_items if item["clause_id"]
            }),
            "backend_unsupported_items": backend_unsupported_items,
            "submission_blocked_by_backend_unsupported": bool(backend_unsupported_items),
            "source_content_pending_clause_ids": sorted({
                item["clause_id"] for item in source_content_pending_items
            }),
            "source_content_pending_items": source_content_pending_items,
            "submission_blocked_by_source_content_pending": bool(source_content_pending_items),
            "source_content_verification_clause_ids": sorted({
                item["clause_id"] for item in source_content_verification_items
            } | set(code_owned_source_verification_clause_ids)),
            "code_owned_source_content_verification_clause_ids": (
                code_owned_source_verification_clause_ids
            ),
            "source_content_verification_items": source_content_verification_items,
            "submission_blocked_by_source_content_verification": bool(
                source_content_verification_items or code_owned_source_verification_clause_ids
            ),
            "mixed_external_items": mixed_external_items,
            "submission_blocked_by_mixed_external": bool(mixed_external_items),
            "scope_unresolved_items": scope_unresolved_items,
            "submission_blocked_by_scope_unresolved": bool(scope_unresolved_items),
        })
    if seen_indexes != expected_indexes:
        raise ValueError("host-agent audit omitted an independently reviewed chunk")
    return sorted(validated, key=lambda item: item["chunk_index"])


def _code_owned_source_content_verification_release_gates(
    clauses: list[dict[str, Any]], *, evidence_doc: dict[str, Any], expected_run_id: str,
    covered_clause_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Create current-source red markers for known human-only provenance checks."""
    if not isinstance(clauses, list) or not isinstance(evidence_doc, dict):
        raise ValueError("current clauses and evidence are required for source-content verification")
    if not isinstance(expected_run_id, str) or not expected_run_id:
        raise ValueError("current run_id is required for source-content verification")
    covered_clause_ids = covered_clause_ids or set()
    evidence_by_id = {
        str(item.get("id")): item for item in evidence_doc.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    gates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for clause in clauses:
        if not isinstance(clause, dict) or not isinstance(clause.get("id"), str):
            continue
        clause_id = clause["id"]
        span = clause.get("source_span")
        if not isinstance(span, dict):
            if compile_source_content_verification_codes(clause.get("text")):
                raise ValueError(
                    f"source-content verification for {clause_id} has no exact current evidence span"
                )
            continue
        quote = span.get("text")
        clause_codes = compile_source_content_verification_codes(clause.get("text"))
        codes = compile_source_content_verification_codes(quote)
        if clause_codes and not codes:
            raise ValueError(
                f"source-content verification for {clause_id} lost its registered source text"
            )
        if not codes:
            continue
        evidence_id = span.get("evidence_id")
        evidence = evidence_by_id.get(evidence_id) if isinstance(evidence_id, str) else None
        raw_source = evidence.get("text") if isinstance(evidence, dict) else None
        start, end = span.get("start_offset"), span.get("end_offset")
        source_sha = span.get("source_sha256")
        clause_evidence_ids = clause.get("evidence_ids")
        if (
            not isinstance(quote, str)
            or not isinstance(evidence_id, str)
            or not isinstance(clause_evidence_ids, list)
            or any(not isinstance(value, str) or not value for value in clause_evidence_ids)
            or len(clause_evidence_ids) != len(set(clause_evidence_ids))
            or not isinstance(raw_source, str)
            or isinstance(start, bool) or not isinstance(start, int)
            or isinstance(end, bool) or not isinstance(end, int)
            or not 0 <= start < end <= len(raw_source)
            or raw_source[start:end] != quote
            or not isinstance(source_sha, str)
            or hashlib.sha256(raw_source.encode("utf-8")).hexdigest() != source_sha
            or evidence_id not in clause_evidence_ids
        ):
            raise ValueError(
                f"source-content verification for {clause_id} is not bound to an exact current evidence span"
            )
        if clause_id in covered_clause_ids:
            continue
        for code in codes:
            key = (clause_id, code)
            if key in seen:
                raise ValueError("duplicate code-owned source-content verification")
            seen.add(key)
            gates.append({
                "source_code": code,
                "category": "semantic_content_review",
                "source_text": quote,
                "reason": (
                    "来源要求关键词从论文中选取并有明确出处；代码无法判断每个关键词与论文正文的语义对应关系。"
                ),
                "action": (
                    "请人工逐项核对每个关键词在论文正文中的具体出处并记录位置；此项不代表已通过，"
                    "完成核验后须以 submission 模式重新开始一轮新运行。"
                ),
                "placeholder_text": "【待人工核验：逐项确认关键词是否来源于论文正文】",
                "clause_ids": [clause_id],
                "evidence_ids": [evidence_id],
                "source_location": {
                    "evidence_id": evidence_id,
                    "start_offset": start,
                    "end_offset": end,
                    "source_sha256": source_sha,
                },
                "work_type": "existing_content_verification",
                "execution_authorized": False,
                "producer_records": [{
                    "producer": "code_owned_source_content_verification",
                    "record": {
                        "protocol": OBLIGATION_COVERAGE_PROTOCOL,
                        "run_id": expected_run_id,
                        "clause_id": clause_id,
                        "evidence_id": evidence_id,
                        "source_sha256": source_sha,
                        "source_start": start,
                        "source_end": end,
                        "source_quote": quote,
                        "verification_code": code,
                        "execution_authorized": False,
                    },
                }],
            })
    return gates


def enforce_obligation_review_output_policy(
    results: list[dict[str, Any]], *, output_policy: str,
    code_owned_source_content_verification_clause_ids: list[str] | set[str] | tuple[str, ...] = (),
    source_inventory_disputes: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    source_classification_disputes: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> list[str]:
    """Permit irreducible ambiguity only in an explicitly non-release draft."""
    if output_policy not in {"review_draft", "submission"}:
        raise ValueError(f"unsupported output policy for independent review: {output_policy!r}")
    # Incomplete remains a diagnostic dispute, never accepted coverage. Only
    # an explicitly non-release draft may carry it forward for human review.
    incomplete_clause_ids = sorted({
        str(item.get("check_id")) for item in results
        if isinstance(item, dict) and item.get("verdict") == "incomplete"
    } | {item["check_id"] for item in source_inventory_disputes})
    if incomplete_clause_ids and output_policy != "review_draft":
        raise ValueError(
            "independent obligation review is incomplete for clause(s) "
            + ", ".join(incomplete_clause_ids)
            + "; output is blocked until complete source coverage is independently reviewed"
        )
    classification_dispute_clause_ids = sorted({
        str(item["check_id"]) for item in source_classification_disputes
        if isinstance(item, dict) and isinstance(item.get("check_id"), str)
    })
    if classification_dispute_clause_ids and output_policy != "review_draft":
        raise ValueError(
            "independent source classification remains uncertain for clause(s) "
            + ", ".join(classification_dispute_clause_ids)
            + "; submission output is blocked until human review"
        )
    manual_review_clause_ids = sorted({
        str(item.get("check_id")) for item in results
        if isinstance(item, dict)
        and item.get("verdict") in {
            "manual_review_required", "external_compliance_pending",
            "mixed_execution_external_pending",
        }
        and isinstance(item.get("check_id"), str)
    })
    source_content_pending_clause_ids = sorted({
        str(item.get("check_id")) for item in results
        if isinstance(item, dict)
        and item.get("verdict") == "source_content_pending"
        and isinstance(item.get("check_id"), str)
    })
    if source_content_pending_clause_ids and output_policy != "review_draft":
        raise ValueError(
            "independent obligation review requires genuine author content for clause(s) "
            + ", ".join(source_content_pending_clause_ids)
            + "; submission output is blocked (use an explicit review_draft for a non-release artifact)"
        )
    source_content_verification_clause_ids = sorted({
        str(item.get("check_id")) for item in results
        if isinstance(item, dict)
        and item.get("verdict") == "source_content_verification_pending"
        and isinstance(item.get("check_id"), str)
    } | {
        str(clause_id) for clause_id in code_owned_source_content_verification_clause_ids
        if isinstance(clause_id, str) and clause_id
    })
    if source_content_verification_clause_ids and output_policy != "review_draft":
        raise ValueError(
            "independent obligation review requires human verification of existing content for clause(s) "
            + ", ".join(source_content_verification_clause_ids)
            + "; submission output is blocked until verified"
        )
    if manual_review_clause_ids and output_policy != "review_draft":
        raise ValueError(
            "independent obligation review requires manual review for clause(s) "
            + ", ".join(manual_review_clause_ids)
            + "; submission output is blocked (use an explicit review_draft for a non-release artifact)"
        )
    return sorted(set(manual_review_clause_ids + incomplete_clause_ids + classification_dispute_clause_ids))


def _inventory_dispute_release_gates(independent_reviews, *, clauses):
    """Display both interpretations, not an instruction to perform a disputed duty.

Only call with the current receipts returned by the canonical receipt validator.
The complete assessment stays in producer_records, bound into MO/MR identities.
"""
    by_id = {c["id"]: c for c in clauses}
    gates = []
    for review in independent_reviews:
        for dispute in review.get("source_inventory_disputes", []):
            cid = dispute["check_id"]
            clause = by_id[cid]
            primary = dispute["primary_review_context"]
            independent = dispute["independent_result"]
            actions = "；".join(a["action"] for a in primary["primary_obligations"])
            gates.append({
                "source_code": "source_inventory_dispute:" + cid,
                "source_inventory_dispute_sha256": sha256_json(dispute),
                "category": "semantic_content_review",
                "clause_ids": [cid], "evidence_ids": clause["evidence_ids"],
                "source_text": dispute["source_text"],
                "reason": (
                    f"义务是否存在尚未确认。主审提出待核验义务：{actions}。"
                    f"独立审查未识别义务：{independent['rationale']}"
                ),
                "action": "请核对原始来源及上下文，先确认是否存在这些义务；不要按主审推测直接填写或执行。未确认前不可提交。",
                "placeholder_text": f"【待人工判断：{cid} 是否包含义务】",
                "producer_records": [{"producer": "source_inventory_existence_dispute", "record": {
                    "review": copy.deepcopy(review), "assessment": copy.deepcopy(dispute),
                    "execution_authorized": False,
                }}],
            })
    return gates


def _classification_dispute_release_gates(independent_reviews, *, clauses):
    """Show both source interpretations without turning ambiguity into a duty."""
    by_id = {item["id"]: item for item in clauses}
    gates = []
    for review in independent_reviews:
        for dispute in review.get("source_classification_disputes", []):
            cid = dispute["check_id"]
            clause = by_id[cid]
            primary = dispute["primary_review_context"]
            independent = dispute["independent_result"]
            gates.append({
                "source_code": "source_classification_dispute:" + cid,
                "source_classification_dispute_sha256": sha256_json(dispute),
                "category": "semantic_content_review",
                "clause_ids": [cid],
                "evidence_ids": clause["evidence_ids"],
                "source_text": dispute["source_text"],
                "reason": (
                    (
                        "主审记录了一个可选的模板示例字段，独立审查在来源绑定的限次重审后仍返回空义务清单；"
                        "双方对该模板标签是否构成独立展示事项未达成一致："
                        if dispute.get("policy") == "source_bound_template_example_alignment_dispute_v1"
                        else "主审将该来源单元判为信息项且未识别义务；独立审查认为来源含义仍不确定："
                    ) + independent["rationale"]
                ),
                "action": (
                    "请核对原始模板及上下文，人工判断该字段是否应作为可选模板示例保留；不要将争议当作已确认要求，确认前不可提交。"
                    if dispute.get("policy") == "source_bound_template_example_alignment_dispute_v1"
                    else "请核对原始来源及上下文，人工判断该信息项是否承载要求；不要把未决歧义当作义务执行，确认前不可提交。"
                ),
                "placeholder_text": (
                    f"【待人工判断：{cid} 的模板示例字段是否应保留】"
                    if dispute.get("policy") == "source_bound_template_example_alignment_dispute_v1"
                    else f"【待人工判断：{cid} 的来源含义】"
                ),
                "producer_records": [{"producer": (
                    "source_template_example_alignment_dispute"
                    if dispute.get("policy") == "source_bound_template_example_alignment_dispute_v1"
                    else "source_classification_uncertainty_dispute"
                ), "record": {
                    "review": copy.deepcopy(review),
                    "primary_classification": primary.get("classification"),
                    "primary_normative_basis": primary.get("primary_normative_basis"),
                    "assessment": copy.deepcopy(dispute),
                    "execution_authorized": False,
                }}],
            })
    return gates


def _independent_obligation_producer_record(
    independent_review: dict[str, Any], obligation: dict[str, Any],
) -> dict[str, Any]:
    """Keep the original AO and the receipt identity beside its manual projection."""
    context_fields = (
        "run_id", "case_id", "chunk_index", "attempt", "candidate_response_sha256",
        "review_request_sha256", "review_response_sha256",
    )
    return {
        "producer": "independent_obligation_review",
        "record": {
            "review_context": {
                key: copy.deepcopy(independent_review.get(key)) for key in context_fields
            },
            "obligation": copy.deepcopy(obligation),
        },
    }


def _source_content_pending_release_gates(
    independent_reviews: list[dict[str, Any]],
    *, clauses: list[dict[str, Any]], evidence_doc: dict[str, Any],
    expected_run_id: str,
) -> list[dict[str, Any]]:
    """Project each current-run AO into its own source-bound draft-only gate."""
    if not isinstance(independent_reviews, list):
        raise ValueError("independent obligation reviews must be an array")
    if not isinstance(clauses, list) or not isinstance(evidence_doc, dict):
        raise ValueError("current clause and evidence artifacts are required for source-content gates")
    if not isinstance(expected_run_id, str) or not expected_run_id:
        raise ValueError("source-content pending requires a current run ID")
    clauses_by_id = {
        str(item.get("id")): item for item in clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    evidence_by_id = {
        str(item.get("id")): item for item in evidence_doc.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    gates: list[dict[str, Any]] = []
    seen_obligation_ids: set[str] = set()
    for independent_review in independent_reviews:
        if not isinstance(independent_review, dict):
            raise ValueError("independent obligation review must be an object")
        pending_items = independent_review.get("source_content_pending_items", [])
        if not isinstance(pending_items, list):
            raise ValueError("independent review source-content items must be an array")
        for pending in pending_items:
            if not isinstance(pending, dict):
                raise ValueError("independent review source-content item must be an object")
            clause_id = pending.get("clause_id")
            obligation_id = pending.get("analysis_obligation_id")
            quote = pending.get("source_quote")
            summary = pending.get("obligation_summary")
            source_ref = pending.get("source_ref")
            source_start, source_end = pending.get("source_start"), pending.get("source_end")
            source_sha = pending.get("source_text_sha256")
            analysis_identity = pending.get("analysis_obligation_identity")
            evidence_ids = pending.get("evidence_ids", [])
            if isinstance(obligation_id, str) and obligation_id in seen_obligation_ids:
                raise ValueError("duplicate source-content pending obligation")
            review_request_sha = (
                independent_review.get("review_request_sha256")
                if isinstance(independent_review, dict) else None
            )
            identity_metadata = {
                "protocol": OBLIGATION_ANALYSIS_LEDGER_PROTOCOL,
                "run_id": expected_run_id,
                "case_id": independent_review.get("case_id"),
                "chunk_index": independent_review.get("chunk_index"),
                "attempt": independent_review.get("attempt"),
                "candidate_response_sha256": independent_review.get("candidate_response_sha256"),
                "review_request_sha256": review_request_sha,
                "review_response_sha256": independent_review.get("review_response_sha256"),
                "check_id": clause_id,
                "obligation_index": (
                    analysis_identity.get("obligation_index")
                    if isinstance(analysis_identity, dict) else None
                ),
                "source_ref": source_ref,
                "source_sha256": source_sha,
                "start": source_start,
                "end": source_end,
            }
            if (
                not isinstance(clause_id, str) or not clause_id
                or pending.get("work_type") != "authoring_content"
                or not isinstance(obligation_id, str)
                or not re.fullmatch(r"AO-[0-9a-f]{24}", obligation_id)
                or obligation_id in seen_obligation_ids
                or not isinstance(quote, str) or not quote.strip()
                or not isinstance(summary, str) or not summary.strip()
                or not isinstance(source_ref, str) or not source_ref
                or isinstance(source_start, bool) or not isinstance(source_start, int) or source_start < 0
                or isinstance(source_end, bool) or not isinstance(source_end, int) or source_end <= source_start
                or not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha)
                or not isinstance(evidence_ids, list) or not evidence_ids
                or any(not isinstance(value, str) or not value for value in evidence_ids)
                or pending.get("execution_authorized") is not False
            ):
                raise ValueError("validated source-content pending obligation is malformed")
            clause = clauses_by_id.get(clause_id)
            span = clause.get("source_span") if isinstance(clause, dict) else None
            span_evidence_id = span.get("evidence_id") if isinstance(span, dict) else None
            source_evidence = evidence_by_id.get(span_evidence_id) if isinstance(span_evidence_id, str) else None
            raw_source = source_evidence.get("text") if isinstance(source_evidence, dict) else None
            span_start = span.get("start_offset") if isinstance(span, dict) else None
            span_end = span.get("end_offset") if isinstance(span, dict) else None
            span_text = span.get("text") if isinstance(span, dict) else None
            clause_evidence_ids = clause.get("evidence_ids") if isinstance(clause, dict) else None
            clause_text = clause.get("text") if isinstance(clause, dict) else None
            expected_location = None
            if (
                isinstance(clause, dict)
                and isinstance(span, dict)
                and isinstance(span_evidence_id, str)
                and isinstance(raw_source, str)
                and isinstance(span_start, int) and not isinstance(span_start, bool)
                and isinstance(span_end, int) and not isinstance(span_end, bool)
                and 0 <= span_start < span_end <= len(raw_source)
                and isinstance(span_text, str)
                and raw_source[span_start:span_end] == span_text
                and hashlib.sha256(raw_source.encode("utf-8")).hexdigest()
                == span.get("source_sha256")
                and isinstance(clause_text, str)
                and span_text == clause_text
                and isinstance(clause_evidence_ids, list)
                and set(clause_evidence_ids) == {span_evidence_id}
                and evidence_ids == [span_evidence_id]
                and source_start < source_end <= len(span_text)
                and span_text[source_start:source_end] == quote
                and source_sha == sha256_json(span_text)
            ):
                expected_location = {
                    "evidence_id": span_evidence_id,
                    "start_offset": span_start + source_start,
                    "end_offset": span_start + source_end,
                    "source_sha256": span["source_sha256"],
                }
            expected_identity = {
                **identity_metadata,
            }
            expected_source_ref = "Q" + sha256_json({
                "request_sha256": review_request_sha,
                "check_id": clause_id,
                "start": source_start,
                "end": source_end,
                "text": quote,
            })[:16]
            if (
                expected_location is None
                or pending.get("source_location") != expected_location
                or not isinstance(analysis_identity, dict)
                or analysis_identity != expected_identity
                or independent_review.get("run_id") != expected_run_id
                or not isinstance(identity_metadata["case_id"], str)
                or not identity_metadata["case_id"].strip()
                or isinstance(identity_metadata["chunk_index"], bool)
                or not isinstance(identity_metadata["chunk_index"], int)
                or identity_metadata["chunk_index"] <= 0
                or isinstance(identity_metadata["attempt"], bool)
                or not isinstance(identity_metadata["attempt"], int)
                or identity_metadata["attempt"] <= 0
                or isinstance(identity_metadata["obligation_index"], bool)
                or not isinstance(identity_metadata["obligation_index"], int)
                or identity_metadata["obligation_index"] < 0
                or any(
                    not isinstance(identity_metadata[field], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", identity_metadata[field])
                    for field in (
                        "candidate_response_sha256", "review_request_sha256",
                        "review_response_sha256",
                    )
                )
                or pending.get("requirement_refs") != []
                or "AO-" + sha256_json(analysis_identity)[:24] != obligation_id
                or source_ref != expected_source_ref
            ):
                raise ValueError(
                    "source-content pending obligation, evidence, range, hash, or run is not current-source-bound"
                )
            gate = {
                "source_code": "independent_authoring_content_pending",
                **{k: copy.deepcopy(pending[k]) for k in ("canonical_obligation_key", "evaluation_unit_id") if k in pending},
                "category": "input_prerequisite",
                "source_text": quote,
                "reason": summary,
                "action": "请按这条来源义务补入本人真实研究内容；系统不会代写论文实质内容。完成后以 submission 模式重新开始一轮新运行。",
                "placeholder_text": f"【待补写真实论文内容：{clause_id}｜{obligation_id}】",
                "clause_ids": [clause_id],
                "evidence_ids": [span_evidence_id],
                "analysis_obligation_id": obligation_id,
                "analysis_obligation_identity": copy.deepcopy(analysis_identity),
                "work_type": "authoring_content",
                "obligation_summary": summary,
                "source_ref": source_ref,
                "source_start": source_start,
                "source_end": source_end,
                "source_text_sha256": source_sha,
                "source_location": expected_location,
                "producer_context": {
                    "run_id": expected_run_id,
                    "case_id": independent_review.get("case_id"),
                    "chunk_index": independent_review.get("chunk_index"),
                    "attempt": independent_review.get("attempt"),
                    "candidate_response_sha256": independent_review.get("candidate_response_sha256"),
                    "review_request_sha256": review_request_sha,
                    "review_response_sha256": independent_review.get("review_response_sha256"),
                },
                "requirement_ids": [],
                "question_ids": [],
                "execution_authorized": False,
                "producer_records": [
                    _independent_obligation_producer_record(independent_review, pending)
                ],
            }
            gates.append(gate)
            seen_obligation_ids.add(obligation_id)
    return gates


def _source_content_verification_release_gates(
    independent_reviews: list[dict[str, Any]],
    *, clauses: list[dict[str, Any]], evidence_doc: dict[str, Any],
    expected_run_id: str,
) -> list[dict[str, Any]]:
    """Project exact, AO-bound existing-content verification duties to draft gates."""
    if not isinstance(independent_reviews, list):
        raise ValueError("independent obligation reviews must be an array")
    if not isinstance(clauses, list) or not isinstance(evidence_doc, dict):
        raise ValueError("current clause and evidence artifacts are required for source-content verification gates")
    clauses_by_id = {
        str(item.get("id")): item for item in clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    evidence_by_id = {
        str(item.get("id")): item for item in evidence_doc.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    gates: list[dict[str, Any]] = []
    seen_obligation_ids: set[str] = set()
    for independent_review in independent_reviews:
        if not isinstance(independent_review, dict):
            raise ValueError("independent obligation review must be an object")
        source_items = independent_review.get("source_content_verification_items", [])
        external_items = independent_review.get("mixed_external_items", [])
        if not isinstance(source_items, list) or not isinstance(external_items, list):
            raise ValueError("independent review human-verification items must be arrays")
        pending_items = [(item, False) for item in source_items] + [
            (item, True) for item in external_items
        ]
        for pending, from_mixed_review in pending_items:
            if not isinstance(pending, dict):
                raise ValueError("source-content verification item must be an object")
            clause_id = pending.get("clause_id")
            obligation_id = pending.get("analysis_obligation_id")
            quote = pending.get("source_quote")
            evidence_ids = pending.get("evidence_ids")
            summary = pending.get("obligation_summary")
            source_ref = pending.get("source_ref")
            start, end = pending.get("source_start"), pending.get("source_end")
            source_sha = pending.get("source_text_sha256")
            source_location = pending.get("source_location")
            analysis_identity = pending.get("analysis_obligation_identity")
            external_action = pending.get("work_type") == "external_action"
            pending_work_code = pending.get("pending_work_code")
            if from_mixed_review and not external_action:
                raise ValueError("mixed external review item is not an external action")
            if isinstance(obligation_id, str) and obligation_id in seen_obligation_ids:
                raise ValueError("duplicate source-content verification obligation")
            if (
                not isinstance(clause_id, str) or not clause_id
                or pending.get("work_type") not in {"existing_content_verification", "external_action"}
                or (external_action and pending.get("disposition") != "external_action_pending")
                or not isinstance(obligation_id, str)
                or not re.fullmatch(r"AO-[0-9a-f]{24}", obligation_id)
                or obligation_id in seen_obligation_ids
                or not isinstance(quote, str) or not quote.strip()
                or not isinstance(summary, str) or not summary.strip()
                or not isinstance(source_ref, str) or not source_ref
                or isinstance(start, bool) or not isinstance(start, int) or start < 0
                or isinstance(end, bool) or not isinstance(end, int) or end <= start
                or not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha)
                or not isinstance(evidence_ids, list) or not evidence_ids
                or any(not isinstance(value, str) or not value for value in evidence_ids)
                or pending.get("execution_authorized") is not False
            ):
                raise ValueError("validated source-content verification item is malformed")
            clause = clauses_by_id.get(clause_id)
            span = clause.get("source_span") if isinstance(clause, dict) else None
            span_evidence_id = span.get("evidence_id") if isinstance(span, dict) else None
            source_evidence = evidence_by_id.get(span_evidence_id) if isinstance(span_evidence_id, str) else None
            raw_source = source_evidence.get("text") if isinstance(source_evidence, dict) else None
            span_text = span.get("text") if isinstance(span, dict) else None
            span_start = span.get("start_offset") if isinstance(span, dict) else None
            span_end = span.get("end_offset") if isinstance(span, dict) else None
            expected_location = None
            if (
                isinstance(clause, dict)
                and isinstance(span, dict)
                and isinstance(span_evidence_id, str)
                and isinstance(raw_source, str)
                and isinstance(span_start, int) and not isinstance(span_start, bool)
                and isinstance(span_end, int) and not isinstance(span_end, bool)
                and 0 <= span_start < span_end <= len(raw_source)
                and isinstance(span_text, str)
                and raw_source[span_start:span_end] == span_text
                and hashlib.sha256(raw_source.encode("utf-8")).hexdigest() == span.get("source_sha256")
                and 0 <= start < end <= len(span_text)
                and span_text[start:end] == quote
                and source_sha == sha256_json(span_text)
                and evidence_ids == [span_evidence_id]
                and pending.get("source_location") == {
                    "evidence_id": span_evidence_id,
                    "start_offset": span_start + start,
                    "end_offset": span_start + end,
                    "source_sha256": span["source_sha256"],
                }
            ):
                expected_location = {
                    "evidence_id": span_evidence_id,
                    "start_offset": span_start + start,
                    "end_offset": span_start + end,
                    "source_sha256": span["source_sha256"],
                }
            if expected_location is None or source_location != expected_location:
                raise ValueError(
                    "existing-content verification obligation, evidence, range, or hash is not bound to current source"
                )
            if pending_work_code is not None:
                matching_facts = [fact for fact in compile_pending_source_work(span_text)
                                  if fact["code"] == pending_work_code
                                  and start <= fact["start"] and end >= fact["end"]]
                if external_action or len(matching_facts) != 1:
                    raise ValueError("pending human-work code is not bound to the current source atom")
            obligation_index = (
                analysis_identity.get("obligation_index")
                if isinstance(analysis_identity, dict) else None
            )
            identity_metadata = {
                "protocol": OBLIGATION_ANALYSIS_LEDGER_PROTOCOL,
                "run_id": expected_run_id,
                "case_id": independent_review.get("case_id"),
                "chunk_index": independent_review.get("chunk_index"),
                "attempt": independent_review.get("attempt"),
                "candidate_response_sha256": independent_review.get("candidate_response_sha256"),
                "review_request_sha256": independent_review.get("review_request_sha256"),
                "review_response_sha256": independent_review.get("review_response_sha256"),
                "check_id": clause_id,
                "obligation_index": obligation_index,
                "source_ref": source_ref,
                "source_sha256": source_sha,
                "start": start,
                "end": end,
            }
            if (
                not isinstance(expected_run_id, str) or not expected_run_id
                or not isinstance(analysis_identity, dict)
                or independent_review.get("run_id") != expected_run_id
                or not isinstance(identity_metadata["case_id"], str)
                or not identity_metadata["case_id"].strip()
                or analysis_identity != identity_metadata
                or isinstance(identity_metadata["chunk_index"], bool)
                or not isinstance(identity_metadata["chunk_index"], int)
                or identity_metadata["chunk_index"] <= 0
                or isinstance(identity_metadata["attempt"], bool)
                or not isinstance(identity_metadata["attempt"], int)
                or identity_metadata["attempt"] <= 0
                or isinstance(obligation_index, bool)
                or not isinstance(obligation_index, int)
                or obligation_index < 0
                or any(
                    not isinstance(identity_metadata[field], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", identity_metadata[field])
                    for field in (
                        "candidate_response_sha256", "review_request_sha256",
                        "review_response_sha256",
                    )
                )
                or pending.get("requirement_refs") != []
                or "AO-" + sha256_json(analysis_identity)[:24] != obligation_id
            ):
                raise ValueError(
                    "existing-content verification obligation identity is not bound to the current review run"
                )
            expected_source_ref = "Q" + sha256_json({
                "request_sha256": identity_metadata["review_request_sha256"],
                "check_id": clause_id,
                "start": start,
                "end": end,
                "text": quote,
            })[:16]
            if source_ref != expected_source_ref:
                raise ValueError(
                    "existing-content verification source_ref is not canonical for the current review request"
                )
            gates.append({
                "source_code": (
                    "independent_mixed_external_action" if from_mixed_review
                    else "independent_external_action" if external_action
                    else "independent_existing_content_verification"
                ),
                **{k: copy.deepcopy(pending[k]) for k in ("canonical_obligation_key", "evaluation_unit_id") if k in pending},
                "category": (
                    "runtime_manual_unverifiable" if external_action
                    else "semantic_content_review"
                ),
                "source_text": quote,
                "reason": summary,
                "action": pending_work_action(pending_work_code) or (
                    "请人工核对真实审批、同意或其他外部行动的完成证据并记录结论；"
                    "文档中的文字或占位不能替代该证据，重新绑定复核前不得提交。"
                    if external_action else
                    "请人工对照原始要求核验论文现有内容，并记录对应的段落、数据、图表或引文位置及结论；"
                    "记录经当前运行重新绑定和复核前，此项仍未通过。"
                ),
                "placeholder_text": f"【待人工核验：{obligation_id}｜{summary}】",
                "clause_ids": [clause_id],
                "evidence_ids": [span_evidence_id],
                "analysis_obligation_id": obligation_id,
                "analysis_obligation_identity": copy.deepcopy(analysis_identity),
                "work_type": pending["work_type"],
                **({"pending_work_code": pending_work_code} if pending_work_code is not None else {}),
                "obligation_summary": summary,
                "source_ref": source_ref,
                "source_start": start,
                "source_end": end,
                "source_text_sha256": source_sha,
                "source_location": expected_location,
                "execution_authorized": False,
                "producer_records": [
                    _independent_obligation_producer_record(independent_review, pending)
                ],
            })
            seen_obligation_ids.add(obligation_id)
    return gates


def _scope_unresolved_release_gates(
    independent_reviews: list[dict[str, Any]],
    *, clauses: list[dict[str, Any]], evidence_doc: dict[str, Any],
) -> list[dict[str, Any]]:
    """Project each validated, analysis-only scope obligation into its own draft marker."""
    if not isinstance(independent_reviews, list):
        raise ValueError("independent obligation reviews must be an array")
    gates: list[dict[str, Any]] = []
    seen_obligation_ids: set[str] = set()
    clauses_by_id = {
        str(item.get("id")): item for item in clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    evidence_by_id = {
        str(item.get("id")): item for item in evidence_doc.get("evidence", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for independent_review in independent_reviews:
        if not isinstance(independent_review, dict):
            raise ValueError("independent obligation review must be an object")
        items = independent_review.get("scope_unresolved_items", [])
        if not isinstance(items, list):
            raise ValueError("independent review scope-unresolved items must be an array")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("scope-unresolved item must be an object")
            clause_id = item.get("clause_id")
            obligation_id = item.get("analysis_obligation_id")
            quote = item.get("source_quote")
            summary = item.get("obligation_summary")
            evidence_ids = item.get("evidence_ids")
            codes = item.get("scope_dependency_codes")
            dimensions = item.get("scope_dependency_dimensions")
            start, end = item.get("source_start"), item.get("source_end")
            source_sha = item.get("source_text_sha256")
            source_ref = item.get("source_ref")
            source_location = item.get("source_location")
            analysis_identity = item.get("analysis_obligation_identity")
            if isinstance(obligation_id, str) and obligation_id in seen_obligation_ids:
                raise ValueError("duplicate scope-unresolved obligation")
            source_clause = clauses_by_id.get(clause_id) if isinstance(clause_id, str) else None
            source_span = source_clause.get("source_span") if isinstance(source_clause, dict) else None
            span_evidence_id = source_span.get("evidence_id") if isinstance(source_span, dict) else None
            span_evidence = evidence_by_id.get(span_evidence_id) if isinstance(span_evidence_id, str) else None
            span_source_text = span_evidence.get("text") if isinstance(span_evidence, dict) else None
            span_start = source_span.get("start_offset") if isinstance(source_span, dict) else None
            span_end = source_span.get("end_offset") if isinstance(source_span, dict) else None
            span_text = source_span.get("text") if isinstance(source_span, dict) else None
            expected_location = None
            if (
                isinstance(span_evidence_id, str)
                and isinstance(span_source_text, str)
                and isinstance(span_start, int) and not isinstance(span_start, bool)
                and isinstance(span_end, int) and not isinstance(span_end, bool)
                and isinstance(span_text, str)
                and 0 <= span_start < span_end <= len(span_source_text)
                and span_source_text[span_start:span_end] == span_text
                and hashlib.sha256(span_source_text.encode("utf-8")).hexdigest()
                == source_span.get("source_sha256")
                and isinstance(start, int) and not isinstance(start, bool)
                and isinstance(end, int) and not isinstance(end, bool)
                and 0 <= start < end <= len(span_text)
                and quote == span_text[start:end]
                and source_sha == sha256_json(span_text)
            ):
                expected_location = {
                    "evidence_id": span_evidence_id,
                    "start_offset": span_start + start,
                    "end_offset": span_start + end,
                    "source_sha256": source_span["source_sha256"],
                }
            identity_metadata = {
                "protocol": OBLIGATION_ANALYSIS_LEDGER_PROTOCOL,
                "run_id": independent_review.get("run_id"),
                "case_id": independent_review.get("case_id"),
                "chunk_index": independent_review.get("chunk_index"),
                "attempt": independent_review.get("attempt"),
                "candidate_response_sha256": independent_review.get("candidate_response_sha256"),
                "review_request_sha256": independent_review.get("review_request_sha256"),
                "review_response_sha256": independent_review.get("review_response_sha256"),
                "check_id": clause_id,
                "obligation_index": (
                    analysis_identity.get("obligation_index")
                    if isinstance(analysis_identity, dict) else None
                ),
                "source_ref": source_ref,
                "source_sha256": source_sha,
                "start": start,
                "end": end,
            }
            if (
                not isinstance(clause_id, str) or not clause_id
                or not isinstance(obligation_id, str) or not re.fullmatch(r"AO-[0-9a-f]{24}", obligation_id)
                or item.get("work_type") != "scope_clarification"
                or obligation_id in seen_obligation_ids
                or not isinstance(quote, str) or not quote
                or not isinstance(summary, str) or not summary.strip()
                or not isinstance(evidence_ids, list) or not evidence_ids
                or any(not isinstance(value, str) or not value for value in evidence_ids)
                or not isinstance(codes, list) or not codes
                or any(not isinstance(value, str) or not value for value in codes)
                or not isinstance(dimensions, list) or not dimensions
                or any(not isinstance(value, str) or not value for value in dimensions)
                or isinstance(start, bool) or not isinstance(start, int) or start < 0
                or isinstance(end, bool) or not isinstance(end, int) or end <= start
                or not isinstance(source_sha, str)
                or len(source_sha) != 64
                or any(char not in "0123456789abcdef" for char in source_sha)
                or not isinstance(source_ref, str) or not source_ref
                or span_evidence_id not in evidence_ids
                or expected_location is None
                or source_location != expected_location
                or item.get("execution_authorized") is not False
                or not isinstance(analysis_identity, dict)
                or analysis_identity != identity_metadata
                or not isinstance(identity_metadata["run_id"], str)
                or not identity_metadata["run_id"]
                or not isinstance(identity_metadata["case_id"], str)
                or not identity_metadata["case_id"]
                or isinstance(identity_metadata["chunk_index"], bool)
                or not isinstance(identity_metadata["chunk_index"], int)
                or identity_metadata["chunk_index"] <= 0
                or isinstance(identity_metadata["attempt"], bool)
                or not isinstance(identity_metadata["attempt"], int)
                or identity_metadata["attempt"] <= 0
                or isinstance(identity_metadata["obligation_index"], bool)
                or not isinstance(identity_metadata["obligation_index"], int)
                or identity_metadata["obligation_index"] < 0
                or any(
                    not isinstance(identity_metadata[field], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", identity_metadata[field])
                    for field in (
                        "candidate_response_sha256", "review_request_sha256",
                        "review_response_sha256",
                    )
                )
                or "AO-" + sha256_json(analysis_identity)[:24] != obligation_id
            ):
                raise ValueError(
                    "validated scope-unresolved item is malformed, unbound to exact source, or executable"
                )
            seen_obligation_ids.add(obligation_id)
            gate = {
                "source_code": "independent_scope_unresolved",
                **{k: copy.deepcopy(item[k]) for k in ("canonical_obligation_key", "evaluation_unit_id") if k in item},
                "category": "runtime_manual_unverifiable",
                "work_type": "scope_clarification",
                "source_text": quote,
                "reason": summary,
                "action": (
                    "请人工确认这条来源义务的适用对象、计量单位或条件；不要将其视为已满足。"
                    "确认后应以权威输入重新运行。"
                ),
                "placeholder_text": f"【待人工处理：待确认适用范围：{clause_id}｜{obligation_id}】",
                "clause_ids": [clause_id],
                "evidence_ids": sorted(set(evidence_ids)),
                "analysis_obligation_id": obligation_id,
                "analysis_obligation_identity": copy.deepcopy(analysis_identity),
                "obligation_summary": summary,
                "scope_dependency_codes": sorted(set(codes)),
                "scope_dependency_dimensions": sorted(set(dimensions)),
                "source_ref": source_ref,
                "source_start": start,
                "source_end": end,
                "source_text_sha256": source_sha,
                "execution_authorized": False,
            }
            gate["source_location"] = copy.deepcopy(expected_location)
            gate["producer_records"] = [
                _independent_obligation_producer_record(independent_review, item)
            ]
            gates.append(gate)
    return gates


def validate_host_review_receipts(
    *, response_path: Path, audit_path: Path, receipt_path: Path,
    extraction_manifest: dict[str, Any], work: Path, output_policy: str = "submission",
) -> dict[str, Any]:
    """Bind the final deterministic stage to the immutable host review."""
    response_path = _path_under(response_path, work, label="host response")
    audit_path = _path_under(audit_path, work, label="host audit")
    receipt_path = _path_under(receipt_path, work, label="merge receipt")
    response = read_json(response_path)
    audit = read_json(audit_path)
    receipt = read_json(receipt_path)
    response_contract_version = response.get("contract_version") if isinstance(response, dict) else None
    if response_contract_version not in SUPPORTED_HOST_REVIEW_CONTRACTS:
        raise ValueError(
            "host response has unsupported contract_version: "
            f"{response_contract_version!r}"
        )
    expected_run_id = extraction_manifest.get("run_id")
    # ``llm_request_sha256`` is the legacy name for the semantic request-body
    # hash. Prefer the explicit field, but retain a read-only compatibility
    # fallback for manifests produced before the hash domains were separated.
    expected_request_body_sha = (
        extraction_manifest.get("llm_request_body_sha256")
        or extraction_manifest.get("llm_request_sha256")
    )
    expected_request_envelope_sha = extraction_manifest.get(
        "llm_request_envelope_sha256"
    )
    expected_request_file_sha = extraction_manifest.get("llm_request_file_sha256")
    expected_runtime_context = extraction_manifest.get("runtime_context")
    if not expected_run_id or not expected_request_body_sha:
        raise ValueError("fresh extraction manifest is missing run_id or request body hash")
    if receipt.get("status") != "merged" or receipt.get("protocol") != "host_agent_semantic_review":
        raise ValueError("merge receipt is not a successful host-agent semantic-review receipt")
    if receipt.get("run_id") != expected_run_id:
        raise ValueError("merge receipt run_id does not match the fresh extraction")
    if receipt.get("request_body_sha256", receipt.get("request_sha256")) != expected_request_body_sha:
        raise ValueError("merge receipt request body hash does not match the fresh request")
    if expected_request_envelope_sha and receipt.get("request_envelope_sha256") != expected_request_envelope_sha:
        raise ValueError("merge receipt request envelope hash does not match the fresh request")
    if expected_request_file_sha and receipt.get("request_file_sha256") != expected_request_file_sha:
        raise ValueError("merge receipt request file hash does not match the fresh request")
    if receipt.get("aggregate_sha256") != sha256_json(response):
        raise ValueError("merge receipt aggregate_sha256 does not match the response")
    if expected_runtime_context is not None and receipt.get("runtime_context") != expected_runtime_context:
        raise ValueError("merge receipt runtime context does not match the fresh request")
    merged_response_path = receipt.get("merged_response_path")
    if merged_response_path and Path(str(merged_response_path)).resolve() != response_path:
        raise ValueError("merge receipt response path does not match --llm-response")
    if audit.get("status") != "merged" or audit.get("run_id") != expected_run_id:
        raise ValueError("host-agent audit is not a successful record for the fresh run")
    if audit.get("response_contract_version") != response_contract_version:
        raise ValueError("host-agent audit response contract does not match the response")
    if audit.get("adapter_id") == "codex" and audit.get("structured_output_mode") != "native_schema":
        raise ValueError(
            "release host-agent audit must prove native Codex structured output"
        )
    if expected_runtime_context is not None and audit.get("runtime_context") != expected_runtime_context:
        raise ValueError("host-agent audit runtime context does not match the fresh request")
    if audit.get("response_path") and Path(str(audit["response_path"])).resolve() != response_path:
        raise ValueError("host-agent audit response path does not match --llm-response")
    merge = audit.get("merge") if isinstance(audit.get("merge"), dict) else {}
    if merge.get("aggregate_sha256") != receipt.get("aggregate_sha256"):
        raise ValueError("host-agent audit merge hash does not match the merge receipt")
    if merge.get("request_body_sha256", merge.get("request_sha256")) != expected_request_body_sha:
        raise ValueError("host-agent audit request body hash does not match the fresh request")
    if expected_request_envelope_sha and merge.get("request_envelope_sha256") != expected_request_envelope_sha:
        raise ValueError("host-agent audit request envelope hash does not match the fresh request")
    if expected_request_file_sha and merge.get("request_file_sha256") != expected_request_file_sha:
        raise ValueError("host-agent audit request file hash does not match the fresh request")
    if expected_runtime_context is not None and merge.get("runtime_context") != expected_runtime_context:
        raise ValueError("host-agent merge runtime context does not match the fresh request")
    if merge.get("merge_receipt_path") and Path(str(merge["merge_receipt_path"])).resolve() != receipt_path:
        raise ValueError("host-agent audit receipt path does not match the supplied receipt")
    marker_path_value = receipt.get("merge_commit_path")
    if not marker_path_value:
        raise ValueError("merge receipt does not name a final merge commit marker")
    marker_path = _path_under(
        Path(str(marker_path_value)), work, label="merge commit marker",
    )
    if marker_path != (receipt_path.parent / "merge-commit.json").resolve():
        raise ValueError("merge commit marker path does not match the receipt directory")
    if not marker_path.is_file():
        raise ValueError("final merge commit marker is missing")
    marker = read_json(marker_path)
    if (
        marker.get("status") != "committed"
        or marker.get("protocol") != "host_agent_semantic_review_merge"
        or marker.get("run_id") != expected_run_id
        or marker.get("aggregate_sha256") != receipt.get("aggregate_sha256")
    ):
        raise ValueError("merge commit marker is not bound to the current merge receipt")
    marker_artifacts = marker.get("artifacts")
    if not isinstance(marker_artifacts, list):
        raise ValueError("merge commit marker artifacts must be an array")
    artifact_records: dict[Path, str] = {}
    for item in marker_artifacts:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("merge commit marker contains an invalid artifact record")
        # The producer records artifact paths relative to the enclosing
        # review directory, not the pipeline work root.
        path = _path_under(receipt_path.parent.parent / item["path"], work, label="merge artifact")
        digest = item.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or path in artifact_records:
            raise ValueError("merge commit marker contains an invalid hash or duplicate path")
        if not path.is_file() or sha256_file(path) != digest:
            raise ValueError(f"merge artifact bytes do not match the commit marker: {path}")
        artifact_records[path] = digest
    ledger_path_value = receipt.get("semantic_review_ledger_path")
    ledger_sha = receipt.get("semantic_review_ledger_sha256")
    if not ledger_path_value or not ledger_sha:
        raise ValueError("merge receipt must include the semantic review ledger")
    ledger_path = _path_under(
        Path(str(ledger_path_value)), work, label="semantic review ledger"
    )
    if set(artifact_records) != {response_path, receipt_path, ledger_path}:
        raise ValueError("merge commit marker does not cover exactly the response, receipt, and ledger")
    if artifact_records[response_path] != sha256_file(response_path):
        raise ValueError("merged response bytes changed after commit")
    if artifact_records[receipt_path] != sha256_file(receipt_path):
        raise ValueError("merge receipt bytes changed after commit")
    if artifact_records[ledger_path] != sha256_file(ledger_path):
        raise ValueError("semantic review ledger bytes changed after commit")
    ledger = read_json(ledger_path)
    if sha256_json(ledger) != ledger_sha:
        raise ValueError("semantic review ledger hash does not match the receipt")
    if ledger.get("response_sha256") != receipt.get("aggregate_sha256"):
        raise ValueError("semantic review ledger is not bound to the merged response")
    if merge.get("semantic_review_ledger_sha256") != ledger_sha:
        raise ValueError("host-agent audit ledger hash does not match the receipt")
    independent_reviews = _validate_independent_obligation_receipts(
        audit=audit, review_root=audit_path.parent.resolve(),
        expected_run_id=str(expected_run_id),
        expected_request_body_sha=str(expected_request_body_sha),
        expected_request_envelope_sha=(
            str(expected_request_envelope_sha) if expected_request_envelope_sha else None
        ),
        expected_request_file_sha=(
            str(expected_request_file_sha) if expected_request_file_sha else None
        ),
        output_policy=output_policy,
    )
    return {
        "response": file_record(response_path),
        "host_agent_audit": file_record(audit_path),
        "merge_receipt": file_record(receipt_path),
        "merge_commit_marker": file_record(marker_path),
        "aggregate_sha256": receipt.get("aggregate_sha256"),
        "request_sha256": expected_request_body_sha,
        "request_body_sha256": expected_request_body_sha,
        "request_envelope_sha256": expected_request_envelope_sha,
        "request_file_sha256": expected_request_file_sha,
        "run_id": expected_run_id,
        "runtime_context": expected_runtime_context,
        "contract_version": response_contract_version,
        "independent_obligation_reviews": independent_reviews,
        "semantic_review_ledger": (
            {"path": str(ledger_path), "sha256": ledger_sha}
            if response_contract_version == HOST_REVIEW_CONTRACT_V3 else None
        ),
    }


def validate_semantic_contract_gate(
    *, response_path: Path, request_path: Path, require_provenance: bool,
) -> dict[str, Any]:
    """Validate the response immediately before capability planning.

    The requirements stage intentionally keeps malformed host output available
    as diagnostic evidence.  That is useful for root-cause analysis, but it
    must never be enough to reach capability planning.  This gate is the
    single preflight boundary for every ``--llm-response`` entry point:

    * the exact current request owns the response schema and clause set;
    * the shared contract validator owns cross-array relation checks; and
    * provenance is mandatory for release/receipt-bound runs, while an
      explicitly offline supported-subset fixture may omit it.

    No repair, reclassification, or inferred relation is performed here.
    """
    response_path = response_path.expanduser().resolve()
    request_path = request_path.expanduser().resolve()
    response = read_json(response_path)
    request = read_json(request_path)
    if not isinstance(request, dict):
        raise ValueError("semantic contract gate request is not an object")
    if not isinstance(response, dict):
        raise ValueError("semantic contract gate response is not an object")
    contract_errors = validate_host_review_response(response, request)
    expected_provenance = request.get("provenance")
    actual_provenance = response.get("provenance")
    provenance_required = bool(require_provenance)
    provenance_errors: list[str] = []
    if provenance_required or isinstance(actual_provenance, dict):
        if not isinstance(expected_provenance, dict):
            provenance_errors = ["request_provenance_missing"]
        else:
            provenance_errors = validate_response_provenance(
                response, expected_provenance, require_fresh_origin=True,
            )
    if contract_errors or provenance_errors:
        details = [*contract_errors, *[f"provenance:{item}" for item in provenance_errors]]
        raise ValueError(
            "semantic contract/provenance gate failed before capability planning: "
            + "; ".join(details[:24])
        )
    return {
        "status": "passed",
        "response_path": str(response_path),
        "request_path": str(request_path),
        "response_sha256": sha256_json(response),
        "request_sha256": sha256_json(request),
        "contract_version": response.get("contract_version"),
        "contract_errors": [],
        "provenance_required": provenance_required,
        "provenance_validated": bool(provenance_required or isinstance(actual_provenance, dict)),
        "provenance_errors": [],
        "offline_provenance_exception": bool(
            not provenance_required and not isinstance(actual_provenance, dict)
        ),
    }


def requirements_normalization_errors(
    normalization: dict[str, Any], original_record: dict[str, Any], original_suffix: str,
) -> list[str]:
    """Verify the deterministic adapter record before trusting extraction output."""
    errors: list[str] = []
    original = normalization.get("original") if isinstance(normalization.get("original"), dict) else {}
    normalized = normalization.get("normalized") if isinstance(normalization.get("normalized"), dict) else {}
    if normalization.get("status") != "completed":
        errors.append("normalization_not_completed")
    if normalization.get("artifact_reused") is not False:
        errors.append("normalized_artifact_reuse_not_disproven")
    if original.get("path") != original_record.get("path"):
        errors.append("normalization_original_path_mismatch")
    if original.get("sha256") != original_record.get("sha256"):
        errors.append("normalization_original_sha256_mismatch")
    if original.get("bytes") != original_record.get("bytes"):
        errors.append("normalization_original_size_mismatch")
    expected_status = "converted" if original_suffix == ".doc" else "not_required"
    if normalization.get("conversion_status") != expected_status:
        errors.append("normalization_conversion_status_mismatch")
    if normalized.get("suffix") != ".docx" or normalized.get("kind") != "docx":
        errors.append("normalized_artifact_is_not_docx")
    normalized_path = Path(str(normalized.get("path") or ""))
    if not normalized_path.is_file():
        errors.append("normalized_artifact_missing")
    else:
        current = file_record(normalized_path)
        if current.get("sha256") != normalized.get("sha256"):
            errors.append("normalized_artifact_sha256_mismatch")
        if current.get("bytes") != normalized.get("bytes"):
            errors.append("normalized_artifact_size_mismatch")
    if original_suffix == ".doc" and normalized_path.resolve() == Path(original_record["path"]).resolve():
        errors.append("legacy_source_was_not_isolated")
    validation = normalization.get("validation")
    if not isinstance(validation, dict) or validation.get("status") != "valid":
        errors.append("normalized_docx_validation_missing")
    converter = normalization.get("converter")
    if original_suffix == ".doc" and (
        not isinstance(converter, dict)
        or not converter.get("tool")
        or not converter.get("version")
        or not isinstance(converter.get("command"), list)
    ):
        errors.append("converter_provenance_incomplete")
    return errors


def run_step(
    name: str,
    command: list[str],
    steps: list[dict[str, Any]],
    *,
    timeout: int = 1800,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    result = run_process(command, cwd=ROOT, timeout=timeout, **({"env": env} if env is not None else {}))
    steps.append({"name": name, "command": command, "returncode": result.returncode,
                  "stdout": result.stdout.strip(), "stderr": result.stderr.strip()})
    return result


def requirement_blockers(
    spec: dict[str, Any], questions: list[Any], compliance_mode: str = "full",
    satisfied_clause_ids: set[str] | None = None,
    confirmed_semantic_issue_ids: set[str] | None = None,
    *, review_draft_manual_ledger: dict[str, Any] | None = None,
    allow_source_bound_review_draft_conflicts: bool = False,
) -> list[str]:
    """Return conditions that make the selected compliance mode unsafe."""
    satisfied_clause_ids = satisfied_clause_ids or set()
    confirmed_semantic_issue_ids = confirmed_semantic_issue_ids or set()
    analysis_relief_ids = (
        confirmed_semantic_issue_ids if compliance_mode == "supported_subset" else set()
    )
    excluded_ids = satisfied_clause_ids | analysis_relief_ids
    completeness = spec.get("completeness") if isinstance(spec.get("completeness"), dict) else {}
    blockers = []
    unresolved_ids = set(completeness.get("unresolved_clause_ids") or []) - excluded_ids
    if spec.get("status") == "needs_clarification" and (
        compliance_mode == "full" or unresolved_ids
    ):
        blockers.append("status_needs_clarification")
    if unresolved_ids: blockers.append("unresolved_clauses")
    if completeness.get("missing_clause_ids"): blockers.append("missing_clauses")
    if spec.get("blocking_errors") and not (
        allow_source_bound_review_draft_conflicts
        and compliance_mode == "supported_subset"
        and _reported_conflicts_have_exact_draft_markers(spec, review_draft_manual_ledger)
    ):
        blockers.append("blocking_errors")
    if questions:
        remaining_questions = [item for item in questions
                               if isinstance(item, dict)
                               and str(item.get("clause_id")) not in excluded_ids]
        if remaining_questions or not all(isinstance(item, dict) for item in questions):
            blockers.append("open_questions")
    if compliance_mode == "full" and confirmed_semantic_issue_ids:
        blockers.append("confirmed_semantic_issues")
    records = spec.get("clause_compliance") if isinstance(spec.get("clause_compliance"), list) else []
    records = [item for item in records
               if str(item.get("clause_id")) not in excluded_ids]
    if compliance_mode == "full":
        if not records:
            blockers.append("missing_clause_compliance")
        elif not compliance_report(records, "full", "analysis")["execution_ready"]:
            blockers.append("full_compliance_analysis_failed")
        if spec.get("semantic_review_provenance_valid") is not True:
            blockers.append("semantic_review_provenance_invalid")
    return blockers


def _reported_conflicts_have_exact_draft_markers(
    spec: dict[str, Any], ledger: dict[str, Any] | None,
) -> bool:
    """Keep the pipeline entrypoint while sharing the check with DOCX apply."""
    return review_draft_conflicts_have_exact_markers(spec, ledger)


def _is_current_run_review_draft_ledger(
    spec: dict[str, Any], ledger: dict[str, Any] | None,
) -> bool:
    if not isinstance(ledger, dict) or ledger.get("policy") != "review_draft_only" \
            or ledger.get("submission_ready") is not False:
        return False
    binding = ledger.get("binding")
    return bool(
        isinstance(binding, dict)
        and isinstance(spec.get("run_id"), str)
        and spec.get("run_id")
        and binding.get("run_id") == spec.get("run_id")
    )


def _source_bound_review_draft_preview_bypasses(
    spec: dict[str, Any], questions: list[Any], blockers: list[str],
    ledger: dict[str, Any] | None,
    satisfied_clause_ids: set[str] | None = None,
    confirmed_semantic_issue_ids: set[str] | None = None,
) -> set[str]:
    """Select preview bypasses only when every human item has a current marker."""
    if not _is_current_run_review_draft_ledger(spec, ledger):
        return set()
    assert isinstance(ledger, dict)
    items = ledger.get("items")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        return set()
    if any(not isinstance(item.get(key), list)
           for item in items for key in ("clause_ids", "question_ids")):
        return set()
    human_items = [item for item in items if item.get("category") in HUMAN_MARKER_CATEGORIES]
    question_ids = {
        question_id for item in human_items for question_id in item.get("question_ids", [])
        if isinstance(question_id, str) and question_id
    }
    bypasses: set[str] = set()
    excluded_ids = (satisfied_clause_ids or set()) | (confirmed_semantic_issue_ids or set())
    completeness = spec.get("completeness") if isinstance(spec.get("completeness"), dict) else {}
    unresolved_ids = {
        str(value) for value in completeness.get("unresolved_clause_ids", [])
        if isinstance(value, str) and value
    } - excluded_ids
    if ("unresolved_clauses" in blockers
            and review_draft_unresolved_clauses_have_markers(spec, ledger, excluded_ids)):
        bypasses.add("unresolved_clauses")
    if "status_needs_clarification" in blockers and (
        unresolved_ids
        and review_draft_unresolved_clauses_have_markers(spec, ledger, excluded_ids)
    ):
        bypasses.add("status_needs_clarification")
    if "open_questions" in blockers and questions:
        remaining: list[dict[str, Any]] = []
        for item in questions:
            if not isinstance(item, dict):
                return bypasses
            if str(item.get("clause_id")) in excluded_ids:
                continue
            remaining.append(item)
        if remaining and all(
            isinstance(item.get("question_id") or item.get("id"), str)
            and (item.get("question_id") or item.get("id")) in question_ids
            and item.get("scope") != "global"
            for item in remaining
        ):
            bypasses.add("open_questions")
    return bypasses


def _reported_conflict_release_gates(
    semantic_conflicts: Any, *, clauses: list[dict[str, Any]],
    evidence_doc: dict[str, Any],
) -> list[dict[str, Any]]:
    """Project unresolved source conflicts into source-bound review-draft markers."""
    if semantic_conflicts is None:
        return []
    if not isinstance(semantic_conflicts, list):
        raise ValueError("semantic conflicts must be an array")
    if not isinstance(clauses, list) or not isinstance(evidence_doc, dict):
        raise ValueError("conflict source bindings are unavailable")
    evidence_records = evidence_doc.get("evidence")
    if not isinstance(evidence_records, list):
        raise ValueError("conflict source evidence must be an array")
    clauses_by_id = {
        str(item.get("id")): item for item in clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    evidence_by_id = {
        str(item.get("id")): item for item in evidence_records
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    gates: list[dict[str, Any]] = []
    for index, conflict in enumerate(semantic_conflicts):
        if not isinstance(conflict, dict):
            raise ValueError(f"semantic conflict {index} must be an object")
        if conflict.get("status") not in {"unresolved", "requires_human_review"}:
            continue
        clause_ids = conflict.get("clause_ids")
        evidence_ids = conflict.get("evidence_ids")
        reason = conflict.get("reason")
        if (not isinstance(clause_ids, list) or not clause_ids
                or not all(isinstance(value, str) and value for value in clause_ids)
                or len(clause_ids) != len(set(clause_ids))):
            raise ValueError(f"semantic conflict {index} has invalid clause bindings")
        if (not isinstance(evidence_ids, list) or not evidence_ids
                or not all(isinstance(value, str) and value for value in evidence_ids)
                or len(evidence_ids) != len(set(evidence_ids))):
            raise ValueError(f"semantic conflict {index} has invalid evidence bindings")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"semantic conflict {index} has no review reason")
        source_clauses = [clauses_by_id.get(clause_id) for clause_id in clause_ids]
        if any(clause is None for clause in source_clauses):
            raise ValueError(f"semantic conflict {index} references an unknown clause")
        bound_evidence_ids = {
            str(evidence_id)
            for clause in source_clauses
            for evidence_id in (clause.get("evidence_ids") or [])
        }
        if not set(evidence_ids).issubset(bound_evidence_ids):
            raise ValueError(f"semantic conflict {index} cites evidence outside its clauses")
        if any(evidence_id not in evidence_by_id for evidence_id in evidence_ids):
            raise ValueError(f"semantic conflict {index} cites missing evidence")
        source_texts: list[str] = []
        for evidence_id in evidence_ids:
            evidence = evidence_by_id[evidence_id]
            text = evidence.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"semantic conflict {index} cites evidence without source text")
            exact_spans: list[tuple[str, str]] = []
            for clause_id, clause in zip(clause_ids, source_clauses):
                span = clause.get("source_span") if isinstance(clause, dict) else None
                if not isinstance(span, dict) or span.get("evidence_id") != evidence_id:
                    continue
                start, end = span.get("start_offset"), span.get("end_offset")
                source_span_text = span.get("text")
                if (not isinstance(start, int) or isinstance(start, bool)
                        or not isinstance(end, int) or isinstance(end, bool)
                        or not isinstance(source_span_text, str)
                        or not 0 <= start < end <= len(text)
                        or text[start:end] != source_span_text
                        or hashlib.sha256(text.encode("utf-8")).hexdigest() != span.get("source_sha256")):
                    raise ValueError(f"semantic conflict {index} has an invalid source span for {clause_id}")
                exact_spans.append((clause_id, source_span_text))
            if exact_spans:
                source_texts.extend(
                    f"{clause_id} [{evidence_id}]: {source_span_text}"
                    for clause_id, source_span_text in exact_spans
                )
            else:
                source_texts.append(f"{evidence_id}: {text}")
        gates.append({
            "source_code": f"reported_conflict:{index}",
            "category": "semantic_content_review",
            "clause_ids": list(clause_ids),
            "evidence_ids": list(evidence_ids),
            "source_text": "\n".join(source_texts),
            "reason": reason,
            "action": "对照来源证据人工核对冲突并记录结论；完成前不得提交。",
            "producer_records": [{
                "producer": "reported_semantic_conflict",
                "record": copy.deepcopy(conflict),
            }],
        })
    return gates


def _template_conflict_release_gates(
    questions: Any, *, clauses: list[dict[str, Any]], evidence_doc: dict[str, Any],
    template_evidence: Any, official_template_record: dict[str, Any] | None,
    template_evidence_artifact_record: dict[str, Any] | None,
    external_standard_record: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split typed cross-source template questions into auditable draft gates.

    Written-source evidence remains in ``evidence_ids``; official-template
    evidence remains separately typed and bound to the exact extracted
    template artifact.  The two evidence namespaces must never be unioned and
    then rebound to one clause.
    """
    if not isinstance(questions, list):
        raise ValueError("template conflict question source must be an array")
    typed = [item for item in questions if isinstance(item, dict) and (
        item.get("source_type") in {"template_reconciliation_conflict", "bibliography_standard_edition_confirmation"}
        or "template_evidence_ids" in item
    )]
    if not typed:
        return copy.deepcopy(questions), []
    if not isinstance(template_evidence, dict):
        raise ValueError("template conflict has no current template-evidence artifact")
    if not isinstance(official_template_record, dict):
        raise ValueError("template conflict has no bound official-template source")
    if not isinstance(template_evidence_artifact_record, dict):
        raise ValueError("template conflict has no bound template-evidence artifact file")
    template_source = template_evidence.get("source")
    if not isinstance(template_source, dict):
        raise ValueError("template-evidence artifact has no source record")
    expected_source_sha = official_template_record.get("sha256")
    expected_template_path = official_template_record.get("path")
    if (
        template_source.get("kind") != "official_template_docx"
        or template_source.get("sha256") != expected_source_sha
        or template_source.get("path") != expected_template_path
        or template_source.get("bytes") != official_template_record.get("bytes")
    ):
        raise ValueError("template-evidence source does not match the current official template bytes")
    artifact_sha = template_evidence_artifact_record.get("sha256")
    if not isinstance(artifact_sha, str) or re.fullmatch(r"[0-9a-f]{64}", artifact_sha) is None:
        raise ValueError("template-evidence artifact hash is invalid")
    raw_template_items = template_evidence.get("items")
    if not isinstance(raw_template_items, list):
        raise ValueError("template-evidence artifact items must be an array")
    template_by_id: dict[str, dict[str, Any]] = {}
    for item in raw_template_items:
        if not isinstance(item, dict):
            raise ValueError("template-evidence item must be an object")
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id or item_id in template_by_id:
            raise ValueError("template-evidence IDs must be unique non-empty strings")
        provenance = item.get("provenance")
        if (
            not isinstance(provenance, dict)
            or provenance.get("source_kind") != "official_template_docx"
            or provenance.get("source_sha256") != expected_source_sha
            or provenance.get("source_path") != expected_template_path
        ):
            raise ValueError(f"template evidence {item_id} has stale or foreign provenance")
        template_by_id[item_id] = item

    remaining: list[dict[str, Any]] = []
    gates: list[dict[str, Any]] = []
    clause_map = {
        item["id"]: item for item in clauses
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    for question_index, raw in enumerate(questions):
        if not isinstance(raw, dict):
            raise ValueError(f"template conflict question {question_index} must be an object")
        if raw.get("source_type") == "bibliography_standard_edition_confirmation":
            # This is a typed, source-bound pending decision, NOT a draft-release
            # gate. Keep it in questions; the new hard blocker remains mandatory.
            from template_reconciliation import _bibliography_edition_holds
            bound = bind_question_records([raw], clauses, evidence_doc)[0]
            clause_id = bound["clause_id"]
            clause = clause_map[clause_id]
            written_ids = bound.get("evidence_ids", [])
            template_ids = raw.get("template_evidence_ids")
            if (
                bound.get("question_id") != "TQ-GB7714-" + clause_id
                or raw.get("source_text") != clause.get("text")
                or written_ids != clause.get("evidence_ids")
                or raw.get("requires_clarification") is not True
                or raw.get("candidate_roles") != ["bibliography_entry"]
                or not isinstance(template_ids, list)
                or not all(isinstance(value, str) and value for value in template_ids)
                or len(template_ids) != len(set(template_ids))
                or set(written_ids) & set(template_ids)
                or not isinstance(expected_source_sha, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_source_sha) is None
            ):
                raise ValueError("bibliography edition question has invalid source binding")
            observations = _bibliography_edition_holds([clause], template_evidence,
                {"external_current_standard": external_standard_record} if external_standard_record else {})
            if len(observations) != 1 or template_ids != [
                item["id"] for item in observations[0]["template_mentions"]
            ]:
                raise ValueError("bibliography edition question template evidence does not match current observations")
            pending_binding = {
                "written_clause": copy.deepcopy(clause),
                "written_evidence_items": [
                    copy.deepcopy(item) for item in evidence_doc["evidence"] if item["id"] in written_ids
                ],
                "template_source_path": expected_template_path,
                "template_source_sha256": expected_source_sha,
                "template_evidence_artifact_path": template_evidence_artifact_record.get("path"),
                "template_evidence_artifact_sha256": artifact_sha,
                "template_evidence_items": [copy.deepcopy(template_by_id[value]) for value in template_ids],
                "school_adoption_confirmed": False,
                "draft_release_allowed": False,
            }
            if external_standard_record:
                pending_binding["external_current_standard"] = copy.deepcopy(external_standard_record)
            if "edition_pending_binding" in raw and raw["edition_pending_binding"] != pending_binding:
                raise ValueError("bibliography edition question carries a stale pending binding")
            bound["edition_pending_binding"] = pending_binding
            remaining.append(bound)
            continue

        if raw.get("source_type") != "template_reconciliation_conflict":
            if "template_evidence_ids" in raw:
                raise ValueError("untyped question cannot cite template evidence IDs")
            remaining.append(copy.deepcopy(raw))
            continue

        qid = raw.get("question_id") or raw.get("id")
        clause_id = raw.get("clause_id")
        if not isinstance(qid, str) or not qid.strip():
            raise ValueError(f"template conflict question {question_index} has no ID")
        if not isinstance(clause_id, str) or clause_id not in clause_map:
            raise ValueError(f"template conflict question {qid} has no known written clause")
        written_ids = raw.get("written_evidence_ids")
        evidence_ids = raw.get("evidence_ids")
        template_ids = raw.get("template_evidence_ids")
        if (
            not isinstance(written_ids, list) or not written_ids
            or not all(isinstance(value, str) and value for value in written_ids)
            or len(written_ids) != len(set(written_ids))
            or evidence_ids != written_ids
        ):
            raise ValueError(f"template conflict question {qid} has invalid written evidence IDs")
        if (
            not isinstance(template_ids, list) or not template_ids
            or not all(isinstance(value, str) and value for value in template_ids)
            or len(template_ids) != len(set(template_ids))
        ):
            raise ValueError(f"template conflict question {qid} has invalid template evidence IDs")
        bound_question = bind_question_records([raw], clauses, evidence_doc)[0]
        if bound_question.get("question_id") != qid:
            raise ValueError(f"template conflict question {qid} changed identity during source binding")

        roles = raw.get("candidate_roles")
        property_path = raw.get("property")
        expected_values = raw.get("official_template_values")
        if (
            not isinstance(roles, list) or not roles
            or not all(isinstance(value, str) and value for value in roles)
            or not isinstance(property_path, str) or not property_path
            or not isinstance(expected_values, list) or not expected_values
        ):
            raise ValueError(f"template conflict question {qid} has incomplete semantic comparison")
        selected_items = [template_by_id.get(value) for value in template_ids]
        if any(item is None for item in selected_items):
            raise ValueError(f"template conflict question {qid} cites missing template evidence")

        observed_values: list[Any] = []
        for item in selected_items:
            assert isinstance(item, dict)
            role = item.get("semantic_role")
            category = item.get("category")
            value = item.get("value")
            observed: Any = None
            found = False
            if role not in roles:
                raise ValueError(f"template evidence for {qid} does not match a candidate role")
            if category == "semantic_style" and item.get("direct_semantic") is True:
                current: Any = value
                found = True
                for part in property_path.split("."):
                    if not isinstance(current, dict) or part not in current:
                        found = False
                        break
                    current = current[part]
                if found:
                    observed = current
            elif category in {"page_setting", "page_field", "structure"}:
                if item.get("property") == property_path:
                    found, observed = True, value
            elif category == "fixed_body" and isinstance(value, dict):
                if property_path == "before_role" and "before_role" in value:
                    found, observed = True, value["before_role"]
                elif property_path.startswith("items.") and property_path.endswith(".body_parts"):
                    found, observed = True, value
            if not found:
                raise ValueError(
                    f"template evidence for {qid} does not materialize property {property_path!r}"
                )
            observed_values.append(observed)
        canonical = lambda value: json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        if {canonical(value) for value in observed_values} != {
            canonical(value) for value in expected_values
        }:
            raise ValueError(f"template conflict question {qid} values do not match cited template evidence")

        clause = clause_map[clause_id]
        reason = str(raw.get("question") or "书面来源与官方模板证据冲突，须人工确认。")
        gates.append({
            "source_code": f"template_reconciliation_conflict:{qid}",
            "category": "semantic_content_review",
            "clause_ids": [clause_id],
            "requirement_ids": ([raw["requirement_id"]]
                                 if isinstance(raw.get("requirement_id"), str) else []),
            "question_ids": [qid],
            "evidence_ids": list(written_ids),
            "template_evidence_ids": list(template_ids),
            "template_source_sha256": expected_source_sha,
            "template_evidence_artifact_sha256": artifact_sha,
            "template_evidence_artifact_path": template_evidence_artifact_record.get("path"),
            "source_text": clause.get("text"),
            "reason": reason,
            "action": "分别对照书面条款和官方模板原始证据作出人工决定；未确认前保持冲突未解决。",
            "placeholder_text": f"【待人工处理：{qid}】",
            "original_blocking": True,
            "producer_records": [
                {"producer": "template_reconciliation_conflict_question", "record": copy.deepcopy(raw)},
                {"producer": "official_template_evidence_projection", "record": {
                    "artifact_path": template_evidence_artifact_record.get("path"),
                    "artifact_sha256": artifact_sha,
                    "source_path": expected_template_path,
                    "source_sha256": expected_source_sha,
                    "evidence_items": copy.deepcopy(selected_items),
                }},
            ],
        })
    return remaining, gates


def _bind_template_only_edition_pending(
    spec, clauses, reconciliation, template_evidence, official_template_record,
    template_evidence_artifact_record, external_standard_record,
):
    """Rebind template-only edition holds without inventing a written source clause."""
    from template_reconciliation import _bibliography_edition_holds, template_only_bibliography_blocker
    kind = "template_external_bibliography_edition_confirmation_required"
    actual = [item for item in spec.get("blocking_errors", []) if item.get("type") == kind]
    report_observations = [item for item in (reconciliation or {}).get("bibliography_standard_edition", [])
                           if item.get("written") is None]
    if not template_evidence:
        if actual or report_observations:
            raise ValueError("template-only edition evidence missing")
        return []
    source = template_evidence.get("source")
    recalculated = [item for item in _bibliography_edition_holds(
        clauses, template_evidence, {"external_current_standard": external_standard_record}
        ) if item["written"] is None]
    if report_observations != recalculated:
        raise ValueError("template-only edition observations differ from current sources")
    holds = [item for item in recalculated if item["status"] == "manual_confirmation_required"]
    expected = [template_only_bibliography_blocker(item, source) for item in holds]
    if actual != expected:
        raise ValueError("template-only edition hard blocker differs from current observations")
    if not holds:
        return []
    if (not isinstance(source, dict) or source.get("kind") != "official_template_docx"
            or not isinstance(official_template_record, dict)
            or any(source.get(key) != official_template_record.get(key) for key in ("path", "sha256", "bytes"))
            or not isinstance(source.get("sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) is None
            or not isinstance(template_evidence_artifact_record, dict)
            or not isinstance(template_evidence_artifact_record.get("sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", template_evidence_artifact_record["sha256"]) is None):
        raise ValueError("template-only edition evidence artifact or original source differs")
    sources = (reconciliation or {}).get("sources", {})
    if (sources.get("official_template_source") != source
            or sources.get("external_current_standard") != external_standard_record):
        raise ValueError("template-only edition reconciliation source binding differs")
    ids = set()
    for item in template_evidence.get("items", []):
        item_id = item.get("id")
        provenance = item.get("provenance")
        if (not isinstance(item_id, str) or not item_id or item_id in ids
                or not isinstance(provenance, dict)
                or provenance.get("source_kind") != "official_template_docx"
                or provenance.get("source_path") != source["path"]
                or provenance.get("source_sha256") != source["sha256"]):
            raise ValueError("template-only edition evidence provenance differs")
        ids.add(item_id)
    return [{
        "observation": copy.deepcopy(hold),
        "hard_blocker": copy.deepcopy(blocker),
        "template_evidence_artifact": copy.deepcopy(template_evidence_artifact_record),
        "school_adoption_confirmed": False,
        "draft_release_allowed": False,
    } for hold, blocker in zip(holds, actual)]


PREVIEW_PLACEHOLDER_BLOCKERS = {
    "status_needs_clarification",
    "unresolved_clauses",
    "open_questions",
}


def capability_gate_blocked(report: dict[str, Any], compliance_mode: str) -> bool:
    """Integrity is mode-independent; legal capability gaps remain explicit."""
    from pipeline_finding import integrity_findings
    items = report.get("findings", [])
    return bool(integrity_findings(items)) or (compliance_mode == "full" and any(
        item.get("blocking") for item in items))


def record_capability_summary(manifest: dict[str, Any], summary: dict[str, Any]) -> None:
    """Expose separate issue, clause, and requirement counts.

    ``capability_input_prerequisites`` historically meant clause-level gaps,
    so retain that field and add explicit totals rather than silently changing
    its meaning in old manifests.
    """
    manifest["capability_gaps"] = summary.get("gaps", 0)
    manifest["capability_backend_gaps"] = summary.get(
        "clause_backend_capability_gaps", summary.get("backend_capability_gaps", 0))
    manifest["capability_input_prerequisites"] = summary.get(
        "clause_input_prerequisites", summary.get("input_prerequisites", 0))
    manifest["capability_runtime_manual_unverifiable"] = summary.get(
        "clause_runtime_manual_unverifiable", summary.get("runtime_manual_unverifiable", 0))
    manifest["capability_confirmed_semantic_issues"] = summary.get(
        "confirmed_semantic_issues", 0)
    manifest["capability_external_not_applicable"] = summary.get(
        "clause_external_not_applicable", summary.get("external_not_applicable", 0))
    manifest["capability_clause_gaps"] = summary.get("clause_gaps", summary.get("gaps", 0))
    manifest["capability_requirement_gaps"] = summary.get("requirement_gaps", 0)
    manifest["capability_input_prerequisites_total"] = summary.get(
        "input_prerequisites", 0)
    manifest["capability_clause_input_prerequisites"] = summary.get(
        "clause_input_prerequisites", 0)
    manifest["capability_requirement_input_prerequisites"] = summary.get(
        "requirement_input_prerequisites", 0)


def official_template_from_profile(profile_path: Path) -> Path | None:
    """Resolve the official DOCX resource declared by a template profile."""
    profile = read_json(profile_path)
    for resource in profile.get("resources", []):
        if resource.get("kind") == "official_docx" and resource.get("path"):
            return (profile_path.resolve().parent / resource["path"]).resolve()
    return None


def merge_official_page_baseline(spec: dict[str, Any], official_docx: Path) -> list[str]:
    """Fill unspecified executable page properties from the official DOCX.

    The post-generation audit has always treated the official template as the
    fallback authority when a written rule is silent.  Applying the same
    fallback before generation prevents a guaranteed compare-time failure.
    Explicit written values remain untouched.
    """
    doc = Document(official_docx)
    if not doc.sections:
        return []
    section = doc.sections[0]
    page = spec.setdefault("page", {})
    added: list[str] = []
    if "size" not in page and abs(section.page_width.mm - 210) < 1 and abs(section.page_height.mm - 297) < 1:
        page["size"] = "A4"; added.append("size")
    if "orientation" not in page:
        page["orientation"] = "landscape" if section.page_width > section.page_height else "portrait"
        added.append("orientation")
    margins = page.setdefault("margins_pt", {})
    for key, value in {
        "top": section.top_margin, "bottom": section.bottom_margin,
        "left": section.left_margin, "right": section.right_margin,
        "header": section.header_distance, "footer": section.footer_distance,
        "gutter": section.gutter,
    }.items():
        if key not in margins and value is not None:
            margins[key] = round(value.pt, 3); added.append(f"margins_pt.{key}")
    page_number = page.get("page_number")
    if page_number is None:
        # Silence in the extracted requirements is not evidence that the
        # official template has no pagination.  Preserve its serialized
        # pgNumType/footer PAGE contract unless a written page-number rule is
        # explicitly supplied.
        page["page_number"] = {"preserve_existing_locations": True}
        added.append("page_number.preserve_existing_locations")
    elif isinstance(page_number, dict):
        explicit_formats = {page_number.get("front_matter_format"), page_number.get("body_format")} - {None}
        if not explicit_formats and not page_number.get("preserve_existing_locations"):
            page_number["preserve_existing_locations"] = True
            added.append("page_number.preserve_existing_locations")
    return added


def ensure_declared_cover(spec: dict[str, Any], clauses: list[dict[str, Any]]) -> bool:
    """Normalize an already explicit cover contract without inferring one.

    Natural-language keywords cannot establish that a cover exists, which
    fields it contains, or where those fields belong.  Those decisions belong
    to the host semantic review and its evidence-bound response.  This helper
    therefore only normalizes the placement of a cover object that the
    accepted contract already contains; an omitted cover remains omitted and
    is handled by the normal completeness/capability gates.
    """
    existing = spec.get("cover")
    if not isinstance(existing, dict):
        return False
    if existing.get("before_role") == "document_start":
        return False
    existing["before_role"] = "document_start"
    return True


def ensure_preview_cover_placeholders(spec: dict[str, Any], manifest: dict[str, Any]) -> list[str]:
    """Add explicitly declared cover roles that need a preview placeholder."""
    roles = spec.get("roles") if isinstance(spec.get("roles"), dict) else {}
    cover = spec.get("cover") if isinstance(spec.get("cover"), dict) else None
    if cover is None or "thesis_title_en" not in roles:
        return []
    fields = cover.get("fields") if isinstance(cover.get("fields"), list) else []
    existing = {str(item.get("id")) for item in fields if isinstance(item, dict)}
    if "title_en" in existing:
        return []
    next_order = max((int(item.get("order", 0)) for item in fields
                      if isinstance(item, dict) and isinstance(item.get("order"), int)), default=0) + 1
    fields.append({
        "id": "title_en",
        "label": "英文题目",
        "value_from": "thesis_profile.cover_metadata.title_en",
        "display_policy": "required",
        "order": next_order,
    })
    cover["fields"] = fields
    manifest.setdefault("preview_added_cover_fields", []).append("title_en")
    return ["title_en"]


def ensure_preview_page_number_selector(spec: dict[str, Any], manifest: dict[str, Any]) -> bool:
    """Use the synthetic thesis's explicit chapter-one boundary in preview mode."""
    page = spec.get("page") if isinstance(spec.get("page"), dict) else None
    rule = page.get("page_number") if page and isinstance(page.get("page_number"), dict) else None
    if rule is None:
        return False
    front = rule.get("front_matter_format")
    body = rule.get("body_format")
    if front is None or body is None or front == body or rule.get("body_start_selector"):
        return False
    rule["body_start_selector"] = {
        "strategy": "heading_text",
        # The source may number its first chapter with the Arabic digit or
        # the Chinese numeral. The section planner verifies a unique actual
        # paragraph match in the input DOCX; this pattern does not supply a
        # chapter title or create a boundary that is absent from the source.
        "heading_text_pattern": r"^第\s*(?:1|一)\s*章",
        "evidence_ids": [],
    }
    manifest["preview_inferred_page_number_selector"] = {
        "strategy": "heading_text",
        "heading_text_pattern": r"^第\s*(?:1|一)\s*章",
        "reason": "preview selector matches an explicit first-chapter heading; section-plan enforces a unique input paragraph",
    }
    manifest.setdefault("preview_bypassed_section_plan_findings", []).append("body_selector_required")
    return True


def compile_preflight_plans(spec: dict[str, Any], effective_input: Path,
                            template_profile_path: Path | None,
                            section_plan_path: Path,
                            assembly_plan_path: Path) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Compile read-only structural contracts before any style or DOCX mutation."""
    section_plan = compile_section_plan(spec, effective_input)
    write_json(section_plan_path, section_plan)
    section_errors = load_and_validate(section_plan, ROOT / "schema" / "section-plan.schema.json")
    if section_errors:
        raise ValueError("invalid compiled SectionPlan:\n" + "\n".join(section_errors))

    assembly_result = None
    if template_profile_path:
        profile = read_json(template_profile_path)
        if "regions" in profile:
            assembly_result = compile_region_graph(
                profile, template_path=official_template_from_profile(template_profile_path))
            write_json(assembly_plan_path, assembly_result)
        else:
            ordered_roles = profile.get("structure", {}).get("ordered_roles", [])
            required_roles = [item.get("role") for item in ordered_roles
                              if isinstance(item, dict) and item.get("required")]
            official_template = official_template_from_profile(template_profile_path)
            input_is_official = bool(
                official_template and effective_input.resolve() == official_template.resolve()
            )
            if required_roles and not input_is_official:
                issue = finding(
                    "assembly.contract_missing", "structural_preflight", "error", True,
                    "The template profile requires ordered structural roles, but declares no executable region graph for assembling a non-template source.",
                    [evidence("profile_id", profile.get("profile_id")),
                     evidence("required_roles", required_roles),
                     evidence("effective_input", str(effective_input.resolve())),
                     evidence("official_template", str(official_template) if official_template else None)],
                )
                assembly_result = {
                    "schema_version": "1.0",
                    "profile_id": profile.get("profile_id"),
                    "graph_id": None,
                    "status": "invalid",
                    "template_path": str(official_template) if official_template else None,
                    "assembly_plan": None,
                    "findings": [issue],
                }
                write_json(assembly_plan_path, assembly_result)
    return section_plan, assembly_result


def _main(argv: list[str], *, current_session_preflight: bool = False) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "requirements", type=Path,
        help="school requirements Word file (.doc is normalized automatically; .docx passes through)",
    )
    p.add_argument("input", type=Path, help="target thesis source (.tex for end-to-end conversion, or .docx for DOCX-stage use)")
    p.add_argument("output", type=Path, help="formatted output DOCX")
    p.add_argument("--work-dir", type=Path, required=True, help="directory for all auditable JSON products")
    p.add_argument("--allow-existing-work", action="store_true",
                   help="explicit compatibility override; otherwise a non-empty work directory is rejected")
    p.add_argument("--requirements-dir", type=Path,
                   help="stage-specific requirements artifact directory below --work-dir")
    p.add_argument("--external-standard-evidence", type=Path, help="reviewed pinned official external standard evidence")
    p.add_argument("--style-template", type=Path,
                   help="official template DOCX used for pre-generation evidence/reconciliation and style-role analysis")
    p.add_argument("--neutral-reference-docx", type=Path,
                   help="school-neutral DOCX baseline for synthetic conversion/render validation; disables official template/profile checks")
    p.add_argument("--prepare-host-review", action="store_true",
                   help="prepare evidence-bound packets for the current host Agent; never calls a provider")
    p.add_argument("--host-review-chunk-size", type=int, default=DEFAULT_HOST_REVIEW_CHUNK_SIZE,
                   help="target clauses per host-Agent packet (default: %(default)s; source-atomic groups may exceed target)")
    p.add_argument(
        "--llm-response", type=Path,
        help="offline complete host-review response produced by the native Host Agent",
    )
    p.add_argument(
        "--current-session-semantic-review-response", type=Path,
        help="separate exact-input-bound current-session abstract review; review_draft only",
    )
    p.add_argument("--host-agent-audit", type=Path,
                   help="immutable host-agent-run.json bound to --llm-response")
    p.add_argument("--merge-receipt", type=Path,
                   help="immutable merge-receipt.json bound to --llm-response")
    p.add_argument("--run-id", help="explicit current semantic-review run id when resuming a fresh host response")
    p.add_argument("--case-id", help="stable batch case identity bound into the host-review request")
    p.add_argument("--semantic-review-runtime", choices=["codex", "openclaw"],
                   help="explicit native runtime for post-format abstract semantic review")
    p.add_argument("--semantic-review-model",
                   help="explicit native model route for post-format abstract semantic review")
    p.add_argument("--semantic-review-reasoning-effort", type=resolve_reasoning_effort,
                   help="explicit native Codex reasoning effort; requires --semantic-review-runtime codex")
    p.add_argument("--thesis-profile", type=Path, help="JSON metadata for conditional requirements such as master/doctor limits")
    p.add_argument("--analysis-mode", choices=["llm_primary", "rule_only", "known_template"], default="llm_primary",
                   help="unseen templates default to full LLM semantic extraction and completeness review")
    p.add_argument("--compliance-mode", choices=["full", "supported_subset"], default="full",
                   help="full blocks every applicable unsupported/unverifiable DOCX clause; supported_subset is compatibility/testing only")
    p.add_argument("--output-policy", choices=["review_draft", "submission"], default="submission",
                   help="review_draft emits red manual-review markers; submission keeps strict release gates")
    p.add_argument("--capability-registry", type=Path,
                   help="optional backend capability registry (defaults to the bundled python-docx/OOXML registry)")
    p.add_argument("--source-inventory", type=Path,
                   help="optional JSON source inventory used by conditional backend capabilities")
    p.add_argument("--obligation-scope-inventory", type=Path,
                   help="source-first human-reviewed obligation scopes for separate review-draft coverage assessment")
    p.add_argument("--allow-unresolved", action="store_true",
                   help="unsafe expert override: continue despite unresolved style-map questions; requirement questions still block")
    p.add_argument("--prepare-semantic-review-only", action="store_true")
    p.add_argument("--allow-offline-review", action="store_true",
                   help="non-release test mode only; requires --output-policy review_draft and permits compilation without a native call receipt")
    p.add_argument("--offline-merge-receipt", type=Path,
                   help="current-run packet merge receipt; validates offline review bytes but never proves independent review or release readiness")
    p.add_argument("--offline-parent-merge-receipt", type=Path,
                   help="verified parent receipt for append-only fixed-declaration reprojection; reconstructs the exact old request identity under current pipeline code")
    p.add_argument(
        "--profile-confirmation-migration", type=Path,
        help=(
            "explicitly validate a user-confirmed profile provenance projection against "
            "the exact parent profile/request and fixed DOCX; the parent profile remains "
            "the semantic review identity, while the confirmed profile is used for generation"
        ),
    )
    p.add_argument("--preview-placeholders", action="store_true",
                   help="opt-in supported-subset preview: continue past unresolved requirement semantics while keeping the artifact non-submission-ready")
    p.add_argument(
        "--semantic-issue-confirmations", type=Path,
        help=(
            "run-bound user acknowledgements for unresolved semantic clauses; "
            "supported_subset may continue, full compliance remains blocked"
        ),
    )
    p.add_argument("--render-report", type=Path,
                   help="optional accepted Microsoft Word/PDF render evidence JSON")
    p.add_argument("--template-profile", type=Path,
                   help="official template profile whose structural audit must pass")
    p.add_argument("--template-fixed-values", type=Path,
                   help="validated school/template fixed-value contract")
    p.add_argument("--template-school",
                   help="exact school key selecting one fixed-value contract entry")
    p.add_argument("--require-submission-ready", action="store_true",
                   help="fail closed unless serialized DOCX and render evidence both prove submission readiness")
    p.add_argument("--strict-release", action="store_true",
                   help="formal release gate: fresh bound review, official template profile, render evidence, and submission readiness")
    p.add_argument("--tex-overlay", type=Path,
                   help="optional convert.sh YAML overlay, valid only when input is .tex")
    p.add_argument("--pandoc-arg", action="append", default=[],
                   help="extra argument forwarded to convert.sh/Pandoc for .tex input; repeat as needed")
    args = p.parse_args(argv)
    if bool(args.semantic_review_runtime) != bool(args.semantic_review_model):
        p.error("--semantic-review-runtime and --semantic-review-model must be supplied together")
    if args.semantic_review_reasoning_effort is not None and args.semantic_review_runtime != "codex":
        p.error("--semantic-review-reasoning-effort requires --semantic-review-runtime codex")
    if (args.current_session_semantic_review_response
            and not args.current_session_semantic_review_response.is_file()):
        p.error("current-session semantic review response file does not exist")
    if args.case_id is not None:
        args.case_id = args.case_id.strip()
        if not args.case_id or not all(
            character.isalnum() or character in ".-_" for character in args.case_id
        ):
            p.error("--case-id must contain only letters, digits, dot, underscore, or hyphen")
    validate_semantic_review_configuration(args, p)
    execution_compliance_mode = (
        "supported_subset" if args.output_policy == "review_draft"
        else args.compliance_mode
    )
    if args.host_review_chunk_size <= 0:
        p.error("--host-review-chunk-size must be a positive integer")
    if args.preview_placeholders and args.compliance_mode != "supported_subset" and args.output_policy != "review_draft":
        p.error("--preview-placeholders requires --compliance-mode supported_subset")
    if args.semantic_issue_confirmations and not args.semantic_issue_confirmations.is_file():
        p.error(f"semantic issue confirmation file does not exist: {args.semantic_issue_confirmations}")
    if bool(args.template_fixed_values) != bool(args.template_school):
        p.error("--template-fixed-values and --template-school must be supplied together")
    if args.neutral_reference_docx and (args.style_template or args.template_profile):
        p.error("--neutral-reference-docx cannot be combined with --style-template or --template-profile")
    if args.neutral_reference_docx and not args.neutral_reference_docx.is_file():
        p.error(f"neutral reference DOCX does not exist: {args.neutral_reference_docx}")
    if args.style_template and not args.style_template.is_file():
        p.error(f"style/official template DOCX does not exist: {args.style_template}")
    if args.obligation_scope_inventory:
        if args.output_policy != "review_draft":
            p.error("--obligation-scope-inventory is limited to review_draft scoring")
        if args.prepare_host_review:
            p.error("--obligation-scope-inventory is used only during review_draft generation, not review preparation")
        if not args.obligation_scope_inventory.is_file():
            p.error(f"obligation scope inventory does not exist: {args.obligation_scope_inventory}")

    work = args.work_dir.resolve()
    if args.prepare_semantic_review_only and (
        args.output_policy != "review_draft" or not args.allow_offline_review or not args.offline_merge_receipt
        or not args.llm_response or args.current_session_semantic_review_response or args.semantic_review_runtime
        or args.host_agent_audit or args.require_submission_ready or args.strict_release
        or args.output.resolve() != work / "not-generated.docx"
        or (work / "application").exists() or (work / "not-generated.docx").exists()
        or ((work / "current-session.json").exists() and not current_session_preflight)
    ):
        p.error("request-only requires a dedicated offline review workspace, not an active current-session run")
    if current_session_preflight:
        from current_session import inspect_session
        if (not args.prepare_semantic_review_only
            or inspect_session(work, include_checks=False)["next_action"] != "prepare_semantic_review"):
            p.error("current-session request-only stage requires a freshly merged registered run")
    current_code_fingerprint = runtime_code_fingerprint()
    offline_parent_identity: dict[str, Any] | None = None
    semantic_request_code_fingerprint = current_code_fingerprint["sha256"]
    if args.offline_parent_merge_receipt:
        try:
            offline_parent_identity = validate_offline_parent_merge_receipt(
                parent_receipt_path=args.offline_parent_merge_receipt,
                child_receipt_path=args.offline_merge_receipt,
                child_response_path=args.llm_response,
                child_work=work if args.llm_response else None,
                current_code_fingerprint_sha256=current_code_fingerprint["sha256"],
            )
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            p.error(f"offline parent merge lineage is invalid: {exc}")
        if args.run_id != offline_parent_identity.get("parent_run_id"):
            p.error("--run-id must preserve the verified offline parent semantic-review run")
        semantic_request_code_fingerprint = str(
            offline_parent_identity["inherited_request_code_fingerprint_sha256"]
        )
    requirements_dir = (args.requirements_dir.resolve() if args.requirements_dir
                        else work / "requirements")
    if requirements_dir == work or work not in requirements_dir.parents:
        p.error("--requirements-dir must be a child directory of --work-dir")
    style_map = work / "style-map.json"
    apply_dir = work / "application"; manifest_path = work / "pipeline-manifest.json"
    capability_report_path = work / "capability-preflight.json"
    format_spec_path = requirements_dir / "format-spec.json"
    source_clause_path = requirements_dir / "requirement-clauses.json"
    metadata_path = work / "semantic-metadata.json"
    canonical_profile_path = work / "thesis-profile.json"
    request_profile_path: Path | None = None
    section_plan_path = work / "section-plan.json"
    assembly_plan_path = work / "assembly-plan.json"
    assembly_report_path = work / "assembly-execution.json"
    source_role_map_path = work / "source-role-map.json"
    semantic_issue_ledger_path = work / "semantic-issue-ledger.json"
    semantic_issue_receipt_path = work / "semantic-issue-confirmation-receipt.json"
    manual_review_items_path = work / "manual-review-items.json"
    requirements_source = args.requirements.resolve()
    requirements_suffix = requirements_source.suffix.lower()
    if not requirements_source.is_file():
        p.error(f"requirements input does not exist or is not a file: {requirements_source}")
    if requirements_suffix not in {".doc", ".docx"}:
        p.error("requirements input must be a .doc or .docx Word file")
    if requirements_source.is_relative_to(requirements_dir):
        p.error(
            "requirements input cannot be inside the stage requirements directory because that "
            "directory is rebuilt for every fresh extraction"
        )
    if work.exists():
        try:
            existing_entries = sorted(item.name for item in work.iterdir())
        except OSError as exc:
            p.error(f"cannot inspect work directory: {work}: {exc}")
        if existing_entries and not args.allow_existing_work:
            p.error(
                "refusing to reuse a non-empty work directory; start a fresh run directory "
                "or pass --allow-existing-work for an explicit compatibility run: "
                + ", ".join(existing_entries[:8])
            )
    work.mkdir(parents=True, exist_ok=True)
    source_input = args.input.resolve()
    source_suffix = source_input.suffix.lower()
    if source_suffix not in {".tex", ".docx"}:
        p.error("input must be a .tex or .docx file")
    if args.tex_overlay and source_suffix != ".tex":
        p.error("--tex-overlay is valid only with a .tex input")
    if args.tex_overlay and not args.tex_overlay.is_file():
        p.error("--tex-overlay must be a readable YAML file")
    tex_overlay_record = file_record(args.tex_overlay) if args.tex_overlay else None
    expected_overlay = ({key: tex_overlay_record[key] for key in ("path", "sha256")}
                        if tex_overlay_record is not None else None)
    article_authority = None
    if tex_overlay_record is not None:
        from article_number_projection import school_authority
        try:
            template_for_edition = (args.style_template or
                                    (official_template_from_profile(args.template_profile)
                                     if args.template_profile else None))
            article_authority = school_authority(args.tex_overlay, requirements_source, template_for_edition)
        except (ValueError, OSError, KeyError) as exc:
            p.error(str(exc))
    output_path = args.output.resolve()
    if paths_alias((requirements_source, source_input, output_path)):
        p.error("requirements, source input, and output DOCX must be filesystem-distinct paths")
    if output_path.exists():
        p.error(f"refusing to overwrite an existing output DOCX: {output_path}")

    prior_manifest: dict[str, Any] | None = None
    if args.allow_existing_work and manifest_path.is_file():
        try:
            candidate = read_json(manifest_path)
        except (OSError, ValueError) as exc:
            p.error(f"cannot read existing pipeline manifest for a compatibility stage: {exc}")
        if not isinstance(candidate, dict):
            p.error("existing pipeline manifest is not a JSON object; start a fresh run directory")
        prior_manifest = candidate
        prior_status = candidate.get("status")
        allowed_reuse_statuses = {"completed"} if not args.llm_response else {"host_review_required"}
        if (args.llm_response and not args.prepare_semantic_review_only
            and prior_status == "semantic_review_request_ready"
            and candidate.get("semantic_request_only") is True
            and candidate.get("run_id") == args.run_id
            and args.allow_offline_review and args.output_policy == "review_draft"):
            from current_session import read_semantic_request
            try:
                request = read_semantic_request(work, {
                    "run_id": args.run_id, "code_sha256": current_code_fingerprint["sha256"],
                }, candidate)
                if request["checks"]:
                    from current_session_semantic_review import validate_current_session_semantic_review_response
                    if args.current_session_semantic_review_response is None:
                        raise ValueError("a bound semantic review response is required")
                    validate_current_session_semantic_review_response(
                        args.current_session_semantic_review_response, request,
                        code_fingerprint_sha256=current_code_fingerprint["sha256"],
                        output_policy=args.output_policy)
                elif args.current_session_semantic_review_response is not None:
                    raise ValueError("no semantic checks were requested")
                allowed_reuse_statuses.add(prior_status)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                p.error(f"semantic preflight continuation refused: {exc}")
        if prior_status not in allowed_reuse_statuses:
            p.error(
                "--allow-existing-work is limited to a completed supported-subset rebuild "
                "or the explicit host-review-to-execution transition; "
                f"existing manifest status is {prior_status!r}"
            )
        if args.compliance_mode == "full" and not args.llm_response:
            p.error(
                "--allow-existing-work cannot reuse a full-compliance work directory "
                "without a fresh bound --llm-response and host receipts"
            )
        if args.llm_response and args.analysis_mode != "llm_primary":
            p.error("a bound --llm-response continuation requires --analysis-mode llm_primary")
        prior_source = (candidate.get("inputs") or {}).get("source")
        current_source = file_record(source_input)
        if (
            not isinstance(prior_source, dict)
            or prior_source.get("path") != current_source.get("path")
            or prior_source.get("sha256") != current_source.get("sha256")
        ):
            p.error(
                "existing work directory is bound to a different source input; "
                "start a fresh run directory instead of mixing stages"
            )
        if (candidate.get("inputs") or {}).get("tex_overlay") != tex_overlay_record:
            p.error("existing work directory TeX overlay differs from the frozen conversion input")
        prior_code_fingerprint = candidate.get("code_fingerprint")
        if prior_code_fingerprint != current_code_fingerprint:
            p.error(
                "existing work directory was created by a different pipeline code/runtime "
                "fingerprint; start a fresh run directory instead of mixing stages"
            )
    elif args.allow_existing_work:
        p.error(
            "--allow-existing-work requires an existing pipeline-manifest.json; "
            "start a fresh work directory instead"
        )

    steps: list[dict[str, Any]] = []
    manifest: dict[str, Any] = {
        "schema_version": "1.1", "started_at": datetime.now(timezone.utc).isoformat(), "status": "running",
        "pipeline_level": "latex_end_to_end" if source_suffix == ".tex" else "docx_formatting_stage",
        "inputs": {
            "requirements": file_record(requirements_source),
            "requirements_kind": requirements_suffix.lstrip("."),
            "source": file_record(source_input),
            "source_kind": "latex" if source_suffix == ".tex" else "docx",
        },
        "output": str(args.output.resolve()), "work_dir": str(work), "steps": steps,
        "code_fingerprint": current_code_fingerprint,
        "semantic_request_code_fingerprint_sha256": semantic_request_code_fingerprint,
        "offline_parent_merge_lineage": (
            {
                "policy": "append_only_fixed_declaration_projection_v1",
                "parent_merge_receipt": offline_parent_identity["parent_merge_receipt"],
                "parent_run_id": offline_parent_identity["parent_run_id"],
                "parent_request_sha256": offline_parent_identity["parent_request_sha256"],
                "parent_request_envelope_sha256": offline_parent_identity[
                    "parent_request_envelope_sha256"
                ],
                "parent_request_file_sha256": offline_parent_identity[
                    "parent_request_file_sha256"
                ],
                "inherited_request_code_fingerprint_sha256": semantic_request_code_fingerprint,
                "current_pipeline_code_fingerprint_sha256": current_code_fingerprint["sha256"],
                "model_request_made": False,
                "submission_ready": False,
            }
            if offline_parent_identity else None
        ),
        "case_id": args.case_id,
        "output_policy": args.output_policy,
        "submission_ready": False,
        "obligation_scope_inventory": {
            "status": "not_supplied" if args.obligation_scope_inventory is None else "pending_binding_validation",
            "reason": "source_obligation_scope_inventory_missing" if args.obligation_scope_inventory is None else None,
            "submission_ready": False,
        },
        "requested_compliance_mode": args.compliance_mode,
        "execution_compliance_mode": execution_compliance_mode,
        "work_reuse_policy": (
            "explicit_allow_existing_work" if args.allow_existing_work
            else "new_directory_required"
        ),
        "preview_placeholders": bool(args.preview_placeholders),
        "preview_bypassed_requirement_blockers": [],
        "preview_bypassed_section_plan_findings": [],
        "preview_added_cover_fields": [],
    }
    if args.current_session_semantic_review_response:
        manifest["current_session_semantic_review_input"] = file_record(
            args.current_session_semantic_review_response
        )
    # Persist a parseable running marker before any external converter or
    # metadata extractor starts.  The outer wrapper can then close an
    # unexpected exception or KeyboardInterrupt as a truthful terminal state
    # instead of leaving an untracked invocation.
    if tex_overlay_record is not None:
        manifest["inputs"]["tex_overlay"] = tex_overlay_record
    if article_authority is not None:
        manifest["article_number_authority"] = article_authority
    write_json(manifest_path, manifest)

    effective_input = source_input
    if source_suffix == ".tex":
        converted_dir = work / "source-conversion"
        converted_dir.mkdir(parents=True, exist_ok=True)
        effective_input = converted_dir / "source.docx"
        conversion_path = converted_dir / "conversion-manifest.json"
        prior_intermediate = prior_manifest.get("intermediate_docx") if prior_manifest else None
        reusable_intermediate = (
            isinstance(prior_intermediate, dict)
            and Path(str(prior_intermediate.get("path") or "")).resolve() == effective_input.resolve()
            and effective_input.is_file()
        )
        if reusable_intermediate:
            current_intermediate = file_record(effective_input)
            reusable_intermediate = all(
                current_intermediate.get(key) == prior_intermediate.get(key)
                for key in ("path", "bytes", "sha256")
            )
        if args.allow_existing_work and effective_input.exists() and not reusable_intermediate:
            p.error(
                "existing intermediate DOCX is not provably bound to the current source; "
                "start a fresh run directory instead of overwriting it"
            )
        if reusable_intermediate:
            old_conversion = prior_manifest.get("conversion_manifest")
            if old_conversion is not None:
                if not conversion_path.is_file() or file_record(conversion_path) != old_conversion:
                    p.error("pinned LaTeX conversion manifest changed; do not reuse intermediate")
                manifest["conversion_manifest"] = old_conversion
            steps.append({
                "name": "latex_to_docx_reuse",
                "command": [],
                "returncode": 0,
                "reused": True,
                "artifact": file_record(effective_input),
            })
        else:
            convert_cmd = ["bash", str(ROOT / "convert.sh"), str(source_input), str(effective_input)]
            if args.tex_overlay:
                convert_cmd.extend(["--config", str(args.tex_overlay.resolve())])
            convert_cmd.extend(["--manifest", str(conversion_path)])
            convert_cmd.extend(args.pandoc_arg)
            result = run_step("latex_to_docx", convert_cmd, steps, env={**os.environ, "PYTHON": sys.executable})
            if result.returncode or not effective_input.exists():
                reason = "LaTeX to DOCX conversion failed"
                if article_authority is not None:
                    from article_number_projection import conversion_failure_reason
                    reason = conversion_failure_reason(result.stderr)
                manifest.update(status="failed", reason=reason)
                write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return result.returncode or 2
            if conversion_path.is_file():
                manifest["conversion_manifest"] = file_record(conversion_path)
        if tex_overlay_record is not None:
            # On fresh conversion AND reuse, require the recorded converter
            # input and the live file to match before exporting its metadata.
            try:
                consumed_overlay = read_json(conversion_path)["sources"]["input_config"]
                verified_overlay = (consumed_overlay == expected_overlay
                                    and file_record(conversion_path) == manifest.get("conversion_manifest")
                                    and file_record(args.tex_overlay) == tex_overlay_record)
            except (OSError, ValueError, KeyError, TypeError):
                verified_overlay = False
            if not verified_overlay:
                manifest.update(status="failed", reason="conversion did not consume the pinned TeX overlay")
                write_json(manifest_path, manifest)
                print(json.dumps(manifest, ensure_ascii=False))
                return 2
        if conversion_path.is_file():
            from article_number_projection import bound_sources
            try:
                bound_sources(read_json(conversion_path), authority=article_authority,
                              expected_docx=effective_input)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                manifest.update(status="failed", reason=f"bibliography projection unbound: {exc}")
                write_json(manifest_path, manifest)
                return 2
        manifest["intermediate_docx"] = file_record(effective_input)

    # Resolve thesis metadata before requirements extraction so the exact
    # confirmed profile is visible in the host-review request.  For TeX, the
    # extractor still runs to produce independent source evidence; an explicit
    # profile then replaces only the canonical profile artifact after its
    # schema, trust, and source-byte binding pass.
    canonical_profile: dict[str, Any] | None = None
    if source_suffix == ".tex":
        metadata_cmd = [
            sys.executable, str(ROOT / "scripts" / "extract_semantic_metadata.py"),
            str(source_input), str(metadata_path),
            "--thesis-profile-out", str(canonical_profile_path),
        ]
        if tex_overlay_record is not None:
            metadata_cmd.extend(["--tex-overlay", tex_overlay_record["path"],
                                 "--tex-overlay-sha256", tex_overlay_record["sha256"]])
        metadata_result = run_step("semantic_metadata", metadata_cmd, steps)
        if metadata_result.returncode or not metadata_path.exists() or not canonical_profile_path.exists():
            manifest.update(status="failed", reason="semantic metadata extraction failed")
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return metadata_result.returncode or 2
        semantic_metadata = read_json(metadata_path)
        extracted_profile = read_json(canonical_profile_path)
        extracted_errors = load_and_validate(extracted_profile, ROOT / "schema" / "thesis-profile.schema.json")
        extracted_source_sha = (
            extracted_profile.get("provenance", {}).get("source_sha256")
            if isinstance(extracted_profile, dict) else None
        )
        metadata_overlay = (semantic_metadata.get("tex_overlay_metadata") or {}).get("source")
        if (extracted_errors or extracted_source_sha != semantic_metadata.get("source_sha256")
                or extracted_source_sha != manifest["inputs"]["source"]["sha256"]
                or metadata_overlay != expected_overlay):
            manifest.update(
                status="failed",
                reason="canonical thesis profile validation failed",
                thesis_profile_errors=extracted_errors or ["canonical profile/source or overlay provenance mismatch"],
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 2
        canonical_profile = extracted_profile
        manifest["inputs"]["semantic_metadata"] = file_record(metadata_path)
        if args.thesis_profile:
            supplied_profile = read_json(args.thesis_profile)
            profile_errors = validate_explicit_thesis_profile(
                supplied_profile,
                source_record=manifest["inputs"]["source"],
                profile_path=args.thesis_profile,
            )
            if profile_errors:
                manifest.update(status="failed", reason="explicit thesis profile validation failed",
                                thesis_profile_errors=profile_errors)
                write_json(manifest_path, manifest)
                print(json.dumps(manifest, ensure_ascii=False))
                return 2
            canonical_profile = supplied_profile
            write_json(canonical_profile_path, canonical_profile)
            manifest["inputs"]["thesis_profile_source"] = file_record(args.thesis_profile)
        manifest["inputs"]["thesis_profile"] = file_record(canonical_profile_path)
    elif args.thesis_profile:
        supplied_profile = read_json(args.thesis_profile)
        profile_errors = validate_explicit_thesis_profile(
            supplied_profile,
            source_record=manifest["inputs"]["source"],
            profile_path=args.thesis_profile,
        )
        if profile_errors:
            manifest.update(status="failed", reason="explicit thesis profile validation failed",
                            thesis_profile_errors=profile_errors)
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 2
        canonical_profile = supplied_profile
        write_json(canonical_profile_path, canonical_profile)
        manifest["inputs"]["semantic_metadata"] = file_record(args.thesis_profile)
        manifest["inputs"]["thesis_profile_source"] = file_record(args.thesis_profile)
        manifest["inputs"]["thesis_profile"] = file_record(canonical_profile_path)

    request_profile_path = canonical_profile_path if canonical_profile is not None else None
    profile_migration_record: dict[str, Any] | None = None
    if args.profile_confirmation_migration:
        try:
            profile_migration_record = validate_profile_confirmation_migration(
                parent_receipt_path=args.offline_parent_merge_receipt,
                current_source_path=source_input,
                requirements_path=requirements_source,
                confirmed_profile_path=args.thesis_profile.resolve(),
                confirmation_record_path=args.profile_confirmation_migration.resolve(),
                expected_run_id=str(args.run_id or ""),
            )
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            manifest.update(
                status="failed",
                reason="profile confirmation migration validation failed",
                profile_confirmation_migration_error=str(exc),
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 2
        request_profile_path = Path(profile_migration_record["parent_profile"]["path"])
        profile_migration_record["parent_request_body_sha256"] = (
            offline_parent_identity["parent_request_sha256"] if offline_parent_identity else None
        )
        profile_migration_record["parent_request_envelope_sha256"] = (
            offline_parent_identity["parent_request_envelope_sha256"] if offline_parent_identity else None
        )
        profile_migration_record["parent_request_file_sha256"] = (
            offline_parent_identity["parent_request_file_sha256"] if offline_parent_identity else None
        )
        manifest["profile_confirmation_migration"] = profile_migration_record
        manifest["inputs"]["profile_confirmation_record"] = file_record(
            args.profile_confirmation_migration.resolve()
        )
        manifest["inputs"]["review_request_thesis_profile"] = profile_migration_record[
            "parent_profile"
        ]
        write_json(manifest_path, manifest)

    profile_official_template = official_template_from_profile(args.template_profile) if args.template_profile else None
    official_template_evidence = (
        args.style_template.resolve() if args.style_template else profile_official_template
    )
    # A neutral reference remains a generation/style-analysis baseline only;
    # it is never promoted to official-template evidence or authority.
    has_official_template = bool(official_template_evidence)
    official_template = (args.neutral_reference_docx.resolve() if args.neutral_reference_docx else
                         official_template_evidence or effective_input)
    manifest["inputs"].update({
        # Keep `input` for manifest consumers written against schema 1.0.
        "input": str(effective_input),
        "effective_docx": file_record(effective_input),
        "structure_source": file_record(effective_input),
        "requirements_source": file_record(requirements_source),
        "official_template_evidence": (
            file_record(official_template_evidence) if official_template_evidence else None
        ),
        "style_template": file_record(official_template),
        "official_template_source": ("style_template" if args.style_template else
                                     "template_profile" if profile_official_template else "not_supplied"),
        "formatting_baseline_source": ("neutral_reference_docx" if args.neutral_reference_docx else
                                       "official_template_evidence" if official_template_evidence else
                                       "target_input_fallback"),
        "baseline_is_official": bool(official_template_evidence),
        "baseline_authority": (
            "official_template_evidence" if official_template_evidence
            else "fallback_input_not_official"
        ),
    })
    if args.neutral_reference_docx:
        manifest["validation_mode"] = "neutral_reference"

    # A supplied school-requirements DOCX always starts a new extraction run.
    # The stage directory is an audit destination, never a format-spec cache.
    # requirements_engine removes only deterministic products and refuses to
    # rebuild over immutable Host Agent review artifacts.
    requirements_dir.mkdir(parents=True, exist_ok=True)
    manifest["requirements_extraction"] = {
        "policy": "fresh_required_docx_extraction",
        "input_normalization_policy": "fresh_per_invocation_no_cache",
        "cache_reused": False,
        "source_sha256": manifest["inputs"]["requirements"]["sha256"],
        "stage_directory": str(requirements_dir),
    }
    req_cmd = [sys.executable, str(ROOT / "scripts" / "requirements_engine.py"), str(requirements_source), "--out", str(requirements_dir),
               "--analysis-mode", args.analysis_mode, "--structure-docx", str(effective_input),
               "--host-review-chunk-size", str(args.host_review_chunk_size),
               "--code-fingerprint", semantic_request_code_fingerprint]
    if args.case_id:
        req_cmd += ["--case-id", args.case_id]
    if request_profile_path is not None:
        req_cmd += ["--thesis-profile", str(request_profile_path)]
    if official_template_evidence:
        req_cmd += ["--official-template-evidence-docx", str(official_template_evidence)]
    if args.external_standard_evidence:
        req_cmd += ["--external-standard-evidence", str(args.external_standard_evidence.resolve())]
    if args.compliance_mode == "full" or args.strict_release:
        req_cmd.append("--strict-provenance")
    if args.llm_response:
        req_cmd += ["--llm-response", str(args.llm_response)]
    if args.run_id:
        req_cmd += ["--run-id", args.run_id]
    if args.prepare_host_review:
        req_cmd.append("--prepare-host-review")
    result = run_step("requirements", req_cmd, steps)
    normalization_manifest_path = requirements_dir / "requirements-input-manifest.json"
    if normalization_manifest_path.is_file():
        manifest["requirements_input_normalization"] = read_json(normalization_manifest_path)
    if result.returncode:
        manifest.update(status="failed", reason="requirements analysis failed")
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return result.returncode

    if offline_parent_identity is not None:
        generated_request_path = requirements_dir / "llm-request.json"
        try:
            generated_request = read_json(generated_request_path)
            generated_request_identity = {
                "request_body_sha256": request_body_sha256(generated_request),
                "request_envelope_sha256": request_envelope_sha256(generated_request),
                "request_file_sha256": sha256_file(generated_request_path),
            }
            expected_request_identity = {
                "request_body_sha256": offline_parent_identity["parent_request_sha256"],
                "request_envelope_sha256": offline_parent_identity[
                    "parent_request_envelope_sha256"
                ],
                "request_file_sha256": offline_parent_identity[
                    "parent_request_file_sha256"
                ],
            }
        except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
            manifest.update(
                status="failed", reason="offline parent request reconstruction failed",
                offline_parent_request_error=str(exc),
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 10
        manifest["offline_parent_request_reconstruction"] = {
            "expected": expected_request_identity,
            "actual": generated_request_identity,
            "exact_match": generated_request_identity == expected_request_identity,
            "submission_ready": False,
        }
        if generated_request_identity != expected_request_identity:
            manifest.update(
                status="failed", reason="offline parent semantic request changed",
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 10
        write_json(manifest_path, manifest)

    extraction_manifest = read_json(requirements_dir / "extraction-manifest.json")
    normalization = extraction_manifest.get("requirements_input_normalization")
    normalization_errors = requirements_normalization_errors(
        normalization if isinstance(normalization, dict) else {},
        manifest["inputs"]["requirements"],
        requirements_suffix,
    )
    if (extraction_manifest.get("cache_reused") is not False or
            extraction_manifest.get("source_sha256") != manifest["inputs"]["requirements"]["sha256"] or
            normalization_errors):
        manifest.update(status="failed", reason="fresh requirements extraction provenance mismatch")
        manifest["requirements_normalization_errors"] = normalization_errors
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 10
    if args.llm_response and args.host_agent_audit and args.merge_receipt:
        try:
            manifest["host_review_receipts"] = validate_host_review_receipts(
                response_path=args.llm_response,
                audit_path=args.host_agent_audit,
                receipt_path=args.merge_receipt,
                extraction_manifest=extraction_manifest,
                work=work,
                output_policy=args.output_policy,
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            manifest.update(status="failed", reason="host-agent review receipt gate failed",
                            host_review_receipt_error=str(exc))
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 10
    if args.llm_response and args.offline_merge_receipt:
        try:
            manifest["offline_review_receipt"] = validate_offline_merge_receipt(
                response_path=args.llm_response,
                receipt_path=args.offline_merge_receipt,
                extraction_manifest=extraction_manifest,
                work=work,
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            manifest.update(status="failed", reason="offline merge receipt gate failed",
                            offline_merge_receipt_error=str(exc))
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 10
    if args.llm_response:
        # Do this before semantic issue binding, capability planning, section
        # compilation, or any document-generation stage.  The requirements
        # stage may have emitted a diagnostic ``format-spec.json`` from an
        # invalid response, but no invalid response may become a capability
        # input or a release candidate.
        try:
            manifest["semantic_contract_gate"] = validate_semantic_contract_gate(
                response_path=args.llm_response,
                request_path=requirements_dir / "llm-request.json",
                require_provenance=bool(
                    args.compliance_mode == "full"
                    or args.host_agent_audit
                    or args.merge_receipt
                    or args.strict_release
                ),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            manifest.update(
                status="failed",
                reason="semantic contract/provenance gate failed before capability preflight",
                semantic_contract_gate={
                    "status": "failed",
                    "response_path": str(args.llm_response.resolve()),
                    "request_path": str((requirements_dir / "llm-request.json").resolve()),
                    "error": str(exc),
                },
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 10
    manifest["requirements_input_normalization"] = normalization
    manifest["inputs"]["requirements_normalized"] = normalization["normalized"]
    manifest["requirements_extraction"].update({
        "run_id": extraction_manifest.get("run_id"),
        "completed_at": extraction_manifest.get("completed_at"),
        "clause_count": extraction_manifest.get("clause_count"),
        "manifest": str((requirements_dir / "extraction-manifest.json").resolve()),
        "evidence_context": str((requirements_dir / "evidence-context.json").resolve()),
        "semantic_review_provenance": extraction_manifest.get("semantic_review_provenance"),
        "normalized_source_sha256": extraction_manifest.get("normalized_source_sha256"),
        "input_normalization_manifest": extraction_manifest.get("requirements_input_manifest"),
        "sources": extraction_manifest.get("sources"),
        "template_evidence": extraction_manifest.get("template_evidence"),
        "template_reconciliation": extraction_manifest.get("template_reconciliation"),
        "runtime_context": extraction_manifest.get("runtime_context"),
    })
    # The top-level run identity is consumed by every downstream artifact
    # binder (capability preflight, source-unit scorecard, and apply gate).
    # Keep it as a projection of the freshly validated extraction manifest,
    # never from a model response or caller-supplied report.
    manifest["run_id"] = extraction_manifest.get("run_id")
    manifest["template_evidence"] = extraction_manifest.get("template_evidence")
    manifest["template_reconciliation"] = extraction_manifest.get("template_reconciliation")

    if args.prepare_host_review:
        review_manifest_path = requirements_dir / "host-agent-review-manifest.json"
        manifest.update(
            status="host_review_required",
            reason=(
                "host Agent must generate the contract-3.0 response with its current runtime model"
            ),
            host_agent_review_manifest=str(review_manifest_path),
            host_agent_review_request=str(requirements_dir / "llm-request.json"),
        )
        write_json(manifest_path, manifest)
        print(json.dumps({"status": manifest["status"], "manifest": str(manifest_path),
                          "host_agent_review_manifest": str(review_manifest_path)}, ensure_ascii=False))
        return 0

    spec = read_json(requirements_dir / "format-spec.json")
    clause_document = read_json(requirements_dir / "requirement-clauses.json")
    clauses = clause_document if isinstance(clause_document, list) else clause_document.get("clauses", [])
    if ensure_declared_cover(spec, clauses):
        manifest["cover_contract_fallback"] = {
            "reason": "explicit cover clauses existed but semantic contract omitted top-level cover",
            "placeholder": spec["cover"]["missing_value_placeholder"],
            "field_count": len(spec["cover"]["fields"]),
        }
    if args.preview_placeholders or args.output_policy == "review_draft":
        ensure_preview_cover_placeholders(spec, manifest)
        ensure_preview_page_number_selector(spec, manifest)
    if canonical_profile is not None:
        spec["thesis_profile"] = canonical_profile
        manifest["metadata_status"] = canonical_profile.get("metadata_status")
        manifest["metadata_pending_fields"] = canonical_profile.get("pending_fields", [])
    spec["compliance_mode"] = execution_compliance_mode
    write_json(requirements_dir / "format-spec.json", spec)
    questions = read_json(requirements_dir / "questions.json")
    template_conflict_release_gates: list[dict[str, Any]] = []
    if args.output_policy == "review_draft":
        template_evidence_path = requirements_dir / "template-evidence.json"
        try:
            template_evidence = (
                read_json(template_evidence_path) if template_evidence_path.is_file() else None
            )
            template_artifact_record = (
                file_record(template_evidence_path) if template_evidence_path.is_file() else None
            )
            official_template_record = (
                file_record(official_template_evidence)
                if official_template_evidence is not None else None
            )
            from requirements_engine import verified_external_standard_evidence
            external_record = verified_external_standard_evidence(args.external_standard_evidence)
            recorded_external = manifest["requirements_extraction"].get("sources", {}).get("external_current_standard")
            if external_record != recorded_external:
                raise ValueError("external standard evidence differs from current extraction binding")
            questions, template_conflict_release_gates = _template_conflict_release_gates(
                questions,
                clauses=clauses,
                evidence_doc=read_json(requirements_dir / "document-evidence.json"),
                template_evidence=template_evidence,
                official_template_record=official_template_record,
                template_evidence_artifact_record=template_artifact_record,
                external_standard_record=external_record,
            )
            edition_pending_questions = [
                item for item in questions
                if item.get("source_type") == "bibliography_standard_edition_confirmation"
            ]
            reconciliation_path = requirements_dir / "template-reconciliation.json"
            template_only_pending = _bind_template_only_edition_pending(
                spec, clauses, read_json(reconciliation_path) if reconciliation_path.is_file() else None,
                template_evidence, official_template_record, template_artifact_record, external_record,
            )
            if edition_pending_questions or template_only_pending:
                manifest["bibliography_standard_edition_pending"] = {
                    "status": "manual_confirmation_required",
                    "draft_release_allowed": False,
                    "questions": copy.deepcopy(edition_pending_questions),
                    "template_only_pending": template_only_pending,
                }
            manifest["template_conflict_binding"] = {
                "status": "bound" if template_conflict_release_gates else "not_applicable",
                "questions_as_release_gates": len(template_conflict_release_gates),
                "questions": [
                    gate["question_ids"][0] for gate in template_conflict_release_gates
                ],
                "template_evidence_artifact": template_artifact_record,
            }
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            manifest.update(
                status="failed",
                reason="template reconciliation question binding failed",
                template_conflict_binding_error=str(exc),
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 3
    semantic_issue_ledger: dict[str, Any] | None = None
    confirmed_semantic_issue_ids: set[str] = set()
    if args.semantic_issue_confirmations:
        try:
            confirmation_input = read_json(args.semantic_issue_confirmations)
            expected_case_id = args.case_id or extraction_manifest.get("case_id")
            semantic_issue_ledger = bind_confirmations(
                confirmation_input,
                spec,
                questions,
                clauses,
                expected_case_id=str(expected_case_id) if expected_case_id else None,
                expected_run_id=str(spec.get("run_id") or "") or None,
            )
            write_json(semantic_issue_ledger_path, semantic_issue_ledger)
            semantic_issue_receipt = build_confirmation_receipt(semantic_issue_ledger)
            write_json(semantic_issue_receipt_path, semantic_issue_receipt)
            confirmed_semantic_issue_ids = confirmed_clause_ids(semantic_issue_ledger)
            manifest["inputs"]["semantic_issue_confirmations"] = file_record(
                args.semantic_issue_confirmations.resolve()
            )
            manifest["semantic_issue_ledger"] = file_record(semantic_issue_ledger_path)
            manifest["semantic_issue_receipt"] = file_record(semantic_issue_receipt_path)
            manifest["semantic_issue_binding"] = semantic_issue_ledger["binding"]
            manifest["semantic_issue_confirmations"] = semantic_issue_ledger["confirmations"]
            manifest["confirmed_semantic_issue_ids"] = sorted(confirmed_semantic_issue_ids)
            manifest["semantic_issue_scope"] = semantic_issue_ledger["scope"]
            manifest["semantic_issue_disposition"] = semantic_issue_ledger["disposition"]
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            manifest.update(
                status="failed",
                reason="semantic issue confirmation binding failed",
                semantic_issue_confirmation_error=str(exc),
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 3

    # Capability preflight, assembly metadata input, and official-template
    # audit all consume this exact validated work artifact.  Raw semantic JSON
    # remains available solely as provenance for .tex extraction.
    runtime_inventory_path = work / "runtime-input-inventory.json"
    runtime_context = extraction_manifest.get("runtime_context")
    runtime_inventory = (
        runtime_context.get("runtime_inventory")
        if isinstance(runtime_context, dict)
        else None
    )
    if isinstance(runtime_inventory, dict):
        write_json(runtime_inventory_path, runtime_inventory)
        manifest["inputs"]["runtime_inventory"] = file_record(runtime_inventory_path)
    capability_cmd = [
        sys.executable, str(ROOT / "scripts" / "capability_planner.py"),
        str(requirements_dir / "format-spec.json"), "--out", str(capability_report_path),
        "--compliance-mode", execution_compliance_mode,
        "--clauses", str(requirements_dir / "requirement-clauses.json"),
    ]
    if args.capability_registry:
        capability_cmd += ["--registry", str(args.capability_registry.resolve())]
        manifest["inputs"]["capability_registry"] = file_record(args.capability_registry)
    source_inventory_path = args.source_inventory
    # A TeX source already produced a source-bound semantic metadata artifact
    # in this fresh run.  Use it as the default source inventory so registered
    # applicability facts (for example source_inventory.english_text) are
    # evaluated against the current source instead of becoming unknown merely
    # because the caller omitted a redundant CLI flag.  Explicit inventory
    # input remains authoritative when supplied.
    if source_inventory_path is None and metadata_path.is_file():
        source_inventory_path = metadata_path
    if source_inventory_path:
        capability_cmd += ["--source-inventory", str(source_inventory_path.resolve())]
        manifest["inputs"]["source_inventory"] = file_record(source_inventory_path)
    if args.template_profile and not args.neutral_reference_docx:
        capability_cmd += ["--template-profile", str(args.template_profile.resolve())]
    if args.template_fixed_values:
        capability_cmd += [
            "--template-fixed-values", str(args.template_fixed_values.resolve()),
            "--template-school", args.template_school,
        ]
        manifest["inputs"]["template_fixed_values"] = file_record(args.template_fixed_values.resolve())
        manifest["inputs"]["template_school"] = args.template_school
    if canonical_profile is not None:
        capability_cmd += ["--metadata", str(canonical_profile_path)]
    if isinstance(runtime_inventory, dict):
        capability_cmd += ["--runtime-inventory", str(runtime_inventory_path)]
    if semantic_issue_ledger is not None:
        capability_cmd += ["--semantic-issue-ledger", str(semantic_issue_ledger_path)]
    capability_result = run_step("capability_preflight", capability_cmd, steps)
    capability_report = read_json(capability_report_path) if capability_report_path.exists() else None
    manifest["capability_preflight"] = str(capability_report_path)
    if capability_report:
        manifest["capability_preflight_record"] = file_record(capability_report_path)
        manifest["format_spec_record"] = file_record(format_spec_path)
        manifest["source_clause_record"] = file_record(source_clause_path)
        manifest["capability_preflight_status"] = capability_report.get("status")
        manifest["capability_preflight_provenance"] = capability_report.get("provenance")
        capability_summary = capability_report.get("summary", {})
        record_capability_summary(manifest, capability_summary)
    if not capability_report or capability_result.returncode not in {0, 3}:
        manifest.update(status="failed", reason="capability preflight failed")
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return capability_result.returncode or 2
    manual_review_ledger: dict[str, Any] | None = None
    if args.output_policy == "review_draft":
        semantic_provenance = spec.get("semantic_review_provenance")
        if not isinstance(semantic_provenance, dict):
            semantic_provenance = {}
        clause_file_record = file_record(requirements_dir / "requirement-clauses.json")
        evidence_doc = read_json(requirements_dir / "document-evidence.json")
        evidence_context_path = requirements_dir / "evidence-context.json"
        evidence_file_record = file_record(evidence_context_path) if evidence_context_path.is_file() else {}
        manual_review_release_gates: list[dict[str, Any]] = []
        manual_review_release_gates.extend(template_conflict_release_gates)
        if canonical_profile is None:
            official_record = manifest["inputs"].get("official_template_evidence")
            profile_scope = {
                "status": "unresolved",
                "target_template_sha256": (
                    official_record.get("sha256") if isinstance(official_record, dict) else None
                ),
                "actual_thesis_degree_level": None,
                "reason": (
                    "The current source has no thesis-bound metadata profile. A selected doctoral "
                    "template defines a target layout, but its title does not establish the source "
                    "thesis degree level or degree category."
                ),
                "conditional_scope_policy": (
                    "Retain conditional 2025 requirements as unresolved until a profile bound to "
                    "the real thesis source or explicit user-confirmed metadata is supplied."
                ),
            }
            manifest["test_profile_scope"] = profile_scope
            manual_review_release_gates.append({
                "source_code": "thesis_profile_unresolved_for_synthetic_body_test",
                "category": "input_prerequisite",
                "source_text": "当前来源没有论文来源绑定的学位层级和学位类别 profile。",
                "reason": profile_scope["reason"],
                "action": (
                    "评审前，为论文源文件提供绑定或经用户确认的 thesis profile；"
                    "系统不会从所选模板名称推断论文身份或学位层级。"
                ),
                "placeholder_text": "【待人工处理：论文 Profile 未确认】",
                "original_blocking": True,
            })
        manual_review_release_gates.extend(
            _reported_conflict_release_gates(
                spec.get("semantic_conflicts"), clauses=clauses, evidence_doc=evidence_doc,
            )
        )
        if not has_official_template:
            baseline_kind = (
                "中性参考文档"
                if args.neutral_reference_docx
                else "当前输入文档"
            )
            manual_review_release_gates.append({
                "source_code": "official_template_missing",
                "category": "input_prerequisite",
                "source_text": "官方版式模板未提供",
                "reason": (
                    f"当前仅有{baseline_kind}作为生成基线，不能证明学校官方版式要求。"
                ),
                "action": "提供并绑定本校官方 DOCX 模板后，以 submission 模式重新开始一轮新运行。",
                "placeholder_text": "【待提供：官方版式模板】",
            })
        host_review_receipts = manifest.get("host_review_receipts")
        semantic_ledger_receipt = (
            host_review_receipts.get("semantic_review_ledger")
            if isinstance(host_review_receipts, dict) else None
        )
        semantic_review_ledger_sha256 = (
            semantic_ledger_receipt.get("sha256")
            if isinstance(semantic_ledger_receipt, dict) else None
        )
        independent_reviews = (
            host_review_receipts.get("independent_obligation_reviews", [])
            if isinstance(host_review_receipts, dict) else []
        )
        for independent_review in independent_reviews:
            for dispute in independent_review.get("coverage_disputes", []):
                cid = dispute["check_id"]
                source_clause = next(item for item in clauses if item.get("id") == cid)
                manual_review_release_gates.append({
                    "source_code": "coverage_dispute:" + cid,
                    "category": "semantic_content_review",
                    "clause_ids": [cid], "evidence_ids": source_clause.get("evidence_ids", []),
                    "source_text": source_clause.get("source_span", {}).get("text", source_clause["text"]),
                    "reason": dispute["rationale"],
                    "action": "来源义务范围尚未完整确认，当前总分未评分。逐项核对来源义务和主审记录；未确认前不可提交。",
                    "producer_records": [{"producer": "independent_coverage_dispute", "record": {
                        "review": copy.deepcopy(independent_review), "original_result": copy.deepcopy(dispute),
                        "execution_authorized": False,
                    }}],
                })
        manual_review_release_gates.extend(
            _inventory_dispute_release_gates(independent_reviews, clauses=clauses)
        )
        manual_review_release_gates.extend(
            _classification_dispute_release_gates(independent_reviews, clauses=clauses)
        )
        manual_review_release_gates.extend(
            _source_content_verification_release_gates(
                independent_reviews, clauses=clauses, evidence_doc=evidence_doc,
                expected_run_id=str(extraction_manifest.get("run_id") or ""),
            )
        )
        already_verified_clause_ids = {
            str(clause_id)
            for gate in manual_review_release_gates
            if gate.get("work_type") == "existing_content_verification"
            for clause_id in gate.get("clause_ids", [])
            if isinstance(clause_id, str)
        }
        manual_review_release_gates.extend(
            _code_owned_source_content_verification_release_gates(
                clauses,
                evidence_doc=evidence_doc,
                expected_run_id=str(extraction_manifest.get("run_id") or ""),
                covered_clause_ids=already_verified_clause_ids,
            )
        )
        manual_review_release_gates.extend(
            _source_content_pending_release_gates(
                independent_reviews, clauses=clauses, evidence_doc=evidence_doc,
                expected_run_id=str(extraction_manifest.get("run_id") or ""),
            )
        )
        manual_review_release_gates.extend(
            _scope_unresolved_release_gates(
                independent_reviews, clauses=clauses, evidence_doc=evidence_doc,
            )
        )
        manifest["manual_review_release_gates"] = [
            gate["source_code"] for gate in manual_review_release_gates
        ]
        manual_review_ledger = build_manual_review_ledger(
            capability_report,
            questions,
            release_gates=manual_review_release_gates,
            clauses=clauses,
            evidence_doc=evidence_doc,
            binding={
                "case_id": args.case_id or "standalone",
                "run_id": spec.get("run_id"),
                "source_sha256": semantic_provenance.get(
                    "source_sha256", manifest["inputs"]["source"].get("sha256")
                ),
                "clause_sha256": semantic_provenance.get(
                    "clause_sha256", clause_file_record.get("sha256")
                ),
                "evidence_sha256": semantic_provenance.get(
                    "evidence_sha256", evidence_file_record.get("sha256")
                ),
                "request_sha256": semantic_provenance.get("request_sha256"),
                "requirements_sha256": manifest["inputs"]["requirements"].get("sha256"),
                "input_source_sha256": manifest["inputs"]["source"].get("sha256"),
                "format_spec_sha256": file_record(requirements_dir / "format-spec.json").get("sha256"),
                "official_template_sha256": (
                    file_record(official_template_evidence).get("sha256")
                    if official_template_evidence else None
                ),
                "official_template_source": manifest["inputs"].get("official_template_source"),
            },
            semantic_review_ledger_sha256=semantic_review_ledger_sha256,
        )
        # The ledger is a run product, but validate it against the checked-in
        # schema before exposing it to the DOCX stage.  A malformed sidecar
        # must fail here rather than silently producing an unbound red draft.
        manual_review_schema_errors = load_and_validate(
            manual_review_ledger, ROOT / "schema" / "manual-review-ledger.schema.json",
        )
        if manual_review_schema_errors:
            manifest.update(
                status="failed",
                reason="manual review ledger schema validation failed",
                manual_review_ledger_errors=manual_review_schema_errors,
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 13
        write_manual_review_ledger(manual_review_items_path, manual_review_ledger)
        manifest["manual_review_items"] = str(manual_review_items_path)
        manifest["manual_review_summary"] = manual_review_ledger.get("summary", {})
        manifest["manual_review_crosswalk_sha256"] = sha256_json(
            manual_review_ledger.get("obligation_crosswalk")
        )
    satisfied_clause_ids = {
        str(item.get("clause_id")) for item in (capability_report or {}).get("clauses", [])
        if item.get("category") == "supported"
        and (item.get("metadata_fields") or item.get("template_fixed_fields"))
    }
    blockers = requirement_blockers(
        spec,
        questions,
        execution_compliance_mode,
        satisfied_clause_ids,
        confirmed_semantic_issue_ids,
        review_draft_manual_ledger=(
            manual_review_ledger if args.output_policy == "review_draft" else None
        ),
        allow_source_bound_review_draft_conflicts=(args.output_policy == "review_draft"),
    )
    if args.preview_placeholders or args.output_policy == "review_draft":
        if args.output_policy == "review_draft":
            source_bound_bypasses = _source_bound_review_draft_preview_bypasses(
                spec, questions, blockers, manual_review_ledger,
                satisfied_clause_ids, confirmed_semantic_issue_ids,
            )
            preview_blockers = sorted(
                set(blockers) & PREVIEW_PLACEHOLDER_BLOCKERS & source_bound_bypasses
            )
        else:
            preview_blockers = sorted(set(blockers) & PREVIEW_PLACEHOLDER_BLOCKERS)
        if args.output_policy == "review_draft":
            blockers = [item for item in blockers if item not in preview_blockers]
        else:
            blockers = [item for item in blockers if item not in PREVIEW_PLACEHOLDER_BLOCKERS]
        manifest["preview_bypassed_requirement_blockers"] = preview_blockers
    if blockers:
        manifest.update(status="blocked", reason="requirements need clarification",
                        blocking_reasons=blockers,
                        questions_file=str(requirements_dir / "questions.json"))
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 3
    if capability_gate_blocked(capability_report, execution_compliance_mode):
        manifest.update(status="blocked", reason="backend capability preflight blocked execution",
                        capability_findings=capability_report.get("findings", []))
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 8

    try:
        section_plan, assembly_result = compile_preflight_plans(
            spec, effective_input, None if args.neutral_reference_docx else args.template_profile,
            section_plan_path, assembly_plan_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        manifest.update(status="failed", reason="structural preflight compilation failed",
                        structural_preflight_error=str(exc))
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 9
    manifest["section_plan"] = str(section_plan_path)
    manifest["section_plan_valid"] = section_plan.get("valid")
    if not section_plan.get("valid"):
        manifest.update(status="blocked", reason="section plan preflight blocked execution",
                        section_plan_findings=section_plan.get("findings", []))
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 9
    if assembly_result is not None:
        manifest["assembly_plan"] = str(assembly_plan_path)
        manifest["assembly_plan_status"] = assembly_result.get("status")
        if assembly_result.get("status") != "compiled":
            manifest.update(status="blocked", reason="region graph preflight blocked execution",
                            assembly_plan_findings=assembly_result.get("findings", []))
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 10

    application_input = effective_input
    if assembly_result is not None:
        assembly_plan = assembly_result["assembly_plan"]
        required_replace_roles = sorted({
            str(operation["content_role"])
            for operation in assembly_plan.get("operations", [])
            if operation.get("action") == "replace_content" and operation.get("content_role")
        })
        optional_source_roles = sorted({
            str(operation["content_role"])
            for operation in assembly_plan.get("operations", [])
            if operation.get("action") == "conditionally_assemble"
            and str(operation.get("condition", "")).startswith("source_role.")
            and operation.get("content_role")
        })
        # Even a single dynamic role needs a source boundary when the official
        # template replaces a whole body region.  Without the map, the
        # executor imports the entire converted source DOCX, including its
        # source cover/abstract/TOC, into the official template.  Multiple
        # roles and conditional roles already required this path; a single
        # required role must use it as well.
        requires_source_role_map = bool(required_replace_roles) or bool(optional_source_roles)
        if requires_source_role_map:
            source_role_cmd = [
                sys.executable, str(ROOT / "scripts" / "source_role_extractor.py"),
                str(effective_input), "--out", str(source_role_map_path),
                "--template-profile", str(args.template_profile.resolve()),
            ]
            for role in required_replace_roles:
                source_role_cmd += ["--required-role", role]
            if len(required_replace_roles) == 1 and not optional_source_roles:
                source_role_cmd += ["--whole-document-role", required_replace_roles[0]]
            source_role_result = run_step("source_role_extraction", source_role_cmd, steps)
            source_role_map = read_json(source_role_map_path) if source_role_map_path.exists() else None
            manifest["source_role_map"] = str(source_role_map_path)
            manifest["source_role_map_status"] = source_role_map.get("status") if source_role_map else None
            if (source_role_result.returncode or not source_role_map
                    or source_role_map.get("status") != "extracted"):
                manifest.update(status="blocked", reason="source role extraction blocked assembly",
                                source_role_findings=(source_role_map or {}).get("findings", []))
                write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 11
        application_input = work / "assembled-source.docx"
        assembly_cmd = [
            sys.executable, str(ROOT / "scripts" / "assembly_executor.py"),
            str(assembly_plan_path), str(official_template), str(effective_input), str(application_input),
            "--report", str(assembly_report_path),
        ]
        if requires_source_role_map:
            assembly_cmd += ["--source-role-map", str(source_role_map_path)]
        assembly_cmd += ["--source-section-policy", assembly_plan.get("source_section_policy", "reject")]
        if canonical_profile is not None:
            assembly_cmd += ["--metadata", str(canonical_profile_path)]
        assembly_execution = run_step("assembly_execution", assembly_cmd, steps)
        assembly_report = read_json(assembly_report_path) if assembly_report_path.exists() else None
        manifest["assembly_execution"] = str(assembly_report_path)
        manifest["assembly_execution_status"] = assembly_report.get("status") if assembly_report else None
        if assembly_execution.returncode or not assembly_report or assembly_report.get("status") != "assembled":
            manifest.update(status="blocked", reason="assembly plan execution blocked",
                            assembly_execution_findings=(assembly_report or {}).get("findings", []))
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 11

    style_cmd = [sys.executable, str(ROOT / "scripts" / "analyze_template_styles.py"),
                 str(official_template), "--out", str(style_map)]
    result = run_step("style_analysis", style_cmd, steps)
    if result.returncode:
        manifest.update(status="failed", reason="style analysis failed")
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return result.returncode

    style_result = read_json(style_map)
    if args.output_policy == "review_draft" and style_result.get("status") == "needs_clarification":
        style_gate = {
            "source_type": "release_gate",
            "source_code": "style_mapping_needs_clarification",
            "source_codes": ["style_mapping_needs_clarification"],
            "category": "runtime_manual_unverifiable",
            "clause_ids": [],
            "requirement_ids": [],
            "question_ids": [],
            "evidence_ids": [],
            "source_text": "官方模板样式映射仍需人工确认",
            "reason": "样式分析返回 needs_clarification，自动选择会把不确定的版式关系写入草稿。",
            "action": "人工确认样式映射后，以 submission 模式重新开始一轮新运行。",
            "placeholder_text": "【待人工确认：官方模板样式映射】",
            "original_blocking": True,
            "release_gate": True,
        }
        manual_review_ledger = add_manual_review_items(manual_review_ledger, [style_gate])
        manual_review_schema_errors = load_and_validate(
            manual_review_ledger, ROOT / "schema" / "manual-review-ledger.schema.json",
        )
        if manual_review_schema_errors:
            manifest.update(
                status="failed",
                reason="manual review ledger schema validation failed after style analysis",
                manual_review_ledger_errors=manual_review_schema_errors,
            )
            write_json(manifest_path, manifest)
            print(json.dumps(manifest, ensure_ascii=False))
            return 13
        write_manual_review_ledger(manual_review_items_path, manual_review_ledger)
        manifest["manual_review_summary"] = manual_review_ledger.get("summary", {})
        manifest["manual_review_crosswalk_sha256"] = sha256_json(
            manual_review_ledger.get("obligation_crosswalk")
        )
    if (
        style_result.get("status") == "needs_clarification"
        and not args.allow_unresolved
        and args.output_policy != "review_draft"
    ):
        manifest.update(status="blocked", reason="style mapping needs clarification", questions_file=str(style_map))
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 4

    if args.output_policy == "review_draft":
        current_ledger = read_json(manual_review_items_path)
        manifest["manual_review_binding"] = copy.deepcopy(current_ledger.get("binding"))
        manifest["manual_review_ledger_input_sha256"] = file_record(
            manual_review_items_path
        ).get("sha256")
        write_json(manifest_path, manifest)

    manifest["application_input"] = str(application_input.resolve())
    # Bind the exact preflight/spec/source artifacts before invoking the
    # lower-level formatter. The apply CLI repeats these checks so direct
    # invocation cannot bypass the pipeline's capability and scoring gates.
    manifest["capability_preflight_record"] = file_record(capability_report_path)
    manifest["format_spec_record"] = file_record(requirements_dir / "format-spec.json")
    manifest["source_clause_record"] = file_record(requirements_dir / "requirement-clauses.json")
    write_json(manifest_path, manifest)
    apply_cmd = [sys.executable, str(ROOT / "scripts" / "apply_format_spec.py"), str(application_input),
                 str(requirements_dir / "format-spec.json"), str(args.output), "--out-dir", str(apply_dir),
                 "--style-map", str(style_map), "--compliance-mode", execution_compliance_mode,
                 "--source-clauses", str(requirements_dir / "requirement-clauses.json"),
                 "--source-evidence", str(requirements_dir / "document-evidence.json"),
                 "--source-evidence-context", str(requirements_dir / "evidence-context.json"),
                 "--source-extraction-manifest", str(requirements_dir / "extraction-manifest.json"),
                 "--output-policy", args.output_policy,
                 "--capability-report", str(capability_report_path),
                 "--pipeline-manifest", str(manifest_path)]
    apply_cmd += ["--case-id", args.case_id or "standalone"]
    if args.current_session_semantic_review_response:
        apply_cmd += [
            "--current-session-semantic-review-response",
            str(args.current_session_semantic_review_response.resolve()),
        ]
    if not args.neutral_reference_docx:
        apply_cmd.append("--require-coverage")
    if args.neutral_reference_docx:
        apply_cmd.append("--neutral-reference")
    if has_official_template:
        apply_cmd += ["--official-template", str(official_template)]
    if args.render_report:
        apply_cmd += ["--render-report", str(args.render_report)]
    if args.preview_placeholders or args.output_policy == "review_draft":
        apply_cmd.append("--preview-placeholders")
    if args.output_policy == "review_draft":
        apply_cmd += [
            "--manual-review-items", str(manual_review_items_path),
        ]
    if args.semantic_review_runtime:
        apply_cmd += [
            "--semantic-review-runtime", args.semantic_review_runtime,
            "--semantic-review-model", args.semantic_review_model,
        ]
    if args.semantic_review_reasoning_effort is not None:
        apply_cmd += ["--semantic-review-reasoning-effort", args.semantic_review_reasoning_effort]
    if args.template_profile and not args.neutral_reference_docx:
        # apply_format_spec retains its legacy interface; the profile gate is
        # run independently below so generation cannot self-certify it.
        manifest["inputs"]["template_profile"] = str(args.template_profile.resolve())
    if semantic_issue_ledger is not None:
        apply_cmd += ["--semantic-issue-ledger", str(semantic_issue_ledger_path)]
    if args.require_submission_ready:
        apply_cmd.append("--require-submission-ready")
    try:
        bind_scope_inventory_for_apply(
            args.obligation_scope_inventory,
            manifest=manifest,
            apply_cmd=apply_cmd,
            expected_binding=(
                manual_review_ledger.get("binding", {})
                if isinstance(manual_review_ledger, dict) else {}
            ),
        )
    except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
        manifest.update(
            status="failed",
            reason="source obligation scope inventory binding failed",
            obligation_scope_inventory_error=str(exc),
        )
        write_json(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False))
        return 14
    write_json(manifest_path, manifest)
    if args.prepare_semantic_review_only:
        manifest["semantic_request_only"] = True
        stage_docx = apply_dir / "private-semantic-stage.docx"
        apply_cmd[4] = str(stage_docx)
        apply_cmd.append("--prepare-semantic-review-only")
        write_json(manifest_path, manifest)
        try:
            result = run_step("prepare_exact_semantic_request", apply_cmd, steps)
        finally:
            if stage_docx.is_file():
                stage_docx.unlink()
        request_path = apply_dir / "semantic-review-request-only.json"
        ready = result.returncode == 0 and request_path.is_file() and not args.output.exists()
        manifest.update(status="semantic_review_request_ready" if ready else "failed",
                        semantic_request_record=file_record(request_path) if ready else None,
                        submission_ready=False, review_draft_ready=False)
        write_json(manifest_path, manifest)
        print(json.dumps(manifest, ensure_ascii=False))
        return 0 if ready else 14
    result = run_step("apply_and_validate", apply_cmd, steps)
    report = read_json(apply_dir / "validation-report.json") if (apply_dir / "validation-report.json").exists() else None
    applied_section_plan_path = apply_dir / "section-plan-applied.json"
    section_execution_path = apply_dir / "section-execution.json"
    section_plan_audit_path = apply_dir / "section-plan-audit.json"
    manifest["section_execution"] = {
        "plan": str(applied_section_plan_path),
        "execution": str(section_execution_path),
        "audit": str(section_plan_audit_path),
    }
    if steps and steps[-1].get("name") == "apply_and_validate":
        steps[-1]["artifacts"] = dict(manifest["section_execution"])
        if args.current_session_semantic_review_response:
            response_path = args.current_session_semantic_review_response.resolve()
            review_path = apply_dir / "current-session-semantic-content-review.json"
            receipt_path = apply_dir / "current-session-semantic-review-receipt.json"
            manifest["current_session_semantic_review"] = {
                "status": "completed" if receipt_path.is_file() else "receipt_missing",
                "response_file": file_record(response_path),
                "review_file": file_record(review_path) if review_path.is_file() else None,
                "receipt_file": file_record(receipt_path) if receipt_path.is_file() else None,
                "provider_model_verified": False,
                "native_invocation": False,
                "external_model_request_made_by_pipeline": False,
                "submission_ready": False,
            }
            steps[-1]["artifacts"]["current_session_semantic_content_review"] = str(review_path)
            if receipt_path.is_file():
                steps[-1]["artifacts"]["current_session_semantic_review_receipt"] = str(receipt_path)
    application_failed = bool(result.returncode or not report)
    if report:
        if args.output_policy == "review_draft":
            manifest["draft_scorecard"] = str(apply_dir / "draft-scorecard.json")
            manifest["draft_scorecard_audit"] = str(apply_dir / "draft-scorecard-audit.json")
            scorecard = report.get("draft_scorecard") or {}
            obligation_assessment = scorecard.get("obligation_assessment") or {}
            manifest["draft_scoring_summary"] = {
                key: scorecard.get(key)
                for key in (
                    "policy", "scoring_contract_version", "score", "score_status", "score_reason",
                    "earned_weight", "total_weight", "observed_checks_verified_percent",
                    "item_count", "diagnostic_item_count", "evaluation_unit_count",
                    "typed_source_unit_count", "legacy_unknown_unit_count",
                    "unique_source_obligation_count", "status_counts", "verified_count",
                    "failed_count", "unverified_count", "pending_count",
                )
            }
            manifest["draft_scoring_summary"]["obligation_assessment"] = {
                key: obligation_assessment.get(key)
                for key in (
                    "status", "inventory_complete", "scope_count", "typed_source_unit_count",
                    "scoped_source_unit_count", "unscoped_typed_source_unit_count",
                    "assessment_coverage", "satisfaction_ratio",
                    "importance_assessment_complete", "blockers",
                )
            }
            application_failed = application_failed or report.get("review_draft_ready") is not True
        else:
            application_failed = application_failed or report.get("valid") is not True
            application_failed = application_failed or (
                execution_compliance_mode == "full" and report.get("format_ready") is not True
            )
    if application_failed:
        manifest.update(status="failed", reason="application or validation failed",
                        validation_report=str(apply_dir / "validation-report.json"),
                        diagnostic_draft_generated=(
                            bool(report.get("diagnostic_draft_generated"))
                            if args.output_policy == "review_draft" and report else False
                        ),
                        review_draft_ready=False)
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return result.returncode or 5

    comparison_path = apply_dir / "format-comparison.json"
    comparison_markdown = apply_dir / "FORMAT-COMPARISON.md"
    if args.output_policy == "review_draft":
        # A red-marked draft is deliberately not a submission artifact.  Do
        # not let its review page, placeholders, or unresolved semantic
        # content masquerade as an official-template comparison.  Emit an
        # explicit deferred receipt so downstream tooling can distinguish
        # “not run by policy” from a missing or failed comparison.
        comparison = {
            "schema_version": "1.0",
            "status": "review_draft_pending",
            "blocking": False,
            "output_policy": "review_draft",
            "reason": "strict official format comparison is deferred until manual review is complete",
            "manual_review_items": str(manual_review_items_path),
            "inputs": {
                "generated_docx": file_record(args.output),
                "format_spec": file_record(requirements_dir / "format-spec.json"),
                "official_template": file_record(official_template) if has_official_template else None,
            },
            "summary": {"manual_review_required": True},
        }
        write_json(comparison_path, comparison)
        atomic_write_text(
            comparison_markdown,
            "# FORMAT-COMPARISON\n\n"
            "Status: `review_draft_pending`\n\n"
            "Strict official-template comparison is deferred until the red manual-review "
            "markers are resolved. This file is not release evidence.\n",
        )
        steps.append({
            "name": "post_generation_format_comparison",
            "command": [],
            "returncode": 0,
            "status": "review_draft_pending",
            "blocking": False,
        })
        comparison_result = None
    else:
        comparison_cmd = [
            sys.executable, str(ROOT / "scripts" / "post_generation_format_audit.py"), str(args.output),
            "--official-template", str(official_template),
            "--format-spec", str(requirements_dir / "format-spec.json"),
            "--official-style-map", str(style_map),
            "--generated-style-map", str(apply_dir / "style-map.json"),
            "--out", str(comparison_path), "--markdown", str(comparison_markdown), "--strict",
        ]
        if not has_official_template:
            comparison_cmd.append("--requirements-only")
        comparison_result = run_step("post_generation_format_comparison", comparison_cmd, steps)
        comparison = read_json(comparison_path) if comparison_path.exists() else None
        if comparison_result.returncode or not comparison or comparison.get("status") != "passed":
            manifest.update(status="failed", reason="post-generation official format comparison failed",
                            format_comparison=str(comparison_path),
                            format_comparison_markdown=str(comparison_markdown))
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 7

    official_template_structure_valid: bool | None = None
    official_template_submission_ready: bool | None = None
    official_template_audit_status: str | None = None
    if args.template_profile and not args.neutral_reference_docx and args.output_policy == "review_draft":
        template_audit_path = apply_dir / "template-audit.json"
        official_template_structure_valid = None
        official_template_submission_ready = False
        official_template_audit_status = "review_draft_pending"
        write_json(template_audit_path, {
            "schema_version": "1.0",
            "status": "review_draft_pending",
            "submission_ready": False,
            "template_validation": {
                "official_template_structure_valid": None,
                "deferred": True,
            },
            "reason": "official-template submission audit is deferred until manual review is complete",
            "manual_review_items": str(manual_review_items_path),
        })
        steps.append({
            "name": "official_template_audit",
            "command": [],
            "returncode": 0,
            "status": "review_draft_pending",
            "blocking": False,
        })
    elif args.template_profile and not args.neutral_reference_docx:
        template_audit_path = apply_dir / "template-audit.json"
        audit_cmd = [sys.executable, str(ROOT / "scripts" / "submission_audit.py"), str(args.output),
                     "--format-spec", str(requirements_dir / "format-spec.json"),
                     "--source-docx", str(application_input),
                     "--template-profile", str(args.template_profile), "--out", str(template_audit_path)]
        if args.render_report:
            audit_cmd += ["--render-report", str(args.render_report)]
        if canonical_profile is not None:
            audit_cmd += ["--thesis-profile", str(canonical_profile_path)]
        template_result = run_step("official_template_audit", audit_cmd, steps)
        official_audit = read_json(template_audit_path) if template_audit_path.exists() else None
        template_validation = (official_audit or {}).get("template_validation")
        if not isinstance(template_validation, dict):
            template_validation = {}
        official_template_structure_valid = template_validation.get("official_template_structure_valid")
        official_template_submission_ready = (
            bool(official_audit.get("submission_ready")) if official_audit else None
        )
        official_template_audit_status = official_audit.get("status") if official_audit else None
        if steps and steps[-1].get("name") == "official_template_audit":
            steps[-1]["official_template_structure_valid"] = official_template_structure_valid
            steps[-1]["submission_ready"] = official_template_submission_ready
            steps[-1]["outcome"] = (
                "submission_ready"
                if official_template_submission_ready
                else "submission_gate_pending"
            )
        if official_audit is None or official_template_structure_valid is not True:
            manifest.update(status="failed", reason="official template structure audit failed",
                            template_audit=str(template_audit_path),
                            official_template_structure_valid=official_template_structure_valid,
                            official_template_submission_ready=False,
                            submission_ready=False)
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 6
        # submission_audit.py intentionally exits 2 when the serialized artifact
        # is structurally valid but lacks a complete thesis profile or trusted
        # Word/PDF render evidence.  That is a submission gate, not an official
        # template-structure failure.  Only unexpected audit exit codes are
        # treated as execution failures here; --require-submission-ready is
        # enforced earlier by apply_and_validate.
        if template_result.returncode not in {0, 2}:
            manifest.update(status="failed", reason="official template audit execution failed",
                            template_audit=str(template_audit_path),
                            official_template_structure_valid=True,
                            official_template_submission_ready=official_template_submission_ready,
                            submission_ready=False)
            write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 6

    final_submission_ready = bool(report.get("submission_ready"))
    if args.output_policy == "review_draft":
        final_submission_ready = False
    if confirmed_semantic_issue_ids:
        final_submission_ready = False
    if official_template_submission_ready is not None:
        final_submission_ready = final_submission_ready and official_template_submission_ready
    if args.output_policy == "review_draft" and manual_review_items_path.is_file():
        try:
            final_manual_ledger = read_json(manual_review_items_path)
        except (OSError, ValueError):
            final_manual_ledger = None
        if isinstance(final_manual_ledger, dict):
            manifest["manual_review_summary"] = final_manual_ledger.get("summary", {})
    final_format_ready = bool(
        report.get("valid")
        and report.get("format_ready")
        and comparison.get("status") == "passed"
        and (official_template_structure_valid is not False)
    )
    if args.strict_release and not final_submission_ready:
        manifest.update(status="failed", reason="strict release submission gate failed",
                        format_ready=final_format_ready,
                        submission_ready=False,
                        submission_status=report.get("submission_status") or "not_submission_ready",
                        official_template_structure_valid=official_template_structure_valid,
                        official_template_audit_status=official_template_audit_status)
        write_json(manifest_path, manifest); print(json.dumps(manifest, ensure_ascii=False)); return 12
    final_status = (
        "draft_manual_review"
        if args.output_policy == "review_draft" else (
            "completed_with_confirmed_semantic_issues"
            if confirmed_semantic_issue_ids else "completed"
        )
    )
    manifest.update(status=final_status, finished_at=datetime.now(timezone.utc).isoformat(),
                    output_artifact=file_record(args.output),
                    format_spec=str(requirements_dir / "format-spec.json"), style_map=str(style_map),
                    application_input=str(application_input.resolve()),
                    capability_preflight=str(capability_report_path),
                    capability_preflight_status=capability_report.get("status"),
                    section_plan=str(section_plan_path),
                    section_plan_valid=section_plan.get("valid"),
                    section_execution={
                        "plan": str(applied_section_plan_path),
                        "execution": str(section_execution_path),
                        "audit": str(section_plan_audit_path),
                    },
                    assembly_plan=str(assembly_plan_path) if assembly_result is not None else None,
                    assembly_plan_status=assembly_result.get("status") if assembly_result is not None else None,
                    validation_report=str(apply_dir / "validation-report.json"),
                    format_comparison=str(comparison_path),
                    format_comparison_markdown=str(comparison_markdown),
                    format_comparison_summary=comparison.get("summary"),
                    unsupported_items=spec.get("completeness", {}).get("unsupported_items", []),
                    compliance_mode=args.compliance_mode,
                    output_policy=args.output_policy,
                    requested_compliance_mode=args.compliance_mode,
                    execution_compliance_mode=execution_compliance_mode,
                    manual_review_items=str(manual_review_items_path) if args.output_policy == "review_draft" else None,
                    manual_review_ledger_output_sha256=(
                        file_record(manual_review_items_path).get("sha256")
                        if args.output_policy == "review_draft" else None
                    ),
                    manual_review_summary=manifest.get("manual_review_summary", {}),
                    diagnostic_draft_generated=(
                        bool(report.get("diagnostic_draft_generated"))
                        if args.output_policy == "review_draft" else False
                    ),
                    review_draft_ready=(
                        args.output_policy == "review_draft"
                        and bool(report.get("review_draft_ready"))
                    ),
                    overall_status=report.get("overall_status"),
                    pipeline_valid=report.get("pipeline_valid"),
                    supported_subset_valid=report.get("supported_subset_valid"),
                    serialized_docx_valid=report.get("serialized_docx_valid"),
                    render_validation=report.get("render_validation"),
                    official_template_structure_valid=official_template_structure_valid,
                    official_template_submission_ready=official_template_submission_ready,
                    official_template_audit_status=official_template_audit_status,
                    format_ready=final_format_ready,
                    submission_ready=final_submission_ready,
                    submission_status=(
                        "manual_review_required" if args.output_policy == "review_draft" else (
                            "confirmed_semantic_issues" if confirmed_semantic_issue_ids else (
                            report.get("submission_status") or (
                                "submission_ready" if final_submission_ready else "not_submission_ready"
                            )
                            )
                        )
                    ),
                    official_template_audit=(
                        str((apply_dir / "template-audit.json").resolve())
                        if official_template_structure_valid is not None else None
                    ),
                    submission_audit=str(apply_dir / "submission-audit.json"),
                    docx_fully_compliant=report.get("docx_fully_compliant"))
    manifest["preview_placeholders"] = bool(args.preview_placeholders)
    manifest["preview_bypassed_requirement_blockers"] = report.get(
        "preview_bypassed_blockers",
        manifest.get("preview_bypassed_requirement_blockers", []),
    )
    record_capability_summary(manifest, capability_report.get("summary", {}))
    write_json(manifest_path, manifest)
    print(json.dumps({"status": manifest["status"], "output": str(args.output), "work_dir": str(work),
                      "manifest": str(manifest_path)}, ensure_ascii=False))
    return 0


def _work_dir_from_argv(argv: list[str]) -> Path | None:
    for index, value in enumerate(argv):
        if value == "--work-dir" and index + 1 < len(argv):
            return Path(argv[index + 1]).expanduser().resolve()
        if value.startswith("--work-dir="):
            return Path(value.split("=", 1)[1]).expanduser().resolve()
    return None


def main(argv: list[str], *, current_session_preflight: bool = False) -> int:
    """Run the pipeline and close an already-created manifest on interruption."""
    try:
        return _main(argv, current_session_preflight=current_session_preflight)
    except KeyboardInterrupt as exc:
        work = _work_dir_from_argv(argv)
        if work is not None:
            manifest_path = work / "pipeline-manifest.json"
            try:
                current = read_json(manifest_path) if manifest_path.is_file() else {}
                if isinstance(current, dict) and current.get("status") == "running":
                    current.update(
                        status="interrupted",
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        failure_stage=(current.get("steps") or [{}])[-1].get("name"),
                        error_type=type(exc).__name__,
                        error="pipeline interrupted",
                    )
                    write_json(manifest_path, current)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
        raise
    except Exception as exc:
        work = _work_dir_from_argv(argv)
        if work is not None:
            manifest_path = work / "pipeline-manifest.json"
            try:
                current = read_json(manifest_path) if manifest_path.is_file() else {}
                if isinstance(current, dict) and current.get("status") == "running":
                    current.update(
                        status="failed",
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        failure_stage=(current.get("steps") or [{}])[-1].get("name"),
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    write_json(manifest_path, current)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
        raise


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
