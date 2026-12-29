"""Read-only signals in a narrow, fully enumerated automatic TOC.

No inference of host commands, shared object identity, physical pages or
native results. The ordinary bookmark-based comparison stays independent.
"""
from collections import Counter
from hashlib import sha256
from unicodedata import normalize
import re

from docx.text.paragraph import Paragraph
from lxml import etree as ET

from mapped_text_source import has_binding
from native_toc_folio_gate import (
    HYPERLINK, PAGEREF, W, ancestor, anchor_from, need, text_of,
)
from saved_docx_guard import (
    check_literal_defaults, check_literal_paragraph, check_literal_properties, check_literal_xml,
)
from section_property_order import inspect_section_order
from toc_refresh import BLOCKED
from uno_toc_evidence import _level
from word_web_header_candidate import field_flag, style_chain

SPACE = "{http://www.w3.org/XML/1998/namespace}space"
PARA_ID = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"
LOCAL = re.compile(r"[^\W\d]\w{0,39}")
ROW = "refresh_signal_row_unresolved"
TARGET = "refresh_signal_target_unresolved"


def capture_revisions(stack, inputs):
    """Reuse the held-descriptor checks already used for PDF destination diagnostics."""
    from toc_paragraph_start_diagnostic import _snapshot
    snapshots = {}
    seen = set()
    for label, (path, expected) in inputs.items():
        if path is None:
            continue
        item = stack.enter_context(_snapshot(path))
        need(item.identity[:2] not in seen, "refresh_signal_copy_not_separate")
        seen.add(item.identity[:2])
        need(sha256(item.raw).hexdigest() == expected, "refresh_signal_"+label+"_sha256_mismatch")
        snapshots[label] = item
    return snapshots


def confirm_revisions(snapshots):
    from toc_paragraph_start_diagnostic import _confirm_snapshot
    for item in snapshots.values():
        _confirm_snapshot(item)


def _payload(child):
    """Do not silently drop extra content, including content inside formatting."""
    need(child.tag == W+"r" and len(child) in (1, 2)
         and (len(child) == 1 or child[0].tag == W+"rPr"), ROW)
    token = child[-1]
    need(token.tag in {W+"t", W+"tab", W+"fldChar", W+"instrText"} and not len(token), ROW)
    if token.tag == W+"fldChar":
        need(not field_flag(token, "fldLock") and not field_flag(token, "dirty")
             and set(token.attrib) <= {W+"fldCharType", W+"fldLock", W+"dirty"}, ROW)
    elif token.tag == W+"tab":
        need(not token.attrib, ROW)
    else:
        need(set(token.attrib) <= {SPACE} and token.get(SPACE, "default") in {"default","preserve"}, ROW)
    if token.tag in (W+"fldChar", W+"tab"):
        need(not (token.text or "").strip(), ROW)
    return token


def _check_markup(p, styles):
    need(not has_binding(p) and not any(n.tag in BLOCKED for n in p.iter()), ROW)
    check_literal_paragraph(p, styles)


def _begin(field):
    return [field["begin"], *field["instruction_nodes"], field["separator"]]


def _result(tokens, ref):
    """One or more text runs, one tab, a complete literal page field."""
    tabs = [i for i, item in enumerate(tokens) if item.tag == W+"tab"]
    need(len(tabs) == 1 and tabs[0] > 0, ROW)
    title, rest = tokens[:tabs[0]], tokens[tabs[0]+1:]
    start = _begin(ref)
    need(all(n.tag == W+"t" for n in title) and len(rest) > len(start)+1
         and rest[:len(start)] == start and rest[-1] is ref["end"]
         and all(n.tag == W+"t" for n in rest[len(start):-1]), ROW)
    value = "".join(n.text or "" for n in title)
    need(value and value == value.strip() and not any(c in value for c in "\r\n\t"), ROW)
    stored = "".join(ref["cached_text"])
    need(stored and stored == stored.strip(), ROW)
    return value


