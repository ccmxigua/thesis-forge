#!/usr/bin/env python3
"""Measure PDF layout and citation hits without changing source documents."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import math
from pathlib import Path
import re

import fitz
from PIL import Image

from layout_evidence import local, record, require
from layout_preflight import write_new
from semantic_contract import strict_json_read


def rect(page, coords):
    require(len(coords) == 4 and all(type(t) in (float, int) and math.isfinite(t) for t in coords),
            "expected four finite coordinates")
    area = fitz.Rect(coords)
    require(not area.is_empty and page.rect.contains(area), "outside physical page")
    return area


def ink(page, area, scale=5):
    """Ink in the selected region, including curves and outlined formula glyphs."""
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY,
                          clip=area, annots=True, alpha=False)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    bb = img.point(lambda x: 255 if x < 190 else 0).getbbox()
    require(bb, "no visible ink in selected region")
    return fitz.Rect((bb[0] + pix.x) / scale, (bb[1] + pix.y) / scale,
                     (bb[2] + pix.x) / scale, (bb[3] + pix.y) / scale)


def physical(doc, number):
    require(type(number) is int and 1 <= number <= len(doc), "invalid physical page")
    page = doc[number - 1]
    require(page.rotation == 0, "rotated page requires a separate coordinate check")
    return page


def gap(doc, probe):
    n = probe["physical"]
    page = physical(doc, n)
    following = physical(doc, n + 1)
    frame = rect(page, probe["body"])
    last = ink(page, frame)
    first = ink(following, rect(following, probe["next_block"]))
    extra = probe["clearance_pt"]
    require(type(extra) in (float, int) and math.isfinite(extra) and extra >= 0,
            "supply paragraph clearance in points")
    free = max(0, frame.y1 - last.y1)
    need = first.height + extra
    return {"free_pt": round(free, 2), "first_block_ink_pt": round(first.height, 2),
            "required_pt": round(need, 2), "difference_pt": round(free - need, 2),
            "trial_candidate": free >= need, "last_ink": list(last), "next_ink": list(first)}


def line_report(doc, probe):
    """Extract actual line endings. Keep word and URL boundaries for review."""
    page = physical(doc, probe["physical"])
    area = rect(page, probe["box"])
    blocks = page.get_text("dict", clip=area, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
    lines = []
    for block in blocks:
        for line in block.get("lines", []):
            spans = line["spans"]
            value = "".join(s["text"] for s in spans)
            if not value.strip():
                continue
            lines.append({"text": value, "box": list(line["bbox"]),
                          "sizes_pt": sorted({round(s["size"], 2) for s in spans}),
                          "lonely_citation_or_stop": bool(re.fullmatch(
                              r"\s*(?:\[[0-9,，–\- ]+\][.。]?|[.。])\s*", value))})
    expect = probe.get("expected_lines")
    return {"lines": lines, "count": len(lines),
            "exact_breaks": None if expect is None else expect == [r["text"] for r in lines],
            "inspect_spacing": [n for n, r in enumerate(lines, 1) if re.search(r"\s{3,}", r["text"])]}


def equation_trial(doc, probe):
    """Measure operator-selected row bands, not PDF text lines made of script fragments."""
    page = physical(doc, probe["physical"])
    variant = probe["variant"]
    require(variant in ("one_line", "between_terms", "inside_term"), "unknown trial break type")
    frame = rect(page, probe["box"])
    rows = [rect(page, region) for region in probe["rows"]]
    require(rows and (len(rows) == 1) == (variant == "one_line")
            and all(frame.contains(row) for row in rows)
            and all(a.y1 <= b.y0 for a, b in zip(rows, rows[1:])), "check trial row bands")
    marks = [ink(page, row) for row in rows]
    visible = ink(page, frame)
    # Do not infer whether a multi-line fence or a tall fraction may be split.
    measured = line_report(doc, probe)
    return {"variant": variant, "row_count": len(rows), "row_ink": [list(r) for r in marks],
            "ink_height_pt": round(visible.height, 2),
            "space_to_right_pt": [round(frame.x1 - r.x1, 2) for r in marks],
            "vertical_gaps_pt": [round(b.y0 - a.y1, 2) for a, b in zip(marks, marks[1:])],
            "text_sizes_pt": sorted({s for line in measured["lines"] for s in line["sizes_pt"]}),
            "readability": "inspect_source_and_native_crops"}


def mark_points(page, area):
    """Use the selected digit midpoint and actual dark pixels near each edge."""
    pix = page.get_pixmap(matrix=fitz.Matrix(10, 10), clip=area, colorspace=fitz.csGRAY, alpha=False)
    pixels = pix.samples_mv
    points = [((pix.x + i % pix.width + .5) / 10, (pix.y + i // pix.width + .5) / 10)
              for i, v in enumerate(pixels) if v < 150]
    points = [pt for pt in points if fitz.Point(pt) in area]
    require(points, "digit has no visible ink")
    mid = ((area.x0 + area.x1) / 2, (area.y0 + area.y1) / 2)
    return {"center": mid, "left_ink": min(points, key=lambda p: (p[0], abs(p[1] - mid[1]))),
            "right_ink": min(points, key=lambda p: (-p[0], abs(p[1] - mid[1])))}


@contextmanager
def pdfium(path):
    try:
        import pypdfium2
    except ImportError:
        yield None
        return
    doc = pypdfium2.PdfDocument(str(path))
    try:
        yield doc
    finally:
        doc.close()


def hit_at(engine, page, doc, point):
    if engine is None:
        return {"status": "not_tested"}
    from pypdfium2 import raw as api
    source = engine[page.number]
    try:
        coords = fitz.Point(point) * ~page.transformation_matrix
        link = api.FPDFLink_GetLinkAtPoint(source, coords.x, coords.y)
        if not link:
            return {"status": "miss"}
        dest = api.FPDFLink_GetDest(engine, link)
        if not dest:
            action = api.FPDFLink_GetAction(link)
            if action and api.FPDFAction_GetType(action) == api.PDFACTION_GOTO:
                dest = api.FPDFAction_GetDest(engine, action)
        if not dest:
            return {"status": "unresolved"}
        n = api.FPDFDest_GetDestPageIndex(engine, dest) + 1
        target = physical(doc, n)
        has_x, has_y, has_zoom = (ctypes.c_int() for _ in range(3))
        x, y, zoom = (ctypes.c_float() for _ in range(3))
        ok = api.FPDFDest_GetLocationInPage(dest, ctypes.byref(has_x), ctypes.byref(has_y),
                                           ctypes.byref(has_zoom), ctypes.byref(x), ctypes.byref(y),
                                           ctypes.byref(zoom))
        if not ok or not has_y.value:
            return {"status": "page_only", "physical": n}
        mapped = fitz.Point(x.value, y.value) * target.transformation_matrix
        return {"status": "located", "physical": n, "x": mapped.x if has_x.value else None, "y": mapped.y}
    finally:
        source.close()


def citation(doc, engine, probe):
    page = physical(doc, probe["physical"])
    target = physical(doc, probe["target_physical"])
    dest_area = rect(target, probe["target_entry"])
    require(supplied_in_entry(target, dest_area, probe["target_label"]), "target entry label not confirmed")
    digit_box = rect(page, probe["box"])
    require(digit_box.width < 50 and digit_box.height < 60, "select one digit only")
    matches = [char for b in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT &
                                           ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
               for line in b.get("lines", []) for span in line["spans"] for char in span["chars"]
               if char["c"].isdigit() and (fitz.Rect(char["bbox"]).tl + fitz.Rect(char["bbox"]).br) / 2 in digit_box]
    require(len(matches) == 1 and matches[0]["c"] == probe["digit"], "select the exact digit")
    area = fitz.Rect(matches[0]["bbox"])
    annotations = [(k, fitz.Rect(a["from"]), a) for k, a in enumerate(page.get_links()) if area.intersects(a["from"])]
    results = {}
    for kind, point in mark_points(page, area).items():
        covering = [k for k, region, _ in annotations if fitz.Point(point) in region]
        got = hit_at(engine, page, doc, point)
        if got["status"] == "located":
            got["same_entry"] = (got["physical"] == target.number + 1 and dest_area.y0 <= got["y"] < dest_area.y1
                                 and (got["x"] is None or dest_area.x0 <= got["x"] < dest_area.x1))
        results[kind] = {"point": point, "geometry_candidates": covering, "engine": got}
    regions = {k: {"box": list(r), "page": a["page"] + 1 if a.get("page", -1) >= 0 else None,
                   "to": list(a["to"]) if isinstance(a.get("to"), fitz.Point) else None}
               for k, r, a in annotations}
    overlaps = [[i, j] for i, r, _ in annotations for j, s, _ in annotations if i < j and (r & s).intersects(area)]
    return {"regions": regions, "overlap_pairs": overlaps, "points": results,
            "reader": "not_clicked", "engine": "PDFium" if engine is not None else "not_tested"}


def supplied_in_entry(page, area, label):
    # A digit or a title fragment can occur anywhere in a nearby entry. Bind
    # the entire bracketed label and reject regions containing multiple labels.
    if not isinstance(label, str) or not re.fullmatch(r"\[[0-9]+\]", label):
        return False
    text = page.get_textbox(area)
    return re.findall(r"\[\s*([0-9]+)\s*\]", text) == [label[1:-1]]


def inspect(plan):
    job = strict_json_read(plan)
    pdf = local(job["pdf"], plan.parent)
    result = {"pdf": record(pdf), "plan": record(plan), "measurements": [], "gaps": [], "release": "not_assessed"}
    with fitz.open(pdf) as doc, pdfium(pdf) as engine:
        require(doc.is_pdf and not doc.needs_pass, "unreadable PDF")
        for i, item in enumerate(job["probes"], 1):
            try:
                kind = item["type"]
                if kind == "citation":
                    evidence = citation(doc, engine, item)
                    if engine is None:
                        result["gaps"].append([i, "PDFium unavailable, geometry only"])
                elif kind == "free_space":
                    evidence = gap(doc, item)
                elif kind == "lines":
                    evidence = line_report(doc, item)
                elif kind == "equation_trial":
                    evidence = equation_trial(doc, item)
                else:
                    raise ValueError("unknown probe")
                result["measurements"].append({"index": i, "probe": item, "observed": evidence})
            except (KeyError, TypeError, ValueError, RuntimeError, AttributeError) as exc:
                result["gaps"].append([i, str(exc)])
    local(job["pdf"], plan.parent)
    require(record(plan) == result["plan"], "measurement plan changed")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = inspect(args.plan)
        write_new(args.out, result)
        return int(bool(result["gaps"]))
    except (OSError, TypeError, ValueError, KeyError, RuntimeError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    raise SystemExit(main())
