"""Optional measurements of an already pinned PDF and saved DOCX.

Use exact source literals only. Return locations, font identifiers and
per-annotation box measurements without copying front matter or body text.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import math
import re
from typing import NamedTuple

import fitz

from native_toc_pdf_diagnostic import (
    _envelope, _ink_issue, _region, annotation, box, inside, mid,
)
from saved_docx_guard import check_literal_paragraph, has_literal_base
from toc_refresh import W, collect_field_ranges


def _digest(text):
    return sha256(text.encode()).hexdigest()


def _literal(node):
    return "".join(t.text or "" for t in node.iter(W + "t"))


def _metrics(rects, area):
    """One entry per non-space character, in the PDF's point coordinate system."""
    margins = [min(x0 - area[0], y0 - area[1], area[2] - x1, area[3] - y1)
               for x0, y0, x1, y1 in rects]
    centers = [i for i, rect in enumerate(rects, 1) if inside(mid(rect), area)]
    return {
        "center_indices": centers,
        "full_box_indices": [i for i, margin in enumerate(margins, 1) if margin >= 0],
        "center_only_indices": [i for i in centers if margins[i - 1] < 0],
        "min_clearances_pt": margins,
    }


class _Line(NamedTuple):
    page: int
    rect: list
    chars: list
    spans: list
    band: str
    horizontal: bool


def _fonts(spans):
    # Use the PDF's declared typeface name, with a standard subset prefix
    # removed. A hash is an identifier, never an installed-font assertion.
    found = Counter()
    for s in spans:
        name, size = s.get("font"), s.get("size")
        if not name or not isinstance(size, (float, int)) or not math.isfinite(size) or size <= 0:
            continue
        found[_digest(re.sub(r"^[A-Z]{6}\+", "", name)), size] += 1
    return [{"face_sha256": f, "size_pt": pt, "characters": n} for (f, pt), n in found.items()]


def _index(pdf, bounds):
    texts, areas = defaultdict(list), defaultdict(list)
    for page in pdf:
        for block in page.get_text("rawdict", flags=0)["blocks"]:
            for line in block.get("lines", []):
                pairs = [(c, span) for span in line["spans"] for c in span["chars"]]
                text = "".join(c["c"] for c, _ in pairs)
                if not text.strip():
                    continue
                rect = box(line["bbox"])
                item = _Line(page.number + 1, rect, [c for c, _ in pairs], [s for _, s in pairs],
                             _region(rect, *bounds), tuple(line["dir"]) == (1, 0)
                             and not line["wmode"] and page.rect.contains(fitz.Rect(rect)))
                texts[text].append(item)
                areas[item.page, tuple(rect)].append(item)
    return texts, areas


def _unknown(issue):
    return {"page": None, "rect_pt": None, "fonts": [], "issue": issue}


def _locate(pdf, lines, text, *, body=False):
    # Do not choose a repeated string by its anticipated page or position.
    choices = [line for line in lines.get(text, ()) if not body or line.band == "body"]
    if len(choices) != 1 or not has_literal_base(text):
        return _unknown("literal_missing_or_repeated"), None
    line = choices[0]
    if not line.horizontal or any(len(c["c"]) != 1 for c in line.chars):
        return _unknown("line_shape_unresolved"), None
    issue = _ink_issue(pdf[line.page - 1], line.chars)
    if issue:
        return _unknown(issue), None
    return {"page": line.page, "rect_pt": line.rect, "fonts": _fonts(line.spans), "issue": None}, line


def _directory(inventory, areas):
    """Keep each original annotation separate, including non-local destinations."""
    results = []
    for page in inventory["pages"]:
        for entry in page["entry_lines"]:
            number = page["physical_page"]
            record = {"page": number, "source_rows": entry["source_rows"],
                      "issue": entry["ink_issue"], "hits": []}
            results.append(record)
            candidates = areas.get((number, tuple(entry["rect_pt"])), ())
            if record["issue"] or len(candidates) != 1:
                record["issue"] = record["issue"] or "directory_line_unresolved"
                continue
            line = candidates[0]
            # Match the centers actually established by the existing inventory.
            glyphs = defaultdict(list)
            for c, s in zip(line.chars, line.spans):
                if not c["c"].isspace():
                    rect = box(c["bbox"])
                    glyphs[tuple(mid(rect))].append((rect, s))
            groups = {}
            for key in ("title", "folio"):
                pairs = [glyphs[tuple(point)] for point in entry[key + "_centers_pt"]]
                if not pairs or any(len(group) != 1 for group in pairs):
                    record["issue"] = "directory_character_ambiguous"
                    break
                groups[key] = [group[0][0] for group in pairs]
                record[key + "_fonts"] = _fonts(group[0][1] for group in pairs)
            if not record["issue"]:
                for hit in entry["hits"]:
                    record["hits"].append({
                        **{key: hit[key] for key in ("kind", "rect_pt", "target_page", "target_point_pt")},
                        **{key: _metrics(rects, hit["rect_pt"]) for key, rects in groups.items()}})
    return results


