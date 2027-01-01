"""Opt-in observations of PDF text and link geometry for an exact saved TOC.

The caller's origin label and hashes do not establish provenance, a native
click, a successful field refresh, or release readiness. This is separate
from the strict gate. All coordinates are PDF points from the top left.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import math
from pathlib import Path
import re
from unicodedata import normalize

import fitz

from native_toc_folio_gate import (
    Unresolved, _trace_chars, folio, need, page_geometry_matches, section_contracts,
    visible_ink_region, visible_ink_word, require_print_frames,
)


def literal(text):
    return normalize("NFC", text.strip())


def mid(rect):
    return [(rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2]


def inside(point, rect):
    return rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]


def box(values):
    x, y, right, bottom = values
    need(all(math.isfinite(v) for v in values) and x < right and y < bottom, "after_pdf_unresolved")
    return list(values)


def row_key(text, titles):
    """Match literal titles plus a visible separator. Never choose by cached folio."""
    match = re.search(r"([0-9]+|[IVXLCDM]+|[ivxlcdm]+)$", text)
    if not match or not folio(match[1]):
        return None
    prefix = text[:match.start()]
    bare = prefix.rstrip()
    names = {bare} if bare != prefix else set()
    leader = bare.rstrip(".．·…")
    if len(bare) - len(leader) > 1 or bare.endswith("…"):
        names.add(leader.rstrip())
    hits = names & titles
    return (next(iter(hits)), match[1]) if len(hits) == 1 else None


def annotation(link, count):
    """Retain only numeric in-document destinations. Never follow or return a URI."""
    rect = box(link["from"])
    if link["kind"] != fitz.LINK_GOTO:
        return {"kind": "other", "rect_pt": rect, "target_page": None, "target_point_pt": None}
    page = link.get("page")
    point = link.get("to")
    if type(page) is not int or not 0 <= page < count or not isinstance(point, fitz.Point):
        return {"kind": "unresolved_goto", "rect_pt": rect, "target_page": None, "target_point_pt": None}
    need(all(math.isfinite(x) for x in point), "after_pdf_unresolved")
    return {"kind": "goto", "rect_pt": rect, "target_page": page + 1, "target_point_pt": list(point)}


def label_trace(page, rect, label):
    """Summarize overlap without returning arbitrary PDF text or overriding the ink check."""
    bound = sorted(((x, ch) for span in page.get_texttrace() for _, ch, bounds, x in _trace_chars(span)
                    if inside(mid(bounds), rect)), key=lambda point: point[0])
    text = "".join(ch for _, ch in bound)
    prefix = text[:-len(label)] if text.endswith(label) else ""
    return {"nonblank_characters": len(text), "equals_label": text == label,
            "extra_leader_prefix": bool(prefix) and set(prefix) <= set(".．·…")}


def inside_body(page, section, rect):
    return (rect[1] >= section["top_margin_pt"]
            and rect[3] <= page.rect.height - section["bottom_margin_pt"])


def inspect_label(page, line, chars, label, links, words):
    while chars and chars[-1]["c"].isspace():
        chars.pop()
    first = next(c for c in chars if not c["c"].isspace())
    glyphs = chars[-len(label):]
    need([c["c"] for c in glyphs] == list(label), "after_pdf_unresolved")
    rects = [box(c["bbox"]) for c in glyphs]
    centers = [mid(r) for r in rects]
    need(all(a[0] < b[0] for a, b in zip(centers, centers[1:])), "after_pdf_unresolved")
    rect = [min(c[0] for c in rects), min(c[1] for c in rects),
            max(c[2] for c in rects), max(c[3] for c in rects)]
    word_hits = [w for w in words if any(inside(c, w) for c in centers)]
    word = word_hits[0] if len(word_hits) == 1 and all(inside(c, word_hits[0]) for c in centers) else None
    row_rect = box(line["bbox"])
    hits = []
    for link in links:
        area = link["rect_pt"]
        if not fitz.Rect(row_rect).intersects(fitz.Rect(area)):
            continue
        hits.append({
            **link, "glyph_indices": [i for i, c in enumerate(centers, 1) if inside(c, area)],
            "intersects_label": fitz.Rect(rect).intersects(fitz.Rect(area)),
            "hits_first_title_glyph": inside(mid(box(first["bbox"])), area),
            "hits_label_center": inside(mid(rect), area),
            "hits_word_center": None if word is None else inside(mid(word), area),
        })
    return {"page": page.number + 1, "rect_pt": row_rect, "label": label, "label_rect_pt": rect,
            "glyph_centers_pt": centers, "label_center_pt": mid(rect), "annotations": hits,
            "label_is_one_word": None if word is None else word[4] == label}


def index_pdf(pdf, sections, source_rows, titles):
    """Index only the source strings needed for the comparison, one PDF page at a time."""
    names = {literal(r["title"]) for r in source_rows}
    targets = {literal(r["target"]) for r in source_rows}
    directories = {literal(t["text"]) for t in titles}
    title_stats = defaultdict(Counter)
    pages, rows, headings = [], defaultdict(list), defaultdict(list)
    for page in pdf:
        need(page.rotation == 0 and page.rect == page.mediabox == page.cropbox
             and not page.rect.is_empty, "after_pdf_unresolved")
        links = [annotation(q, len(pdf)) for q in page.get_links()]
        pages.append({"physical_page": page.number + 1, "size_pt": box(page.rect)[2:],
                      "matching_sections": [i for i, s in enumerate(sections, 1) if page_geometry_matches(page, s)],
                      "internal_goto_count": sum(a["kind"] == "goto" for a in links),
                      "other_link_count": sum(a["kind"] == "other" for a in links),
                      "unresolved_goto_count": sum(a["kind"] == "unresolved_goto" for a in links)})
        words = None
        for block in page.get_text("rawdict", flags=0)["blocks"]:
            lines = []
            for line in block.get("lines", []):
                chars = [c for span in line["spans"] for c in span["chars"]]
                text = literal("".join(c["c"] for c in chars))
                if text:
                    lines.append((line, chars, text))
            for line, chars, text in lines:
                key = row_key(text, names)
                if text not in directories and text not in targets and not key:
                    continue
                need(tuple(line["dir"]) == (1, 0) and not line["wmode"], "after_pdf_unresolved")
                if text in directories:
                    title_stats[text]["exact_lines"] += 1
                    title_stats[text]["isolated_blocks" if len(lines) == 1 else "shared_block_lines"] += 1
                if key:
                    if words is None:
                        words = page.get_text("words")
                    name, token = key
                    rows[name].append(inspect_label(page, line, chars, token, links, words))
                elif text in targets:
                    headings[text].append({"page": page.number + 1, "rect_pt": box(line["bbox"])})
    directory_titles = [{"source_index": i, **{k: title_stats[literal(t["text"])][k] for k in
                          ("exact_lines", "isolated_blocks", "shared_block_lines")}}
                        for i, t in enumerate(titles, 1)]
    return pages, rows, headings, directory_titles


def heading_and_footer(pdf, section, candidates, usable, issues):
    hits = []
    if section:
        for item in candidates:
            page = pdf[item["page"] - 1]
            rect = item["rect_pt"]
            if page_geometry_matches(page, section) and inside_body(page, section, rect):
                hits.append(item)
    if len(hits) != 1 or not usable:
        issues.append("heading_candidate_unresolved")
        return len(hits), None, None
    heading = hits[0]
    page = pdf[heading["page"] - 1]
    try:
        visible_ink_region(page, heading["rect_pt"])
    except Unresolved:
        issues.append("heading_ink_unresolved")
        return 1, None, None
    # Never select a footer from the matching label or from a page offset.
    boundary = page.rect.height - section["bottom_margin_pt"]
    words = [w for w in page.get_text("words") if w[3] > boundary]
    token = None
    if len(words) == 1 and words[0][1] >= boundary and folio(words[0][4]):
        try:
            visible_ink_region(page, (0, boundary, page.rect.width, page.rect.height))
            token = words[0][4]
        except Unresolved:
            issues.append("footer_ink_unresolved")
    if token is None:
        issues.append("footer_candidate_unresolved")
    return 1, heading, token


def link_issues(row, heading, issues, geometry_notices):
    destinations = set()
    n = len(row["label"])
    for hit in row["annotations"]:
        goto = hit["kind"] == "goto"
        inside_heading = None
        if goto and heading:
            inside_heading = (hit["target_page"] == heading["page"]
                              and inside(hit["target_point_pt"], heading["rect_pt"]))
        hit["points_inside_heading"] = inside_heading
        if not hit["intersects_label"]:
            continue
        if not goto:
            issues.append("label_non_goto_overlap")
            continue
        destinations.add((hit["target_page"], *hit["target_point_pt"]))
        if inside_heading is False:
            issues.append("label_destination_outside_heading")
        if len(hit["glyph_indices"]) < n:
            issues.append("partial_label_glyph_coverage")
        if hit["hits_label_center"] is False:
            issues.append("label_center_outside_link")
        if hit["hits_word_center"] is False:
            # PDF tokenization may combine the actual folio with a long
            # leader and even part of the title. Its midpoint is not the
            # folio midpoint; preserve the geometry as an observation, not
            # a failed hit on the folio. Every actual glyph and competing
            # annotation is still checked above.
            if row["label_is_one_word"] is False:
                geometry_notices.append("merged_word_midpoint_not_label_midpoint")
            else:
                issues.append("label_word_midpoint_outside_link")
    if not destinations:
        issues.append("no_label_goto")
    if len(destinations) > 1:
        issues.append("label_link_destinations_conflict")


def observations(pdf, doc, source_rows, titles):
    section_issue = None
    try:
        sections = section_contracts(doc)
    except Unresolved as exc:
        sections, section_issue = [], str(exc)
    pages, extracted, headings, title_stats = index_pdf(pdf, sections, source_rows, titles)
    names = Counter(literal(r["title"]) for r in source_rows)
    targets = Counter(literal(r["target"]) for r in source_rows)
    results = []
    for saved in source_rows:
        name, target = literal(saved["title"]), literal(saved["target"])
        issues, geometry_notices = [], []
        if name != target:
            issues.append("saved_title_target_mismatch")
        if names[name] != 1 or targets[target] != 1:
            issues.append("saved_title_or_target_not_unique")
        hits = extracted[name]
        row, label = None, None
        if len(hits) == 1 and names[name] == 1:
            row = hits[0]
            page = pdf[row["page"] - 1]
            compatible = saved["source_section"] in pages[page.number]["matching_sections"]
            row["geometry_matches_source_section"] = compatible
            row["inside_declared_body"] = None
            if not compatible:
                issues.append("source_page_size_mismatch" if sections else "source_section_geometry_unresolved")
            else:
                section = sections[saved["source_section"] - 1]
                row["inside_declared_body"] = inside_body(page, section, row["rect_pt"])
                if not row["inside_declared_body"]:
                    issues.append("row_outside_declared_body")
            row["label_ink_issue"] = None
            try:
                row["label_trace"] = label_trace(page, row["label_rect_pt"], row["label"])
                if row["label_trace"]["extra_leader_prefix"]:
                    issues.append("label_trace_includes_leader")
                visible_ink_word(page, row["label_rect_pt"], row["label"])
                label = row["label"]
            except Unresolved as exc:
                row["label_ink_issue"] = str(exc)
                issues.append("label_ink_unresolved")
        else:
            issues.append("row_candidate_unresolved")
        # Even a unique body heading cannot attribute a missing, ambiguous or
        # out-of-body source row to a given footer. Never fill from a cache.
        count, heading, footer = heading_and_footer(
            pdf, sections[saved["target_section"] - 1] if sections else None,
            headings[target], not issues, issues)
        if row:
            link_issues(row, heading, issues, geometry_notices)
        cache = saved["cached_folio"]
        if label and label != cache:
            issues.append("pdf_label_cache_mismatch")
        if label and footer and label != footer:
            issues.append("pdf_label_footer_mismatch")
        if footer and cache != footer:
            issues.append("cache_footer_mismatch")
        results.append({
            "anchor": saved["anchor"], "candidate_count": len(hits), "row": row,
            "heading_candidate_count": count, "heading": heading, "footer_candidate": footer,
            "pdf_label_matches_cache": label == cache if label else None,
            "pdf_label_matches_footer": label == footer if label and footer else None,
            "cache_matches_footer": cache == footer if footer else None,
            "issues": list(dict.fromkeys(issues)),
            "geometry_notices": list(dict.fromkeys(geometry_notices)),
        })
    return {"page_count": len(pages), "pages": pages, "section_issue": section_issue,
            "directory_titles": title_stats, "rows": results}


def _region(rect, top, bottom):
    if rect[3] <= top:
        return "above"
    if rect[1] >= bottom:
        return "below"
    if rect[1] >= top and rect[3] <= bottom:
        return "body"
    return "straddles"


def _envelope(chars):
    rects = [box(c["bbox"]) for c in chars]
    need(rects, "pdf_inventory_text_unresolved")
    return [min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects)]


def _ink_issue(page, chars):
    try:
        expected = "".join(c["c"] for c in chars if not c["c"].isspace())
        need(expected, "pdf_inventory_text_unresolved")
        visible_ink_word(page, _envelope(chars), expected)
    except Unresolved as exc:
        return str(exc)
    return None


def _lower_band(page, bottom, lines):
    """Observe at most one isolated token in the operator's lower band."""
    result = {"candidate": None, "rect_pt": None, "issue": None}
    lower = [(line, chars, value) for line, chars, value in lines if line["bbox"][3] > bottom]
    words = [w for w in page.get_text("words") if w[3] > bottom]
    if any(line["bbox"][1] < bottom for line, _, _ in lower) or any(w[1] < bottom for w in words):
        result["issue"] = "boundary_overlap"
    elif not lower and not words:
        result["issue"] = "no_lower_text"
    elif len(lower) != 1 or len(words) != 1:
        result["issue"] = "lower_text_not_isolated"
    else:
        line, chars, value = lower[0]
        if (not folio(value) or words[0][4] != value or tuple(line["dir"]) != (1, 0)
                or line["wmode"] or not page.rect.contains(fitz.Rect(line["bbox"]))):
            result["issue"] = "lower_text_unresolved"
        else:
            result["rect_pt"] = box(line["bbox"])
            result["issue"] = _ink_issue(page, chars)
            if not result["issue"]:
                result["candidate"] = value
    return result


