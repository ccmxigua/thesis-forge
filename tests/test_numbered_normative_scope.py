"""Bind numbered instructions and reference samples to their actual DOCX context."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO

from docx import Document
import pytest

from tests.test_bilingual_clause_scope import response_for
from evidence_context_guards import sample_content_guard
from host_review_contract import validate_response
from requirements_engine import build_llm_request, extract_document_evidence, split_clauses
from semantic_contract import attach_request_provenance


_ABSTRACT = "（2）摘要内容包括背景、方法、结论和创新性等，尤其要说明研究局限"
_ABSTRACT_INTRO = ("摘要另起一页。摘要编写应遵循以下原则：", "（1）摘要应具有独立性。")
_NEARBY_TOC = ("一、论文结构", "正文、参考文献、后记等。", "二、中文摘要")
_SAMPLE = "sample_content_cannot_be_executable:numbered_bibliography_entry"


def _request(*paragraphs: str, heading2_at: tuple[int, ...] = ()) -> dict:
    document = Document()
    for index, paragraph in enumerate(paragraphs):
        document.add_paragraph(paragraph, style="Heading 2" if index in heading2_at else None)
    stream = BytesIO()
    document.save(stream)
    evidence = extract_document_evidence(BytesIO(stream.getvalue()))
    clauses = split_clauses(evidence)
    request = build_llm_request([], clauses, evidence, {}, "full", contract_version="3.0")
    return attach_request_provenance(
        request, source_sha256=sha256(stream.getvalue()).hexdigest(),
        evidence_doc=evidence, clauses=clauses, run_id="synthetic-numbered-normative-scope",
    )


def _clause(request: dict, text: str) -> dict:
    return next(row for row in request["clauses"] if row["source_span"]["text"] == text)


def _abstract_response(request: dict, text: str) -> dict:
    return response_for(
        request, "abstract_zh", {"required_sections": ["methods", "conclusions", "innovation"]},
        cid=_clause(request, text)["id"],
    )


@pytest.mark.parametrize("include_nearby_bibliography", [False, True], ids=["packet", "aggregate"])
def test_abstract_list_membership_is_not_a_citation_in_full_host_contract(include_nearby_bibliography):
    lead_in = _NEARBY_TOC if include_nearby_bibliography else ()
    request = _request(*lead_in, *_ABSTRACT_INTRO, _ABSTRACT + "。")
    response = _abstract_response(request, _ABSTRACT)
    assert validate_response(response, request) == []


def test_same_source_pattern_also_recognizes_non_abstract_structural_items():
    listed = "（1）附表目录的栏目包括编号、题名和起始页码"
    request = _request("正文、参考文献、索引。", "编排附表目录须遵照下列要求：", listed + "。")
    assert sample_content_guard(_clause(request, listed), request["clauses"]) is None


@pytest.mark.parametrize("reference", [
    "（2）李某. 摘要内容包括方法、结论等的写作研究[J]. 虚构期刊, 2025",
    "[2] 王某. 摘要内容包括方法、结论等的写作研究[J]. 虚构期刊, 2025",
    "[2] 摘要内容包括背景、方法、结论和创新性等，尤其要说明研究局限",
])
def test_numbered_author_title_and_square_bracket_reference_remain_non_executable(reference):
    request = _request(*_NEARBY_TOC, *_ABSTRACT_INTRO, reference + "。")
    clause = _clause(request, reference)
    assert sample_content_guard(clause, request["clauses"])["kind"] == "numbered_bibliography_entry"
    assert any(_SAMPLE in error for error in validate_response(_abstract_response(request, reference), request))


@pytest.mark.parametrize("intervening", [
    ("参考文献示例",),
    ("",),
    ("（3）摘要应具有独立性。",),
])
def test_missing_contiguous_normative_membership_does_not_clear_the_reference_guard(intervening):
    request = _request(*_NEARBY_TOC, *_ABSTRACT_INTRO, *intervening, _ABSTRACT + "。")
    clause = _clause(request, _ABSTRACT)
    assert sample_content_guard(clause, request["clauses"])["kind"] == "numbered_bibliography_entry"


def test_plain_title_does_not_become_a_requirement_even_inside_a_normative_enumeration():
    title = "（2）应急管理研究报告的题名"
    request = _request(*_NEARBY_TOC, *_ABSTRACT_INTRO, title + "。")
    assert sample_content_guard(_clause(request, title), request["clauses"])["kind"] == "numbered_bibliography_entry"


def test_numbered_publication_and_explicit_abstract_prohibition_keep_previous_results():
    publication = "（1）王某. 教学服务研究[J]. 虚构期刊, 2024"
    prohibition = "（4）摘要不要用图、表、数学公式"
    request = _request("在学期间发表的论文", publication + "。", "中文摘要", prohibition + "。")
    assert sample_content_guard(_clause(request, publication), request["clauses"])["kind"] == "numbered_bibliography_entry"
    assert validate_response(response_for(
        request, "abstract_zh", {"prohibited_objects": ["figures", "tables"]},
        cid=_clause(request, prohibition)["id"],
    ), request) == []


@pytest.mark.parametrize("intro", [
    "摘要编写不应遵循以下原则：",
    "摘要编写不必须遵循以下原则：",
    "摘要编写应遵循以下原则。本页只陈列反例：",
])
def test_negated_or_superseded_words_in_parent_paragraph_do_not_bind_the_list(intro):
    request = _request(*_NEARBY_TOC, intro, _ABSTRACT_INTRO[1], _ABSTRACT + "。")
    assert sample_content_guard(_clause(request, _ABSTRACT), request["clauses"])["kind"] == "numbered_bibliography_entry"


def test_previous_bullet_with_local_author_title_cannot_bind_the_current_item():
    request = _request(
        *_NEARBY_TOC, _ABSTRACT_INTRO[0], "（1）李某. 摘要应具有独立性的写法研究[J]. 虚构期刊。",
        _ABSTRACT + "。",
    )
    assert sample_content_guard(_clause(request, _ABSTRACT), request["clauses"])["kind"] == "numbered_bibliography_entry"



def _assert_body_is_not_executable(request: dict, exact: str) -> None:
    result = sample_content_guard(_clause(request, exact), request["clauses"])
    assert result is not None
    assert result["kind"] == "numbered_bibliography_entry"
    assert any(_SAMPLE in e for e in validate_response(_abstract_response(request, exact), request))


def test_unattributed_reference_with_local_publication_type_is_not_a_structural_item():
    title = "（2）摘要内容包括背景、方法、结论和创新性的重要性研究[J]"
    request = _request(*_NEARBY_TOC, *_ABSTRACT_INTRO, title + "。")
    _assert_body_is_not_executable(request, title)


def test_intervening_words_within_preceding_numbered_paragraph_do_not_supply_scope():
    request = _request(
        *_NEARBY_TOC, _ABSTRACT_INTRO[0],
        _ABSTRACT_INTRO[1] + "以下为参考文献示例：", _ABSTRACT + "。",
    )
    _assert_body_is_not_executable(request, _ABSTRACT)


def test_non_adjacent_negation_does_not_make_a_mandatory_lead_in():
    request = _request(*_NEARBY_TOC, "摘要编写不是必须遵循以下原则：", _ABSTRACT_INTRO[1], _ABSTRACT + "。")
    _assert_body_is_not_executable(request, _ABSTRACT)


def test_words_inside_native_bibliography_example_do_not_become_document_obligations():
    title = _ABSTRACT.replace("摘要", "示例摘要", 1)
    request = _request(
        *_NEARBY_TOC, "以下均为参考文献格式示例，不作为论文提交要求。示例摘要编写应遵循以下原则：",
        _ABSTRACT_INTRO[1].replace("摘要", "示例摘要", 1), title + "。",
    )
    _assert_body_is_not_executable(request, title)


def test_explicit_source_scope_disclaimer_cannot_be_overridden_by_a_same_topic_tail():
    request = _request(
        *_NEARBY_TOC, "摘要内容只作为格式示例，不作为提交要求。摘要编写应遵循以下原则：",
        _ABSTRACT_INTRO[1], _ABSTRACT + "。",
    )
    _assert_body_is_not_executable(request, _ABSTRACT)


def test_directive_for_another_document_component_cannot_authorize_the_list_item():
    request = _request(*_NEARBY_TOC, "附录编排应遵循以下原则：", _ABSTRACT_INTRO[1], _ABSTRACT + "。")
    _assert_body_is_not_executable(request, _ABSTRACT)


@pytest.mark.parametrize("suffix", [
    "，仅供参考",
    "。这条只是参考文献的示例，并非提交内容",
])
def test_current_numbered_paragraph_cannot_supply_a_rule_after_disclaiming_it(suffix):
    request = _request(*_NEARBY_TOC, *_ABSTRACT_INTRO, _ABSTRACT + suffix + "。")
    exact = _ABSTRACT + suffix if suffix.startswith("，") else _ABSTRACT
    _assert_body_is_not_executable(request, exact)


def test_previous_item_explicitly_not_applicable_does_not_continue_a_valid_list():
    request = _request(
        *_NEARBY_TOC, _ABSTRACT_INTRO[0], "（1）摘要应具有独立性，此条只供参考。",
        _ABSTRACT + "。",
    )
    _assert_body_is_not_executable(request, _ABSTRACT)


@pytest.mark.parametrize(("scope_rows", "topic"), [
    (("参考文献格式示例", "以下均为参考文献格式示例，不作为论文提交要求。"), "摘要"),
    (("附录：参考文献格式示例",), "示例摘要"),
    (("以下内容不作为论文提交要求。",), "摘要"),
    (("在学期间发表的论文格式范例：",), "摘要"),
])
def test_explicit_sample_or_exclusion_in_immediately_preceding_native_paragraph(scope_rows, topic):
    intro, first = (row.replace("摘要", topic) for row in _ABSTRACT_INTRO)
    exact = _ABSTRACT.replace("摘要", topic)
    request = _request(*_NEARBY_TOC, *scope_rows, intro, first, exact + "。")
    _assert_body_is_not_executable(request, exact)


@pytest.mark.parametrize("scope_rows", [
    ("参考文献",),
    ("附录：参考文献格式示例", "二、中文摘要"),
])
def test_plain_reference_heading_or_a_closed_example_does_not_block_the_rule(scope_rows):
    request = _request(*_NEARBY_TOC, *scope_rows, *_ABSTRACT_INTRO, _ABSTRACT + "。")
    assert validate_response(_abstract_response(request, _ABSTRACT), request) == []


@pytest.mark.parametrize("prefix", ["3、", "三、", "（三）", "（3）"])
def test_native_scope_heading_keeps_explicit_example_after_ordinal_normalization(prefix):
    heading = prefix + "参考文献格式示例"
    request = _request(
        *_NEARBY_TOC, heading, *_ABSTRACT_INTRO, _ABSTRACT + "。",
        heading2_at=(len(_NEARBY_TOC),),
    )
    heading_source = _clause(request, heading)["source_span"]["evidence_id"]
    assert request["evidence_context"][heading_source]["style_id"] == "Heading2"
    _assert_body_is_not_executable(request, _ABSTRACT)


def test_native_numbered_plain_reference_heading_is_not_an_example_scope():
    heading = "三、参考文献"
    request = _request(
        *_NEARBY_TOC, heading, *_ABSTRACT_INTRO, _ABSTRACT + "。",
        heading2_at=(len(_NEARBY_TOC),),
    )
    assert validate_response(_abstract_response(request, _ABSTRACT), request) == []