def _one_link(p, children, frame, markup):
    """Bind a link to its own field tree. A relationship cannot be a local link."""
    if markup:
        need(len(children) == 1 and children[0].tag == W+"hyperlink", ROW)
        element = children[0]
        need(set(element.attrib) <= {W+"anchor", W+"history"}
             and element.get(W+"history", "0") in ("0", "1", "on", "off", "true", "false"), ROW)
        anchor, code, ref = element.get(W+"anchor", ""), None, frame
        tokens = [_payload(r) for r in element]
    else:
        need(frame["opcode"] == "HYPERLINK" and frame["parent_result"]
             and len(frame["children"]) == 1 and not frame["simple_fields"]
             and not frame["unsafe"], ROW)
        ref = frame["children"][0]
        code = "".join(frame["instruction"]).strip()
        anchor = anchor_from(HYPERLINK, frame)
        tokens = [_payload(r) for r in children]
        start = _begin(frame)
        need(len(tokens) > len(start) and tokens[:len(start)] == start
             and tokens[-1] is frame["end"], ROW)
        tokens = tokens[len(start):-1]
    need(ref["opcode"] == "PAGEREF" and ref["parent_result"] and not ref["children"]
         and not ref["simple_fields"] and not ref["unsafe"] and LOCAL.fullmatch(anchor)
         and not anchor.casefold().startswith("_goback")
         and anchor == anchor_from(PAGEREF, ref), ROW)
    return p, ref, anchor, _result(tokens, ref), code


def _unreferenced_return_range(archive):
    """Reject even split field references, including references in other stories."""
    from word_web_header_candidate import parse
    need(archive is not None, ROW)
    for name in archive.namelist():
        if not name.startswith("word/") or not name.endswith((".xml", ".rels")):
            continue
        part = parse(archive.read(name))
        # Conservative across adjacent commands too. Ambiguity is a hold.
        instructions = "".join(n.text or "" for n in part.iter(W+"instrText", W+"delInstrText"))
        need("_goback" not in instructions.casefold(), ROW)
        for element in part.iter():
            for key, value in element.attrib.items():
                if key in (W+"anchor", W+"docLocation", W+"instr", "Target"):
                    need("_goback" not in value.casefold(), ROW)


def _check_directory_gallery(container):
    """Check the exact plain built-in gallery shared by both editor cases."""
    need(container.tag == W+"sdtContent", ROW)
    sdt = container.getparent()
    need([n.tag for n in sdt] == [W+"sdtPr", W+"sdtContent"] and not sdt.attrib
         and not container.attrib and not sdt[0].attrib, ROW)
    props = sdt[0]
    need([n.tag for n in props] == [W+"id", W+"docPartObj"], ROW)
    ident, kind = props
    need(set(ident.attrib) == {W+"val"} and not len(ident)
         and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,9})", ident.get(W+"val"))
         and -(2**31) <= int(ident.get(W+"val")) < 2**31, ROW)
    # Decimal spellings such as +0880 and 880 can name the same control.
    number = int(ident.get(W+"val"))
    for group in sdt.getparent().iter(W+"sdtPr"):
        for other in group.findall(W+"id"):
            token = other.get(W+"val", "").strip()
            need(re.fullmatch(r"[+-]?[0-9]{1,10}", token)
                 and (other is ident or int(token) != number), ROW)
    need(not kind.attrib and [n.tag for n in kind] == [W+"docPartGallery", W+"docPartUnique"]
         and dict(kind[0].attrib) == {W+"val":"Table of Contents"} and not len(kind[0])
         and not kind[1].attrib and not len(kind[1]), ROW)