def _relation(link, target):
    if link["kind"] != "goto":
        return "nonlocal_or_unresolved"
    if target["page"] is None:
        return "target_unresolved"
    if link["target_page"] != target["page"]:
        return "other_page"
    if inside(link["target_point_pt"], target["rect_pt"]):
        return "inside_target_box"
    return "elsewhere_on_target_page"


def _body_links(doc, pdf, texts, refs):
    """The v2 inventory already proved ranges. Rebind them to these exact XML nodes."""
    body = doc._element.body
    paths = {n.getroottree().getpath(n): n for n in body.iter(W + "p", W + "hyperlink",
                                                             W + "fldChar", W + "fldSimple")}
    occurrences = Counter(_literal(p) for p in body.iter(W + "p"))
    results = []
    for ref in refs:
        record = {"opcode": ref["opcode"], "field_kind": ref["field_kind"],
                  "hyperlink_switch": ref["hyperlink_switch"], "target_status": ref["target_status"],
                  "source": _unknown("source_scope_unresolved"), "target": _unknown("target_unresolved"),
                  "hits": []}
        results.append(record)
        target = paths.get(ref["target_paragraph_xpath"])
        if target is not None and ref["target_covers_paragraph_text"]:
            literal = _literal(target)
            if occurrences[literal] == 1 and _digest(literal) == ref["target_text_sha256"]:
                record["target"], _ = _locate(pdf, texts, literal, body=True)
        node = paths.get(ref["source_field_xpath"])
        if node is None:
            continue
        p = next(node.iterancestors(W + "p"), None)
        if p is None or next(p.iter(W+"br", W+"tab", W+"sym", W+"object", W+"drawing",
                                    W+"pict", W+"txbxContent"), None) is not None:
            continue
        text = _literal(p)
        if occurrences[text] != 1:
            continue
        start = 0
        for n in p.iter():
            if n is node:
                break
            if n.tag == W + "t":
                start += len(n.text or "")
        stop = start + ref["cache_characters"]
        if _digest(text[start:stop]) != ref["cache_sha256"]:
            continue
        record["source"], line = _locate(pdf, texts, text, body=True)
        if line is None:
            continue
        selected = [i for i in range(start, stop) if not line.chars[i]["c"].isspace()]
        rects = [box(line.chars[i]["bbox"]) for i in selected]
        if not rects or not all(mid(a)[0] < mid(b)[0] for a, b in zip(rects, rects[1:])):
            record["source"] = _unknown("cache_order_unresolved")
            continue
        record["cache_fonts"] = _fonts(line.spans[i] for i in selected)
        area = fitz.Rect(_envelope([line.chars[i] for i in selected]))
        for value in pdf[line.page - 1].get_links():
            hit = annotation(value, len(pdf))
            if area.intersects(fitz.Rect(hit["rect_pt"])):
                record["hits"].append({**hit, "cache": _metrics(rects, hit["rect_pt"]),
                                       "destination_relation": _relation(hit, record["target"])})
    return results


def _observed(items):
    """Missing members cannot turn a partial sample into a one-page finding."""
    pages = sorted({item["page"] for item in items if item["page"] is not None})
    complete = bool(items) and all(item["page"] is not None for item in items)
    return {"pages": pages, "complete": complete,
            "spans_pages": True if len(pages) > 1 else False if complete else None}


def _plain(p, styles):
    """Resolve only plain text and an optional explicit end break."""
    try:
        check_literal_paragraph(p, styles)
    except ValueError:
        return False
    if any(n.tag not in {W+"pPr", W+"r", W+"bookmarkStart", W+"bookmarkEnd"} for n in p):
        return False
    tokens = [child for r in p.findall(W+"r") for child in r if child.tag != W+"rPr"]
    for t in tokens:
        if t.tag == W+"t" and not len(t):
            continue
        if t.tag == W+"lastRenderedPageBreak" and not len(t) and not t.attrib and t.text is None:
            continue
        if t is tokens[-1] and t.tag == W+"br" and t.get(W+"type") == "page" and not len(t):
            continue
        return False
    return True


