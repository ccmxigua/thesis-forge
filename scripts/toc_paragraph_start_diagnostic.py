"""Read-only, bounded /XYZ paragraph-start observations, not a native gate.

A PDF destination encodes a location, not its semantic bookmark identity.
Even an exact page-start correspondence is only a diagnostic, never a
substitute for the unchanged strict TOC folio or native-click requirements.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import colorsys
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from unicodedata import bidirectional, normalize

import fitz
from docx import Document
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, IndirectObject, NameObject, NumberObject
from lxml import etree

from native_toc_folio_gate import (
    W, Unresolved, _trace_chars, audit_toc_folios, compact, folio, need,
    printed_rows, require_print_frames, scope_coverage, visible_ink_region,
)


HASH = re.compile(r"[0-9a-f]{64}")
MAX_ARTIFACT_BYTES = 128 * 1024 * 1024
GOTO_FAILURE = "toc_pdf_goto_target_unresolved"


ARTIFACT_UNRESOLVED = "paragraph_start_artifact_unresolved"
IDENTITY_CHANGED = "paragraph_start_artifact_identity_changed"


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)


def _file_identity(info):
    return _identity(info) + (info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _authorized_path(path):
    """Recognize only the two installed macOS root-owned system aliases.

    Do not call resolve() on an arbitrary user path. No user-created symlink
    is admitted, and a traversal component cannot be normalized away.
    """
    original=Path(path)
    need(".." not in original.parts,ARTIFACT_UNRESOLVED)
    if not original.is_absolute(): original=Path.cwd()/original
    parts=original.parts
    need(original.anchor=="/" and 1<len(parts)<=128 and parts[1] not in {"dev","proc","sys"},ARTIFACT_UNRESOLVED)
    canonical=original; alias_signature=None
    if sys.platform=="darwin" and parts[1] in {"var","tmp"}:
        name=parts[1]; alias=Path("/")/name; info=alias.lstat()
        if stat.S_ISLNK(info.st_mode):
            target=Path("/private")/name; dest=os.readlink(alias)
            need(info.st_uid==0 and dest in {f"private/{name}",str(target)},ARTIFACT_UNRESOLVED)
            parent_info=target.parent.lstat(); target_info=target.lstat()
            need(stat.S_ISDIR(parent_info.st_mode) and parent_info.st_uid==0 and not parent_info.st_mode&0o022
                 and stat.S_ISDIR(target_info.st_mode) and target_info.st_uid==0
                 and (not target_info.st_mode&0o022 or name=="tmp" and bool(target_info.st_mode&stat.S_ISVTX)),ARTIFACT_UNRESOLVED)
            alias_signature=(_identity(info),dest,_identity(parent_info),_identity(target_info))
            canonical=target.joinpath(*parts[2:])
    return original,canonical,alias_signature


@dataclass(frozen=True)
class _ArtifactSnapshot:
    original: Path
    path: Path
    alias: tuple | None
    directories: tuple
    identity: tuple
    raw: bytes
    fd: int

    def strict_path(self):
        # /dev/fd opens a duplicate of the exact held file on Darwin and
        # Linux. Verify its opened identity independently; never send the
        # original mutable name to the unchanged strict audit.
        name=Path("/dev/fd")/str(self.fd)
        duplicate=os.open(name,os.O_RDONLY|os.O_NONBLOCK)
        try:
            need(_file_identity(os.fstat(duplicate))==self.identity,IDENTITY_CHANGED)
        finally: os.close(duplicate)
        os.lseek(self.fd,0,os.SEEK_SET)
        return name


@contextmanager
def _snapshot(path):
    original,canonical,alias=_authorized_path(path)
    need(os.open in os.supports_dir_fd and all(hasattr(os,key) for key in ("O_NOFOLLOW","O_DIRECTORY","O_NONBLOCK")),ARTIFACT_UNRESOLVED)
    dir_flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    opened=[]; dirs=[]
    try:
        parent=os.open("/",dir_flags); opened.append(parent); dirs.append(_identity(os.fstat(parent)))
        for part in canonical.parts[1:-1]:
            parent=os.open(part,dir_flags,dir_fd=parent); opened.append(parent); dirs.append(_identity(os.fstat(parent)))
        fd=os.open(canonical.parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent); opened.append(fd)
        info=os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and 0<info.st_size<=MAX_ARTIFACT_BYTES,ARTIFACT_UNRESOLVED)
        bound=_file_identity(info); chunks=[]; total=0
        while True:
            chunk=os.read(fd,min(1024*1024,MAX_ARTIFACT_BYTES-total+1))
            if not chunk: break
            chunks.append(chunk); total+=len(chunk); need(total<=MAX_ARTIFACT_BYTES,ARTIFACT_UNRESOLVED)
        raw=b"".join(chunks)
        need(total==info.st_size and _file_identity(os.fstat(fd))==bound,IDENTITY_CHANGED)
        # Revalidate the authorized system alias itself, in addition to the
        # descriptor chain; an ordinary name can never become an alias.
        need(_authorized_path(original)==(original,canonical,alias),IDENTITY_CHANGED)
        yield _ArtifactSnapshot(original,canonical,alias,tuple(dirs),bound,raw,fd)
    finally:
        for handle in reversed(opened): os.close(handle)


def _confirm_snapshot(snapshot):
    """Detect same-byte file/directory substitution, redirect, or mutation."""
    try:
        need(_file_identity(os.fstat(snapshot.fd))==snapshot.identity,IDENTITY_CHANGED)
        with _snapshot(snapshot.original) as current:
            need((current.path,current.alias,current.directories,current.identity,current.raw)==
                 (snapshot.path,snapshot.alias,snapshot.directories,snapshot.identity,snapshot.raw),IDENTITY_CHANGED)
    except (OSError,Unresolved):
        raise Unresolved(IDENTITY_CHANGED) from None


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


def _theme_color(doc, element, cached, code):
    """Narrow Word theme accent with a direct RGB base and optional HSL shade.

    The one-channel rounding allowance is a consistency bound, not an
    implementation of every theme transform, alias or color-management mode.
    """
    name=element.get(W+"themeColor")
    if name is None:
        need(W+"themeShade" not in element.attrib and W+"themeTint" not in element.attrib,code)
        return {"kind":"explicit_rgb"}
    accents={f"accent{i}" for i in range(1,7)}
    need(name in accents and W+"themeTint" not in element.attrib,code)
    mapping=_only_one(doc.settings.element,"clrSchemeMapping",code)
    if mapping is not None:
        _leaf(mapping,accents|{"bg1","t1","bg2","t2","hyperlink","followedHyperlink"},code)
        need(mapping.get(W+name,name)==name,code)
    refs=[r for r in doc.part.rels.values() if r.reltype.endswith("/theme")]
    need(len(refs)==1 and not refs[0].is_external,code)
    part=refs[0].target_part; raw=part.blob
    need(str(part.partname).startswith("/word/theme/") and 0<len(raw)<=1024*1024,code)
    A="{http://schemas.openxmlformats.org/drawingml/2006/main}"
    root=etree.fromstring(raw,etree.XMLParser(resolve_entities=False,no_network=True))
    need(root.tag==A+"theme",code)
    elements=root.findall(A+"themeElements"); need(len(elements)==1,code)
    schemes=elements[0].findall(A+"clrScheme"); need(len(schemes)==1,code)
    colors=schemes[0].findall(A+name)
    need(len(colors)==1 and len(colors[0])==1 and not colors[0].attrib,code)
    value=colors[0][0]
    need(value.tag==A+"srgbClr" and not len(value) and set(value.attrib)=={"val"}
         and re.fullmatch(r"[0-9A-Fa-f]{6}",value.get("val","")) is not None,code)
    base=[int(value.get("val")[i:i+2],16) for i in (0,2,4)]
    shade=element.get(W+"themeShade", "FF")
    # MS-OI29500 17.3.2.6(a): shade in the HSL luminance channel, not RGB multiplication.
    h,l,s=colorsys.rgb_to_hls(*(v/255 for v in base))
    shaded=[round(v*255) for v in colorsys.hls_to_rgb(h,l*int(shade,16)/255,s)]
    need(all(abs(a-b)<=1 for a,b in zip(cached,shaded,strict=True)),code)
    return {"kind":"theme_accent_hsl_shade_consistent","accent":name,"base_rgb":base,
            "shade_hex":shade,"rounded_hsl_shade_rgb":shaded,"rounding_tolerance_per_channel":1}


def _font_geometry(doc, layers, code):
    """Only the supported theme/run subset; bind declared color and size."""
    color = size = size_cs = color_binding = None
    for _, props in layers:
        need(not props.attrib and len({n.tag for n in props})==len(props)
             and all(n.tag in {W+"rFonts",W+"b",W+"bCs",W+"color",W+"sz",W+"szCs",W+"lang"} for n in props),code)
        for n in props:
            if n.tag==W+"rFonts":
                themes={"asciiTheme":"HAnsi","hAnsiTheme":"HAnsi","eastAsiaTheme":"EastAsia","cstheme":"Bidi"}
                _leaf(n,set(themes),code)
                need(n.attrib and all(n.get(W+key) in {"major"+suffix,"minor"+suffix}
                                     for key,suffix in themes.items() if W+key in n.attrib),code)
            elif n.tag==W+"color":
                _leaf(n,{"val","themeColor","themeShade","themeTint"},code)
                value=n.get(W+"val","")
                need(re.fullmatch(r"[0-9A-Fa-f]{6}",value) is not None,code)
                for key in ("themeShade","themeTint"):
                    if W+key in n.attrib: need(re.fullmatch(r"[0-9A-Fa-f]{2}",n.get(W+key)) is not None,code)
                need(not (W+"themeShade" in n.attrib and W+"themeTint" in n.attrib),code)
                if W+"themeColor" in n.attrib:
                    need(n.get(W+"themeColor") in {"dark1","light1","dark2","light2","accent1","accent2","accent3","accent4","accent5","accent6","hyperlink","followedHyperlink","background1","text1","background2","text2"},code)
                declared=[int(value[i:i+2],16) for i in (0,2,4)]
                binding=_theme_color(doc,n,declared,code)
                if color is None: color=declared; color_binding=binding
            elif n.tag in {W+"sz",W+"szCs"}:
                _leaf(n,{"val"},code)
                value=_twips(n.get(W+"val"),code)/2
                need(8 <= value <= 36,code)
                if n.tag==W+"sz" and size is None: size=value
                if n.tag==W+"szCs" and size_cs is None: size_cs=value
            elif n.tag==W+"lang":
                _leaf(n,{"val","eastAsia","bidi"},code)
                need(all(re.fullmatch(r"[A-Za-z0-9-]{2,35}",v) is not None for v in n.attrib.values()),code)
            else:
                _leaf(n,{"val"},code)
                need(n.get(W+"val","true") in {"1","true","on","0","false","off"},code)
    need(color is not None and max(255-v for v in color)>=72 and size is not None and size_cs==size,code)
    return {"source_heading_color_rgb":color,"source_heading_size_pt":size,"source_heading_color_binding":color_binding}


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
    title=compact(row["title"])
    need(not any(bidirectional(c) in {"R","AL","AN","RLE","RLO","RLI","LRE","LRO","LRI","FSI","PDI","PDF","BN"}
                 for c in row["title"]),code)
    occurrences=[n for n in body.iter(W+"p") if compact("".join(
        t.text or "" for t in n.iter(W+"t")))==title]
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
    _leaf(start,{"id","name"},code); _leaf(ends[0],{"id"},code)
    need(set(start.attrib)=={W+"id",W+"name"} and set(ends[0].attrib)=={W+"id"},code)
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
    sid = styled.get(W+"val"); seen = set(); pprs = []; rprs = []
    while sid:
        need(sid not in seen and len(seen) < 32, code); seen.add(sid)
        found = [s for s in styles.findall(W+"style") if s.get(W+"styleId") == sid]
        need(len(found) == 1 and found[0].get(W+"type") == "paragraph", code)
        style = found[0]
        props = _only_one(style, "pPr", code)
        if props is not None: pprs.append((sid,props))
        run_props=_only_one(style,"rPr",code)
        if run_props is not None: rprs.append((sid,run_props))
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
    run_default=_only_one(defaults,"rPrDefault",code)
    need(run_default is not None,code)
    default_run_props=_only_one(run_default,"rPr",code)
    need(default_run_props is not None,code)
    rprs.append(("docDefaults",default_run_props))
    font=_font_geometry(doc,rprs,code)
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
            "source_page_break_before":True,**font}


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
    need(l<r and b<t and pdf[origin].rect.contains(fitz.Rect(source_rect))
         and all(abs(a-b)<=.02 for a,b in zip(source_rect,link["from"],strict=True)),code)
    need(link["kind"]==fitz.LINK_GOTO and link.get("page")==target and isinstance(link.get("to"),fitz.Point)
         and all(abs(a-b)<=.02 for a,b in zip((x,y),link["to"],strict=True)),code)
    return [x,y]


def _inside(box,point):
    return all(box[i]<=point[i]<=box[i+2] for i in (0,1))


def _mid(word):
    return [(word[0]+word[2])/2,(word[1]+word[3])/2]


def _row_box(doc, row, page, annotation, row_rect):
    code="paragraph_start_annotation_geometry_unresolved"
    sect=doc.sections[row["source_section_index"]]._sectPr
    margins=_only_one(sect,"pgMar",code)
    need(margins is not None,code)
    _leaf(margins,{"top","left","right","bottom","header","footer","gutter"},code)
    need(_twips(margins.get(W+"gutter","0"),code)==0,code)
    left=_twips(margins.get(W+"left"),code)/20
    right=page.rect.width-_twips(margins.get(W+"right"),code)/20
    cols=_only_one(sect,"cols",code)
    if cols is not None:
        _leaf(cols,{"num","space"},code); need(cols.get(W+"num","1")=="1",code)
    row_box=fitz.Rect(row_rect); link_box=fitz.Rect(annotation["from"])
    extra=max(3.,row_box.height)+.25
    need(page.rect.contains(link_box) and left>3 and right>left
         and left-3<=link_box.x0<=row_box.x0+.5 and row_box.x1-.5<=link_box.x1<=right+3
         and row_box.y0-extra<=link_box.y0<=row_box.y0+.5
         and row_box.y1-.5<=link_box.y1<=row_box.y1+extra,code)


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
    trace_sizes=[]; trace_colors=[]
    for span in page.get_texttrace():
        for _,_,bounds,_ in _trace_chars(span):
            if not bounds.intersects(band):continue
            need(rect.contains(fitz.Point(*_mid(bounds))) and span.get("type") in (0,1)
                 and span.get("opacity",0)>=.99,code)
            size=span.get("size"); color=span.get("color")
            need(isinstance(size,(int,float)) and math.isfinite(size)
                 and abs(size-geometry["source_heading_size_pt"])<=.25 and isinstance(color,tuple)
                 and len(color) in (1,3) and all(math.isfinite(c) and 0<=c<=1 for c in color),
                 "paragraph_start_heading_font_unresolved")
            rgb=[round(c*255) for c in (color*3 if len(color)==1 else color)]
            need(all(abs(a-b)<=1 for a,b in zip(rgb,geometry["source_heading_color_rgb"],strict=True)),
                 "paragraph_start_heading_font_unresolved")
            trace_sizes.append(size); trace_colors.append(tuple(rgb))
    need(trace_sizes, "paragraph_start_heading_font_unresolved")
    for kind,bbox in page.get_bboxlog():
        painted=fitz.Rect(bbox)
        need(not painted.intersects(gap),"paragraph_start_gap_paint_unresolved")
        if painted.intersects(band):
            need(kind in {"fill-text","stroke-text"},"paragraph_start_heading_paint_unresolved")
    pix=page.get_pixmap(matrix=fitz.Matrix(2,2),clip=gap,colorspace=fitz.csRGB,alpha=False)
    need(pix.width>0 and pix.height>0 and min(pix.samples)==255,"paragraph_start_gap_raster_unresolved")
    visible_ink_region(page,rect)
    return {"gap_top_pt":top,"gap_bottom_pt":rect.y0,"gap_height_pt":rect.y0-top,
            "first_body_heading_rect_pt":list(rect),"gap_paints":0,"gap_raster_all_white":True,
            "observed_heading_sizes_pt":sorted(set(trace_sizes)),
            "observed_heading_colors_rgb":[list(rgb) for rgb in sorted(set(trace_colors))]}


def diagnose(docx, pdf, *, docx_sha256, pdf_sha256):
    result={"protocol":"toc_paragraph_start_diagnostic_v1","status":"hold","strict_status":None,
            "diagnostic_only":True,"native_verified":False,"submission_ready":False,
            "native_observer_authenticated":False,"rows":[],"findings":[]}
    stack=ExitStack()
    try:
        need(isinstance(docx_sha256,str) and HASH.fullmatch(docx_sha256)
             and isinstance(pdf_sha256,str) and HASH.fullmatch(pdf_sha256),"paragraph_start_artifact_hash_mismatch")
        doc_snapshot=stack.enter_context(_snapshot(docx)); pdf_snapshot=stack.enter_context(_snapshot(pdf))
        raw_docx,raw_pdf=doc_snapshot.raw,pdf_snapshot.raw
        result.update(docx_sha256=sha256(raw_docx).hexdigest(),pdf_sha256=sha256(raw_pdf).hexdigest())
        need(result["docx_sha256"]==docx_sha256 and result["pdf_sha256"]==pdf_sha256,"paragraph_start_artifact_hash_mismatch")
        strict=audit_toc_folios(doc_snapshot.strict_path(),pdf_snapshot.strict_path())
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
                    _row_box(doc,r,f[origin],link,rect)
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
        _confirm_snapshot(doc_snapshot); _confirm_snapshot(pdf_snapshot)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, ArithmeticError, IndexError,
            PyPdfError, etree.XMLSyntaxError) as exc:
        result["status"]="hold"
        result["rows"]=[]
        result["findings"].append({"code":str(exc) if isinstance(exc,Unresolved) else "paragraph_start_artifact_unresolved"})
    finally: stack.close()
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