def _directory_return_end(container, first, last, styles, archive):
    """Prove a single editor return range around a complete TOC, outside its fields."""
    if container.tag != W+"sdtContent":
        return None
    marks = list(container.iter(W+"bookmarkStart", W+"bookmarkEnd"))
    if not (any(m.get(W+"name", "").casefold() == "_goback" for m in marks)
            or (len(last) and last[-1].tag == W+"bookmarkEnd")):
        return None
    _check_directory_gallery(container)
    need(len(marks) == 2 and len(container) >= 2 and container[1] is first
         and container[-1] is last and container[0].tag == W+"p", ROW)
    title, (start, end) = container[0], marks
    _check_markup(title, styles)
    content = list(title)[int(title.find(W+"pPr") is not None):]
    need(len(content) >= 2 and content[0] is start and last[-1] is end
         and start.tag == W+"bookmarkStart" and end.tag == W+"bookmarkEnd"
         and set(start.attrib) == {W+"id", W+"name"} and start.get(W+"name") == "_GoBack"
         and dict(end.attrib) == {W+"id":start.get(W+"id")}
         and not len(start) and not len(end), ROW)
    # inspect_structure has already proved unique, well-formed IDs across stories.
    tokens = [_payload(r) for r in content[1:]]
    need(all(t.tag == W+"t" for t in tokens), ROW)
    label = "".join(t.text or "" for t in tokens)
    need(label and label == label.strip() and not any(c in label for c in "\r\n\t"), ROW)
    _unreferenced_return_range(archive)
    return end


def _declared_heading_range(code):
    """Retain the omission in the observed gallery field. No inferred levels."""
    if code == r"TOC \o \z \u \h":
        return None
    command = re.fullmatch(r'TOC\s+\\o\s+"([1-9])-([1-9])"((?:\s+\\[hzu]){1,3})',
                           code.strip(), re.ASCII | re.I)
    need(command and command[1] <= command[2], ROW)
    flags = command[3].lower().split()
    need(r"\h" in flags and len(flags) == len(set(flags)), ROW)
    return [int(command[1]), int(command[2])]


def signal_links(doc, toc, *, archive=None):
    """Verify all paragraphs in one container, including the optional end-only row."""
    need(toc["parent"] is None and toc["children"] and not toc["unsafe"]
         and not toc["simple_fields"], ROW)
    levels = _declared_heading_range("".join(toc["instruction"]))
    body = doc._element.body
    first, last = [ancestor(toc[k], "p") for k in ("begin", "end")]
    need(first is not None and last is not None and first.getparent() is last.getparent(), ROW)
    container = first.getparent()
    if container is not body:
        sdt = container.getparent()
        need(container.tag == W+"sdtContent" and sdt is not None and sdt.tag == W+"sdt"
             and sdt.getparent() is body and sdt.findall(W+"sdtContent") == [container]
             and not any(True for _ in sdt.iter(W+"lock", W+"showingPlcHdr")), ROW)
        # A mapped, placeholder or multiply declared container is not a plain result.
        check_literal_xml(sdt)
        need([n.tag for n in sdt] == [W+k for k in ("sdtPr","sdtEndPr","sdtContent")
                                     if sdt.find(W+k) is not None], ROW)
        for props in list(sdt)[:-1]:
            check_literal_properties(props)
    styles = {s.style_id:s for s in doc.styles}
    need(len(styles) == len(doc.styles), "refresh_signal_style_ambiguous")
    check_literal_defaults(doc.styles.element, styles)
    return_end = _directory_return_end(container, first, last, styles, archive)
    markup = toc["children"][0]["opcode"] == "PAGEREF"
    if levels is None:
        # The native gallery omits the range. Keep this exception to its
        # observed nested rows, from the first link to an end-only paragraph.
        _check_directory_gallery(container)
        need(not markup and return_end is None and first is container[0] and last is container[-1]
             and len(container) == len(toc["children"])+1 and len(last) == 1
             and _payload(last[0]) is toc["end"], ROW)
    by_p = {}
    for frame in toc["children"]:
        p = ancestor(frame["begin"], "p")
        need(p is not None and p not in by_p and ancestor(frame["end"], "p") is p, ROW)
        by_p[p] = frame
    result = []
    for p in list(container)[container.index(first):container.index(last)+1]:
        need(p.tag == W+"p", ROW)
        _check_markup(p, styles)
        children = list(p)
        if children and children[0].tag == W+"pPr":
            children.pop(0)
        if p is first:
            start = _begin(toc)
            need([_payload(r) for r in children[:len(start)]] == start, ROW)
            children = children[len(start):]
        if p is last:
            if return_end is not None:
                need(children and children[-1] is return_end, ROW)
                children.pop()  # local list only, never modify the parsed story
            need(children and _payload(children[-1]) is toc["end"], ROW)
            children.pop()
        if not children and p in (first, last):
            continue
        need(p in by_p, ROW)
        result.append(_one_link(p, children, by_p.pop(p), markup))
    need(not by_p and result, ROW)
    return result


