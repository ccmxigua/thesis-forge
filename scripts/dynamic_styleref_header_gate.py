"""Bounded desktop-print STYLEREF prototype, never a native release receipt.

Current-page first/last, preceding-last and (only without any preceding match)
following-first are allowed with a complete source-to-PDF style sequence and
independent section/page evidence. Mechanical evidence only; independent signed native review is mandatory.
"""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import re
from zipfile import ZipFile, BadZipFile

import fitz
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree

from native_toc_folio_gate import (
    Unresolved, need, flag, section_map, page_geometry_matches, observable_text_region,
    require_print_frames, require_section_size,
    text_of, compact, W, R, BLOCKED, verify_mapped_text,
)
from mapped_text_source import MappedTextSource, has_binding
from uno_toc_evidence import _text_matches
from native_toc_refresh_audit import ancestor
from toc_refresh import collect_field_ranges, flatten_fields


def source_plain_text(p, *, mapped=None, evidence=None):
    need(p.getparent().tag==W+"body" and not any(
        n.tag in BLOCKED or n.tag in {W+x for x in ("fldSimple","fldChar","instrText","drawing","pict","object","sym","br",
                                                    "numPr","vanish","webHidden","specVanish","altChunk")}
        for n in p.iter()),"styleref_source_paragraph_unsupported")
    checks = verify_mapped_text(mapped or MappedTextSource(None), p)
    if checks and evidence is not None:
        evidence["mapping"] = {"status": "exact", "checks": checks}
    title=text_of(p).strip()
    need(title,"styleref_source_title_missing")
    return title


def parse_instruction(instruction, styles):
    match=re.fullmatch(r'\s*STYLEREF\s+(?:"([^"]+)"|([^\s\\]+))(.*)',instruction,re.I)
    need(match is not None,"styleref_instruction_unsupported")
    operand=match[1] or match[2]; remainder=match[3].strip()
    # MERGEFORMAT affects styling, not the selected paragraph text.
    switches=[]
    while remainder:
        token=re.match(r'^(\\l|\\\*\s+MERGEFORMAT)(?:\s+|$)',remainder,re.I)
        need(token is not None,"styleref_switch_unsupported")
        value=" ".join(token[1].casefold().split())
        need(value not in switches,"styleref_switch_unsupported")
        switches.append(value);remainder=remainder[token.end():].strip()
    if re.fullmatch(r"[1-9]",operand):
        target=f"heading {operand}"
    else:target=operand.casefold()
    candidates=[style for style in styles if style.name and style.name.casefold()==target]
    need(len(candidates)==1 and candidates[0].type==1,"styleref_style_identifier_unresolved")
    return candidates[0].style_id,"last" if "\\l" in switches else "first"


def header_identity(root,styles):
    roots,malformed=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=root)))
    frames=list(flatten_fields(roots))
    simple=list(root.iter(W+"fldSimple"))
    contains=any(f["opcode"]=="STYLEREF" for f in frames) or any(
        re.match(r"\s*STYLEREF\b",node.get(W+"instr",""),re.I) for node in simple)
    raw="".join(node.text or "" for node in root.iter(W+"instrText"))
    need(not (malformed and re.search(r"(?:^|\s)STYLEREF\b",raw,re.I)),"styleref_field_structure_unresolved")
    if not contains:return None
    need(not has_binding(root), "mapped_field_result_unresolved")
    need(not malformed and len(simple)+len(frames)==1,"styleref_field_structure_unresolved")
    if simple:
        field=simple[0];instruction=field.get(W+"instr","");inside=set(field.iter())
    else:
        frame=frames[0];field=frame["begin"];instruction="".join(frame["instruction"])
        seq=list(root.iter());inside=set(seq[seq.index(field):seq.index(frame["end"])+1])
        need(ancestor(frame["end"],"p") is ancestor(field,"p"),"styleref_field_structure_unresolved")
    need(not flag_proxy(field,"fldLock"),"styleref_field_locked")
    paragraph=ancestor(field,"p")
    need(paragraph is not None and paragraph.getparent() is root
         and not any(n.tag in BLOCKED or n.tag in {W+x for x in ("drawing","pict","object","sym","tbl","br",
                                                                 "vanish","webHidden","specVanish","txbxContent")}
                     for n in root.iter())
         and all(p is paragraph or not text_of(p).strip() for p in root.iter(W+"p")),
         "styleref_header_layout_unsupported")
    style_id,mode=parse_instruction(instruction,styles)
    seq=list(paragraph.iter());first=seq.index(field);last=max(seq.index(n) for n in inside if n in seq)
    prefix="".join(n.text or "" for n in seq[:first] if n.tag==W+"t")
    suffix="".join(n.text or "" for n in seq[last+1:] if n.tag==W+"t")
    return {"style_id":style_id,"selection":mode,"prefix":prefix,"suffix":suffix,
            "instruction":instruction.strip(),"field_locator":field.getroottree().getpath(field)}


