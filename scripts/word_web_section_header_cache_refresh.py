"""Prepare a separate header-cache candidate after later section-local title edits.

This is not an editor live-field update and never changes native or release
status. It requires exact source hash and explicit observed stale section set.
Only the cached text of existing independently owned dynamic STYLEREF header
parts may change; the body, TOC, footer, settings, sections and field
instructions are byte-preserved, and ambiguous school/topology scope holds.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,os,re,zlib
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile,ZipFile
from lxml import etree as E
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from word_web_header_candidate import (
    W,R,N,Q,RID,Hold,Unresolved,need,digest,xml,parse,same,val,field_flag,
    style_chain,style_id,effective_pflag,refs,dynamic_partition,source_heading,
    header_write_sections,static_even,has_fields,
)
from page_field_ops import inspect_docx
from header_cache_xml import replace_header_cache
from section_model import compile_section_plan,audit_plan_against_docx
from semantic_contract import strict_json_loads

SPACE="{http://www.w3.org/XML/1998/namespace}space"
def sha_check(raw,expected,code):
    need(isinstance(expected,str) and re.fullmatch(r"[a-f0-9]{64}",expected) and digest(raw)==expected,code)
def part_for(z,rels,rid,kind):
    # Native Word may allocate hexadecimal/alphabetic header part basenames.
    # Accept these safe internal leaf names, not arbitrary paths or URLs.
    rel=rels.get(rid)
    need(rel is not None and rel.get("Type")==f"{R}/{kind}" and rel.get("TargetMode") is None,
         "invalid_existing_story_relationship")
    target=rel.get("Target","")
    need(re.fullmatch(fr"{kind}[a-zA-Z0-9_-]+\.xml",target),"unsupported_existing_story_part")
    name="word/"+target;need(name in z.namelist(),"missing_existing_story_part")
    return name

def refresh_existing_cache(raw,title,styles):
    h,instr,sid,mode,runs=dynamic_partition(raw,styles)
    nodes=[r.find(Q("t")) for r in runs]
    old="".join(n.text or "" for n in nodes)
    need(old.strip(),"empty_existing_header_cache_unresolved")
    if old==title:return raw,old
    # Common prefix/suffix and run offsets preserve unchanged cached fragments.
    prefix=0
    while prefix<min(len(old),len(title)) and old[prefix]==title[prefix]:prefix+=1
    suffix=0
    while suffix<len(old)-prefix and suffix<len(title)-prefix and old[-1-suffix]==title[-1-suffix]:suffix+=1
    old_end=len(old)-suffix;new_end=len(title)-suffix
    replacement=title[prefix:new_end]
    spans=[];offset=0
    for n in nodes:
        v=n.text or "";spans.append((offset,offset+len(v),n));offset+=len(v)
    if prefix==old_end:
        possible=[(a,b,n) for a,b,n in spans if a<b and a<=prefix<=b]
        need(bool(possible),"existing_cache_insert_location_unresolved")
        # At an insertion boundary prefer the preceding text run.
        a,b,n=possible[0];v=n.text or "";i=prefix-a
        n.text=v[:i]+replacement+v[i:]
    else:
        touched=[(a,b,n) for a,b,n in spans if b>prefix and a<old_end]
        need(bool(touched),"existing_cache_delta_unresolved")
        a,b,first=touched[0];c,d,last=touched[-1]
        left=(first.text or "")[:max(0,prefix-a)]
        right=(last.text or "")[old_end-c:] if d>old_end else ""
        if first is last:first.text=left+replacement+right
        else:
            first.text=left+replacement
            for _,_,n in touched[1:-1]:n.text=""
            last.text=right
    for n in nodes:
        v=n.text or ""
        if v.startswith(" ") or v.endswith(" "):n.set(SPACE,"preserve")
    need("".join(n.text or "" for n in nodes)==title,"existing_cache_delta_incomplete")
    # Independently invert modified cached text and space declarations to
    # ensure every control, field instruction, paragraph and run property
    # outside the intended result text is unchanged.
    before=parse(raw);before_partition=dynamic_partition(raw,styles)
    before_nodes=[r.find(Q("t")) for r in before_partition[-1]]
    after_raw=replace_header_cache(raw,h,nodes)
    new,instruction,new_sid,new_mode,new_runs=dynamic_partition(after_raw,styles)
    need((instruction,new_sid,new_mode)==(instr,sid,mode),"existing_dynamic_field_semantics_changed")
    restored=copy.deepcopy(new)
    _,_,_,_,restored_runs=dynamic_partition(xml(restored),styles)
    # dynamic_partition returns parsed tree; recover the copied original
    # field result by path within that same reparse.
    restored_doc=restored_runs[0].getroottree().getroot()
    for baseline,nr in zip(before_nodes,restored_runs):
        n=nr.find(Q("t"));n.text=baseline.text
        n.attrib.clear();n.attrib.update(baseline.attrib)
    need(same(restored_doc,before),"existing_header_noncache_change")
    return after_raw,old

def analyze(z,raw,source,body_start_section):
    need(len(z.namelist())==len(set(z.namelist())) and z.testzip() is None,"source_zip_unresolved")
    need(not any(n.startswith("_xmlsignatures/") or n.lower().endswith("vbaproject.bin") for n in z.namelist()),
         "signed_or_macro_package_unsupported")
    from saved_docx_guard import (check_cache_write_scope, check_footer, check_style_defaults,
                                   check_title_runs, check_visibility)
    check_cache_write_scope(z)
    doc=Document(BytesIO(raw));styles={s.style_id:s for s in doc.styles}
    need(len(styles)==len(doc.styles),"style_id_duplicate")
    check_style_defaults(doc.styles.element,styles)
    defaults=[s.style_id for s in doc.styles if s.type==1 and s.element.get(Q("default"),"0") in {"1","true","on"}]
    need(len(defaults)<=1,"default_style_ambiguous")
    default_style=defaults[0] if defaults else None
    document=parse(z.read("word/document.xml"));body=document.find(Q("body"))
    need(body is not None,"body_missing")
    sections=header_write_sections(body)
    need(isinstance(body_start_section,int) and not isinstance(body_start_section,bool)
         and 1<=body_start_section<len(sections),"multiple_existing_body_sections_required")
    settings=parse(z.read("word/settings.xml"))
    need(not settings.xpath(".//w:documentProtection",namespaces=N),"document_protection_unresolved")
    need(len(settings.findall(Q("evenAndOddHeaders")))<=1,"odd_even_setting_ambiguous")
    even=val(settings.find(Q("evenAndOddHeaders")))
    rel_doc=parse(z.read("word/_rels/document.xml.rels"));rels={x.get("Id"):x for x in rel_doc}
    need(len(rels)==len(rel_doc) and None not in rels,"document_relationship_ambiguous")
    header_parts=Counter()
    for s in sections:
        for rid in refs(s,"header").values():header_parts[part_for(z,rels,rid,"header")]+=1
    # Read-only existing page contracts; no property mutator is called.
    evidence=inspect_docx(source,archive=z)
    need(not evidence["findings"] and evidence["section_count"]==len(sections),"source_section_audit_failed")
    known=body_start_section-1;active=["default"]+(["even"] if even else [])
    inherited={}
    for s in sections[:known]:
        inherited.update(refs(s,"header"))
        variants=active+(["first"] if val(s.find(Q("titlePg"))) else [])
        for v in variants:
            if v not in inherited:continue
            h=parse(z.read(part_for(z,rels,inherited[v],"header")))
            code="".join(h.xpath(".//w:instrText/text()",namespaces=N))+" "+" ".join(h.xpath(".//w:fldSimple/@w:instr",namespaces=N))
            need(not re.search(r"\bSTYLEREF\b",code,re.I),"front_dynamic_header_scope_unsupported")
    expected_sid=None;expected_mode=None;bindings=[]
    prev=-1
    all_head_matches=[]
    body_children=list(body)
    for i,s in enumerate(sections,1):
        end=body.index(s if s is body[-1] else s.getparent().getparent())
        children=body_children[prev+1:end+1];prev=end
        if i<body_start_section:continue
        typ=s.find(Q("type"));pn=s.find(Q("pgNumType"))
        need(all(len(s.findall(Q(k)))<=1 for k in ("type","pgNumType","titlePg")),"section_property_ambiguous")
        need(typ is None or typ.get(Q("val"))=="nextPage","body_section_boundary_parity_unsupported")
        need(s.find(Q("titlePg")) is None and not evidence["sections"][i-1]["titlePg"],"active_first_page_story_unsupported")
        need(pn is None or (set(pn.attrib)<={Q("fmt"),Q("start")} and pn.get(Q("fmt"),"decimal")=="decimal"),
             "body_decimal_numbering_unresolved")
        if i==body_start_section:
            need(pn is not None and re.fullmatch(r"[1-9][0-9]*",pn.get(Q("start"),"")),"explicit_first_body_start_required")
        else:need(pn is None or pn.get(Q("start")) is None,"later_body_restart_unsupported")
        need(evidence["sections"][i-1]["evenAndOdd"]==even,"source_parity_audit_disagreement")
        href=refs(s,"header");fref=refs(s,"footer")
        need(set(active)<=href.keys() and set(active)<=fref.keys(),"active_story_reference_missing")
        for v in active:
            st=evidence["sections"][i-1]["stories"]["footer"][v]
            need(st["explicit"] and not st["broken_relationship"] and len(st["page_fields"])==1 and not st["malformed_fields"],
                 "active_page_footer_unresolved")
            check_footer(z.read(part_for(z,rels,fref[v],"footer")),styles)
        variants={}
        for v in active:
            name=part_for(z,rels,href[v],"header");data=z.read(name)
            check_visibility(parse(data),styles)
            if v=="even" and not has_fields(parse(data)):
                static_even(z,name);continue
            need(header_parts[name]==1 and "word/_rels/"+Path(name).name+".rels" not in z.namelist(),
                 "dynamic_header_part_shared_or_relationship_unsupported")
            _,code,sid,mode,runs=dynamic_partition(data,doc.styles)
            if expected_sid is None:expected_sid=sid;expected_mode=mode
            need((sid,mode)==(expected_sid,expected_mode),"body_dynamic_style_semantics_differ")
            variants[v]=(name,code,data)
        need("default" in variants and children and children[0].tag==Q("p"),"body_section_start_unresolved")
        first=children[0]
        need(not effective_pflag(first,"pageBreakBefore",styles,default_style),"body_section_first_extra_page_break")
        check_visibility(first,styles)
        check_title_runs(list(first.findall(Q("r"))))
        title=source_heading(first,styles,expected_sid)
        # Exactly one direct selected-style paragraph in its section.
        matches=[]
        for child in children:
            for p in child.iter(Q("p")):
                chain=list(style_chain(style_id(p) or default_style,styles))
                if any(st.style_id==expected_sid for st in chain):matches.append(p)
        need(matches==[first],"single_chapter_heading_per_existing_section_required")
        all_head_matches.append(first)
        bindings.append((i,title,variants))
    need(expected_sid is not None and len(bindings)==len(sections)-known,"body_chapter_scope_unresolved")
    global_matches=[p for p in body.iter(Q("p")) if any(st.style_id==expected_sid
                    for st in style_chain(style_id(p) or default_style,styles))]
    need(global_matches==all_head_matches,"front_or_derived_chapter_style_scope_unresolved")
    titles=[title for _,title,_ in bindings]
    norm=lambda t:re.sub(r"\s+","",t)
    source_titles=Counter(norm("".join(p.xpath(".//w:t/text()",namespaces=N))) for p in body.iter(Q("p")))
    need(len({norm(t) for t in titles})==len(titles) and all(source_titles[norm(t)]==1 for t in titles),
         "chapter_title_identity_ambiguous")
    return doc,bindings,evidence

def prepare_cache_candidate(source,destination,*,expected_source_sha256,body_start_section,
                            expected_stale_sections,format_spec=None,expected_format_spec_sha256=None):
    source,destination=Path(source),Path(destination);temporary=None
    result={"protocol":"word_web_section_local_header_cache_candidate_v1","status":"hold","native_live_update_pass":False,
            "native_verified":False,"submission_ready":False,"toc_repair":False,
            "school_section_plan_status":"not_supplied_diagnostic_candidate_only","findings":[]}
    try:
        need(destination.suffix.lower()==".docx" and not destination.exists() and not destination.is_symlink()
             and destination.resolve()!=source.resolve(),"destination_must_be_new")
        raw=source.read_bytes();sha_check(raw,expected_source_sha256,"source_sha256_mismatch")
        need(isinstance(expected_stale_sections,list) and expected_stale_sections
             and all(type(i) is int and i>=1 for i in expected_stale_sections)
             and expected_stale_sections==sorted(set(expected_stale_sections)),"expected_stale_sections_unresolved")
        need((format_spec is None)==(expected_format_spec_sha256 is None),"paired_format_spec_binding_required")
        spec=None
        if format_spec is not None:
            sp=Path(format_spec);sraw=sp.read_bytes();sha_check(sraw,expected_format_spec_sha256,"format_spec_sha256_mismatch")
            spec=strict_json_loads(sraw.decode("utf-8"));need(isinstance(spec,dict),"format_spec_invalid")
        with ZipFile(BytesIO(raw)) as z:
            doc,bindings,before=analyze(z,raw,source,body_start_section)
            if spec is not None:
                plan=compile_section_plan(spec,before)
                need(plan["valid"] and plan["body_start_section"]==body_start_section
                     and not audit_plan_against_docx(plan,before),"source_format_section_plan_unverified")
            changes={};observations=[];stale=[]
            for i,title,variants in bindings:
                any_stale=False
                for v,(part,code,data) in variants.items():
                    new,old=refresh_existing_cache(data,title,doc.styles)
                    if old!=title:
                        any_stale=True;changes[part]=new
                        observations.append({"section":i,"variant":v,"part":part,"old_cache":old,
                                             "new_cache":title,"field_instruction":code})
                if any_stale:stale.append(i)
            need(stale==expected_stale_sections and changes,"observed_stale_section_set_mismatch")
            with NamedTemporaryFile(dir=destination.parent,suffix=".docx",delete=False) as f:temporary=Path(f.name)
            with ZipFile(temporary,"w") as out:
                out.comment=z.comment
                for info in z.infolist():out.writestr(copy.copy(info),changes.get(info.filename,z.read(info.filename)))
            with ZipFile(temporary) as new:
                need(new.comment==z.comment and set(new.namelist())==set(z.namelist()) and new.testzip() is None
                     and {n for n in z.namelist() if z.read(n)!=new.read(n)}==set(changes),"candidate_unapproved_member_change")
        after=inspect_docx(temporary)
        need(not after["findings"] and before["section_count"]==after["section_count"],"candidate_section_audit_failed")
        # Header markup hashes can differ by cache text depending parser;
        # unchanged page/section/footers and exact relationship identity remain required.
        for a,b in zip(before["sections"],after["sections"]):
            need(a["page_number"]==b["page_number"] and a["titlePg"]==b["titlePg"] and a["evenAndOdd"]==b["evenAndOdd"]
                 and a["stories"]["footer"]==b["stories"]["footer"],"candidate_page_footer_contract_changed")
            for v in a["stories"]["header"]:
                x,y=a["stories"]["header"][v],b["stories"]["header"][v]
                need(all(x[k]==y[k] for k in ("explicit","active","linked_to_previous","relationship_id","part","broken_relationship")),
                     "candidate_header_relationship_changed")
        # Read back the actual candidate through the same source scope guards;
        # all active cache text now equals the same body title.
        final_bytes=temporary.read_bytes()
        with ZipFile(BytesIO(final_bytes)) as new:
            d2,checked,_=analyze(new,final_bytes,temporary,body_start_section)
            for _,title,variants in checked:
                for _,_,data in variants.values():
                    unchanged,old=refresh_existing_cache(data,title,d2.styles)
                    need(old==title and unchanged==data,"candidate_header_cache_readback_mismatch")
        if spec is not None:
            new_plan=compile_section_plan(spec,after)
            need(new_plan["valid"] and new_plan["body_start_section"]==body_start_section
                 and not audit_plan_against_docx(new_plan,after),"candidate_format_section_plan_unverified")
            sha_check(sp.read_bytes(),expected_format_spec_sha256,"format_spec_changed_during_generation")
            result.update(school_section_plan_status="verified_same_format_spec",format_spec_sha256=expected_format_spec_sha256)
        sha_check(source.read_bytes(),expected_source_sha256,"source_changed_during_generation")
        os.link(temporary,destination)
        result.update(status="candidate_requires_native_review",source_sha256=expected_source_sha256,
                      candidate_sha256=digest(final_bytes),candidate_bytes=len(final_bytes),candidate_crc32=f"{zlib.crc32(final_bytes):08x}",
                      changed_sections=stale,changed_header_parts=sorted(changes),observations=observations,
                      required_followups=["open the exact candidate, check heading and continuation/odd-even page headers",
                        "verify every printed footer and native link in required editors",
                        "another later heading edit may leave the editor cache stale; do not claim live field refresh",
                        "directory results intentionally unchanged; native TOC remains separately unverified"])
    except (Hold,Unresolved,ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,BadZipFile,PackageNotFoundError,E.XMLSyntaxError) as exc:
        result["findings"]=[str(exc) or exc.__class__.__name__]
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("source",type=Path);p.add_argument("candidate",type=Path)
    p.add_argument("--source-sha256",required=True);p.add_argument("--body-start-section",type=int,required=True)
    p.add_argument("--expected-stale-section",type=int,action="append",required=True)
    p.add_argument("--format-spec",type=Path);p.add_argument("--format-spec-sha256")
    a=p.parse_args();r=prepare_cache_candidate(a.source,a.candidate,expected_source_sha256=a.source_sha256,
       body_start_section=a.body_start_section,expected_stale_sections=a.expected_stale_section,
       format_spec=a.format_spec,expected_format_spec_sha256=a.format_spec_sha256)
    print(json.dumps(r,ensure_ascii=False,indent=2));return 0 if r["status"]=="candidate_requires_native_review" else 2
if __name__=="__main__":raise SystemExit(main())
