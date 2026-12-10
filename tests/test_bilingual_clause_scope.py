"""The same validator decides scope in a batch and in the merged contract."""
from __future__ import annotations

import copy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evidence_context_guards import sample_content_guard
from host_review_contract import validate_response
from requirements_engine import build_llm_request
from semantic_contract import attach_request_provenance
from source_obligation_compiler import (
    compile_keyword_source_constraints,
    materialize_soft_keyword_count_guidance,
    materialize_source_keyword_constraints,
)
from tests.test_host_review_v3 import _with_test_source_spans

EN_BETWEEN = "关键词之间用半角分号隔开，分号后空一个半角空格，最后一个"
ZH_BETWEEN = "关键词之间用全角逗号隔开，最后一个"
EN_CONTEXT = "另起一页。英文摘要“Abstract”标题居中。摘要内容后下空一行打印“Key Words:”。"
ZH_CONTEXT = "中文摘要另起一页，摘要内容下方打印“关键词：”。"


def clause_row(fragment, context):
    return ("K1", "E1", fragment, context, 57)


def request_for(*rows):
    clauses = [{
        "id": cid, "evidence_ids": [eid], "text": exact, "source_text_full": context,
        "source_kind": "paragraph", "part_index": 0,
        "location": {"part": "document", "order": order, "child_index": order},
    } for cid, eid, exact, context, order in rows]
    evidence = {"evidence": [
        {"id": eid, "text": context, "kind": "paragraph", "location": copy.deepcopy(clause["location"])}
        for (_, eid, _, context, _), clause in zip(rows, clauses)
    ]}
    _with_test_source_spans(clauses, evidence)
    request = build_llm_request([], clauses, evidence, {}, "full", contract_version="3.0")
    return attach_request_provenance(
        request, source_sha256="b"*64, evidence_doc=evidence, clauses=clauses, run_id="synthetic-source-scope",
    )


def response_for(request, scope, properties, cid="K1", mixed=True):
    clauses = {c["id"]: c for c in request["clauses"]}
    reviews = [{
        "clause_id": key, "classification": "informational", "reason": "Context only; not this rule.",
    } for key in clauses]
    checked = [{
        "id": "recorded", "status": "covered", "reason": "The exactly cited supported property is represented.",
    }]
    if mixed:
        checked.append({
            "id": "remaining_detail", "status": "unverifiable",
            "reason": "Additional source details still require an external check.",
        })
    review = next(r for r in reviews if r["clause_id"] == cid)
    review.update(
        classification="executable_with_external_check" if mixed else "executable",
        reason="The actual source supports the covered rule; external details remain pending.",
        obligations=checked,
    )
    return {
        "contract_version": "3.0", "provenance": request["provenance"],
        "requirements": [{
            "role": "content_constraints", "properties": {scope: properties}, "clause_ids": [cid],
            "evidence_ids": clauses[cid]["evidence_ids"], "confidence": 0.96,
            "verification": {"mode": "manual", "checks": ["Verify the exact attributed property and any pending details."]},
            "reason": "Bind only to the exact cited source scope.",
        }],
        "clause_reviews": reviews, "unsupported_items": [], "reported_conflicts": [],
    }


def test_english_section_in_chinese_prose_accepts_once_only_its_own_separator():
    request = request_for(clause_row(EN_BETWEEN, EN_CONTEXT+EN_BETWEEN+"关键词后不再加标点符号。"))
    response = response_for(request, "keywords_en", {"separator": "semicolon"})
    assert validate_response(response, request) == []
    compiled = compile_keyword_source_constraints(request["clauses"][0])
    assert compiled["language_key"] == "keywords_en"
    assert compiled["source_quote"] == EN_BETWEEN
    assert compiled["properties"] == {"separator": "semicolon"}
    projected, audit = materialize_source_keyword_constraints(response, request["clauses"])
    assert all("keywords_zh" not in r["properties"] for r in projected["requirements"])
    wrong_scope = response_for(request, "keywords_zh", {"separator": "semicolon"})
    assert any("partial_clause_coverage:keywords_en.separator" in error
               for error in validate_response(wrong_scope, request))
    wrong_symbol = response_for(request, "keywords_en", {"separator": "chinese_comma"})
    assert any("partial_clause_coverage:keywords_en.separator" in error
               for error in validate_response(wrong_symbol, request))


def test_parallel_chinese_fullwidth_comma_stays_distinct_from_english_semicolon():
    cn = request_for(clause_row(ZH_BETWEEN, ZH_CONTEXT+ZH_BETWEEN+"关键词不加标点。"))
    assert validate_response(response_for(cn, "keywords_zh", {"separator": "chinese_comma"}), cn) == []
    wrong = response_for(cn, "keywords_zh", {"separator": "semicolon"})
    assert any("partial_clause_coverage:keywords_zh.separator" in error for error in validate_response(wrong, cn))
    assert compile_keyword_source_constraints(cn["clauses"][0])["properties"] == {"separator": "chinese_comma"}


