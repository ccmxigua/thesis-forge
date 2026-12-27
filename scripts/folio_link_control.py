"""Compare saved automatic TOC and ordinary bookmark rows on two anonymous controls.

All geometry comes from PDF glyphs, in points from the top-left corner.
This never drives an editor, follows links or creates native acceptance evidence.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
import fitz
from lxml import etree

from mapped_text_source import has_binding
from native_toc_cache_diagnostic import observe
from native_toc_refresh_audit import fields
from native_toc_folio_gate import (
    BLOCKED, HYPERLINK, PAGEREF, Unresolved, W, folio, need, section_map, text_of,
)
from native_toc_pdf_diagnostic import box, mid, page_inventory


ROW = "ordinary_row_unresolved"
DEST = "control_bookmark_unresolved"
MISMATCH = "saved_controls_differ"
PDF = "control_pdf_unresolved"
SHAPE = "control_pdf_row_unresolved"
PROPERTIES = ("font", "size", "flags", "color", "alpha")
TEXT = W + "t"
RUN = W + "r"
HIDDEN = {W + k for k in ("vanish", "webHidden", "specVanish")}
MARKUP = BLOCKED | HIDDEN | {W + k for k in (
    "drawing", "pict", "object", "altChunk", "fldSimple", "sym", "br", "delInstrText",
)}


def run_parts(run):
    need(run.tag == RUN, ROW)
    for child in run:
        if child.tag != W + "rPr":
            need(len(child) == 0, ROW)
            yield child


def field(segment, numeric):
    """One isolated, complete result. No external address, nested field or trailing text."""
    if numeric and len(segment) == 1 and segment[0].tag == W + "hyperlink":
        link = segment[0]
        need(set(link.attrib) == {W + "anchor"}, ROW)
        characters = [c for run in link for c in run_parts(run)]
        need(characters and all(c.tag == TEXT for c in characters), ROW)
        return link.get(W + "anchor"), "".join(c.text or "" for c in characters), "w:hyperlink", False
    markers = [(i, n.get(W + "fldCharType")) for i, n in enumerate(segment) if n.tag == W + "fldChar"]
    need([v for _, v in markers] == ["begin", "separate", "end"]
         and markers[0][0] == 0 and markers[2][0] == len(segment) - 1, ROW)
    sep = markers[1][0]
    code, cache = segment[1:sep], segment[sep + 1:-1]
    need(code and cache and all(c.tag == W + "instrText" for c in code)
         and all(c.tag == TEXT for c in cache), ROW)
    instruction = "".join(c.text or "" for c in code).strip()
    for pattern in ((HYPERLINK, PAGEREF) if numeric else (HYPERLINK,)):
        match = pattern.fullmatch(instruction)
        if match:
            return (match[1] or match[2], "".join(c.text or "" for c in cache),
                    "PAGEREF" if pattern is PAGEREF else "HYPERLINK", match[1] is not None)
    raise Unresolved(ROW)


def bookmark_targets(doc):
    """Only a unique, direct, full-title bookmark can anchor either observation."""
    body = doc._element.body
    names, ends, ids = defaultdict(list), defaultdict(list), Counter()
    for start in body.iter(W + "bookmarkStart"):
        names[start.get(W + "name", "").casefold()].append(start)
        ids[start.get(W + "id")] += 1
    for end in body.iter(W + "bookmarkEnd"):
        ends[end.get(W + "id")].append(end)
    sections = section_map(doc)

    def resolve(name, title):
        need(name and name.casefold() != "_goback" and name.strip() == name
             and len(names[name.casefold()]) == 1, DEST)
        start, = names[name.casefold()]
        identity = start.get(W + "id")
        need(start.get(W + "name") == name and identity and ids[identity] == len(ends[identity]) == 1, DEST)
        end, = ends[identity]
        p = start.getparent()
        need(p.tag == W + "p" and p.getparent() is body and end.getparent() is p, DEST)
        need(not has_binding(p) and not any(c.tag in MARKUP or c.tag in
             (W + "tab", W + "fldChar", W + "instrText", W + "numPr") for c in p.iter()), DEST)
        inside = "".join(text_of(n) for n in list(p)[p.index(start) + 1:p.index(end)])
        need(title and title == title.strip() and title == text_of(p) == inside, DEST)
        return sections[p] + 1

    return resolve, sections


def row_children(body, p):
    """A unique zero-width _GoBack after a row is an editor return point only."""
    nodes = list(p)
    if len(nodes) < 2 or nodes[-2].tag != W + "bookmarkStart" or nodes[-1].tag != W + "bookmarkEnd":
        return nodes, 0
    start, end = nodes[-2:]
    mark = start.get(W + "id", "")
    need(mark.isascii() and mark.isdecimal() and str(int(mark)) == mark
         and start.attrib == {W + "id": mark, W + "name": "_GoBack"}
         and end.attrib == {W + "id": mark}
         and not len(start) and not len(end) and not start.text and not end.text, ROW)
    need(sum(m.get(W + "name", "").casefold() == "_goback" for m in body.iter(W + "bookmarkStart")) == 1
         and all(sum(m.get(W + "id", "") == mark for m in body.iter(W + tag)) == 1
                 for tag in ("bookmarkStart", "bookmarkEnd")), ROW)
    return nodes[:-2], 1


def check_outside_caches(p):
    """A run split inside an unrelated word must not turn one letter into a Roman numeral."""
    caches = [f["cache"] for f in fields(p)]
    caches.extend(list(link.iter(TEXT)) for link in p.iter(W + "hyperlink"))
    covered = set()
    for group in caches:
        need(not folio("".join(t.text or "" for t in group).strip()), ROW)
        covered.update(group)
    need(not any(folio((t.text or "").strip()) for t in p.iter(TEXT) if t not in covered), ROW)


def ordinary_rows(doc, resolve, sections, expected):
    body = doc._element.body
    need(next(body.iter(W + "fldSimple"), None) is None and not has_binding(body), ROW)
    outside = trailing = 0
    rows = []
    for p in body.iter(W + "p"):
        if next(p.iter(W + "fldChar", W + "hyperlink"), None) is None:
            continue
        need(p.getparent() is body and not any(c.tag in MARKUP for c in p.iter()), ROW)
        parts = []
        children, count = row_children(body, p)
        for child in children:
            if child.tag == W + "pPr":
                continue
            if child.tag == W + "hyperlink":
                parts.append(child)
            else:
                parts.extend(run_parts(child))
        tabs = [i for i, c in enumerate(parts) if c.tag == W + "tab"]
        if not tabs:
            # An ordinary paragraph can contain unrelated links. A damaged row
            # or a stray numeric cache must remain visible as a conflict.
            text = text_of(p)
            need(not any(r["title"] in text for r in expected), ROW)
            check_outside_caches(p)
            outside += 1
            continue
        need(len(tabs) == 1, ROW)
        trailing += count
        sep, = tabs
        anchor, title, _, title_quoted = field(parts[:sep], False)
        target, number, kind, quoted = field(parts[sep + 1:], True)
        need(anchor == target and folio(number) and number == number.strip(), ROW)
        rows.append(dict(anchor=anchor, title=title, target=title, cached_folio=number,
                         target_section=resolve(anchor, title), source_section=sections[p] + 1,
                         number_type=kind, quoted=quoted, title_target_quoted=title_quoted))
    need(rows, ROW)
    return rows, outside, trailing


def key(row):
    return row["source_section"], row["target_section"], row["title"], row["cached_folio"]


def snapshot(parts, *, expected_rows=None):
    automatic = expected_rows is None
    docx, expected, pdf, pdf_sha, post = parts
    raw = docx.read_bytes()
    need(sha256(raw).hexdigest() == expected, "source_sha256_mismatch")
    need(raw == post.read_bytes(), "post_pdf_copy_sha256_mismatch")
    rendered = pdf.read_bytes()
    need(sha256(rendered).hexdigest() == pdf_sha, "after_pdf_sha256_mismatch")
    need(rendered.startswith(b"%PDF-"), PDF)
    source = observe(docx, expected)
    need(source["toc_count"] == int(automatic), "control_role_mismatch")
    doc = Document(BytesIO(raw))
    resolve, sections = bookmark_targets(doc)
    outside = trailing = None
    if automatic:
        rows = source["rows"]
        need(rows and source["strict_source_issue"] is None, "automatic_source_unresolved")
        for r in rows:
            need(r["title"] == r["target"] and resolve(r["anchor"], r["title"]) == r["target_section"], DEST)
            r.update(number_type="nested PAGEREF", quoted='"' in r["pageref"])
    else:
        rows, outside, trailing = ordinary_rows(doc, resolve, sections, expected_rows)
    need(len(rows) == len({r["title"] for r in rows}) == len({r["anchor"] for r in rows}), MISMATCH)
    info = dict(outside_link_paragraphs=outside, trailing_return_marks=trailing,
                docx_sha256=expected, post_pdf_docx_sha256=sha256(raw).hexdigest(),
                pdf_sha256=pdf_sha, toc_count=source["toc_count"], strict_source_issue=source["strict_source_issue"],
                compatibility_mode=source["settings"]["compatibility_mode"],
                numbering=[s["pgNumType"] for s in source["sections"]])
    return info, rows, rendered


def metrics(page, entry, name):
    """Join the exact measured rectangles to the contributing text spans, including leader fonts."""
    choices = [line for block in page.get_text("rawdict", flags=0)["blocks"]
               for line in block.get("lines", []) if box(line["bbox"]) == entry["rect_pt"]]
    need(len(choices) == 1, SHAPE)
    chars = [(c, tuple(s.get(k) for k in PROPERTIES))
             for s in choices[0]["spans"] for c in s["chars"]]
    value = "".join(c["c"] for c, _ in chars)
    first = len(value) - len(value.lstrip())
    stop = len(value.rstrip()) - len(entry["folio"])
    need(value.strip().startswith(name) and value.strip().endswith(entry["folio"])
         and first + len(name) < stop, SHAPE)
    result = {}
    for label, pairs in (("title", chars[first:first + len(name)]), ("folio", chars[stop:])):
        ink = [(box(c["bbox"]), font) for c, font in pairs if not c["c"].isspace()]
        need(ink and [mid(rect) for rect, _ in ink] == entry[label + "_centers_pt"], SHAPE)
        result[label] = ink
    result["leaders"] = sorted({s[0] for c, s in chars[first + len(name):stop] if not c["c"].isspace()})
    return result


def action(hit):
    return hit["target_page"] if hit["kind"] == "goto" else hit["kind"]


def measurements(data, bounds):
    info, rows, rendered = data
    with fitz.open(stream=rendered, filetype="pdf") as pdf:
        need(pdf.is_pdf and not pdf.needs_pass and not pdf.is_repaired and len(pdf) > 0, PDF)
        need(all(p.rotation == 0 and p.rect == p.mediabox == p.cropbox for p in pdf), PDF)
        pages = page_inventory(pdf, rows, bounds)["pages"]
        info["pages"] = pages
        events = defaultdict(list)
        for page in pages:
            for line in page["entry_lines"]:
                need(len(line["source_rows"]) == 1, SHAPE)
                events[line["source_rows"][0]].append((page["physical_page"], line))
        by_key = {}
        for n, row in enumerate(rows, 1):
            need(len(events[n]) == 1, SHAPE)
            number, entry = events[n][0]
            need(entry["band"] == "body" and entry["folio"] == row["cached_folio"], SHAPE)
            glyphs = metrics(pdf[number - 1], entry, row["title"])
            record = dict(anchor=row["anchor"], number_type=row["number_type"], quoted=row["quoted"],
                          title_target_quoted=row["title_target_quoted"],
                          source_row=n, entry_page=number, ink_issue=entry["ink_issue"],
                          leader_fonts=glyphs["leaders"], printed_footer=None, editor_clicks=None)
            for label in ("title", "folio"):
                record[label + "_center_hits"] = [action(h) for h in entry["hits"] if h[label + "_center"]]
                record[label + "_hits"] = [
                    [action(h) for h in entry["hits"] if i in h[label + "_indices"]]
                    for i in range(1, len(glyphs[label]) + 1)]
            by_key[key(row)] = record, glyphs
        need(not pdf.is_repaired, PDF)
    return by_key


def contrast(left, right):
    need(len(left) == len(right) > 0, SHAPE)
    delta = max(abs(x - y) for (a, _), (b, _) in zip(left, right) for x, y in zip(a, b))
    changes = [prop for index, prop in enumerate(PROPERTIES)
               if any(x[index] != y[index] for (_, x), (_, y) in zip(left, right))]
    return dict(glyphs=len(left), same_boxes=delta == 0.0, max_box_delta_pt=delta,
                same_font_properties=not changes, different_properties=changes)


def compare(automatic, control, *, origin, body_y_pt):
    result = dict(protocol="folio_link_control_v1", status="hold", findings=[], native_verified=False,
                  submission_ready=False, interactive_click_verified=False, whole_refresh_verified=False,
                  printed_folios_verified=False, same_revision_verified=False, editor_geometry_verified=False,
                  control_is_automatic_toc=False)
    try:
        need(origin in ("print", "export"), "control_origin_required")
        inputs = []
        for spec in (automatic, control):
            need(isinstance(spec, (tuple, list)) and len(spec) == 5, "control_pair_required")
            src, doc_hash, pdf, pdf_hash, again = spec
            inputs.append((Path(src), doc_hash, Path(pdf), pdf_hash, Path(again)))
        paths = [s[i] for s in inputs for i in (0, 2, 4)]
        need(all(p.is_file() and not p.is_symlink() for p in paths)
             and all(not p.samefile(q) for p, q in combinations(paths, 2)), "separate_downloads_required")
        a = snapshot(inputs[0])
        b = snapshot(inputs[1], expected_rows=a[1])
        need([key(r) for r in a[1]] == [key(r) for r in b[1]] and a[0]["numbering"] == b[0]["numbering"], MISMATCH)
        left, right = measurements(a, body_y_pt), measurements(b, body_y_pt)
        sizes = [p["size_pt"] for p in a[0]["pages"]] == [p["size_pt"] for p in b[0]["pages"]]
        rows = []
        for identity, (x, raw_x) in left.items():
            y, raw_y = right[identity]
            title, number = (contrast(raw_x[t], raw_y[t]) for t in ("title", "folio"))
            equal = (sizes and x["entry_page"] == y["entry_page"]
                     and title["same_boxes"] and number["same_boxes"])
            section, target, name, token = identity
            rows.append(dict(source_section=section, target_section=target, saved_title=name,
                             cached_folio=token, automatic=x, control=y, title=title, folio=number,
                             same_extracted_geometry=equal,
                             same_measured_type=title["same_font_properties"] and number["same_font_properties"],
                             same_leader_fonts=x["leader_fonts"] == y["leader_fonts"],
                             editor_clicks=None))
        result.update(status="diagnostic_only", origin=origin, body_y_pt=list(body_y_pt),
                      same_page_sizes=sizes, rows=rows, automatic=a[0], control=b[0])
    except Unresolved as exc:
        result["findings"].append(str(exc))
    except (OSError, ValueError, KeyError, AttributeError, TypeError, ArithmeticError, IndexError,
            RuntimeError, BadZipFile, PackageNotFoundError, etree.Error):
        # No extraneous source material, URI or local path in an error report.
        result["findings"].append("control_input_unresolved")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ("automatic", "control"):
        parser.add_argument("--" + role, required=True, nargs=5,
                            metavar=("DOCX", "DOCX_SHA", "PDF", "PDF_SHA", "POST_PDF_DOCX"))
    parser.add_argument("--origin", required=True, choices=("print", "export"))
    parser.add_argument("--body-y-pt", type=float, required=True, nargs=2, metavar=("TOP", "BOTTOM"))
    args = parser.parse_args()
    report = compare(args.automatic, args.control, origin=args.origin, body_y_pt=args.body_y_pt)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if report["status"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