def flag_proxy(node,key):
    value=node.get(W+key,"false").casefold()
    need(value in {"true","false","on","off","1","0"},"styleref_field_flag_unresolved")
    return value in {"true","on","1"}


def active_header_scan(doc,parts,*,include_slots=False):
    from settings_property_order import even_pages_active, existing_settings, first_page_active
    inherited={};result=[];defined={}
    even=even_pages_active(existing_settings(doc))
    for index,section in enumerate(doc.sections):
        sect=section._sectPr
        need(all(len(sect.findall(W+tag))<=1 for tag in ("titlePg",)),
             "styleref_section_properties_ambiguous")
        local={}
        need(sect.findall(W+"headerReference")==list(sect.iter(W+"headerReference")),
             "styleref_header_reference_ambiguous")
        for ref in sect.findall(W+"headerReference"):
            variant=ref.get(W+"type")
            need(variant in {"default","first","even"} and variant not in local,
                 "styleref_header_reference_ambiguous")
            rel=doc.part.rels[ref.get(R+"id")]
            need(not rel.is_external and rel.reltype.endswith("/header"),"styleref_header_reference_invalid")
            local[variant]=str(rel.target_part.partname).lstrip("/")
        inherited.update(local)
        defined.update({key:index+1 for key in local})
        active=["default"]+(["even"] if even else [])+(["first"] if first_page_active(sect) else [])
        variants={}
        for variant in active:
            part=inherited.get(variant)
            if part is None:variants[variant]=None;continue
            need(part in parts,"styleref_header_part_unresolved")
            identity=header_identity(parts[part],doc.styles)
            variants[variant]={"part":part,"field":identity}
        row={"section_index":index,"variants":variants}
        if include_slots:
            row["slots"] = {key: {
                "enabled": key in active, "declared_section": defined.get(key),
                "binding": "direct" if key in local else "inherited" if key in inherited else "absent",
                "part": inherited.get(key),
            } for key in ("default", "first", "even")}
        result.append(row)
    return result


def section_header_contracts(doc,parts,scan=None):
    result=[]
    if scan is None:scan=active_header_scan(doc,parts)
    for index,section in enumerate(doc.sections):
        sect=section._sectPr
        need(all(len(sect.findall(W+tag))<=1 for tag in ("type","pgMar","pgSz","titlePg")),
             "styleref_section_properties_ambiguous")
        typ=sect.find(W+"type")
        need(index==0 or typ is None or typ.get(W+"val")=="nextPage",
             "styleref_section_boundary_unsupported")
        variants=scan[index]["variants"]
        dimensions=[section.page_width,section.page_height,section.top_margin,section.bottom_margin]
        need(all(v is not None and v.pt>0 for v in dimensions),"styleref_section_geometry_unresolved")
        width,height,top,bottom=(v.pt for v in dimensions)
        require_section_size(sect, width, height)
        header=section.header_distance.pt if section.header_distance is not None else None
        dynamic=[row["field"] for row in variants.values() if row and row["field"]]
        selected=None
        if dynamic:
            need(len(dynamic)==len(variants),"styleref_active_variant_missing")
            keys={(x["style_id"],x["selection"],x["prefix"],x["suffix"]) for x in dynamic}
            need(len(keys)==1,"styleref_active_variant_semantics_differ")
            need(header is not None and 0<header<top,"styleref_header_body_region_overlap")
            selected=dynamic[0]
        result.append({"section_index":index,"page_size_pt":[width,height],
                       "top_margin_pt":top,"bottom_margin_pt":bottom,"header_distance_pt":header,
                       "variants":variants,"dynamic":selected})
    return result


