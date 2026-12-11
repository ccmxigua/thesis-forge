"""The deterministic preliminary spec must not misdirect abstract typography."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from requirements_engine import analyse, parse_args


def extract(tmp_path, paragraphs, *, host_review=False):
    requirements = tmp_path / "synthetic-requirements.docx"
    doc = Document()
    for paragraph in paragraphs:
        doc.add_paragraph(paragraph)
    doc.save(requirements)
    out = tmp_path / "review"
    args = [str(requirements), "--out", str(out)]
    args += ["--prepare-host-review"] if host_review else ["--analysis-mode", "rule_only"]
    assert analyse(parse_args(args)) == 0
    spec = json.loads((out / "format-spec.json").read_text())
    return out, spec


@pytest.mark.parametrize("paragraphs,roles,front", [
    pytest.param(["英文摘要标题字体为 Times New Roman。"], {"abstract_title_en"}, None, id="font-only"),
    pytest.param(["英文摘要标题字体为 Arial。"], {"abstract_title_en"}, None, id="different-font-control"),
    pytest.param(["摘要页码用罗马数字。"], {"page"}, "roman", id="numeral-control"),
    pytest.param(["英文摘要标题字体为 Times New Roman；前置页码采用罗马数字。"],
                 {"abstract_title_en", "page"}, "roman", id="separate-font-and-numbering"),
    pytest.param(["英文关键词用小四号。"], {"keywords_en"}, None, id="english-keywords"),
    pytest.param(["中文关键词用小四号。"], {"keywords_zh"}, None, id="chinese-keywords-control"),
    pytest.param(["英文摘要正文，宋体，小四号。"], {"abstract_body_en"}, None, id="english-body-not-language-of-font"),
    pytest.param(["中文摘要正文，宋体，小四号。"], {"abstract_body_zh"}, None, id="chinese-body-control"),
    pytest.param(["英文摘要“Abstract”标题用三号 Times New Roman 体加粗居中，段后0行，固定值20磅。", "（四）目录"],
                 {"abstract_title_en"}, None, id="followed-by-toc"),
    pytest.param(["英文摘要“Abstract”标题用三号 Times New Roman 体加粗居中，段后0行，固定值20磅。", "致谢"],
                 {"abstract_title_en"}, None, id="followed-by-acknowledgments"),
    pytest.param(["英文摘要标题字体为 Times New Roman，摘要页码用罗马数字。"],
                 {"abstract_title_en", "page"}, "roman", id="mixed-in-one-sentence"),
    pytest.param(["前置页码用 Roman。"], {"page"}, "roman", id="explicit-legacy-numeral"),
])
def test_language_and_page_scope_through_extraction(tmp_path, paragraphs, roles, front):
    _, spec = extract(tmp_path, paragraphs)
    assert {r["role"] for r in spec["requirements"]} == roles
    assert spec.get("page", {}).get("page_number", {}).get("front_matter_format") == front
    if roles == {"abstract_title_en"} and "Abstract" in paragraphs[0]:
        style = spec["roles"]["abstract_title_en"]
        assert style["font"] == {"latin": "Times New Roman", "size_pt": 16, "bold": True}
        assert style["paragraph"]["alignment"] == "center"
        assert style["paragraph"]["line_spacing"] == {"type": "exact", "value": 20.0, "unit": "pt"}


def test_same_evidence_keyword_binding_and_separate_toc_boundary(tmp_path):
    _, spec = extract(tmp_path, [
        "（二）摘要",
        "摘要两字居中，三号黑体。摘要内容为宋体，小四号。其后关键词为小四号宋体，大纲级别正文文本，无缩进，固定值18磅。",
        "英文摘要“Abstract”标题居中，三号Times New Roman，加粗。"
        "下空一行为摘要内容，小四号Times New Roman体，两端对齐。"
        "摘要内容后打印“Key Words:”，小四号Times New Roman体，加粗。"
        "其后关键词用小四号Times New Roman体，大纲级别正文文本，固定值20磅。",
        "（三）目录",
        "目录条目用五号宋体，固定值15磅。",
        "正文用五号宋体，固定值24磅。",
    ])
    styles = spec["roles"]
    assert styles["abstract_title_zh"]["font"]["cjk"] == "SimHei"
    assert styles["abstract_body_zh"]["font"]["cjk"] == "SimSun"
    assert styles["abstract_title_en"]["font"]["latin"] == "Times New Roman"
    assert styles["abstract_body_en"]["font"]["latin"] == "Times New Roman"
    assert styles["keywords_zh"]["font"]["size_pt"] == 12
    assert styles["keywords_en"]["font"]["size_pt"] == 12
    assert styles["keywords_zh"]["paragraph"]["line_spacing"]["value"] == 18
    assert styles["keywords_en"]["paragraph"]["line_spacing"]["value"] == 20
    assert styles["toc"]["paragraph"]["line_spacing"]["value"] == 15
    assert styles["body_text"]["paragraph"]["line_spacing"]["value"] == 24
    assert all(r["role"] != "page" for r in spec["requirements"])


def test_competing_abstract_languages_hold_unqualified_keyword_style(tmp_path):
    out, spec = extract(tmp_path, [
        "中文摘要正文用小四号宋体。英文摘要正文用小四号Calibri。关键词用五号。",
    ])
    assert "keywords_zh" not in spec["roles"]
    assert "keywords_en" not in spec["roles"]
    questions = json.loads((out / "questions.json").read_text())
    assert any(set(q["candidate_roles"]) == {"keywords_zh", "keywords_en"} for q in questions)


def test_keyword_label_cannot_transfer_explicit_chinese_target_to_english(tmp_path):
    _, spec = extract(tmp_path, [
        "英文摘要标题使用三号Times New Roman。中文关键词用小四号黑体。",
    ])
    assert spec["roles"]["keywords_zh"]["font"] == {"cjk": "SimHei", "size_pt": 12}
    assert "keywords_en" not in spec["roles"]


def test_prepared_review_preserves_source_span_without_claiming_acceptance(tmp_path):
    paragraph = "英文摘要“Abstract”标题用三号Times New Roman。其后关键词小四号，固定值20磅。"
    out, spec = extract(tmp_path, [paragraph, "（三）目录"], host_review=True)
    req = json.loads((out / "llm-request.json").read_text())
    chunks = json.loads((out / "llm-request-chunks.json").read_text())
    assert chunks
    for c in req["clauses"]:
        span = c["source_span"]
        assert c["source_text_full"][span["start_offset"]:span["end_offset"]] == span["text"]
    assert spec["status"] == "needs_clarification"
    assert spec["semantic_review_provenance_valid"] is False
    assert spec["roles"]["abstract_title_en"]["font"]["size_pt"] == 16
    assert spec["roles"]["keywords_en"]["font"]["size_pt"] == 12
    assert "page" not in spec


def test_exact_printed_keyword_label_style_is_not_a_value_style(tmp_path):
    out, spec = extract(tmp_path, [
        "摘要内容后打印“关键词：”，小四号黑体。其后关键词内容用小四号宋体。",
        "英文摘要标题为三号Times New Roman。摘要内容后打印“Key Words:”，小四号加粗。"
        "其后关键词使用小四号Times New Roman体。",
    ])
    assert spec["roles"]["keywords_zh"]["font"] == {"size_pt": 12, "cjk": "SimSun"}
    assert spec["roles"]["keywords_en"]["font"] == {"size_pt": 12, "latin": "Times New Roman"}
    diagnostic = json.loads((out / "questions.json").read_text())
    assert len([q for q in diagnostic if "标签" in q["question"]
                and set(q["candidate_roles"]) & {"keywords_zh", "keywords_en"}]) == 2


def test_split_outline_continuation_uses_nearest_subject_in_its_sentence(tmp_path):
    _, spec = extract(tmp_path, [
        "摘要两字居中，三号黑体。"
        "摘要两字下空一行为摘要内容，正文说明用小四号宋体，大纲级别正文文本，"
        "两端对齐，首行缩进2字符，固定值19磅。",
        "（四）目录",
    ])
    requirement = next(r for r in spec["requirements"] if r["source_text"].startswith("正文文本"))
    assert requirement["role"] == "abstract_body_zh"
    assert requirement["properties"]["paragraph"]["line_spacing"]["value"] == 19
    assert requirement["properties"]["paragraph"]["first_line_indent_chars"] == 2
    assert "font" not in requirement["properties"]
    assert spec["roles"]["abstract_title_zh"]["paragraph"]["alignment"] == "center"
    assert "first_line_indent_chars" not in spec["roles"]["abstract_title_zh"]["paragraph"]


@pytest.mark.parametrize("source,language,title_font,body_font", [
    pytest.param("英文摘要标题用三号 Arial，英文摘要正文用小四号 Cambria，两端对齐。",
                 "en", {"latin": "Arial", "size_pt": 16}, {"latin": "Cambria", "size_pt": 12},
                 id="both-english-subjects-explicit"),
    pytest.param("英文摘要“Abstract”标题用三号 Arial，摘要内容用小四号 Cambria，两端对齐。",
                 "en", {"latin": "Arial", "size_pt": 16}, {"latin": "Cambria", "size_pt": 12},
                 id="english-title-with-quoted-literal"),
    pytest.param("中文摘要标题用三号黑体，摘要内容用小四号宋体，两端对齐。",
                 "zh", {"cjk": "SimHei", "size_pt": 16}, {"cjk": "SimSun", "size_pt": 12},
                 id="chinese-title-with-bare-abstract-body"),
])
def test_same_sentence_abstract_subjects_never_share_formatting(tmp_path, source, language, title_font, body_font):
    _, spec = extract(tmp_path, [source, "（四）目录"])
    title = spec["roles"][f"abstract_title_{language}"]
    body = spec["roles"][f"abstract_body_{language}"]
    assert title["font"] == title_font
    assert "alignment" not in title.get("paragraph", {})
    assert body["font"] == body_font
    assert body["paragraph"]["alignment"] == "justify"
    assert "toc" not in spec["roles"]


def test_same_sentence_unqualified_body_after_abstract_holds_its_scope(tmp_path):
    out, spec = extract(tmp_path, [
        "英文摘要“Abstract”标题用三号 Arial，正文用小四号 Cambria，两端对齐。",
    ])
    assert spec["roles"] == {"abstract_title_en": {"font": {"latin": "Arial", "size_pt": 16}}}
    qs = json.loads((out / "questions.json").read_text())
    assert any(set(q["candidate_roles"]) == {"abstract_body_en", "body_text"} for q in qs)


@pytest.mark.parametrize("paragraph,role,keyword_font", [
    pytest.param("摘要内容后打印“关键词：”用小四号黑体，关键词内容用小四号宋体。",
                 "keywords_zh", {"cjk": "SimSun", "size_pt": 12}, id="chinese"),
    pytest.param("英文摘要标题为三号Times New Roman。打印“Key Words:”，使用 Arial、加粗，关键词内容用小四号 Cambria。",
                 "keywords_en", {"latin": "Cambria", "size_pt": 12}, id="english-split-printed-label"),
    pytest.param("中文摘要后打印“关键词：”，标签用小四号黑体，词值采用小四号宋体。",
                 "keywords_zh", {"cjk": "SimSun", "size_pt": 12}, id="explicit-value-relative-to-label"),
])
def test_same_sentence_keyword_label_and_value_never_share_style(tmp_path, paragraph, role, keyword_font):
    out, spec = extract(tmp_path, [paragraph])
    assert spec["roles"][role]["font"] == keyword_font
    assert [r["properties"]["font"] for r in spec["requirements"] if r["role"] == role] == [keyword_font]
    qs = json.loads((out / "questions.json").read_text())
    assert any("标签" in q["question"] and q["candidate_roles"] == [role] for q in qs)
    clauses = json.loads((out / "requirement-clauses.json").read_text())
    assert all(paragraph[c["source_span"]["start_offset"]:c["source_span"]["end_offset"]] == c["source_span"]["text"]
               for c in clauses)


def test_same_sentence_explicit_chinese_body_does_not_inherit_english_title_language(tmp_path):
    out, spec = extract(tmp_path, [
        "英文摘要“Abstract”标题用三号 Arial，中文摘要的正文用小四号宋体，两端对齐。",
    ], host_review=True)
    assert spec["roles"]["abstract_title_en"] == {"font": {"latin": "Arial", "size_pt": 16}}
    assert spec["roles"]["abstract_body_zh"]["font"] == {"cjk": "SimSun", "size_pt": 12}
    assert spec["roles"]["abstract_body_zh"]["paragraph"]["alignment"] == "justify"
    assert spec["status"] == "needs_clarification"
    req = json.loads((out / "llm-request.json").read_text())
    c = req["clauses"][0]
    assert len(req["clauses"]) == 1
    assert c["source_span"]["text"] == c["text"]
    assert {r["role"] for r in spec["requirements"] if r["clause_ids"] == [c["id"]]} == {
        "abstract_title_en", "abstract_body_zh",
    }


def test_label_colon_is_not_required_when_label_is_explicitly_quoted(tmp_path):
    out, spec = extract(tmp_path, [
        "英文摘要标题为三号Times New Roman。打印“Key Words”，使用 Arial、加粗，关键词内容用小四号 Cambria。",
    ])
    assert spec["roles"]["keywords_en"]["font"] == {"latin": "Cambria", "size_pt": 12}
    qs = json.loads((out / "questions.json").read_text())
    assert any("标签" in q["question"] and q["candidate_roles"] == ["keywords_en"] for q in qs)
