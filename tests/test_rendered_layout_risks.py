"""Bound synthetic files and deliberately narrow annotation rectangles. No editor actions."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import fitz
import pytest
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml.ns import qn

from tests.test_native_toc_folio_gate import docfile, field, node
import native_toc_cache_diagnostic as saved

ROOT = Path(os.environ.get("THESIS_TEST_SCRIPT_ROOT", Path(__file__).resolve().parents[1]))
PRIVATE = "QuietSubject"
FLAGS = ("native_verified", "submission_ready", "interactive_click_verified",
         "printed_folios_verified", "whole_refresh_verified")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def source(path, *, markup=False, blank_count=4):
    docfile(path, page="31", second="31", same_page=True)
    d = Document(path)
    anchor = d.paragraphs[0]._p

    def prepend(p):
        anchor.addprevious(p._p)
        return p

    prepend(d.add_paragraph(PRIVATE))
    for _ in range(blank_count):
        prepend(d.add_paragraph())
    prepend(d.add_paragraph("DateMark")).add_run().add_break(WD_BREAK.PAGE)
    table = d.add_table(rows=2, cols=2)
    anchor.addprevious(table._tbl)
    for i, label in enumerate(("ColumnA", "ColumnB", "TailA", "TailB")):
        run = table.cell(i // 2, i % 2).paragraphs[0].add_run(label)
        if i >= 2:
            run._r.insert(0, node("lastRenderedPageBreak"))
    prepend(d.add_paragraph()).add_run().add_break(WD_BREAK.PAGE)
    p = d.add_paragraph("Go to ")
    if markup:
        link = node("hyperlink", anchor="a")
        link.append(p.add_run("Q")._r)
        p._p.append(link)
    else:
        field(p, " HYPERLINK \\l a ", "Q")
    field(d.add_paragraph("Read leaf "), " PAGEREF b \\h ", "31")
    d.save(path)


def paper(path, *, extra=None, offset=0):
    with fitz.open() as d:
        for _ in range(6 + offset):
            d.new_page(width=612, height=792)

        def page(n):
            return d[n - 1 + offset]

        def label(n, x, y, txt, *, hidden=False):
            page(n).insert_text((x, y), txt, fontsize=12, render_mode=3 if hidden else 0)

        label(1, 80, 150, PRIVATE)
        label(1 if extra == "single" else 2, 80, 200, "DateMark", hidden=extra == "hidden")
        if extra == "duplicate":
            label(2, 80, 250, "DateMark")
        label(3, 80, 160, "ColumnA")
        label(3, 250, 160, "ColumnB")
        label(3 if extra == "single" else 4, 80, 210, "TailA")
        if extra != "missing":
            label(3 if extra == "single" else 4, 250, 210, "TailB")
        label(5, 80, 110, "CONTENTS")
        label(5, 80, 150, "Afterword ........ 31")
        label(5, 80, 180, "Other chapter ........ 31")
        label(5, 80, 300, "Go to Q")
        label(5, 80, 330, "Read leaf 31")
        if extra == "repeat":
            label(5, 80, 380, "Read leaf 31")
        label(6, 80, 38, "Afterword")
        label(6, 80, 160, "Afterword")
        label(6, 80, 260, "Other chapter")
        label(6, 280, 760, "31")
        p = page(5)
        dests = [page(6).search_for(title)[-1] for title in ("Afterword", "Other chapter")]

        def go(area, index):
            if extra != "no_links":
                p.insert_link({"kind": fitz.LINK_GOTO, "from": area, "page": 5 + offset,
                               "to": (dests[index].tl + dests[index].br) * 0.5})

        for i, txt in enumerate(("Afterword ........ 31", "Other chapter ........ 31",
                                 "Go to Q", "Read leaf 31")):
            rect = p.search_for(txt)[0]
            area = fitz.Rect(rect.x0 + 0.18, rect.y0 - 1, rect.x1 - 0.15, rect.y1 + 1)
            go(area, 0 if i == 3 and extra == "wrong" else i % 2)
            if i == 3 and extra == "conflict":
                go(rect, 0)
                p.insert_link({"kind": fitz.LINK_URI, "uri": "https://invalid.invalid/private",
                               "from": rect})
        d.save(path)


def pair(folder, *, markup=False, extra=None, offset=0, blank_count=4):
    old, new, copy, pdf = [folder / x for x in ("old.docx", "saved.docx", "copy.docx", "test.pdf")]
    source(old, blank_count=blank_count)
    if markup:
        source(new, markup=True, blank_count=blank_count)
    else:
        shutil.copyfile(old, new)
    shutil.copyfile(new, copy)
    paper(pdf, extra=extra, offset=offset)
    return old, new, copy, pdf


def run(paths, *, cli=False, legacy=False, **changes):
    a, b, c, pdf = paths
    before = [digest(path) for path in paths]
    if cli:
        args = [sys.executable, "-B", str(ROOT / "scripts/native_toc_cache_diagnostic.py"),
                str(a), str(b), "--before-sha256", digest(a), "--after-sha256", digest(b),
                "--after-pdf", str(pdf), "--after-pdf-sha256", digest(pdf), "--pdf-origin", "export",
                "--post-pdf-docx", str(c), "--pdf-body-y-pt", "70", "720"]
        if not legacy:
            args.append("--layout-risks")
        cp = subprocess.run(args, text=True, capture_output=True, timeout=90)
        assert cp.returncode == 0, (cp.stderr + cp.stdout)[-750:]
        result = json.loads(cp.stdout)
    else:
        kw = dict(before_sha=digest(a), after_sha=digest(b), after_pdf=pdf, after_pdf_sha=digest(pdf),
                  pdf_origin="export", post_pdf_docx=c, pdf_body_y_pt=(70, 720))
        if not legacy:
            kw["layout_risks"] = True
        result = saved.compare(a, b, **{**kw, **changes})
    assert [digest(path) for path in paths] == before
    assert all(result[k] is False for k in FLAGS)
    return result


def readback(paths, **opts):
    r = run(paths, **opts)
    assert r["status"] == "diagnostic_only", r.get("findings")
    pdf = r["after"]["pdf_observations"]
    observed = pdf["layout_risks"]
    assert all(observed[k] is False for k in FLAGS)
    assert observed["same_revision_verified"] is False
    assert observed["glyph_outlines_verified"] is False
    assert observed["protocol"] == "rendered_layout_risks_v1"
    serialized = json.dumps(observed)
    assert all(x not in serialized for x in (PRIVATE, "DateMark", "Read leaf", "TailB",
                                               "invalid.invalid", str(paths[0].parent)))
    return observed


@pytest.mark.parametrize("markup,offset,count", [(False, 0, 4), (True, 3, 11)])
def test_cli_observes_spills_and_per_annotation_edge_limits(tmp_path, markup, offset, count):
    files = pair(tmp_path, markup=markup, offset=offset, blank_count=count)
    old = run(files, legacy=True, cli=True)
    q = run(files, cli=True)
    x = q["after"]["pdf_observations"].pop("layout_risks")
    assert q == old
    assert x == readback(files)
    groups = x["prefix"]["groups"]
    assert groups[0]["pages"] == [1 + offset, 2 + offset]
    assert groups[0]["spans_pages"] is True
    assert groups[0]["items"][-1]["blank_paragraphs_before"] == count
    table = x["prefix"]["tables"][0]
    assert table["spans_pages"] is True
    assert table["rows"][-1]["cached_breaks"] == 2
    assert table["rows"][-1]["pages"] == [4 + offset]
    assert table["rows"][-1]["spans_pages"] is False
    toc = x["directory"][0]
    assert toc["page"] == 5 + offset
    assert toc["hits"][0]["title"]["center_only_indices"] == [1]
    folio = toc["hits"][0]["folio"]
    assert folio["center_indices"] == [1, 2] and folio["full_box_indices"] == [1]
    assert folio["min_clearances_pt"][1] == pytest.approx(-0.15, abs=0.002)
    first, second = x["body"]
    assert [f["opcode"] for f in x["body"]] == ["HYPERLINK", "PAGEREF"]
    assert first["field_kind"] == ("markup" if markup else "complex")
    assert first["source"]["page"] == second["source"]["page"] == offset + 5
    assert first["target"]["page"] == second["target"]["page"] == offset + 6
    assert first["target"]["rect_pt"] != second["target"]["rect_pt"]
    for ref in x["body"]:
        hit, = ref["hits"]
        assert hit["destination_relation"] == "inside_target_box"
        assert hit["cache"]["center_only_indices"] == [len(hit["cache"]["center_indices"])]
    assert [s["size_pt"] for s in first["source"]["fonts"]] == [12]


@pytest.mark.parametrize("extra", ["single", "duplicate", "hidden", "missing", "repeat", "wrong",
                                   "conflict", "no_links"])
def test_observation_never_fills_gaps_or_unions_rectangles(tmp_path, extra):
    data = readback(pair(tmp_path, extra=extra))
    first = data["prefix"]["groups"][0]
    table = data["prefix"]["tables"][0]
    body = data["body"][1]
    if extra == "single":
        assert first["spans_pages"] is False and table["spans_pages"] is False
        assert table["rows"][1]["cached_breaks"] == 2
    if extra in ("duplicate", "hidden"):
        assert first["spans_pages"] is None
        assert first["items"][1]["page"] is None
    if extra == "missing":
        assert table["rows"][1]["spans_pages"] is None
        assert table["complete"] is False
    if extra == "repeat":
        assert body["source"]["page"] is None and not body["hits"]
    if extra == "wrong":
        assert body["hits"][0]["destination_relation"] == "elsewhere_on_target_page"
    if extra == "conflict":
        assert {hit["destination_relation"] for hit in body["hits"]} == {
            "inside_target_box", "elsewhere_on_target_page", "nonlocal_or_unresolved"}
        assert len(body["hits"]) == 3
    if extra == "no_links":
        assert not body["hits"] and not data["directory"][0]["hits"]


@pytest.mark.parametrize("issue", ["bounds", "hash", "alias", "origin", "post", "link"])
def test_layout_risks_require_independent_pins_and_reviewable_pages(tmp_path, issue):
    paths = pair(tmp_path)
    opts = {"bounds": dict(pdf_body_y_pt=None), "hash": dict(after_pdf_sha="0"*64),
            "alias": dict(post_pdf_docx=paths[0]), "origin": dict(pdf_origin="unspecified"),
            "post": dict(post_pdf_docx=None)}
    if issue == "link":
        a, b, c, pdf = paths
        d = Document(b)
        p = d.paragraphs[-1]
        next(p._p.iter(qn("w:fldChar"))).set(qn("w:dirty"), "1")
        d.save(b)
        shutil.copyfile(b, c)
    result = run(paths, **opts.get(issue, {}))
    assert result["status"] == "hold" and result["findings"]
    assert "before" not in result and "after" not in result
    assert str(tmp_path) not in json.dumps(result)