def _prefix(doc, pdf, texts):
    """Describe explicit pre-TOC groups. Do not impose a one-page policy."""
    roots, errors = collect_field_ranges(doc)
    fields = [item for item in roots if item["opcode"] == "TOC"]
    if errors or len(fields) != 1:
        return {"issue": "prefix_scope_unresolved", "groups": [], "tables": []}
    body = doc._element.body
    first = fields[0]["begin"]
    while first is not None and first.getparent() is not body:
        first = first.getparent()
    if first is None or first.tag not in {W+"sdt", W+"p"}:
        return {"issue": "prefix_scope_unresolved", "groups": [], "tables": []}
    styles = {s.style_id: s for s in doc.styles}
    occurrences = Counter(_literal(p) for p in body.iter(W+"p"))
    groups, tables, current = [], [], []
    blank = 0

    def locate(p):
        text = _literal(p)
        if not _plain(p, styles):
            return _unknown("prefix_scope_unresolved")
        if not text.strip():
            return None
        if occurrences[text] != 1:
            return _unknown("duplicate_source_literal")
        return _locate(pdf, texts, text)[0]

    def boundary():
        nonlocal blank
        if current:
            groups.append({**_observed(current), "items": list(current)})
            current.clear()
        blank = 0

    for index, elem in enumerate(body, 1):
        if elem is first:
            break
        if elem.tag == W+"p":
            before = elem.find(W+"pPr/"+W+"pageBreakBefore")
            if before is not None and before.get(W+"val", "1").lower() in {"1", "true", "on"}:
                boundary()
            item = locate(elem)
            if item is None:
                blank += 1
            else:
                current.append({**item, "body_child": index, "blank_paragraphs_before": blank})
                blank = 0
            if (elem.find(W+"pPr/"+W+"sectPr") is not None or
                    any(b.get(W+"type") == "page" for b in elem.iter(W+"br"))):
                boundary()
            continue
        if elem.tag != W+"tbl":
            current.append({**_unknown("prefix_container_unresolved"), "body_child": index})
            boundary()
            continue
        # A table is evaluated independently of the surrounding paragraphs.
        boundary()
        rows, all_items = [], []
        if any(child.tag not in {W+"tblGrid", W+"tblPr", W+"tr"} for child in elem):
            all_items.append(_unknown("table_structure_unresolved"))
        for i, row in enumerate(elem.findall(W+"tr"), 1):
            items = []
            if any(child.tag not in {W+"trPr", W+"tblPrEx", W+"tc"} for child in row):
                items.append(_unknown("row_structure_unresolved"))
            for j, cell in enumerate(row.findall(W+"tc"), 1):
                if any(child.tag not in {W+"tcPr", W+"p"} for child in cell):
                    items.append({**_unknown("cell_structure_unresolved"), "cell": j})
                for k, p in enumerate(cell.findall(W+"p"), 1):
                    item = locate(p)
                    if item is not None:
                        items.append({**item, "cell": j, "paragraph": k})
            if not items:
                items.append(_unknown("no_literal_in_row"))
            rows.append({**_observed(items), "row": i, "items": items,
                         "cached_breaks": sum(1 for _ in row.iter(W+"lastRenderedPageBreak"))})
            all_items.extend(items)
        tables.append({"body_child": index, **_observed(all_items), "rows": rows})
    boundary()
    return {"groups": groups, "tables": tables, "issue": None}


def observe_layout(doc, pdf, inventory, refs):
    """Keep measurements separate from ink outlines, clicks and native verification."""
    texts, areas = _index(pdf, inventory["body_y_pt"])
    return {
        "protocol": "rendered_layout_risks_v1",
        "coordinate_unit": "pt", "box_source": "pdf_text_extraction",
        "prefix": _prefix(doc, pdf, texts), "directory": _directory(inventory, areas),
        "body": _body_links(doc, pdf, texts, refs),
        "glyph_outlines_verified": False, "same_revision_verified": False,
        "native_verified": False, "submission_ready": False, "whole_refresh_verified": False,
        "printed_folios_verified": False, "interactive_click_verified": False,
    }
