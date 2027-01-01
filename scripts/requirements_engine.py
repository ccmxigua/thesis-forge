#!/usr/bin/env python3
"""Evidence-first parser for natural-language thesis formatting requirements.

The parser deliberately keeps deterministic extraction, semantic resolution and
DOCX execution separate.  It can analyse an unseen requirements DOCX without
allowing an LLM to modify a document directly.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable
from uuid import uuid4
import xml.etree.ElementTree as ET

from artifact_io import atomic_write_text
from review_limits import DEFAULT_HOST_REVIEW_CHUNK_SIZE
from declaration_body import declaration_body_parts
from table_source_context import TABLE_CONTEXT_PROTOCOL, text_sha256
from document_text_font import (TEXT_FONT_ROLES, compile_document_latin_font,
                                compile_document_font_applicability, document_font_policy,
                                document_font_safe_roles, materialize_document_font_references)
from existing_requirement_contract import (
    SCOPED_EXISTING_BINDING,
    UNBOUND_ORDERED_SCOPE_CLAUSES,
    scoped_confirmation_relation_errors,
    existing_reference_errors,
    normalized_source_text,
    project_authoritative_existing_payloads as _project_authoritative_existing_payloads,
)
from format_spec_validation import load_and_validate, validate_instance
from word_text_color import BLACK_TEXT_DECLARATION
from header_scope import compile_header_scope_rules
from source_paper_spacing_contract import is_paper_spacing_candidate
from format_contract_guards import (
    normalize_verification_checker_ids, registered_input_catalog,
    input_prerequisite_generation_schema, INPUT_CATALOG_VERSION,
)
from question_contract import bind_question_records
from host_review_contract import (
    HOST_REVIEW_CONTRACT_V2,
    HOST_REVIEW_CONTRACT_V3,
    SUPPORTED_HOST_REVIEW_CONTRACTS,
    derived_requirement_indexes,
    project_compatibility_indexes,
    requirement_payload_errors,
    validate_clause_source_spans,
    validate_response as validate_host_review_response,
)
from compliance import (
    ALLOWED_REVIEW_CLASSIFICATIONS,
    build_clause_records,
    classification_requires_requirement,
    report as compliance_report,
)
from semantic_contract import (
    HOST_AGENT_ORIGIN,
    attach_request_provenance,
    canonical_json,
    evidence_payload,
    request_body_sha256,
    request_envelope_sha256,
    sha256_bytes,
    sha256_file,
    sha256_json,
    strict_json_dumps,
    strict_json_loads,
    validate_response_provenance,
)
from evidence_context_guards import (
    sample_content_guard,
)
from fixed_declaration_source import (
    is_fixed_declaration_boundary,
    is_source_region_heading,
)
from source_obligation_compiler import (
    SOURCE_VERIFICATION_CLASSIFICATION_POLICY_VERSION,
    SOURCE_KEYWORD_CONSTRAINT_PROJECTION_POLICY_VERSION,
    materialize_complete_abstract_source_constraints,
    materialize_known_source_verification,
    materialize_source_verification_classifications,
    materialize_source_keyword_constraints,
    keyword_source_scope,
    materialize_publication_default_policy,
    materialize_soft_keyword_count_guidance,
)
from source_scope_binding import (
    VERIFIED_ORDERED_SCOPE_BINDINGS,
    diagnose_source_scope_reference,
    ordered_scope_binding_sha256,
    resolve_ordered_field_targets,
    resolve_template_range_target,
    source_ordered_section_boundary,
    validate_source_scope_binding,
)
from requirements_input import RequirementsInputError, normalize_requirements_input
from resource_registry import materialize_declaration_resources
from semantic_review_ledger import (
    build_semantic_review_ledger,
    deduplicate_exact_requirements,
)
from responsibility_ledger import requirement_evaluation_units
from host_review_schema import build_host_review_response_schema
from source_obligation_compiler import compile_known_source_obligation_ids
from source_literal_binding import (
    SourceFragmentBindingError,
    compose_source_fragments,
    materialize_source_fragment_literals,
)
from template_reconciliation import (
    extract_template_evidence,
    template_review_reference,
    not_supplied_report,
    reconcile_template,
    reconciliation_markdown,
)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS = {"w": W}
Q = lambda name: f"{{{W}}}{name}"
MCQ = lambda name: f"{{{MC}}}{name}"

SIZE_PT = {
    "初号": 42, "小初": 36, "一号": 26, "小一": 24, "二号": 22,
    "小二": 18, "三号": 16, "小三": 15, "四号": 14, "小四": 12,
    "五号": 10.5, "小五": 9, "六号": 7.5, "小六": 6.5,
}
FONT_NAMES = {
    "宋体": "SimSun", "黑体": "SimHei", "楷体": "KaiTi", "仿宋": "FangSong",
    "微软雅黑": "Microsoft YaHei", "方正小标宋": "FZXiaoBiaoSong-B05",
}
ROLE_PATTERNS = [
    ("thesis_title_zh", r"(?:论文)?中文题目|中文标题|论文题目|封面标题"),
    ("thesis_title_en", r"英文题目|英文标题"),
    ("heading_1", r"一级标题|章标题|第一层次标题|标题[“\"]?附录[A-ZＡ-Ｚ一二三四五六七八九十\d]"),
    ("heading_2", r"二级标题|节标题|第二层次标题"),
    ("heading_3", r"三级标题|第三层次标题"),
    ("heading_4", r"四级标题|第四层次标题"),
    ("heading_acknowledgments", r"致谢标题|后记标题|致谢.*?(?:章标题|不编号标题)"),
    ("heading_appendix", r"附录标题|附录.*?(?:章标题|不编号标题)"),
    ("heading_conclusion", r"结论标题|结论.*?(?:章标题|不编号标题)"),
    ("heading_publications", r"(?:学术|研究|科研)成果标题|发表论文.*?标题|科研情况.*?标题"),
    ("heading_references", r"参考文献标题|参考文献.*?(?:章标题|不编号标题)"),
    ("abstract_title_zh", r"中文摘要标题|中文摘要.*?题头|摘要题头|题头为[“\"]?摘\s*要|摘\s*要\s*[（(].*?(?:居中|黑体)"),
    ("abstract_body_zh", r"中文摘要正文|中文摘要.*?内容|摘要正文|摘要内容.*?(?:宋体|字号|行距|对齐)"),
    ("abstract_title_en", r"英文摘要标题|英文摘要.*?题头|题头为[“\"]?ABSTRACT|ABSTRACT\s*[（(].*?(?:居中|加粗)"),
    ("abstract_body_en", r"英文摘要正文|英文摘要.*?内容|摘要内容.*?Times\s+New\s+Roman"),
    ("keywords_zh", r"中文关键词|关键词"),
    ("keywords_en", r"英文关键词|Key\s*Words?"),
    ("body_text", r"正文(?:中文|文字|内容)?|主体文字|论文段落的文字|除标题、图题、表题之外"),
    ("figure_table_title", r"图(?:、|和|与)?表(?:题|标题)|图表(?:题|标题)"),
    ("figure_caption", r"图题|图名|图注|插图标题"),
    ("table_caption", r"表题|表名|表注|表格标题"),
    ("table_text", r"表(?:格)?(?:内|中)(?:文字|内容|字体|用字)"),
    ("equation", r"公式|方程"),
    ("bibliography_heading", r"参考文献正文标题"),
    ("bibliography_entry", r"参考文献(?:条目|正文|内容)"),
    ("footnote", r"脚注|注释"),
    ("header", r"页眉"),
    ("footer", r"页脚"),
    ("toc_title", r"目录标题|目录两字|“目录”|\"目录\""),
    ("toc", r"目录(?:条目|正文|内容|层级|页码|缩进|前导符)"),
    ("thesis_type_zh", r"中文.*?(?:论文类型|学位类型)|学位论文类型"),
    ("thesis_type_en", r"英文.*?(?:论文类型|学位类型)"),
    ("thesis_author_en", r"英文作者|作者英文"),
    ("thesis_author", r"中文作者|作者姓名"),
    ("thesis_affiliation_date", r"单位.*?日期|培养单位.*?日期|论文定稿时间"),
    ("thesis_classified_index", r"分类号|中图分类号"),
    ("cover_field_label", r"专业名称\s*至\s*指导教师标题|(?:专业名称|作者学号|论文作者|指导教师)\s*[：:]|作\s*者\s*[：:]|学\s*号\s*[：:]|导师姓名|学科专业|培养单位|密\s*级\s*[：:]|加密论文编号"),
    ("cover_field_value", r"对应填写(?:的)?内容"),
]
AMBIGUOUS_ROLES = {
    "标题": ["thesis_title_zh", "heading_1"],
    "摘要": ["abstract_title_zh", "abstract_body_zh"],
    "参考文献": ["bibliography_heading", "bibliography_entry"],
}

ALL_TEXT_ROLES = TEXT_FONT_ROLES

TOP_LEVEL_REQUIREMENT_ROLES = {
    "page", "table", "objects", "content_constraints", "conditional_constraints",
    "document_structure", "appendices", "equations", "cover", "declarations",
}
# Generic semantic roles may be understood before an execution adapter is
# available.  Keeping them in the interpretation contract lets capability
# preflight report a precise backend gap instead of collapsing the clause to an
# untyped string.  This list is backend-agnostic and contains no school IDs.
PENDING_SEMANTIC_ROLES = {
    "cover_field_label",
    "cover_field_value",
}
# Text is content, not a singleton style property.  This applies to cover
# labels/values as well as fixed headings, declaration paragraphs, thesis-type
# lines, and any other text role.  A school may therefore have many content
# instances while still sharing one role style definition.
CONTENT_INSTANCE_ROLES = set(ALL_TEXT_ROLES) | PENDING_SEMANTIC_ROLES
ALLOWED_REQUIREMENT_ROLES = set(ALL_TEXT_ROLES) | TOP_LEVEL_REQUIREMENT_ROLES | PENDING_SEMANTIC_ROLES

# ``merge_llm_primary`` has a few narrow, evidence-context guard rails that
# may change an accepted review disposition before the deterministic spec is
# compiled.  They are not generic semantic inference and must not be reported
# as if no transformation happened.  Keep the policy versioned so a future
# guard cannot silently acquire authority merely by being added to the merge
# function.
MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION = "merge-semantic-guards-v2"
AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS = {
    "non_normative_sample_content": "registered_evidence_context_guard_v1",
    "manual_empty_requirement_normalization": "registered_contract_boundary_v1",
    "declaration_placeholder_only_normalization": "registered_declaration_boundary_v1",
    "existing_content_source_verification": "registered_source_verification_without_authoring_instruction_v1",
}


def _requires_external_artifact_verification(text: str) -> bool:
    """Return true for obligations a DOCX file cannot itself satisfy or prove."""
    # A menu recipe such as “点击文件→打印” is explanatory UI prose, not
    # evidence that a physical deliverable must exist.  External compliance
    # requires an actual material/production/delivery predicate.
    gui_instruction = bool(
        re.search(r"(?:Word|WPS|菜单|工具栏|功能区|选项卡|对话框|按钮|快捷键|鼠标)", text, re.I)
        and re.search(r"(?:点击|单击|双击|右键|选中|打开|选择|按下|依次)", text)
    )
    # ``以便装订`` is a purpose phrase attached to a page-margin rule, not
    # itself a physical-production obligation.  Binding is external only when
    # the clause describes a deliverable/production action (or an explicit
    # physical artifact), while ``装订线`` remains a DOCX page property.
    physical = re.search(
        r"(?:实体|纸质|硬质)(?:封皮|封面|论文|印刷本)|"
        r"封面(?:纸张|材质|颜色|底色)|书脊|防伪纸|"
        r"(?:双面|单面)?印刷|(?:胶装|精装|线装)|"
        r"(?:装订(?!线)).{0,4}(?:成册|本|册)|"
        r"(?:成册|本|册).{0,4}装订(?!线)|"
        r"(?:必须|须|应当|要求|统一|提交|上交|送交|制作|打印|印制).{0,12}装订(?!线)|"
        r"(?:提交|上交|送交|制作|打印|印制).{0,12}(?:纸质|实体|册|份)",
        text,
    )
    actual_signature = re.search(r"亲笔签名|实际签名|本人签字|导师签字|签字确认|完成签署|已签署", text)
    placeholder_only = re.search(r"签名栏|签字栏|空白签名|签名占位|签字占位", text)
    return bool((physical and not gui_instruction) or (actual_signature and not placeholder_only))


def _normalized_exact_text(text: Any) -> str:
    """Normalize presentation-only differences for auditable exact matching."""
    return normalized_source_text(text)


def _style_properties_for_role(role: str, props: dict[str, Any]) -> dict[str, Any]:
    """Return only shared style properties for a normalized requirement.

    ``text`` is deliberately removed for text-bearing roles.  It is retained
    in ``content_instances`` with clause/evidence provenance, so literal
    content is not accidentally treated as a style property or compared
    against a serialized style snapshot.
    """
    if role not in CONTENT_INSTANCE_ROLES:
        return copy.deepcopy(props)
    return {
        key: copy.deepcopy(value)
        for key, value in props.items()
        if key != "text"
    }


def _requirement_properties_for_role(role: str, props: dict[str, Any]) -> dict[str, Any]:
    """Keep every executable requirement non-empty after role projection.

    Literal text is not projected into the singleton ``roles`` style map, but
    it remains the executable property of the clause-scoped requirement and is
    also retained in ``content_instances``.  This prevents a valid exact-text
    requirement from degenerating into an empty-properties contract (the
    historic C00023 failure mode).
    """
    normalized = _style_properties_for_role(role, props)
    text = props.get("text") if isinstance(props, dict) else None
    if role in CONTENT_INSTANCE_ROLES and isinstance(text, str) and text.strip():
        # ``text`` is source content, not formatting whitespace. Preserve the
        # exact source-backed value; callers may use strip() only to reject an
        # empty value, never to rewrite the literal.
        normalized["text"] = text
    return normalized


def _sanitize_role_specs_for_backend(roles: dict[str, Any]) -> dict[str, Any]:
    """Keep role objects executable while retaining detail on requirements.

    ``numbering.depth`` is a declarative per-requirement hint.  The current
    application backend cannot execute a role-wide depth, so leaving it on a
    singleton role makes the otherwise valid format spec fail validation.  The
    requirement-level property remains intact for audit and future adapters.
    """
    normalized = copy.deepcopy(roles)
    for role, role_spec in normalized.items() if isinstance(normalized, dict) else []:
        if not isinstance(role_spec, dict):
            continue
        numbering = role_spec.get("numbering")
        if isinstance(numbering, dict) and "depth" in numbering:
            numbering.pop("depth", None)
            if not numbering:
                role_spec.pop("numbering", None)
    return normalized


def _cover_field_instance_id(role: str, field_key: str) -> str:
    digest = hashlib.sha256(f"{role}\0{field_key}".encode("utf-8")).hexdigest()[:16]
    return f"CFI-{digest}"


_SOURCE_TEXT_BOUNDARY_PUNCTUATION = re.compile(
    r"^[\s，,、：:;；。！？!?…“”‘’（）()【】\[\]{}]*$"
)


def _literal_text_matches_bound_clause(text: str, clause: dict[str, Any]) -> bool:
    span = clause.get("source_span")
    source = clause.get("source_evidence_text")
    if not isinstance(span, dict) or not isinstance(source, str):
        return False
    start = span.get("start_offset")
    end = span.get("end_offset")
    if (
        isinstance(start, bool) or not isinstance(start, int)
        or isinstance(end, bool) or not isinstance(end, int)
        or start < 0 or end <= start or end > len(source)
    ):
        return False
    search_from = 0
    while True:
        occurrence = source.find(text, search_from)
        if occurrence < 0:
            return False
        occurrence_end = occurrence + len(text)
        left_fringe = source[occurrence:start] if occurrence < start else ""
        right_fringe = source[end:occurrence_end] if occurrence_end > end else ""
        if (
            occurrence < end and occurrence_end > start
            and len(left_fringe) <= 8 and len(right_fringe) <= 8
            and _SOURCE_TEXT_BOUNDARY_PUNCTUATION.fullmatch(left_fringe)
            and _SOURCE_TEXT_BOUNDARY_PUNCTUATION.fullmatch(right_fringe)
        ):
            return True
        search_from = occurrence + 1


def _register_content_instance(
    instances: list[dict[str, Any]], item: dict[str, Any], role: str,
    props: dict[str, Any], clause_ids: set[str], cited_evidence: set[str],
    clause_map: dict[str, dict[str, Any]], reason: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """Register one literal content value without merging it into a role.

    The optional ``field_key`` lets a host agent identify a field semantically
    (for example ``school_code``). Existing responses do not need to provide
    it: a deterministic role-plus-exact-text identity preserves backward
    compatibility and still keeps different labels/values independent.
    """
    if role not in CONTENT_INSTANCE_ROLES or "text" not in props:
        return None, None
    text = props.get("text")
    if not isinstance(text, str) or not text.strip():
        return None, {"reason": "content_instance_text_must_be_nonempty"}
    has_bound_source = False
    matching_source_occurrences: set[tuple[str, int, int, str]] = set()
    source_fragment_ids = item.get("source_fragment_clause_ids")
    source_fragments: list[dict[str, Any]] | None = None
    if source_fragment_ids is not None:
        try:
            fragment_binding = compose_source_fragments(
                source_fragment_ids, clause_map,
                requirement_clause_ids=sorted(clause_ids),
                requirement_evidence_ids=sorted(cited_evidence),
                literal_role=role,
            )
        except SourceFragmentBindingError as exc:
            return None, {"reason": "source_fragment_binding_invalid", "detail": str(exc)}
        if fragment_binding["text"] != text:
            return None, {"reason": "content_instance_text_not_exactly_backed_by_source_fragments"}
        source_fragments = fragment_binding["source_fragments"]
        has_bound_source = True
        for fragment in source_fragments:
            matching_source_occurrences.add((
                fragment["evidence_id"], fragment["start_offset"],
                fragment["end_offset"], fragment["source_sha256"],
            ))
    else:
        for clause_id in sorted(clause_ids):
            clause = clause_map.get(clause_id)
            if not isinstance(clause, dict):
                continue
            span = clause.get("source_span")
            if not isinstance(span, dict):
                continue
            has_bound_source = True
            span_evidence_id = span.get("evidence_id")
            clause_evidence_ids = {str(value) for value in clause.get("evidence_ids", [])}
            if (
                not isinstance(span_evidence_id, str)
                or span_evidence_id not in cited_evidence
                or span_evidence_id not in clause_evidence_ids
            ):
                continue
            # The span may intentionally omit boundary punctuation during clause
            # segmentation. The full source paragraph is retained separately and
            # is the only authority for exact literal matching.
            exact_evidence_text = clause.get("source_evidence_text")
            literal_matches = (
                isinstance(exact_evidence_text, str)
                and _literal_text_matches_bound_clause(text, clause)
            ) or (isinstance(span.get("text"), str) and text in span["text"])
            if literal_matches:
                start = span.get("start_offset")
                end = span.get("end_offset")
                source_sha256 = span.get("source_sha256")
                if (
                    isinstance(start, int) and not isinstance(start, bool)
                    and isinstance(end, int) and not isinstance(end, bool)
                    and isinstance(source_sha256, str)
                ):
                    matching_source_occurrences.add(
                        (span_evidence_id, start, end, source_sha256)
                    )
                else:
                    matching_source_occurrences.add(
                        (span_evidence_id, -1, -1, str(clause_id))
                    )
    if has_bound_source and not matching_source_occurrences:
        return None, {"reason": "content_instance_text_not_exactly_backed_by_source"}
    explicit_key = item.get("field_key")
    if explicit_key is not None and (not isinstance(explicit_key, str) or not explicit_key.strip()):
        return None, {"reason": "field_key_must_be_nonempty_string"}
    field_key = (explicit_key.strip() if isinstance(explicit_key, str) and explicit_key.strip()
                 else f"{role}:{text}")
    base_field_key = field_key
    if matching_source_occurrences:
        occurrence_payload = json.dumps(
            sorted(matching_source_occurrences), ensure_ascii=False, separators=(",", ":"),
        )
        occurrence_digest = hashlib.sha256(occurrence_payload.encode("utf-8")).hexdigest()[:16]
        field_key = f"{field_key}::source-{occurrence_digest}"
        base_field_key = field_key
    style_properties = _style_properties_for_role(role, props)
    variant_digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    while True:
        matched = False
        for instance in instances:
            if instance.get("role") != role or instance.get("field_key") != field_key:
                continue
            matched = True
            existing_text = str(instance.get("text") or "")
            if existing_text == text:
                if (
                    source_fragments is not None
                    and instance.get("source_fragments") != source_fragments
                ):
                    return None, {
                        "reason": "content_instance_source_fragment_conflict",
                        "field_key": field_key,
                    }
                if style_properties:
                    style_conflicts = _deep_merge(
                        instance.setdefault("style_properties", {}), style_properties
                    )
                    if style_conflicts:
                        property_name, old_value, new_value = style_conflicts[0]
                        return None, {
                            "reason": "content_instance_style_conflict",
                            "field_key": field_key,
                            "property": property_name,
                            "existing_value": old_value,
                            "new_value": new_value,
                        }
                instance["clause_ids"] = sorted(set(instance.get("clause_ids") or []) | clause_ids)
                instance["evidence_ids"] = sorted(set(instance.get("evidence_ids") or []) | cited_evidence)
                return str(instance["id"]), None

            existing_clause_ids = set(instance.get("clause_ids") or [])
            existing_evidence_ids = set(instance.get("evidence_ids") or [])
            if existing_clause_ids & clause_ids or existing_evidence_ids & cited_evidence:
                return None, {
                    "reason": "content_instance_identity_conflict",
                    "field_key": field_key,
                    "existing_text": existing_text,
                    "new_text": text,
                }

            # Two different literal values can identify the same semantic
            # field at one source occurrence. Keep the variant deterministic;
            # a same-clause or same-evidence disagreement remains blocking.
            field_key = f"{base_field_key}::variant-{variant_digest}"
            break
        if not matched:
            break

    instance_id = _cover_field_instance_id(role, field_key)
    source_text = " | ".join(
        clause_map[cid].get("source_evidence_text")
        or (clause_map[cid].get("source_span") or {}).get("text")
        or clause_map[cid].get("text", "")
        for cid in sorted(clause_ids)
        if cid in clause_map
    )
    instance = {
        "id": instance_id,
        "field_key": field_key,
        "role": role,
        "text": text,
        "order": len(instances) + 1,
        "clause_ids": sorted(clause_ids),
        "evidence_ids": sorted(cited_evidence),
        "source_text": source_text,
        "reason": reason.strip(),
    }
    if source_fragments is not None:
        instance["source_fragment_clause_ids"] = list(source_fragment_ids)
        instance["source_fragments"] = copy.deepcopy(source_fragments)
    if style_properties:
        instance["style_properties"] = style_properties
    instances.append(instance)
    return instance_id, None


def _iter_text_nodes(el: ET.Element, *, include_textboxes: bool = False):
    """Yield text nodes without letting nested textboxes duplicate a paragraph.

    Word's ``mc:AlternateContent`` often stores the same textbox in both a
    ``mc:Choice`` and a ``mc:Fallback`` branch.  The outer paragraph is still
    the container for those nodes, so a descendant XPath would count the
    textbox once as outer paragraph text and again as textbox evidence.
    Explicit textbox extraction opts back in at the paragraph root.
    """
    def walk(node: ET.Element):
        if node is not el and node.tag == Q("txbxContent") and not include_textboxes:
            return
        if node.tag == Q("t"):
            yield node
        for child in list(node):
            yield from walk(child)

    yield from walk(el)


def _text(el: ET.Element, *, include_textboxes: bool = False) -> str:
    return "".join(t.text or "" for t in _iter_text_nodes(el, include_textboxes=include_textboxes)).strip()


def _parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in list(parent)}


def _ancestor(parent_map: dict[ET.Element, ET.Element], node: ET.Element, tags: set[str]) -> ET.Element | None:
    current = parent_map.get(node)
    while current is not None:
        if current.tag in tags:
            return current
        current = parent_map.get(current)
    return None


def _run_format(el: ET.Element) -> dict[str, Any]:
    rpr = el.find("w:rPr", NS)
    if rpr is None:
        return {}
    out: dict[str, Any] = {}
    fonts = rpr.find("w:rFonts", NS)
    if fonts is not None:
        out["fonts"] = {k: fonts.get(Q(k)) for k in ("eastAsia", "ascii", "hAnsi") if fonts.get(Q(k))}
    sz = rpr.find("w:sz", NS)
    if sz is not None and sz.get(Q("val")):
        out["size_pt"] = int(sz.get(Q("val"))) / 2
    if rpr.find("w:b", NS) is not None:
        out["bold"] = rpr.find("w:b", NS).get(Q("val"), "1") != "0"
    if rpr.find("w:i", NS) is not None:
        out["italic"] = rpr.find("w:i", NS).get(Q("val"), "1") != "0"
    color = rpr.find("w:color", NS)
    if color is not None:
        out["color_declaration"] = {
            key: color.get(Q(key)) for key in ("val", "themeColor", "themeTint", "themeShade")
            if color.get(Q(key)) is not None
        }
    return out


def _paragraph_evidence(p: ET.Element, eid: str, kind: str, location: dict[str, Any]) -> dict[str, Any] | None:
    text = _text(p)
    if not text:
        return None
    ppr = p.find("w:pPr", NS)
    style = None
    if ppr is not None:
        ps = ppr.find("w:pStyle", NS)
        style = ps.get(Q("val")) if ps is not None else None
    runs = []
    for r in p.findall("w:r", NS):
        rt = _text(r)
        if rt:
            runs.append({"text": rt, "format": _run_format(r)})
    return {"id": eid, "kind": kind, "text": text, "style_id": style, "runs": runs, "location": location}


def extract_document_evidence(docx: Path | BinaryIO) -> dict[str, Any]:
    evidence: list[dict[str, Any]] = []
    active_source_section: str | None = None
    with zipfile.ZipFile(docx) as zf:
        names = set(zf.namelist())
        doc = ET.fromstring(zf.read("word/document.xml"))
        body = doc.find("w:body", NS)
        order = 0
        if body is not None:
            for child_index, child in enumerate(list(body)):
                if child.tag == Q("p"):
                    item = _paragraph_evidence(child, f"E{len(evidence)+1:05d}", "paragraph", {"part": "document", "child_index": child_index, "order": order})
                    if item:
                        has_boundary, section = source_ordered_section_boundary(str(item.get("text") or ""))
                        if has_boundary:
                            active_source_section = section
                        if active_source_section:
                            item["source_section_marker"] = active_source_section
                        evidence.append(item); order += 1
                elif child.tag == Q("tbl"):
                    grid_columns = len(child.findall("w:tblGrid/w:gridCol", NS))
                    bidi = child.find("w:tblPr/w:bidiVisual", NS)
                    bidi_visual = bidi is not None and bidi.get(Q("val"), "1") not in {"0", "false", "off"}
                    for row_i, tr in enumerate(child.findall("w:tr", NS)):
                        row_items = []
                        row_cells = []
                        def grid_value(node, path, default):
                            value = node.find(path, NS)
                            return int(value.get(Q("val"))) if value is not None else default
                        for col_i, tc in enumerate(tr.findall("w:tc", NS)):
                            paragraphs = []
                            for para_i, p in enumerate(tc.findall("w:p", NS)):
                                item = _paragraph_evidence(p, f"E{len(evidence)+1:05d}", "table_cell", {"part": "document", "table_child_index": child_index, "row": row_i, "column": col_i, "paragraph": para_i, "order": order})
                                text = item["text"] if item else ""
                                paragraphs.append({"paragraph": para_i, "text": text,
                                                   "text_sha256": text_sha256(text),
                                                   "evidence_id": item["id"] if item else None})
                                if item:
                                    if active_source_section:
                                        item["source_section_marker"] = active_source_section
                                    evidence.append(item); order += 1
                                    row_items.append(item)
                            def merge_value(path):
                                node = tc.find(path, NS)
                                return node.get(Q("val"), "continue") if node is not None else None
                            row_cells.append({"column": col_i, "paragraphs": paragraphs,
                                              "grid_span": grid_value(tc, "w:tcPr/w:gridSpan", 1),
                                              "vertical_merge": merge_value("w:tcPr/w:vMerge"),
                                              "horizontal_merge": merge_value("w:tcPr/w:hMerge"),
                                              "has_nested_table": tc.find("w:tbl", NS) is not None})
                        row_context = {"protocol": TABLE_CONTEXT_PROTOCOL, "part": "document",
                                       "table_child_index": child_index, "row": row_i,
                                       "table_grid_columns": grid_columns,
                                       "bidi_visual": bidi_visual,
                                       "grid_before": grid_value(tr, "w:trPr/w:gridBefore", 0),
                                       "grid_after": grid_value(tr, "w:trPr/w:gridAfter", 0),
                                       "cells": row_cells}
                        row_context["row_sha256"] = sha256_json(row_context)
                        for item in row_items:
                            item["table_row_context"] = copy.deepcopy(row_context)
        # Text boxes are not represented by python-docx.  Capture them as
        # separate evidence, but do not count the same AlternateContent twice.
        # The outer paragraph extractor deliberately skips nested txbxContent;
        # here we prefer mc:Choice over mc:Fallback when both are present.
        known = {(e["text"], e["location"].get("part")) for e in evidence}
        for part in sorted(n for n in names if re.match(r"word/(header|footer)\d+\.xml$", n)):
            root = ET.fromstring(zf.read(part))
            part_parents = _parent_map(root)
            for i, p in enumerate(root.findall(".//w:p", NS)):
                if _ancestor(part_parents, p, {Q("txbxContent")}) is not None:
                    continue
                item = _paragraph_evidence(p, f"E{len(evidence)+1:05d}", "header_footer", {"part": part, "paragraph": i, "order": order})
                if item and (item["text"], part) not in known:
                    evidence.append(item); order += 1
        parent_map = _parent_map(doc)
        alternate_nodes = [node for node in doc.iter() if node.tag == MCQ("AlternateContent")]
        alternate_indexes = {id(node): index for index, node in enumerate(alternate_nodes)}
        for i, txbx in enumerate(doc.findall(".//w:txbxContent", NS)):
            alternate = _ancestor(parent_map, txbx, {MCQ("AlternateContent")})
            branch_node = _ancestor(parent_map, txbx, {MCQ("Choice"), MCQ("Fallback")})
            branch = branch_node.tag.rsplit("}", 1)[-1] if branch_node is not None else None
            if alternate is not None and branch == "Fallback":
                choice_has_textbox = any(
                    choice.find(".//w:txbxContent", NS) is not None
                    for choice in alternate.findall("mc:Choice", {"mc": MC})
                )
                if choice_has_textbox:
                    continue
            location_base = {
                "part": "document", "textbox": i, "paragraph": None, "order": order,
            }
            if alternate is not None:
                location_base["alternate_content_index"] = alternate_indexes[id(alternate)]
                location_base["alternate_branch"] = branch
            for j, p in enumerate(txbx.findall(".//w:p", NS)):
                location = dict(location_base)
                location["paragraph"] = j
                item = _paragraph_evidence(p, f"E{len(evidence)+1:05d}", "textbox", location)
                if item:
                    evidence.append(item); order += 1
        page = _extract_page(doc)
        structure = _extract_structure(zf, doc, names)
        style_names = structure.get("style_names", {})
    for i, item in enumerate(evidence):
        item["context_before"] = [evidence[j]["text"] for j in range(max(0, i-2), i)]
        item["context_after"] = [evidence[j]["text"] for j in range(i+1, min(len(evidence), i+3))]
        item["style_name"] = style_names.get(item.get("style_id"))
        item["xml_locator"] = {"part": item.get("location", {}).get("part"),
                               **{key: value for key, value in item.get("location", {}).items()
                                  if key != "part"}}
    return {"source_document": str(docx), "evidence": evidence, "page_evidence": page,
            "structure_evidence": structure}


def _extract_page(doc: ET.Element) -> dict[str, Any]:
    sect = doc.find(".//w:sectPr", NS)
    if sect is None:
        return {}
    out: dict[str, Any] = {}
    sz = sect.find("w:pgSz", NS)
    mar = sect.find("w:pgMar", NS)
    if sz is not None:
        out["width_twips"] = int(sz.get(Q("w"), "0")); out["height_twips"] = int(sz.get(Q("h"), "0"))
        out["orientation"] = sz.get(Q("orient"), "portrait")
    if mar is not None:
        out["margins_twips"] = {k: int(mar.get(Q(k))) for k in ("top", "bottom", "left", "right", "header", "footer", "gutter") if mar.get(Q(k))}
    return out


def _extract_structure(zf: zipfile.ZipFile, doc: ET.Element, names: set[str]) -> dict[str, Any]:
    """Extract auditable section and PAGE-field evidence for semantic review."""
    body = doc.find("w:body", NS)
    if body is None:
        return {"sections": [], "page_fields": []}
    style_names: dict[str, str] = {}
    if "word/styles.xml" in names:
        styles = ET.fromstring(zf.read("word/styles.xml"))
        for style in styles.findall("w:style", NS):
            style_id = style.get(Q("styleId"))
            name = style.find("w:name", NS)
            if style_id and name is not None and name.get(Q("val")):
                style_names[style_id] = name.get(Q("val"), style_id)
    sections: list[dict[str, Any]] = []
    current_texts: list[dict[str, Any]] = []
    section_index = 1

    def finish(sectpr: ET.Element | None) -> None:
        nonlocal current_texts, section_index
        if sectpr is None and not current_texts:
            return
        pg = sectpr.find("w:pgNumType", NS) if sectpr is not None else None
        refs = []
        if sectpr is not None:
            for ref in sectpr.findall("w:footerReference", NS):
                refs.append({"type": ref.get(Q("type"), "default"),
                             "relationship_id": ref.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")})
        sections.append({
            "section_index": section_index,
            "paragraph_count": len(current_texts),
            "first_paragraphs": current_texts[:8],
            "last_paragraphs": current_texts[-4:],
            "page_number_format": pg.get(Q("fmt")) if pg is not None else None,
            "page_number_start": int(pg.get(Q("start"))) if pg is not None and pg.get(Q("start")) else None,
            "footer_references": refs,
        })
        section_index += 1; current_texts = []

    final_sect = body.find("w:sectPr", NS)
    for child in list(body):
        if child.tag != Q("p"):
            continue
        text = _text(child)
        ppr = child.find("w:pPr", NS); style = None; num_id = None; level = None
        if ppr is not None:
            ps = ppr.find("w:pStyle", NS); style = ps.get(Q("val")) if ps is not None else None
            numpr = ppr.find("w:numPr", NS)
            if numpr is not None:
                num = numpr.find("w:numId", NS); ilvl = numpr.find("w:ilvl", NS)
                num_id = num.get(Q("val")) if num is not None else None
                level = int(ilvl.get(Q("val"))) if ilvl is not None and ilvl.get(Q("val")) else None
        # Empty styled/numbered paragraphs can be semantic heading placeholders
        # in Word templates.  Preserve them so a body-start boundary is not lost.
        if text or style or num_id:
            current_texts.append({"text": text[:240], "style_id": style,
                                  "style_name": style_names.get(style) if style else None,
                                  "numbering_id": num_id, "numbering_level": level,
                                  "is_empty": not bool(text)})
        boundary = ppr.find("w:sectPr", NS) if ppr is not None else None
        if boundary is not None:
            finish(boundary)
    finish(final_sect)

    page_fields = []
    for part in sorted(n for n in names if re.match(r"word/(header|footer)\d+\.xml$", n)):
        root = ET.fromstring(zf.read(part))
        simple = [node.get(Q("instr"), "") for node in root.findall(".//w:fldSimple", NS)
                  if "PAGE" in node.get(Q("instr"), "").upper()]
        complex_instr = [node.text or "" for node in root.findall(".//w:instrText", NS)
                         if "PAGE" in (node.text or "").upper()]
        if simple or complex_instr:
            page_fields.append({"part": part, "count": len(simple) + len(complex_instr),
                                "instructions": simple + complex_instr})
    return {"section_count": len(sections), "sections": sections, "page_fields": page_fields,
            "style_names": style_names}


def _split_role_segments(text: str) -> list[str]:
    """Split a sentence only when a later phrase starts a new explicit role."""
    # Role patterns overlap in ordinary Chinese phrases: ``图表题`` also
    # contains the shorter ``表题`` pattern. Treat every regex match as a
    # boundary would drop the leading ``图`` and silently change the role to
    # table-only, so select non-overlapping matches first.
    matches: list[tuple[int, int, int]] = []
    for pattern_index, (role, pattern) in enumerate(ROLE_PATTERNS):
        if role.startswith("heading_") and "页眉" in text and re.search(r"右(?:侧|边)?.*?(?:一级标题|章标题)|STYLEREF", text, re.I):
            continue
        matches.extend((match.start(), match.end(), pattern_index)
                       for match in re.finditer(pattern, text, re.I))
    selected: list[tuple[int, int, int]] = []
    for candidate in sorted(matches, key=lambda item: (item[0], -(item[1] - item[0]), item[2])):
        start, end, _ = candidate
        if any(start < existing_end and existing_start < end
               for existing_start, existing_end, _ in selected):
            continue
        selected.append(candidate)
    starts = sorted({start for start, _, _ in selected})
    if len(starts) <= 1:
        return [text]
    segments = []
    # Preserve substantive text before the first role marker.  Page clauses
    # commonly begin with A4/margins and only later mention header/footer;
    # dropping this prefix makes those values impossible to cite in contract
    # 2.1 even though they are present in the source evidence.
    if starts[0] > 0:
        prefix = text[:starts[0]].strip(" ，,、：:;；。和及")
        if prefix:
            segments.append(prefix)
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        segment = text[start:end].strip(" ，,、：:;；。和及")
        if segment:
            segments.append(segment)
    return segments or [text]


def _normalized_source_with_offsets(source_text: str) -> tuple[str, list[tuple[int, int]]]:
    """Collapse whitespace while retaining an exact map to original characters."""
    normalized: list[str] = []
    offsets: list[tuple[int, int]] = []
    index = 0
    while index < len(source_text):
        if source_text[index].isspace():
            start = index
            while index < len(source_text) and source_text[index].isspace():
                index += 1
            if normalized and normalized[-1] != " ":
                normalized.append(" ")
                offsets.append((start, index))
            continue
        normalized.append(source_text[index])
        offsets.append((index, index + 1))
        index += 1
    if normalized and normalized[-1] == " ":
        normalized.pop()
        offsets.pop()
    return "".join(normalized), offsets


def split_clauses(evidence_doc: dict[str, Any]) -> list[dict[str, Any]]:
    clauses = []
    for ev in evidence_doc["evidence"]:
        original_text = ev["text"]
        if not isinstance(original_text, str):
            raise ValueError(f"source evidence {ev.get('id')!r} has no text string")
        text, source_offsets = _normalized_source_with_offsets(original_text)
        strong_parts = [p.strip(" ：:;；。") for p in re.split(r"[。；;\n]+", text) if p.strip(" ：:;；。")]
        parts = [segment for part in strong_parts for segment in _split_role_segments(part)]
        source_cursor = 0
        for part_i, part in enumerate(parts):
            # A short source fragment can still be an obligation (签字、盖章),
            # a layout instruction (居中), or a paper size (A4). Silently
            # dropping it creates an unreviewed hole before clause coverage.
            # The delimiter/whitespace-only fragments were already excluded
            # above; every remaining fragment must receive an exact span.
            normalized_start = text.find(part, source_cursor)
            if normalized_start < 0:
                raise ValueError(
                    f"cannot bind normalized clause to exact source span: evidence={ev.get('id')!r}, part={part!r}"
                )
            normalized_end = normalized_start + len(part)
            if normalized_end > len(source_offsets):
                raise ValueError(f"source span mapping is incomplete for evidence {ev.get('id')!r}")
            source_start = source_offsets[normalized_start][0]
            source_end = source_offsets[normalized_end - 1][1]
            exact_source_text = original_text[source_start:source_end]
            if re.sub(r"\s+", " ", exact_source_text).strip() != part:
                raise ValueError(
                    f"exact source span does not match normalized clause: evidence={ev.get('id')!r}, part={part!r}"
                )
            source_cursor = normalized_end
            clauses.append({
                "id": f"C{len(clauses)+1:05d}", "text": part,
                "source_text_full": text,
                "source_evidence_text": original_text,
                "source_span": {
                    "evidence_id": str(ev["id"]),
                    "start_offset": source_start,
                    "end_offset": source_end,
                    "text": exact_source_text,
                    "source_sha256": hashlib.sha256(original_text.encode("utf-8")).hexdigest(),
                    "location": copy.deepcopy(ev.get("location", {})),
                },
                "evidence_ids": [ev["id"]], "source_kind": ev["kind"],
                "context_before": ev["context_before"], "context_after": ev["context_after"],
                **({"source_section_marker": ev["source_section_marker"]}
                   if ev.get("source_section_marker") else {}),
                "location": ev["location"], "part_index": part_i,
                "evidence_context": {
                    "id": ev["id"], "kind": ev["kind"], "style_id": ev.get("style_id"),
                    "style_name": ev.get("style_name"), "runs": copy.deepcopy(ev.get("runs", [])),
                    "location": copy.deepcopy(ev.get("location", {})),
                    "xml_locator": copy.deepcopy(ev.get("xml_locator", {})),
                    "context_before": copy.deepcopy(ev.get("context_before", [])),
                    "context_after": copy.deepcopy(ev.get("context_after", [])),
                },
            })
    coverage = audit_clause_source_coverage(evidence_doc, clauses)
    if coverage["unreviewed_spans"]:
        first = coverage["unreviewed_spans"][0]
        raise ValueError(
            "source text was omitted before clause review: "
            f"evidence={first['evidence_id']!r}, start={first['start_offset']}, "
            f"text={first['text']!r}"
        )
    return clauses


def build_structure_target_evidence(
    structure_evidence: dict[str, Any], source_record: dict[str, Any],
) -> dict[str, Any]:
    """Build a separately hashed target-evidence projection for source scopes.

    Target clauses stay outside the requirement review queue. Their IDs and
    evidence IDs are namespaced, and every clause carries the exact target
    file path/hash from the extraction manifest.
    """
    target_evidence = copy.deepcopy(structure_evidence.get("evidence", []))
    if not isinstance(target_evidence, list):
        raise ValueError("structure target evidence must be an array")
    evidence_id_map = {
        str(item.get("id")): f"STRUCT-{item.get('id')}"
        for item in target_evidence if isinstance(item, dict) and item.get("id")
    }
    for item in target_evidence:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError("structure target evidence IDs must be strings")
        item["id"] = evidence_id_map[item["id"]]
        row_context = item.get("table_row_context")
        if isinstance(row_context, dict):
            for cell in row_context.get("cells", []):
                evidence_id = cell.get("evidence_id") if isinstance(cell, dict) else None
                if evidence_id in evidence_id_map:
                    cell["evidence_id"] = evidence_id_map[evidence_id]
            row_context.pop("row_sha256", None)
            row_context["row_sha256"] = sha256_json(row_context)
    target_doc = {"evidence": target_evidence}
    target_clauses = split_clauses(target_doc)
    for clause in target_clauses:
        old_id = str(clause.get("id") or "")
        if not old_id.startswith("C"):
            raise ValueError("structure target clause ID has an unsupported form")
        clause["id"] = f"STRUCT-{old_id}"
        span = clause.get("source_span")
        if isinstance(span, dict):
            span["evidence_id"] = evidence_id_map.get(
                str(span.get("evidence_id")), str(span.get("evidence_id")),
            )
        clause["evidence_ids"] = [
            evidence_id_map.get(str(value), str(value))
            for value in clause.get("evidence_ids", [])
        ]
        evidence_context = clause.get("evidence_context")
        if isinstance(evidence_context, dict):
            evidence_context["id"] = evidence_id_map.get(
                str(evidence_context.get("id")), str(evidence_context.get("id")),
            )
        clause["source_document"] = source_record["path"]
        clause["source_document_sha256"] = source_record["sha256"]
    return {
        "source": copy.deepcopy(source_record),
        "evidence": target_evidence,
        "clauses": target_clauses,
    }


def audit_clause_source_coverage(
    evidence_doc: dict[str, Any], clauses: list[dict[str, Any]],
) -> dict[str, Any]:
    """Account for every source character, including deliberate delimiters.

    A source fragment must either be inside an exact clause span or appear in
    this explicit exclusion ledger. The latter is limited to segmentation
    punctuation/whitespace and a conjunction between covered role segments;
    short semantic text is never excluded by length.
    """
    spans_by_evidence: dict[str, list[dict[str, Any]]] = {}
    for clause in clauses:
        if not isinstance(clause, dict) or not isinstance(clause.get("source_span"), dict):
            raise ValueError("clause source coverage requires exact source spans")
        span = clause["source_span"]
        spans_by_evidence.setdefault(str(span.get("evidence_id")), []).append(span)
    excluded: list[dict[str, Any]] = []
    unreviewed: list[dict[str, Any]] = []
    covered_count = 0
    for item in evidence_doc["evidence"]:
        evidence_id = str(item["id"])
        source = item["text"]
        if not isinstance(source, str):
            raise ValueError(f"source evidence {evidence_id!r} has no text string")
        mask = [False] * len(source)
        for span in spans_by_evidence.pop(evidence_id, []):
            start, end = span.get("start_offset"), span.get("end_offset")
            if (
                type(start) is not int or type(end) is not int
                or start < 0 or end > len(source) or start >= end
                or source[start:end] != span.get("text")
                or any(mask[start:end])
            ):
                raise ValueError(f"overlapping or stale source span: evidence={evidence_id!r}")
            mask[start:end] = [True] * (end - start)
            covered_count += end - start
        covered_before = [False] * (len(source) + 1)
        covered_after = [False] * (len(source) + 1)
        for index in range(len(source)):
            covered_before[index + 1] = covered_before[index] or mask[index]
        for index in range(len(source) - 1, -1, -1):
            covered_after[index] = covered_after[index + 1] or mask[index]
        cursor = 0
        while cursor < len(source):
            if mask[cursor]:
                cursor += 1
                continue
            start = cursor
            character = source[cursor]
            if character.isspace() or character in "：:;；。，,、":
                reason = "segmentation_boundary"
            elif character in "和及" and covered_before[cursor] and covered_after[cursor + 1]:
                reason = "role_boundary_conjunction"
            else:
                reason = "unreviewed_source_content"
            cursor += 1
            while cursor < len(source) and not mask[cursor]:
                current = source[cursor]
                current_reason = (
                    "segmentation_boundary"
                    if current.isspace() or current in "：:;；。，,、" else
                    "role_boundary_conjunction"
                    if current in "和及" and covered_before[cursor] and covered_after[cursor + 1] else
                    "unreviewed_source_content"
                )
                if current_reason != reason:
                    break
                cursor += 1
            record = {
                "evidence_id": evidence_id, "start_offset": start,
                "end_offset": cursor, "text": source[start:cursor],
                "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
                "reason": reason,
            }
            (unreviewed if reason == "unreviewed_source_content" else excluded).append(record)
    if spans_by_evidence:
        raise ValueError("clause source span cites an unknown evidence ID")
    return {
        "schema_version": "1.0", "status": "failed" if unreviewed else "complete",
        "covered_character_count": covered_count,
        "excluded_spans": excluded, "unreviewed_spans": unreviewed,
    }


_KEYWORD_STYLE_SUBJECT = re.compile(r"关键词|关键字|\bkey\s*words?\b", re.I)
_PRINTED_KEYWORD_LABEL = re.compile(
    r"(?:打印|书写|标注|标为|写作)\s*[“\"‘']\s*(?:关键词|关键字|key\s*words?)"
    r"\s*[:：]?\s*[”\"’']", re.I,
)
_ABSTRACT_STYLE_LANGUAGE = {
    "zh": re.compile(r"(?:中文|汉语)\s*摘要|\bchinese(?:[- ]language)?\s+abstract\b", re.I),
    "en": re.compile(r"(?:英文|英语)\s*摘要|\benglish(?:[- ]language)?\s+abstract\b", re.I),
}
_ABSTRACT_HEADING_STYLE = re.compile(
    r"摘\s*要\s*(?:部分\s*)?(?:的\s*)?(?:[“\"‘']?abstract[”\"’']?\s*)?(?:题头|标题|题目|两字|二字)|"
    r"题头为[“\"]?(?:摘\s*要|abstract)|\babstract\s+(?:title|heading)\b", re.I,
)
_ABSTRACT_BODY_STYLE = re.compile(
    r"摘\s*要\s*(?:部分\s*)?(?:的\s*)?(?:正\s*文|内\s*容)|\babstract\s+(?:body|text|content)\b", re.I,
)
_FRONT_MATTER_HEADING = re.compile(
    r"\s*(?:[（(][一二三四五六七八九十百零〇两\d]+[）)]\s*)?"
    r"(?:封面|外封面|扉页|内封面|题名页|(?:中文|英文|英语|汉语)?摘\s*要|abstract|"
    r"目录|table\s+of\s+contents|正文|参考文献|致谢|附录)\s*[:：]?\s*", re.I,
)


def _local_source_range(clause: dict[str, Any]) -> tuple[str, int, int] | None:
    span = clause.get("source_span")
    source = clause.get("source_evidence_text")
    if not isinstance(span, dict) or not isinstance(source, str):
        return None
    start, end = span.get("start_offset"), span.get("end_offset")
    if not (type(start) is int and type(end) is int and 0 <= start < end <= len(source)
            and source[start:end] == span.get("text")):
        return None
    return source, start, end


def _style_continuation_subject(clause: dict[str, Any], text: str) -> str:
    """Recover a subject only for the split phrase “大纲级别正文文本”."""
    observed = _local_source_range(clause)
    if observed is None or not re.match(r"^正文文本(?:[，,、\s]|$)", text):
        return text
    source, start, _ = observed
    # Use the typed subject, never values, from the same sentence of the
    # same verified evidence paragraph. Ordinary 正文 text cannot inherit it.
    lead = re.split(r"[。；;\n]", source[:start])[-1]
    return lead if re.search(r"大纲级别\s*[:：]?\s*$", lead) else text


def _front_matter_style_roles(text: str, clause: dict[str, Any] | None) -> list[str]:
    """Bind local abstract typography without using the neighboring section."""
    focus = _style_continuation_subject(clause, text) if clause is not None else text
    if _KEYWORD_STYLE_SUBJECT.search(focus):
        scope, _, ambiguous = keyword_source_scope(clause if clause is not None else {"text": focus})
        if ambiguous:
            return ["keywords_zh", "keywords_en"]
        return [scope] if scope else []
    subjects = [(m.start(), part) for part, pattern in (
        ("title", _ABSTRACT_HEADING_STYLE), ("body", _ABSTRACT_BODY_STYLE),
    ) for m in pattern.finditer(focus)]
    if not subjects:
        return []
    # A continuation follows the nearest exact subject, e.g. the body in
    # "摘要两字下空一行为摘要内容". The leading title is not its target.
    part = max(subjects)[1] if focus != text else (
        "title" if any(kind == "title" for _, kind in subjects) else "body"
    )
    from_text = [lang for lang, marker in _ABSTRACT_STYLE_LANGUAGE.items() if marker.search(focus)]
    if not from_text and re.search(r"\babstract\b", focus, re.I):
        from_text = ["en"]
    paragraph = str(clause.get("source_text_full") or "") if clause is not None else ""
    from_paragraph = [lang for lang, marker in _ABSTRACT_STYLE_LANGUAGE.items() if marker.search(paragraph)]
    return [f"abstract_{part}_{lang}" for lang in (from_text or from_paragraph or ["zh"])]


_KEYWORD_VALUES_AT_START = re.compile(
    r"^(?:(?:其后|随后)\s*)?(?:(?:(?:中文|汉语|英文|英语)\s*)?(?:关键词|关键字)"
    r"\s*(?:的)?(?:内容|词值|取值|值)|词值|\bkey\s*word\s+values?\b)", re.I,
)
_UNQUALIFIED_BODY_STYLE = re.compile(
    r"^正文\s*(?:用|使用|采用|为|字体|字号|宋体|黑体|小?[一二三四五六]号)", re.I,
)


def _commas_outside_quotes(text: str) -> list[int]:
    openings = {"“": "”", "‘": "’", '"': '"'}
    closing: list[str] = []
    commas: list[int] = []
    for index, char in enumerate(text):
        if closing and char == closing[-1]:
            closing.pop()
        elif char in openings:
            closing.append(openings[char])
        elif not closing and char in "，,":
            commas.append(index)
    return commas


def _printed_keyword_label_overlaps(clause: dict[str, Any]) -> bool:
    observed = _local_source_range(clause)
    if observed is None:
        return False
    source, start, end = observed
    return any(m.start() < end and start < m.end() for m in _PRINTED_KEYWORD_LABEL.finditer(source))


def _front_matter_style_units(
    text: str, clause: dict[str, Any],
) -> list[tuple[str, list[str] | None, bool]]:
    """Project local style units without rewriting source clauses or offsets."""
    bound_label = bool(_PRINTED_KEYWORD_LABEL.search(text)) or _printed_keyword_label_overlaps(clause)
    single = [(text, None, bound_label)]
    if not re.search(r"[，,]", text):
        return single
    commas = _commas_outside_quotes(text)
    if not commas:
        return single
    first = _front_matter_style_roles(text[:commas[0]].strip(), clause)
    if not first and not bound_label:
        return single
    keyword_roles = [r for r in first if r.startswith("keywords_")]
    abstract_body_candidates = sorted({
        role.replace("abstract_title_", "abstract_body_") for role in first
        if role.startswith("abstract_")
    })
    boundaries: list[tuple[int, list[str] | None]] = []
    for pos in commas:
        following = text[pos+1:].lstrip()
        local_subject = re.sub(r"^(?:中文|汉语|英文|英语)\s*(?=摘\s*要)", "", following)
        if _ABSTRACT_HEADING_STYLE.match(local_subject) or _ABSTRACT_BODY_STYLE.match(local_subject):
            boundaries.append((pos, None))
        elif _KEYWORD_VALUES_AT_START.match(following) and (keyword_roles or bound_label):
            # Explicitly named language wins; otherwise stay within this
            # evidence or hold if the language of its keyword values is open.
            local = re.match(r"^(?:(?:其后|随后)\s*)?((?:中文|汉语|英文|英语))\s*(?:关键词|关键字)", following)
            if local:
                candidates = ["keywords_en" if local[1] in {"英文", "英语"} else "keywords_zh"]
            else:
                language, _, ambiguous = keyword_source_scope(clause)
                candidates = ([language] if language else ["keywords_zh", "keywords_en"] if ambiguous else keyword_roles)
            boundaries.append((pos, candidates or ["keywords_zh", "keywords_en"]))
        elif _UNQUALIFIED_BODY_STYLE.match(following) and abstract_body_candidates:
            boundaries.append((pos, [*abstract_body_candidates, "body_text"]))
    if not boundaries:
        return single
    units = []
    start, candidates, label = 0, None, bound_label
    for stop, next_candidates in [*boundaries, (len(text), None)]:
        unit = text[start:stop].strip()
        if unit:
            units.append((unit, candidates, label))
        start, candidates, label = stop+1, next_candidates, False
    return units


_LEVEL_SUBJECT = re.compile(
    r"^\s*(?:(?:第\s*)?[一二三四五六七八九1-9]\s*级\s*目\s*录(?:条目|项|项目)?"
    r"|目\s*录\s*(?:第\s*)?[一二三四五六七八九1-9]\s*级(?:条目|项|标题)?"
    r"|TOC\s*(?:level\s*)?[1-9]\b)", re.I,
)
_DIRECTORY_FOLIO = re.compile(r"^(?:目\s*录(?:中|内|条目|项)?(?:的)?\s*页码|目录.*标题与页码)")
_POSITIONED_FOLIO = re.compile(
    r"页码\s*(?:位于|置于|置|排在|设在|在)\s*(?:页面|纸张)?(?:底端|底部|页脚)"
    r"\s*(?:居中(?:位置)?|居右|居左|左侧|右侧)?\s*[，,]\s*(?:采用|使用|用|字体为)?\s*"
    r"(?:Times\s+New\s+Roman|Arial|Calibri|Cambria|Courier\s+New|宋体|黑体|仿宋|楷体)"
    r"\s*[，,]?\s*(?:字号(?:为)?\s*)?(?:小?[一二三四五六]号|[0-9]+(?:\.[0-9]+)?\s*(?:pt|磅))"
    r"(?:字|字体)?\s*(?:居中(?:书写|对齐)?|左对齐|右对齐)?[。.]?", re.I,
)
_BODY_LABEL = re.compile(
    r"\s*(?:[（(][一二三四五六七八九十百\d]+[）)]\s*)?"
    r"(?:正文(?:内容|文字|格式)?|论文段落的文字|引言|绪论|附录正文)(?:样式|格式)?\s*[:：]?\s*"
)


def toc_level_subject(text: str) -> bool:
    """A named directory level cannot authorize one role-wide font or indent."""
    return bool(_LEVEL_SUBJECT.match(text))


def _ambiguous_folio_position(text: str) -> bool:
    if not re.match(r"^页码", text):
        return False
    directions = [r"居中", r"居左|左对齐|左侧", r"居右|右对齐|右侧"]
    return (bool(re.search(r"页码.*?(?:不|无需|不得|禁止|避免|不应).*?(?:居中|居左|居右|左对齐|右对齐|底端|顶部)", text))
            or sum(bool(re.search(p, text)) for p in directions) > 1)


def _split_style_scope(text: str, clause: dict[str, Any] | None) -> tuple[str, str] | None:
    """Withhold a whole-role write when splitting removed a local restriction."""
    raw = str((clause or {}).get("text") or text)
    if is_paper_spacing_candidate(raw):
        # The source-bound compiler owns all four properties as one conjunction.
        return "page", "纸型、常规行距和目录例外须以完整原文联合核验，不能拆给附近的段落。"
    if re.match(r"^(?:论文)?(?:中文|英文)?副(?:标题|题目)", text):
        return "unknown", "副标题须独立绑定，不能据此设置主标题或章节标题。"
    before, marker, after = text.partition("副标题")
    if (marker and re.search(r"题目|标题|主题名", before)
            and parse_properties(before) and parse_properties(after)):
        return "unknown", "主标题和副标题各自有格式，须分别绑定可见位置。"
    if re.search(r"标题\s*下(?:方|面)?[^。；;]*?(?:为|打印|书写|列出)[^。；;]*?(?:内容|正文)", text):
        return "unknown", "标题下方的内容须单独绑定，不能改写标题样式。"

    span = _local_source_range(clause) if clause else None
    lead = re.split(r"[。！？!?\n]", span[0][:span[1]])[-1] if span else ""
    if re.match(r"作者姓名", text) and re.search(r"段尾|文末|落款|署名处", lead):
        return "unknown", "段尾署名须绑定局部位置，不能改写全局作者样式。"

    # A parity or start marker can live in a sibling clause. Unnamed font
    # fragments following it cannot be attributed to the named starting region.
    sentence = lead + raw
    stories = re.findall(r"页[眉脚]", sentence)
    if not stories:
        return None
    restricted = re.search(r"[单双奇偶](?:数)?页|首页|(?:从|自)[^；;]{1,24}(?:开始|起)", sentence)
    fragment = re.match(
        r"^(?:(?:中文|汉语|英文|西文|英语|数字)(?!摘要|标题|题目|作者)|"
        r"字体|字号|宋体|黑体|楷体|仿宋|Times\s+New\s+Roman|Arial|小?[一二三四五六]号)", text, re.I,
    )
    if (restricted and re.search(r"页[眉脚]", text)) or (fragment and re.search(r"页[眉脚]", lead)):
        role = {"页眉": "header", "页脚": "footer"}[stories[0]] if len(set(stories)) == 1 else "unknown"
        return role, "页眉或页脚的范围和分段字体须联合核验，不能扩展到整篇或起始章节。"
    return None


def _local_guide_scope(text: str, clause: dict[str, Any] | None = None) -> tuple[str, str] | None:
    scoped = _split_style_scope(text, clause)
    if scoped:
        return scoped
    if _ambiguous_folio_position(text):
        return "page", "页码位置含否定或互相冲突的指示，须单独复核。"
    if toc_level_subject(text):
        return "toc", "目录层级须逐级绑定原文和模板，不能将单级声明套用到整张目录。"
    if _DIRECTORY_FOLIO.search(text):
        return "toc", "目录内页码须按条目核验，不能作为全局页脚或目录全文的样式。"
    if re.search(r"续表|续图", text):
        return "unknown", "续排标识和重复表头须按局部结构核验，不能作为全局段落样式。"
    return None


def identify_role(text: str, *, clause: dict[str, Any] | None = None) -> tuple[str | None, list[str]]:
    local = _local_guide_scope(text, clause)
    if local:
        return None, [local[0]]
    primary = re.match(r"^(?:论文)?(中文|英文)主(?:题目|标题)\s*(?:为|采用|使用|用|[:：])", text)
    if primary and not re.search(r"副标题|副题目|否定|不得|禁用|不(?:应|可|能|用|采用)|可选", text):
        role = "thesis_title_zh" if primary[1] == "中文" else "thesis_title_en"
        return role, [role]
    label = re.match(r"^([\u3400-\u9fff]{2})[两二]字(?:以|用|采用|使用|居中)", text)
    if label:
        from role_registry import role_names, style_aliases
        matches = [r for r in role_names() if r.startswith("heading_")
                   and label[1] + "标题" in style_aliases(r)]
        if len(matches) == 1:
            return matches[0], matches
    if re.match(r"^数学表达式[，,：:]?(?:应|须|需)?(?:在文中)?(?:另起一行|单独成行)", text):
        return "equation", ["equation"]
    # Heading words inside a dynamic-header description are field references,
    # not a new heading-format requirement.
    if "页眉" in text:
        return "header", ["header"]
    # Formatting immediately describing a page number belongs to the footer,
    # not to an unknown paragraph role.
    if (_POSITIONED_FOLIO.fullmatch(text.strip())
            or re.match(r"^页码.*?(?:字体|字号|数字两侧|修饰线)", text)
            and not re.search(r"顶端|顶部|不得|禁止|不应", text)):
        return "footer", ["footer"]
    scoped = _front_matter_style_roles(text, clause)
    if scoped:
        return (scoped[0] if len(scoped) == 1 else None), scoped
    focus = _style_continuation_subject(clause, text) if clause else text
    if focus != text:
        # “正文文本” is an outline value here. Use no nearby heading or
        # standalone body fallback when the same-sentence subject is unknown.
        for role, subject in (
            ("toc_title", r"(?:目录标题|目录[两二]字|[“\"]目录[”\"])"),
            ("bibliography_entry", r"参考文献(?:条目|内容|正文)"),
            ("body_text", r"(?:正文(?:内容|文字)?|论文段落的文字|主体文字)"),
        ):
            if re.match(subject, focus.strip()):
                return role, [role]
        return None, ["unknown"]
    for role, pattern in ROLE_PATTERNS:
        if re.search(pattern, text, re.I):
            return role, [role]
    # A standalone document-wide Latin-font statement is executable for every
    # textual role. Explicit roles above (for example 正文…英文…) take priority.
    if compile_document_latin_font(text):
        return "all_text", ["all_text"]
    if (re.search(r"(?:全文|论文中出现英文|论文中的?西文|所有英文|英文字母|阿拉伯数字).*(?:Times\s+New\s+Roman)", text, re.I)
            and not re.search(r"(?:英文题目|英文摘要|英文关键词|页码|页眉|页脚)", text, re.I)):
        return "all_text", ["all_text"]
    for token, roles in AMBIGUOUS_ROLES.items():
        if token in text:
            return None, roles
    return None, []


def infer_role_from_context(clause: dict[str, Any], text: str) -> str | None:
    """Resolve only high-confidence role omissions created by clause splitting.

    Word templates frequently put a semantic label in one paragraph/fragment
    and its formatting instruction in the next. These rules use nearby source
    evidence and explicit numbering syntax; they do not guess among arbitrary
    body styles.
    """
    prior = clause.get("context_before", [])[-2:]
    for i in range(len(prior) - 1, -1, -1):
        if _FRONT_MATTER_HEADING.fullmatch(prior[i]):
            prior = prior[i:]
            break
    before = " ".join(prior)
    # For front-cover/title-page fragments, the next section's abstract
    # heading must not bind the current typography to an abstract role.
    # Keep same-section context and leave the other role fallbacks unchanged.
    following = clause.get("context_after", [])[:2]
    for i, fragment in enumerate(following):
        if _FRONT_MATTER_HEADING.fullmatch(fragment):
            following = following[:i]
            break
    if any(re.fullmatch(r"\s*(?:[（(][一二三四五六七八九十百\d]+[）)]\s*)?(?:封面|外封面|扉页|内封面)\s*", p) for p in prior):
        for i, fragment in enumerate(following):
            if re.match(r"^\s*(?:[（(][一二三四五六七八九十百\d]+[）)]|第[一二三四五六七八九十百\d]+[章节篇部])\s*\S", fragment):
                following = following[:i]
                break
    after = " ".join(following)
    source_full = clause.get("source_text_full", "")
    context = f"{before} {source_full} {after}"
    if re.match(r"^第?[一二三四五六七八九十\d]+章(?:\s|　|题目)", text):
        return "heading_1"
    if re.match(r"^\d+\.\d+\.\d+(?:\s|　)", text):
        return "heading_3"
    if re.match(r"^\d+\.\d+(?:\s|　)", text):
        return "heading_2"
    if _local_guide_scope(text, clause):
        return None
    if (prior and re.fullmatch(r"\s*(?:页码|页脚)(?:格式|样式)?\s*[:：]?\s*", prior[-1])
            and re.match(r"^(?:采用|使用|字体|字号|宋体|黑体|楷体|仿宋|Times\s+New\s+Roman|Arial|小?[一二三四五六]号)", text, re.I)
            and not re.search(r"页码|目录|正文|标题|摘要|表格|表头|图表", text)
            and parse_properties(text)):
        return "footer"
    if re.search(r"(?:英文摘要|ABSTRACT|Abstract)", context, re.I):
        if re.search(r"题目|标题|题头|居中", text):
            return "abstract_title_en"
        if re.search(r"摘要内容|Times\s+New\s+Roman|段落", text, re.I):
            return "abstract_body_en"
    if re.search(r"(?:中文摘要|摘\s*要)", context):
        if re.search(r"题目|标题|题头|居中", text):
            return "abstract_title_zh"
        if re.search(r"摘要内容|宋体|段落|首行缩进|行距", text):
            return "abstract_body_zh"
    if re.search(r"目录", context) and re.search(r"(?:其他内容|宋体|行距|段前|段后)", text):
        return "toc"
    if ((prior and _BODY_LABEL.fullmatch(prior[-1])
         or re.match(r"^\s*(?:论文段落的文字|正文(?:内容|文字)?|引言|绪论|附录正文)", source_full))
            and re.search(r"(?:宋体|首行缩进|行距|段前|段后|两端对齐)", text)):
        return "body_text"
    if (clause.get("source_kind") == "textbox" and re.search(r"研究生姓名", context)
            and re.search(r"(?:仿宋|字号|磅|行距|段前|段后)", text)):
        return "cover_field_value"
    return None


def _front_matter_roman_numbering(text: str) -> bool:
    if not re.search(r"前置|摘要|目录|\bfront[- ]matter\b", text, re.I):
        return False
    # “Roman” as part of a font name must never become a page-number scheme.
    # Retain legacy “页码用 Roman” only when the numbering subject is explicit.
    return bool(re.search(
        r"罗马数字|\broman\s+numerals?\b|"
        r"(?:页码|\bpage\s+number(?:s|ing)?\b)\s*(?:采用|使用|用|为|[:：]|uses?\b|in\b)?"
        r"\s*(?:[大小]写\s*)?roman\b", text, re.I,
    ))


def _non_page_text(text: str) -> str:
    """Return only fragments that may describe paragraph-role formatting.

    Page-number clauses often contain role-like words such as ``正文`` or
    ``摘要`` and generic formatting words such as ``居中``.  Feeding those
    fragments to the paragraph parser creates false body/abstract rules.  Work
    at comma-level granularity so a mixed sentence can still carry both a page
    rule and a real paragraph rule.
    """
    page_only = re.compile(
        r"(?:\bA4\b|A4纸|横向|纵向|"
        r"(?:上|下|左|右)(?:页)?边距|装订线|"
        r"页眉(?:距(?:页边|边界|顶端))|页脚(?:距(?:页边|边界|底端))|"
        r"首页不同|首页(?:页眉页脚)?另设|奇偶页不同|"
        r"页码|\bpage\s+number(?:s|ing)?\b|"
        r"正文.*?(?:阿拉伯数字|decimal))",
        re.I,
    )
    fragments = [p.strip() for p in re.split(r"[，,；;]+", text) if p.strip()]
    # When a positional 页码 fragment explicitly owns the remainder of the
    # sentence, bare font/size fragments are still page-number requirements.
    # Do not let those fragments be relabelled as a nearby abstract or body.
    # An explicit new paragraph/style subject ends the inheritance.
    retained = []
    in_page_number_style = False
    for fragment in fragments:
        if in_page_number_style and re.match(r"^(?:中文摘要|英文摘要|Abstract|正文|标题|图题|表题)", fragment, re.I) and not re.search(r"页码|罗马数字|阿拉伯数字|decimal", fragment, re.I):
            in_page_number_style = False
            retained.append(fragment)
            continue
        if page_only.search(fragment) or _front_matter_roman_numbering(fragment):
            in_page_number_style = bool(re.search(r"^页码.{0,30}(?:底端|底部|顶端|顶部|页脚|页眉)", fragment))
            continue
        if in_page_number_style and re.match(
            r"^(?:(?:采用|使用|用|为)\s*)?(?:Times\s+New\s+Roman|Arial|Calibri|Cambria|Courier\s+New|宋体|黑体|楷体|仿宋|小?[初一二三四五六七八]号|\d+(?:\.\d+)?\s*(?:pt|磅)|居中(?:书写|对齐)?|字体为)",
            fragment, re.I,
        ):
            continue
        in_page_number_style = False
        retained.append(fragment)
    return "，".join(retained)


def _set_nested(out: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    cur = out
    for key in path[:-1]:
        cur = cur.setdefault(key, {})
    cur[path[-1]] = value


def parse_properties(text: str) -> dict[str, Any]:
    # Conditional clauses do not authorize a document-wide property. The
    # model/review path may preserve their scope; the deterministic parser
    # must not silently erase the condition and emit an unconditional rule.
    if re.search(
        r"(?:如果|若|假如|倘若|除非|只有在|仅当|如有|当.{0,24}时)|"
        r"\b(?:if|unless|only\s+if|when|provided\s+that)\b",
        text,
        re.I,
    ):
        return {}
    # Purely optional alternatives do not define a single required output
    # state. Keep them as source evidence instead of turning one allowed choice
    # into a mandatory document-wide style.
    if re.search(r"(?:内容|文字|字体|字形)?可用(?:宋体|黑体|楷体|仿宋|斜体|正体)", text) \
            and not re.search(r"(?:必须|应当|一律|统一|不得)", text):
        return {}
    out: dict[str, Any] = {}
    # Match affirmative text-color clauses only. A black border, optional
    # choice, or exception cannot grant permission to replace text colors.
    if (not re.search(r"不要求|无需|无须|不限|例外|除外|不必|可选|可用|不作要求", text)
            and any(re.search(BLACK_TEXT_DECLARATION + r"\s*$", fragment)
                    for fragment in re.split(r"[，,；;。]", text))):
        _set_nested(out, ("font", "color"), "000000")
    # Fonts: explicit script qualifiers win; otherwise Chinese named fonts are CJK.
    for zh, canonical in FONT_NAMES.items():
        negated_font = re.search(
            rf"(?:不得|不准|不能|不可|不应|不宜|不要|禁止|避免|不使用|不采用|不选用)"
            rf".{{0,12}}{re.escape(zh)}|{re.escape(zh)}"
            rf".{{0,12}}(?:不得|不准|不能|不可|不应|不宜|禁止|不适用)",
            text,
        )
        if zh in text and not negated_font:
            _set_nested(out, ("font", "cjk"), canonical)
    latin = re.search(r"(Times\s+New\s+Roman|Arial|Calibri|Cambria|Courier\s+New)", text, re.I)
    if latin:
        _set_nested(out, ("font", "latin"), " ".join(w.capitalize() if w.lower() != "new" else "New" for w in latin.group(1).split()))
        if latin.group(1).lower().startswith("times"):
            out["font"]["latin"] = "Times New Roman"
    sizes = "|".join(sorted(map(re.escape, SIZE_PT), key=len, reverse=True))
    # When the text contains "标题" (title/heading), prefer the font size
    # after "标题" over the font size before "标题".  This handles combined
    # clauses such as "英文：Times New Roman，五号标题：黑体三号加粗居中"
    # where "五号" is the header font size and "三号" is the title font size.
    if "标题" in text:
        after_title = text.split("标题")[-1]
        m = re.search(rf"(?<![大小])({sizes})(?:字|字体|字号)?", after_title)
        if m is None:
            m = re.search(rf"(?<![大小])({sizes})(?:字|字体|字号)?", text)
    else:
        m = re.search(rf"(?<![大小])({sizes})(?:字|字体|字号)?", text)
    if m:
        # Chinese size names are ordinary language too (for example, 天宫二号).
        # Accept them only when the surrounding clause carries an explicit
        # formatting cue.  Named fonts count as a cue, so common requirements
        # such as “正文二号黑体” remain executable.
        size_context = re.compile(
            r"(?:字号|字体|字[体号]?|宋体|黑体|楷体|仿宋|微软雅黑|方正小标宋|"
            r"Times\s+New\s+Roman|Arial|Calibri|Cambria|Courier\s+New|"
            r"加粗|粗体|斜体|居中|对齐|行距|段前|段后|标题|正文|摘要|关键词|"
            r"页眉|页脚|目录|图题|图名|表题|表名|参考文献)",
            re.I,
        )
        if size_context.search(text):
            _set_nested(out, ("font", "size_pt"), SIZE_PT[m.group(1)])
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:磅|pt)(?:字|字体|字号)?", text, re.I)
        if (m and not re.search(r"(?:行距|固定值|首行缩进|段前|段后|页边距|边距|距).*?" + re.escape(m.group(0)), text)
                and not re.search(re.escape(m.group(0)) + r"\s*(?:文武线|武文线|线粗|边线|横线)", text)
                and not re.search(r"(?:线粗|边线|横线).*?" + re.escape(m.group(0)), text)):
            _set_nested(out, ("font", "size_pt"), float(m.group(1)))
    if re.search(r"不加粗|非粗体|无需加粗", text): _set_nested(out, ("font", "bold"), False)
    elif re.search(r"加粗|粗体", text): _set_nested(out, ("font", "bold"), True)
    # Quantity symbols, unit symbols, variables and similar mathematical tokens
    # are inline semantic conventions. They must not be promoted to a paragraph-
    # wide equation/body font style by the deterministic role formatter.
    inline_symbol_rule = re.search(r"(?:量|单位|变量|矢量|向量|矩阵|符号).*?(?:正体|斜体)", text)
    if not inline_symbol_rule:
        if re.search(r"正体|不倾斜|不斜体|非斜体", text): _set_nested(out, ("font", "italic"), False)
        elif re.search(r"斜体", text): _set_nested(out, ("font", "italic"), True)
    aligns = [("center", r"居中"), ("justify", r"两端对齐"), ("distributed", r"分散对齐"), ("left", r"左对齐|靠左"), ("right", r"右对齐|靠右")]
    for val, pat in aligns:
        if re.search(pat, text): _set_nested(out, ("paragraph", "alignment"), val); break
    m = re.search(r"首行缩进\s*(\d+(?:\.\d+)?)\s*(?:个)?(?:汉字|字符|字)", text)
    if m: _set_nested(out, ("paragraph", "first_line_indent_chars"), float(m.group(1)))
    m = re.search(r"首行缩进\s*(\d+(?:\.\d+)?)\s*(?:磅|pt)", text, re.I)
    if m: _set_nested(out, ("paragraph", "first_line_indent_pt"), float(m.group(1)))
    if re.search(r"无缩进|不缩进|取消缩进", text):
        for indent_key in ("first_line_indent_pt", "left_indent_pt", "right_indent_pt"):
            _set_nested(out, ("paragraph", indent_key), 0.0)
    cn_num = {"一": 1.0, "二": 2.0, "半": .5}

    def line_count(token: str) -> float:
        return cn_num.get(token, float(token) if re.fullmatch(r"\d+(?:\.\d+)?", token) else 0.0)

    for label, key in (("段前", "space_before"), ("段后", "space_after")):
        m = re.search(label + r"(?:各|均)?(?:空|为|设置为)?\s*([一二半]|\d+(?:\.\d+)?)\s*行", text)
        if m: _set_nested(out, ("paragraph", key + "_lines"), line_count(m.group(1)))
        m = re.search(label + r"(?:各|均)?(?:空|为|设置为)?\s*(\d+(?:\.\d+)?)\s*(?:磅|pt)", text, re.I)
        if m: _set_nested(out, ("paragraph", key + "_pt"), float(m.group(1)))
    # A compact shared-point declaration omits punctuation and the word
    # "各" in common templates ("段前段后0磅").  Bind the shared value to both
    # properties only when one value directly follows the paired labels;
    # separate values remain governed by the label-specific expressions above.
    m = re.search(
        r"段前\s*(?:[、,，和及]\s*)?段后(?:各|均)?(?:空|为|设置为)?\s*"
        r"(\d+(?:\.\d+)?)\s*(?:磅|pt)",
        text, re.I,
    )
    if m:
        value = float(m.group(1))
        _set_nested(out, ("paragraph", "space_before_pt"), value)
        _set_nested(out, ("paragraph", "space_after_pt"), value)
    # Combined expression: 段前、段后各空一行
    m = re.search(r"段前[、,，和及]\s*段后(?:各|均)?空?\s*([一二半]|\d+(?:\.\d+)?)\s*行", text)
    if m:
        val = line_count(m.group(1))
        _set_nested(out, ("paragraph", "space_before_lines"), val); _set_nested(out, ("paragraph", "space_after_lines"), val)
    paragraph = out.get("paragraph", {})
    if {"space_before_lines", "space_after_lines"} & set(paragraph):
        size = out.get("font", {}).get("size_pt")
        if size is not None:
            paragraph["spacing_line_height_pt"] = float(size)
    # Some school guides omit the word “固定值” and write the direct form
    # “行距16磅”.  Keep this narrow so a font-size clause such as “正文14磅”
    # cannot be mistaken for paragraph line spacing.
    m = re.search(r"行距(?:为|采用|设置为)?\s*(\d+(?:\.\d+)?)\s*(?:磅|pt)", text, re.I)
    if m: _set_nested(out, ("paragraph", "line_spacing"), {"type": "exact", "value": float(m.group(1)), "unit": "pt"})
    m = re.search(r"(?:行距(?:为|采用|设置为)?\s*)?固定值\s*(\d+(?:\.\d+)?)\s*(?:磅|pt)", text, re.I)
    if m: _set_nested(out, ("paragraph", "line_spacing"), {"type": "exact", "value": float(m.group(1)), "unit": "pt"})
    m = re.search(r"(?:行距(?:为|采用|设置为)?\s*)?(\d+(?:\.\d+)?)\s*倍行距", text)
    if m: _set_nested(out, ("paragraph", "line_spacing"), {"type": "multiple", "value": float(m.group(1)), "unit": "multiple"})
    if re.search(r"单倍行距", text): _set_nested(out, ("paragraph", "line_spacing"), {"type": "single", "value": 1, "unit": "multiple"})
    if re.search(r"1\.5倍行距|一点五倍行距", text): _set_nested(out, ("paragraph", "line_spacing"), {"type": "one_point_five", "value": 1.5, "unit": "multiple"})
    if re.search(r"双倍行距|两倍行距", text): _set_nested(out, ("paragraph", "line_spacing"), {"type": "double", "value": 2, "unit": "multiple"})
    page_break = r"另起一页|(?<!部)分页|新页开始"
    if re.search(r"(?:无需|不|不得)(?:" + page_break + r")", text): _set_nested(out, ("paragraph", "page_break_before"), False)
    elif re.search(page_break, text): _set_nested(out, ("paragraph", "page_break_before"), True)
    if re.search(r"图(?:题|名|注).*?(?:图下|下方)|置于图下", text): out["position"] = "below"
    if re.search(r"图(?:题|名|注).*?(?:图上|上方)|置于图上", text): out["position"] = "above"
    if re.search(r"表(?:题|名|注).*?(?:表上|上方)|置于表上", text): out["position"] = "above"
    if re.search(r"表(?:题|名|注).*?(?:表下|下方)|置于表下", text): out["position"] = "below"
    left = re.search(r"(?:页眉)?左(?:侧|边)?(?:固定文字)?(?:为|是|：|:)\s*([^，,；;。]+)", text)
    if left:
        out.setdefault("header_content", {})["left_text"] = left.group(1).strip(" “\"”")
    if re.search(r"右(?:侧|边)?.*?(?:当前)?(?:一级标题|章标题)|STYLEREF", text, re.I):
        out.setdefault("header_content", {})["right_field"] = "styleref_heading_1"
    border = re.search(r"(\d+(?:\.\d+)?)\s*(?:磅|pt)?\s*(文武线|武文线)", text, re.I)
    if border:
        out["bottom_border"] = {"style": "thin_thick" if border.group(2) == "文武线" else "thick_thin",
                                "width_pt": float(border.group(1)), "space_pt": 0, "color": "000000"}
    # Require the explicit words 形式/格式. Generic prose such as “编号后跟
    # （续）” describes continuation tables, not a numbering template.
    m = re.search(r"编号(?:形式|格式)(?:为|采用)?[“\"]?([^”\"，。；;]+)[”\"]?", text)
    if m:
        example = m.group(1).strip()
        fmt = example
        if re.search(r"第[一二三四五六七八九十]+章", example): fmt = "第{chapter_cn}章"
        elif re.search(r"第\d+章", example): fmt = "第{chapter}章"
        _set_nested(out, ("numbering", "format"), fmt)
        _set_nested(out, ("numbering", "style"), "chinese" if "chapter_cn" in fmt else "decimal")
    return out


def parse_page_properties(text: str) -> dict[str, Any]:
    """Parse page/section properties that do not belong to a paragraph role."""
    out: dict[str, Any] = {}
    if re.search(r"\bA4\b|A4纸", text, re.I):
        out["size"] = "A4"
    if re.search(r"横向", text): out["orientation"] = "landscape"
    if re.search(r"纵向", text): out["orientation"] = "portrait"
    labels = {
        "top": r"上(?:页)?边距", "bottom": r"下(?:页)?边距",
        "left": r"左(?:页)?边距", "right": r"右(?:页)?边距",
        "header": r"页眉(?:距(?:页边|边界|顶端))?", "footer": r"页脚(?:距(?:页边|边界|底端))?",
        "gutter": r"装订线(?:宽度)?",
    }
    factors = {"cm": 72 / 2.54, "厘米": 72 / 2.54, "mm": 72 / 25.4, "毫米": 72 / 25.4,
               "pt": 1, "磅": 1, "inch": 72, "in": 72, "英寸": 72}
    for key, label in labels.items():
        m = re.search(label + r"(?:为|是|设置为|：|:)?\s*(\d+(?:\.\d+)?)\s*(cm|厘米|mm|毫米|pt|磅|inch|in|英寸)", text, re.I)
        if m:
            out.setdefault("margins_pt", {})[key] = round(float(m.group(1)) * factors[m.group(2).lower()], 3)
    if re.search(r"首页不同|首页(?:页眉页脚)?另设", text): out["different_first_page"] = True
    if re.search(r"奇偶页不同|奇数页.*偶数页.*不同", text): out["different_odd_even"] = True
    toc_listing = (toc_level_subject(text) or _ambiguous_folio_position(text)
                   or _DIRECTORY_FOLIO.search(text) or re.search(r"目录.*?(?:页码右对齐|页码.*连接)", text))
    if not toc_listing and not re.search(r"页码.*(?:不|无需|不得)居中", text) and re.search(r"页码.*居中", text):
        out.setdefault("page_number", {})["alignment"] = "center"
    if not toc_listing and re.search(r"页码.*(?:右对齐|右侧)", text): out.setdefault("page_number", {})["alignment"] = "right"
    if not toc_listing and re.search(r"页码.*(?:左对齐|左侧)", text): out.setdefault("page_number", {})["alignment"] = "left"
    if _front_matter_roman_numbering(text):
        out.setdefault("page_number", {})["front_matter_format"] = "roman"
    if re.search(r"正文", text) and re.search(r"阿拉伯数字|decimal", text, re.I):
        out.setdefault("page_number", {})["body_format"] = "decimal"
    return out


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    conflicts = []
    for key, val in src.items():
        if key in dst and isinstance(dst[key], dict) and isinstance(val, dict):
            for sub, old, new in _deep_merge(dst[key], val): conflicts.append((f"{key}.{sub}", old, new))
        elif key in dst and dst[key] != val:
            conflicts.append((key, dst[key], val))
        else:
            dst[key] = copy.deepcopy(val)
    return conflicts


def _deep_overlay(dst: dict[str, Any], src: dict[str, Any]) -> None:
    """Overlay ``src`` on ``dst`` while preserving unrelated nested values."""
    for key, value in src.items():
        if key in dst and isinstance(dst[key], dict) and isinstance(value, dict):
            _deep_overlay(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)


def _merge_scoped_projection(
    dst: dict[str, Any], src: dict[str, Any], *, path: str = "",
    prefer_incoming: bool = False,
) -> list[tuple[str, Any, Any]]:
    """Merge clause-scoped top-level projections without list first-wins loss.

    ``prefer_incoming`` is used only when applying an accepted LLM projection
    over the deterministic baseline.  The in-memory LLM projection itself
    remains first-value-wins for scalar disagreements and records the
    disagreement as an audit finding; keyed collections are still unioned in
    both modes.
    """
    conflicts: list[tuple[str, Any, Any]] = []

    def list_key(value: Any) -> str | None:
        if not isinstance(value, dict):
            return None
        for key in ("id", "object_type"):
            if isinstance(value.get(key), str) and value[key].strip():
                return key
        return None

    def merge_value(target: dict[str, Any], incoming: dict[str, Any], prefix: str) -> None:
        for key, value in incoming.items():
            current_path = f"{prefix}.{key}" if prefix else key
            if key not in target:
                target[key] = copy.deepcopy(value)
                continue
            old = target[key]
            if isinstance(old, dict) and isinstance(value, dict):
                merge_value(old, value, current_path)
                continue
            if isinstance(old, list) and isinstance(value, list):
                list_items = [*old, *value]
                if list_items and all(
                    isinstance(item, dict) and list_key(item) for item in list_items
                ):
                    key_name = next((list_key(item) for item in list_items), None)
                    index = {
                        item.get(key_name): item for item in old
                        if isinstance(item, dict) and key_name and item.get(key_name) is not None
                    }
                    for candidate in value:
                        candidate_key = candidate.get(key_name) if isinstance(candidate, dict) and key_name else None
                        if candidate_key is None or candidate_key not in index:
                            old.append(copy.deepcopy(candidate))
                        else:
                            merge_value(index[candidate_key], candidate, f"{current_path}[{candidate_key}]")
                    continue
                if old != value:
                    conflicts.append((current_path, copy.deepcopy(old), copy.deepcopy(value)))
                    if prefer_incoming:
                        target[key] = copy.deepcopy(value)
                        continue
                for candidate in value:
                    if candidate not in old:
                        old.append(copy.deepcopy(candidate))
                continue
            if old != value:
                # A neutral placeholder is not an authoritative institution
                # value.  A later evidence-bound concrete value may replace it.
                if current_path.endswith("institution") and str(old).strip() in {"——", "--"} and str(value).strip():
                    target[key] = copy.deepcopy(value)
                elif current_path.endswith("institution") and str(value).strip() in {"——", "--"}:
                    continue
                else:
                    conflicts.append((current_path, copy.deepcopy(old), copy.deepcopy(value)))
                    if prefer_incoming:
                        target[key] = copy.deepcopy(value)

    merge_value(dst, src, path)
    return conflicts


def _merge_document_structure_projection(
    dst: dict[str, Any], src: dict[str, Any], *, prefer_incoming: bool = False,
) -> list[tuple[str, Any, Any]]:
    """Conjoin required-role subsets without changing ordered-list semantics."""
    remaining = copy.deepcopy(src)
    incoming = remaining.get("required_roles")
    existing = dst.get("required_roles", [])
    if (isinstance(incoming, list) and isinstance(existing, list)
            and all(isinstance(role, str) for role in [*existing, *incoming])):
        dst["required_roles"] = list(dict.fromkeys([*existing, *incoming]))
        remaining.pop("required_roles")
    return _merge_scoped_projection(dst, remaining, prefer_incoming=prefer_incoming)


def _merge_cover_projection(
    dst: dict[str, Any], src: dict[str, Any], *, prefer_incoming: bool = False,
) -> list[tuple[str, Any, Any]]:
    """Merge one canonical cover projection without inventing field order.

    A complete host response may contain several clause-scoped ``cover``
    requirements.  Their local ``order`` values describe different regions or
    variants; they are not a license to concatenate those lists into one
    global cover.  Keep the first materializable field definition for the
    shared projection, record conflicting variants, and retain the complete
    clause-scoped requirements separately.  In particular, never append a new
    field whose order is already occupied by another field and never silently
    renumber it.
    """
    conflicts: list[tuple[str, Any, Any]] = []

    def merge_ordered_fields(
        target: dict[str, Any], incoming: list[Any], target_key: str, path: str,
    ) -> None:
        existing = target.setdefault(target_key, [])
        if not isinstance(existing, list):
            conflicts.append((path, copy.deepcopy(existing), copy.deepcopy(incoming)))
            if not prefer_incoming:
                return
            existing = []
            target[target_key] = existing

        by_id = {
            item.get("id"): item for item in existing
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        order_to_id = {
            item.get("order"): item.get("id") for item in existing
            if isinstance(item, dict) and item.get("order") is not None
        }
        for candidate in incoming:
            if not isinstance(candidate, dict):
                conflicts.append((f"{path}[]", "object", copy.deepcopy(candidate)))
                continue
            field_id = candidate.get("id")
            if not isinstance(field_id, str) or not field_id:
                conflicts.append((f"{path}[].id", "nonempty id", copy.deepcopy(field_id)))
                continue
            current = by_id.get(field_id)
            if current is None:
                order = candidate.get("order")
                owner = order_to_id.get(order)
                if owner is not None and owner != field_id:
                    # The requirement-level record remains intact.  The shared
                    # cover cannot choose between two local layouts safely.
                    conflicts.append((
                        f"{path}.order[{order}]", owner, field_id,
                    ))
                    continue
                current = copy.deepcopy(candidate)
                existing.append(current)
                by_id[field_id] = current
                order_to_id[order] = field_id
                continue

            for key, value in candidate.items():
                if key == "order":
                    old_order = current.get(key)
                    new_order = value
                    if old_order == new_order:
                        continue
                    owner = order_to_id.get(new_order)
                    if owner is not None and owner != field_id:
                        conflicts.append((
                            f"{path}[{field_id}].order", old_order, new_order,
                        ))
                        continue
                    conflicts.append((
                        f"{path}[{field_id}].order", old_order, new_order,
                    ))
                    if prefer_incoming:
                        order_to_id.pop(old_order, None)
                        current[key] = copy.deepcopy(new_order)
                        order_to_id[new_order] = field_id
                    continue
                old_value = current.get(key)
                if old_value == value:
                    continue
                conflicts.append((
                    f"{path}[{field_id}].{key}",
                    copy.deepcopy(old_value), copy.deepcopy(value),
                ))
                if prefer_incoming:
                    current[key] = copy.deepcopy(value)

    for key, value in src.items():
        if key == "fields":
            if isinstance(value, list):
                merge_ordered_fields(dst, value, "fields", "fields")
            else:
                conflicts.append(("fields", copy.deepcopy(dst.get(key)), copy.deepcopy(value)))
            continue
        if key == "non_public_administration":
            if not isinstance(value, dict):
                conflicts.append((key, copy.deepcopy(dst.get(key)), copy.deepcopy(value)))
                continue
            target_admin = dst.setdefault(key, {})
            if not isinstance(target_admin, dict):
                conflicts.append((key, copy.deepcopy(target_admin), copy.deepcopy(value)))
                if not prefer_incoming:
                    continue
                target_admin = {}
                dst[key] = target_admin
            incoming_admin_fields = value.get("fields")
            existing_admin_fields = target_admin.get("fields")
            if isinstance(incoming_admin_fields, list):
                if not isinstance(existing_admin_fields, list) or not existing_admin_fields:
                    target_admin["fields"] = copy.deepcopy(incoming_admin_fields)
                else:
                    existing_ids = {
                        item.get("id") for item in existing_admin_fields
                        if isinstance(item, dict) and isinstance(item.get("id"), str)
                    }
                    incoming_ids = {
                        item.get("id") for item in incoming_admin_fields
                        if isinstance(item, dict) and isinstance(item.get("id"), str)
                    }
                    # A later source region can provide the complete
                    # non-public table after an earlier fragment exposed only
                    # one or two fields.  Prefer the complete variant as one
                    # atomic layout; unioning the two local order spaces can
                    # create an invalid half-range (for example start without
                    # until).  The clause-scoped requirements still preserve
                    # both source regions for audit.
                    if incoming_ids > existing_ids:
                        conflicts.append((
                            f"{key}.fields.variant", copy.deepcopy(existing_admin_fields),
                            copy.deepcopy(incoming_admin_fields),
                        ))
                        target_admin["fields"] = copy.deepcopy(incoming_admin_fields)
                    else:
                        merge_ordered_fields(
                            target_admin, incoming_admin_fields, "fields", f"{key}.fields",
                        )
            for admin_key, admin_value in value.items():
                if admin_key == "fields":
                    if not isinstance(admin_value, list):
                        conflicts.append((f"{key}.fields", copy.deepcopy(target_admin.get(admin_key)), copy.deepcopy(admin_value)))
                    continue
                local_conflicts = _merge_scoped_projection(
                    target_admin, {admin_key: admin_value},
                    path=key, prefer_incoming=prefer_incoming,
                )
                conflicts.extend(local_conflicts)
            continue
        if key not in dst:
            dst[key] = copy.deepcopy(value)
            continue
        old_value = dst[key]
        if old_value == value:
            continue
        if key == "institution":
            old_text = str(old_value).strip()
            new_text = str(value).strip()
            if old_text in {"——", "--"} and new_text:
                dst[key] = copy.deepcopy(value)
                continue
            if new_text in {"——", "--"} and old_text:
                continue
        conflicts.append((key, copy.deepcopy(old_value), copy.deepcopy(value)))
        if prefer_incoming:
            dst[key] = copy.deepcopy(value)

    return conflicts


def _declaration_body_parts(item: dict[str, Any]) -> list[str]:
    """Return source-derived body paragraphs in their supplied order."""
    return declaration_body_parts(item)


def _declaration_has_fixed_text(item: dict[str, Any]) -> bool:
    if not isinstance(item, dict):
        return False
    props = item.get("properties") if item.get("role") == "declarations" else item
    if not isinstance(props, dict) or not isinstance(props.get("items"), list):
        return False
    return any(
        isinstance(candidate, dict)
        and (
            isinstance(candidate.get("heading"), str) and candidate.get("heading", "").strip()
            or _declaration_body_parts(candidate)
        )
        for candidate in props["items"]
    )


def _declaration_items_share_entity(existing: dict[str, Any], incoming: dict[str, Any]) -> bool:
    """Recognize a later fragment of an already identified declaration item."""
    existing_evidence = set(existing.get("source_evidence_ids") or [])
    incoming_evidence = set(incoming.get("source_evidence_ids") or [])
    if not existing_evidence & incoming_evidence:
        return False
    existing_body = {_normalized_exact_text(value) for value in _declaration_body_parts(existing)}
    incoming_body = {_normalized_exact_text(value) for value in _declaration_body_parts(incoming)}
    if existing_body & incoming_body:
        return True
    return not incoming.get("heading") and not incoming_body


def _append_unique_source_text(
    target: list[str], values: list[str],
) -> list[tuple[str, str]]:
    """Append byte-identical paragraphs; report normalization-only collisions."""
    conflicts: list[tuple[str, str]] = []
    for value in values:
        normalized = _normalized_exact_text(value)
        if not normalized:
            continue
        same_normalized = next(
            (prior for prior in target if _normalized_exact_text(prior) == normalized),
            None,
        )
        if same_normalized is not None:
            if same_normalized != value:
                conflicts.append((same_normalized, value))
            continue
        target.append(value)
    return conflicts


def _merge_declaration_item(
    existing: dict[str, Any], incoming: dict[str, Any], item_id: str,
) -> list[tuple[str, Any, Any]]:
    """Merge complementary declaration fragments for one semantic item.

    Heading/body fragments may arrive in separate host chunks.  Paragraphs and
    evidence IDs are additive, while two different non-empty headings or two
    different scalar body values remain a blocking conflict.
    """
    merged = copy.deepcopy(existing)
    conflicts: list[tuple[str, Any, Any]] = []
    for field in ("heading",):
        old = merged.get(field)
        new = incoming.get(field)
        if new is None:
            continue
        if old and new and old != new:
            conflicts.append((f"items[{item_id}].{field}", old, new))
        elif not old:
            merged[field] = copy.deepcopy(new)

    old_body = existing.get("body")
    new_body = incoming.get("body")
    if isinstance(old_body, str) and old_body.strip() and isinstance(new_body, str) and new_body.strip():
        if old_body != new_body:
            conflicts.append((f"items[{item_id}].body", old_body, new_body))

    body_parts = _declaration_body_parts(existing)
    for old_text, new_text in _append_unique_source_text(
        body_parts, _declaration_body_parts(incoming),
    ):
        conflicts.append((f"items[{item_id}].body_parts", old_text, new_text))
    if body_parts:
        merged.pop("body", None)
        merged["body_parts"] = body_parts

    for field in ("source_evidence_ids",):
        values = list(merged.get(field) or []) if isinstance(merged.get(field), list) else []
        incoming_values = incoming.get(field)
        if isinstance(incoming_values, list):
            for value in incoming_values:
                if isinstance(value, str) and value.strip() and value not in values:
                    values.append(value)
        if values:
            merged[field] = values

    old_placeholders = merged.get("signature_placeholders")
    new_placeholders = incoming.get("signature_placeholders")
    if isinstance(old_placeholders, list) and isinstance(new_placeholders, list):
        placeholders = copy.deepcopy(old_placeholders)
        for candidate in new_placeholders:
            if not isinstance(candidate, dict):
                placeholders.append(copy.deepcopy(candidate))
                continue
            role = candidate.get("role")
            same_role = next(
                (item for item in placeholders
                 if isinstance(item, dict) and role and item.get("role") == role),
                None,
            )
            if same_role is not None and same_role != candidate:
                conflicts.append((f"items[{item_id}].signature_placeholders[{role}]", same_role, candidate))
            elif candidate not in placeholders:
                placeholders.append(copy.deepcopy(candidate))
        merged["signature_placeholders"] = placeholders
    elif isinstance(new_placeholders, list):
        merged["signature_placeholders"] = copy.deepcopy(new_placeholders)

    known = {"id", "heading", "body", "body_parts", "source_evidence_ids", "signature_placeholders"}
    for key, value in incoming.items():
        if key in known:
            continue
        if key in merged and merged[key] != value:
            conflicts.append((f"items[{item_id}].{key}", merged[key], value))
        else:
            merged[key] = copy.deepcopy(value)
    existing.clear()
    existing.update(merged)
    return conflicts


def _merge_declaration_properties(
    dst: dict[str, Any], src: dict[str, Any],
) -> list[tuple[str, Any, Any]]:
    """Merge declaration properties by semantic item ID, not list position."""
    staged = copy.deepcopy(dst)
    conflicts: list[tuple[str, Any, Any]] = []
    for field in ("before_role",):
        old = staged.get(field)
        new = src.get(field)
        if new is None:
            continue
        if old and old != new:
            conflicts.append((field, old, new))
        elif not old:
            staged[field] = copy.deepcopy(new)

    incoming_items = src.get("items")
    if incoming_items is None:
        incoming_items = []
    if not isinstance(incoming_items, list):
        conflicts.append(("items", staged.get("items"), incoming_items))
    else:
        items = staged.get("items")
        if not isinstance(items, list):
            items = []
        by_id = {
            item.get("id"): item
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        seen_incoming: set[str] = set()
        for item in incoming_items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item.get("id", "").strip():
                conflicts.append(("items", items, item))
                continue
            item_id = item["id"].strip()
            if item_id in seen_incoming:
                conflicts.append((f"items[{item_id}]", "duplicate", item))
                continue
            seen_incoming.add(item_id)
            if item_id in by_id:
                conflicts.extend(_merge_declaration_item(by_id[item_id], item, item_id))
            else:
                related = next(
                    (candidate for candidate in items
                     if isinstance(candidate, dict)
                     and _declaration_items_share_entity(candidate, item)),
                    None,
                )
                if related is not None:
                    # Similar text from the same evidence under two different
                    # semantic IDs is a duplicate-ownership ambiguity. Do not
                    # silently alias the model's IDs or merge the source into
                    # whichever declaration happened to arrive first.
                    conflicts.append((
                        f"items[{item_id}].source_ownership",
                        related.get("id"),
                        item_id,
                    ))
                else:
                    copied = copy.deepcopy(item)
                    copied["id"] = item_id
                    items.append(copied)
                    by_id[item_id] = copied
        staged["items"] = items
    dst.clear()
    dst.update(staged)
    return conflicts


def _merge_role_group(roles: dict[str, Any], target_roles: tuple[str, ...],
                      props: dict[str, Any]) -> list[tuple[str, str, Any, Any]]:
    """Merge one semantic requirement into all normalized roles atomically."""
    staged = copy.deepcopy(roles)
    conflicts: list[tuple[str, str, Any, Any]] = []
    for target_role in target_roles:
        for prop, old, new in _deep_merge(staged.setdefault(target_role, {}), props):
            conflicts.append((target_role, prop, old, new))
    if not conflicts:
        roles.clear()
        roles.update(staged)
    return conflicts


def preserve_deterministic_source_scope_questions(
    primary_questions: list[dict[str, Any]],
    deterministic_questions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep source-bound scope diagnostics after semantic primary review.

    A complete model review may resolve prose meaning, but it cannot make a
    deterministic target observation or an unresolved structural anchor
    disappear from the human review ledger.
    """
    merged = [copy.deepcopy(item) for item in primary_questions if isinstance(item, dict)]
    by_clause = {
        str(item.get("clause_id")): item for item in merged
        if isinstance(item.get("clause_id"), str) and item.get("clause_id")
    }
    for diagnostic in deterministic_questions:
        if not isinstance(diagnostic, dict) or not (
            isinstance(diagnostic.get("source_scope_diagnosis"), dict)
            or isinstance(diagnostic.get("source_scope_resolution"), dict)
        ):
            continue
        clause_id = diagnostic.get("clause_id")
        existing = by_clause.get(str(clause_id)) if clause_id else None
        if existing is None:
            existing = copy.deepcopy(diagnostic)
            merged.append(existing)
            if clause_id:
                by_clause[str(clause_id)] = existing
        if isinstance(diagnostic.get("source_scope_resolution"), dict):
            existing["source_scope_resolution"] = copy.deepcopy(
                diagnostic["source_scope_resolution"]
            )
        if isinstance(diagnostic.get("source_scope_diagnosis"), dict):
            existing["source_scope_diagnosis"] = copy.deepcopy(
                diagnostic["source_scope_diagnosis"]
            )
        resolution = existing.get("source_scope_resolution")
        if (isinstance(resolution, dict)
                and resolution.get("target_status") == "target_absent"
                and resolution.get("rule_interpretation_status") == "resolved"):
            existing.pop("source_scope_diagnosis", None)
            existing["source_scope_question"] = diagnostic.get("question")
    for index, item in enumerate(merged, start=1):
        item["question_id"] = f"Q{index:04d}"
    return merged