def test_competing_bound_abstracts_are_not_resolved_by_model_payload():
    request = request_for(clause_row(EN_BETWEEN, ZH_CONTEXT+EN_CONTEXT+EN_BETWEEN))
    for proposed in ("keywords_en", "keywords_zh"):
        response = response_for(request, proposed, {"separator": "semicolon"})
        assert any("keywords.language_scope:ambiguous_source" in e for e in validate_response(response, request))
    assert compile_keyword_source_constraints(request["clauses"][0]) is None


def test_exact_chinese_keyword_target_is_not_overridden_by_paragraph_english():
    exact = "中文"+ZH_BETWEEN
    request = request_for(clause_row(exact, EN_CONTEXT+exact))
    assert compile_keyword_source_constraints(request["clauses"][0])["language_key"] == "keywords_zh"
    assert validate_response(response_for(request, "keywords_zh", {"separator": "chinese_comma"}), request) == []


def test_context_never_lends_numeric_punctuation_or_another_evidence_row():
    request = request_for(clause_row(EN_BETWEEN, EN_CONTEXT+"关键词一般3～8个。"+EN_BETWEEN))
    source = request["clauses"][0]
    compiled = compile_keyword_source_constraints(source)
    assert compiled["properties"] == {"separator": "semicolon"}
    response = response_for(request,"keywords_en",{"separator":"semicolon"})
    projection, _ = materialize_soft_keyword_count_guidance(response, [source])
    assert projection == response
    non_punctuation = "关键词的字号另行核对"
    no_separator = request_for(clause_row(non_punctuation, EN_CONTEXT+non_punctuation+"。"+EN_BETWEEN))
    assert compile_keyword_source_constraints(no_separator["clauses"][0]) is None
    local = request_for(clause_row(ZH_BETWEEN, ZH_BETWEEN), ("C2","E2",EN_CONTEXT.strip(),EN_CONTEXT.strip(),58))
    assert validate_response(response_for(local,"keywords_zh",{"separator":"chinese_comma"}),local) == []
    foreign_context = copy.deepcopy(local)
    foreign_context["clauses"][0]["source_text_full"] = EN_CONTEXT + ZH_BETWEEN
    assert any("source_text_full: does_not_match_current_evidence"
               in error for error in validate_response(response_for(local,"keywords_zh",{"separator":"chinese_comma"}),
                                                        foreign_context))


def test_abstract_numbered_prohibition_stays_executable_in_aggregate_not_bibliography():
    exact = "（4）摘要不要用图、表、数学公式"
    single = request_for(("K1","E1",exact,exact,25))
    aggregate = request_for(("K2","E2","参考文献编排顺序","参考文献编排顺序",19),
                            ("K1","E1",exact,exact,25))
    for r in (single,aggregate):
        response = response_for(r,"abstract_zh",{"prohibited_objects":["figures","tables"]})
        assert validate_response(response,r) == []
        assert response["clause_reviews"][-1]["obligations"][-1]["status"] == "unverifiable"


def test_bibliographic_author_title_remains_sample_even_if_title_quotes_a_prohibition():
    exact = "（4）林应. 摘要不要使用数学公式的研究[J]. 1999."
    r = request_for(("K2","E2","参考文献","参考文献",19),("K1","E1",exact,exact,25))
    clause = r["clauses"][1]
    assert sample_content_guard(clause, r["clauses"])["kind"]=="numbered_bibliography_entry"
    response = response_for(r,"abstract_zh",{"prohibited_objects":["figures","tables"]})
    assert any("sample_content_cannot_be_executable:numbered_bibliography_entry"
               in e for e in validate_response(response,r))


def test_explicit_bilingual_conjunction_and_negated_punctuation_are_not_compiled():
    parallel = "中文和英文关键词之间用半角分号隔开"
    ambiguous = request_for(clause_row(parallel, parallel))
    assert compile_keyword_source_constraints(ambiguous["clauses"][0]) is None
    assert any("keywords.language_scope:ambiguous_source" in e for e in validate_response(
        response_for(ambiguous,"keywords_en",{"separator":"semicolon"}),ambiguous))
    for part in ("关键词之间不要使用全角逗号隔开", "关键词之间不得用半角分号隔开"):
        evidence = request_for(clause_row(part, EN_CONTEXT+part))
        assert compile_keyword_source_constraints(evidence["clauses"][0]) is None