def required_heading1_binding(doc, actual):
    # The formal route has no independently bound custom style map.
    # Text or a similar display name cannot prove the registered style ID.
    heading1=[style for style in doc.styles if style.type==1 and style.builtin
              and style.style_id=="Heading1" and style.name
              and style.name.casefold()=="heading 1"]
    need(len(heading1)==1, "styleref_required_style_identity_unresolved")
    return {"role":"heading_1", "style_id":heading1[0].style_id,
            "style_name":heading1[0].name, "actual_style_ids":sorted(actual),
            "identity_scope":"unique_builtin_heading1_no_custom_equivalence"}


def source_style_chain(styles, style_id):
    chain = []
    while style_id:
        need(style_id in styles and style_id not in chain, "styleref_style_inheritance_unresolved")
        chain.append(style_id)
        parents = styles[style_id].element.findall(W+"basedOn")
        need(len(parents) <= 1 and all(n.get(W+"val") for n in parents),
             "styleref_style_inheritance_unresolved")
        style_id = parents[0].get(W+"val") if parents else None
    return chain


def source_bindings(doc,contracts,*,package=None):
    section_by_node=section_map(doc)
    mapped = MappedTextSource(package)

    def measured_text(p):
        evidence = {}
        evidence["title"] = source_plain_text(p, mapped=mapped, evidence=evidence)
        return evidence

    styles={style.style_id:style for style in doc.styles}
    style_ids={c["dynamic"]["style_id"] for c in contracts if c["dynamic"]}
    # Inherited style selection and auto numbering need additional proof.
    need(len(styles)==len(doc.styles), "styleref_style_identifier_unresolved")
    def style_chain(style_id):
        return source_style_chain(styles, style_id)
    defaults=[style.style_id for style in styles.values() if style.type==1
              and flag_proxy(style.element,"default")]
    need(len(defaults)<=1,"styleref_default_style_ambiguous")
    need(not any(style_ids.intersection(style_chain(sid)) for sid in defaults),
         "styleref_implicit_default_style_unsupported")
    direct=[p for p in doc._element.body if p.tag==W+"p"]
    source_order={p:i for i,p in enumerate(direct)}
    anchors=[];candidates=[];body_candidates=[]
    for index in range(len(contracts)):
        children=[n for n in doc._element.body if n in section_by_node and section_by_node[n]==index]
        need(children and children[0].tag==W+"p","styleref_section_start_unresolved")
        p=children[0]
        direct_style=p.find(W+"pPr/"+W+"pStyle")
        sid=direct_style.get(W+"val") if direct_style is not None else (defaults[0] if defaults else None)
        need(not flag(p.find(W+"pPr/"+W+"pageBreakBefore"))
             and not any(flag(styles[x].element.find(W+"pPr/"+W+"pageBreakBefore")) for x in style_chain(sid)),
             "styleref_section_anchor_pagebreak_unresolved")
        anchors.append({"section_index":index,"source_xpath":p.getroottree().getpath(p),**measured_text(p),
                        "source_body_index":source_order[p]})
    for p in doc._element.body.iter(W+"p"):
        node=p.find(W+"pPr/"+W+"pStyle")
        if node is None:continue
        sid=node.get(W+"val")
        chain=style_chain(sid)
        matches=style_ids.intersection(chain)
        if not matches:continue
        need(sid in style_ids and len(matches)==1,"styleref_derived_style_unresolved")
        need(not any(styles[x].element.find(W+"pPr/"+W+"numPr") is not None for x in chain),
             "styleref_numbered_style_unsupported")
        need(not any(n.tag in {W+x for x in ("vanish","webHidden","specVanish")} for x in chain for n in styles[x].element.iter()),
             "styleref_hidden_style_unresolved")
        candidates.append({"section_index":section_by_node[p],"style_id":sid,
                           "source_xpath":p.getroottree().getpath(p),**measured_text(p),
                           "source_body_index":source_order[p]})
    need(len({compact(x["title"]) for x in candidates})==len(candidates),"styleref_duplicate_source_title")
    # A unique match in PDF text cannot distinguish a selected-style title
    # from a same-text ordinary source paragraph. Count all BODY paragraphs,
    # including nested/unsupported ones, before attributing PDF identity.
    all_source_titles=Counter(compact(text_of(p)) for p in doc._element.body.iter(W+"p"))
    need(all(all_source_titles[compact(x["title"])]==1 for x in candidates),
         "styleref_source_title_identity_ambiguous")
    need(len({compact(x["title"]) for x in anchors})==len(anchors),"styleref_duplicate_section_anchor")
    # Additional exact source BODY paragraphs anchor continuation pages.
    # They are supplementary, never a substitute for the complete style sequence.
    counts=Counter(compact(text_of(p)) for p in direct)
    excluded={x["source_xpath"] for x in anchors+candidates}
    for p in direct:
        locator=p.getroottree().getpath(p)
        if locator in excluded or counts[compact(text_of(p))]!=1:continue
        try:
            evidence = measured_text(p)
        except Unresolved as exc:
            if not str(exc).startswith("mapped_text_"):
                continue
            # Retain the previously observable text for negative order checks.
            # It cannot supply positive proof for a continuation page.
            literal = text_of(p).strip()
            if not literal:
                continue
            evidence = {"title": literal, "mapping": {"status": "hold", "issue": str(exc)}}
        body_candidates.append({"section_index":section_by_node[p],"source_xpath":locator,**evidence,
                                "source_body_index":source_order[p]})
    return anchors,candidates,body_candidates