def _para_id(p):
    raw = p.get(PARA_ID, "")
    if (re.fullmatch(r"[0-9a-fA-F]{8}", raw) and 0 < int(raw, 16) < 2**31
            and not any(k != PARA_ID and ET.QName(k).localname == "paraId" for k in p.attrib)):
        return raw.upper()
    return None


def _heading_ranges(p, anchor, runs, archive):
    """Separate a proven insertion point from full-title aliases, without editing XML."""
    starts, ends = p.findall(W+"bookmarkStart"), p.findall(W+"bookmarkEnd")
    points = [m for m in starts if m.get(W+"name") == "_GoBack"]
    if not points:
        return starts, ends, None
    # inspect_structure already requires unique names, paired IDs and one owner
    # across all stories. The point must also be strictly inside the real target.
    need(len(points) == 1 and anchor.casefold() != "_goback", TARGET)
    point = points[0]
    finish = point.getnext()
    need(set(point.attrib) == {W+"id", W+"name"} and not len(point)
         and finish is not None and finish.tag == W+"bookmarkEnd" and not len(finish)
         and dict(finish.attrib) == {W+"id":point.get(W+"id")}
         and not (point.text or "").strip() and not (finish.text or "").strip(), TARGET)
    starts.remove(point)
    ends.remove(finish)
    target = next((m for m in starts if m.get(W+"name") == anchor), None)
    need(target is not None and p.index(target) < p.index(point)
         and any(m.get(W+"id") == target.get(W+"id") and p.index(m) > p.index(finish)
                 for m in ends), TARGET)
    _unreferenced_return_range(archive)
    if p.index(finish) < p.index(runs[0]):
        position = "before_text"
    elif p.index(point) > p.index(runs[-1]):
        position = "after_text"
    else:
        position = "between_runs"
    return starts, ends, position


def _direct_page_break_before(p):
    """Return the target's saved direct flag, with None for no declaration."""
    flags = [n for n in p.iter()
             if isinstance(n.tag, str) and ET.QName(n).localname == "pageBreakBefore"]
    if not flags:
        return None
    reason = "refresh_signal_page_break_scope"
    flag = flags[0]
    need(len(flags) == 1 and flag.tag == W+"pageBreakBefore" and flag.getparent() is p[0]
         and not len(flag) and set(flag.attrib) <= {W+"val"}, reason)
    value = flag.get(W+"val", "true")
    need(value in ("1", "true", "on", "0", "false", "off"), reason)
    return value in ("1", "true", "on")


