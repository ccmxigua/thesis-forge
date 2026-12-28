"""Bounded exploratory post-refresh TOC cache/link candidate (never native PASS).

Requires a frozen DOCX, its exact independently exported PDF, and a separately
provided page-map binding matching every rendered heading/printed footer.
Repairs are confined to one complex automatic TOC's nested HYPERLINK/PAGEREF
results, never page numbering, section geometry, school rules, or release
receipt logic. The next native whole-table refresh may overwrite the candidate.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import zlib
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

import fitz
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as E

from native_toc_folio_gate import (
    Unresolved, need, W, compact, folio, source_rows, scan_toc_stories,
    bind_pdf_scopes, target_footer_contract, printed_rows, page_geometry_matches, require_print_frames,
    visible_ink_region, rect_scope_relation, scope_coverage, anchor_from, exact_scope_text_matches,
)
from native_toc_refresh_audit import HYPERLINK, PAGEREF, ancestor
from toc_refresh import BLOCKED, collect_field_ranges, flatten_fields
from uno_toc_evidence import _inside
from semantic_contract import strict_json_loads
from mapped_text_source import has_binding
from saved_docx_guard import check_visibility

XMLNS={"w":W[1:-1]}
DOC="word/document.xml"

def digest(data):return hashlib.sha256(data).hexdigest()
def canonical(node):return E.tostring(node,method="c14n")
def parse(data):
    root=E.fromstring(data,E.XMLParser(resolve_entities=False,no_network=True))
    need(not root.getroottree().docinfo.doctype,"xml_doctype_unsupported")
    return root
def text(node):return "".join(n.text or "" for n in node.iter(W+"t"))
def checked_sha(raw,expected,code):
    need(isinstance(expected,str) and re.fullmatch(r"[a-f0-9]{64}",expected) and digest(raw)==expected,code)
def unlocked(node):
    for key in ("fldLock","dirty"):
        value=node.get(W+key,"0").casefold()
        need(value in {"0","false","off"},"locked_or_dirty_toc_field")
def evidence_binding(record,source_sha,pdf_sha,synthetic):
    keys={"protocol","source_docx_sha256","pdf_sha256","evidence_class","app","object_ref",
          "action","saved_reopened","independently_observed","reviewer_id","producer_id","rows"}
    need(isinstance(record,dict) and set(record)==keys,"page_map_receipt_schema_unresolved")
    need(record["protocol"]=="post_native_toc_page_map_binding_v1" and record["source_docx_sha256"]==source_sha
         and record["pdf_sha256"]==pdf_sha and record["action"]=="entire_table","page_map_source_receipt_mismatch")
    need(all(isinstance(record[k],str) and record[k].strip() for k in ("object_ref","reviewer_id","producer_id"))
         and record["reviewer_id"]!=record["producer_id"],"independent_observation_identity_unresolved")
    if synthetic:
        need(record["evidence_class"]=="synthetic_fixture" and record["app"]=="synthetic_fixture"
             and record["saved_reopened"] is False and record["independently_observed"] is False,
             "synthetic_proof_scope_unresolved")
    else:
        need(record["evidence_class"]=="native_pdf" and record["app"] in {"word_web","word_desktop","wps_web","wps_desktop"}
             and record["saved_reopened"] is True and record["independently_observed"] is True,
             "independent_native_pdf_binding_required")
    need(isinstance(record["rows"],list) and record["rows"],"page_map_rows_missing")
    for row in record["rows"]:
        need(isinstance(row,dict) and set(row)=={"anchor","heading","old_folio","physical_page","printed_footer"}
             and isinstance(row["physical_page"],int) and not isinstance(row["physical_page"],bool)
             and row["physical_page"]>=1 and all(isinstance(row[k],str) and row[k] for k in ("anchor","heading","old_folio","printed_footer"))
             and folio(row["old_folio"]) and folio(row["printed_footer"]),"page_map_row_schema_unresolved")
    need(len({r["anchor"] for r in record["rows"]})==len(record["rows"]),"page_map_anchor_duplicate")

def check_active_footer(root, styles):
    """Only an active target footer may supply a PAGE result for this operation."""
    from word_web_header_candidate import field_flag
    need(not any(True for _ in root.iter(W+"lock")), "cache_footer_control_locked")
    for control in root.iter(W+"fldSimple", W+"fldChar"):
        need(not field_flag(control, "fldLock") and not field_flag(control, "dirty"),
             "cache_footer_locked_or_dirty")
    check_visibility(root, styles)


def mechanical_map(doc,archive,pdf_raw,styles):
    # Reuse the existing structural scope and rendered body/folio analyzers.
    # The formal native gate remains unchanged. Here the old directory link
    # may deliberately be wrong; the map must be obtained from exact unique
    # BODY heading ink and target FOOTER ink, not from that broken link.
    rows,contracts=source_rows(doc,package=archive)
    need(rows and len({r["toc_scope"]["scope_id"] for r in rows})==1,"one_complete_toc_scope_required")
    parts={}
    for name in archive.namelist():
        if re.fullmatch(r"word/footer[0-9]+\.xml",name):
            part=parse(archive.read(name))
            need(part.tag==W+"ftr","invalid_footer_part")
            parts[name]=part
    need(pdf_raw.startswith(b"%PDF-"), "page_map_pdf_unresolved")
    with fitz.open(stream=pdf_raw,filetype="pdf") as pdf:
        need(pdf.is_pdf and not pdf.needs_pass and not pdf.is_repaired and len(pdf)>0,
             "page_map_pdf_unresolved")
        require_print_frames(pdf, pdf_raw, contracts=contracts, code="page_map_geometry_unresolved")
        checked_footers=set()
        scopes=bind_pdf_scopes(pdf,rows,contracts)
        used_rows=set(); used_by_scope=defaultdict(set); seen_links=set(); page_sections={}
        observed=[]
        for row in rows:
            origin_contract=contracts[row["source_section_index"]];target_contract=contracts[row["target_section_index"]]
            fc=target_footer_contract(target_contract,parts)
            for item in fc["footer_variants"].values():
                name=item["part"]
                if name not in checked_footers:
                    check_active_footer(parts[name], styles)
                    checked_footers.add(name)
            sid=row["toc_scope"]["scope_id"];scope=scopes[sid]
            candidates=printed_rows(pdf,row["title"],origin_contract,scope["regions"])
            need(len(candidates)==1,"map_printed_toc_row_ambiguous")
            origin,rect,words,printed=candidates[0]
            need(printed==row["cached_folio"],"pdf_toc_cache_mismatch")
            visible_ink_region(pdf[origin],rect)
            key=(origin,tuple(rect));need(key not in used_rows,"map_printed_toc_row_duplicate")
            used_rows.add(key);used_by_scope[sid].add(key)
            # Mark actual row-hit links as observed but do NOT use their page
            # destination to infer a printed footer or approve native links.
            for i,link in enumerate(pdf[origin].get_links()):
                if any(_inside(list(link["from"]),((w[0]+w[2])/2,(w[1]+w[3])/2),0) for w in words):
                    need((origin,i) not in seen_links,"map_toc_link_scope_ambiguous")
                    seen_links.add((origin,i))
            matches=[]
            for index,page in enumerate(pdf):
                compatible=[c for c in contracts if page_geometry_matches(page,c)]
                for match in exact_scope_text_matches(page,row["title"]):
                    box=match["rect"]
                    if not any(box[1]>=c["top_margin_pt"] and box[3]<=page.rect.height-c["bottom_margin_pt"] for c in compatible):
                        continue
                    relations=[rect_scope_relation(box,g) for v in scopes.values() for g in v["regions"] if g["physical_page"]==index+1]
                    need("crosses" not in relations,"map_target_crosses_toc_scope")
                    if "inside" not in relations:matches.append((index,box))
            need(len(matches)==1,"map_target_heading_unresolved")
            target,box=matches[0];page=pdf[target]
            top,bottom=target_contract["top_margin_pt"],target_contract["bottom_margin_pt"]
            need(page_geometry_matches(page,target_contract) and box[1]>=top and box[3]<=page.rect.height-bottom,
                 "map_target_heading_geometry_unresolved")
            for pos,sec in ((origin,row["source_section_index"]),(target,row["target_section_index"])):
                need(pos not in page_sections or page_sections[pos]==sec,"map_pdf_section_mapping_conflict")
                page_sections[pos]=sec
            visible_ink_region(page,box)
            band=(0,page.rect.height-bottom,page.rect.width,page.rect.height)
            foot=[w for w in page.get_text("words") if w[3]>band[1]]
            need(len(foot)==1 and foot[0][1]>=band[1] and folio(foot[0][4]),
                 "map_target_printed_footer_unresolved")
            visible_ink_region(page,band)
            value=foot[0][4];fmt=fc["number_format"]
            need((fmt=="decimal" and value.isdigit()) or (fmt=="upperRoman" and value.isupper()) or
                 (fmt=="lowerRoman" and value.islower()),"map_target_printed_footer_format_mismatch")
            observed.append(dict(anchor=row["anchor"],heading=row["title"],old_folio=row["cached_folio"],
                 physical_page=target+1,printed_footer=value))
        findings=scope_coverage(pdf,scopes,used_by_scope,seen_links,contracts)
        need(not findings,"map_rendered_toc_scope_incomplete:"+",".join(x["code"] for x in findings))
        order=[sec for _,sec in sorted(page_sections.items())]
        need(order==sorted(order),"map_pdf_section_order_conflict")
        need(not pdf.is_repaired,"page_map_pdf_unresolved")
    return rows,observed

def field_frames(doc):
    roots,malformed=collect_field_ranges(doc)
    frames=list(flatten_fields(roots));tocs=[f for f in frames if f["opcode"]=="TOC"]
    need(not malformed and len(tocs)==1,"one_complete_toc_scope_required")
    toc=tocs[0]
    need(toc["parent"] is None and toc["separator"] is not None and toc["end"] is not None
         and not toc["unsafe"] and not toc["simple_fields"],"toc_structure_unsupported")
    need(all(not f["unsafe"] and not f["simple_fields"] and f["parent_result"]
             and f["separator"] is not None and f["end"] is not None for f in flatten_fields(toc["children"])),
         "toc_child_structure_unsupported")
    for f in flatten_fields([toc]):
        for node in [f["begin"],f["separator"],f["end"]]:
            unlocked(node)
    return toc,frames

def payload(run):
    need(run.tag==W+"r" and len(run.findall(W+"rPr"))<=1,"toc_run_shape_unsupported")
    return [x for x in run if x.tag!=W+"rPr"]

def direct_control(frame,key,p):
    node=frame[key];run=node.getparent()
    need(run.getparent() is p and payload(run)==[node],"toc_field_control_shape_unsupported")
    return run

def inspect_nested_row(frame,toc,anchor):
    h=frame["parent"]
    need(frame["opcode"]=="PAGEREF" and not frame["children"] and h is not None and h["opcode"]=="HYPERLINK"
         and h["parent"] is toc and h["children"]==[frame] and anchor_from(PAGEREF,frame)==anchor
         and anchor_from(HYPERLINK,h)==anchor,"toc_nested_anchor_structure_unsupported")
    p=ancestor(h["begin"],"p")
    need(p is not None and p.getparent().tag in {W+"body",W+"sdtContent"},"toc_row_container_unsupported")
    controls={}
    for label,f in (("h",h),("p",frame)):
        for key in ("begin","separator","end"):controls[label+key]=direct_control(f,key,p)
    # Every native-generated field control & instruction is isolated in
    # its own run and bounded in this one row paragraph.
    rs=list(p)
    lo,hs,pb,ps,pe,he=[rs.index(controls[n]) for n in ("hbegin","hseparator","pbegin","pseparator","pend","hend")]
    need(lo<hs<pb<ps<pe and pe+1==he,"toc_nested_field_order_unsupported")
    for gap in (rs[lo+1:hs],rs[pb+1:ps]):
        need(gap and all(len(payload(r))==1 and payload(r)[0].tag==W+"instrText" for r in gap),
             "toc_field_instruction_run_unsupported")
    title_and_tab=rs[hs+1:pb]
    need(len(title_and_tab)>=2 and len(payload(title_and_tab[-1]))==1
         and payload(title_and_tab[-1])[0].tag==W+"tab","toc_title_tab_scope_unsupported")
    title_runs=title_and_tab[:-1];tab=title_and_tab[-1]
    need(all(payload(r) and all(t.tag==W+"t" for t in payload(r)) for r in title_runs),
         "toc_title_run_unsupported")
    cache_runs=rs[ps+1:pe]
    need(len(cache_runs)==1 and len(payload(cache_runs[0]))==1 and payload(cache_runs[0])[0].tag==W+"t"
         and not any(n.tag in BLOCKED or n.tag in {W+"vanish",W+"webHidden",W+"specVanish"} for r in rs[lo:he+1] for n in r.iter()),
         "toc_cache_run_unsupported")
    cache_node=payload(cache_runs[0])[0]
    need(cache_node.text and folio(cache_node.text),"toc_cache_not_exact_folio")
    return p,lo,he,title_runs,tab,rs[pb:pe+1],cache_node


def check_cache_source(archive, doc, toc):
    """Narrow the existing post-refresh writer. Leave all other entry guards intact."""
    from saved_docx_guard import check_cache_write_scope, check_style_defaults
    check_cache_write_scope(archive)
    styles = {s.style_id:s for s in doc.styles}
    need(len(styles) == len(doc.styles), "ambiguous_style_ids")
    check_style_defaults(doc.styles.element, styles)
    body = doc._element.body
    for ctrl in ("begin", "separator", "end"):
        p = ancestor(toc[ctrl], "p")
        need(p is not None, "cache_control_unbound")
        check_visible_cache_row(p, body, styles)
    return styles


def check_visible_cache_row(p, body, styles):
    owner = p.getparent()
    if owner is not body:
        block = owner.getparent()
        need(owner.tag == W+"sdtContent" and block is not None and block.tag == W+"sdt"
             and block.getparent() is body and block.findall(W+"sdtContent") == [owner]
             and len(block.findall(W+"sdtPr")) <= 1 and not has_binding(block)
             and not any(True for _ in block.iter(W+"lock")), "cache_control_unsupported")
    need(not has_binding(p) and not any(True for _ in p.iter(W+"lock")), "cache_control_unsupported")
    check_visibility(p, styles)


def replace_result_bytes(xml, edited, changes):
    """Locate only the bound text ends in the original stream, even for duplicate labels."""
    from xml.parsers import expat
    # This branch is entered after the DTD-free package and full field/row audits.
    # Byte offsets from the namespace-aware parser prevent matching a comment,
    # text of the same value elsewhere, or a sibling's cached number.
    text_nodes = list(edited.iter(W+"t"))
    lookup = {n:i for i,n in enumerate(text_nodes)}
    wanted = {lookup[n]:(old.encode("ascii"), n.text.encode("ascii")) for n,old in changes}
    need(len(wanted) == len(changes) and wanted, "cache_result_binding_unresolved")
    parser = expat.ParserCreate(namespace_separator="}")
    name = W[1:]+"t"
    count = 0
    active = None
    patches = []
    def start(tag, attrs):
        nonlocal active, count
        if tag == name:
            need(active is None, "cache_nested_text_unsupported")
            active = count
            count += 1
    def end(tag):
        nonlocal active
        if tag != name:
            return
        if active in wanted:
            old, new = wanted[active]
            hi = parser.CurrentByteIndex
            lo = hi - len(old)
            need(lo > 0 and xml[lo-1:hi] == b">"+old and xml[hi:hi+2] == b"</",
                 "cache_text_literal_unresolved")
            patches.append((lo, hi, new))
        active = None
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(xml, True)
    except (expat.ExpatError, LookupError, UnicodeError):
        raise Unresolved("cache_text_offsets_unresolved") from None
    need(count == len(text_nodes) and len(patches) == len(changes), "cache_text_offsets_unresolved")
    result = bytearray(xml)
    for lo,hi,new in reversed(patches):
        result[lo:hi] = new
    data = bytes(result)
    need(canonical(parse(data)) == canonical(edited), "cache_text_scope_unresolved")
    return data


def prepare_candidate(source,pdf,receipt,destination,*,expected_source_sha256,expected_pdf_sha256,
                      expected_receipt_sha256,mode="split_hyperlinks",synthetic_fixture=False):
    source,pdf,receipt,destination=map(Path,(source,pdf,receipt,destination));temporary=None
    result={"protocol":"post_native_toc_cache_candidate_v1","status":"hold","native_refresh_pass":False,
            "native_verified":False,"submission_ready":False,"native_observer_authenticated":False,
            "requires_new_native_rendering_and_review":True,"next_whole_toc_refresh_may_overwrite":True,
            "findings":[]}
    try:
        need(mode in {"cache_only","split_hyperlinks"},"unsupported_candidate_mode")
        need(destination.suffix.lower()==".docx" and not destination.exists() and not destination.is_symlink()
             and destination.resolve()!=source.resolve(),"destination_must_be_new")
        need(all(x.is_file() and not x.is_symlink() for x in (source,pdf,receipt)), "source_evidence_unresolved")
        raw,pdfraw,rraw=source.read_bytes(),pdf.read_bytes(),receipt.read_bytes()
        for data,d,code in ((raw,expected_source_sha256,"source_sha256_mismatch"),
                            (pdfraw,expected_pdf_sha256,"pdf_sha256_mismatch"),
                            (rraw,expected_receipt_sha256,"receipt_sha256_mismatch")):checked_sha(data,d,code)
        rec=strict_json_loads(rraw.decode("utf-8")); evidence_binding(rec,expected_source_sha256,
                  expected_pdf_sha256,synthetic_fixture)
        result["evidence_class"]=rec["evidence_class"]
        with ZipFile(BytesIO(raw)) as z:
            need(len(z.namelist())==len(set(z.namelist())) and z.testzip() is None
                 and sum(x.file_size for x in z.infolist())<=512*1024*1024,"source_zip_unresolved")
            need(not any(n.startswith("_xmlsignatures/") or n.lower().endswith("vbaproject.bin") for n in z.namelist()),
                 "signed_or_macro_package_unsupported")
            scan_toc_stories(z)
            original=parse(z.read(DOC));doc=Document(BytesIO(raw))
            need(canonical(doc._element)==canonical(original),"document_parse_structure_changed")
            toc,frames=field_frames(doc)
            styles = check_cache_source(z,doc,toc)
            rows,observed=mechanical_map(doc,z,pdfraw,styles)
            need(rec["rows"]==observed,"independent_page_map_rendered_mismatch")
            need(any(x["old_folio"]!=x["printed_footer"] for x in observed),"no_observed_cache_mismatch")
            instruction="".join(toc["instruction"])
            children=list(flatten_fields(toc["children"]))
            refs=[x for x in children if x["opcode"]=="PAGEREF"]
            need(len(refs)==len(rows) and len(children)==2*len(rows),"toc_nested_field_count_unresolved")
            need([anchor_from(PAGEREF,f) for f in refs]==[r["anchor"] for r in rows],"toc_row_anchor_order_unresolved")
            body = doc._element.body
            targets = {n.get(W+"name"):ancestor(n,"p") for n in body.iter(W+"bookmarkStart")}
            changes = []
            row_paths=[];changed=[];codes=[]
            for row,proof,f in zip(rows,observed,refs):
                anchor=row["anchor"]
                p,lo,he,title_runs,tab,pageruns,cache=inspect_nested_row(f,toc,anchor)
                path=p.getroottree().getpath(p)
                need(path==row["source_row"] and cache.text==proof["old_folio"],"toc_exact_row_binding_mismatch")
                check_visible_cache_row(p,body,styles)
                target = targets.get(anchor)
                need(target is not None, "cache_target_unbound")
                check_visibility(target,styles)
                old=copy.deepcopy(p)
                row_paths.append((path,old))
                codes.append("".join(f["instruction"]))
                if cache.text!=proof["printed_footer"]:
                    need(not len(cache), "cache_result_markup_unsupported")
                    changed.append(anchor)
                    changes.append((cache,cache.text))
                cache.text=proof["printed_footer"]
                if mode=="split_hyperlinks":
                    interval=list(p)[lo:he+1]
                    # Both wrappers target the same unique existing bookmark
                    # and retain every formatting-bearing title/PAGEREF run.
                    # Only old HYPERLINK field controls (not the TOC or
                    # PAGEREF) are replaced by two explicit link wrappers.
                    for n in interval:p.remove(n)
                    titlelink=E.Element(W+"hyperlink");titlelink.set(W+"anchor",anchor);titlelink.set(W+"history","1")
                    numlink=E.Element(W+"hyperlink");numlink.set(W+"anchor",anchor);numlink.set(W+"history","1")
                    for n in title_runs:titlelink.append(n)
                    for n in pageruns:numlink.append(n)
                    for i,n in enumerate((titlelink,tab,numlink)):p.insert(lo+i,n)
            # Reverse scoped row edits independently to ensure all non-TOC
            # body nodes, bookmarks, page sections, etc. are untouched.
            clone=copy.deepcopy(doc._element)
            if mode=="cache_only":
                # Reverse exactly the authorized result nodes. Replacing a
                # complete row can rebind its local namespace-prefix alias
                # (e.g. wp14:textId to w14:textId) and unnecessarily reject
                # an otherwise byte-only change. More importantly, undoing
                # only these values proves the rest of the row unchanged,
                # rather than masking an unintended edit in that row.
                text_nodes=list(doc._element.iter(W+"t"))
                clone_nodes=list(clone.iter(W+"t"))
                lookup={node:i for i,node in enumerate(text_nodes)}
                need(len(text_nodes)==len(clone_nodes) and
                     len({node for node,_ in changes})==len(changes),
                     "toc_reverse_cache_scope_unresolved")
                for node,old in changes:
                    need(node in lookup,"toc_reverse_cache_scope_unresolved")
                    target=clone_nodes[lookup[node]]
                    need(target.tag==node.tag==W+"t" and
                         target.text==node.text and not len(target) and
                         target.attrib==node.attrib,
                         "toc_reverse_cache_scope_unresolved")
                    target.text=old
            else:
                for path,old in row_paths:
                    hits=clone.getroottree().xpath(path,namespaces=XMLNS)
                    need(len(hits)==1,"toc_reverse_row_scope_unresolved")
                    hits[0].getparent().replace(hits[0],copy.deepcopy(old))
            need(canonical(clone)==canonical(original),"non_toc_document_changed")
            # Explicit second audit on the serialized new DOCX and old ZIP.
            with NamedTemporaryFile(dir=destination.parent,suffix=".docx",delete=False) as tmp:temporary=Path(tmp.name)
            output_xml = (replace_result_bytes(z.read(DOC),doc._element,changes) if mode=="cache_only" else
                          E.tostring(doc._element,encoding="UTF-8",xml_declaration=True,standalone=True))
            with ZipFile(temporary,"w") as out:
                out.comment=z.comment
                for info in z.infolist():
                    data=output_xml if info.filename==DOC else z.read(info.filename)
                    out.writestr(copy.copy(info),data)
            with ZipFile(temporary) as check:
                need(check.testzip() is None and check.namelist()==z.namelist() and check.comment==z.comment
                     and check.read(DOC)==output_xml
                     and all(check.read(n)==z.read(n) for n in z.namelist() if n!=DOC),"candidate_package_changed")
        candidate_bytes = temporary.read_bytes()
        after=Document(BytesIO(candidate_bytes))
        audited,contracts=source_rows(after,package=candidate_bytes)
        need(len(audited)==len(rows) and all(
             {k:a[k] for k in ("anchor","title","source_row","target_paragraph","source_section_index","target_section_index")}==
             {k:b[k] for k in ("anchor","title","source_row","target_paragraph","source_section_index","target_section_index")}
             and a["cached_folio"]==proof["printed_footer"] for a,b,proof in zip(audited,rows,observed)),
             "candidate_toc_row_binding_changed")
        after_toc,_=field_frames(after)
        after_children=list(flatten_fields(after_toc["children"]))
        need("".join(after_toc["instruction"])==instruction
             and ["".join(f["instruction"]) for f in after_children if f["opcode"]=="PAGEREF"]==codes,
             "candidate_dynamic_toc_or_pageref_changed")
        if mode=="split_hyperlinks":
            need(len(after_children)==len(rows),"candidate_nested_fields_unexpected")
            for row in audited:
                p=after._element.getroottree().xpath(row["source_row"],namespaces=XMLNS)[0]
                need([x.get(W+"anchor") for x in p.findall(W+"hyperlink")]==[row["anchor"]]*2,
                     "candidate_explicit_link_binding_changed")
        for path,sha in ((source,expected_source_sha256),(pdf,expected_pdf_sha256),(receipt,expected_receipt_sha256)):
            need(path.is_file() and not path.is_symlink(), "source_evidence_changed_during_generation")
            checked_sha(path.read_bytes(),sha,"source_evidence_changed_during_generation")
        data=temporary.read_bytes()
        need(data==candidate_bytes,"serialized_candidate_changed_during_review")
        os.link(temporary,destination)
        result.update(status="candidate_requires_native_review",mode=mode,source_sha256=expected_source_sha256,
             pdf_sha256=expected_pdf_sha256,receipt_sha256=expected_receipt_sha256,candidate_sha256=digest(data),
             candidate_bytes=len(data),candidate_crc32=f"{zlib.crc32(data):08x}",
             cache_text_bytes_only=(mode=="cache_only"),cache_text_byte_edits=len(changes) if mode=="cache_only" else None,
             exact_mechanical_page_map=True,rows=observed,changed_anchors=changed,changed_package_members=[DOC],
             required_followups=["open and compare all pages and printed page labels on exact candidate in required native editors",
               "test each title and number link to unique heading after open/save/reopen",
               "restore native refresh HOLD; another whole-table operation may overwrite these results",
               "reject if page count, logical numbering, front matter, links, fields, or layout changed"])
    except (Unresolved,ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,PackageNotFoundError,E.XMLSyntaxError) as exc:
        result["findings"]=[str(exc) or exc.__class__.__name__]
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("pdf",type=Path);p.add_argument("receipt",type=Path);p.add_argument("candidate",type=Path)
    p.add_argument("--source-sha256",required=True);p.add_argument("--pdf-sha256",required=True);p.add_argument("--receipt-sha256",required=True)
    p.add_argument("--mode",choices=["cache_only","split_hyperlinks"],default="split_hyperlinks")
    p.add_argument("--synthetic-fixture",action="store_true",help="isolated synthetic fixture only; always non-native")
    a=p.parse_args();r=prepare_candidate(a.source,a.pdf,a.receipt,a.candidate,expected_source_sha256=a.source_sha256,
        expected_pdf_sha256=a.pdf_sha256,expected_receipt_sha256=a.receipt_sha256,mode=a.mode,synthetic_fixture=a.synthetic_fixture)
    print(json.dumps(r,ensure_ascii=False,indent=2));return 0 if r["status"]=="candidate_requires_native_review" else 2

if __name__=="__main__":raise SystemExit(main())