def unique_pdf_body(document,title,contracts,expected):
    matches=[]
    for number,page in enumerate(document,1):
        compatible=[c for c in contracts if page_geometry_matches(page,c)]
        for item in _text_matches(page,title):
            rect=item["rect"]
            if any(rect[1]>=c["top_margin_pt"] and rect[3]<=page.rect.height-c["bottom_margin_pt"] for c in compatible):
                matches.append((number,rect))
    need(len(matches)==1,"styleref_pdf_body_title_unresolved")
    page_no,rect=matches[0];page=document[page_no-1]
    need(page_geometry_matches(page,expected) and rect[1]>=expected["top_margin_pt"]
         and rect[3]<=page.rect.height-expected["bottom_margin_pt"],"styleref_pdf_section_geometry_mismatch")
    visible_dark_text(page,rect)
    return page_no,rect


def visible_dark_word(page,rect):
    observable_text_region(page,list(rect))
    spans=[s for s in page.get_texttrace() if fitz.Rect(s["bbox"]).intersects(rect)]
    # Simple dark rendered glyphs on light backgrounds only. Unsupported
    # contrast is HOLD, not a claim that white text is universally invisible.
    need(all(s.get("opacity",0)>=.99 and isinstance(s.get("color"),tuple)
             and max(s["color"],default=1)<=.6 for s in spans),
         "styleref_text_contrast_unresolved")
    need(not any(fitz.Rect(d["rect"]).intersects(rect) for d in page.get_drawings())
         and not any(fitz.Rect(d["bbox"]).intersects(rect) for d in page.get_image_info()),
         "styleref_text_graphic_overlap_unresolved")
    pix=page.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,colorspace=fitz.csRGB,alpha=False)
    samples=pix.samples
    dark=sum(max(samples[i:i+3])<180 for i in range(0,len(samples),3))
    light=sum(min(samples[i:i+3])>230 for i in range(0,len(samples),3))
    need(dark>=2 and light>=2,"styleref_visible_ink_unresolved")


def visible_dark_text(page,rect):
    box=fitz.Rect(rect)
    words=[w for w in page.get_text("words") if box.contains(fitz.Rect(*w[:4]))]
    need(words,"styleref_body_text_geometry_unresolved")
    for word in words: visible_dark_word(page,fitz.Rect(*word[:4]))


def observed_header(page,top):
    words=page.get_text("words")
    need(not any(w[1]<top<w[3] for w in words),"styleref_header_body_text_overlap")
    band=[w for w in words if w[3]<=top]
    need(band,"styleref_visible_header_missing")
    need(max((w[1]+w[3])/2 for w in band)-min((w[1]+w[3])/2 for w in band)<=2,
         "styleref_header_multiline_unresolved")
    band.sort(key=lambda w:w[0])
    texts=[]
    for word in band:
        visible_dark_word(page,fitz.Rect(*word[:4]))
        texts.append(word[4])
    rect=[min(w[0] for w in band),min(w[1] for w in band),max(w[2] for w in band),max(w[3] for w in band)]
    return " ".join(texts),rect