def signal_context(doc, rows, *, toc_instructions, archive=None):
    """Collect only direct, complete, visible, explicitly styled heading bookmarks."""
    need(rows and len(toc_instructions) == 1, "refresh_signal_toc_missing")
    levels = _declared_heading_range(toc_instructions[0])
    body = doc._element.body
    styles = {s.style_id:s for s in doc.styles}
    marks = {m.get(W+"name"):m for m in body.iter(W+"bookmarkStart")}
    ids = Counter(p.get(PARA_ID, "").upper() for p in body.iter(W+"p"))
    context = {}
    # Count only explicit page breaks in direct body paragraphs. Their position
    # relative to each target is a source observation, never a page number.
    cumulative = {}
    total_breaks = 0
    for item in body:
        cumulative[item] = total_breaks
        for br in item.iter(W+"br"):
            # An unknown type must not turn an explicit page break into zero.
            need(set(br.attrib) <= {W+"type", W+"clear"}
                 and br.get(W+"type", "textWrapping") in ("page","column","textWrapping")
                 and not len(br) and not (br.text or "").strip(), "refresh_signal_page_break_scope")
            if br.get(W+"type") != "page":
                continue
            run = br.getparent()
            need(item.tag == W+"p" and run.tag == W+"r" and run.getparent() is item
                 and not has_binding(item) and not any(n.tag in BLOCKED for n in item.iter())
                 and set(br.attrib) == {W+"type"}, "refresh_signal_page_break_scope")
            check_literal_paragraph(item, styles)
            total_breaks += 1
    for row in rows:
        anchor = row["anchor"]
        p = marks[anchor].getparent()
        need(p is not None and p.tag == W+"p" and p.getparent() is body, TARGET)
        _check_markup(p, styles)
        need(len(p.findall(W+"pPr")) == 1 and p[0].tag == W+"pPr"
             and len(p[0].findall(W+"pStyle")) == 1
             and len(p[0].findall(W+"outlineLvl")) <= 1, TARGET)
        style = p[0].find(W+"pStyle").get(W+"val")
        need(style in styles, TARGET)
        for definition in style_chain(style, styles):
            props = definition.element.findall(W+"pPr")
            need(definition.element.get(W+"type") == "paragraph" and len(props) <= 1
                 and (not props or len(props[0].findall(W+"outlineLvl")) <= 1), TARGET)
        level = _level(Paragraph(p, doc._body))
        need(level is not None and 0 <= level <= 8, TARGET)
        runs = [n for n in p if n.tag == W+"r"]
        need(runs and all(_payload(r).tag == W+"t" for r in runs)
             and all(n.tag in {W+"bookmarkStart", W+"bookmarkEnd", W+"r"} for n in p[1:])
             and text_of(p).strip() and text_of(p) == text_of(p).strip(), TARGET)
        # Every shared alias must span exactly the same heading, never a point
        # or a partial range. inspect_structure checks the global bookmark graph.
        starts, ends, point = _heading_ranges(p, anchor, runs, archive)
        need({n.get(W+"id") for n in starts} == {n.get(W+"id") for n in ends}
             and all(p.index(n) < p.index(runs[0]) for n in starts)
             and all(p.index(n) > p.index(runs[-1]) for n in ends)
             and all(not len(n) and not (n.text or "").strip() for n in starts+ends)
             and all(set(n.attrib) == {W+"id", W+"name"}
                     and LOCAL.fullmatch(n.get(W+"name", ""))
                     and not n.get(W+"name", "").casefold().startswith("_goback") for n in starts)
             and all(set(n.attrib) == {W+"id"} for n in ends), TARGET)
        pid = _para_id(p)
        unique = pid is not None and ids[pid] == 1
        absent = not any(ET.QName(k).localname == "paraId" for k in p.attrib)
        context[anchor] = {"paragraph_id":pid if unique else None,
                           "paragraph_id_state":"unique" if unique else "absent" if absent else "unresolved",
                           "preceding_body_page_breaks":cumulative[p],
                           "direct_page_break_before":_direct_page_break_before(p),
                           "style":style, "outline_level":level}
        if point is not None:
            context[anchor]["editor_return_point"] = point
    section_issues = []
    for index, section in enumerate(doc.sections, 1):
        issue = inspect_section_order(section._sectPr)[1]
        if issue:
            section_issues.append({"section":index, "code":issue["code"]})
    return {"targets":context, "body_page_break_count":total_breaks,
            "explicit_heading_range":levels, "section_order_issues":section_issues,
            "_bookmark_keys":sorted(_name_key(n) for n in marks)}