def build_rule_result(
    source: Path, clauses: list[dict[str, Any]], *,
    target_clauses: list[dict[str, Any]] | None = None,
    official_template_evidence: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    roles: dict[str, Any] = {}; page: dict[str, Any] = {}; requirements = []; questions = []; conflicts = []
    content_instances: list[dict[str, Any]] = []
    scope_clauses = [*clauses, *(target_clauses or [])]
    clause_map = {
        clause.get("id"): clause for clause in scope_clauses
        if isinstance(clause, dict) and clause.get("id")
    }
    def style_units():
        for clause in clauses:
            page = parse_page_properties(clause["text"])
            # Retain a complete, local footer statement as well as its page
            # alignment. Mixed clauses still go through the fragment parser.
            text = clause["text"]
            if page and not _POSITIONED_FOLIO.fullmatch(text.strip()):
                text = _non_page_text(text)
            for index, unit in enumerate(_front_matter_style_units(text, clause)):
                yield clause, unit, page if index == 0 else {}

    for clause, (role_text, local_candidates, bound_label), page_props in style_units():
        # The exact whole-source compiler owns its complete recognized font
        # vocabulary; the broader style parser need not know every spelling.
        global_font = compile_document_latin_font(role_text)
        props = {"font": {"latin": global_font}} if global_font else parse_properties(role_text)
        if page_props:
            req = {"id": f"R{len(requirements)+1:05d}", "role": "page", "properties": page_props,
                   "evidence_ids": clause["evidence_ids"], "clause_ids": [str(clause["id"])],
                   "resolved_by": "rule", "confidence": .98,
                   "source_text": clause["text"]}
            for prop, old, new in _deep_merge(page, page_props):
                conflicts.append({"type": "requirement_conflict", "role": "page", "property": prop,
                                  "existing_value": old, "new_value": new, "requirement_id": req["id"],
                                  "evidence_ids": clause["evidence_ids"]})
            requirements.append(req)
        if not props:
            continue
        local_scope = _local_guide_scope(role_text, clause)
        if local_scope:
            candidate, reason = local_scope
            questions.append({
                "question_id": f"Q{len(questions)+1:04d}", "clause_id": clause["id"],
                "question": reason, "source_text": clause["text"],
                "candidate_roles": [candidate], "requires_clarification": True,
                "evidence_ids": clause["evidence_ids"],
                "context_before": clause["context_before"], "context_after": clause["context_after"],
            })
            continue
        if global_font:
            role, candidates = "all_text", ["all_text"]
        elif local_candidates is not None:
            candidates = local_candidates
            role = candidates[0] if len(candidates) == 1 else None
        else:
            role, candidates = identify_role(role_text, clause=clause)
        if role is None and not candidates:
            role = infer_role_from_context(clause, role_text)
            if role is not None:
                candidates = [role]
        # Shared keyword fonts apply to the values, not to printed labels.
        # Preserve the exact label clause for scoped review instead.
        printed_label = role in {"keywords_zh", "keywords_en"} and bound_label
        if role is None or printed_label:
            scope_diagnosis = None if printed_label else diagnose_source_scope_reference(clause, scope_clauses)
            questions.append({
                "question_id": f"Q{len(questions)+1:04d}", "clause_id": clause["id"],
                "question": (
                    "这条只规定了实际打印的关键词标签；须单独核对标签范围，不能套用到词值。"
                    if printed_label else (
                        "该格式要求所指的来源范围未能唯一绑定；请指定确切章节、段落或表格条目。"
                        if scope_diagnosis else "该格式要求对应哪个语义角色？"
                    )
                ), "source_text": clause["text"],
                "candidate_roles": candidates or ["unknown"], "evidence_ids": clause["evidence_ids"],
                "context_before": clause["context_before"], "context_after": clause["context_after"],
                **({"source_scope_diagnosis": scope_diagnosis} if scope_diagnosis else {}),
            })
            continue
        scope_diagnosis = diagnose_source_scope_reference(clause, scope_clauses)
        if role == "thesis_classified_index" and scope_diagnosis:
            template_range = resolve_template_range_target(
                clause,
                official_template_evidence=official_template_evidence,
                target_clauses=target_clauses,
            )
            target_status = template_range.get("target_status")
            questions.append({
                "question_id": f"Q{len(questions)+1:04d}",
                "clause_id": clause["id"],
                "question": (
                    "官方模板中的分类号、密级端点已绑定，但当前目标未观察到这些字段；"
                    "目标缺失状态仍未核验。"
                    if target_status == "target_absent"
                    else "分类号至密级的来源范围不能据当前材料安全应用；请补充可核验的官方模板锚点或目标结构。"
                ),
                "source_text": clause["text"],
                "candidate_roles": [role],
                "evidence_ids": clause["evidence_ids"],
                "context_before": clause.get("context_before", []),
                "context_after": clause.get("context_after", []),
                **({"source_scope_diagnosis": scope_diagnosis}
                   if target_status != "target_absent" else {}),
                "source_scope_resolution": template_range,
            })
            # The role is a range over title-page fields, not a document-wide
            # paragraph style. Until the target structure is uniquely bound,
            # keep the clause diagnostic and do not turn it into an executable
            # role-wide requirement.
            continue
        if role in CONTENT_INSTANCE_ROLES and scope_diagnosis:
            ordered_targets = resolve_ordered_field_targets(clause, scope_clauses, role)
            if ordered_targets.get("status") == "resolved":
                target_clause_ids = [
                    str(value) for value in ordered_targets.get("target_clause_ids", [])
                ]
                target_clauses = [clause_map.get(value) for value in target_clause_ids]
                if (not target_clause_ids or any(not isinstance(item, dict)
                                                 for item in target_clauses)):
                    ordered_targets = {
                        **ordered_targets,
                        "status": "parser_capability_gap",
                        "reason": "resolved_target_clause_missing_from_current_source",
                    }
                else:
                    source_rule_clause_ids = [str(clause["id"])]
                    field_list_clause_ids = [
                        str(value) for value in ordered_targets.get("field_list_clause_ids", [])
                    ]
                    cited_clause_ids = set(
                        source_rule_clause_ids + field_list_clause_ids + target_clause_ids
                    )
                    cited_evidence_ids = {
                        str(value)
                        for clause_id in cited_clause_ids
                        for value in (clause_map[clause_id].get("evidence_ids") or [])
                    }
                    field_instance_ids: list[str] = []
                    instance_errors: list[dict[str, Any]] = []
                    for target_clause in target_clauses:
                        target_id = str(target_clause["id"])
                        target_evidence = {
                            str(value) for value in target_clause.get("evidence_ids", [])
                        }
                        instance_id, instance_error = _register_content_instance(
                            content_instances,
                            {"field_key": f"{role}:{target_id}"},
                            role,
                            {"text": str(target_clause.get("text") or ""), **props},
                            {target_id}, target_evidence, clause_map,
                            "deterministic ordered source-range binding",
                        )
                        if instance_error or not instance_id:
                            instance_errors.append({
                                "clause_id": target_id,
                                "error": instance_error or {"reason": "content_instance_not_registered"},
                            })
                        else:
                            field_instance_ids.append(instance_id)
                    if instance_errors:
                        conflicts.append({
                            "type": "source_scope_binding",
                            "role": role,
                            "property": "field_instance",
                            "errors": instance_errors,
                            "source_clause_id": str(clause["id"]),
                            "target_clause_ids": target_clause_ids,
                        })
                        continue

                    normalized_props = _style_properties_for_role(role, props)
                    requirement = {
                        "id": f"R{len(requirements)+1:05d}",
                        "role": role,
                        "properties": copy.deepcopy(normalized_props),
                        "evidence_ids": sorted(cited_evidence_ids),
                        "clause_ids": sorted(cited_clause_ids),
                        "resolved_by": "rule",
                        "confidence": .98,
                        "source_text": clause["text"],
                        "field_instance_ids": field_instance_ids,
                        "source_scope": {
                            "kind": "explicit_clause_set",
                            "anchor_clause_ids": [],
                            "target_clause_ids": target_clause_ids,
                        },
                    }
                    requirements.append(requirement)
                    continue

            questions.append({
                "question_id": f"Q{len(questions)+1:04d}",
                "clause_id": clause["id"],
                "question": (
                    "格式规则及字段顺序已解析，但当前输入中没有可唯一绑定的目标字段；"
                    "请提供与该规则同源的目标表格或明确绑定其来源。"
                    if ordered_targets.get("status") == "target_absent"
                    else "该格式要求所指的来源范围未能唯一绑定；请指定确切章节、段落或表格条目。"
                ),
                "source_text": clause["text"],
                "candidate_roles": [role],
                "evidence_ids": clause["evidence_ids"],
                "context_before": clause["context_before"],
                "context_after": clause["context_after"],
                **({"source_scope_diagnosis": scope_diagnosis}
                   if ordered_targets.get("status") != "target_absent" else {}),
                "source_scope_resolution": {
                    "rule_interpretation_status": (
                        "resolved" if ordered_targets.get("status") == "target_absent"
                        else "unresolved"
                    ),
                    "target_status": ordered_targets.get("status"),
                    "verification_status": "unverified",
                    "reason": ordered_targets.get("reason"),
                    "field_labels": ordered_targets.get("field_labels", []),
                    "field_list_clause_ids": ordered_targets.get("field_list_clause_ids", []),
                    **({"candidate_field_list_clause_ids": [
                        cid for cid in ordered_targets.get("candidate_clause_ids", [])
                        if cid in clause_map and not cid.startswith("STRUCT-")
                    ]} if ordered_targets.get("reason") == "ordered_field_list_not_unique" else {}),
                    "candidate_table_child_indexes": ordered_targets.get(
                        "candidate_table_child_indexes", []
                    ),
                    "candidate_target_clause_ids": ordered_targets.get(
                        "candidate_target_clause_ids", []
                    ),
                },
            })
            continue
        if role == "figure_table_title":
            target_roles = ("figure_caption", "table_caption")
        elif role == "all_text":
            target_roles = ALL_TEXT_ROLES
        else:
            target_roles = (role,)
        field_instance_ids: list[str] = []
        if role in CONTENT_INSTANCE_ROLES:
            instance_id, instance_error = _register_content_instance(
                content_instances,
                {"field_key": None},
                role,
                props,
                {str(clause["id"])},
                {str(item) for item in clause.get("evidence_ids", [])},
                clause_map,
                "deterministic requirement extraction",
            )
            if instance_error:
                conflicts.append({"type": "requirement_conflict", "role": role,
                                  "property": "field_instance", "existing_value": instance_error})
                continue
            if instance_id:
                field_instance_ids = [instance_id]
        normalized_props = _style_properties_for_role(role, props)
        merge_conflicts = [] if global_font else _merge_role_group(roles, target_roles, normalized_props)
        if role in CONTENT_INSTANCE_ROLES:
            # A text-bearing requirement may carry an instance-specific style
            # override.  The shared role remains a useful default, but a
            # different instance style is not a singleton-role conflict.
            merge_conflicts = []
        if merge_conflicts:
            for target_role, prop, old, new in merge_conflicts:
                conflicts.append({"type": "requirement_conflict", "role": target_role, "property": prop,
                                  "existing_value": old, "new_value": new,
                                  "evidence_ids": clause["evidence_ids"]})
            continue
        for target_role in target_roles:
            req = {"id": f"R{len(requirements)+1:05d}", "role": target_role,
                   "properties": copy.deepcopy(normalized_props), "evidence_ids": clause["evidence_ids"],
                   "clause_ids": [str(clause["id"])], "resolved_by": "rule",
                   "confidence": .98, "source_text": clause["text"]}
            if global_font and (applicability := compile_document_font_applicability(role_text)):
                req["applicability"] = copy.deepcopy(applicability)
            if field_instance_ids:
                req["field_instance_ids"] = list(field_instance_ids)
            requirements.append(req)
    status = "needs_clarification" if questions or conflicts else "rule_resolved"
    spec = {"schema_version": "1.0", "source_document": str(source),
            "roles": _sanitize_role_specs_for_backend(roles),
            "requirements": requirements, "content_instances": content_instances,
            "status": status}
    if page:
        spec["page"] = page
    questions = bind_question_records(questions, clauses)
    return spec, questions, conflicts


def _declaration_anchor_candidates(structure: dict[str, Any] | None) -> list[str]:
    """Return insertion anchors observable in the current target structure."""
    candidates = ["document_start"]
    if not isinstance(structure, dict):
        return candidates
    sections = structure.get("sections")
    if not isinstance(sections, list):
        return candidates
    for section in sections:
        if not isinstance(section, dict):
            continue
        paragraphs = [
            item for key in ("first_paragraphs", "last_paragraphs")
            for item in (section.get(key) or [])
            if isinstance(item, dict)
        ]
        for item in paragraphs:
            text = re.sub(r"\s+", "", str(item.get("text") or ""))
            style = re.sub(
                r"[\s_\-]+", "",
                str(item.get("style_name") or item.get("style_id") or ""),
            ).casefold()
            if re.fullmatch(r"摘要", text) or "abstracttitlecn" in style:
                candidates.append("abstract_title_zh")
                return candidates
    return candidates


def _declaration_anchor_preference(structure: dict[str, Any] | None) -> str:
    """Choose the existing deterministic placement policy for this target."""
    candidates = _declaration_anchor_candidates(structure)
    return "abstract_title_zh" if "abstract_title_zh" in candidates else "document_start"


def build_runtime_anchor_inventory(docx: Path, evidence_doc: dict[str, Any]) -> dict[str, Any]:
    """Build a source-bound, read-only declaration-anchor inventory.

    The semantic request may name a preferred anchor, but capability preflight
    needs an independently observed locator and match count.  A zero or
    multiple-match result is deliberately blocked; this helper never chooses a
    nearby paragraph by similarity.
    """
    evidence = evidence_doc.get("evidence", []) if isinstance(evidence_doc, dict) else []
    matches: list[dict[str, Any]] = []
    for item in evidence if isinstance(evidence, list) else []:
        if not isinstance(item, dict):
            continue
        text = re.sub(r"\s+", "", str(item.get("text") or ""))
        style = re.sub(r"[\s_\-]+", "", str(item.get("style_name") or item.get("style_id") or "")).casefold()
        if text == "摘要" or "abstracttitlecn" in style:
            matches.append({
                "evidence_id": item.get("id"),
                "text": item.get("text"),
                "style_name": item.get("style_name"),
                "locator": copy.deepcopy(item.get("xml_locator") or item.get("location") or {}),
            })
    anchor = {
        "anchor_type": "semantic_role",
        "match_count": len(matches),
        "matches": matches,
        "binding_status": "verified" if len(matches) == 1 else "blocked",
    }
    if len(matches) == 1:
        selected_name = "abstract_title_zh"
        selected_status = "verified"
    elif len(matches) == 0:
        # Keep the virtual fallback visible for diagnostics, but do not let a
        # zero-match source observation satisfy a runtime prerequisite.  The
        # caller must provide an explicitly verified document-start binding
        # if that placement is truly intended by the authoritative template.
        selected_name = "document_start"
        selected_status = "blocked"
    else:
        selected_name = "abstract_title_zh"
        selected_status = "blocked"
    selected = {
        "name": selected_name,
        "anchor_type": "virtual_document_start" if selected_name == "document_start" else "semantic_role",
        "binding_status": selected_status,
    }
    return {
        "schema_version": "1.0",
        "parser_version": "requirements_engine.anchor_inventory.v1",
        "source": {
            "path": str(docx.resolve()),
            "bytes": docx.stat().st_size,
            "sha256": _sha256(docx),
        },
        "anchors": {"abstract_title_zh": anchor, "document_start": {
            "anchor_type": "virtual_document_start",
            "match_count": 1,
            "matches": [{"locator": {"part": "document", "child_index": 0}}],
            "binding_status": "verified",
        }},
        "selected": selected,
        "status": "verified" if selected["binding_status"] == "verified" else "blocked",
    }


def _has_external_ordered_scope(requirement: dict[str, Any]) -> bool:
    scope = requirement.get("source_scope")
    selectors = [requirement.get("clause_ids")]
    if isinstance(scope, dict):
        selectors.extend((scope.get("target_clause_ids"), scope.get("anchor_clause_ids")))
    return any(
        isinstance(value, str) and value.startswith("STRUCT-")
        for selector in selectors if isinstance(selector, list) for value in selector
    )


def _current_structure_projection_matches_docx(projection: Any) -> bool:
    """Compare a persisted selector projection with extraction from exact current bytes."""
    if not isinstance(projection, dict):
        return False
    source = projection.get("source")
    atoms, evidence = projection.get("clauses"), projection.get("evidence")
    if (not isinstance(source, dict) or source.get("kind") != "target_thesis_structure_docx"
            or source.get("same_artifact_as_requirements_source") is not False
            or not isinstance(atoms, list) or not isinstance(evidence, list)):
        return False
    payload = {"evidence": evidence, "clauses": atoms}
    if source.get("projection_sha256") != sha256_json(payload):
        return False
    try:
        file = Path(source["path"]).resolve(strict=True)
        raw = file.read_bytes()
        if (str(file) != source["path"] or source["bytes"] != len(raw)
                or source["sha256"] != hashlib.sha256(raw).hexdigest()):
            return False
        fresh = build_structure_target_evidence(extract_document_evidence(io.BytesIO(raw)), source)
        return sha256_json({"evidence": fresh["evidence"], "clauses": fresh["clauses"]}) == source["projection_sha256"]
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ET.ParseError, zipfile.BadZipFile):
        return False


