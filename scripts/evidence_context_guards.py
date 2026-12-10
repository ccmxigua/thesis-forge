"""High-confidence semantic guards backed by bounded source evidence.

These guards do not invent executable DOCX properties.  They only refine a
review when the extracted clause is an isolated annotation whose nearby source
evidence identifies its physical meaning.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


SPINE_CLEARANCE_REASON = (
    "原始模板的书脊示范图以箭头标注书脊上、下端各约3cm；这是实体装订/书脊制作要求，"
    "不能由普通DOCX正文排版后端生成或验证。"
)

SAMPLE_CONTENT_REASON = (
    "该段落是输入模板中的样例内容；证据只表明样例文本在模板中出现，"
    "没有表明提交论文必须复制该内容，因此不能据此生成DOCX格式义务。"
)

_NORMATIVE_MARKERS = re.compile(
    r"(?:必须|应当|须(?:要)?|要求|规定|格式(?:为|要求)|采用|使用|设置|填写|不得|不能|"
    r"按照|按本|统一为|标题(?:为|应)|正文(?:为|使用)|参考文献(?:按|采用|格式))"
)
_NUMBERED_ENTRY = re.compile(r"^\s*(?:\[\s*\d+\s*\]|[（(]\s*\d+\s*[）)])\s*")
_BARE_NORMATIVE_SHOULD = re.compile(
    r"应(?=(?:在|于|为|由|以|按|按照|根据|具有|包括|包含|采用|使用|设置|填写|"
    r"另起|居中|注明|列出|保持|分为|符合|满足|遵循|进行|放在|置于|不超过|不少于))"
)
_DIRECT_NORMATIVE_PROHIBITION = re.compile(
    r"(?:不要|不应|不宜)(?=\s*(?:使用|用|出现|包括|包含|插入|放置|列出|打印|书写|加上|加))"
)
_REFERENCE_AUTHOR_TITLE_SEPARATOR = re.compile(r"^([^\.．。]{1,60})[\.．。]\s*(?=\S)")
_PARENTHESIZED_ITEM = re.compile(r"^\(\s*([1-9][0-9]?)\s*\)\s*")
_REFERENCE_TYPE_MARKER = re.compile(r"\[\s*(?:[ABCDGJKMNPQRSZ]|DB|CP|DS|EB|OL)(?:\s*/\s*OL)?\s*\]", re.I)
_STRUCTURAL_LIST_ITEM = re.compile(
    r"^(?P<topic>[^、,:;.!?。“”《》()\[\]]{1,40}?)(?:的)?(?:内容|组成|结构|栏目|部分)"
    r"\s*(?:包括|包含|涵盖)\s*[^、,:;.!?]{1,80}[、,]\s*[^\s、,:;.!?]"
)
_WRITING_ACTION = r"(?:编写|撰写|编排|排版|编制)"
_PRESCRIPTIVE_INTRO_SUFFIX = (
    r"(?:必须|须|应(?:当)?)\s*(?:遵循|遵照|遵守|符合|满足)\s*(?:以下|下列)"
    r"\s*(?:原则|要求|规定|规则|标准)"
)
_SECTION_ORDINAL = re.compile(r"^\d{1,2}[.、]\s*")
_SAMPLE_SCOPE_ORDINAL = r"(?:[0-9]{1,2}|[〇零一二三四五六七八九十百两]{1,6})"
_SAMPLE_SCOPE_HEADING_PREFIX = re.compile(
    rf"^(?:{_SAMPLE_SCOPE_ORDINAL}[.、]|\(\s*{_SAMPLE_SCOPE_ORDINAL}\s*\))\s*"
)
_SCOPE_DISCLAIMER = re.compile(
    r"(?:仅|只)\s*(?:供|作(?:为)?|用作|用于)|不\s*(?:作(?:为)?|属于|适用(?:于)?)"
)
_FORWARD_SCOPE_SUBJECT = r"(?:以下|下列|下面|本节|本页|本部分)(?:内容|各项|各条|条目)?\s*(?:均|都)?\s*"
_REFERENCE_EXAMPLE_SCOPE = re.compile(
    r"^(?:附录(?:\s*[A-Z0-9一二三四五六七八九十]+)?\s*:\s*)?"
    rf"(?:{_FORWARD_SCOPE_SUBJECT}(?:为|是|列出|列示|作为)\s*)?"
    r"(?:参考文献|(?:在学期间)?发表(?:的)?(?:论文|成果)|科研成果)"
    r"\s*(?:的)?(?:格式)?\s*(?:示例|范例|样例)(?=$|\s*[,。;:])"
)
_FORWARD_SCOPE_PREFIX = re.compile(rf"^{_FORWARD_SCOPE_SUBJECT}")
_MAX_STRUCTURAL_LIST_ORDINAL = 12
_APPENDIX_HEADING = re.compile(r"^\s*附录\s*[A-ZＡ-Ｚ0-9一二三四五六七八九十]+\s*$", re.I)
_EDUCATION_ENTRY = re.compile(r"^\s*(?:\d{4}|YYYY-MM).*(?:大学|学士|硕士|博士|学位)")


def _has_normative_marker(text: str) -> bool:
    """Return whether the clause itself contains an explicit norm cue.

    The check intentionally does not inspect all neighboring context.  A
    nearby heading may contain words such as ``要求`` while the current
    paragraph is still a concrete sample value; only the cited text can
    establish a direct normative statement.
    """
    # A bare “应” is normative only when it introduces a common predicate.
    # This catches forms such as “摘要应具有…” and “字数应在…”, without
    # treating lexical occurrences like “应急” or “应用” as an obligation.
    return bool(
        _NORMATIVE_MARKERS.search(text) or _BARE_NORMATIVE_SHOULD.search(text)
        or _DIRECT_NORMATIVE_PROHIBITION.search(text)
    )


def _numbered_reference_citation(text: str) -> bool:
    """Recognize a local author/title citation shape after a list number.

    Nearby bibliography headings are only broad context. A short lead-in
    followed by an author/title separator is local evidence that the numbered
    line is a reference entry. A normative predicate in the lead-in rules out
    treating that punctuation alone as citation syntax; words in a citation's
    author or title do not change its sample-content scope.
    """
    numbered = _NUMBERED_ENTRY.match(text)
    if not numbered:
        return False
    body = text[numbered.end():].strip()
    separator = _REFERENCE_AUTHOR_TITLE_SEPARATOR.match(body)
    if not separator:
        return False
    lead_in = separator.group(1).strip()
    return bool(lead_in and not _has_normative_marker(lead_in))


def _normalized_paragraph(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _body_paragraph_span(clause: dict[str, Any]) -> tuple[int, int, str, str] | None:
    """Use source-bound body paragraph evidence, not flattened order or table cells."""
    location = clause.get("location")
    span = clause.get("source_span")
    if (
        clause.get("source_kind") != "paragraph" or not isinstance(location, dict)
        or location.get("part") != "document" or not isinstance(span, dict)
        or span.get("location") != location
    ):
        return None
    index, offset, text = location.get("child_index"), span.get("start_offset"), span.get("text")
    paragraph = clause.get("source_text_full")
    if (
        type(index) is not int or index < 0 or type(offset) is not int or offset < 0
        or not isinstance(text, str) or not isinstance(paragraph, str)
    ):
        return None
    return index, offset, _normalized_paragraph(text), _normalized_paragraph(paragraph)


def _prescriptive_lead_in(exact: str, paragraph: str, topic: str) -> bool:
    # A positive writing instruction must name the same topic. A permissive
    # prefix would absorb negations in “不是必须” or a directive on another topic.
    target = re.escape(topic)
    writing = rf"(?:{target}(?:的)?\s*{_WRITING_ACTION}|{_WRITING_ACTION}\s*{target})"
    if not re.fullmatch(rf"{writing}\s*{_PRESCRIPTIVE_INTRO_SUFFIX}", exact):
        return False
    if not paragraph.endswith(":"):
        return False
    statement = paragraph[:-1].rstrip()
    if not statement.endswith(exact):
        return False
    prior = statement[:-len(exact)].rstrip()
    # The exact instruction must end this paragraph. Earlier sentences can
    # only provide same-topic context, not establish a sample/other scope.
    if not prior:
        return True
    if not prior.endswith(("。", ";")):
        return False
    return all(
        _SECTION_ORDINAL.sub("", fragment.strip()).startswith(topic)
        and not _SCOPE_DISCLAIMER.search(fragment)
        for fragment in re.split(r"[。;]", prior)
        if fragment.strip()
    )


def _opens_sample_scope(paragraph: str) -> bool:
    """Recognize an explicit sample heading or forward exclusion, not mere proximity."""
    paragraph = _SAMPLE_SCOPE_HEADING_PREFIX.sub("", paragraph)
    forward = _FORWARD_SCOPE_PREFIX.match(paragraph)
    return bool(
        _REFERENCE_EXAMPLE_SCOPE.match(paragraph)
        or (forward and _SCOPE_DISCLAIMER.match(paragraph, forward.end()))
    )


def _whole_prescriptive_item(exact: str, paragraph: str) -> bool:
    return (
        paragraph.rstrip(" :;。") == exact.rstrip(" :;。")
        and not _REFERENCE_TYPE_MARKER.search(paragraph)
        and not _SCOPE_DISCLAIMER.search(paragraph)
    )


def _inside_prescriptive_structural_list(clause: dict[str, Any], clauses: list[dict[str, Any]]) -> bool:
    """A local enumeration can establish scope without a modal in every item.

    Require a real same-topic instruction plus a contiguous native sequence.
    Square-bracket numbering and local citations are never eligible for this
    fallback. A numbered fragment cannot confer scope past more text in its
    own paragraph, which may contain a sample or other source boundary.
    """
    current = _body_paragraph_span(clause)
    if not current or current[1] != 0:
        return False
    index, _, text, paragraph = current
    if not _whole_prescriptive_item(text, paragraph):
        return False
    item = _PARENTHESIZED_ITEM.match(text)
    structure = _STRUCTURAL_LIST_ITEM.match(text[item.end():]) if item else None
    if not structure:
        return False
    ordinal = int(item[1])
    if ordinal > _MAX_STRUCTURAL_LIST_ORDINAL or index < ordinal:
        return False

    lead_index = index - ordinal
    topic = structure["topic"].strip()
    if not topic:
        return False
    siblings: dict[int, list[str]] = {}
    has_lead = False
    for candidate in clauses:
        bound = _body_paragraph_span(candidate)
        if not bound:
            continue
        candidate_index, offset, exact, paragraph = bound
        # An explicit sample heading or exclusion in the immediately preceding
        # body paragraph cannot be overwritten by matching wording in a sample.
        if candidate_index == lead_index - 1 and _opens_sample_scope(paragraph):
            return False
        if candidate_index == lead_index and _prescriptive_lead_in(exact, paragraph, topic):
            has_lead = True
        elif (
            lead_index < candidate_index < index and offset == 0
            and _whole_prescriptive_item(exact, paragraph)
        ):
            siblings.setdefault(candidate_index, []).append(exact)
    if not has_lead:
        return False
    for number in range(1, ordinal):
        entries = siblings.get(lead_index + number, [])
        if len(entries) != 1:
            return False
        sibling = entries[0]
        marker = _PARENTHESIZED_ITEM.match(sibling)
        if (
            not marker or int(marker[1]) != number or _numbered_reference_citation(sibling)
            or not (_has_normative_marker(sibling) or _STRUCTURAL_LIST_ITEM.match(sibling[marker.end():]))
        ):
            return False
    return True


def sample_content_guard(
    clause: dict[str, Any], clauses: list[dict[str, Any]] | None = None,
) -> dict[str, str] | None:
    """Identify high-confidence sample content that cannot be executable.

    Requirements DOCX files often combine instructions with a filled thesis
    example.  Presence of a numbered reference, an appendix data label, or a
    placeholder education/publication entry is not, by itself, a formatting
    requirement.  This guard is deliberately narrow and fail-open for
    ambiguous prose: it only fires when bounded source context identifies a
    known sample-content section and the cited clause has neither direct
    normative wording nor a verified local prescriptive enumeration.

    The result is metadata for an audit/normalization layer; it never invents
    a replacement requirement.
    """
    span = clause.get("source_span")
    exact = span.get("text") if isinstance(span, dict) else None
    # The main contract checks the evidence offsets and digest before this
    # decision; don't infer a local predicate from neighboring paragraphs.
    text = unicodedata.normalize("NFKC", exact or str(clause.get("text") or "")).strip()
    if not text:
        return None
    source_kind = str(clause.get("source_kind") or clause.get("evidence_context", {}).get("kind") or "")
    if source_kind not in {"paragraph", "table_cell", "table"}:
        return None
    context = unicodedata.normalize(
        "NFKC", bounded_clause_context(clause, clauses or []),
    )

    if _NUMBERED_ENTRY.match(text) and re.search(r"参考文献|发表.*(?:论文|成果)|科研成果", context):
        # Do not let a distant bibliography/publication heading turn any
        # parenthesized normative clause into a sample. A local citation form
        # is stronger evidence and remains a sample even if the author or title
        # happens to contain a normative-looking word.
        if _numbered_reference_citation(text):
            return {
                "kind": "numbered_bibliography_entry",
                "reason": SAMPLE_CONTENT_REASON,
            }
        if _has_normative_marker(text) or _inside_prescriptive_structural_list(clause, clauses or []):
            return None
        return {
            "kind": "numbered_bibliography_entry",
            "reason": SAMPLE_CONTENT_REASON,
        }

    if _has_normative_marker(text):
        return None

    # Appendix headings themselves can be genuine structural requirements.
    # Only classify their concrete title/data/cell contents as sample content.
    if "附录" in context and not _APPENDIX_HEADING.fullmatch(text):
        appendix_data = (
            source_kind == "table_cell"
            or bool(re.match(r"^\s*表\s*[A-ZＡ-Ｚ]?\d+\b", text, re.I))
            or bool(re.search(r"\d{4}年度.*(?:数据|统计)", text))
            or bool(re.search(r"(?:投资|税收)增长速度", text))
        )
        if appendix_data:
            return {
                "kind": "appendix_sample_content",
                "reason": SAMPLE_CONTENT_REASON,
            }

    if "教育经历" in context and _EDUCATION_ENTRY.fullmatch(text):
        return {
            "kind": "education_sample_content",
            "reason": SAMPLE_CONTENT_REASON,
        }

    return None


def bounded_clause_context(clause: dict[str, Any], clauses: list[dict[str, Any]]) -> str:
    """Collect direct and structurally nearby evidence without fuzzy matching.

    ``location.order`` is a flattened evidence order, not a document-layout
    boundary: a table can move the next paragraph many order units away while
    an unrelated appendix heading can still fall inside a broad numeric
    window.  Use the native document/table position when it is available and
    keep the order fallback deliberately narrow.  This prevents a distant
    ``附录`` instruction from reclassifying an unrelated cover or spine sample
    while retaining context for a sample cell immediately under an appendix
    heading.
    """
    pieces = [
        str(clause.get("text") or ""),
        str(clause.get("source_text_full") or ""),
        *[str(value) for value in clause.get("context_before", [])],
        *[str(value) for value in clause.get("context_after", [])],
    ]
    location = clause.get("location") or {}
    part = location.get("part")
    order = location.get("order")
    structural_positions = [
        value for key in ("child_index", "table_child_index")
        if isinstance((value := location.get(key)), int)
    ]
    for candidate in clauses:
        candidate_location = candidate.get("location") or {}
        if candidate_location.get("part") != part:
            continue
        candidate_positions = [
            value for key in ("child_index", "table_child_index")
            if isinstance((value := candidate_location.get(key)), int)
        ]
        if structural_positions and candidate_positions:
            if min(
                abs(left - right)
                for left in structural_positions
                for right in candidate_positions
            ) > 12:
                continue
        elif isinstance(order, int):
            candidate_order = candidate_location.get("order")
            if not isinstance(candidate_order, int) or abs(candidate_order - order) > 8:
                continue
        else:
            continue
        pieces.extend([
            str(candidate.get("text") or ""),
            str(candidate.get("source_text_full") or ""),
        ])
    return " ".join(piece for piece in pieces if piece)


def spine_clearance_external(clause: dict[str, Any], clauses: list[dict[str, Any]]) -> bool:
    """Whether an isolated 3 cm label is evidenced as a physical spine note."""
    text = unicodedata.normalize("NFKC", str(clause.get("text") or "")).strip()
    context = unicodedata.normalize("NFKC", bounded_clause_context(clause, clauses))
    return bool(
        re.fullmatch(r"3\s*(?:cm|厘米)\s*左右(?:3\s*(?:cm|厘米)\s*左右)?", text)
        and "书脊" in context
        and re.search(r"示范|印刷|装订", context)
    )