def _entry_geometry(page, record, chars, name, token, links):
    """Use literal source prefixes and PDF glyphs. Preserve every overlapping link."""
    value = "".join(c["c"] for c in chars)
    prefix = len(value) - len(value.lstrip())
    raw = value.strip()
    record.update(folio=token, hits=[], title_centers_pt=[], folio_centers_pt=[])
    if not raw.startswith(name) or not raw.endswith(token):
        record["ink_issue"] = "pdf_inventory_glyph_mapping_unresolved"
        return
    first = [c for c in chars[prefix:prefix + len(name)] if not c["c"].isspace()]
    last = chars[prefix + len(raw) - len(token):prefix + len(raw)]
    record["ink_issue"] = _ink_issue(page, first) or _ink_issue(page, last)
    for key, glyphs in (("title", first), ("folio", last)):
        centers = [mid(box(c["bbox"])) for c in glyphs]
        if not centers or not all(a[0] < b[0] for a, b in zip(centers, centers[1:])):
            record["ink_issue"] = "pdf_inventory_glyph_order_unresolved"
            return
        record[key + "_centers_pt"] = centers
        record[key + "_center_pt"] = mid(_envelope(glyphs))
    for link in links:
        area = link["rect_pt"]
        if not fitz.Rect(record["rect_pt"]).intersects(fitz.Rect(area)):
            continue
        hit = dict(link)
        for key in ("title", "folio"):
            hit[key + "_center"] = inside(record[key + "_center_pt"], area)
            hit[key + "_indices"] = [i for i, point in enumerate(record[key + "_centers_pt"], 1)
                                     if inside(point, area)]
        record["hits"].append(hit)