def _chapter_rows(doc, archive, stories, rows, context):
    """Compare literal stored STYLEREF text to unambiguous chapter-start targets."""
    from saved_docx_guard import check_literal_style
    from word_web_header_candidate import (
        dynamic_partition, effective_pflag, parse, source_heading, style_id, unique_section_elements,
    )
    scope = "saved_chapter_section_scope_unresolved"
    body = parse(archive.read("word/document.xml")).find(W+"body")
    need(not context["section_order_issues"], "saved_chapter_section_order_unresolved")
    sections = unique_section_elements(body)
    styles = {s.style_id:s for s in doc.styles}
    defaults = [s.style_id for s in doc.styles if s.type == 1
                and s.element.get(W+"default", "0").lower() in ("1","on","true")]
    need(len(defaults) == 1 and not stories["even_and_odd_headers"], scope)
    targets = context["targets"]
    chapters = [r for r in rows if targets[r["anchor"]]["outline_level"] == 0]
    by_section = {r["target_section"]:r for r in chapters}
    need(len(by_section) == len(chapters) >= 2
         and sorted(by_section) == list(range(min(by_section), len(sections)+1)), scope)
    names = {r["target"]:r["target_section"] for r in chapters}
    def title_key(value):
        return normalize("NFC", "".join(value.split()))

    title_counts = Counter(title_key(text_of(p)) for p in body.iter(W+"p"))
    need(len(names) == len(chapters) and all(title_counts[title_key(t)] == 1 for t in names),
         "saved_chapter_title_ambiguous")
    result, headings, parts = [], [], set()
    expected_sid = targets[chapters[0]["anchor"]]["style"]
    start = 0
    for i, (section, saved) in enumerate(zip(sections, stories["sections"], strict=True), 1):
        header = saved["slots"]["header"]
        slot = header["default"]
        need(saved["section"] == i and not saved["different_first_page"]
             and all(header[k]["binding"] == "absent" for k in ("even","first")), scope)
        end = body.index(section if section is body[-1] else section.getparent().getparent())
        first = body[start]
        need(start <= end, scope)
        start = end+1
        if i not in by_section:
            need(slot["binding"] == "absent", scope)
            continue
        typ = section.find(W+"type")
        need(typ is None or (dict(typ.attrib) == {W+"val":"nextPage"} and not len(typ)), scope)
        part = slot["part"]
        need(slot["binding"] == "direct" and slot["declared_section"] == i
             and slot["relationships_sha256"] is None and part not in parts
             and slot["field_count"] == 1, "saved_chapter_header_part_unresolved")
        parts.add(part)
        story, _, sid, mode, runs = dynamic_partition(archive.read(part), doc.styles)
        check_literal_xml(story)
        _check_markup(story[0], styles)
        for run in story.iter(W+"r"):
            _payload(run)
        simple = story[0].find(W+"fldSimple")
        need(simple is None or set(simple.attrib) <= {W+"instr", W+"dirty", W+"fldLock"}, scope)
        target = by_section[i]
        need(sid == expected_sid == targets[target["anchor"]]["style"] and mode == "first"
             and first.tag == W+"p" and not effective_pflag(first,"pageBreakBefore",styles,defaults[0])
             and target["anchor"] in {m.get(W+"name") for m in first.findall(W+"bookmarkStart")}
             and source_heading(first,styles,sid) == target["target"], scope)
        headings.append(first)
        cache = "".join(run.find(W+"t").text or "" for run in runs)
        need(cache and cache == cache.strip() and not any(c in cache for c in "\r\n\t"),
             "saved_chapter_cache_unresolved")
        match = names.get(cache)
        result.append({"section":i, "header_part":part, "heading_anchor":target["anchor"],
                       "style_id":sid, "matching_heading_section":match,
                       "cache_match":"same_section" if match == i else
                                     "different_section" if match is not None else "no_exact_heading"})
    # A missing style, extra selected paragraph or derived style anywhere in
    # the body makes this narrow section-to-heading comparison ambiguous.
    actual, checked = [], set()
    for p in body.iter(W+"p"):
        explicit = style_id(p)
        need(len(p.findall(W+"pPr")) <= 1 and len(p.findall(W+"pPr/"+W+"pStyle")) == int(bool(explicit)),
             "saved_chapter_style_unresolved")
        sid = explicit or defaults[0]
        if sid not in checked:
            check_literal_style(sid, "paragraph", styles)
            checked.add(sid)
        if any(s.style_id == expected_sid for s in style_chain(sid, styles)):
            actual.append(p)
    need(actual == headings, "saved_chapter_heading_set_unresolved")
    return result