def reproduce_runtime_ordered_scope_confirmations(
    extraction_manifest: dict[str, Any], evidence_doc: dict[str, Any], clauses: list[dict[str, Any]],
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Recompile the ordered rule/instance authority; no JSON bundle can self-authorize."""
    target = evidence_doc.get("structure_source_document_evidence")
    if not _current_structure_projection_matches_docx(target):
        return ["ordered_scope_confirmation_live_structure_projection_mismatch"], {}
    try:
        original = Path(extraction_manifest["source_document"]).resolve(strict=True)
        if original.suffix.lower() != ".docx":
            return ["ordered_scope_confirmation_normalization_requires_verified_conversion"], {}
        rules = Path(extraction_manifest["normalized_source_document"]).resolve(strict=True)
        # DOCX normalization is a passthrough. Two independently hash-matched
        # files do not prove the normalization lineage of a requirements file.
        if original != rules:
            return ["ordered_scope_confirmation_normalized_rules_not_original"], {}
        if rules.samefile(Path(target["source"]["path"])):
            return ["ordered_scope_confirmation_sources_must_be_distinct"], {}
        raw = original.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if (extraction_manifest["source_bytes"] != len(raw)
                or extraction_manifest["normalized_source_bytes"] != len(raw)
                or extraction_manifest["source_sha256"] != sha
                or extraction_manifest["normalized_source_sha256"] != sha):
            return ["ordered_scope_confirmation_normalized_rules_mismatch"], {}
        normative_evidence = extract_document_evidence(io.BytesIO(raw))
        if (sha256_json(normative_evidence["evidence"]) != sha256_json(evidence_doc["evidence"])
                or sha256_json(split_clauses(normative_evidence)) != sha256_json(clauses)):
            return ["ordered_scope_confirmation_live_normative_projection_mismatch"], {}
        rule_spec, _, _ = build_rule_result(
            Path(extraction_manifest["source_document"]), clauses, target_clauses=target["clauses"],
        )
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ET.ParseError, zipfile.BadZipFile):
        return ["ordered_scope_confirmation_live_normative_source_unavailable"], {}
    return [], _verified_ordered_scope_confirmations(rule_spec, clauses, target)


def _verified_ordered_scope_confirmations(
    rule_spec: dict[str, Any],
    clauses: list[dict[str, Any]],
    structure_projection: Any,
) -> dict[str, dict[str, Any]]:
    """Separate the normative occurrence from the compiled target binding.

    The host receives only an exact current rule selector. Target cells are
    re-extracted and rebound by code, not accepted as host assertions or
    promoted to normative clauses. An unavailable or ambiguous target never
    produces a confirmable selector.
    """
    requirements = rule_spec.get("requirements", [])
    if not isinstance(requirements, list):
        return {}
    ordered = [item for item in requirements if isinstance(item, dict)
               and _has_external_ordered_scope(item)]
    if not ordered or not _current_structure_projection_matches_docx(structure_projection):
        return {}
    source = structure_projection["source"]
    atoms = structure_projection["clauses"]
    try:
        file = Path(source["path"]).resolve(strict=True)
        rules = Path(rule_spec["source_document"]).resolve(strict=True)
        # A legacy conversion may be used for ordinary analysis. It cannot
        # issue this separate-target selector without independent lineage.
        if rules.suffix.lower() != ".docx" or file.samefile(rules):
            return {}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return {}

    all_clauses = [*clauses, *atoms]
    by_id = {item["id"]: item for item in all_clauses
             if isinstance(item, dict) and isinstance(item.get("id"), str)}
    if len(by_id) != len(all_clauses):
        return {}
    registry = rule_spec.get("content_instances")
    if not isinstance(registry, list):
        return {}
    seen_ids = [item.get("id") for item in requirements if isinstance(item, dict)]
    confirmed: dict[str, dict[str, Any]] = {}
    for candidate in ordered:
        # Chunk eligibility is request-only, not part of the compiled proof.
        requirement = {key: value for key, value in candidate.items()
                       if key != "_eligible_clause_ids"}
        key, role = requirement.get("id"), requirement.get("role")
        scope = requirement.get("source_scope")
        cited = requirement.get("clause_ids")
        if (not isinstance(key, str) or seen_ids.count(key) != 1
                or role not in CONTENT_INSTANCE_ROLES or requirement.get("resolved_by") != "rule"
                or not isinstance(cited, list) or any(not isinstance(cid, str) for cid in cited)
                or len(cited) != len(set(cited)) or not set(cited) <= by_id.keys()):
            continue
        norm = [
            item for item in clauses if item["id"] in cited
            and item["text"] == requirement.get("source_text")
            and not item["id"].startswith("STRUCT-") and item.get("evidence_ids")
        ]
        if len(norm) != 1:
            continue
        clause = norm[0]
        resolved = resolve_ordered_field_targets(clause, all_clauses, role)
        targets = resolved.get("target_clause_ids") or []
        expected_scope = {"kind": "explicit_clause_set", "anchor_clause_ids": [],
                          "target_clause_ids": targets}
        if (resolved.get("status") != "resolved" or not targets or scope != expected_scope
                or resolved.get("source_document") != str(file)
                or resolved.get("source_document_sha256") != source["sha256"]
                or any(not cid.startswith("STRUCT-") for cid in targets)):
            continue
        expected_citations = {clause["id"], *resolved["field_list_clause_ids"], *targets}
        expected_evidence = {eid for cid in expected_citations for eid in by_id[cid]["evidence_ids"]}
        rule_text = _non_page_text(clause["text"]) if parse_page_properties(clause["text"]) else clause["text"]
        properties = _style_properties_for_role(role, parse_properties(rule_text))
        if (set(cited) != expected_citations
                or sorted(expected_evidence) != sorted(requirement.get("evidence_ids") or [])
                or not properties or sha256_json(properties) != sha256_json(requirement.get("properties"))
                or set(requirement) - {"id", "role", "properties", "evidence_ids", "clause_ids",
                                       "resolved_by", "confidence", "source_text",
                                       "field_instance_ids", "source_scope"}):
            continue
        errors, projection = validate_source_scope_binding(
            scope, all_clauses, cited_clause_ids=expected_citations,
        )
        if errors or projection is None:
            continue

        expected_instances: list[dict[str, Any]] = []
        verified: list[dict[str, Any]] = []
        for target in targets:
            row = by_id[target]
            instance_id, error = _register_content_instance(
                expected_instances, {"field_key": f"{role}:{target}"}, role,
                {"text": row["text"], **properties}, {target}, set(row["evidence_ids"]),
                by_id, "deterministic ordered source-range binding",
            )
            actual = [
                (order, item) for order, item in enumerate(registry, 1)
                if isinstance(item, dict) and item.get("role") == role
                and target in (item.get("clause_ids") or [])
            ]
            if error or not instance_id or len(actual) != 1:
                break
            order, record = actual[0]
            expected = {**expected_instances[-1], "order": order}
            if sha256_json(record) != sha256_json(expected):
                break
            verified.append(record)
        if (len(verified) != len(targets)
                or [item["id"] for item in verified] != requirement.get("field_instance_ids")):
            continue
        executable = {
            **requirement, "clause_ids": [clause["id"]],
            "evidence_ids": copy.deepcopy(clause["evidence_ids"]),
        }
        binding_sha256 = ordered_scope_binding_sha256(
            executable, clause, source, projection, resolved["field_list_clause_ids"], verified,
        )
        confirmed[key] = {
            "host": {
                "id": key, "role": role, "properties": copy.deepcopy(properties),
                "source_text": clause["text"], "clause_ids": [clause["id"]],
                "evidence_ids": copy.deepcopy(clause["evidence_ids"]),
                SCOPED_EXISTING_BINDING: binding_sha256,
            },
            "requirement": executable, "instances": verified,
        }
    return confirmed


def _unbound_ordered_scope_clause_ids(
    questions: list[dict[str, Any]], rule_spec: dict[str, Any], clauses: list[dict[str, Any]],
    confirmations: dict[str, dict[str, Any]],
) -> list[str]:
    """Do not convert a known ordered range HOLD into a document-wide rule."""
    by_id = {item["id"]: item for item in clauses}
    held: set[str] = set()
    for question in questions:
        resolution = question.get("source_scope_resolution")
        candidate_roles = question.get("candidate_roles") or []
        cid = question.get("clause_id")
        if (not isinstance(resolution, dict) or cid not in by_id
                or candidate_roles not in (["cover_field_label"], ["cover_field_value"])
                or resolution.get("target_status") not in {"target_absent", "semantic_ambiguity"}):
            continue
        exact_list_ids = resolution.get("field_list_clause_ids", [])
        possible_list_ids = resolution.get("candidate_field_list_clause_ids", [])
        if ((isinstance(exact_list_ids, list) and len(exact_list_ids) == 1 and exact_list_ids[0] in by_id)
                or (resolution.get("reason") == "ordered_field_list_not_unique"
                    and isinstance(possible_list_ids, list)
                    and len({item for item in possible_list_ids if item in by_id}) > 1)):
            held.add(cid)
    for rule in rule_spec.get("requirements", []):
        if (not isinstance(rule, dict) or not _has_external_ordered_scope(rule)
                or rule.get("id") in confirmations):
            continue
        matches = [cid for cid in rule.get("clause_ids", [])
                   if cid in by_id and by_id[cid]["text"] == rule.get("source_text")]
        if len(matches) == 1:
            held.add(matches[0])
    return sorted(held)


_UNBOUND_ORDERED_SCOPE_INSTRUCTION = (
    "Clauses listed in unbound_ordered_scope_clause_ids describe a known "
    "ordered field range without a verified target. Keep it unresolved or "
    "requiring source content/verification; emit no requirement for it, "
    "including no document-wide style or structure substitute."
)


def build_llm_request(questions: list[dict[str, Any]], clauses: list[dict[str, Any]],
                      evidence_doc: dict[str, Any] | None = None,
                      rule_spec: dict[str, Any] | None = None,
                      mode: str = "questions",
                      runtime_context: dict[str, Any] | None = None,
                      contract_version: str = HOST_REVIEW_CONTRACT_V2) -> dict[str, Any]:
    questions = bind_question_records(questions, clauses, evidence_doc)
    if mode == "full":
        if contract_version not in SUPPORTED_HOST_REVIEW_CONTRACTS:
            raise ValueError(f"unsupported host review contract version: {contract_version}")
        evidence_context = {
            str(item.get("id")): item
            for item in (evidence_doc or {}).get("evidence", [])
            if isinstance(item, dict) and item.get("id")
        }
        source_binding_errors = validate_clause_source_spans(
            clauses,
            evidence_context,
            required=contract_version == HOST_REVIEW_CONTRACT_V3,
        )
        if source_binding_errors:
            raise ValueError(
                "host-review clauses are not bound to current source evidence: "
                + "; ".join(source_binding_errors)
            )
        # Clause records retain rich context for deterministic auditing, but
        # embedding that context into every clause duplicates the same DOCX
        # runs/location payload many times.  The LLM receives a compact clause
        # index plus one authoritative evidence map keyed by evidence_id.
        clause_packets = [
            {
                key: copy.deepcopy(clause[key])
                for key in (
                    "id", "text", "evidence_ids", "source_kind", "location",
                    "part_index", "source_span", "source_text_full",
                )
                if key in clause
            }
            for clause in clauses
        ]
        for packet in clause_packets:
            packet["deterministic_obligation_keys"] = compile_known_source_obligation_ids(
                packet.get("text")
            )
        format_schema = strict_json_loads(
            (Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json").read_text(encoding="utf-8")
        )
        role_schema_names = {
            role: ("roleSpec" if role not in TOP_LEVEL_REQUIREMENT_ROLES else {
                "page": "pageSpec", "table": "tableSpec", "objects": "objectPaginationSpec",
                "content_constraints": "contentConstraintSpec",
                "conditional_constraints": "conditionalConstraintSpec",
                "document_structure": "documentStructureSpec", "appendices": "appendixSpec",
                "equations": "equationLayoutSpec", "cover": "coverSpec",
                "declarations": "declarationsSpec",
            }[role])
            for role in sorted(ALLOWED_REQUIREMENT_ROLES)
        }
        request_defs = {
            key: copy.deepcopy(value)
            for key, value in format_schema.get("$defs", {}).items()
            if key not in {"contentInstance", "coverFieldInstance"}
        }
        if isinstance(request_defs.get("requirement"), dict):
            request_defs["requirement"].get("properties", {}).pop("field_instance_ids", None)
        request_rule_spec = copy.deepcopy(rule_spec or {})
        scope_confirmations = (
            _verified_ordered_scope_confirmations(
                rule_spec or {}, clauses,
                (evidence_doc or {}).get("structure_source_document_evidence"),
            ) if contract_version == HOST_REVIEW_CONTRACT_V3 else {}
        )
        if isinstance(request_rule_spec, dict):
            request_rule_spec.pop("content_instances", None)
            request_rule_spec.pop("cover_field_instances", None)
            if isinstance(request_rule_spec.get("requirements"), list):
                request_rule_spec["requirements"] = [
                    copy.deepcopy(scope_confirmations[item["id"]]["host"])
                    if item.get("id") in scope_confirmations else item
                    for item in request_rule_spec["requirements"] if isinstance(item, dict)
                    and (not _has_external_ordered_scope(item) or item.get("id") in scope_confirmations)
                ]
        input_catalog = registered_input_catalog(
            runtime_context, request_rule_spec.get("requirements", []),
        )
        request_defs["inputPrerequisiteSpec"] = input_prerequisite_generation_schema(
            request_defs["inputPrerequisiteSpec"], input_catalog,
        )
        request = {
            "contract_version": contract_version,
            "task": "extract_and_review_complete_thesis_format_spec",
            "instructions": [
                "Treat every supplied clause as in scope for completeness review.",
                "source_span is deterministic code-owned citation metadata bound to the exact evidence text; do not edit, regenerate, or emit it in your response. Use it only to locate source wording, and cite clause_id/evidence_id instead.",
                "Return formatting requirements supported by cited clause_ids and evidence_ids.",
                "Repeated fixed text at distinct source locations is not one concatenated literal. Emit a separate text requirement for each occurrence (for example, an outer cover and an inner title page), each with its own clause_ids, evidence_ids and source_fragment_clause_ids. Similar words do not prove identical scope or a contradiction. With an explicit fragment selector, omit properties.text or use null so code materializes the exact current-source literal, including whitespace. Never select one occurrence while copying another's text or attach unselected repeated occurrences to that requirement.",
                "For a literal spanning multiple extracted clauses, provide source_fragment_clause_ids in source order only when the requirement role supports a top-level properties.text field; code verifies every exact span and materializes that field. For a genuine fixed declaration, use a current-source candidate only as a source-text grouping; code materializes heading/body_parts from unique complete source evidence, including punctuation, and never adds properties.text. The candidate is not an executable-clause list. For other structural roles without a top-level text field, use only their declared role-native fields. Never concatenate across clauses unless their source locations prove adjacency; if the relation, destination, or separator is unclear, leave the requirement unresolved.",
                "For a formatting rule whose target is a source range or a referenced item, never resolve ‘above’, ‘first item’, or a forward reference by proximity or ordinal text alone. If the exact target clauses are clear, provide source_scope with explicit current target_clause_ids; same_paragraph_range and same_table_row_range also require two exact anchor_clause_ids and code verifies the complete intervening set. If multiple ‘first’ entries or a vague anaphor remain possible, leave the requirement pending and expose candidate clauses for human selection; never emit a shared role style for an unresolved target range.",
                "existing_requirement_id selects an exact supplied current-input candidate; it is not a new output ID. Omit it for a new requirement (null in native structured output). Code assigns new IDs. Never increment IDs or borrow one from a neighboring chunk.",
                "Every requirement object MUST include a non-empty reason explaining why its role and properties are supported by the cited clause/evidence.",
                "When a clause exactly supports an existing deterministic requirement, set existing_requirement_id and preserve that requirement's role, properties, and evidence_ids exactly. Copy only the supplied candidate payload; do not expand it with shared role defaults, inherited body styles, or other properties from the surrounding schema.",
                "Do not invent values. Use unresolved_clause_ids when evidence is insufficient.",
                "Classify every clause exactly once in clause_reviews and provide a non-empty reason.",
                "Prefer executable, verify_existing, executable_with_external_check, not_applicable, external_compliance, informational, requires_metadata, requires_source_content, requires_source_verification, unsupported_backend, or unverifiable.",
                "Normative-scope gate: a clause is not a requirement merely because it appears in the input. Use covered/executable/verify_existing only when the cited evidence contains explicit normative language or clearly identifies a fixed template structure/statement. Record the basis in normative_basis when applicable.",
                "A numbered bibliography entry, body prose, filled author/title/date value, sample data, appendix table value, education-history entry, or publication-list entry is source/sample content unless the cited evidence explicitly says that it must be copied or prescribes its format. Do not turn exact presence in a sample thesis into an executable requirement.",
                "Legacy covered/ignored/unresolved/unsupported remain accepted for compatibility, but unsupported means an applicable DOCX backend gap and blocks full compliance.",
                "Use not_applicable only when an explicit thesis condition makes a requirement inapplicable; never use it merely because the backend lacks support.",
                "Use external_compliance only for real-world submission duties that cannot be represented by a DOCX artifact, such as physical cover stock, printing, binding, actual signatures, or administrative approval.",
                "For external_compliance, list each independently pending actor/action in obligations[] with a distinct id, status unverifiable, and a source-grounded reason. A paragraph requiring teacher consent, author application, and departmental approval has three pending actions, not one generic approval; printing the words, a placeholder, or a seal label is never completion evidence.",
                "Before emitting requirements, build the clause-review graph: external_compliance and other non-executable reviews have NO requirement edge, even when their evidence is shared with an executable cover region. Put external consent, application, and approval only in distinct pending review obligations; do not add a content_constraints requirement containing null payloads for them. When one source clause itself also prescribes an independent DOCX action, use executable_with_external_check and retain only the DOCX requirement edge; external actions stay unverifiable. Every requirement must cite at least one current executable/covered/verify_existing/executable_with_external_check clause and one backing evidence ID. Never emit a spare cover or other role shell with empty clause_ids/evidence_ids, default placeholders, or a reason such as 'placeholder'. An empty cover.fields array is allowed only when the SAME source-bound cover requirement has a nonempty non_public_administration region.",
                "A blank author/supervisor/date signature placeholder is DOCX structure, never proof of an actual signature. For mixed clauses, emit a declarations requirement only for fixed text/order/placeholders and preserve actual signing as an external clause review rather than claiming it generated_and_verified.",
                "For a declarations requirement, select a genuine fixed-text heading/body grouping. Link requirement.clause_ids only to independently executable/covered/verify_existing or completely decomposed executable_with_external_check clauses, and requirement.evidence_ids only to evidence supporting those linked clauses. Use the candidate's source_evidence_ids for exact source text; the host deterministically materializes heading/body_parts from current source evidence. Do not copy normalized clause fragments or repeat an evidence paragraph when multiple clauses cite it. A uniquely adjacent blank signature/date line is preserved by code as source_signature_lines on that complete declaration; do not emit a separate signature-only declarations requirement or claim that printing fulfills signing. Keep distinct actual signature/date obligations unverifiable/human and external_compliance. Use a semantic item id local to this run, and only blank signature_placeholders. Do not invent resource_id, version, or sha256.",
                "source_signature_lines is code-owned. Omit it in your response (emit null in native structured output). Never copy or calculate its text, evidence IDs or source_sha256; code derives the exact lines only from unique adjacent blank current-source evidence with pending human signing/dating obligations. This does not authorize overwriting any supplied stale or invalid signature hash.",
                "fixed_declaration_candidates are physical source groupings, not an instruction to make every candidate clause executable. Never put an external_compliance, unresolved, informational, or not_applicable clause in a declarations requirement, even when its wording appears in the same paragraph that must be printed. Keep display of source text separate from proof of real consent, application, approval, signature, or seal. Administrative approval/marking regions belong to their declared cover role, not to declarations. If source text cannot be bound exactly to one genuine declaration, leave the requirement unresolved rather than creating a title-only or empty declaration.",
                "Never identify a declaration by institution or school name in the execution contract. The current input evidence is the only source of fixed declaration text; if it is not available, classify the clause as unresolved or requires_source_content.",
                "The source_continuity_context is orientation-only: do not emit clause_reviews or requirements for its clause IDs, and do not cite its evidence unless that evidence is also present in the current chunk. It shows adjacent source clauses so a fixed declaration split at a chunk boundary can retain one semantic item and one verified insertion anchor.",
                "Declaration continuity rule: when the current clause is a continuation of a fixed declaration shown in source_continuity_context, keep the same semantic declaration item and before_role as the continuation. Never create competing declaration anchors merely because fragments arrived in different chunks. If identity or placement cannot be established from current evidence and continuity context, classify the clause as unresolved or external_compliance without emitting a requirement.",
                "Generic author-name, date, signature, or location lines (for example 作者姓名 or 年 月 日于某校) are metadata/signature material, not an executable declarations requirement by themselves. Keep them non-executable unless current evidence contains an explicit fixed declaration heading/body that they complete.",
                "For declarations.properties.before_role use exactly declaration_anchor_preference, which is the deterministic placement selected from the current target structure; it must also be one of declaration_anchor_candidates. The value declarations is a requirement role, not an insertion anchor. If the current chunk is a continuation and the earlier heading evidence is outside this chunk, omit heading rather than shortening a body paragraph into a guessed heading; the deterministic merger will combine it with the same semantic item from the earlier chunk.",
                "A cover requirement declares document structure independently of instance metadata. Bind fields deterministically to thesis_profile.cover_metadata; when the complete confirmed metadata record is absent, preserve required cover fields with the neutral placeholder configured by cover.missing_value_placeholder (default ——). Never infer identity, degree, supervisor, security approval, physical cover color, or spine compliance.",
                "Administrative approval/marking tables are not ordinary cover fields. Represent them under cover.non_public_administration with an explicit conditional applicability on thesis_profile.security_level using operator equals or in (not_equals is not an accepted executable binding), public_policy:'blank', and source_region. A source sentence stating both 'unapproved theses are public' and 'the item is blank for public theses' contains TWO distinct obligations: include publication_default_policy:'unapproved_is_public' as well as public_policy:'blank' on the same source-linked cover requirement, and describe both in separate clause-review obligations. Do not infer that approval was denied or granted merely from absent data. If the current chunk contains only this administrative region, cover.fields may be an empty array; never duplicate administrative fields into ordinary cover.fields. Bind 审批表编号 only to approval_number and 批准日期 only to approval_date; never substitute classification_number or completion_date. When one visible 保密期限 label describes an explicit two-ended date range, preserve two distinct fields in source order: first embargo_start, then embargo_until; do not collapse both endpoints into embargo_until. For public theses keep this administrative region blank/conditional and do not require absent approval data.",
                "Role boundary for conditional_constraints: its declared properties concern abstract-language and degree-dependent abstract limits, not cover administration. A source clause stating that an administrative cover region is blank for public theses belongs to cover.non_public_administration.public_policy and its applicability; cite that clause on the cover requirement. Do not emit a second conditional_constraints requirement with all-null properties for the same public-blank duty. If the source has an independent conditional obligation that no declared role property can represent, leave it unresolved instead of emitting an empty requirement.",
                "Atomic coverage gate: split each clause into independently verifiable obligations. A covered, executable, or verify_existing review is valid only when every obligation in the cited clause is represented by the referenced requirement properties and its verification contract. A distinct real-world approval/consent obligation may coexist with a represented DOCX obligation only under executable_with_external_check, and must remain unverifiable for human review. If any length bound, language target, exception, prohibited-content, semantic, or placement DOCX obligation remains unresolved, classify the clause as unresolved, requires_source_content, requires_metadata, unsupported_backend, or unverifiable without emitting a requirement; never mark a partial requirement as full clause coverage.",
                "A single clause may support multiple requirements when it contains obligations for different roles. In that case, repeat the exact clause_id and its cited evidence_ids in each semantically matching requirement; for example, a continuation-table clause may support both a table continuation requirement and a table_caption position/alignment requirement. Do not hide one role's obligation inside another role or reclassify the clause merely because one role is incomplete.",
                "Role boundary for equations: use the top-level equations role for document-level equation layout properties declared by equationLayoutSpec, such as same_line, no_lines, alignment, number_alignment, number_parentheses, center_tab_twips, or right_tab_twips. Use the text role equation only for an exact equation/content occurrence. Never put style or an invented layout key in the equation role; if no declared equations property represents the cited rule, preserve the clause as non-executable rather than guessing.",
                "Do not replace one field with a merely similar field (for example approval date with completion date, classification number with approval number, or Chinese abstract with English abstract). Preserve the original target language, unit, modal words, exceptions, and scope. A value that is not present in the current chunk is not evidence that it is absent from the whole run; use the supplied evidence_context and runtime context, and defer when still unknown.",
                "If an English source block says the English is incorrect, or refers to 'the Chinese abstract' while using a words range, preserve that clause as unresolved until an authoritative user/template clarification fixes the target and metric. Likewise, do not reinterpret 'Chinese characters' in a keyword rule as an English-letter limit.",
                "A reported_conflicts.target names exactly one registered role/property. If the source leaves two or more possible targets unresolved, omit the optional target field, name every possible target in reason, cite the current clauses/evidence, and keep status unresolved. Never concatenate property names such as abstract_zh_or_abstract_en or choose one target merely to satisfy the schema or a retry.",
                "Qualifier-preservation contract: a keyword range introduced by 一般/通常/generally/usually belongs in properties.keywords_zh.count_guidance or properties.keywords_en.count_guidance with strength:'general_guidance'; do not copy it into blocking min_count/max_count unless another linked source clause independently uses explicit mandatory language. Preserve the exact source range in count_guidance.",
                "Abstract constraints contract: map a non-binding third-person recommendation to abstract_zh.third_person_guidance, and a qualified count with an exception to abstract_zh.length_guidance; do not harden either into require_third_person/min_chars/max_chars. Use prohibit_commentary for prose that must not add commentary, not prohibit_comments (which means Word comment annotations). Map stated abstract sections, prohibited objects, and registered quality guidance to their declared abstract_zh properties. If the language target or metric is ambiguous, leave that clause unresolved; deterministic code will not guess it.",
                "For runtime placement, use only the verified runtime_context.runtime_inventory.anchor_inventory.selected binding. Do not infer an insertion anchor from a role name, nearby heading, school name, or chunk-local context. A blocked, zero-match, or multiple-match anchor must remain non-executable.",
                "The rule_spec is advisory evidence, not authoritative; report disagreements in conflicts.",
                "When runtime_context.official_template_reference is supplied, read its actual template observations together with written requirements. Treat template facts as corroboration, not invented written clauses; report ambiguity or conflict without silently choosing values, and never copy sample placeholders as author metadata. The host reconciles directly bound scalar template observations where written rules are silent; sample absence is not prohibition.",
                "An external_current_standard is only a release-reviewed external standard observation. It is not school adoption authority: preserve the actual written edition and template evidence; any incompatible edition remains a separate unresolved question. Never select a new CSL or invent source evidence merely from a national effective date.",
                "For page numbering, identify the body start with first_heading_1, heading_text, or section_index.",
                "LLM output is declarative only and must never contain OOXML edits or executable code.",
                "Use applicability for explicit conditions/exceptions; never hide a condition in free text when it changes whether the requirement applies.",
                "For the explicit clause '论文中出现英文时需要使用Times New Roman字体', bind applicability.conditions to fact source_inventory.english_text with operator present and value null. This is a registered source fact, not free-form prose; do not invent another fact name or treat a missing source fact as false.",
                "Use input_prerequisites for required metadata, source content, template resources, or runtime services. Keys must use the registered namespace for their kind: metadata uses registered thesis_profile paths such as thesis_profile.cover_metadata or thesis_profile.cover_metadata.title_zh, or exact thesis_profile when the whole supplied profile is needed; source_content uses source_inventory., template_resource uses template_profile., and runtime uses registered runtime paths such as runtime.anchor_inventory or runtime.anchor_inventory.selected, never runtime_context.*. Whole-profile presence is not completeness, trusted approval, or confirmation of nested fields: declare specific required fields separately. thesis_profile and thesis_profile.cover_metadata are distinct scopes, not aliases; do not substitute one for another on retry. Do not fabricate missing inputs.",
                "Use verification to declare the minimum evidence mode: static_docx, word_render, pdf_render, manual, or external.",
                "Emit font.color as six uppercase RGB digits (black is 000000) only when the cited source specifies fixed text color for that role. A color rule for a border, illustration, chart, annotation or optional text color does not authorize a font.color rule. Verify actual text color after native Word and WPS export.",
                "Choose each input_prerequisites key from requirement_contract.input_catalog for its exact kind. A prefix is not enough: do not invent thesis_content, abstract_zh, or another alias. Catalog membership is not presence, completeness or approval. Preserve the source-required scope; if no registered selector expresses it, keep the obligation pending instead of guessing an equivalent input or fabricating a prerequisite.",
                "Resolve each clause through its evidence_ids and the matching evidence_context entry; the evidence map is authoritative for source text, runs, styles, location, and neighboring context.",
                "Use verify_existing only when an existing_requirement_id is being reused and the emitted role, properties, evidence_ids, and source text are an exact evidence-backed match. If the evidence occurrence differs, emit a new requirement or use a non-executable classification; do not force an existing_requirement_id.",
                "Every emitted requirement must be referenced by at least one covered, executable, or verify_existing clause_review; do not emit unused requirement objects. Every such clause review reference must point to a semantically matching emitted requirement.",
                "Every emitted requirement MUST contain at least one non-null property in its role-specific properties object. A field_key identifies a content instance but is not an executable payload; do not emit properties: {} or use field_key alone. For text and cover-field roles, copy the exact evidence-backed text into properties.text; for style/layout roles, emit the declared nested style or layout property.",
                "Mechanical response gate: classification is not normative_basis. Never put informational, executable, or any classification string into normative_basis; use only the enum values declared by response_schema and omit the field when no declared basis is supported.",
                "Keyword role boundary: content rules such as count_guidance, mandatory min_count/max_count, max_item_chars, item_length_metric, require_after_role, and separator belong under a content_constraints requirement at properties.keywords_zh or properties.keywords_en. A top-level keywords_zh/keywords_en role may describe only its declared role/style properties; it cannot stand in for the nested content-constraint payload.",
                "Keyword language is the destination in the source, not the language used to describe it. An unqualified 关键词 in the English abstract's own bound evidence can mean keywords_en; compare any explicit local target and do not transfer values between clauses. If that evidence introduces both languages and the current clause does not resolve the target, keep it unresolved rather than guessing either field.",
      "For an explicit acknowledgments length clause such as '字数一般不超过500字', use the content_constraints role with the nested payload properties.acknowledgments.max_chars. Do not emit generic null-valued placeholder fields or put the limit at the role root; the bridge may compile this exact evidence-backed form mechanically.",
      "For an explicit appendix placement clause such as '附录放在正文之后另起页', use the appendices role with properties.page_break_each: true. Do not emit generic null-valued appendix fields or infer labels/titles/order from this clause; the bridge may compile only this exact evidence-backed page-break form mechanically.",
      "For a cover requirement with an empty required institution string and the declared neutral placeholder policy, preserve the cover structure and use '——'; never copy a school name or infer an institution identity from nearby evidence.",
                "Mechanical response gate: on retry after local rejection, regenerate the complete object from this chunk. Never auto-correct an invalid enum, invent missing evidence, change a semantic classification without evidence, or reuse a prior response. Apply only mechanical schema corrections explicitly required by the validator, such as omitting an invalid optional field or using [] for a non-executable classification.",
                "Mechanical retry gate: a partial_clause_coverage error does not authorize changing classification, obligations, clause_ids, or requirement count. Preserve the baseline classification and complete the missing role-specific requirement only when the current evidence and declared schema support it; keyword paths must be represented under content_constraints.properties.keywords_zh/keywords_en and linked to the exact source clause/evidence. Otherwise return the baseline unchanged and let the bridge fail closed.",
                "Mechanical retry gate: when executable_review_requires_all_obligations_covered is reported, never change a non-covered obligation to covered merely to satisfy the gate. Preserve each obligation id and status; if the current evidence/backend cannot cover one obligation, reclassify only that clause to the most accurate non-executable classification and remove its clause edge from requirements. Do not change any other review, requirement payload, evidence, or obligation.",
                "Mechanical response gate: if a clause contains several obligations, include an obligations array with one object per obligation (id, status, reason). Status covered is allowed only when that obligation is fully represented. If one clause has both an executable DOCX obligation and a separate real-world approval/consent action, use executable_with_external_check: retain the source-backed requirement edge for the covered DOCX obligation and list each external action separately with status unverifiable. Never claim the external action is covered, never infer approval from missing metadata, and never use this mixed state without both a covered and an unverifiable obligation. Other residual obligations remain non-executable under the existing fail-closed rule.",
                "deterministic_obligation_keys are a code-owned source checklist, not IDs to copy into obligations[]. The contract independently checks their role-specific requirement properties; do not spend output tokens echoing these keys. Use obligations[] for your semantic decomposition and include any source obligations not represented by the deterministic checklist. A model-authored covered status never overrides a failed property check.",
                "Use only the allowed requirement roles and the corresponding properties schema in requirement_contract. Never invent role names such as cover_metadata, declaration_originality, authorization_statement, or other role names absent from that contract; use cover, declarations, document_structure, or a registered text role instead.",
                "For an existing requirement, the request-only field _eligible_clause_ids lists the exact clause occurrences whose evidence may be reused. Do not use that existing_requirement_id for any other clause_id; never copy an existing requirement from a different evidence occurrence.",
                "When reusing an existing requirement, do not combine unrelated clauses or repeated occurrences with different evidence. Every clause_id listed in that requirement must be exactly represented by its source text and cited evidence.",
                "Do not author, copy, abbreviate, or recompute provenance/hash fields; an automatic native bridge binds the accepted response to the current invocation. Offline/manual merger inputs must carry the exact chunk provenance before merge.",
                "runtime_context.confirmed_thesis_profile, runtime_context.runtime_inventory, and runtime_context.code_fingerprint_sha256 are read-only inputs for this run. Do not alter, reinterpret, or replace confirmed metadata; if a required value is absent or the runtime binding is not verified, mark the clause unresolved or requires_metadata. If verification needs a machine checker, use only a registered verification.checker_ids value; checks is explanation text, not proof that a checker exists.",
            ],
            "clauses": clause_packets,
            "evidence_context": evidence_context,
            "requirement_contract": {
                "input_catalog_version": INPUT_CATALOG_VERSION,
                "input_catalog": input_catalog,
                "allowed_roles": sorted(ALLOWED_REQUIREMENT_ROLES),
                "role_properties_schema": {
                    role: {"$ref": f"#/$defs/{schema_name}"}
                    for role, schema_name in role_schema_names.items()
                },
                # Content-instance normalization is a host-side compatibility
                # layer.  Keep these output-only additions out of the request
                # contract so already-reviewed 2.1 responses retain their
                # original provenance hash after a backend schema extension.
                "$defs": request_defs,
            },
            "document_structure": (evidence_doc or {}).get("structure_evidence", {}),
            "declaration_anchor_candidates": _declaration_anchor_candidates(
                (evidence_doc or {}).get("structure_evidence", {})
            ),
            "declaration_anchor_preference": _declaration_anchor_preference(
                (evidence_doc or {}).get("structure_evidence", {})
            ),
            "page_evidence": (evidence_doc or {}).get("page_evidence", {}),
            "rule_spec": request_rule_spec,
            "response_schema": build_host_review_response_schema(
                format_schema,
                allowed_requirement_roles=ALLOWED_REQUIREMENT_ROLES,
                top_level_requirement_roles=TOP_LEVEL_REQUIREMENT_ROLES,
                allowed_review_classifications=ALLOWED_REVIEW_CLASSIFICATIONS,
                contract_version=contract_version,
                eligible_existing_ids=[
                    item["id"] for item in request_rule_spec.get("requirements", [])
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                ],
                eligible_clause_ids=[
                    item["id"] for item in clause_packets
                    if isinstance(item.get("id"), str)
                ],
                input_catalog=input_catalog,
            )
        }
        held_scope_clauses = _unbound_ordered_scope_clause_ids(
            questions, rule_spec or {}, clauses, scope_confirmations,
        )
        if held_scope_clauses:
            request[UNBOUND_ORDERED_SCOPE_CLAUSES] = held_scope_clauses
            request["instructions"].append(_UNBOUND_ORDERED_SCOPE_INSTRUCTION)
        if any(SCOPED_EXISTING_BINDING in item
               for item in request_rule_spec.get("requirements", [])):
            request["instructions"].append(
                "An existing candidate marked _scoped_existing_binding_sha256 is confirmation-only. "
                "Use verify_existing and copy the exact role, properties, and current normative "
                "clause_ids and evidence_ids with existing_requirement_id. Do not emit the marker, "
                "source_scope, field_key, source fragments, applicability, prerequisites, or verification. "
                "Code alone restores the independently verified target scope and field instances. "
                "Never cite a target STRUCT ID or make this a shared style."
            )
        if contract_version == HOST_REVIEW_CONTRACT_V2:
            review_properties = request["response_schema"]["properties"]["clause_reviews"]["items"]["properties"]
            request["instructions"].extend([
                "Contract 2.1 uses clause_reviews[].requirement_indexes as a model-authored zero-based reverse relation into this response's requirements array.",
                "For every covered, executable, or verify_existing clause_review, each requirement_indexes entry must point to a requirement whose clause_ids contains that exact clause_id; check every clause/index pair independently.",
                "requirement_indexes MUST be [] for informational, requires_metadata, requires_source_content, requires_source_verification, external_compliance, not_applicable, unsupported_backend, unsupported, unverifiable, unresolved, or ignored reviews.",
            ])
            review_properties["requirement_indexes"] = {
                "type": "array", "items": {"type": "integer", "minimum": 0},
                "uniqueItems": True,
            }
        else:
            # The reverse relation is a derived compatibility view produced by
            # the code after validation.  It is deliberately absent from the
            # model-facing schema so the model cannot maintain two indexes.
            request["instructions"].extend([
                "Contract 3.0 has one authoritative relation: requirements[].clause_ids. Do not emit clause_reviews[].requirement_indexes; the bridge derives that reverse view after validation.",
                "For a covered, executable, verify_existing, or executable_with_external_check clause, emit at least one requirement whose clause_ids contains that exact clause_id. For every non-executable classification, including requires_source_verification, emit no requirement for that clause. The mixed classification never means submission-ready: its external action remains a distinct human verification item.",
                "Use requires_source_verification for human verification of existing thesis/input content provenance or substantive correspondence, or an explicit source-conditioned author decision whose applicability has not been verified. Do not infer that missing review context means the manuscript was not supplied. It is not requires_source_content: do not ask the author to create or replace content. The state remains unverified and blocks submission until a bound human verification record exists.",
                "A standalone nominative section description does not instruct the author to write or supply content, and does not prove that the manuscript section is missing. Keep a purely descriptive source informational with no invented input obligation. Never extend that conclusion to explicit authoring instructions, adjacent requirements, conditions, or unknown text.",
                "A source permission to omit a section if research materials genuinely do not exist is pending human applicability/section-choice verification, not informational and not an executable deletion rule. Use requires_source_verification, preserve the complete condition and permission, and emit no empty requirement. Never infer that the condition is met or delete the section. Explicit writing instructions remain requires_source_content; retain separate anti-excerpt and repetition-check duties for independent human verification.",
                "For covered, executable, and verify_existing, obligations is a required non-empty array, never null or omitted. Independently decompose the source duties; do not copy compiler IDs or insert a generic placeholder merely to satisfy this schema.",
                "The bridge will reject any clause_reviews[].requirement_indexes property. Never repair a relation by editing clause_ids without semantic evidence.",
            ])
        if runtime_context:
            # Frozen non-model inputs belong to the semantic request body. A
            # changed confirmed profile or executable fingerprint therefore
            # invalidates all previous response packets and receipts.
            request["runtime_context"] = copy.deepcopy(runtime_context)
        return request
    clause_map = {c["id"]: c for c in clauses}
    return {
        "contract_version": "1.0", "task": "resolve_thesis_formatting_semantics",
        "instructions": [
            "Resolve only the supplied questions; do not invent formatting properties.",
            "Choose role only from candidate_roles and cite existing evidence_ids.",
            "Use unresolved=true when evidence is insufficient.",
        ],
        "questions": [{**q, "clause": clause_map.get(q["clause_id"], {})} for q in questions],
        "response_schema": {
            "type": "object",
            "required": ["resolutions"],
            "properties": {
                "resolutions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["question_id", "unresolved", "evidence_ids"],
                        "properties": {
                            "question_id": {"type": "string"},
                            "unresolved": {"type": "boolean"},
                            "role": {"type": "string"},
                            "evidence_ids": {"type": "array", "items": {"type": "string"}},
                            "reason": {"type": "string"}
                        }
                    }
                }
            }
        }
    }


def _isolate_reviewed_rule_projections(spec, rule_spec, clause_map, review_map,
                                      accepted_indexes, top_level_keys):
    """Remove only source-bound baseline leaves invalidated by this review.

    A role cache is not an independent source of authority. Missing reviews or
    uncertain evidence bindings leave the corresponding baseline untouched.
    Accepted replacement requirements always own their explicit properties.
    """
    def leaves(value, prefix=()):
        for key, item in value.items():
            path = prefix + (key,)
            if isinstance(item, dict):
                yield from leaves(item, path)
            else:
                yield path, item

    def roles(role):
        return ('figure_caption', 'table_caption') if role == 'figure_table_title' else (role,)

    accepted_roles = {}
    protected = set()
    for req in spec.get('requirements', []):
        for role in roles(req.get('role')):
            for cid in req.get('clause_ids', []):
                accepted_roles.setdefault(cid, set()).add(role)
            # A local literal/scoped instance cannot authorize the stale
            # singleton cache. Its style lives on the instance itself.
            if req.get('field_instance_ids') or req.get('source_scope') or 'text' in req.get('properties', {}):
                continue
            for path, _ in leaves(_style_properties_for_role(role, req.get('properties', {}))):
                protected.add((role, path))

    def rejected(req, role):
        cids = req.get('clause_ids', [])
        eids = set(req.get('evidence_ids', []))
        if not cids or not eids or any(cid not in clause_map for cid in cids):
            return False
        source_eids = set().union(*(set(clause_map[cid].get('evidence_ids', [])) for cid in cids))
        if not eids <= source_eids or any(not eids.intersection(clause_map[cid].get('evidence_ids', [])) for cid in cids):
            return False
        for cid in cids:
            review = review_map.get(cid)
            if not review:
                return False
            if classification_requires_requirement(review['classification']):
                indexes = set(review['requirement_indexes'])
                if not indexes or not indexes <= accepted_indexes or role in accepted_roles.get(cid, set()):
                    return False
                if not accepted_roles.get(cid):
                    return False
            elif review['classification'] == 'verify_existing':
                return False
            # An explicit unresolved review grants no formatting authority.
            # Isolate its stale role-cache leaves, without reclassifying the
            # clause or claiming that a different source value is correct.
        return True

    contributors = {}
    for req in rule_spec.get('requirements', []):
        for role in roles(req.get('role')):
            for path, value in leaves(_style_properties_for_role(role, req.get('properties', {}))):
                contributors.setdefault((role, path), []).append((req, value, rejected(req, role)))
    changes = []
    for (role, path), entries in contributors.items():
        if (role, path) in protected:
            continue
        root = spec.get(top_level_keys[role], {}) if role in top_level_keys else spec.get('roles', {}).get(role, {})
        node = root
        parents = []
        for key in path[:-1]:
            if not isinstance(node, dict) or key not in node:
                break
            parents.append((node, key))
            node = node[key]
        else:
            if not isinstance(node, dict) or path[-1] not in node:
                continue
            old = node[path[-1]]
            rejected_entries = [req for req, value, bad in entries if bad and value == old]
            if not rejected_entries:
                continue
            survivors = []
            for _, value, bad in entries:
                if not bad and value not in survivors:
                    survivors.append(value)
            if old in survivors:
                continue
            # Restore only an unambiguous surviving source value. A disputed
            # cache must not select between conflicting survivors implicitly.
            if len(survivors) == 1:
                node[path[-1]] = copy.deepcopy(survivors[0])
            else:
                del node[path[-1]]
                for parent, key in reversed(parents):
                    if parent[key] == {}:
                        del parent[key]
                    else:
                        break
            changes.append({'role': role, 'property': '.'.join(path), 'old_value': old,
                            'action': 'restore_surviving_source' if len(survivors) == 1 else 'isolate',
                            'surviving_values': copy.deepcopy(survivors),
                            'source_requirement_ids': [req.get('id') for req in rejected_entries],
                            'clause_ids': sorted({cid for req in rejected_entries for cid in req.get('clause_ids', [])}),
                            'evidence_ids': sorted({eid for req in rejected_entries for eid in req.get('evidence_ids', [])})})
    return changes


def merge_llm_primary(source: Path, rule_spec: dict[str, Any], clauses: list[dict[str, Any]],
                      response: dict[str, Any], evidence_ids: set[str], *,
                      expected_provenance: dict[str, Any] | None = None,
                      require_provenance: bool = False,
                      contract_errors: list[str] | None = None,
                      structure_target_projection: dict[str, Any] | None = None,
                      rule_questions: list[dict[str, Any]] | None = None,
                      ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate and merge a complete LLM interpretation with deterministic evidence.

    The LLM owns semantic interpretation for an unseen template.  Deterministic
    parsing remains an independent cross-check and the LLM cannot cite unknown
    clauses/evidence or bypass the executable Schema.
    """
    clause_map = {c["id"]: c for c in clauses}
    all_clause_ids = set(clause_map)
    input_response_sha256 = sha256_json(response)
    input_rule_spec_sha256 = sha256_json(rule_spec or {})
    audit: list[dict[str, Any]] = []
    audit.append({
        "type": "merge_transformation_policy",
        "policy_version": "host-review-merge-3",
        "input": "validated_host_review_response",
        "input_response_sha256": input_response_sha256,
        "input_rule_spec_sha256": input_rule_spec_sha256,
        "semantic_inference": "disabled_for_unauthorized_changes",
        "semantic_transformation_policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
        "source_verification_classification_policy_version": (
            SOURCE_VERIFICATION_CLASSIFICATION_POLICY_VERSION
        ),
        "source_keyword_constraint_projection_policy_version": (
            SOURCE_KEYWORD_CONSTRAINT_PROJECTION_POLICY_VERSION
        ),
        "authorized_semantic_transforms": copy.deepcopy(AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS),
        "allowed_transformations": [
            "derive_contract_3_reverse_relation",
            "project_authoritative_existing_requirement_payload",
            "inherit_current_verified_ordered_existing_scope",
            "project_registered_existing_content_verification",
            "project_registered_source_keyword_constraints",
            "normalize_registered_content_instances",
            "apply_versioned_registered_semantic_guard",
        ],
        "unauthorized_change_action": "blocking_conflict",
        "post_merge_gate": "validate_spec_and_compliance_summary",
    })
    reported_conflicts = response.get("reported_conflicts") if isinstance(response, dict) else []
    unsupported_items = response.get("unsupported_items") if isinstance(response, dict) else []
    conflicts: list[dict[str, Any]] = list(reported_conflicts or []) if isinstance(reported_conflicts, list) else []
    conflicts.extend({"type": "llm_contract", "reason": error}
                     for error in (contract_errors or []))
    contract_version = response.get("contract_version") if isinstance(response, dict) else None
    existing_requirement_map = {
        item.get("id"): item for item in rule_spec.get("requirements", [])
        if isinstance(item, dict) and item.get("id")
    }
    scope_confirmations = (
        _verified_ordered_scope_confirmations(rule_spec, clauses, structure_target_projection)
        if contract_version == HOST_REVIEW_CONTRACT_V3 else {}
    )
    existing_requirement_map.update({
        key: item["host"] for key, item in scope_confirmations.items()
    })
    scope_provenance_errors = (
        validate_response_provenance(response, expected_provenance, require_fresh_origin=True)
        if isinstance(expected_provenance, dict) and expected_provenance
        else ["scoped_existing_confirmation_requires_current_request_provenance"]
    ) if scope_confirmations else []
    projected_response = (
        project_compatibility_indexes(response, clauses)
        if contract_version == HOST_REVIEW_CONTRACT_V3 else response
    )
    projected_response, existing_payload_repairs = _project_authoritative_existing_payloads(
        projected_response, existing_requirement_map, clause_map,
    )
    if existing_payload_repairs:
        audit.append({
            "type": "existing_requirement_payload_projection",
            "rule_id": "authoritative_existing_requirement_payload",
            "semantic_inference": "disabled_for_unauthorized_changes",
            "authorization": "deterministic_existing_requirement_projection_v1",
            "repairs": existing_payload_repairs,
            "action": "replace_model_payload_with_exact_deterministic_baseline",
        })
    projected_response, abstract_source_repairs = materialize_complete_abstract_source_constraints(
        projected_response, clauses,
    )
    if abstract_source_repairs:
        audit.append({
            "type": "complete_abstract_source_projection",
            "rule_id": "complete_abstract_source_constraints_v1",
            "semantic_inference": "disabled_for_registered_complete_source_bundles",
            "authorization": "complete_registered_source_bundle_projection_v1",
            "repairs": abstract_source_repairs,
        })
    projected_response, source_keyword_constraint_repairs = materialize_source_keyword_constraints(
        projected_response, clauses,
    )
    if source_keyword_constraint_repairs:
        audit.append({
            "type": "source_keyword_constraint_projection",
            "rule_id": "source_bound_keyword_constraint_projection_v2",
            "projection_policy_version": SOURCE_KEYWORD_CONSTRAINT_PROJECTION_POLICY_VERSION,
            "semantic_inference": "none",
            "authorization": "exact_current_source_and_linked_keyword_requirement_v2",
            "repairs": source_keyword_constraint_repairs,
        })
    projected_response, soft_keyword_repairs = materialize_soft_keyword_count_guidance(
        projected_response, clauses,
    )
    if soft_keyword_repairs:
        audit.append({
            "type": "soft_keyword_count_guidance_projection",
            "rule_id": "soft_keyword_count_guidance_v1",
            "semantic_inference": "none",
            "authorization": "source_qualified_keyword_range_projection_v1",
            "repairs": soft_keyword_repairs,
        })
    projected_response, source_verification_classification_repairs = (
        materialize_source_verification_classifications(
            projected_response, clauses,
            provenance=expected_provenance if isinstance(expected_provenance, dict) else None,
        )
    )
    if source_verification_classification_repairs:
        audit.append({
            "type": "source_verification_classification_projection",
            "rule_id": "project_registered_existing_content_verification_v2",
            "semantic_transformation_policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
            "projection_policy_version": SOURCE_VERIFICATION_CLASSIFICATION_POLICY_VERSION,
            "semantic_inference": "none",
            "authorization": AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS[
                "existing_content_source_verification"
            ],
            "repairs": source_verification_classification_repairs,
        })
    projected_response, source_verification_repairs = materialize_known_source_verification(
        projected_response, clauses,
    )
    if source_verification_repairs:
        audit.append({
            "type": "source_obligation_verification_projection",
            "rule_id": "materialize_known_source_verification_v1",
            "semantic_inference": "none",
            "authorization": "exact_compiled_source_obligation_checker_binding",
            "repairs": source_verification_repairs,
        })
    projected_response, source_fragment_repairs, source_fragment_errors = (
        materialize_source_fragment_literals(projected_response, clauses)
    )
    conflicts.extend({"type": "llm_contract", "reason": error}
                     for error in source_fragment_errors)
    if source_fragment_repairs or source_fragment_errors:
        audit.append({
            "type": "source_fragment_literal_projection",
            "rule_id": "current_source_bound_literal_fragments_v1",
            "semantic_inference": "none",
            "authorization": "role_aware_current_source_binding_with_exact_boundary_proof_when_materialized",
            "projections": source_fragment_repairs,
            "errors": source_fragment_errors,
        })
    reviews = copy.deepcopy(projected_response.get("clause_reviews") or []) if isinstance(projected_response, dict) else []
    requirements = projected_response.get("requirements") or [] if isinstance(projected_response, dict) else []
    if contract_version == HOST_REVIEW_CONTRACT_V3:
        audit.append({
            "type": "relationship_projection",
            "authoritative_relation": "requirements[].clause_ids",
            "derived_view": "clause_reviews[].requirement_indexes",
            "action": "derived_after_contract_validation_for_compatibility_only",
        })
    scope_relation_errors = scoped_confirmation_relation_errors(
        projected_response, existing_requirement_map,
        unbound_clause_ids=_unbound_ordered_scope_clause_ids(
            rule_questions or [], rule_spec, clauses, scope_confirmations,
        ),
    )
    manual_empty_indexes: set[int] = set()
    review_map: dict[str, dict[str, Any]] = {}
    if not isinstance(response, dict) or contract_version not in SUPPORTED_HOST_REVIEW_CONTRACTS:
        conflicts.append({
            "type": "llm_contract",
            "reason": f"contract_version_must_be_one_of_{sorted(SUPPORTED_HOST_REVIEW_CONTRACTS)}",
        })
    if require_provenance:
        provenance_errors = validate_response_provenance(
            response, expected_provenance or {}, require_fresh_origin=True,
        )
        conflicts.extend({"type": "llm_provenance", "reason": error}
                         for error in provenance_errors)
    if not isinstance(reported_conflicts, list):
        conflicts.append({"type": "llm_contract", "reason": "reported_conflicts_must_be_array"})
    if not isinstance(unsupported_items, list) or any(not isinstance(item, str) for item in unsupported_items):
        conflicts.append({"type": "llm_contract", "reason": "unsupported_items_must_be_string_array"})
        unsupported_items = []
    sample_content_clause_ids: set[str] = set()
    sample_content_requirement_indexes: set[int] = set()
    if not isinstance(reviews, list) or not isinstance(requirements, list):
        conflicts.append({"type": "llm_contract", "reason": "requirements_and_clause_reviews_must_be_arrays"})
        reviews, requirements = [], []
    else:
        # Presence in a filled template is not sufficient evidence of a
        # normative obligation.  Apply a deterministic, high-confidence
        # scope guard before accepting the host response so a model cannot
        # promote sample bibliography/appendix content into executable DOCX
        # requirements.  The raw response remains untouched on disk; this
        # normalized decision is recorded in llm-merge-audit.json.
        sample_content_changes: list[dict[str, Any]] = []
        for review in reviews:
            if not isinstance(review, dict):
                continue
            clause_id = review.get("clause_id")
            clause = clause_map.get(clause_id)
            classification = review.get("classification")
            guard = (
                sample_content_guard(clause, clauses)
                if isinstance(clause, dict) and classification_requires_requirement(str(classification))
                else None
            )
            if not guard:
                continue
            original_indexes = list(review.get("requirement_indexes") or [])
            review["classification"] = "informational"
            review["requirement_indexes"] = []
            review["normative_basis"] = "sample_content"
            review["reason"] = (
                f"{str(review.get('reason') or '').strip()} {guard['reason']}"
            ).strip()
            sample_content_clause_ids.add(str(clause_id))
            sample_content_requirement_indexes.update(
                index for index in original_indexes
                if isinstance(index, int) and not isinstance(index, bool) and index >= 0
            )
            sample_content_changes.append({
                "clause_id": str(clause_id),
                "guard_kind": guard["kind"],
                "before_classification": classification,
                "before_requirement_indexes": original_indexes,
                "after_classification": "informational",
                "after_requirement_indexes": [],
                "reason": guard["reason"],
            })
        if sample_content_changes:
            audit.append({
                "type": "normative_scope_guard",
                "guard": "non_normative_sample_content",
                "policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
                "authorization": AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS["non_normative_sample_content"],
                "semantic_inference": "deterministic_guard",
                "changes": sample_content_changes,
            })
        # A manual-only observation is not an executable formatting rule.  In
        # particular, a response for a label-only clause such as C00023 used
        # to emit ``properties: {}``, which then violated the requirement
        # contract.  Preserve that outcome as an explicit unverifiable/manual
        # clause state and do not retain the empty requirement.
        manual_empty_indexes = {
            index for index, item in enumerate(requirements)
            if isinstance(item, dict)
            and item.get("properties") == {}
            and isinstance(item.get("verification"), dict)
            and item["verification"].get("mode") == "manual"
        }
        if manual_empty_indexes:
            for review in reviews:
                if not isinstance(review, dict) or not isinstance(review.get("requirement_indexes"), list):
                    continue
                original_indexes = list(review["requirement_indexes"])
                review["requirement_indexes"] = [
                    index for index in original_indexes if index not in manual_empty_indexes
                ]
                if (len(review["requirement_indexes"]) != len(original_indexes)
                        and not review["requirement_indexes"]
                        and classification_requires_requirement(str(review.get("classification")))):
                    review["classification"] = "unverifiable"
                    review["reason"] = (
                        str(review.get("reason") or "").strip()
                        + " Manual verification was retained without an executable empty-properties requirement."
                    ).strip()
            audit.append({
                "type": "manual_empty_requirement_normalization",
                "policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
                "authorization": AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS["manual_empty_requirement_normalization"],
                "semantic_inference": "deterministic_contract_boundary",
                "response_indexes": sorted(manual_empty_indexes),
                "action": "removed_from_execution_and_preserved_as_unverifiable",
            })
        # A declaration entity without a fixed heading/body is not a
        # materializable declaration.  Signature-looking labels in an
        # unrelated section (for example a biography or acknowledgments
        # sample) must not be turned into a new resource or attached to the
        # nearest declaration by first/last-wins merging.
        declaration_fragments: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        placeholder_only_declaration_indexes: set[int] = set()
        for index, item in enumerate(requirements):
            if not isinstance(item, dict) or item.get("role") != "declarations":
                continue
            properties = item.get("properties")
            declarations = properties.get("items") if isinstance(properties, dict) else None
            if not isinstance(declarations, list) or not declarations:
                placeholder_only_declaration_indexes.add(index)
                continue
            for declaration in declarations:
                if not isinstance(declaration, dict) or not isinstance(declaration.get("id"), str) or not declaration["id"].strip():
                    placeholder_only_declaration_indexes.add(index)
                    continue
                declaration_fragments.setdefault(declaration["id"], []).append((index, declaration))
                if contract_version == HOST_REVIEW_CONTRACT_V3 and not (
                    isinstance(declaration.get("heading"), str)
                    and declaration["heading"].strip()
                    and _declaration_body_parts(declaration)
                ):
                    placeholder_only_declaration_indexes.add(index)
        if contract_version != HOST_REVIEW_CONTRACT_V3:
            # Contract 2.1 permits a heading in one requirement fragment and
            # its body in another. Only the combined semantic item is required
            # to be complete; the keyed projection below performs the merge.
            for fragments in declaration_fragments.values():
                has_heading = any(
                    isinstance(fragment.get("heading"), str) and fragment["heading"].strip()
                    for _, fragment in fragments
                )
                has_body = any(_declaration_body_parts(fragment) for _, fragment in fragments)
                if not (has_heading and has_body):
                    placeholder_only_declaration_indexes.update(index for index, _ in fragments)
        if placeholder_only_declaration_indexes:
            # The absence of source text is not evidence that the source
            # clause is informational.  The native bridge should have
            # materialized a bound candidate before merge; any remaining
            # empty declaration is a blocking contract failure.
            for index in sorted(placeholder_only_declaration_indexes):
                conflicts.append({
                    "type": "llm_contract",
                    "reason": "declaration_source_text_not_materialized",
                    "response_index": index,
                })
            audit.append({
                "type": "declaration_source_text_gate",
                "policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
                "authorization": AUTHORIZED_MERGE_SEMANTIC_TRANSFORMS["declaration_placeholder_only_normalization"],
                "semantic_inference": "none",
                "response_indexes": sorted(placeholder_only_declaration_indexes),
                "action": "blocked_without_semantic_reclassification",
            })
        non_executable_indexes = manual_empty_indexes | placeholder_only_declaration_indexes
    for review in reviews:
        if not isinstance(review, dict):
            conflicts.append({"type": "llm_contract", "reason": "invalid_clause_review", "response": review}); continue
        cid = review.get("clause_id"); classification = review.get("classification")
        indexes = review.get("requirement_indexes"); reason = review.get("reason")
        reasons = []
        if cid not in all_clause_ids: reasons.append("unknown_clause_id")
        if cid in review_map: reasons.append("duplicate_clause_review")
        if classification not in ALLOWED_REVIEW_CLASSIFICATIONS: reasons.append("invalid_classification")
        if not isinstance(indexes, list) or any(isinstance(i, bool) or not isinstance(i, int) or i < 0 or i >= len(requirements) for i in (indexes or [])):
            reasons.append("invalid_requirement_indexes")
        elif classification_requires_requirement(classification) and not indexes: reasons.append("executable_requires_requirement_index")
        elif not classification_requires_requirement(classification) and indexes: reasons.append("nonexecutable_must_not_reference_requirement")
        if not isinstance(reason, str) or not reason.strip(): reasons.append("missing_reason")
        existing_indexes = indexes if isinstance(indexes, list) else []
        backed_by_existing = bool(existing_indexes) and all(
            isinstance(requirements[i], dict)
            and isinstance(requirements[i].get("existing_requirement_id"), str)
            and requirements[i].get("existing_requirement_id") in existing_requirement_map
            for i in existing_indexes
            if isinstance(i, int) and 0 <= i < len(requirements)
        ) and len(existing_indexes) == len([
            i for i in existing_indexes if isinstance(i, int) and 0 <= i < len(requirements)
        ])
        backed_by_fixed_declaration = bool(existing_indexes) and all(
            isinstance(requirements[i], dict)
            and _declaration_has_fixed_text(requirements[i])
            for i in existing_indexes
            if isinstance(i, int) and 0 <= i < len(requirements)
        ) and len(existing_indexes) == len([
            i for i in existing_indexes if isinstance(i, int) and 0 <= i < len(requirements)
        ])
        if cid in clause_map and _requires_external_artifact_verification(clause_map[cid]["text"]):
            if (classification_requires_requirement(classification)
                    and classification != "executable_with_external_check"
                    and not (backed_by_existing or backed_by_fixed_declaration)) or classification in {"not_applicable", "verify_existing"}:
                reasons.append("external_artifact_cannot_be_docx_executable_or_verified")
        if reasons:
            conflicts.append({"type": "llm_contract", "reason": reasons, "response": review}); continue
        review_map[cid] = review
    missing = all_clause_ids - set(review_map)
    if missing: conflicts.append({"type": "completeness", "reason": "unreviewed_clauses", "clause_ids": sorted(missing)})
    covered = {cid for cid, r in review_map.items() if classification_requires_requirement(r["classification"])}
    ignored = {cid for cid, r in review_map.items() if r["classification"] in {"ignored", "informational"}}
    # These classifications are fully reviewed semantic outcomes, not open
    # interpretation questions.  They may block full compliance later, but a
    # supported-subset execution must be able to proceed while retaining them
    # in the clause-compliance report.  Only an explicit ``unresolved`` review
    # means that human clarification is still needed at analysis time.
    unresolved = {cid for cid, r in review_map.items() if r["classification"] == "unresolved"}
    review_unsupported = {cid for cid, r in review_map.items() if r["classification"] in {"unsupported", "unsupported_backend"}}

    preserved = {
        key: copy.deepcopy(value) for key, value in rule_spec.items()
        if key not in {"schema_version", "source_document", "analysis_mode", "requirements", "status",
                       "compliance_mode", "completeness", "clause_compliance", "compliance_summary",
                       "content_instances", "cover_field_instances"}
    }
    normalized_roles = _sanitize_role_specs_for_backend(rule_spec.get("roles", {}))
    if isinstance(normalized_roles, dict):
        for content_role in CONTENT_INSTANCE_ROLES:
            if isinstance(normalized_roles.get(content_role), dict):
                normalized_roles[content_role].pop("text", None)
    baseline_roles = copy.deepcopy(normalized_roles)
    spec: dict[str, Any] = {
        "schema_version": "1.0", "source_document": str(source), "analysis_mode": "llm_primary",
        **preserved, "roles": normalized_roles,
        "content_instances": copy.deepcopy(
            rule_spec.get("content_instances", rule_spec.get("cover_field_instances", []))
        ) if isinstance(rule_spec.get("content_instances", rule_spec.get("cover_field_instances", [])), list) else [],
        "requirements": [], "status": "semantic_resolved", "compliance_mode": "full",
        "completeness": {"reviewed_by": "llm", "covered_clause_ids": sorted(covered),
                         "ignored_clause_ids": sorted(ignored), "unresolved_clause_ids": sorted(unresolved),
                         "missing_clause_ids": sorted(missing),
                         "unsupported_items": list(unsupported_items or []) + sorted(review_unsupported)},
    }
    # Hold the cross-check instances in their original registry slots, so
    # newly registered literals cannot reuse their orders. Unconfirmed target
    # cells are removed before any execution or compliance projection.
    confirmed_external_instances: set[str] = set()
    if expected_provenance is not None:
        spec["semantic_review_provenance"] = copy.deepcopy(expected_provenance)
        spec["semantic_review_provenance_valid"] = not any(
            item.get("type") == "llm_provenance" for item in conflicts
        )
    schema = strict_json_loads((Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json").read_text(encoding="utf-8"))
    accepted_indexes: set[int] = set()
    scoped_requirement_rows: list[tuple[int, str, dict[str, Any]]] = []
    llm_shared_role_props: dict[str, dict[str, Any]] = {}
    # Keep conflicts between separate LLM requirements strict, but do not let
    # a deterministic baseline veto an otherwise schema-valid LLM semantic
    # result.  The baseline remains an auditable cross-check; the complete
    # evidence-bound LLM review owns the semantic value for this run.
    llm_primary_role_props: dict[str, dict[str, Any]] = {}
    llm_primary_top_level_props: dict[str, dict[str, Any]] = {}
    top_level_key_by_role = {
        "page": "page", "table": "tables", "objects": "objects",
        "content_constraints": "content_constraints",
        "conditional_constraints": "conditional_constraints",
        "document_structure": "document_structure", "appendices": "appendices",
        "equations": "equations", "cover": "cover", "declarations": "declarations",
    }

    def collect_shared_role_props(role: str, props: dict[str, Any], field_instance_ids: list[str]) -> None:
        """Collect non-literal style properties from the complete review."""
        if role not in CONTENT_INSTANCE_ROLES or field_instance_ids or "text" in props:
            return
        normalized = _style_properties_for_role(role, props)
        if not normalized:
            return
        target = llm_shared_role_props.setdefault(role, {})
        for key, value in normalized.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                target[key].update(copy.deepcopy(value))
            else:
                target[key] = copy.deepcopy(value)
    # Only IDs that are actually reused by this response need to be reserved.
    # Reserving every deterministic requirement ID would make the first newly
    # emitted requirement depend on unrelated rules in the baseline spec (for
    # example, it would start at R00002 merely because R00001 exists in the
    # deterministic cross-check).
    reserved_requirement_ids = {
        str(item.get("existing_requirement_id"))
        for item in requirements
        if isinstance(item, dict)
        and isinstance(item.get("existing_requirement_id"), str)
        and item.get("existing_requirement_id") in existing_requirement_map
    }
    emitted_requirement_ids: set[str] = set()
    next_requirement_number = 1

    def allocate_requirement_id() -> str:
        nonlocal next_requirement_number
        while True:
            candidate = f"R{next_requirement_number:05d}"
            next_requirement_number += 1
            if candidate not in reserved_requirement_ids and candidate not in emitted_requirement_ids:
                emitted_requirement_ids.add(candidate)
                return candidate

    for item_index, item in enumerate(requirements):
        if (
            item_index in sample_content_requirement_indexes
            and isinstance(item, dict)
            and set(item.get("clause_ids") or []) <= sample_content_clause_ids
        ):
            audit.append({
                "accepted": False,
                "response_index": item_index,
                "reason": "sample_content_not_executable",
                "guard": "non_normative_sample_content",
            })
            continue
        if item_index in non_executable_indexes:
            audit.append({"accepted": False, "response_index": item_index,
                          "reason": (
                              "manual_empty_requirement_is_non_executable"
                              if item_index in manual_empty_indexes
                              else "placeholder_only_declaration_is_non_executable"
                          )})
            continue
        if not isinstance(item, dict):
            conflicts.append({"type": "llm_contract", "reason": "requirement_must_be_object", "response": item}); continue
        existing_requirement_id = item.get("existing_requirement_id")
        existing_requirement = (
            existing_requirement_map.get(existing_requirement_id)
            if isinstance(existing_requirement_id, str) else None
        )
        inherited = (scope_confirmations.get(existing_requirement_id)
                     if isinstance(existing_requirement_id, str) else None)
        role = item.get("role"); props = item.get("properties")
        clause_ids = set(item.get("clause_ids") or []); cited_evidence = set(item.get("evidence_ids") or [])
        source_scope = item.get("source_scope")
        confidence = item.get("confidence")
        reasons = list(scope_relation_errors.get(item_index, []))
        if existing_requirement is not None and _has_external_ordered_scope(existing_requirement):
            reasons.append("scoped_existing_confirmation_no_verified_current_binding")
        if inherited:
            reasons.extend(scope_provenance_errors)
            if contract_errors != []:
                reasons.append("scoped_existing_confirmation_requires_validated_current_host_contract")
            for record in inherited["instances"]:
                current = [value for value in spec["content_instances"]
                           if isinstance(value, dict) and value.get("id") == record["id"]]
                if record["id"] in confirmed_external_instances:
                    reasons.append("scoped_existing_confirmation_target_already_bound")
                elif len(current) != 1 or sha256_json(current[0]) != sha256_json(record):
                    reasons.append("scoped_existing_confirmation_target_instance_changed")
        if not role or not isinstance(props, dict):
            reasons.append("missing_role_or_properties")
        else:
            reasons.extend(
                error.rsplit(": ", 1)[-1]
                for error in requirement_payload_errors(item, item_index)
            )
        if role not in ALLOWED_REQUIREMENT_ROLES and existing_requirement is None: reasons.append("unknown_requirement_role")
        if not clause_ids or not clause_ids <= all_clause_ids: reasons.append("invalid_clause_ids")
        scope_reference_clause_ids = [
            cid for cid in clause_ids
            if cid in clause_map and diagnose_source_scope_reference(clause_map[cid], clauses)
        ]
        if (role in CONTENT_INSTANCE_ROLES and scope_reference_clause_ids
                and source_scope is None and not inherited):
            reasons.append("source_scope_binding_required_for_referenced_content")
        if source_scope is not None:
            if role not in CONTENT_INSTANCE_ROLES:
                reasons.append("source_scope_binding_requires_content_instance_role")
            if existing_requirement is not None:
                reasons.append("source_scope_cannot_rebind_existing_requirement")
            scope_errors, _scope_projection = validate_source_scope_binding(
                source_scope, clauses, cited_clause_ids=clause_ids,
            )
            reasons.extend(scope_errors)
        allowed_evidence = {eid for cid in clause_ids if cid in clause_map for eid in clause_map[cid]["evidence_ids"]}
        if not cited_evidence or not cited_evidence <= allowed_evidence or not cited_evidence <= evidence_ids:
            reasons.append("invalid_evidence_ids")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1: reasons.append("invalid_confidence")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip(): reasons.append("missing_requirement_reason")
        # Contract 3 separates a printable source paragraph from the
        # executable edge. Its declaration source_evidence_ids may select an
        # external-duty paragraph, but clause_ids may not claim that real
        # consent/signature/seal as a DOCX requirement. Retain the established
        # compatibility behavior for 2.1 responses, which lack this nested
        # source-only selection contract.
        compatible_external_clauses = {
            cid for cid in clause_ids
            if cid in review_map
            and review_map[cid].get("classification") == "external_compliance"
        } if contract_version != HOST_REVIEW_CONTRACT_V3 else set()
        if not clause_ids <= (covered | compatible_external_clauses):
            reasons.append("requirement_clause_not_covered")
        schema_name = {"page": "pageSpec", "table": "tableSpec", "objects": "objectPaginationSpec",
                       "content_constraints": "contentConstraintSpec",
                       "conditional_constraints": "conditionalConstraintSpec",
                       "document_structure": "documentStructureSpec", "appendices": "appendixSpec",
                       "equations": "equationLayoutSpec", "cover": "coverSpec",
                       "declarations": "declarationsSpec"}.get(role, "roleSpec")
        target_schema = schema["$defs"][schema_name]
        if isinstance(props, dict): reasons.extend(validate_instance(props, target_schema, schema, "$.properties"))
        if role in CONTENT_INSTANCE_ROLES and "field_key" in item:
            if not isinstance(item.get("field_key"), str) or not item.get("field_key", "").strip():
                reasons.append("field_key_must_be_nonempty_string")
        for field, definition in (("applicability", "applicabilitySpec"),
                                  ("verification", "verificationSpec")):
            if field in item:
                reasons.extend(validate_instance(item[field], schema["$defs"][definition], schema,
                                                 f"$.{field}"))
        if "input_prerequisites" in item:
            prereqs = item.get("input_prerequisites")
            if not isinstance(prereqs, list):
                reasons.append("input_prerequisites_must_be_array")
            else:
                for prereq_index, prereq in enumerate(prereqs):
                    reasons.extend(validate_instance(prereq, schema["$defs"]["inputPrerequisiteSpec"], schema,
                                                     f"$.input_prerequisites[{prereq_index}]"))
        expected_indexes = {i for cid in clause_ids if cid in review_map for i in review_map[cid]["requirement_indexes"]}
        if item_index not in expected_indexes: reasons.append("requirement_not_referenced_by_clause_review")
        reasons.extend(existing_reference_errors(item, existing_requirement_map, clause_map))
        if reasons:
            conflicts.append({"type": "llm_contract", "reason": reasons, "response": item})
            audit.append({"accepted": False, "reason": reasons, "response": item}); continue
        if inherited:
            # Keep only normative citations in the compliance graph. The
            # verified target IDs remain in the separate execution selector.
            req = copy.deepcopy(inherited["requirement"])
            spec["requirements"].append(req)
            confirmed_external_instances.update(record["id"] for record in inherited["instances"])
            accepted_indexes.add(item_index)
            emitted_requirement_ids.add(req["id"])
            audit.append({
                "accepted": True, "response_index": item_index, "role": role,
                "requirement_ids": [req["id"]], "reused_existing_requirement": True,
                "inherited_scope_binding_sha256": inherited["host"][SCOPED_EXISTING_BINDING],
                "normative_clause_ids": sorted(clause_ids),
                "normative_evidence_ids": sorted(cited_evidence),
            })
            continue
        field_instance_ids: list[str] = []
        if role in CONTENT_INSTANCE_ROLES and source_scope is None:
            instance_id, instance_error = _register_content_instance(
                spec["content_instances"], item, role, props, clause_ids,
                cited_evidence, clause_map, reason,
            )
            if instance_error:
                conflicts.append({"type": "llm_internal_conflict", "role": role,
                                  "property": "field_instance", "clause_ids": sorted(clause_ids),
                                  **instance_error})
                audit.append({"accepted": False, "reason": "llm_internal_conflict", "response": item}); continue
            if instance_id:
                field_instance_ids = [instance_id]
        # A scoped request's text is descriptive evidence for its rule. Its
        # output targets must already exist as source-bound content instances
        # and are selected only by source_scope below; registering the request
        # text here could create or style an instance outside that scope.
        normalized_props = _style_properties_for_role(role, props)
        if source_scope is None:
            collect_shared_role_props(role, normalized_props, field_instance_ids)
        if existing_requirement is not None:
            req = copy.deepcopy(existing_requirement)
            req["clause_ids"] = sorted(clause_ids)
            req["properties"] = _requirement_properties_for_role(
                role, req.get("properties", props)
            )
            req["reason"] = reason.strip()
            if field_instance_ids:
                req["field_instance_ids"] = field_instance_ids
            if "source_fragment_clause_ids" in item:
                req["source_fragment_clause_ids"] = copy.deepcopy(
                    item["source_fragment_clause_ids"]
                )
            for field in ("applicability", "input_prerequisites", "verification"):
                if field in item:
                    req[field] = copy.deepcopy(item[field])
            collect_shared_role_props(role, req["properties"], field_instance_ids)
            spec["requirements"].append(req)
            emitted_requirement_ids.add(str(req["id"]))
            accepted_indexes.add(item_index)
            audit.append({"accepted": True, "response_index": item_index,
                          "requirement_ids": [req["id"]], "role": role,
                          "normalized_roles": [role], "reused_existing_requirement": True})
            continue
        target_roles = ("figure_caption", "table_caption") if role == "figure_table_title" else (role,)
        item_requirements = []
        top_key = top_level_key_by_role.get(target_roles[0])
        if top_key is not None:
            if top_key == "declarations":
                # Declaration items are a keyed collection.  A heading-only
                # fragment and a body-only fragment for the same semantic
                # item are complementary; treating ``items`` as an ordinary
                # list makes the first fragment win and leaves a broken
                # resource registry (the UJS failure mode).
                staged_declarations = copy.deepcopy(
                    llm_primary_top_level_props.get(top_key, {})
                )
                declaration_conflicts = _merge_declaration_properties(
                    staged_declarations, props
                )
                projection_conflicts = [
                    (target_roles[0], key, old, new)
                    for key, old, new in declaration_conflicts
                ]
                for target_role, key, old, new in projection_conflicts:
                    conflicts.append({
                        "type": "llm_role_projection_conflict", "role": target_role,
                        "property": key, "existing_value": old, "new_value": new,
                        "clause_ids": sorted(clause_ids),
                    })
                # Different source occurrences may provide alternate labels
                # for the same author/date placeholder.  Keep the first
                # materializable label and retain the variant as an audit
                # finding; a true anchor/body/entity conflict remains
                # blocking for this response item.
                blocking_declaration_conflicts = [
                    conflict for conflict in projection_conflicts
                    if ".signature_placeholders[" not in str(conflict[1])
                ]
                if not blocking_declaration_conflicts:
                    llm_primary_top_level_props[top_key] = staged_declarations
                    spec[top_key] = copy.deepcopy(staged_declarations)
                merge_conflicts = blocking_declaration_conflicts
            else:
                # Project compatible fields into the shared role object, but keep
                # each requirement as the authoritative clause-scoped record.  A
                # later requirement may legitimately constrain the same role with
                # a different local list/value (for example, a structure subset
                # or a degree-conditional keyword count); that projection conflict
                # must not discard the valid requirement itself.
                staged_llm = copy.deepcopy(llm_primary_top_level_props.get(top_key, {}))
                scoped_props = copy.deepcopy(props)
                if top_key == "document_structure" and isinstance(scoped_props.get("ordered_roles"), list):
                    incoming_order = scoped_props.pop("ordered_roles")
                    groups = staged_llm.setdefault("ordered_role_groups", [])
                    # A deterministic requirement may already have established
                    # one valid order before the first fresh LLM projection is
                    # seen.  Keep that order as a separate scope rather than
                    # overwriting it or inventing one global order.
                    baseline_order = spec.get(top_key, {}).get("ordered_roles")
                    if isinstance(baseline_order, list) and baseline_order and baseline_order not in groups:
                        groups.append(copy.deepcopy(baseline_order))
                    existing_order = staged_llm.get("ordered_roles")
                    if isinstance(existing_order, list) and existing_order and existing_order not in groups:
                        groups.append(copy.deepcopy(existing_order))
                    if incoming_order and incoming_order not in groups:
                        groups.append(copy.deepcopy(incoming_order))
                    if not isinstance(existing_order, list) or not existing_order:
                        staged_llm["ordered_roles"] = copy.deepcopy(incoming_order)
                    primary_order = staged_llm.get("ordered_roles")
                    if isinstance(primary_order, list):
                        staged_llm["ordered_role_groups"] = [
                            group for group in groups if group != primary_order
                        ]
                projection_merge = (
                    _merge_cover_projection
                    if top_key == "cover"
                    else _merge_document_structure_projection
                    if top_key == "document_structure"
                    else _merge_scoped_projection
                )
                projection_conflicts = [
                    (target_roles[0], key, old, new)
                    for key, old, new in projection_merge(staged_llm, scoped_props)
                ]
                for target_role, key, old, new in projection_conflicts:
                    conflicts.append({
                        "type": "llm_role_projection_conflict", "role": target_role,
                        "property": key, "existing_value": old, "new_value": new,
                        "clause_ids": sorted(clause_ids),
                    })
                # Projection conflicts are audit findings, not a reason to
                # discard the whole clause-scoped requirement.  The previous
                # all-or-nothing branch silently dropped later cover/object/
                # structure fragments, which made a valid response appear
                # incomplete after merging.
                llm_primary_top_level_props[top_key] = staged_llm
                # LLM-primary semantics override only the properties it
                # explicitly resolved, while scoped collections are unioned
                # into deterministic content already present in ``spec``.
                baseline_probe = copy.deepcopy(preserved.get(top_key, {}))
                baseline_conflicts = (
                    _merge_document_structure_projection(baseline_probe, props)
                    if top_key == "document_structure" else _deep_merge(baseline_probe, props)
                )
                for key, old, new in baseline_conflicts:
                    conflicts.append({
                        "type": "rule_llm_conflict", "role": target_roles[0],
                        "property": key, "rule_value": old, "llm_value": new,
                        "clause_ids": sorted(clause_ids),
                    })
                # Rebuild the shared projection from the deterministic
                # baseline plus the complete canonical LLM projection.  For
                # ``cover`` this is important: applying each local variant
                # directly to the already-merged cover can overwrite an
                # earlier field order and create duplicate global orders.
                merged_top_level = copy.deepcopy(
                    preserved.get(top_key, {}) if top_key == "cover"
                    else spec.get(top_key, {})
                )
                scoped_baseline_conflicts = (
                    _merge_cover_projection(
                        merged_top_level, staged_llm, prefer_incoming=True,
                    )
                    if top_key == "cover"
                    else _merge_document_structure_projection(
                        merged_top_level, scoped_props, prefer_incoming=True,
                    )
                    if top_key == "document_structure"
                    else _merge_scoped_projection(
                        merged_top_level, scoped_props, prefer_incoming=True,
                    )
                )
                for key, old, new in scoped_baseline_conflicts:
                    conflicts.append({
                        "type": "rule_llm_conflict", "role": target_roles[0],
                        "property": key, "rule_value": old, "llm_value": new,
                        "clause_ids": sorted(clause_ids),
                    })
                if top_key == "document_structure":
                    if isinstance(staged_llm.get("ordered_roles"), list):
                        merged_top_level["ordered_roles"] = copy.deepcopy(
                            staged_llm["ordered_roles"]
                        )
                    if isinstance(staged_llm.get("ordered_role_groups"), list):
                        merged_top_level["ordered_role_groups"] = copy.deepcopy(
                            staged_llm["ordered_role_groups"]
                        )
                spec[top_key] = merged_top_level
                merge_conflicts = []
        else:
            if source_scope is not None and role in CONTENT_INSTANCE_ROLES:
                # A source-scoped style is compiled only onto the explicit
                # content instances after every response item has been read.
                # It must never leak into the shared role default.
                merge_conflicts = []
            elif role in CONTENT_INSTANCE_ROLES:
                merge_conflicts = _merge_role_group(spec["roles"], target_roles, normalized_props)
                # Literal-content requirements may legitimately use a style
                # override for this particular instance.  The instance keeps
                # the full normalized style properties; the role stores only
                # the compatible shared/default subset.
                merge_conflicts = []
            else:
                # Apply the same LLM-primary rule to shared semantic roles.
                # Conflicts among LLM items remain strict; conflicts with the
                # deterministic baseline are recorded as audit findings.
                staged_llm_roles = copy.deepcopy(llm_primary_role_props)
                projection_conflicts: list[tuple[str, str, Any, Any]] = []
                for target_role in target_roles:
                    projection_conflicts.extend(
                        (target_role, key, old, new)
                        for key, old, new in _deep_merge(
                            staged_llm_roles.setdefault(target_role, {}), normalized_props
                        )
                    )
                for target_role, key, old, new in projection_conflicts:
                    conflicts.append({
                        "type": "llm_role_projection_conflict", "role": target_role,
                        "property": key, "existing_value": old, "new_value": new,
                        "clause_ids": sorted(clause_ids),
                    })
                if not projection_conflicts:
                    llm_primary_role_props = staged_llm_roles
                    for target_role in target_roles:
                        baseline_probe = copy.deepcopy(baseline_roles.get(target_role, {}))
                        baseline_conflicts = _deep_merge(baseline_probe, normalized_props)
                        for key, old, new in baseline_conflicts:
                            conflicts.append({
                                "type": "rule_llm_conflict", "role": target_role,
                                "property": key, "rule_value": old, "llm_value": new,
                                "clause_ids": sorted(clause_ids),
                            })
                        target_spec = copy.deepcopy(spec["roles"].get(target_role, {}))
                        _deep_overlay(target_spec, normalized_props)
                        spec["roles"][target_role] = target_spec
                merge_conflicts = []
        if merge_conflicts:
            conflicts.extend({"type": "llm_internal_conflict", "role": target_role, "property": key,
                              "existing_value": old, "new_value": new, "clause_ids": sorted(clause_ids)}
                             for target_role, key, old, new in merge_conflicts)
            audit.append({"accepted": False, "reason": "llm_internal_conflict", "response": item}); continue
        for target_role in target_roles:
            req = {"id": allocate_requirement_id(), "role": target_role,
                   "properties": _requirement_properties_for_role(role, props),
                   "evidence_ids": sorted(cited_evidence),
                   "clause_ids": sorted(clause_ids), "resolved_by": "llm", "confidence": float(confidence),
                   "source_text": " | ".join(clause_map[cid]["text"] for cid in sorted(clause_ids)),
                   "reason": reason.strip()}
            units = requirement_evaluation_units(
                review_map, clause_map, sorted(clause_ids),
                (response.get("provenance") or {}).get("source_sha256", ""),
            )
            if units:
                req["evaluation_units"] = units
            if field_instance_ids:
                req["field_instance_ids"] = list(field_instance_ids)
            if "source_fragment_clause_ids" in item:
                req["source_fragment_clause_ids"] = copy.deepcopy(
                    item["source_fragment_clause_ids"]
                )
            if source_scope is not None:
                req["source_scope"] = copy.deepcopy(source_scope)
                scoped_requirement_rows.append((item_index, req["id"], copy.deepcopy(source_scope)))
            for field in ("applicability", "input_prerequisites", "verification"):
                if field in item:
                    req[field] = copy.deepcopy(item[field])
            spec["requirements"].append(req); item_requirements.append(req)
        accepted_indexes.add(item_index)
        audit.append({"accepted": True, "response_index": item_index,
                      "requirement_ids": [r["id"] for r in item_requirements],
                      "role": role, "normalized_roles": list(target_roles)})

    # Resolve a reviewed source range against literal content instances only.
    # The reviewer supplies exact clause IDs; this code never expands prose
    # such as “above”, “first item”, or “the following rule” into a target.
    for response_index, requirement_id, source_scope in scoped_requirement_rows:
        requirement = next((item for item in spec["requirements"]
                            if item.get("id") == requirement_id), None)
        if not isinstance(requirement, dict):
            continue
        target_clause_ids = list(source_scope.get("target_clause_ids") or [])
        role = str(requirement.get("role") or "")
        selected_ids: set[str] = set()
        resolution_errors: list[str] = []
        target_clause_id_set = set(target_clause_ids)
        for target_clause_id in target_clause_ids:
            candidates = [
                instance for instance in spec["content_instances"]
                if isinstance(instance, dict) and instance.get("role") == role
                and target_clause_id in set(instance.get("clause_ids") or [])
            ]
            out_of_scope_candidates = [
                instance for instance in candidates
                if not set(instance.get("clause_ids") or []) <= target_clause_id_set
            ]
            if out_of_scope_candidates:
                resolution_errors.append(
                    f"source_scope_target_instance_contains_unselected_clause:{target_clause_id}"
                )
            if len(candidates) != 1:
                resolution_errors.append(
                    f"source_scope_target_instance_count:{target_clause_id}:{len(candidates)}"
                )
                continue
            selected_ids.add(str(candidates[0].get("id")))
        if not resolution_errors and selected_ids:
            style_properties = _style_properties_for_role(role, requirement.get("properties", {}))
            for instance in spec["content_instances"]:
                if not isinstance(instance, dict) or instance.get("id") not in selected_ids:
                    continue
                staged_style = copy.deepcopy(instance.get("style_properties", {}))
                style_conflicts = _deep_merge(staged_style, style_properties)
                if style_conflicts:
                    resolution_errors.extend(
                        f"source_scope_style_conflict:{instance.get('id')}:{path}"
                        for path, _old, _new in style_conflicts
                    )
                else:
                    instance["style_properties"] = staged_style
            if not resolution_errors:
                requirement["field_instance_ids"] = sorted(selected_ids)
                requirement["source_scope"]["target_clause_ids"] = target_clause_ids
        if resolution_errors:
            spec["requirements"] = [
                item for item in spec["requirements"] if item.get("id") != requirement_id
            ]
            accepted_indexes.discard(response_index)
            conflicts.append({
                "type": "source_scope_binding",
                "reason": resolution_errors,
                "requirement_id": requirement_id,
                "response_index": response_index,
                "source_scope": source_scope,
            })
            for record in audit:
                if record.get("response_index") == response_index and record.get("accepted") is True:
                    record["accepted"] = False
                    record["reason"] = "source_scope_target_instance_unresolved"
                    record["source_scope_errors"] = resolution_errors
                    record.pop("requirement_ids", None)

    # Shared content styles without a literal or instance scope are explicit
    # role defaults, not local overrides. Rebuild this projection from accepted
    # records only; neither a stale baseline nor item order may win a conflict.
    shared_content_defaults = {}
    shared_content_conflicts = set()
    for requirement in spec["requirements"]:
        role = requirement.get("role")
        props = requirement.get("properties", {})
        if (role not in CONTENT_INSTANCE_ROLES or role == "body_text"
                or requirement.get("field_instance_ids")
                or requirement.get("source_scope") or "text" in props
                or requirement.get("applicability")):
            continue
        target = shared_content_defaults.setdefault(role, {})
        for path, old, new in _deep_merge(target, _style_properties_for_role(role, props)):
            shared_content_conflicts.add(role)
            conflicts.append({"type": "llm_internal_conflict", "role": role,
                              "property": path, "existing_value": old,
                              "new_value": new, "reason": "conflicting_shared_content_defaults"})
    for role, props in shared_content_defaults.items():
        if role not in shared_content_conflicts:
            _deep_overlay(spec["roles"].setdefault(role, {}), props)

    spec["content_instances"] = [
        item for item in spec["content_instances"]
        if not (isinstance(item, dict) and item.get("id") not in confirmed_external_instances
                and isinstance(item.get("clause_ids"), list)
                and any(isinstance(cid, str) and cid.startswith("STRUCT-")
                        for cid in item["clause_ids"]))
    ]
    isolated_projections = _isolate_reviewed_rule_projections(
        spec, rule_spec, clause_map, review_map, accepted_indexes,
        top_level_key_by_role,
    )
    if isolated_projections:
        audit.append({"type": "reviewed_rule_projection_isolation",
                      "changes": isolated_projections})

    # In a complete evidence-bound review, explicit shared body-text style
    # requirements take precedence over a contaminated deterministic baseline
    # (for example, a mixed title/abstract sentence misread as body text).
    # Literal content roles remain represented by their instance records.
    if "body_text" in llm_shared_role_props:
        spec["roles"]["body_text"] = copy.deepcopy(llm_shared_role_props["body_text"])

    for cid in covered:
        indexes = set(review_map[cid]["requirement_indexes"])
        if not indexes <= accepted_indexes or not any(
            isinstance(requirements[i], dict)
            and cid in set(requirements[i].get("clause_ids") or [])
            for i in indexes if isinstance(i, int) and 0 <= i < len(requirements)
        ):
            conflicts.append({"type": "llm_contract", "reason": "covered_clause_not_backed_by_accepted_requirement", "clause_id": cid})

    requirement_ids_by_index = {
        int(item["response_index"]): list(item.get("requirement_ids", []))
        for item in audit
        if item.get("accepted") and isinstance(item.get("response_index"), int)
    }
    spec["clause_compliance"] = build_clause_records(
        clauses, review_map, requirement_ids_by_index,
        accepted_requirement_indexes=accepted_indexes,
    )
    spec["compliance_summary"] = compliance_report(spec["clause_compliance"], "full", "analysis")

    # Rules are a cross-check only.  They may expose a missed property, but do
    # not silently overwrite the LLM-primary interpretation.
    for role, rule_props in [("page", rule_spec.get("page", {})), *list(rule_spec.get("roles", {}).items())]:
        if role == "body_text" and role in llm_shared_role_props:
            # The complete review has already replaced the shared body style;
            # comparing it with the known contaminated deterministic baseline
            # would report a stale conflict after the correct override.
            continue
        if role in CONTENT_INSTANCE_ROLES and isinstance(rule_props, dict):
            rule_props = _style_properties_for_role(role, rule_props)
        llm_props = spec.get("page", {}) if role == "page" else spec["roles"].get(role, {})
        probe = copy.deepcopy(llm_props)
        for key, old, new in _deep_merge(probe, rule_props):
            conflicts.append({"type": "rule_llm_conflict", "role": role, "property": key,
                              "llm_value": old, "rule_value": new})
        if rule_props and not llm_props:
            conflicts.append({"type": "rule_llm_gap", "role": role, "rule_properties": rule_props})
    # Requirements retain per-clause numbering details, but the role registry
    # consumed by the application must contain only executable shared style
    # defaults.  A later LLM requirement may have reintroduced a declarative
    # depth while merging, so sanitize once more at the boundary.
    spec["roles"] = document_font_safe_roles(spec, _sanitize_role_specs_for_backend(spec.get("roles", {})))
    # Preserve model-reported conflicts as typed semantic artifacts.  The
    # response contract requires an unresolved status; neither chunk order nor
    # merge order may choose a winner.  Each such record therefore gets an
    # explicit release blocker while remaining available to downstream audit.
    if isinstance(reported_conflicts, list) and reported_conflicts:
        spec["semantic_conflicts"] = copy.deepcopy(reported_conflicts)
    blocking_types = {"llm_contract", "llm_internal_conflict", "completeness", "llm_provenance"}
    blocking_conflicts = [item for item in conflicts if item.get("type") in blocking_types]
    unresolved_reported_conflicts = [
        {
            "type": "llm_reported_conflict",
            "conflict_index": index,
            "conflict_type": item.get("type"),
            "status": item.get("status"),
            "reason": item.get("reason"),
            "clause_ids": copy.deepcopy(item.get("clause_ids") or []),
            "evidence_ids": copy.deepcopy(item.get("evidence_ids") or []),
        }
        for index, item in enumerate(reported_conflicts if isinstance(reported_conflicts, list) else [])
        if isinstance(item, dict)
        and item.get("status") in {"unresolved", "requires_human_review"}
    ]
    blocking_conflicts.extend(unresolved_reported_conflicts)
    if blocking_conflicts:
        spec["blocking_errors"] = copy.deepcopy(blocking_conflicts)
    if unresolved or missing or blocking_conflicts:
        spec["status"] = "needs_clarification"
    # Keep conditional headers clause-scoped all the way through the accepted
    # format-spec.  A role-wide left_text is a lossy projection when TOC and
    # appendix clauses carry different applicability; only style properties
    # remain in the shared role in that case.
    compiled_header_rules, header_scope_findings = compile_header_scope_rules(spec)
    if compiled_header_rules:
        spec["header_scope_rules"] = compiled_header_rules
        header_role = spec.get("roles", {}).get("header")
        if isinstance(header_role, dict):
            header_role.pop("header_content", None)
            if not header_role:
                spec["roles"].pop("header", None)
    scope_errors = [item for item in header_scope_findings if item.get("severity") == "error"]
    if scope_errors:
        scope_blocker = {"type": "header_scope_compile", "findings": scope_errors}
        spec.setdefault("blocking_errors", []).append(scope_blocker)
        spec["status"] = "needs_clarification"
        conflicts.append(scope_blocker)
        blocking_conflicts.append(scope_blocker)
    audit.append({
        "type": "post_merge_gate",
        "status": "blocked" if (unresolved or missing or blocking_conflicts) else "accepted",
        "unresolved_clause_ids": sorted(unresolved),
        "missing_clause_ids": sorted(missing),
        "blocking_conflict_count": len(blocking_conflicts),
        "unresolved_reported_conflict_count": len(unresolved_reported_conflicts),
        "accepted_requirement_count": len(spec.get("requirements", [])),
        "semantic_review_required": bool(unresolved or missing or blocking_conflicts),
        "output_spec_sha256": sha256_json(spec),
        "compliance_summary_sha256": sha256_json(spec.get("compliance_summary", {})),
        "conflicts_sha256": sha256_json(conflicts),
    })
    audit[0].update({
        "output_spec_sha256": sha256_json(spec),
        "conflicts_sha256": sha256_json(conflicts),
        "transformation_receipt": "complete_input_output_hashes_and_post_merge_gate",
    })
    return spec, conflicts, audit


def _narrow_rule_spec_for_chunk(rule_spec: dict[str, Any], clauses: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep only deterministic requirements that can be safely reused here.

    The complete deterministic rule spec may contain hundreds of role variants
    for unrelated evidence occurrences.  Supplying all of them to every LLM
    chunk encourages spurious ``existing_requirement_id`` references.  An
    existing requirement is eligible for reuse only when its canonical source
    text exactly matches a clause in this chunk and its cited evidence overlaps
    that same chunk.  The original full rule spec remains available to the
    post-merge deterministic cross-check.
    """
    narrowed = copy.deepcopy(rule_spec or {})
    clause_texts = {
        _normalized_exact_text(clause.get("text", ""))
        for clause in clauses
        if isinstance(clause, dict) and clause.get("text")
    }
    clause_evidence_ids = {
        str(evidence_id)
        for clause in clauses
        if isinstance(clause, dict)
        for evidence_id in (clause.get("evidence_ids") or [])
    }
    eligible: list[dict[str, Any]] = []
    for requirement in rule_spec.get("requirements", []) if isinstance(rule_spec, dict) else []:
        if not isinstance(requirement, dict):
            continue
        source_text = _normalized_exact_text(requirement.get("source_text", ""))
        requirement_evidence_ids = {str(item) for item in (requirement.get("evidence_ids") or [])}
        matching_clause_ids = [
            str(clause.get("id"))
            for clause in clauses
            if isinstance(clause, dict)
            and _normalized_exact_text(clause.get("text", "")) == source_text
            and requirement_evidence_ids & {str(item) for item in (clause.get("evidence_ids") or [])}
        ]
        if source_text and source_text in clause_texts and matching_clause_ids:
            candidate = copy.deepcopy(requirement)
            # Request-only routing metadata; it is not accepted as part of
            # the emitted requirement contract and is removed by the model.
            candidate["_eligible_clause_ids"] = matching_clause_ids
            eligible.append(candidate)
    narrowed["requirements"] = eligible
    return narrowed


def _validate_host_review_chunk_size(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("host review chunk size must be a positive integer")
    return value


def _chunk_projection(request_chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the source-bound projection recorded in the chunk manifest.

    IDs alone are not a sufficient projection: a packet can preserve every
    clause/evidence ID while changing the text the host Agent actually sees.
    Keep the manifest compact, but include a digest of the complete semantic
    packet (everything except the separately checked provenance envelope).
    The merge/bridge validator additionally regenerates the packets from the
    full request, so this digest is an audit aid rather than the sole gate.
    """
    projection: list[dict[str, Any]] = []
    for chunk in request_chunks:
        batch = chunk.get("batch") if isinstance(chunk, dict) else {}
        clauses = chunk.get("clauses") if isinstance(chunk, dict) else []
        evidence = chunk.get("evidence_context") if isinstance(chunk, dict) else {}
        continuity = chunk.get("source_continuity_context") if isinstance(chunk, dict) else {}
        continuity_ids: list[str] = []
        if isinstance(continuity, dict):
            for key in ("preceding_clauses", "following_clauses"):
                values = continuity.get(key)
                if isinstance(values, list):
                    continuity_ids.extend(
                        str(item.get("id"))
                        for item in values
                        if isinstance(item, dict) and item.get("id")
                    )
        projection.append({
            "index": batch.get("index") if isinstance(batch, dict) else None,
            "count": batch.get("count") if isinstance(batch, dict) else None,
            "clause_ids": [
                str(item.get("id")) for item in clauses
                if isinstance(item, dict) and item.get("id")
            ] if isinstance(clauses, list) else [],
            "evidence_ids": sorted(str(key) for key in evidence)
            if isinstance(evidence, dict) else [],
            "continuity_clause_ids": continuity_ids,
            "packet_sha256": sha256_json({
                key: copy.deepcopy(value)
                for key, value in chunk.items()
                if key != "provenance"
            }) if isinstance(chunk, dict) else None,
        })
    return projection


def _evidence_doc_from_full_request(full_request: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the exact evidence projection used to build host chunks."""
    evidence_context = full_request.get("evidence_context")
    if not isinstance(evidence_context, dict):
        raise ValueError("host-agent full request is missing evidence_context")
    return {
        "evidence": [
            copy.deepcopy(item)
            for item in evidence_context.values()
            if isinstance(item, dict) and item.get("id")
        ],
        "page_evidence": copy.deepcopy(full_request.get("page_evidence", {})),
        "structure_evidence": copy.deepcopy(
            full_request.get("document_structure", {})
        ),
        # The compact contract does not expose a separate structure-page map.
        # Keep this explicit so the reconstruction cannot silently inherit a
        # value from a different run.
        "structure_page_evidence": {},
    }


def validate_host_review_chunk_source_projection(
    full_request: dict[str, Any],
    request_chunks: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> None:
    """Reject chunks that are self-consistent but not source-derived.

    This is intentionally called both before native host calls and again at
    merge time.  A local editor, a stale response directory, or a malicious
    packet cannot change clause/evidence text while preserving IDs and its
    own per-chunk hashes.
    """
    if not isinstance(full_request, dict):
        raise ValueError("host-agent full request must be an object")
    provenance = full_request.get("provenance")
    clauses = full_request.get("clauses")
    if not isinstance(provenance, dict) or not isinstance(clauses, list):
        raise ValueError("host-agent full request is missing provenance or clauses")
    source_sha256 = provenance.get("source_sha256")
    if not isinstance(source_sha256, str) or not source_sha256:
        raise ValueError("host-agent full request is missing provenance.source_sha256")
    if not isinstance(manifest, dict):
        raise ValueError("host-agent review manifest must be an object")
    chunk_size = manifest.get("chunk_size")
    chunk_size = _validate_host_review_chunk_size(chunk_size)
    expected_chunks = _build_host_review_chunks(
        full_request,
        clauses,
        _evidence_doc_from_full_request(full_request),
        source_sha256,
        chunk_size,
    )
    if not isinstance(request_chunks, list):
        raise ValueError("host-agent request chunks must be a JSON array")
    # Report identity failures before the larger projection comparison.  This
    # keeps a stale/misbound packet diagnosable even when its other fields also
    # differ, and it prevents a generic projection error from hiding the
    # security-relevant provenance mismatch.
    for index, actual in enumerate(request_chunks[:len(expected_chunks)]):
        expected_provenance = expected_chunks[index].get("provenance", {})
        actual_provenance = actual.get("provenance") if isinstance(actual, dict) else None
        if not isinstance(actual_provenance, dict):
            raise ValueError(
                f"host-agent request chunk {index + 1}/{len(expected_chunks)} provenance is missing"
            )
        for key in ("version", "origin", "source_sha256", "evidence_sha256",
                    "clause_sha256", "request_sha256", "run_id"):
            if key in expected_provenance and actual_provenance.get(key) != expected_provenance.get(key):
                raise ValueError(
                    f"host-agent request chunk {index + 1}/{len(expected_chunks)} "
                    f"provenance {key} does not match the deterministic source projection"
                )
    if canonical_json(expected_chunks) != canonical_json(request_chunks):
        expected_count = len(expected_chunks)
        actual_count = len(request_chunks)
        for index in range(min(expected_count, actual_count or 0)):
            if canonical_json(expected_chunks[index]) != canonical_json(request_chunks[index]):
                raise ValueError(
                    "host-agent request chunk does not match the deterministic "
                    f"source projection at index {index + 1}/{expected_count}"
                )
        raise ValueError(
            "host-agent request chunks do not match the deterministic source projection "
            f"(expected {expected_count}, observed {actual_count})"
        )


def _continuity_clause_projection(clause: dict[str, Any]) -> dict[str, Any]:
    """Expose only bounded source order/text needed across a chunk boundary."""
    return {
        key: copy.deepcopy(clause[key])
        for key in (
            "id", "text", "evidence_ids", "source_kind", "location",
            "part_index", "source_span",
        )
        if key in clause
    }


def _source_continuity_context(
    clauses: list[dict[str, Any]], start: int, end: int, *, radius: int = 3,
) -> dict[str, Any]:
    """Provide adjacent source clauses without expanding the response scope.

    Chunk responses must still cover exactly their own clause IDs.  The
    bounded context exists to prevent a declaration or other fixed source
    paragraph from being semantically re-started at a chunk boundary.
    """
    before = [
        _continuity_clause_projection(item)
        for item in clauses[max(0, start - radius):start]
    ]
    after = [
        _continuity_clause_projection(item)
        for item in clauses[end:min(len(clauses), end + radius)]
    ]
    return {
        "policy": "orientation_only_not_for_review",
        "preceding_clauses": before,
        "following_clauses": after,
    }


def _source_atomic_chunks(
    clauses: list[dict[str, Any]], chunk_size: int,
) -> tuple[list[list[dict[str, Any]]], list[tuple[int, int]]]:
    """Keep physical occurrences and bounded fixed declarations together."""
    groups: list[list[dict[str, Any]]] = []
    group_keys: list[tuple[Any, ...]] = []
    for clause in clauses:
        evidence_ids = tuple(sorted(
            str(value) for value in (clause.get("evidence_ids") or []) if value
        ))
        if not evidence_ids:
            key = ("clause", str(clause.get("id") or len(groups)))
        else:
            location = clause.get("location") if isinstance(clause.get("location"), dict) else {}
            key = (
                "evidence_occurrence", evidence_ids,
                json.dumps(location, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            )
        if groups and key == group_keys[-1]:
            groups[-1].append(clause)
        else:
            groups.append([clause])
            group_keys.append(key)

    # A fixed declaration's heading and final body paragraph can have distinct
    # evidence IDs. A chunk boundary between them leaves the latter without a
    # heading-backed candidate, so keep the contiguous source span atomic.
    # This only changes packet boundaries: the model still decides whether the
    # source is a declaration, and the exact evidence/candidate checks remain.
    declaration_groups: list[list[dict[str, Any]]] = []
    group_index = 0
    while group_index < len(groups):
        group = groups[group_index]
        if not any(is_source_region_heading(item.get("text")) for item in group):
            declaration_groups.append(group)
            group_index += 1
            continue
        source_part = next(
            (
                item.get("location", {}).get("part")
                for item in group
                if isinstance(item.get("location"), dict)
            ),
            None,
        )
        joined = list(group)
        group_index += 1
        while group_index < len(groups):
            following = groups[group_index]
            next_part = next(
                (
                    item.get("location", {}).get("part")
                    for item in following
                    if isinstance(item.get("location"), dict)
                ),
                None,
            )
            if next_part != source_part or any(
                is_fixed_declaration_boundary(item.get("text")) for item in following
            ):
                break
            joined.extend(following)
            group_index += 1
        declaration_groups.append(joined)
    groups = declaration_groups

    chunks: list[list[dict[str, Any]]] = []
    bounds: list[tuple[int, int]] = []
    current: list[dict[str, Any]] = []
    current_start = 0
    consumed = 0
    for group in groups:
        if current and len(current) + len(group) > chunk_size:
            chunks.append(current)
            bounds.append((current_start, consumed))
            current = []
            current_start = consumed
        current.extend(group)
        consumed += len(group)
    if current:
        chunks.append(current)
        bounds.append((current_start, consumed))
    if not chunks:
        chunks = [[]]
        bounds = [(0, 0)]
    return chunks, bounds


def _build_host_review_chunks(
    full_request: dict[str, Any],
    clauses: list[dict[str, Any]],
    evidence_doc: dict[str, Any],
    source_sha256: str,
    chunk_size: int,
) -> list[dict[str, Any]]:
    """Build bounded, evidence-bound requests for the current host Agent.

    This function is deliberately offline.  It only prepares packets; the
    Agent that invoked the skill is responsible for producing each JSON
    response with its current runtime model.
    """
    chunk_size = _validate_host_review_chunk_size(chunk_size)
    chunks, chunk_bounds = _source_atomic_chunks(clauses, chunk_size)
    request_chunks: list[dict[str, Any]] = []
    all_evidence = {
        str(item.get("id")): item
        for item in evidence_doc.get("evidence", [])
        if isinstance(item, dict) and item.get("id")
    }
    for index, chunk in enumerate(chunks):
        start, end = chunk_bounds[index]
        chunk_ids = {cid for clause in chunk for cid in clause.get("evidence_ids", [])}
        chunk_evidence = copy.deepcopy(evidence_doc)
        chunk_evidence["evidence"] = [item for eid, item in all_evidence.items() if eid in chunk_ids]
        chunk_rule_spec = _narrow_rule_spec_for_chunk(full_request.get("rule_spec", {}), chunk)
        chunk_request = build_llm_request(
            [], chunk, chunk_evidence, chunk_rule_spec, "full",
            contract_version=str(full_request.get("contract_version") or HOST_REVIEW_CONTRACT_V2),
        )
        held_clause_ids = sorted({item["id"] for item in chunk} & set(
            full_request.get(UNBOUND_ORDERED_SCOPE_CLAUSES, [])
        ))
        if held_clause_ids:
            chunk_request[UNBOUND_ORDERED_SCOPE_CLAUSES] = held_clause_ids
            chunk_request["instructions"].append(_UNBOUND_ORDERED_SCOPE_INSTRUCTION)
        if isinstance(full_request.get("runtime_context"), dict):
            chunk_request["runtime_context"] = copy.deepcopy(full_request["runtime_context"])
        case_id = full_request.get("case_id")
        if case_id is None and isinstance(full_request.get("runtime_context"), dict):
            case_id = full_request["runtime_context"].get("case_id")
        if case_id is not None:
            chunk_request["case_id"] = copy.deepcopy(case_id)
        chunk_request["source_continuity_context"] = _source_continuity_context(
            clauses, start, end,
        )
        chunk_request["batch"] = {
            "index": index + 1,
            "count": len(chunks),
            "clause_ids": [clause.get("id") for clause in chunk],
            "response_filename": f"llm-response-chunk-{index + 1:04d}.json",
        }
        chunk_request = attach_request_provenance(
            chunk_request,
            source_sha256=source_sha256,
            evidence_doc=chunk_evidence,
            clauses=chunk,
            run_id=full_request.get("provenance", {}).get("run_id"),
            origin=HOST_AGENT_ORIGIN,
        )
        # Chunk hashes must describe the exact packet visible to the host,
        # rather than rich extraction fields intentionally omitted from the
        # compact request.  The full request keeps its own rich evidence
        # identity; the chunk carries a separately verifiable projection.
        chunk_request["provenance"]["evidence_sha256"] = sha256_json(
            evidence_payload({
                "evidence": list(chunk_request.get("evidence_context", {}).values()),
                "page_evidence": chunk_request.get("page_evidence", {}),
                "structure_evidence": chunk_request.get("document_structure", {}),
                "structure_page_evidence": {},
            })
        )
        chunk_request["provenance"]["clause_sha256"] = sha256_json(
            chunk_request.get("clauses", [])
        )
        chunk_request["provenance"]["request_sha256"] = request_body_sha256(
            chunk_request
        )
        request_chunks.append(chunk_request)
    return request_chunks


def prepare_host_agent_review_packets(
    full_request: dict[str, Any],
    clauses: list[dict[str, Any]],
    evidence_doc: dict[str, Any],
    source_sha256: str,
    out: Path,
    *,
    chunk_size: int = DEFAULT_HOST_REVIEW_CHUNK_SIZE,
) -> dict[str, Any]:
    """Persist the offline protocol consumed by the current host Agent."""
    write_json(out / "llm-request.json", full_request)
    request_chunks = _build_host_review_chunks(
        full_request, clauses, evidence_doc, source_sha256, chunk_size,
    )
    write_json(out / "llm-request-chunks.json", request_chunks)
    response_files = [item["batch"]["response_filename"] for item in request_chunks]
    manifest = {
        "schema_version": "1.0",
        "protocol": "host_agent_semantic_review",
        "contract_version": full_request.get("contract_version", HOST_REVIEW_CONTRACT_V2),
        "origin": full_request.get("provenance", {}).get("origin"),
        "request_body_sha256": request_body_sha256(full_request),
        "request_envelope_sha256": request_envelope_sha256(full_request),
        "request_path": "llm-request.json",
        "request_chunks_path": "llm-request-chunks.json",
        "response_files": response_files,
        "chunk_count": len(request_chunks),
        "chunk_size": chunk_size,
        "clause_count": len(clauses),
        "chunk_projection_sha256": sha256_json(_chunk_projection(request_chunks)),
        "runtime_context": copy.deepcopy(full_request.get("runtime_context")),
        "instructions": [
            "The host Agent must generate each response with its current runtime model.",
            "The project performs no provider/API call and must not receive an API key.",
            "Automatic native bridge runs bind provenance from the current invocation; the model must not author or copy long hashes.",
            "Offline/manual response files must include the exact chunk provenance before deterministic merge.",
            "Every supplied clause must appear exactly once in that chunk's clause_reviews.",
            "For contract 3.0, requirements[].clause_ids is authoritative; reverse requirement indexes are derived by code after validation.",
            "Run merge_host_agent_review.py only after every response file exists.",
        ],
    }
    write_json(out / "host-agent-review-manifest.json", manifest)
    return manifest


def _manifest_path(review_dir: Path, value: str) -> Path:
    root = review_dir.resolve()
    path = Path(value)
    resolved = (path if path.is_absolute() else root / path).resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError(
            f"manifest path escapes its run directory: {value!r} -> {resolved}"
        )
    return resolved


def _merge_output_path(review_dir: Path, value: Path) -> Path:
    """Resolve an output below the enclosing run directory, never elsewhere."""
    run_root = review_dir.resolve().parent
    resolved = value.expanduser().resolve()
    if resolved == run_root or run_root not in resolved.parents:
        raise ValueError(
            f"merge output escapes its run directory: {value} -> {resolved}"
        )
    return resolved


def _write_json_artifacts_atomic(
    artifacts: list[tuple[Path, Any]],
    *,
    commit_marker_path: Path,
    commit_root: Path,
    commit_metadata: dict[str, Any],
) -> None:
    """Publish data first and an integrity marker last.

    Individual renames are atomic, but a process or machine crash can happen
    between them. Downstream stages therefore trust the group only when the
    final commit marker exists and hashes every published artifact.
    """
    if not artifacts:
        return
    paths = [path for path, _ in artifacts]
    if len(set(paths)) != len(paths):
        raise ValueError("merge artifacts must use distinct output paths")
    commit_root = commit_root.resolve()
    marker_path = commit_marker_path.resolve()
    if marker_path == commit_root or commit_root not in marker_path.parents:
        raise ValueError("merge commit marker must remain inside the commit root")
    if marker_path in {path.resolve() for path in paths}:
        raise ValueError("merge commit marker must be distinct from data artifacts")
    if marker_path.exists():
        raise ValueError(f"refusing to overwrite existing merge artifact: {marker_path}")
    for path in paths:
        resolved = path.resolve()
        if resolved == commit_root or commit_root not in resolved.parents:
            raise ValueError(f"merge artifact escapes commit root: {path} -> {resolved}")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError(f"refusing to overwrite existing merge artifact: {path}")
    temporary_paths: list[tuple[Path, Path]] = []
    published_paths: list[Path] = []
    marker_temporary: Path | None = None
    marker_published = False
    try:
        for path, value in artifacts:
            temporary = path.with_name(f".{path.name}.tmp-{uuid4().hex}")
            temporary.write_text(
                json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            temporary_paths.append((temporary, path))
        for temporary, path in temporary_paths:
            temporary.replace(path)
            published_paths.append(path)
        marker_payload = {
            **copy.deepcopy(commit_metadata),
            "artifacts": [
                {
                    "path": path.resolve().relative_to(commit_root).as_posix(),
                    "sha256": sha256_file(path),
                }
                for path in paths
            ],
        }
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_temporary = marker_path.with_name(
            f".{marker_path.name}.tmp-{uuid4().hex}"
        )
        marker_temporary.write_text(
            json.dumps(marker_payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        marker_temporary.replace(marker_path)
        marker_published = True
    except BaseException:
        # No target existed before this transaction. Remove only this
        # invocation's files; a crash leaves no marker and is rejected by the
        # consumer, while an exception or interruption rolls back published files.
        if marker_published:
            try:
                marker_path.unlink()
            except OSError:
                pass
        for path in published_paths:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    finally:
        for temporary, _ in temporary_paths:
            if temporary.exists():
                temporary.unlink()
        if marker_temporary is not None and marker_temporary.exists():
            marker_temporary.unlink()


def merge_host_agent_review_packets(
    review_dir: Path,
    *,
    response_out: Path | None = None,
    response_projector: Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], list[dict[str, Any]]]] | None = None,
    artifact_dir: Path | None = None,
    parent_receipt_path: Path | None = None,
    derivation_code_fingerprint_sha256: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and deterministically merge host-Agent chunk responses.

    ``response_projector`` may apply a named, source-bound code projection
    before validating the accepted response. Callers must provide an
    auditable deterministic projector; its returned audit records are kept in
    the merge receipt. The provider-authored response files are never changed.
    An optional, disjoint ``artifact_dir`` supports an append-only derived
    merge. Such a merge must cite and verify its accepted parent receipt; the
    original request, response files, and receipt remain read-only.
    """
    review_dir = review_dir.resolve()
    artifact_dir = (artifact_dir or review_dir).resolve()
    if artifact_dir != review_dir and (
        artifact_dir in review_dir.parents or review_dir in artifact_dir.parents
    ):
        raise ValueError("derived merge artifact directory must be disjoint from its read-only input directory")
    if artifact_dir != review_dir and parent_receipt_path is None:
        raise ValueError("a separate merge artifact directory requires --parent-receipt lineage")
    if parent_receipt_path is not None and artifact_dir == review_dir:
        raise ValueError("a parent-linked merge must write to a separate artifact directory")
    if parent_receipt_path is not None and response_projector is None:
        raise ValueError("a parent-linked merge requires an explicit deterministic response projector")
    if parent_receipt_path is not None and (
        not isinstance(derivation_code_fingerprint_sha256, str)
        or len(derivation_code_fingerprint_sha256) != 64
        or any(char not in "0123456789abcdef" for char in derivation_code_fingerprint_sha256)
    ):
        raise ValueError("a parent-linked merge requires the fixed derivation code fingerprint")
    manifest_path = review_dir / "host-agent-review-manifest.json"
    manifest = strict_json_loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("protocol") != "host_agent_semantic_review":
        raise ValueError("review manifest is not a host-agent semantic-review manifest")
    full_request = strict_json_loads(
        _manifest_path(review_dir, str(manifest.get("request_path", "llm-request.json"))).read_text(encoding="utf-8")
    )
    if not isinstance(full_request, dict) or not isinstance(full_request.get("provenance"), dict):
        raise ValueError("host-agent full request is missing an object provenance")
    request_chunks = strict_json_loads(
        _manifest_path(review_dir, str(manifest.get("request_chunks_path", "llm-request-chunks.json"))).read_text(encoding="utf-8")
    )
    response_files = manifest.get("response_files")
    if not isinstance(request_chunks, list) or not request_chunks:
        raise ValueError("host-agent request chunks are missing or empty")
    declared_chunk_count = manifest.get("chunk_count")
    if (isinstance(declared_chunk_count, bool)
            or not isinstance(declared_chunk_count, int)
            or declared_chunk_count != len(request_chunks)):
        raise ValueError("host-agent manifest chunk_count does not match request chunks")
    if not isinstance(response_files, list) or len(response_files) != len(request_chunks):
        raise ValueError("host-agent response file manifest does not match request chunks")
    if any(not isinstance(item, str) or not item.strip() for item in response_files):
        raise ValueError("host-agent response file manifest contains a non-string path")
    if len(set(response_files)) != len(response_files):
        raise ValueError("host-agent response file manifest contains duplicate paths")
    if not isinstance(full_request, dict):
        raise ValueError("host-agent full request must be an object")
    # Rebuild the complete visible packet from the frozen full request before
    # trusting any response file.  Per-chunk hashes below are necessary but
    # not sufficient: a tampered packet can otherwise preserve its own IDs
    # and hashes while changing the text shown to the model.
    validate_host_review_chunk_source_projection(
        full_request, request_chunks, manifest,
    )
    declared_projection_sha = manifest.get("chunk_projection_sha256")
    if not isinstance(declared_projection_sha, str) or declared_projection_sha != sha256_json(
        _chunk_projection(request_chunks)
    ):
        raise ValueError("host-agent chunk projection does not match its declared manifest")

    response_out_path = (
        _merge_output_path(artifact_dir, response_out)
        if response_out is not None else None
    )
    merge_receipt_path = artifact_dir / "merge-receipt.json"
    ledger_path = artifact_dir / "semantic-review-ledger.json"
    merge_commit_path = artifact_dir / "merge-commit.json"
    if response_out_path and response_out_path == merge_receipt_path:
        raise ValueError("merged response and merge receipt must use distinct paths")
    if response_out_path and response_out_path.exists():
        raise ValueError(f"refusing to overwrite existing merge artifact: {response_out_path}")
    if merge_receipt_path.exists():
        raise ValueError(f"refusing to overwrite existing merge artifact: {merge_receipt_path}")

    parent_receipt: dict[str, Any] | None = None
    parent_receipt_sha256: str | None = None
    parent_aggregate_sha256: str | None = None
    if parent_receipt_path is not None:
        parent_path = parent_receipt_path.expanduser().resolve()
        if parent_path in {merge_receipt_path, ledger_path, merge_commit_path, response_out_path}:
            raise ValueError("parent merge receipt cannot be an output artifact")
        parent_receipt = strict_json_loads(parent_path.read_text(encoding="utf-8"))
        if not isinstance(parent_receipt, dict) or parent_receipt.get("status") != "merged":
            raise ValueError("parent merge receipt is not an accepted merged receipt")
        expected_run_id = full_request["provenance"].get("run_id")
        expected_request_sha = full_request["provenance"].get("request_sha256")
        if (parent_receipt.get("run_id") != expected_run_id
                or parent_receipt.get("request_sha256") != expected_request_sha):
            raise ValueError("parent merge receipt is bound to a different run or request")
        parent_request_code_fingerprint = full_request.get("runtime_context", {}).get(
            "code_fingerprint_sha256"
        )
        if (
            not isinstance(parent_request_code_fingerprint, str)
            or len(parent_request_code_fingerprint) != 64
            or any(char not in "0123456789abcdef" for char in parent_request_code_fingerprint)
        ):
            raise ValueError("parent semantic request has no valid request code fingerprint")
        parent_aggregate_path = parent_receipt.get("merged_response_path")
        if not isinstance(parent_aggregate_path, str) or not Path(parent_aggregate_path).is_file():
            raise ValueError("parent merge receipt does not bind an existing aggregate response")
        parent_aggregate = strict_json_loads(Path(parent_aggregate_path).read_text(encoding="utf-8"))
        parent_aggregate_sha256 = sha256_json(parent_aggregate)
        if parent_receipt.get("aggregate_sha256") != parent_aggregate_sha256:
            raise ValueError("parent merge receipt aggregate hash does not match its response")
        parent_receipt_sha256 = sha256_file(parent_path)

    full_clauses = full_request.get("clauses")
    if not isinstance(full_clauses, list) or not full_clauses:
        raise ValueError("host-agent full request is missing clauses")
    full_clause_ids = [
        str(item.get("id")) for item in full_clauses
        if isinstance(item, dict) and item.get("id")
    ]
    if len(full_clause_ids) != len(full_clauses) or len(set(full_clause_ids)) != len(full_clause_ids):
        raise ValueError("host-agent full request contains duplicate or invalid clause ids")
    full_clause_id_set = set(full_clause_ids)
    full_provenance = full_request["provenance"]
    expected_manifest_body_sha = manifest.get("request_body_sha256")
    expected_manifest_envelope_sha = manifest.get("request_envelope_sha256")
    if expected_manifest_body_sha and expected_manifest_body_sha != request_body_sha256(full_request):
        raise ValueError("host-agent manifest request body hash does not match full request")
    if expected_manifest_envelope_sha and expected_manifest_envelope_sha != request_envelope_sha256(full_request):
        raise ValueError("host-agent manifest request envelope hash does not match full request")
    seen_chunk_indexes: set[int] = set()
    seen_chunk_clause_ids: set[str] = set()

    aggregate_requirements: list[dict[str, Any]] = []
    aggregate_reviews: list[dict[str, Any]] = []
    aggregate_unsupported: list[str] = []
    aggregate_conflicts: list[dict[str, Any]] = []
    response_clause_counts: list[int] = []
    response_projection_audits: list[dict[str, Any]] = []
    input_response_files: list[dict[str, Any]] = []
    for index, (chunk_request, response_name) in enumerate(zip(request_chunks, response_files), start=1):
        if not isinstance(chunk_request, dict):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} is not an object")
        response_path = _manifest_path(review_dir, str(response_name))
        batch = chunk_request.get("batch")
        if not isinstance(batch, dict):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} is missing batch metadata")
        batch_index = batch.get("index")
        batch_count = batch.get("count")
        if (isinstance(batch_index, bool) or not isinstance(batch_index, int)
                or batch_index != index or batch_index in seen_chunk_indexes):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} has invalid batch index")
        if (isinstance(batch_count, bool) or not isinstance(batch_count, int)
                or batch_count != len(request_chunks)):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} has invalid batch count")
        expected_response_name = batch.get("response_filename")
        if not isinstance(expected_response_name, str) or expected_response_name != response_name:
            raise ValueError(f"host-agent response filename does not match chunk {index} batch metadata")
        chunk_clause_ids = batch.get("clause_ids")
        if not isinstance(chunk_clause_ids, list) or any(
            not isinstance(item, str) or not item for item in chunk_clause_ids
        ) or len(set(chunk_clause_ids)) != len(chunk_clause_ids):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} has invalid clause ids")
        actual_chunk_clause_ids = [
            str(item.get("id")) for item in chunk_request.get("clauses", [])
            if isinstance(item, dict) and item.get("id")
        ]
        if actual_chunk_clause_ids != chunk_clause_ids:
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} batch clauses do not match packet clauses")
        if not set(chunk_clause_ids) <= full_clause_id_set or seen_chunk_clause_ids & set(chunk_clause_ids):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} has duplicate or unknown clauses")
        chunk_provenance = chunk_request.get("provenance")
        if not isinstance(chunk_provenance, dict):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} is missing provenance")
        for key in ("version", "origin", "source_sha256"):
            if chunk_provenance.get(key) != full_provenance.get(key):
                raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} provenance {key} does not match full request")
        if "run_id" in full_provenance and chunk_provenance.get("run_id") != full_provenance.get("run_id"):
            raise ValueError(f"host-agent request chunk {index}/{len(request_chunks)} provenance run_id does not match full request")
        visible_evidence_payload = evidence_payload({
            "evidence": list(chunk_request.get("evidence_context", {}).values()),
            "page_evidence": chunk_request.get("page_evidence", {}),
            "structure_evidence": chunk_request.get("document_structure", {}),
            "structure_page_evidence": {},
        })
        expected_chunk_hashes = {
            "evidence_sha256": sha256_json(visible_evidence_payload),
            "clause_sha256": sha256_json(chunk_request.get("clauses", [])),
            "request_sha256": request_body_sha256(chunk_request),
        }
        for key, expected_value in expected_chunk_hashes.items():
            if chunk_provenance.get(key) != expected_value:
                raise ValueError(
                    f"host-agent request chunk {index}/{len(request_chunks)} "
                    f"provenance {key} does not match its packet"
                )
        seen_chunk_indexes.add(batch_index)
        seen_chunk_clause_ids.update(chunk_clause_ids)
        if not response_path.is_file():
            raise ValueError(f"missing host-agent response {index}/{len(request_chunks)}: {response_path}")
        response = strict_json_loads(response_path.read_text(encoding="utf-8"))
        if not isinstance(response, dict):
            raise ValueError(f"host-agent response {index}/{len(request_chunks)} is not an object")
        raw_response_file_sha256 = sha256_file(response_path)
        input_response_files.append({
            "chunk_index": index,
            "path": str(response_path.resolve()),
            "sha256": raw_response_file_sha256,
        })
        if response_projector is not None:
            response, projection_audits = response_projector(response, chunk_request)
            if not isinstance(response, dict) or not isinstance(projection_audits, list):
                raise ValueError(
                    f"host-agent response {index}/{len(request_chunks)} projector returned an invalid result"
                )
            for audit in projection_audits:
                if not isinstance(audit, dict):
                    raise ValueError(
                        f"host-agent response {index}/{len(request_chunks)} projector returned an invalid audit"
                    )
                response_projection_audits.append({
                    "chunk_index": index,
                    "raw_response_file_sha256": raw_response_file_sha256,
                    "projected_response_sha256": sha256_json(response),
                    "projected_response_bytes_sha256": sha256_bytes(canonical_json(response)),
                    "projected_response_serialization": "canonical_json_utf8_v1",
                    **copy.deepcopy(audit),
                })
        contract_version = str(full_request.get("contract_version") or HOST_REVIEW_CONTRACT_V2)
        if response.get("contract_version") != contract_version:
            raise ValueError(
                f"host-agent response {index}/{len(request_chunks)} is not contract {contract_version}"
            )
        contract_errors = validate_host_review_response(response, chunk_request)
        if contract_errors:
            raise ValueError(
                f"host-agent response {index}/{len(request_chunks)} contract failed: "
                + "; ".join(contract_errors[:12])
            )
        provenance_errors = validate_response_provenance(
            response, chunk_request.get("provenance", {}), require_fresh_origin=True,
        )
        if provenance_errors:
            raise ValueError(
                f"host-agent response {index}/{len(request_chunks)} provenance failed: "
                + ", ".join(provenance_errors)
            )
        expected_clause_ids = [str(item) for item in chunk_request.get("batch", {}).get("clause_ids", [])]
        reviews = response.get("clause_reviews")
        if not isinstance(reviews, list):
            raise ValueError(f"host-agent response {index}/{len(request_chunks)} clause_reviews must be an array")
        actual_clause_ids = [str(item.get("clause_id")) for item in reviews if isinstance(item, dict)]
        if (len(actual_clause_ids) != len(expected_clause_ids)
                or len(set(actual_clause_ids)) != len(actual_clause_ids)
                or set(actual_clause_ids) != set(expected_clause_ids)):
            raise ValueError(
                f"host-agent response {index}/{len(request_chunks)} must review exactly its supplied clauses"
            )
        requirements = response.get("requirements")
        if not isinstance(requirements, list):
            raise ValueError(f"host-agent response {index}/{len(request_chunks)} requirements must be an array")
        offset = len(aggregate_requirements)
        aggregate_requirements.extend(copy.deepcopy(requirements))
        for review in reviews:
            shifted = copy.deepcopy(review)
            if contract_version == HOST_REVIEW_CONTRACT_V2:
                shifted["requirement_indexes"] = [
                    item + offset for item in (review.get("requirement_indexes") or [])
                ]
            aggregate_reviews.append(shifted)
        for item in response.get("unsupported_items", []):
            if item not in aggregate_unsupported:
                aggregate_unsupported.append(item)
        aggregate_conflicts.extend(copy.deepcopy(response.get("reported_conflicts", [])))
        response_clause_counts.append(len(reviews))

    if seen_chunk_clause_ids != full_clause_id_set:
        missing = sorted(full_clause_id_set - seen_chunk_clause_ids)
        extra = sorted(seen_chunk_clause_ids - full_clause_id_set)
        raise ValueError(
            "host-agent request chunks do not partition the full request clauses: "
            f"missing={missing}, extra={extra}"
        )

    aggregate = {
        "contract_version": contract_version,
        "provenance": copy.deepcopy(full_request["provenance"]),
        "requirements": aggregate_requirements,
        "clause_reviews": aggregate_reviews,
        "unsupported_items": aggregate_unsupported,
        "reported_conflicts": aggregate_conflicts,
    }
    aggregate, deduplication = deduplicate_exact_requirements(aggregate)
    full_rule_spec = full_request.get("rule_spec")
    if not isinstance(full_rule_spec, dict):
        full_rule_spec = {}
    existing_requirement_map = {
        item.get("id"): item
        for item in full_rule_spec.get("requirements", [])
        if isinstance(item, dict) and item.get("id")
    }
    aggregate, existing_payload_repairs = _project_authoritative_existing_payloads(
        aggregate, existing_requirement_map,
        {str(item["id"]): item for item in full_clauses},
    )
    aggregate, document_font_projections = materialize_document_font_references(aggregate, full_request)
    aggregate, abstract_source_projections = materialize_complete_abstract_source_constraints(
        aggregate, full_clauses,
    )
    aggregate, source_keyword_constraint_projections = materialize_source_keyword_constraints(
        aggregate, full_clauses,
    )
    aggregate, publication_default_projections = materialize_publication_default_policy(
        aggregate, full_clauses, full_request.get("evidence_context"),
    )
    aggregate, soft_keyword_guidance_projections = materialize_soft_keyword_count_guidance(
        aggregate, full_clauses,
    )
    aggregate, source_verification_classification_projections = (
        materialize_source_verification_classifications(
            aggregate, full_clauses, provenance=full_provenance,
            evidence_context=full_request.get("evidence_context"),
        )
    )
    aggregate, source_verification_repairs = materialize_known_source_verification(
        aggregate, full_clauses,
    )
    aggregate_errors = validate_host_review_response(aggregate, full_request)
    if aggregate_errors:
        raise ValueError(
            "merged host-agent response contract failed: "
            + "; ".join(aggregate_errors[:12])
        )
    ledger = build_semantic_review_ledger(aggregate, full_clauses)
    metadata = {
        "protocol": "host_agent_semantic_review",
        "chunked": len(request_chunks) > 1,
        "chunk_count": len(request_chunks),
        "chunk_size": manifest.get("chunk_size"),
        "response_clause_reviews": response_clause_counts,
        "merged_response_path": str(response_out_path) if response_out_path else None,
        "merge_receipt_path": str(merge_receipt_path.resolve()),
        "aggregate_sha256": sha256_json(aggregate),
        # Keep the legacy name in the receipt for contract-2.1 consumers, but
        # make the two hash domains explicit for new gates.
        "request_sha256": full_provenance.get("request_sha256"),
        "request_body_sha256": request_body_sha256(full_request),
        "request_envelope_sha256": request_envelope_sha256(full_request),
        "request_file_sha256": sha256_file(
            _manifest_path(review_dir, str(manifest.get("request_path", "llm-request.json")))
        ),
        "runtime_context": copy.deepcopy(full_request.get("runtime_context")),
        "relationship_projection": (
            "model_authoritative_v2_1" if contract_version == HOST_REVIEW_CONTRACT_V2
            else "code_derived_v3_0"
        ),
        "semantic_transformation_policy_version": MERGE_SEMANTIC_TRANSFORM_POLICY_VERSION,
        "source_verification_classification_policy_version": (
            SOURCE_VERIFICATION_CLASSIFICATION_POLICY_VERSION
        ),
        "source_keyword_constraint_projection_policy_version": (
            SOURCE_KEYWORD_CONSTRAINT_PROJECTION_POLICY_VERSION
        ),
        "deduplication_policy": copy.deepcopy(deduplication),
        "semantic_review_ledger_path": str(ledger_path.resolve()),
        "semantic_review_ledger_sha256": sha256_json(ledger),
        "merge_commit_path": str(merge_commit_path.resolve()),
        "existing_requirement_payload_projection": existing_payload_repairs,
        "document_font_projection": document_font_projections,
        "complete_abstract_source_projection": abstract_source_projections,
        "source_keyword_constraint_projection": source_keyword_constraint_projections,
        "publication_default_projection": publication_default_projections,
        "soft_keyword_count_guidance_projection": soft_keyword_guidance_projections,
        "source_obligation_verification_projection": source_verification_repairs,
        "source_verification_classification_projection": (
            source_verification_classification_projections
        ),
        "response_projection_policy": (
            "explicit_deterministic_projector_v1" if response_projector is not None else "none"
        ),
        "input_response_files": input_response_files,
        "declaration_source_text_projection": response_projection_audits,
    }
    if parent_receipt is not None and parent_receipt_path is not None:
        metadata["derivation"] = {
            "kind": "append_only_deterministic_reprojection",
            "model_request_made": False,
            "parent_merge_receipt_path": str(parent_receipt_path.expanduser().resolve()),
            "parent_merge_receipt_sha256": parent_receipt_sha256,
            "parent_aggregate_sha256": parent_aggregate_sha256,
            "parent_run_id": parent_receipt.get("run_id"),
            "parent_request_code_fingerprint_sha256": parent_request_code_fingerprint,
            "derivation_code_fingerprint_sha256": derivation_code_fingerprint_sha256,
            "run_id_preserved": True,
            "raw_chunk_responses_preserved": True,
        }
    receipt = {
        "schema_version": "1.0",
        "status": "merged",
        "protocol": "host_agent_semantic_review",
        "run_id": full_request.get("provenance", {}).get("run_id"),
        "request_sha256": full_request.get("provenance", {}).get("request_sha256"),
        **metadata,
    }
    artifacts = [(merge_receipt_path, receipt), (ledger_path, ledger)]
    if response_out_path:
        artifacts.insert(0, (response_out_path, aggregate))
    _write_json_artifacts_atomic(
        artifacts,
        commit_marker_path=merge_commit_path,
        commit_root=artifact_dir.parent,
        commit_metadata={
            "schema_version": "1.0",
            "status": "committed",
            "protocol": "host_agent_semantic_review_merge",
            "run_id": full_request.get("provenance", {}).get("run_id"),
            "aggregate_sha256": sha256_json(aggregate),
        },
    )
    return aggregate, metadata


