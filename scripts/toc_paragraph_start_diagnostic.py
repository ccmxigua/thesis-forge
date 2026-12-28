"""Read-only, bounded /XYZ paragraph-start observations, not a native gate.

A PDF destination encodes a location, not its semantic bookmark identity.
Even an exact page-start correspondence is only a diagnostic, never a
substitute for the unchanged strict TOC folio or native-click requirements.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
from unicodedata import normalize

import fitz
from docx import Document
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, IndirectObject, NameObject, NumberObject
from lxml import etree

from native_toc_folio_gate import (
    W, Unresolved, _trace_chars, audit_toc_folios, folio, need,
    printed_rows, require_print_frames, scope_coverage, visible_ink_region,
)


HASH = re.compile(r"[0-9a-f]{64}")
MAX_ARTIFACT_BYTES = 128 * 1024 * 1024
GOTO_FAILURE = "toc_pdf_goto_target_unresolved"


def _bytes(path):
    path = Path(path)
    need(path.is_file() and path.resolve() == Path(os.path.abspath(path))
         and 0 < path.stat().st_size <= MAX_ARTIFACT_BYTES,
         "paragraph_start_artifact_unresolved")
    raw = path.read_bytes()
    need(0 < len(raw) <= MAX_ARTIFACT_BYTES, "paragraph_start_artifact_unresolved")
    return raw


def _leaf(node, keys, code):
    need(not len(node) and not (node.text or "").strip()
         and set(node.attrib) <= {W + k for k in keys}, code)


def _twips(value, code):
    need(isinstance(value, str) and re.fullmatch(r"[0-9]{1,8}", value) is not None, code)
    return int(value)


def _only_one(root, tag, code):
    nodes = root.findall(W + tag)
    need(len(nodes) <= 1, code)
    return nodes[0] if nodes else None


def _source_geometry(doc, row):
    """Resolve a narrow literal, non-indented heading at an explicit page break."""
    code = "paragraph_start_source_geometry_unresolved"
    body = doc._element.body
    paragraphs = [p for p in body.findall(W + "p")
                  if p.getroottree().getpath(p) == row["target_paragraph"]]
    need(len(paragraphs) == 1 and not row.get("target_mapped_text"), code)
    p = paragraphs[0]
    # The whole body must not contain a second literal source paragraph
    # with the target title, even if it was omitted/hidden in this PDF.
    title=normalize("NFC",row["title"].strip())
    occurrences=[n for n in body.iter(W+"p") if normalize("NFC","".join(
        t.text or "" for t in n.iter(W+"t")).strip())==title]
    need(occurrences==[p],code)
    ppr = _only_one(p, "pPr", code)
    need(ppr is not None and not ppr.attrib
         and {n.tag for n in ppr} == {W+"pStyle", W+"pageBreakBefore"}
         and len(ppr) == 2 and p[0] is ppr, code)
    styled = _only_one(ppr, "pStyle", code)
    br = _only_one(ppr, "pageBreakBefore", code)
    _leaf(styled, {"val"}, code); _leaf(br, {"val"}, code)
    need(br.get(W+"val", "true") in {"1", "true", "on"}, code)
    need(all(n.tag in {W+"pPr", W+"bookmarkStart", W+"bookmarkEnd", W+"r"} for n in p), code)
    starts = [n for n in p.findall(W+"bookmarkStart") if n.get(W+"name") == row["anchor"]]
    need(len(starts) == 1 and starts[0].get(W+"id"), code)
    start = starts[0]; ends = [n for n in p.findall(W+"bookmarkEnd") if n.get(W+"id") == start.get(W+"id")]
    need(len(ends) == 1, code)
    runs = p.findall(W+"r")
    need(runs and all(p.index(start) < p.index(run) < p.index(ends[0]) for run in runs), code)
    text = []
    for run in runs:
        for n in run:
            need(n.tag in {W+"t", W+"lastRenderedPageBreak"} and not len(n), code)
            if n.tag == W+"t": text.append(n.text or "")
    need("".join(text) == row["title"] and row["title"].strip(), code)
    # Reject every unsupported paragraph property in the used style chain,
    # including numbered/indented/RTL, autospacing and unknown geometry.
    styles = doc.styles.element
    sid = styled.get(W+"val"); seen = set(); pprs = []
    while sid:
        need(sid not in seen and len(seen) < 32, code); seen.add(sid)
        found = [s for s in styles.findall(W+"style") if s.get(W+"styleId") == sid]
        need(len(found) == 1 and found[0].get(W+"type") == "paragraph", code)
        style = found[0]
        props = _only_one(style, "pPr", code)
        if props is not None: pprs.append((sid,props))
        need(not any(n.tag in {W+"vanish", W+"webHidden", W+"specVanish", W+"position", W+"vertAlign"}
                     for n in style.iter()), code)
        base = _only_one(style, "basedOn", code)
        if base is None:
            need(style.get(W+"default") in {"1", "true", "on"}, code)
            sid = None
        else:
            _leaf(base, {"val"}, code); sid = base.get(W+"val"); need(sid, code)
    defaults = _only_one(styles, "docDefaults", code)
    need(defaults is not None and not any(n.tag in {W+"vanish", W+"webHidden", W+"specVanish", W+"position", W+"vertAlign"}
                                          for n in defaults.iter()),code)
    paragraph_default = _only_one(defaults, "pPrDefault", code)
    need(paragraph_default is not None, code)
    default_props = _only_one(paragraph_default, "pPr", code)
    if default_props is not None: pprs.append(("docDefaults",default_props))
    before = None; before_source = None; outline = None
    for identity, props in pprs:
        need(not props.attrib and len({n.tag for n in props}) == len(props)
             and all(n.tag in {W+"spacing", W+"outlineLvl", W+"keepNext", W+"keepLines"} for n in props), code)
        for n in props:
            if n.tag == W+"spacing":
                _leaf(n, {"before", "after", "line", "lineRule"}, code)
                need(n.get(W+"lineRule", "auto") == "auto", code)
                for key in ("before", "after", "line"):
                    if n.get(W+key) is not None: _twips(n.get(W+key), code)
                if before is None and n.get(W+"before") is not None:
                    before = _twips(n.get(W+"before"),code)/20; before_source = identity
            elif n.tag == W+"outlineLvl":
                _leaf(n,{"val"},code)
                value = _twips(n.get(W+"val"),code)
                if outline is None: outline = value
            else:
                _leaf(n,{"val"},code)
                need(n.get(W+"val","true") in {"1","true","on","0","false","off"}, code)
    need(outline is not None and 0 <= outline <= 8 and before is not None and 0 < before <= 36, code)
    sect = doc.sections[row["target_section_index"]]._sectPr
    margin = _only_one(sect,"pgMar",code); size = _only_one(sect,"pgSz",code)
    need(margin is not None and size is not None,code)
    _leaf(margin,{"top","left","right","bottom","header","footer","gutter"},code)
    _leaf(size,{"w","h","orient","code"},code)
    need(_twips(margin.get(W+"gutter","0"),code) == 0,code)
    left,top,right,bottom = (_twips(margin.get(W+k),code)/20 for k in ("left","top","right","bottom"))
    width,height = (_twips(size.get(W+k),code)/20 for k in ("w","h"))
    need(left>3 and top>3 and right>0 and bottom>0 and left<width-right and top<height-bottom,code)
    cols = _only_one(sect,"cols",code)
    if cols is not None:
        _leaf(cols,{"num","space"},code)
        need(cols.get(W+"num","1")=="1",code)
    grid=_only_one(sect,"docGrid",code)
    if grid is not None:
        _leaf(grid,{"linePitch"},code)
        need(_twips(grid.get(W+"linePitch"),code)>0,code)
    need(not any(sect.find(W+k) is not None for k in ("rtlGutter","bidi","textDirection","vAlign","pgBorders"))
         and not any(doc.settings.element.find(W+k) is not None for k in
                     ("mirrorMargins","gutterAtTop","bookFoldPrinting","bookFoldRevPrinting","bookFoldPrintingSheets","twoPagesOnOne")),code)
    return {"declared_space_before_pt":before,"space_before_style_id":before_source,
            "body_left_pt":left,"body_top_pt":top,"body_right_pt":width-right,
            "body_bottom_pt":height-bottom,"source_heading_style_id":styled.get(W+"val"),
            "source_page_break_before":True}


def _numeric(v, code):
    need(isinstance(v,(FloatObject,NumberObject)),code)
    value=float(v); need(math.isfinite(value),code); return value


def _annots(page):
    raw=page.get("/Annots",ArrayObject())
    if isinstance(raw,IndirectObject): raw=raw.get_object()
    need(isinstance(raw,ArrayObject),"paragraph_start_annotation_unresolved")
    need(all(isinstance(a,IndirectObject) for a in raw)
         and len({(a.idnum,a.generation) for a in raw})==len(raw),"paragraph_start_annotation_unresolved")
    return list(raw)


def _xyz(reader, pdf, origin, target, link):
    """Cross-check actual direct /Dest XYZ objects, not viewer defaults/URIs."""
    code="paragraph_start_annotation_unresolved"
    raw_page=reader.pages[origin]; refs=_annots(raw_page)
    links=pdf[origin].get_links()
    need(len(refs)==len(links) and {a.idnum for a in refs}=={l.get("xref") for l in links},code)
    matches=[a for a in refs if a.idnum==link.get("xref")]
    need(len(matches)==1 and all(a.get_object().get("/Subtype")=="/Link" for a in refs),code)
    item=matches[0].get_object()
    need(isinstance(item,DictionaryObject) and set(item)<=set(("/Type","/Subtype","/Rect","/Border","/Dest"))
         and item.get("/Type")=="/Annot" and item.get("/Subtype")=="/Link",code)
    border=item.get("/Border",ArrayObject())
    need(isinstance(border,ArrayObject) and (not border or len(border)==3 and all(_numeric(n,code)==0 for n in border)),code)
    need("/Dest" in item,code)
    dest=item.raw_get("/Dest").get_object(); raw_ref=reader.pages[target].indirect_reference
    need(isinstance(dest,ArrayObject) and len(dest)==5 and isinstance(dest[0],IndirectObject)
         and raw_ref is not None and (dest[0].idnum,dest[0].generation)==(raw_ref.idnum,raw_ref.generation)
         and isinstance(dest[1],NameObject) and dest[1]=="/XYZ" and _numeric(dest[4],code)==0,code)
    x,y=_numeric(dest[2],code),pdf[target].rect.height-_numeric(dest[3],code)
    rect=item.get("/Rect"); need(isinstance(rect,ArrayObject) and len(rect)==4,code)
    l,b,r,t=(_numeric(v,code) for v in rect)
    source_rect=(l,pdf[origin].rect.height-t,r,pdf[origin].rect.height-b)
    need(l<r and b<t and all(abs(a-b)<=.02 for a,b in zip(source_rect,link["from"],strict=True)),code)
    need(link["kind"]==fitz.LINK_GOTO and link.get("page")==target and isinstance(link.get("to"),fitz.Point)
         and all(abs(a-b)<=.02 for a,b in zip((x,y),link["to"],strict=True)),code)
    return [x,y]


def _inside(box,point):
    return all(box[i]<=point[i]<=box[i+2] for i in (0,1))


def _mid(word):
    return [(word[0]+word[2])/2,(word[1]+word[3])/2]


def _gap(page, raw_page, row, geometry, point):
    """Measure the *whole* first-body band; no intervening paints or lines."""
    code="paragraph_start_first_body_heading_unresolved"
    left,top,right,bottom=(geometry[k] for k in ("body_left_pt","body_top_pt","body_right_pt","body_bottom_pt"))
    rect=fitz.Rect(row["target_rect"])
    need(left-3 <= point[0] <= left+.25 and abs(point[1]-top)<=.1
         and abs(rect.x0-left)<=.5 and rect.x1<=right and rect.y1<=bottom
         and 0 < rect.y0-top <= min(24.,geometry["declared_space_before_pt"])
         and not _annots(raw_page),code)
    band=fitz.Rect(0,top,page.rect.width,rect.y1)
    gap=fitz.Rect(0,top,page.rect.width,rect.y0)
    matches=[]
    flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict",flags=flags)["blocks"]:
        for line in block.get("lines",[]):
            text="".join(span["text"] for span in line["spans"]).strip()
            if not text or not fitz.Rect(line["bbox"]).intersects(band): continue
            need(normalize("NFC",text)==normalize("NFC",row["title"].strip())
                 and line["wmode"]==0 and tuple(line["dir"])==(1,0)
                 and all(abs(a-b)<=.5 for a,b in zip(line["bbox"],rect,strict=True)),code)
            matches.append(line)
    need(len(matches)==1,code)
    for span in page.get_texttrace():
        for _,_,bounds,_ in _trace_chars(span):
            if not bounds.intersects(band):continue
            need(rect.contains(fitz.Point(*_mid(bounds))) and span.get("type") in (0,1)
                 and span.get("opacity",0)>=.99,code)
    for kind,bbox in page.get_bboxlog():
        painted=fitz.Rect(bbox)
        need(not painted.intersects(gap),"paragraph_start_gap_paint_unresolved")
        if painted.intersects(band):
            need(kind in {"fill-text","stroke-text"},"paragraph_start_heading_paint_unresolved")
    pix=page.get_pixmap(matrix=fitz.Matrix(2,2),clip=gap,colorspace=fitz.csRGB,alpha=False)
    need(pix.width>0 and pix.height>0 and min(pix.samples)==255,"paragraph_start_gap_raster_unresolved")
    visible_ink_region(page,rect)
    return {"gap_top_pt":top,"gap_bottom_pt":rect.y0,"gap_height_pt":rect.y0-top,
            "first_body_heading_rect_pt":list(rect),"gap_paints":0,"gap_raster_all_white":True}


def diagnose(docx, pdf, *, docx_sha256, pdf_sha256):
    result={"protocol":"toc_paragraph_start_diagnostic_v1","status":"hold","strict_status":None,
            "diagnostic_only":True,"native_verified":False,"submission_ready":False,
            "native_observer_authenticated":False,"rows":[],"findings":[]}
    try:
        need(isinstance(docx_sha256,str) and HASH.fullmatch(docx_sha256)
             and isinstance(pdf_sha256,str) and HASH.fullmatch(pdf_sha256),"paragraph_start_artifact_hash_mismatch")
        raw_docx,raw_pdf=_bytes(docx),_bytes(pdf)
        result.update(docx_sha256=sha256(raw_docx).hexdigest(),pdf_sha256=sha256(raw_pdf).hexdigest())
        need(result["docx_sha256"]==docx_sha256 and result["pdf_sha256"]==pdf_sha256,"paragraph_start_artifact_hash_mismatch")
        strict=audit_toc_folios(docx,pdf)
        result["strict_status"]=strict["status"]
        result["strict_findings"]=strict["findings"]
        need(strict.get("docx_sha256")==docx_sha256 and strict.get("pdf_sha256")==pdf_sha256,
             "paragraph_start_artifact_hash_mismatch")
        rows=strict["rows"]
        need(rows,"paragraph_start_strict_scope_unresolved")
        if strict["status"]=="verified":
            result["rows"]=[{"anchor":r["anchor"],"point_kind":"text_box","target_physical_page":r["target_physical_page"]} for r in rows]
            result["status"]="strict_text_box_only"
        else:
            # Every strict failure must be precisely the point-in-text-box
            # condition; the original failure remains in the report.
            held={r["anchor"] for r in rows if r.get("status")=="hold"}
            need(strict["status"]=="hold" and held and
                 len(strict["findings"])==len(held) and all(f.get("code")==GOTO_FAILURE for f in strict["findings"])
                 and {f.get("anchor") for f in strict["findings"]}==held,"paragraph_start_strict_scope_unresolved")
            doc=Document(BytesIO(raw_docx)); contracts=strict["section_contracts"]
            scopes={s["scope_id"]:s for s in strict["toc_scope_bindings"]}
            used_by_scope=defaultdict(set); used_links=set(); page_sections={}
            reader=PdfReader(BytesIO(raw_pdf),strict=True)
            page_refs=[page.indirect_reference for page in reader.pages]
            need(all(isinstance(ref,IndirectObject) for ref in page_refs)
                 and len({(ref.idnum,ref.generation) for ref in page_refs})==len(page_refs),
                 "paragraph_start_annotation_unresolved")
            with fitz.open(stream=raw_pdf,filetype="pdf") as f:
                require_print_frames(f,raw_pdf,contracts=contracts)
                for r in rows:
                    origin=r["source_physical_page"]-1; target=r["target_physical_page"]-1
                    scope=r["toc_scope"]["scope_id"]; contract=contracts[r["source_section_index"]]
                    candidates=printed_rows(f,r["title"],contract,scopes[scope]["regions"])
                    need(len(candidates)==1,"paragraph_start_row_unresolved")
                    observed,rect,words,printed=candidates[0]
                    need(observed==origin and rect==r["source_rect"] and printed==r["printed_folio"]
                         and (origin,tuple(rect)) not in used_by_scope[scope],"paragraph_start_row_unresolved")
                    used_by_scope[scope].add((origin,tuple(rect)))
                    links=[(i,l) for i,l in enumerate(f[origin].get_links())
                           if any(_inside(l["from"],_mid(w)) for w in words)]
                    need(len(links)==1,"paragraph_start_annotation_unresolved")
                    i,link=links[0]
                    need((origin,i) not in used_links and all(_inside(link["from"],_mid(w)) for w in words)
                         and all(w in words for w in f[origin].get_text("words") if _inside(link["from"],_mid(w))),
                         "paragraph_start_annotation_coverage_unresolved")
                    used_links.add((origin,i))
                    point=_xyz(reader,f,origin,target,link)
                    info={"anchor":r["anchor"],"target_physical_page":target+1,"point_pt":point,
                          "source_paragraph":r["target_paragraph"],"point_kind":"text_box"}
                    if r["anchor"] in held:
                        need(not _inside(r["target_rect"],point),"paragraph_start_strict_point_disagreement")
                        geo=_source_geometry(doc,r)
                        info.update(geo); info.update(_gap(f[target],reader.pages[target],r,geo,point))
                        info["point_kind"]="paragraph_start"
                    else:
                        need(_inside(r["target_rect"],point),"paragraph_start_strict_point_disagreement")
                    tc=contracts[r["target_section_index"]]; footer_y=f[target].rect.height-tc["bottom_margin_pt"]
                    footer=[w[4] for w in f[target].get_text("words") if w[1]>=footer_y]
                    need(len(footer)==1 and folio(footer[0]) and printed==r["cached_folio"]==footer[0],
                         "paragraph_start_folio_unresolved")
                    fmt=r["target_footer_contract"]["number_format"]
                    need((fmt=="decimal" and footer[0].isdigit()) or (fmt=="upperRoman" and footer[0].isupper())
                         or (fmt=="lowerRoman" and footer[0].islower()),"paragraph_start_folio_unresolved")
                    visible_ink_region(f[target],(0,footer_y,f[target].rect.width,f[target].rect.height))
                    for page_index,section_index in ((origin,r["source_section_index"]),(target,r["target_section_index"])):
                        need(page_index not in page_sections or page_sections[page_index]==section_index,
                             "paragraph_start_section_order_unresolved")
                        page_sections[page_index]=section_index
                    info["printed_folio"]=printed; info["target_footer"]=footer[0]
                    result["rows"].append(info)
                need(not scope_coverage(f,scopes,used_by_scope,used_links,contracts),"paragraph_start_scope_coverage_unresolved")
                ordered=[v for _,v in sorted(page_sections.items())]
                need(ordered==sorted(ordered),"paragraph_start_section_order_unresolved")
            result["status"]="paragraph_start_consistent_diagnostic_only"
        need(_bytes(docx)==raw_docx and _bytes(pdf)==raw_pdf,"paragraph_start_artifact_hash_mismatch")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, ArithmeticError, IndexError,
            PyPdfError, etree.XMLSyntaxError) as exc:
        result["status"]="hold"
        result["rows"]=[]
        result["findings"].append({"code":str(exc) if isinstance(exc,Unresolved) else "paragraph_start_artifact_unresolved"})
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docx",type=Path,required=True)
    parser.add_argument("--pdf",type=Path,required=True)
    parser.add_argument("--docx-sha256",required=True)
    parser.add_argument("--pdf-sha256",required=True)
    args=parser.parse_args()
    report=diagnose(args.docx,args.pdf,docx_sha256=args.docx_sha256,pdf_sha256=args.pdf_sha256)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report["status"]!="hold" else 2


if __name__=="__main__":
    raise SystemExit(main())