def saved_chapter_headers(doc, archive, stories, rows, context):
    """A nested scope hold preserves the separate title and folio diagnostics."""
    report = {"protocol":"saved_chapter_header_caches_v1", "status":"hold", "findings":[],
              "native_live_update_verified":False, "printed_header_verified":False, "rows":[]}
    try:
        observed = _chapter_rows(doc, archive, stories, rows, context)
        report["rows"] = observed
        matches = {r["matching_heading_section"] for r in observed}
        report["common_heading_section"] = next(iter(matches)) if len(matches) == 1 else None
        report["cross_section_matches"] = [r["section"] for r in observed
                                           if r["cache_match"] == "different_section"]
        report["status"] = "diagnostic_only"
    except ValueError as error:
        code = str(error)
        report["findings"].append(code if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code)
                                  else "saved_chapter_header_scope_unresolved")
    return report


def _name_key(name):
    return sha256(name.casefold().encode("utf-8")).hexdigest()


def _key(side, row):
    detail = side["signal_context"]["targets"][row["anchor"]]
    return (row["target_section"], row["source_section"], detail["style"],
            detail["outline_level"], row["target"])


def _index(side):
    indexed = {}
    for row in side["rows"]:
        name = row["anchor"]
        pid = side["signal_context"]["targets"][name]["paragraph_id"]
        if pid:
            need(pid not in indexed, "refresh_signal_duplicate_target")
            indexed[pid] = row
    return indexed


def _detail(side, row):
    return side["signal_context"]["targets"][row["anchor"]]


def _shared(left, right):
    return set(left["signal_context"]["_bookmark_keys"]) & set(right["signal_context"]["_bookmark_keys"])


def _aliases(row, shared):
    return {name for name in row["target_bookmarks"] if _name_key(name) in shared}


def _title_key(row):
    return row["target_section"], normalize("NFC", row["target"])


def _baseline_bound(control, base, before, old, common, unique):
    if base is None or unique[_title_key(base)] != 1:
        return False
    detail = _detail(control, base)
    # A pristine authoring control may have no paragraph ID. An invalid ID,
    # an existing ID that disagrees or a moved persistent alias is contrary evidence.
    return (detail["paragraph_id_state"] != "unresolved"
            and detail["paragraph_id"] in (None, _detail(before, old)["paragraph_id"])
            and _aliases(base, common) == _aliases(old, common)
            and _key(control, base)[:-1] == _key(before, old)[:-1]
            and base["target"] == base["title"] == old["title"]
            and base["cached_folio"] == old["cached_folio"])