def response_contract_kind(response: Any) -> str:
    """Identify a semantic-response contract without consulting school mode."""
    if not isinstance(response, dict):
        return "unknown"
    if (response.get("contract_version") in SUPPORTED_HOST_REVIEW_CONTRACTS
            and isinstance(response.get("requirements"), list)
            and isinstance(response.get("clause_reviews"), list)):
        return "complete_clause_review"
    if isinstance(response.get("resolutions"), list):
        return "legacy_question_resolutions"
    return "unknown"


def merge_llm(spec: dict[str, Any], questions: list[dict[str, Any]], clauses: list[dict[str, Any]], response: dict[str, Any],
              has_rule_conflicts: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    questions = bind_question_records(questions, clauses)
    qmap = {q["question_id"]: q for q in questions}; cmap = {c["id"]: c for c in clauses}
    remaining = []; audit = []; seen = set()
    for item in response.get("resolutions", []):
        qid = item.get("question_id"); q = qmap.get(qid)
        if not q or qid in seen: audit.append({"accepted": False, "reason": "unknown_or_duplicate_question", "response": item}); continue
        seen.add(qid)
        evidence = item.get("evidence_ids") or []
        allowed_evidence = set(q["evidence_ids"])
        role = item.get("role")
        if item.get("unresolved") or not evidence or not set(evidence) <= allowed_evidence:
            remaining.append(q); audit.append({"accepted": False, "reason": "unresolved_or_contract_violation", "response": item}); continue
        clause = cmap[q["clause_id"]]; props = parse_properties(clause["text"])
        # LLM may select a role, but it cannot change deterministic properties
        # or overwrite a property already resolved by deterministic rules.
        overlap_test = copy.deepcopy(spec["roles"].get(role, {})); merge_conflicts = _deep_merge(overlap_test, props)
        if merge_conflicts:
            remaining.append(q); audit.append({"accepted": False, "reason": "would_override_rule_result", "response": item}); continue
        _deep_merge(spec["roles"].setdefault(role, {}), props)
        spec["requirements"].append({"id": f"R{len(spec['requirements'])+1:05d}", "role": role, "properties": props,
            "evidence_ids": evidence, "clause_ids": [str(clause["id"])],
            "resolved_by": "llm", "confidence": .8, "source_text": clause["text"]})
        audit.append({"accepted": True, "question_id": qid, "role": role, "evidence_ids": evidence})
    remaining.extend(q for q in questions if q["question_id"] not in seen)
    spec["status"] = "needs_clarification" if remaining or has_rule_conflicts else "semantic_resolved"
    return remaining, audit


def validate_spec(spec: dict[str, Any], evidence_ids: set[str]) -> list[str]:
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "format-spec.schema.json"
    errors = load_and_validate(spec, schema_path)
    try:
        document_font_policy(spec)
    except ValueError as error:
        errors.append(str(error))
    for key in ("schema_version", "source_document", "roles", "requirements", "status"):
        if key not in spec: errors.append(f"missing required key: {key}")
    if spec.get("schema_version") != "1.0": errors.append("schema_version must be 1.0")
    if spec.get("status") not in {"rule_resolved", "semantic_resolved", "needs_clarification", "unsupported"}: errors.append("invalid status")
    for req in spec.get("requirements", []):
        if not isinstance(req.get("properties"), dict) or not req.get("properties"):
            errors.append(f"{req.get('id')}: executable requirement properties must be non-empty")
        if req.get("resolved_by") not in {"rule", "llm", "user", "template"}: errors.append(f"{req.get('id')}: invalid resolved_by")
        if not set(req.get("evidence_ids", [])) <= evidence_ids: errors.append(f"{req.get('id')}: unknown evidence id")
        if not 0 <= req.get("confidence", -1) <= 1: errors.append(f"{req.get('id')}: invalid confidence")
    # Keep semantic clarification separate from hard response-contract
    # violations.  An external/manual clause may legitimately leave the spec
    # in needs_clarification without making this extraction artifact
    # structurally invalid, while malformed contract namespaces and invalid
    # evidence/index bindings must fail the current response transaction.
    hard_contract_reasons = {
        "unknown_requirement_role",
        "unknown_existing_requirement_id",
        "invalid_existing_requirement_id",
        "existing_requirement_clause_mismatch",
        "existing_requirement_evidence_mismatch",
        "existing_requirement_source_text_mismatch",
        "existing_requirement_payload_mismatch",
        "invalid_clause_ids",
        "invalid_evidence_ids",
    }
    for finding in spec.get("blocking_errors", []) if isinstance(spec.get("blocking_errors"), list) else []:
        if not isinstance(finding, dict) or finding.get("type") != "llm_contract":
            continue
        reason = finding.get("reason")
        reason_text = " ".join(str(item) for item in reason) if isinstance(reason, list) else str(reason or "")
        for marker in sorted(hard_contract_reasons):
            if marker in reason_text:
                errors.append(f"blocking semantic contract violation: {marker}")
                break
    registry = spec.get("resource_registry") if isinstance(spec, dict) else None
    registry_items = registry.get("items", {}) if isinstance(registry, dict) else {}
    if isinstance(registry_items, dict):
        for resource_id, resource in registry_items.items():
            if not isinstance(resource, dict):
                continue
            source_ids = resource.get("source_evidence_ids", [])
            if isinstance(source_ids, list) and not set(source_ids) <= evidence_ids:
                errors.append(f"$.resource_registry.items.{resource_id}.source_evidence_ids: unknown evidence id")
    return errors


def write_json(path: Path, data: Any) -> None:
    atomic_write_text(
        path,
        strict_json_dumps(data, ensure_ascii=False, indent=2) + "\n",
    )


GENERATED_REQUIREMENT_ARTIFACTS = {
    "document-evidence.json", "requirement-clauses.json", "clause-source-coverage.json",
    "format-spec.json",
    "questions.json", "conflicts.json", "schema-validation.json", "llm-request.json",
    "llm-request-chunks.json", "llm-response.raw.json", "llm-response-chunks.json",
    "host-agent-review-manifest.json", "llm-batch-manifest.json", "llm-merge-audit.json",
    "semantic-review-ledger.json",
    "extraction-manifest.json",
    "evidence-context.json",
    "requirements-input-manifest.json",
    "template-evidence.json",
    "template-reconciliation.json",
    "TEMPLATE-RECONCILIATION.md",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_fresh_extraction(source: Path, out: Path, run_id: str | None = None) -> dict[str, Any]:
    """Invalidate prior products: this output directory is not a cache."""
    out.mkdir(parents=True, exist_ok=True)
    protected: list[str] = []
    for name in ("host-agent-run.json", "merge-receipt.json"):
        if (out / name).exists():
            protected.append(name)
    if (out / "host-agent-prompts").exists():
        protected.append("host-agent-prompts/")
    for pattern in ("llm-response-chunk-*.json", "llm-response-chunk-*.raw.json"):
        protected.extend(path.name for path in sorted(out.glob(pattern)) if path.is_file())
    if protected:
        raise ValueError(
            "refusing to rebuild a requirements directory containing immutable "
            "Host Agent review artifacts; choose a new stage directory: "
            + ", ".join(sorted(set(protected)))
        )
    removed: list[str] = []
    # Invalidate the old completion marker before touching any prior output.
    # If cleanup or a subsequent write is interrupted, no stale manifest may
    # certify a partially rebuilt extraction.
    old_manifest = out / "extraction-manifest.json"
    if old_manifest.exists():
        old_manifest.unlink()
        removed.append(old_manifest.name)
    for name in sorted(GENERATED_REQUIREMENT_ARTIFACTS - {"extraction-manifest.json"}):
        path = out / name
        if path.exists():
            path.unlink()
            removed.append(name)
    return {
        "schema_version": "1.0",
        "run_id": run_id or str(uuid4()),
        "policy": "fresh_required_docx_extraction",
        "cache_reused": False,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "source_document": str(source.resolve()),
        "source_bytes": source.stat().st_size,
        "source_sha256": _sha256(source),
        "invalidated_prior_artifacts": removed,
    }


def normalize_role_line_spacing_units(spec: dict[str, Any]) -> None:
    """Complete line-based paragraph spacing after cross-clause role merges.

    A paragraph-spacing clause and a font-size clause may be merged into the
    same role at different times.  ``parse_properties`` cannot infer the line
    height from a font size that has not been seen yet, so perform that safe,
    deterministic completion once the whole role graph has been assembled.
    """
    for role_spec in spec.get("roles", {}).values():
        if not isinstance(role_spec, dict):
            continue
        paragraph = role_spec.get("paragraph")
        if not isinstance(paragraph, dict):
            continue
        if not ({"space_before_lines", "space_after_lines"} & set(paragraph)):
            continue
        if "spacing_line_height_pt" in paragraph:
            continue
        font = role_spec.get("font")
        size = font.get("size_pt") if isinstance(font, dict) else None
        if isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0:
            paragraph["spacing_line_height_pt"] = float(size)


def _reviewed_external_standard_registry_path() -> Path:
    return Path(__file__).resolve().parents[1] / "resources" / "reviewed-external-standards.json"


def verified_external_standard_evidence(path: Path | None) -> dict[str, Any] | None:
    """Bind a caller-supplied file to a release-reviewed snapshot, never school adoption."""
    if path is None:
        return None
    from urllib.parse import urlsplit
    from datetime import date

    registry_path = _reviewed_external_standard_registry_path()
    if not registry_path.is_file():
        raise FileNotFoundError("reviewed external standard registry is missing or not a file")
    if registry_path.stat().st_size > 256 * 1024:
        raise ValueError("reviewed external standard registry exceeds size limit")
    registry_raw = registry_path.read_bytes()
    policy = strict_json_loads(registry_raw.decode("utf-8"))
    schema = "thesis-reviewed-external-standards/v1"
    if not isinstance(policy, dict) or set(policy) != {"schema", "snapshots"} or policy.get("schema") != schema:
        raise ValueError("invalid reviewed external standard registry")
    snapshots = policy.get("snapshots")
    if not isinstance(snapshots, list) or not snapshots:
        raise ValueError("invalid reviewed external standard snapshot list")
    fields = {"kind", "bytes", "sha256", "url", "edition", "effective_date", "school_adoption"}
    index = {}
    identity = set()
    for record in snapshots:
        if not isinstance(record, dict) or set(record) != fields:
            raise ValueError("invalid reviewed external standard snapshot record")
        digest = record["sha256"]
        size = record["bytes"]
        url = record["url"]
        edition = record["edition"]
        effective = record["effective_date"]
        if (record["kind"] != "independently_reviewed_official_html_snapshot"
                or type(size) is not int or size <= 0
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(url, str) or not isinstance(edition, str)
                or not re.fullmatch(r"GB/T 7714-\d{4}", edition)
                or not isinstance(effective, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", effective)
                or record["school_adoption"] is not None):
            raise ValueError("invalid reviewed external standard snapshot metadata")
        u = urlsplit(url)
        if (u.scheme != "https" or u.netloc != "std.samr.gov.cn"
                or u.path != "/gb/search/gbDetailedCNF" or not re.fullmatch(r"id=[0-9A-F]{32}", u.query)
                or u.fragment):
            raise ValueError("external standard registry URL outside reviewed official source scope")
        try:
            date.fromisoformat(effective)
        except ValueError as exc:
            raise ValueError("invalid external standard snapshot effective date") from exc
        if digest in index or (url, edition) in identity:
            raise ValueError("duplicate reviewed external standard snapshot identity")
        index[digest] = record
        identity.add((url, edition))
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError("external standard evidence is missing or not a file")
    if path.stat().st_size not in {record["bytes"] for record in snapshots}:
        raise ValueError("external standard evidence does not match a release-reviewed official HTML snapshot size")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    record = index.get(digest)
    if record is None or len(raw) != record["bytes"]:
        raise ValueError("external standard evidence does not match a release-reviewed official HTML snapshot")
    return {**copy.deepcopy(record), "path": str(path), "registry_schema": schema,
            "registry_sha256": hashlib.sha256(registry_raw).hexdigest()}

def _analyse(args: argparse.Namespace) -> int:
    external_standard = verified_external_standard_evidence(getattr(args, "external_standard_evidence", None))
    if external_standard and not args.official_template_evidence_docx:
        raise ValueError("external standard evidence requires an explicit official template evidence DOCX")
    source = args.input.resolve(); out = args.out.resolve()
    extraction_manifest = prepare_fresh_extraction(source, out, args.run_id)
    extraction_manifest["status"] = "running"
    write_json(out / "extraction-manifest.json", extraction_manifest)
    normalization_manifest_path = out / "requirements-input-manifest.json"
    try:
        normalized = normalize_requirements_input(
            source,
            out / "requirements-input",
            normalization_manifest_path,
        )
    except RequirementsInputError as exc:
        normalization_manifest: dict[str, Any] | None = None
        if normalization_manifest_path.is_file():
            try:
                normalization_manifest = strict_json_loads(
                    normalization_manifest_path.read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                normalization_manifest = None
        extraction_manifest.update({
            "status": "failed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "failure_stage": "requirements_input_normalization",
            "error": str(exc),
            "requirements_input_manifest": str(normalization_manifest_path.resolve()),
            "requirements_input_normalization": normalization_manifest,
        })
        write_json(out / "extraction-manifest.json", extraction_manifest)
        print(f"requirements input normalization failed: {exc}", file=sys.stderr)
        return 2

    normalized_source = normalized.normalized_path
    original_record = normalized.manifest["original"]
    if (original_record.get("bytes") != extraction_manifest["source_bytes"] or
            original_record.get("sha256") != extraction_manifest["source_sha256"]):
        message = (
            "requirements input identity changed before normalization completed; "
            "retry with a stable .doc/.docx file"
        )
        extraction_manifest.update({
            "status": "failed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "failure_stage": "requirements_input_provenance",
            "error": message,
            "requirements_input_manifest": str(normalized.manifest_path),
            "requirements_input_normalization": normalized.manifest,
        })
        write_json(out / "extraction-manifest.json", extraction_manifest)
        print(message, file=sys.stderr)
        return 2
    extraction_manifest.update({
        "requirements_input_manifest": str(normalized.manifest_path),
        "requirements_input_normalization": normalized.manifest,
        "normalized_source_document": str(normalized_source),
        "normalized_source_bytes": normalized.manifest["normalized"]["bytes"],
        "normalized_source_sha256": normalized.manifest["normalized"]["sha256"],
    })
    evidence = extract_document_evidence(normalized_source)
    # Keep the evidence/provenance identity stable across the prepare and final
    # stages.  The isolated DOCX path is an implementation artifact and changes
    # on every fresh invocation; the original user file remains the source.
    evidence["source_document"] = str(source)
    evidence["source_input_kind"] = normalized.manifest["original"]["kind"]
    evidence["normalized_input_kind"] = "docx"
    current_original_bytes = source.stat().st_size
    current_normalized_bytes = normalized_source.stat().st_size
    if (current_original_bytes != original_record["bytes"] or
            _sha256(source) != original_record["sha256"] or
            current_normalized_bytes != normalized.manifest["normalized"]["bytes"] or
            _sha256(normalized_source) != normalized.manifest["normalized"]["sha256"]):
        message = (
            "requirements input or normalized DOCX changed during evidence extraction; "
            "the run was rejected and must be retried"
        )
        extraction_manifest.update({
            "status": "failed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "failure_stage": "requirements_input_provenance",
            "error": message,
        })
        write_json(out / "extraction-manifest.json", extraction_manifest)
        print(message, file=sys.stderr)
        return 2
    clauses = split_clauses(evidence)
    structure_source_record: dict[str, Any] | None = None
    structure_target_projection: dict[str, Any] | None = None
    runtime_anchor_inventory: dict[str, Any] | None = None
    if args.structure_docx:
        structure_source = args.structure_docx.resolve()
        structure_stat = structure_source.stat()
        structure_sha256_before = _sha256(structure_source)
        structure_evidence = extract_document_evidence(structure_source)
        evidence["structure_source_document"] = str(structure_source)
        evidence["structure_evidence"] = structure_evidence.get("structure_evidence", {})
        evidence["structure_page_evidence"] = structure_evidence.get("page_evidence", {})
        structure_source_record = {
            "kind": "target_thesis_structure_docx", "path": str(structure_source),
            "bytes": structure_stat.st_size, "sha256": structure_sha256_before,
        }
        same_requirements_artifact = (
            structure_source == source.resolve()
            and structure_sha256_before == extraction_manifest["source_sha256"]
        )
        structure_source_record["same_artifact_as_requirements_source"] = same_requirements_artifact
        if not same_requirements_artifact:
            structure_target_projection = build_structure_target_evidence(
                structure_evidence, structure_source_record,
            )
            structure_source_record["projection_sha256"] = sha256_json({
                "evidence": structure_target_projection["evidence"],
                "clauses": structure_target_projection["clauses"],
            })
            structure_target_projection["source"] = copy.deepcopy(structure_source_record)
            evidence["structure_source_document_evidence"] = structure_target_projection
        if (structure_source.stat().st_size != structure_stat.st_size
                or _sha256(structure_source) != structure_sha256_before):
            message = "target structure DOCX changed during evidence extraction; the run was rejected"
            extraction_manifest.update({
                "status": "failed", "completed_at": datetime.now(timezone.utc).isoformat(),
                "failure_stage": "structure_source_provenance", "error": message,
            })
            write_json(out / "extraction-manifest.json", extraction_manifest)
            print(message, file=sys.stderr)
            return 2
        runtime_anchor_inventory = build_runtime_anchor_inventory(structure_source, structure_evidence)
    official_template_evidence: dict[str, Any] | None = None
    if args.official_template_evidence_docx:
        official_path = args.official_template_evidence_docx.resolve()
        try:
            official_template_evidence = extract_template_evidence(official_path)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            failed_evidence = {
                "schema_version": "1.0", "status": "failed",
                "source": {"kind": "official_template_docx", "path": str(official_path)},
                "error": str(exc), "items": [],
            }
            write_json(out / "template-evidence.json", failed_evidence)
            extraction_manifest.update({
                "status": "failed", "completed_at": datetime.now(timezone.utc).isoformat(),
                "failure_stage": "official_template_evidence_extraction", "error": str(exc),
            })
            write_json(out / "extraction-manifest.json", extraction_manifest)
            print(f"official template evidence extraction failed: {exc}", file=sys.stderr)
            return 2
    target_clauses = (
        structure_target_projection["clauses"] if structure_target_projection else None
    )
    rule_spec, rule_questions, rule_conflicts = build_rule_result(
        source, clauses, target_clauses=target_clauses,
        official_template_evidence=official_template_evidence,
    )
    spec, questions, conflicts = rule_spec, rule_questions, rule_conflicts
    spec["analysis_mode"] = args.analysis_mode
    audit = []
    llm_request = None
    llm_batch = None
    supplied_response = None
    expected_provenance = None
    runtime_context: dict[str, Any] = {}
    if external_standard:
        runtime_context["external_current_standard"] = copy.deepcopy(external_standard)
    if official_template_evidence is not None:
        # Context is observational, not a replacement source for written clauses.
        # Exact items and source digest are frozen into every review packet.
        runtime_context['official_template_reference'] = template_review_reference(official_template_evidence)
    if runtime_anchor_inventory is not None:
        selected = runtime_anchor_inventory["selected"]
        runtime_context["runtime_inventory"] = {
            # A blocked inventory may retain the ambiguous candidate name for
            # diagnostics, but it must not satisfy a required runtime input.
            # Only a verified selection is a usable binding.
            "declaration_anchor": (
                selected["name"]
                if runtime_anchor_inventory.get("status") == "verified"
                else None
            ),
            "declaration_anchor_status": runtime_anchor_inventory["status"],
            "anchor_inventory": copy.deepcopy(runtime_anchor_inventory),
        }
    if args.case_id is not None:
        case_id = str(args.case_id).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", case_id):
            raise ValueError("--case-id must contain only letters, digits, dot, underscore, or hyphen")
        runtime_context["case_id"] = case_id
    if args.code_fingerprint:
        if not re.fullmatch(r"[0-9a-f]{64}", args.code_fingerprint):
            raise ValueError("--code-fingerprint must be a lowercase SHA-256 digest")
        runtime_context["code_fingerprint_sha256"] = args.code_fingerprint
    if args.thesis_profile:
        profile = strict_json_loads(args.thesis_profile.read_text(encoding="utf-8"))
        profile_errors = load_and_validate(profile, Path(__file__).resolve().parents[1] / "schema" / "thesis-profile.schema.json")
        if profile_errors:
            raise ValueError("supplied thesis profile failed schema validation: " + "; ".join(profile_errors))
        profile_provenance = profile.get("provenance") if isinstance(profile, dict) else None
        profile_trust = profile_provenance.get("trust") if isinstance(profile_provenance, dict) else None
        if (
            not isinstance(profile_provenance, dict)
            or not re.fullmatch(r"[0-9a-f]{64}", str(profile_provenance.get("source_sha256") or ""))
            or not isinstance(profile_trust, dict)
            or profile_trust.get("confirmed") is not True
        ):
            raise ValueError(
                "supplied thesis profile must carry confirmed source-byte provenance"
            )
        runtime_context["confirmed_thesis_profile"] = profile
        runtime_context["thesis_profile_sha256"] = _sha256(args.thesis_profile)
    if args.llm_response:
        supplied_response = strict_json_loads(args.llm_response.read_text(encoding="utf-8"))
    supplied_contract_kind = response_contract_kind(supplied_response) if args.llm_response else "none"
    if args.llm_response and supplied_contract_kind == "unknown":
        raise ValueError(
            "supplied --llm-response was not consumed: expected a complete host review "
            "clause review or a legacy resolutions response"
        )
    if args.analysis_mode == "llm_primary" and supplied_contract_kind == "legacy_question_resolutions":
        raise ValueError(
            "llm_primary requires a complete host review clause contract "
            f"({', '.join(sorted(SUPPORTED_HOST_REVIEW_CONTRACTS))})"
        )
    complete_review_supplied = supplied_contract_kind == "complete_clause_review"
    # A complete host contract is a clause-by-clause semantic review.  Its
    # applicability must not depend on how the deterministic baseline was
    # produced: rule_only and known_template are baseline strategies, not
    # reasons to discard a complete review.  This also keeps full-compliance
    # behaviour identical for unseen and previously known university formats.
    if args.analysis_mode == "llm_primary" or complete_review_supplied:
        # Keep the complete deterministic baseline in ``rule_spec`` for the
        # post-merge cross-check, but expose only exact, evidence-eligible
        # existing requirements to the LLM request.
        llm_rule_spec = _narrow_rule_spec_for_chunk(rule_spec, clauses)
        request_contract_version = (
            str(supplied_response.get("contract_version"))
            if isinstance(supplied_response, dict)
            and supplied_response.get("contract_version") in SUPPORTED_HOST_REVIEW_CONTRACTS
            else HOST_REVIEW_CONTRACT_V3
        )
        llm_request = build_llm_request(
            rule_questions, clauses, evidence, llm_rule_spec, "full",
            runtime_context=runtime_context or None,
            contract_version=request_contract_version,
        )
        llm_request["execution_policy"] = "fresh_run_no_cache"
        llm_request = attach_request_provenance(
            llm_request,
            source_sha256=extraction_manifest["source_sha256"],
            evidence_doc=evidence,
            clauses=clauses,
            run_id=extraction_manifest["run_id"],
            origin=HOST_AGENT_ORIGIN,
        )
        expected_provenance = llm_request["provenance"]
        # Persist the exact request before the host Agent is asked to interpret
        # it. The project owns no provider connection or API key.
        write_json(out / "llm-request.json", llm_request)
        response = supplied_response
        if response is None and args.llm_response:
            # A supplied legacy response is meaningful only on the legacy
            # question-resolution path below; llm_primary requires 2.1.
            response = supplied_response
        elif args.prepare_host_review:
            llm_batch = prepare_host_agent_review_packets(
                llm_request, clauses, evidence, extraction_manifest["source_sha256"], out,
                chunk_size=args.host_review_chunk_size,
            )
        if response is None:
            questions = [{"question_id": "Q0001", "scope": "global",
                          "question": "新模板需要 LLM 完整语义解析与完整性审查",
                          "candidate_roles": ["llm_primary_review"], "evidence_ids": [],
                          "source_text": "No LLM response was supplied."}]
            spec["status"] = "needs_clarification"
            spec["completeness"] = {"reviewed_by": "rule", "covered_clause_ids": [],
                                    "ignored_clause_ids": [], "unresolved_clause_ids": [c["id"] for c in clauses],
                                    "missing_clause_ids": [],
                                    "unsupported_items": []}
            spec["semantic_review_provenance"] = copy.deepcopy(expected_provenance)
            spec["semantic_review_provenance_valid"] = False
        else:
            write_json(out / "llm-response.raw.json", response)
            supplied_contract_errors = validate_host_review_response(response, llm_request)
            spec, conflicts, audit = merge_llm_primary(source, rule_spec, clauses, response,
                                                       {e["id"] for e in evidence["evidence"]},
                                                       expected_provenance=expected_provenance,
                                                       require_provenance=args.strict_provenance,
                                                       contract_errors=supplied_contract_errors,
                                                       structure_target_projection=structure_target_projection,
                                                       rule_questions=rule_questions)
            questions = [{"question_id": f"Q{i+1:04d}", "question": "该条款证据不足，需要人工确认",
                          "clause_id": cid, "source_text": next((c["text"] for c in clauses if c["id"] == cid), ""),
                          "candidate_roles": ["unknown"],
                          "evidence_ids": next((c["evidence_ids"] for c in clauses if c["id"] == cid), [])}
                         for i, cid in enumerate(spec["completeness"]["unresolved_clause_ids"])]
            questions = bind_question_records(questions, clauses, evidence)
            questions = preserve_deterministic_source_scope_questions(
                questions, rule_questions,
            )
    else:
        llm_request = build_llm_request(questions, clauses) if questions else None
        if questions and supplied_response is not None:
            response = supplied_response; write_json(out / "llm-response.raw.json", response)
            questions, audit = merge_llm(spec, questions, clauses, response, bool(conflicts))
    # Every analysis receives a new run binding.  This is deliberately done
    # after semantic merging so even a repeated school/template is rebuilt
    # from the current evidence and cannot inherit a previous resource id.
    spec["run_id"] = extraction_manifest["run_id"]
    reconciliation_sources = {
        "requirements_source": {
            "kind": normalized.manifest["original"]["kind"],
            "path": normalized.manifest["original"]["path"],
            "bytes": normalized.manifest["original"]["bytes"],
            "sha256": normalized.manifest["original"]["sha256"],
        },
        "requirements_normalized_source": copy.deepcopy(normalized.manifest["normalized"]),
        "official_template_source": (
            copy.deepcopy(official_template_evidence.get("source"))
            if official_template_evidence else None
        ),
        "structure_source": structure_source_record,
    }
    if external_standard:
        reconciliation_sources["external_current_standard"] = copy.deepcopy(external_standard)
    if official_template_evidence is not None and not args.prepare_host_review:
        def question_role_candidates(clause: dict[str, Any]) -> list[str]:
            role, candidates = identify_role(str(clause.get("text") or ""), clause=clause)
            if role is None and not candidates:
                inferred = infer_role_from_context(clause, str(clause.get("text") or ""))
                return [inferred] if inferred else []
            if role == "figure_table_title":
                return ["figure_caption", "table_caption"]
            return [role] if role else list(candidates)

        spec, questions, template_conflicts, reconciliation_report = reconcile_template(
            spec, clauses, questions, official_template_evidence,
            sources=reconciliation_sources,
            property_parser=lambda text: parse_properties(_non_page_text(text)),
            page_property_parser=parse_page_properties,
            role_candidates=question_role_candidates,
            fill_silent_values=True,
        )
        conflicts.extend(template_conflicts)
        if isinstance(spec.get("clause_compliance"), list):
            spec["compliance_summary"] = compliance_report(
                spec["clause_compliance"], "full", "analysis"
            )
    else:
        reconciliation_report = not_supplied_report(reconciliation_sources)
        if official_template_evidence is not None:
            reconciliation_report["status"] = "pending_semantic_review"
            reconciliation_report["summary"]["remaining_questions"] = len(questions)
    try:
        materialize_declaration_resources(
            spec, extraction_manifest["run_id"], evidence=evidence,
        )
    except ValueError as exc:
        conflict = {"type": "resource_registry", "reason": str(exc)}
        conflicts.append(conflict)
        spec.setdefault("blocking_errors", []).append(conflict)
        spec["status"] = "needs_clarification"
    checker_id_changes = normalize_verification_checker_ids(spec)
    if checker_id_changes:
        audit.append({
            "type": "verification_checker_alias_normalization",
            "rule_id": "registered_checker_aliases_v1",
            "semantic_inference": "none",
            "authorization": "exact_registered_checker_alias_only",
            "changes": checker_id_changes,
        })
    normalize_role_line_spacing_units(spec)
    accepted_evidence_ids = {e["id"] for e in evidence["evidence"]}
    if structure_target_projection is not None:
        accepted_evidence_ids.update(
            str(item["id"]) for item in structure_target_projection["evidence"]
            if isinstance(item, dict) and item.get("id")
        )
    if official_template_evidence is not None:
        accepted_evidence_ids.update(
            str(item["id"]) for item in official_template_evidence.get("items", [])
            if isinstance(item, dict) and item.get("id")
        )
    errors = validate_spec(spec, accepted_evidence_ids)
    write_json(out / "document-evidence.json", evidence)
    write_json(out / "evidence-context.json", evidence_payload(evidence))
    write_json(out / "requirement-clauses.json", clauses)
    write_json(out / "clause-source-coverage.json", audit_clause_source_coverage(evidence, clauses))
    write_json(out / "format-spec.json", spec)
    write_json(out / "questions.json", questions)
    write_json(out / "conflicts.json", conflicts)
    write_json(out / "template-evidence.json", official_template_evidence or {
        "schema_version": "1.0", "status": "not_supplied", "source": None,
        "policy": {"sample_absence_is_prohibition": False}, "items": [],
        "summary": {"item_count": 0, "counts": {}, "page_field_locations": 0},
    })
    write_json(out / "template-reconciliation.json", reconciliation_report)
    (out / "TEMPLATE-RECONCILIATION.md").write_text(
        reconciliation_markdown(reconciliation_report), encoding="utf-8"
    )
    write_json(out / "schema-validation.json", {"valid": not errors, "errors": errors})
    if llm_request: write_json(out / "llm-request.json", llm_request)
    if audit: write_json(out / "llm-merge-audit.json", audit)
    extraction_manifest.update({
        "status": "completed",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "evidence_count": len(evidence.get("evidence", [])),
        "clause_count": len(clauses),
        "format_spec_sha256": _sha256(out / "format-spec.json"),
        "requirement_clauses_sha256": _sha256(out / "requirement-clauses.json"),
        "clause_source_coverage_sha256": _sha256(out / "clause-source-coverage.json"),
        "document_evidence_sha256": _sha256(out / "document-evidence.json"),
        "evidence_sha256": _sha256(out / "evidence-context.json"),
        # The old field is retained as a compatibility alias for the semantic
        # request body hash.  The explicit domains prevent a full-envelope
        # hash from being compared with the provenance body hash by accident.
        "llm_request_sha256": (
            request_body_sha256(llm_request)
            if llm_request else None
        ),
        "llm_request_body_sha256": (
            request_body_sha256(llm_request)
            if llm_request else None
        ),
        "llm_request_envelope_sha256": (
            request_envelope_sha256(llm_request)
            if llm_request else None
        ),
        "llm_request_file_sha256": (
            _sha256(out / "llm-request.json")
            if llm_request and (out / "llm-request.json").is_file() else None
        ),
        "semantic_review_provenance": expected_provenance,
        "runtime_context": runtime_context or None,
        "case_id": runtime_context.get("case_id"),
        "llm_batch": llm_batch,
        "sources": reconciliation_sources,
        "template_evidence": {
            "path": str((out / "template-evidence.json").resolve()),
            "status": (official_template_evidence or {}).get("status", "not_supplied"),
            "sha256": _sha256(out / "template-evidence.json"),
        },
        "template_reconciliation": {
            "path": str((out / "template-reconciliation.json").resolve()),
            "status": reconciliation_report.get("status"),
            "summary": reconciliation_report.get("summary"),
            "sha256": _sha256(out / "template-reconciliation.json"),
        },
    })
    verified_scope_receipts = {
        item["requirement_ids"][0]: item["inherited_scope_binding_sha256"]
        for item in audit
        if item.get("accepted") is True and "inherited_scope_binding_sha256" in item
    }
    if verified_scope_receipts:
        extraction_manifest[VERIFIED_ORDERED_SCOPE_BINDINGS] = verified_scope_receipts
    write_json(out / "extraction-manifest.json", extraction_manifest)
    print(json.dumps({"status": spec["status"], "requirements": len(spec["requirements"]),
                      "questions": len(questions), "conflicts": len(conflicts), "valid": not errors,
                      "output_dir": str(out)}, ensure_ascii=False))
    return 0 if args.prepare_host_review or not errors else 1


def analyse(args: argparse.Namespace) -> int:
    """Run extraction and leave a truthful terminal manifest on interruption."""
    out = args.out.resolve()
    if not getattr(args, "run_id", None):
        args.run_id = str(uuid4())
    try:
        return _analyse(args)
    except BaseException as exc:
        # prepare_fresh_extraction removes the old success marker first. If any
        # later stage fails or is interrupted, publish an explicit failed state
        # so partial JSON files cannot be mistaken for a completed run.
        try:
            manifest_path = out / "extraction-manifest.json"
            manifest: dict[str, Any] = {}
            if manifest_path.is_file():
                try:
                    loaded = strict_json_loads(manifest_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        manifest = loaded
                except (OSError, ValueError, json.JSONDecodeError):
                    manifest = {}
            # A protected-artifact refusal happens before the current run is
            # initialized. Never rewrite a prior run's immutable receipt.
            if manifest.get("run_id") != args.run_id or manifest.get("status") != "running":
                raise
            source = args.input.resolve()
            now = datetime.now(timezone.utc).isoformat()
            manifest.update({
                "schema_version": "1.0",
                "run_id": manifest.get("run_id") or args.run_id or str(uuid4()),
                "status": "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                "cache_reused": False,
                "completed_at": now,
                "failure_stage": manifest.get("failure_stage") or "requirements_extraction",
                "error_type": type(exc).__name__,
                "error": "operator interrupted extraction" if isinstance(exc, KeyboardInterrupt) else str(exc),
            })
            if "source_document" not in manifest:
                manifest["source_document"] = str(source)
                if source.is_file():
                    manifest["source_bytes"] = source.stat().st_size
                    manifest["source_sha256"] = _sha256(source)
            write_json(manifest_path, manifest)
        except BaseException:
            # Preserve the original exception. The pipeline-level manifest is
            # an additional terminal record if the filesystem itself failed.
            pass
        raise


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Extract structured thesis formatting requirements from .doc/.docx"
    )
    p.add_argument(
        "input", type=Path,
        help="school requirements Word file (.doc is normalized automatically; .docx passes through)",
    )
    p.add_argument("--external-standard-evidence", type=Path, help="independently reviewed pinned official evidence extract; never adoption authority")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--structure-docx", type=Path,
                   help="target/source thesis DOCX whose structure informs semantic review; never official-template evidence")
    p.add_argument("--official-template-evidence-docx", type=Path,
                   help="internal official DOCX evidence source, distinct from --structure-docx")
    p.add_argument(
        "--llm-response", type=Path,
        help="offline complete host-review response produced by the native Host Agent",
    )
    p.add_argument("--prepare-host-review", action="store_true",
                   help="write evidence-bound packets for the current host Agent; never calls a provider")
    p.add_argument("--host-review-chunk-size", type=int, default=DEFAULT_HOST_REVIEW_CHUNK_SIZE,
                   help="target clauses per host-Agent packet (default: %(default)s; source-atomic groups may exceed target)")
    p.add_argument("--strict-provenance", action="store_true",
                   help="require a fresh response bound to this extraction and exact LLM request")
    p.add_argument("--run-id",
                   help="explicit current semantic-review run id when resuming a fresh host response")
    p.add_argument("--case-id",
                   help="stable batch case identity bound into the fresh host-review request")
    p.add_argument("--thesis-profile", type=Path,
                   help="validated, explicitly supplied thesis metadata exposed as read-only host context")
    p.add_argument("--code-fingerprint",
                   help="current executable pipeline fingerprint bound into the host-review request")
    p.add_argument("--analysis-mode", choices=["llm_primary", "rule_only", "known_template"], default="llm_primary",
                   help="fresh user inputs default to a complete LLM review; rule_only/known_template require explicit compatibility opt-in")
    args = p.parse_args(argv)
    if args.llm_response and args.prepare_host_review:
        p.error("choose exactly one semantic-review stage: --prepare-host-review or --llm-response")
    if args.structure_docx and not args.structure_docx.is_file():
        p.error(f"structure DOCX does not exist: {args.structure_docx}")
    if args.thesis_profile and not args.thesis_profile.is_file():
        p.error(f"thesis profile does not exist: {args.thesis_profile}")
    if args.case_id and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.case_id.strip()):
        p.error("--case-id must contain only letters, digits, dot, underscore, or hyphen")
    if args.official_template_evidence_docx:
        if not args.official_template_evidence_docx.is_file():
            p.error(f"official template evidence DOCX does not exist: {args.official_template_evidence_docx}")
        if args.official_template_evidence_docx.suffix.lower() != ".docx":
            p.error("official template evidence must be a .docx file")
    if args.prepare_host_review:
        try:
            _validate_host_review_chunk_size(args.host_review_chunk_size)
        except ValueError as exc:
            p.error(str(exc))
        if args.analysis_mode != "llm_primary":
            p.error("--prepare-host-review requires --analysis-mode llm_primary")
    return args


if __name__ == "__main__":
    raise SystemExit(analyse(parse_args(sys.argv[1:])))