def audit_styleref_headers(docx:Path,pdf:Path,*,require_dynamic=False,require_heading1=False):
    out={"protocol":"bounded_styleref_desktop_print_v2","status":"hold","native_verified":False,
         "submission_ready":False,"pages":[],"findings":[]}
    try:
        raw_docx,raw_pdf=Path(docx).read_bytes(),Path(pdf).read_bytes()
        out.update(docx_sha256=sha256(raw_docx).hexdigest(),pdf_sha256=sha256(raw_pdf).hexdigest())
        with ZipFile(BytesIO(raw_docx)) as z:
            need(len(z.namelist())==len(set(z.namelist()))
                 and sum(i.file_size for i in z.infolist())<=512*1024*1024,"styleref_source_package_unresolved")
            parts={}
            for name in z.namelist():
                if name.startswith("word/") and name.endswith(".xml") and name!="word/document.xml":
                    root=etree.fromstring(z.read(name),etree.XMLParser(resolve_entities=False,no_network=True))
                    if root.tag==W+"hdr": parts[name]=root
        doc=Document(BytesIO(raw_docx));scan=active_header_scan(doc,parts)
        out["active_header_scan"]=scan
        dynamic=any(row and row["field"] for c in scan for row in c["variants"].values())
        if not dynamic:
            need(not (require_dynamic or require_heading1),"styleref_required_field_missing")
            out["status"]="not_applicable_no_dynamic_header";return out
        contracts=section_header_contracts(doc,parts,scan)
        out["section_contracts"]=contracts
        if require_heading1:
            actual = {c["dynamic"]["style_id"] for c in contracts if c["dynamic"]}
            required = required_heading1_binding(doc, actual)
            out["required_style_binding"] = required
            need(actual=={required["style_id"]}, "styleref_required_style_mismatch")
        anchors,candidates,body_candidates=source_bindings(doc,contracts,package=raw_docx)
        with fitz.open(stream=raw_pdf,filetype="pdf") as document:
            need(len(document)>0,"styleref_pdf_empty")
            require_print_frames(document, raw_pdf, contracts=contracts)
            for item in anchors+candidates:
                page,rect=unique_pdf_body(document,item["title"],contracts,contracts[item["section_index"]])
                item.update(physical_page=page,body_rect=rect)
            pages=[a["physical_page"] for a in anchors]
            need(pages and pages[0]==1 and pages==sorted(set(pages)),"styleref_section_page_mapping_unresolved")
            out["section_anchors"]=anchors
            # A source first paragraph must actually begin the visible body of
            # the independently matched start page; a page boundary is not
            # inferred just because a chapter title appears somewhere on it.
            for anchor in anchors:
                number=anchor["physical_page"];page=document[number-1]
                contract=contracts[anchor["section_index"]]
                rect=fitz.Rect(anchor["body_rect"])
                earlier=[w for w in page.get_text("words")
                         if w[1]>=contract["top_margin_pt"]
                         and w[3]<=page.rect.height-contract["bottom_margin_pt"]
                         and (w[1]<rect.y0-1 or (abs(w[1]-rect.y0)<=1 and w[0]<rect.x0-1))]
                need(not earlier,"styleref_section_anchor_not_body_start")
            mapping={}
            for i,first in enumerate(pages):
                last=pages[i+1]-1 if i+1<len(pages) else len(document)
                for number in range(first,last+1):
                    need(page_geometry_matches(document[number-1],contracts[i]),"styleref_pdf_section_geometry_mismatch")
                    mapping[number]=i
            order=[(x["physical_page"],x["body_rect"][1]) for x in candidates]
            need(order==sorted(set(order)) and all(mapping[x["physical_page"]]==x["section_index"] for x in candidates),
                 "styleref_source_title_order_or_section_unresolved")
            # Bound source title order across every selected style is required
            # before the official search rule can make a unique prediction.
            out["complete_style_sequence"]=candidates
            body_evidence={}
            for item in anchors+candidates:
                body_evidence.setdefault(item["physical_page"],[]).append(item)
            if len(body_candidates)*len(document)<=100000:
                for item in body_candidates:
                    try:
                        page,rect=unique_pdf_body(document,item["title"],contracts,contracts[item["section_index"]])
                    except Unresolved:continue
                    item.update(physical_page=page,body_rect=rect)
                    body_evidence.setdefault(page,[]).append(item)
            else:out["supplemental_body_anchor_budget_exceeded"]=True
            unique_body={item["source_xpath"]:item for items in body_evidence.values() for item in items}
            sorted_body=sorted(unique_body.values(),key=lambda item:item["source_body_index"])
            body_order=[(x["physical_page"],x["body_rect"][1]) for x in sorted_body]
            need(body_order==sorted(set(body_order)) and all(mapping[x["physical_page"]]==x["section_index"] for x in sorted_body),
                 "styleref_body_evidence_order_or_section_unresolved")
            def trusted(item):
                return item.get("mapping", {}).get("status") != "hold"

            rejected = [item for item in sorted_body if not trusted(item)]
            if rejected:
                out["unresolved_body_mappings"] = rejected
            out["independent_body_page_anchors"] = [item for item in sorted_body if trusted(item)]
            for number,index in mapping.items():
                contract=contracts[index]; identity=contract["dynamic"]
                row={"physical_page":number,"section_index":index}
                out["pages"].append(row)
                try:
                    if not identity:
                        need(not any(x["section_index"]==index for x in candidates),"styleref_required_field_missing")
                        row["status"]="not_applicable_no_dynamic_header";continue
                    style_sequence=[x for x in candidates if x["style_id"]==identity["style_id"]]
                    need(style_sequence,"styleref_no_style_match")
                    on_page=[x for x in style_sequence if x["physical_page"]==number]
                    local=body_evidence.get(number,[])
                    need(not any(x["section_index"]!=index for x in local),"styleref_page_section_evidence_conflict")
                    local = [item for item in local if trusted(item)]
                    if on_page:
                        need(all(a["body_rect"][3]<=b["body_rect"][1] for a,b in zip(on_page,on_page[1:])),
                             "styleref_same_page_order_unresolved")
                        target=on_page[-1] if identity["selection"]=="last" else on_page[0]
                        search_path="current_page_last" if identity["selection"]=="last" else "current_page_first"
                    else:
                        # Microsoft desktop print rule: current page first/last;
                        # if none, search toward the document start before its end.
                        # Never use the previously rendered header as evidence.
                        need(local,"styleref_continuation_section_evidence_unresolved")
                        prior=[x for x in style_sequence if x["physical_page"]<number]
                        following=[x for x in style_sequence if x["physical_page"]>number]
                        if prior:target=prior[-1];search_path="preceding_last"
                        else:
                            need(following,"styleref_no_style_match")
                            target=following[0];search_path="following_first"
                    expected=identity["prefix"]+target["title"]+identity["suffix"]
                    row.update(expected_header=expected,source_title=target,selection=identity["selection"],
                               search_path=search_path,physical_page_section_evidence=local)
                    actual,rect=observed_header(document[number-1],contract["top_margin_pt"])
                    row.update(actual_header=actual,header_rect=rect)
                    # Conservative one-sided check only: the glyph box can
                    # overhang the header layout start. Reject a whole visible
                    # box clearly above that start (>2pt separation). Passing
                    # does NOT prove exact position, paragraph geometry or a
                    # renderer-specific baseline formula.
                    distance=contract["header_distance_pt"]
                    row["header_distance_lower_bound"]={"source_pt":distance,
                         "tolerance_pt":2,"observed_bbox_bottom_pt":rect[3],
                         "scope":"one_sided_whole_bbox_above_bound_only"}
                    need(rect[3]>=distance-2,"styleref_header_above_distance_bound")
                    need(compact(expected)==compact(actual),"styleref_header_text_mismatch")
                    row["status"]="verified"
                except Unresolved as exc:
                    row["status"]="hold"
                    out["findings"].append({"code":str(exc),"physical_page":number})
        if not out["findings"]:out["status"]="verified"
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,BadZipFile,PackageNotFoundError,etree.XMLSyntaxError) as exc:
        out["findings"].append({"code":str(exc) if isinstance(exc,Unresolved) else "styleref_artifact_unresolved",
                                "details":str(exc)})
    return out