def compare_signals(before, after, control=None):
    """Report only corroborated one-to-one correspondences in the saved rows.

    A paragraph ID is local to a document. Matching IDs never authenticate the
    object or a host action. Even exact matches cannot override contrary names.
    """
    states = {"before":before, "after":after}
    if control is not None:
        states["control"] = control
    breaks = {k:s["signal_context"]["body_page_break_count"] for k,s in states.items()}
    report = {"protocol":"saved_toc_refresh_signals_v1", "command":None,
              "same_object_verified":False, "interactive_click_verified":False,
              "native_verified":False, "submission_ready":False, "whole_refresh_verified":False,
              "page_only_verified":False, "printed_folios_verified":False, "suggested_offset":None,
              "page_break_counts":breaks, "same_length_renames":None,
              "changed_saved_titles":None, "changed_saved_folios":None,
              "correspondence_status":"hold", "control_status":"not_supplied",
              "rows":[], "unresolved_before":[], "unresolved_after":[], "unresolved_control":[]}
    _index(before)
    after_ids = _index(after)
    shared = _shared(before, after)
    counts = {k:Counter(map(_title_key, s["rows"])) for k,s in states.items()}
    baseline = {}
    if control is not None:
        _index(control)
        baseline = {r["anchor"]:r for r in control["rows"]}
        control_shared = _shared(control, before)
        for old in before["rows"]:
            name = old["anchor"]
            if name in baseline:
                a, b = _detail(control, baseline[name])["style"], _detail(before, old)["style"]
                if a != b:
                    report.setdefault("control_style_id_conflicts", []).append(
                        {"anchor":name, "control_style":a, "before_style":b})
    matched, control_matched = set(), set()
    for old in before["rows"]:
        name = old["anchor"]
        detail = _detail(before, old)
        pid = detail["paragraph_id"]
        new = after_ids.get(pid)
        key = _title_key(old)
        if (not new or _key(before, old) != _key(after, new)
                or counts["before"][key] != 1 or counts["after"][key] != 1
                or _aliases(old, shared) != _aliases(new, shared)):
            report["unresolved_before"].append(name)
            continue
        matched.add(new["anchor"])
        item = {"paragraph_id":pid, "before_anchor":name, "after_anchor":new["anchor"],
                "target":old["target"], "target_section":old["target_section"],
                "before_title":old["title"], "after_title":new["title"],
                "before_folio":old["cached_folio"], "after_folio":new["cached_folio"],
                "title_changed":old["title"] != new["title"],
                "folio_changed":old["cached_folio"] != new["cached_folio"],
                "title_now_matches_target":new["title"] == new["target"],
                "wrong_before_now_matches":old["title"] != old["target"] and new["title"] == new["target"],
                "direct_page_break_before":{"before":detail["direct_page_break_before"],
                                            "after":_detail(after, new)["direct_page_break_before"]},
                "preceding_body_page_breaks":{"before":detail["preceding_body_page_breaks"],
                                              "after":_detail(after, new)["preceding_body_page_breaks"]},
                "control_same_length_rename":None, "physical_page":None, "printed_footer":None}
        base = baseline.get(name)
        if control is not None and _baseline_bound(control, base, before, old, control_shared, counts["control"]):
            control_matched.add(name)
            item["control_same_length_rename"] = (old["title"] != old["target"]
                                                   and len(old["title"]) == len(old["target"]))
            for flag in ("preceding_body_page_breaks", "direct_page_break_before"):
                item[flag]["control"] = _detail(control, base)[flag]
        report["rows"].append(item)
    report["unresolved_after"] = [r["anchor"] for r in after["rows"] if r["anchor"] not in matched]
    if not report["unresolved_before"] and not report["unresolved_after"]:
        report["correspondence_status"] = "diagnostic_only"
        report["changed_saved_titles"] = sum(r["title_changed"] for r in report["rows"])
        report["changed_saved_folios"] = sum(r["folio_changed"] for r in report["rows"])
    if control is not None:
        report["unresolved_control"] = [name for name in baseline if name not in control_matched]
        report["unbound_before_to_control"] = [r["anchor"] for r in before["rows"]
                                                if r["anchor"] not in control_matched]
        report["control_status"] = "hold"
        if (report["correspondence_status"] == "diagnostic_only" and not report["unresolved_control"]
                and not report["unbound_before_to_control"]):
            report["control_status"] = "diagnostic_only"
            report["same_length_renames"] = sum(r["control_same_length_rename"] for r in report["rows"])
    return report