def page_inventory(pdf, source_rows, bounds):
    """Separately index PDF line locations and lower text, never assign a heading to a folio.

    The supplied coordinates describe one particular rendering. They may not
    replace DOCX section geometry or resolve a strict comparison finding.
    """
    need(type(bounds) in (list, tuple) and len(bounds) == 2
         and all(type(v) in (int, float) and 0 < v and (type(v) is int or math.isfinite(v)) for v in bounds)
         and bounds[0] < bounds[1], "pdf_inventory_bounds_unresolved")
    need(source_rows, "pdf_inventory_requires_saved_toc")
    top, bottom = bounds
    targets, titles = defaultdict(list), defaultdict(list)
    for n, row in enumerate(source_rows, 1):
        targets[literal(row["target"])].append(n)
        titles[literal(row["title"])].append(n)
    names = set(titles)
    pages = []
    for page in pdf:
        need(bottom < page.rect.height, "pdf_inventory_bounds_unresolved")
        links = [annotation(q, len(pdf)) for q in page.get_links()]
        targets_on_page, entries, lines = [], [], []
        for block in page.get_text("rawdict", flags=0)["blocks"]:
            for line in block.get("lines", []):
                chars = [c for span in line["spans"] for c in span["chars"]]
                text = literal("".join(c["c"] for c in chars))
                if not text:
                    continue
                lines.append((line, chars, text))
                key = row_key(text, names)
                if text not in targets and not key:
                    continue
                rect = box(line["bbox"])
                need(tuple(line["dir"]) == (1, 0) and not line["wmode"]
                     and page.rect.contains(fitz.Rect(rect)), "pdf_inventory_line_unresolved")
                base = {"band": _region(rect, top, bottom), "rect_pt": rect}
                if text in targets:
                    targets_on_page.append({**base, "source_rows": targets[text],
                                            "ink_issue": _ink_issue(page, chars)})
                if key:
                    name, token = key
                    entry = {**base, "source_rows": titles[name]}
                    _entry_geometry(page, entry, chars, name, token, links)
                    entries.append(entry)
        pages.append({"physical_page": page.number + 1, "size_pt": box(page.rect)[2:],
                      "target_lines": targets_on_page, "entry_lines": entries,
                      "lower_band": _lower_band(page, bottom, lines)})
    return {"protocol": "pdf_page_inventory_v1", "bounds_origin": "operator_supplied",
            "body_y_pt": [top, bottom], "pages": pages, "assigns_rows_to_pages": False,
            "same_revision_verified": False, "native_verified": False, "submission_ready": False,
            "whole_refresh_verified": False, "printed_folios_verified": False,
            "interactive_click_verified": False}


