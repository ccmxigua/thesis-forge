"""Code-owned existing-requirement references, shared by review and merge.

References select an exact current-input occurrence, not a sequence number
the model may allocate. Only properties may be projected, after identity,
source and evidence have all matched. No identity is repaired here.
"""
from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any

from semantic_contract import sha256_json


SCOPED_EXISTING_BINDING = "_scoped_existing_binding_sha256"
UNBOUND_ORDERED_SCOPE_CLAUSES = "unbound_ordered_scope_clause_ids"
_SCOPED_CONFIRMATION_FIELDS = {
    "existing_requirement_id", "role", "properties", "clause_ids", "evidence_ids",
    "confidence", "reason",
}


def scoped_confirmation_relation_errors(
    response: dict[str, Any], existing_map: dict[str, dict[str, Any]], *,
    unbound_clause_ids: list[str] | None = None,
) -> dict[int, list[str]]:
    """A verified ordered occurrence is confirm-only, never a new/global style."""
    scoped = {
        reference: candidate for reference, candidate in existing_map.items()
        if SCOPED_EXISTING_BINDING in candidate
    }
    holds = _id_set(unbound_clause_ids) or set()
    if not scoped and not holds:
        return {}
    rows = response.get("requirements")
    if not isinstance(rows, list):
        return {}
    reviews = response.get("clause_reviews")
    reviews = reviews if isinstance(reviews, list) else []
    results: dict[int, list[str]] = {}
    for index, item in enumerate(rows):
        if not isinstance(item, dict):
            continue
        clause_ids = _id_set(item.get("clause_ids")) or set()
        if clause_ids & holds:
            results[index] = ["scoped_existing_confirmation_requires_verified_selector",
                              "ordered_scope_target_unavailable"]
            continue
        allowed_ids = {
            reference for reference, candidate in scoped.items()
            if clause_ids & (_id_set(candidate.get("clause_ids")) or set())
        }
        reference = item.get("existing_requirement_id")
        if not isinstance(reference, str) or reference not in scoped:
            if allowed_ids:
                results[index] = ["scoped_existing_confirmation_requires_verified_selector"]
            continue
        errors: list[str] = []
        if response.get("contract_version") != "3.0":
            errors.append("scoped_existing_confirmation_requires_current_contract")
        if allowed_ids != {reference}:
            errors.append("scoped_existing_confirmation_not_unique_for_clause")
        matches = [entry for entry in reviews if isinstance(entry, dict)
                   and isinstance(entry.get("clause_id"), str)
                   and entry["clause_id"] in clause_ids]
        if (len(clause_ids) != 1 or len(matches) != 1
                or matches[0].get("classification") != "verify_existing"):
            errors.append("scoped_existing_confirmation_requires_verify_existing")
        if sum(1 for candidate in rows if isinstance(candidate, dict)
               and candidate.get("existing_requirement_id") == reference) != 1:
            errors.append("scoped_existing_confirmation_duplicate_selector")
        if errors:
            results[index] = errors
    return results


def normalized_source_text(text: Any) -> str:
    value = unicodedata.normalize("NFKC", str(text or ""))
    value = re.sub(r"\s+", "", value)
    return value.strip(" ：:。；;，,、.!！？?\t\r\n")


def _id_set(value: Any) -> set[str] | None:
    if not isinstance(value, list) or not value:
        return None
    if any(not isinstance(item, str) or not item for item in value):
        return None
    result = set(value)
    return result if len(result) == len(value) else None


def existing_reference_errors(
    item: dict[str, Any], existing_map: dict[str, dict[str, Any]],
    clause_map: dict[str, dict[str, Any]], *, check_properties: bool = True,
) -> list[str]:
    reference = item.get("existing_requirement_id")
    if reference is None:
        return []  # New requirements receive IDs from the deterministic merger.
    if not isinstance(reference, str) or not reference:
        return ["invalid_existing_requirement_id"]
    existing = existing_map.get(reference)
    if not isinstance(existing, dict):
        return ["unknown_existing_requirement_id"]
    errors: list[str] = []
    scoped = SCOPED_EXISTING_BINDING in existing
    if scoped:
        if not re.fullmatch(r"[0-9a-f]{64}", str(existing[SCOPED_EXISTING_BINDING])):
            errors.append("scoped_existing_confirmation_binding_invalid")
        if set(item) - _SCOPED_CONFIRMATION_FIELDS:
            errors.append("scoped_existing_confirmation_cannot_change_binding")
    if item.get("role") != existing.get("role") or (
        (check_properties or scoped) and item.get("properties") != existing.get("properties")
    ):
        errors.append("existing_requirement_payload_mismatch")
    clause_ids = _id_set(item.get("clause_ids"))
    if clause_ids is None or clause_ids != _id_set(existing.get("clause_ids")):
        errors.append("existing_requirement_clause_mismatch")
    evidence_ids = _id_set(item.get("evidence_ids"))
    if evidence_ids is None or evidence_ids != _id_set(existing.get("evidence_ids")):
        errors.append("existing_requirement_evidence_mismatch")
    # Keep the baseline's source occurrence order.  Sorting IDs is not a
    # source-order rule (e.g. C10 sorts before C2) and can reject an otherwise
    # valid existing selector even though its source binding is unchanged.
    authoritative_clause_ids = existing.get("clause_ids")
    if _id_set(authoritative_clause_ids) is None:
        authoritative_clause_ids = []
    parts = [clause_map.get(cid, {}).get("text") for cid in authoritative_clause_ids]
    if (
        not parts or any(not isinstance(part, str) or not part.strip() for part in parts)
        or normalized_source_text(existing.get("source_text"))
        != normalized_source_text(" | ".join(parts))
    ):
        errors.append("existing_requirement_source_text_mismatch")
    return errors


def project_authoritative_existing_payloads(
    response: dict[str, Any], existing_map: dict[str, dict[str, Any]],
    clause_map: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return a copy plus audit facts; never change raw input or a bad reference."""
    projected = copy.deepcopy(response)
    requirements = projected.get("requirements")
    repairs: list[dict[str, Any]] = []
    if not isinstance(requirements, list):
        return projected, repairs
    for index, item in enumerate(requirements):
        if not isinstance(item, dict) or item.get("existing_requirement_id") is None:
            continue
        if existing_reference_errors(item, existing_map, clause_map, check_properties=False):
            continue
        existing = existing_map[item["existing_requirement_id"]]
        before, after = item.get("properties"), existing.get("properties")
        if (
            not isinstance(before, dict)
            or not isinstance(after, dict)
            or not after
        ):
            continue
        # For an explicit reuse selector, properties are not a new model
        # proposal.  Once role, occurrence, evidence, and exact source text
        # are bound to the current request, code materializes the authoritative
        # existing payload.  New requirements still cannot use this path.
        if before == after:
            continue
        item["properties"] = copy.deepcopy(after)
        repairs.append({
            "response_index": index,
            "existing_requirement_id": item["existing_requirement_id"],
            "role": existing.get("role"),
            "clause_ids": sorted(item["clause_ids"]),
            "evidence_ids": sorted(item["evidence_ids"]),
            "before_properties_sha256": sha256_json(before),
            "after_properties_sha256": sha256_json(after),
            "authorization": "current_request_bound_existing_selector",
            "rule_id": "authoritative_existing_requirement_payload",
        })
    return projected, repairs
