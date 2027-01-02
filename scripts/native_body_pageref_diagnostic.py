"""Read-only, hash-bound saved body PAGEREF versus PDF extraction diagnostic.

The caller declares the export revision. Hash equality cannot authenticate
the exporter, independently establish the source of a PDF, or authorize a
cache write. All native, editor and release flags remain false.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from unicodedata import normalize
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
import fitz
from lxml import etree as ET

from native_toc_cache_diagnostic import (
    _standalone_bytes, _check_nested_consumers, _literal_body_range,
    _run_payload, parse,
)
from native_toc_folio_gate import (
    W, ancestor, body_word_bands, folio, need, page_geometry_matches,
    require_print_frames, section_contracts, section_map, target_footer_contract,
    text_of, visible_ink_region,
)
from post_native_bookmark_candidate import structural_heading_target
from saved_docx_guard import check_literal_defaults, check_literal_paragraph, inspect_structure
from toc_refresh import collect_field_ranges


def digest(raw):
    return sha256(raw).hexdigest()


def compact(value):
    # Only canonical Unicode and whitespace normalization for extraction
    # matching. Preserve the original XML and PDF strings in the report.
    return "".join(normalize("NFC", value).split())


def locate(doc, path):
    matches = doc._element.xpath(path)
    need(len(matches) == 1, "pageref_locator_unresolved")
    return matches[0]


def source_context(doc, row, roots, styles):
    """Bind one complete direct-body complex field and its literal context."""
    node = locate(doc, row["source_field_xpath"])
    frame = [f for f in roots if f["begin"] is node and f["opcode"] == "PAGEREF"]
    need(len(frame) == 1 and row["field_kind"] == "complex"
         and row["target_status"] == "bound" and row["hyperlink_switch"]
         and folio(row["cache"]), "pageref_source_unsupported")
    f = frame[0]
    p = ancestor(node, "p")
    target = locate(doc, row["target_paragraph_xpath"])
    body = doc._element.body
    need(p is not None and p.getparent() is body and target.getparent() is body
         and p is not target, "pageref_direct_body_required")
    check_literal_paragraph(p, styles)
    check_literal_paragraph(target, styles)
    need(structural_heading_target({"node":target}, styles), "pageref_target_not_heading")
    need(not any(n.tag not in {W+"pPr", W+"r"} for n in p), "pageref_source_paragraph_shape")
    # A single plain empty run with properties can appear in a native save.
    # It is inert for this read-only observation, never a write authorization.
    tokens = []
    for run in p.findall(W+"r"):
        if len(run) == 0 or (len(run) == 1 and run[0].tag == W+"rPr"):
            continue
        tokens.extend(_run_payload(run))
    begin, sep, end = f["begin"], f["separator"], f["end"]
    for tok, typ in ((begin,"begin"),(sep,"separate"),(end,"end")):
        need(tok in tokens and tok.get(W+"fldCharType") == typ
             and set(tok.attrib) <= {W+"fldCharType",W+"fldLock",W+"dirty"}
             and all(tok.get(W+k,"0").casefold() in {"0","false","off"} for k in ("fldLock","dirty"))
             and not len(tok), "pageref_field_marker_unresolved")
    a,b,c = (tokens.index(t) for t in (begin,sep,end))
    need(a<b<c and tokens[a+1:b]==f["instruction_nodes"], "pageref_instruction_unresolved")
    def literal(items):
        need(all(t.tag in {W+"t",W+"lastRenderedPageBreak"} for t in items),
             "pageref_nonliteral_context")
        return "".join(t.text or "" for t in items if t.tag==W+"t")
    before, cached, after = literal(tokens[:a]), literal(tokens[b+1:c]), literal(tokens[c+1:])
    need(cached==row["cache"] and bool(re.search(r"[^\W\d_]",before+after)), "pageref_context_unresolved")
    starts=[n for n in target.findall(W+"bookmarkStart") if n.get(W+"name")==row["anchor"]]
    need(len(starts)==1,"pageref_target_bookmark_unresolved")
    ends=[n for n in target.findall(W+"bookmarkEnd") if n.get(W+"id")==starts[0].get(W+"id")]
    need(len(ends)==1,"pageref_target_bookmark_unresolved")
    range_info={}
    _literal_body_range(range_info,target,starts[0],ends[0])
    need(range_info["target_covers_paragraph_text"],"pageref_partial_target")
    title=text_of(target)
    # Scan the complete source package's paragraphs below, not only headings,
    # to reject duplicates even when a second paragraph is not styled as one.
    return p,target,before,after,title


def char_centers(page, rectangle):
    """Character geometry is independent of PDF word segmentation."""
    coords=[]
    box=fitz.Rect(rectangle)
    for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines",[]):
            for span in line["spans"]:
                for c in span["chars"]:
                    r=fitz.Rect(c["bbox"])
                    center=(r.tl+r.br)/2
                    if box.contains(center) and not c["c"].isspace():
                        need(tuple(line["dir"]) == (1,0) and line["wmode"]==0
                             and all(math.isfinite(v) for v in r) and not r.is_empty,
                             "pageref_pdf_character_geometry")
                        coords.append((center,c["c"]))
    coords.sort(key=lambda pair:pair[0].x)
    return coords


def ink_observation(page, rect):
    try:
        visible_ink_region(page,rect)
        return {"status":"mechanically_observed"}
    except ValueError as e:
        return {"status":"hold","reason":str(e)}


def compare_row(pdf, contracts, parts, row, context, source_lines, bands):
    p,target,pre,suf,title,source_section,target_section = context
    before,after=compact(pre),compact(suf)
    regex=re.compile(re.escape(before)+r"(.+?)"+re.escape(after))
    def value(text):
        m=regex.fullmatch(text)
        return m[1] if m and folio(m[1]) else None
    unique=[line for line in source_lines if value(line) is not None]
    need(unique==[compact(pre+row["cache"]+suf)],"pageref_source_context_ambiguous")
    need(source_lines.count(compact(title))==1,"pageref_source_title_ambiguous")
    origins=[(i,rect,text,value(text)) for i,rect,text in bands if value(text) is not None]
    targets=[(i,rect) for i,rect,text in bands if text==compact(title)]
    need(len(origins)==1,"pageref_rendered_context_unresolved")
    need(len(targets)==1,"pageref_rendered_title_unresolved")
    i,rect,line,rendered=origins[0]
    j,trect=targets[0]
    for physical,bbox,section in ((i,rect,source_section),(j,trect,target_section)):
        page=pdf[physical];contract=contracts[section]
        need(page_geometry_matches(page,contract)
             and bbox[1]>=contract["top_margin_pt"]
             and bbox[3]<=page.rect.height-contract["bottom_margin_pt"],
             "pageref_sheet_section_mismatch")
    result=dict(anchor=row["anchor"],source_field_xpath=row["source_field_xpath"],
                target_paragraph_xpath=row["target_paragraph_xpath"],
                saved_cache=row["cache"],rendered_result=rendered,
                cache_comparison="same" if row["cache"]==rendered else "different",
                source_physical_page=i+1,target_physical_page=j+1,
                source_rect=rect,target_rect=trect,
                target_visible_footer=None,footer_status="hold",link_status="hold",
                source_ink=ink_observation(pdf[i],rect),target_ink=ink_observation(pdf[j],trect))
    result["visibility_comparison"] = ("mechanically_observed" if
        result["source_ink"]["status"] == result["target_ink"]["status"] == "mechanically_observed" else "hold")
    result["target_section_geometry"] = {k:contracts[target_section][k] for k in
        ("section_index","page_size_pt","bottom_margin_pt","footer_distance_pt")}
    try:
        chars=char_centers(pdf[i],rect)
        need("".join(c for _,c in chars)==line,"pageref_pdf_character_text_unresolved")
        selected=chars[len(before):len(before)+len(rendered)]
        need(len(selected)==len(rendered),"pageref_pdf_result_character_unresolved")
        hits=[a for a in pdf[i].get_links() if any(fitz.Rect(a["from"]).contains(c) for c,_ in selected)]
        need(hits and all(a["kind"]==fitz.LINK_GOTO and a["page"]==j
                          and isinstance(a.get("to"),fitz.Point) and all(math.isfinite(v) for v in a["to"])
                          for a in hits)
             and all(any(fitz.Rect(a["from"]).contains(c) for a in hits) for c,_ in selected),
             "pageref_result_goto_unresolved")
        result.update(link_status="same_target_page",
                      goto_points=[list(a["to"]) for a in hits],
                      all_gotos_inside_heading_rect=all(fitz.Rect(trect).contains(a["to"]) for a in hits))
    except ValueError as exc:
        result["link_reason"]=str(exc)
    try:
        contract=target_footer_contract(contracts[target_section],parts)
        page=pdf[j]
        bottom=contracts[target_section]["bottom_margin_pt"]
        words=[w for w in page.get_text("words") if w[1]>=page.rect.height-bottom]
        need(len(words)==1 and folio(words[0][4]),"pageref_visible_footer_unresolved")
        label=words[0][4];fmt=contract["number_format"]
        need((fmt=="decimal" and label.isdecimal()) or
             (fmt=="upperRoman" and label.isupper()) or
             (fmt=="lowerRoman" and label.islower()),"pageref_footer_format_unresolved")
        visible_ink_region(page,words[0][:4])
        result.update(target_visible_footer=label,
                      footer_status="matches_rendered_result" if label==rendered else "differs_from_rendered_result")
    except ValueError as exc:
        result["footer_reason"]=str(exc)
    return result


def inspect(source, pdf_path, *, docx_sha256, pdf_sha256,
            export_before_sha256, export_after_sha256):
    out=dict(protocol="saved_body_pageref_pdf_diagnostic_v1",status="hold",rows=[],findings=[],
             native_verified=False,native_live_update_pass=False,submission_ready=False,
             interactive_click_verified=False,cache_candidate_allowed=False,
             export_provenance_authenticated=False)
    try:
        source,pdf_path=Path(source),Path(pdf_path)
        need(not source.is_symlink() and not pdf_path.is_symlink()
             and source.is_file() and pdf_path.is_file(),"pageref_source_file_unresolved")
        raw,praw=source.read_bytes(),pdf_path.read_bytes()
        need(digest(raw)==docx_sha256==export_before_sha256==export_after_sha256
             and digest(praw)==pdf_sha256,"pageref_artifact_revision_sha_mismatch")
        out.update(docx_sha256=docx_sha256,pdf_sha256=pdf_sha256,
                   export_revision_claim="caller_declared_hashes_match")
        inv=_standalone_bytes(raw,docx_sha256,include_markup=False)
        out["write_restriction_markers"]=inv["write_restriction_markers"]
        rows=[r for r in inv["references"] if r["opcode"]=="PAGEREF"]
        need(rows,"pageref_no_standalone_fields")
        doc=Document(BytesIO(raw));body=doc._element.body
        roots,errors=collect_field_ranges(doc);need(not errors,"pageref_malformed_fields")
        _check_nested_consumers(body,roots)
        styles={s.style_id:s for s in doc.styles}
        ids=[s.get(W+"styleId") for s in doc.styles.element.findall(W+"style")]
        need(all(ids) and len(ids)==len(set(ids)),"pageref_style_ids_unresolved")
        check_literal_defaults(doc.styles.element,styles)
        mapping=section_map(doc);contracts=section_contracts(doc)
        # A duplicate in any package story is a hold, including a different
        # heading with the same normalized label. No selected substring.
        lines=[];parts={}
        with ZipFile(BytesIO(raw)) as z:
            inspect_structure(z)
            settings=parse(z.read("word/settings.xml"))
            protection=settings.findall(W+"documentProtection")
            # Report the declaration only; a disabled marker does not remove
            # a pre-existing write-boundary guard or confer permission.
            if not protection and "documentProtection" not in inv["write_restriction_markers"]:
                out["document_protection_declaration"]="absent"
            elif len(protection)==1 and not len(protection[0]) and not (protection[0].text or "").strip():
                value=protection[0].get(W+"enforcement","").casefold()
                out["document_protection_declaration"]=(
                    "explicitly_inactive_marker" if value in {"0","false","off"}
                    else "explicitly_active_marker" if value in {"1","true","on"}
                    else "unresolved_marker")
            else:
                out["document_protection_declaration"]="unresolved_marker"
            for name in z.namelist():
                if name.startswith("word/") and name.endswith(".xml"):
                    root=parse(z.read(name))
                    lines.extend(compact(text_of(p)) for p in root.iter(W+"p"))
                    if root.tag==W+"ftr":parts[name]=root
        with fitz.open(stream=praw,filetype="pdf") as pdf:
            require_print_frames(pdf,praw,contracts=contracts)
            # Search the whole physical sheet, including headers/footers.
            # A duplicate outside the desired section must not disappear
            # merely because it is outside a selected body margin.
            bands=[]
            for i,page in enumerate(pdf):
                for words,rect in body_word_bands(page,{"top_margin_pt":0,"bottom_margin_pt":0}):
                    bands.append((i,rect,compact("".join(w[4] for w in words))))
            for row in rows:
                context=source_context(doc,row,roots,styles)
                p,target,*_=context
                out["rows"].append(compare_row(pdf,contracts,parts,row,(*context,mapping[p],mapping[target]),lines,bands))
        need(source.read_bytes()==raw and pdf_path.read_bytes()==praw,"pageref_artifact_changed_during_read")
        out["status"]="diagnostic_only"
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,IndexError,BadZipFile,PackageNotFoundError,ET.XMLSyntaxError) as exc:
        out["rows"]=[]
        out["findings"].append(str(exc))
    return out


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source");cli.add_argument("pdf")
    for key in ("docx-sha256","pdf-sha256","export-before-sha256","export-after-sha256"):
        cli.add_argument("--"+key,required=True)
    args=vars(cli.parse_args());source,pdf=args.pop("source"),args.pop("pdf")
    result=inspect(source,pdf,**args)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result["status"]=="diagnostic_only" else 2


if __name__=="__main__":
    raise SystemExit(main())