def inspect_pdf(doc, rows, titles, docx, docx_sha, *, after_pdf, after_pdf_sha, pdf_origin,
                post_pdf_docx, pdf_body_y_pt=None, layout_references=None):
    """Accept paired bytes only. Report an optional identical second download as a hash, not a receipt."""
    need(pdf_origin in (None, "unspecified", "print", "export"), "after_pdf_origin_unresolved")
    if pdf_body_y_pt is not None:
        need(pdf_origin in ("print", "export") and post_pdf_docx is not None,
             "pdf_inventory_requires_origin_and_copy")
    try:
        path = Path(after_pdf)
        need(path.is_file() and not path.is_symlink(), "after_pdf_unresolved")
        raw = path.read_bytes()
        need(sha256(raw).hexdigest() == after_pdf_sha, "after_pdf_sha256_mismatch")
        copy_sha = None
        if post_pdf_docx is not None:
            copy = Path(post_pdf_docx)
            need(copy.is_file() and not copy.is_symlink() and not copy.samefile(docx), "post_pdf_copy_unresolved")
            copy_sha = sha256(copy.read_bytes()).hexdigest()
            need(copy_sha == docx_sha, "post_pdf_copy_sha256_mismatch")
        need(raw.startswith(b"%PDF-"), "after_pdf_unresolved")
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            need(pdf.is_pdf and not pdf.needs_pass and not pdf.is_repaired and len(pdf), "after_pdf_unresolved")
            # An independent page inventory may retain an actual paper-size
            # mismatch. Its own coordinate system must still be observable.
            require_print_frames(pdf, raw, code="after_pdf_unresolved")
            result = observations(pdf, doc, rows, titles)
            if pdf_body_y_pt is not None:
                result["page_inventory"] = page_inventory(pdf, rows, pdf_body_y_pt)
                if layout_references is not None:
                    from rendered_layout_risks import observe_layout
                    result["layout_risks"] = observe_layout(doc, pdf, result["page_inventory"], layout_references)
            need(not pdf.is_repaired, "after_pdf_unresolved")
    except Unresolved:
        raise
    except (OSError, RuntimeError, ValueError, TypeError, ArithmeticError, KeyError, IndexError, AttributeError):
        # Rendering exceptions can include paths or document text.
        raise Unresolved("after_pdf_unresolved") from None
    return {"protocol": "saved_toc_pdf_observations_v1", "origin": pdf_origin or "unspecified",
            "docx_sha256": docx_sha, "pdf_sha256": after_pdf_sha, "pdf_bytes": len(raw),
            "post_pdf_copy_sha256": copy_sha, "same_revision_verified": False,
            "native_verified": False, "submission_ready": False, "whole_refresh_verified": False,
            "printed_folios_verified": False, "interactive_click_verified": False, **result}
