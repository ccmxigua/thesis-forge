"""Guarded Word Web section-local dynamic header *candidate*, never a release receipt.

Use only on a staged copy with a separately established body section selector.
The currently supported topology is one terminal body section, unlocked simple/
bounded complex STYLEREF headers, and already explicit next-page chapter starts.
No TOC, footer, school rule, logical page numbering, or native gate is rewritten.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import zlib
from io import BytesIO
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as E

from dynamic_styleref_header_gate import parse_instruction, source_plain_text
from native_toc_folio_gate import Unresolved
from page_field_ops import inspect_docx
from section_model import compile_section_plan, audit_plan_against_docx
from semantic_contract import strict_json_loads

W="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P="http://schemas.openxmlformats.org/package/2006/relationships"
C="http://schemas.openxmlformats.org/package/2006/content-types"
N={"w":W,"r":R}
Q=lambda name:f"{{{W}}}{name}"
RID=f"{{{R}}}id"
PARSE=E.XMLParser(resolve_entities=False,no_network=True)

class Hold(ValueError): pass
def need(ok,code):
    if not ok:raise Hold(code)
def digest(data):return hashlib.sha256(data).hexdigest()
def xml(node):return E.tostring(node,encoding="UTF-8",xml_declaration=True,standalone=True)
def parse(raw):
    node=E.fromstring(raw,parser=PARSE)
    need(not node.getroottree().docinfo.doctype,"xml_doctype_unsupported")
    return node
def same(a,b):return E.tostring(a,method="c14n")==E.tostring(b,method="c14n")
def val(node):
    if node is None:return False
    v=node.get(Q("val"),"true").lower();need(v in {"0","1","true","false","on","off"},"ambiguous_boolean")
    return v in {"1","true","on"}
def field_flag(node,name):
    v=node.get(Q(name),"false").lower();need(v in {"0","1","true","false","on","off"},"ambiguous_field_flag")
    return v in {"1","true","on"}
def check_header_field_markers(header):
    need(not any(len(n) for n in header.iter(Q("t"))), "header_cache_markup_unsupported")
    for marker in header.iter(Q("fldSimple"),Q("fldChar")):
        need(not field_flag(marker,"fldLock") and not field_flag(marker,"dirty"),
             "dynamic_header_field_locked_or_dirty")

def style_chain(st, styles):
    seen=set()
    while st:
        need(st in styles and st not in seen,"ambiguous_style_inheritance")
        seen.add(st);yield styles[st]
        parent=styles[st].base_style
        st=parent.style_id if parent is not None else None
def style_id(p):
    ids=p.xpath("./w:pPr/w:pStyle/@w:val",namespaces=N)
    need(len(ids)<=1,"ambiguous_paragraph_style")
    return ids[0] if ids else None
def effective_pflag(p,name,styles,default_style):
    own=p.find(f"{Q('pPr')}/{Q(name)}")
    if own is not None:return val(own)
    for st in style_chain(style_id(p) or default_style,styles):
        opt=st.element.find(f"{Q('pPr')}/{Q(name)}")
        if opt is not None:return val(opt)
    return False

def refs(section,kind):
    data={}
    for ref in section.findall(Q(kind+"Reference")):
        typ=ref.get(Q("type"));rid=ref.get(RID)
        need(typ in {"default","even","first"} and typ not in data and rid,"ambiguous_story_reference")
        data[typ]=rid
    return data

def story(z,relmap,rid,kind):
    r=relmap.get(rid)
    need(r is not None and r.get("Type")==f"{R}/{kind}" and r.get("TargetMode") is None,"invalid_story_relationship")
    target=r.get("Target","")
    need(re.fullmatch(fr"{kind}[0-9]+\.xml",target),"unsupported_story_part_target")
    name="word/"+target
    need(name in z.namelist(),"missing_story_part")
    return name

def has_fields(h):
    return bool(h.xpath(".//w:fldSimple|.//w:fldChar|.//w:instrText",namespaces=N))

def static_even(z,name):
    h=parse(z.read(name))
    need(not has_fields(h),"active_even_header_field_not_supported")
    # Existing plain parity-specific institutional title is copied by reference,
    # never replaced by the chapter name. Unsupported payloads HOLD instead.
    need(not h.xpath(".//w:drawing|.//w:pict|.//w:tbl|.//w:object|.//w:sdt|.//w:ins|.//w:del|.//w:txbxContent|.//w:hyperlink|.//w:vanish|.//w:webHidden|.//w:specVanish",namespaces=N),
         "active_even_header_content_unsupported")
    need(bool("".join(h.xpath(".//w:t/text()",namespaces=N)).strip()),"active_even_header_empty")

def dynamic_partition(raw,styles):
    """One paragraph, one unlocked supported field, direct cached result runs."""
    h=parse(raw)
    need(h.tag==Q("hdr") and len(h)==1 and h[0].tag==Q("p"),"header_paragraph_structure_unsupported")
    p=h[0]
    need(not h.xpath(".//w:ins|.//w:del|.//w:moveFrom|.//w:moveTo|.//w:drawing|.//w:pict|.//w:tbl|.//w:object|.//w:sdt|.//w:hyperlink|.//w:vanish|.//w:webHidden|.//w:specVanish",namespaces=N),
         "dynamic_header_content_unsupported")
    check_header_field_markers(h)
    children=[c for c in p if c.tag!=Q("pPr")]
    need(len(p.findall(Q("pPr")))<=1,"header_paragraph_structure_unsupported")
    if len(children)==1 and children[0].tag==Q("fldSimple"):
        f=children[0]
        instruction=f.get(Q("instr"),"")
        result_runs=list(f)
        need(all(r.tag==Q("r") for r in result_runs),"dynamic_header_result_structure_unsupported")
    else:
        # Bounded complex form: dedicated run for begin, one or more pure
        # instruction runs, dedicated separator, pure cached runs, end.
        need(len(children)>=4 and all(r.tag==Q("r") for r in children),"dynamic_header_complex_structure_unsupported")
        def payload(r):return [c for c in r if c.tag!=Q("rPr")]
        states=[payload(r) for r in children]
        need(all(len(x)==1 for x in states),"dynamic_header_complex_structure_unsupported")
        flat=[x[0] for x in states]
        need(flat[0].tag==Q("fldChar") and flat[0].get(Q("fldCharType"))=="begin"
             and flat[-1].tag==Q("fldChar") and flat[-1].get(Q("fldCharType"))=="end",
             "dynamic_header_complex_structure_unsupported")
        sep=[i for i,x in enumerate(flat) if x.tag==Q("fldChar") and x.get(Q("fldCharType"))=="separate"]
        need(len(sep)==1 and sep[0]>=2 and all(x.tag==Q("instrText") for x in flat[1:sep[0]]),
             "dynamic_header_complex_structure_unsupported")
        instruction="".join(x.text or "" for x in flat[1:sep[0]])
        result_runs=children[sep[0]+1:-1]
    need(bool(result_runs),"dynamic_header_result_missing")
    for r in result_runs:
        need(len(r.findall(Q("rPr")))<=1 and len(r.findall(Q("t")))==1
             and all(c.tag in {Q("rPr"),Q("t")} for c in r),"dynamic_header_result_structure_unsupported")
    # Do not collapse genuinely different formatting in a multi-run cache.
    def format_key(r):
        rpr=r.find(Q("rPr"))
        return E.tostring(rpr,method="c14n") if rpr is not None else b""
    need(len({format_key(r) for r in result_runs})==1,"dynamic_header_result_format_mixed")
    sid,mode=parse_instruction(instruction,styles)
    return h,instruction,sid,mode,result_runs

def cache(raw,title,styles):
    h,instruction,sid,mode,runs=dynamic_partition(raw,styles)
    for i,r in enumerate(runs):
        t=r.find(Q("t"));t.text=title if i==0 else ""
        if i==0 and (title.startswith(" ") or title.endswith(" ")):
            t.set("{http://www.w3.org/XML/1998/namespace}space","preserve")
    # Keep every run, instruction, style, border, and other formatting node.
    from header_cache_xml import replace_header_cache
    return replace_header_cache(raw,h,[r.find(Q("t")) for r in runs])

def require_unambiguous_school_boundary_authority(spec):
    """Hold on explicit boundary properties not proven equivalent to new sections.

    The current candidate does not rebind per-heading school property/role
    requirements. Even a false direct pageBreakBefore may require absence of
    a forced break under that authority; no physical-page equivalence is
    inferred. Apply the guard to nested roles/requirements and appendix
    contracts, including future explicit parity binding keys. A literal false
    page_break_each in the existing appendix schema imposes no new-break duty.
    """
    def key(value):return re.sub(r"[^a-z0-9]","",str(value).casefold())
    direct={"pagebreakbefore"}
    appendix={"pagebreakeach"}
    parity={
      "pageparity","requiredpageparity","startpageparity","chapterstartparity","appendixstartparity",
      "startonoddpage","startonevenpage","oddpagestart","evenpagestart",
      "startoddpage","startevenpage","beginonoddpage","beginonevenpage",
    }
    section_start={"sectionstart","sectionstarttype","sectiontype","starton","startpagetype"}
    def walk(node,path=()):
        if isinstance(node,list):
            for i,x in enumerate(node):walk(x,path+(str(i),))
        elif isinstance(node,dict):
            for name,value in node.items():
                p=path+(str(name),); k=key(name)
                conflict=k in direct or (k in appendix and value is not False) or k in parity
                if k in section_start:
                    # Explicit nextPage matches this strategy; all other
                    # values may govern parity/continuity and are unsupported.
                    conflict |= not isinstance(value,str) or key(value)!="nextpage"
                if k in {"property","propertypath","propertykey","leaf","field"} and isinstance(value,str):
                    leaf=key(re.split(r"[./]",value)[-1])
                    conflict |= leaf in direct|appendix|parity|section_start
                need(not conflict,"school_page_boundary_authority_conflict:"+".".join(p))
                walk(value,p)
    walk(spec)

def unique_section_elements(body):
    sections=body.xpath("./w:p/w:pPr/w:sectPr|./w:sectPr",namespaces=N)
    need(sections and sections[-1] is body[-1] and len(sections)==len(body.xpath(".//w:sectPr",namespaces=N)),
         "body_section_structure_unresolved")
    return sections

def header_write_sections(body):
    """Reject misplaced or ambiguous source properties before any header preparation."""
    from section_property_order import inspect_section_order
    sections = unique_section_elements(body)
    issues = []
    for number, section in enumerate(sections, 1):
        _, finding = inspect_section_order(section)
        if finding:
            issues.append(f"{number}={finding['code']}")
    need(not issues, "header_section_order_unresolved[" + ",".join(issues) + "]")
    return sections

def source_heading(p,styles,sid):
    need(p.getparent().tag==Q("body") and style_id(p)==sid,"chapter_style_ambiguous")
    title=source_plain_text(p)
    need(not p.xpath(".//w:hyperlink|.//w:sdt|.//w:tab|.//w:commentRangeStart|.//w:commentRangeEnd|.//w:permStart|.//w:permEnd",namespaces=N),
         "chapter_source_complex")
    for st in style_chain(sid,styles):
        need(st.element.find(f"{Q('pPr')}/{Q('numPr')}") is None and not any(n.tag in {Q("vanish"),Q("webHidden"),Q("specVanish")} for n in st.element.iter()),
             "chapter_numbered_or_hidden_style")
        pb=st.element.find(f"{Q('pPr')}/{Q('pageBreakBefore')}")
        need(not val(pb),"inherited_chapter_page_break_unsupported")
    return title

def analyze(source,raw,z,body_start_section):
    need(len(z.namelist())==len(set(z.namelist())) and z.testzip() is None,"invalid_zip")
    need(not any(n.startswith("_xmlsignatures/") or n.lower().endswith("vbaproject.bin") for n in z.namelist()),
         "signed_or_macro_package_unsupported")
    from saved_docx_guard import (check_cache_write_scope, check_footer, check_style_defaults,
                                   check_title_runs, check_visibility)
    check_cache_write_scope(z)
    d=Document(BytesIO(raw));styles={s.style_id:s for s in d.styles}
    need(len(styles)==len(d.styles),"style_id_duplicate")
    check_style_defaults(d.styles.element,styles)
    defaults=[s.style_id for s in d.styles if s.type==1 and s.element.get(Q("default"),"0") in {"1","true","on"}]
    need(len(defaults)<=1,"default_style_ambiguous")
    default_style=defaults[0] if defaults else None
    doc=parse(z.read("word/document.xml"));body=doc.find(Q("body"))
    need(body is not None,"body_missing")
    sections=header_write_sections(body)
    need(isinstance(body_start_section,int) and not isinstance(body_start_section,bool)
         and body_start_section==len(sections),"one_terminal_body_section_required")
    old_body=sections[-1]
    allowed={Q(n) for n in ("headerReference","footerReference","type","pgSz","pgMar","pgNumType","cols","docGrid")}
    need(all(c.tag in allowed for c in old_body),"body_section_properties_unsupported")
    for k in ("type","pgSz","pgMar","pgNumType","cols","docGrid"):
        need(len(old_body.findall(Q(k)))<=1,"body_section_property_ambiguous")
    typ=old_body.find(Q("type"))
    need(typ is None or typ.get(Q("val"))=="nextPage","body_section_boundary_parity_unsupported")
    cols=old_body.find(Q("cols"))
    need(cols is None or (cols.get(Q("num"),"1")=="1" and not list(cols)),"body_section_columns_unsupported")
    pn=old_body.find(Q("pgNumType"))
    need(pn is not None and set(pn.attrib)<= {Q("fmt"),Q("start")}
         and pn.get(Q("fmt"),"decimal")=="decimal" and re.fullmatch(r"[1-9][0-9]*",pn.get(Q("start"),"")),"explicit_body_decimal_restart_required")
    settings=parse(z.read("word/settings.xml"))
    need(not settings.xpath(".//w:numRestart[@w:val='eachSect'] | .//w:documentProtection",namespaces=N),"section_sensitive_notes_or_protection")
    need(len(settings.findall(Q("evenAndOddHeaders")))<=1,"odd_even_setting_ambiguous")
    even=val(settings.find(Q("evenAndOddHeaders")))
    rels=parse(z.read("word/_rels/document.xml.rels")); relmap={r.get("Id"):r for r in rels}
    need(len(relmap)==len(rels) and None not in relmap,"document_relationship_ambiguous")
    href=refs(old_body,"header");fref=refs(old_body,"footer")
    need({"default",*(["even"] if even else [])}<=href.keys(),"active_header_reference_missing")
    need({"default",*(["even"] if even else [])}<=fref.keys(),"active_footer_reference_missing")
    # Explicit active PAGE stories are bound and never rewritten.
    source_evidence=inspect_docx(source,archive=z)
    need(not source_evidence["findings"] and source_evidence["section_count"]==len(sections),"source_section_audit_failed")
    need(not source_evidence["sections"][-1]["titlePg"],"active_first_page_story_unsupported")
    need(source_evidence["sections"][-1]["evenAndOdd"]==even,"source_parity_audit_disagreement")
    for v in ["default"]+(["even"] if even else []):
        x=source_evidence["sections"][-1]["stories"]["footer"][v]
        need(x["explicit"] and not x["broken_relationship"] and len(x["page_fields"])==1 and not x["malformed_fields"],"active_page_footer_unresolved")
        fname=story(z,relmap,fref[v],"footer")
        check_footer(z.read(fname),styles)
    # Front matter is immutable. Do not accept an existing active dynamic
    # story there (could rely on unknown source scope/default inheritance).
    inherited={}
    for sec in sections[:-1]:
        inherited.update(refs(sec,"header"))
        active=["default"]+(["first"] if val(sec.find(Q("titlePg"))) else [])+(["even"] if even else [])
        for v in active:
            if v in inherited:
                h=parse(z.read(story(z,relmap,inherited[v],"header")))
                need(not re.search(r"\bSTYLEREF\b","".join(h.xpath(".//w:instrText/text()",namespaces=N))+" "+" ".join(h.xpath(".//w:fldSimple/@w:instr",namespaces=N)),re.I),
                     "front_dynamic_header_scope_unsupported")
    dynamic={}
    for v in ["default"]+(["even"] if even else []):
        name=story(z,relmap,href[v],"header")
        raw=z.read(name)
        check_visibility(parse(raw),styles)
        if v=="even" and not has_fields(parse(raw)):
            static_even(z,name);continue
        need("word/_rels/"+Path(name).name+".rels" not in z.namelist(),"dynamic_header_relationship_unsupported")
        _,instruction,sid,mode,_=dynamic_partition(raw,d.styles)
        dynamic[v]={"name":name,"raw":raw,"style":sid,"mode":mode,"instruction":instruction}
    need("default" in dynamic and len({(x["style"],x["mode"]) for x in dynamic.values()})==1,"dynamic_variant_semantics_differ")
    sid=dynamic["default"]["style"]
    need(default_style is None or not any(s.style_id==sid for s in style_chain(default_style,styles)),"implicit_chapter_style")
    start=0 if len(sections)==1 else body.index(sections[-2].getparent().getparent())+1
    direct=list(body)
    all_titles=Counter(re.sub(r"\s+","","".join(x.xpath(".//w:t/text()",namespaces=N))) for x in body.iter(Q("p")))
    heads=[]
    for p in body.iter(Q("p")):
        chain=list(style_chain(style_id(p) or default_style,styles))
        if not any(s.style_id==sid for s in chain):continue
        need(style_id(p)==sid and p.getparent() is body and direct.index(p)>=start,"chapter_scope_or_derived_style_ambiguous")
        check_visibility(p,styles)
        check_title_runs(list(p.findall(Q("r"))))
        title=source_heading(p,styles,sid)
        need(all_titles[re.sub(r"\s+","",title)]==1,"chapter_title_ambiguous")
        heads.append((direct.index(p),p,title))
    need(len(heads)>=2 and heads[0][0]==start,"body_start_or_chapter_scope_unresolved")
    need(not heads[0][1].xpath("./w:pPr/w:pageBreakBefore",namespaces=N)
         or not effective_pflag(heads[0][1],"pageBreakBefore",styles,default_style),"first_chapter_double_page_break")
    for child in direct[start:-1]:
        need(not any(n.tag in {Q(x) for x in ("ins","del","moveFrom","moveTo","sectPrChange","pPrChange","altChunk")} for n in child.iter()),"body_revision_or_opaque_content")
    for idx,p,title in heads[1:]:
        ppr=p.find(Q("pPr"));breaks=ppr.findall(Q("pageBreakBefore"))
        need(len(breaks)==1 and val(breaks[0]),"chapter_explicit_next_page_boundary_required")
        prior=direct[idx-1]
        need(prior.tag==Q("p") and prior not in [h[1] for h in heads]
             and not prior.xpath(".//w:sectPr|.//w:br|.//w:lastRenderedPageBreak|.//w:fldChar|.//w:fldSimple|.//w:drawing|.//w:object",namespaces=N)
             and not effective_pflag(prior,"keepNext",styles,default_style),"preceding_boundary_host_unsafe")
    return doc,body,sections,rels,relmap,d,heads,dynamic,source_evidence


NAMED_HEADING_ONE = ' STYLEREF "Heading 1" '
NUMBERED_HEADING_ONE = ' STYLEREF 1 '


def check_heading_one_definitions(root):
    """Only an explicit, unique built-in first level and no competing token."""
    need(root.tag == Q("styles"), "anonymous_operand_styles_missing")
    targets = []
    for style in root.findall(Q("style")):
        sid = style.get(Q("styleId"), "")
        names = style.xpath("./w:name/@w:val", namespaces=N)
        aliases = [item for group in style.xpath("./w:aliases/@w:val", namespaces=N)
                   for item in group.split(",")]
        is_target = sid == "Heading1"
        if is_target:
            need(style.get(Q("type")) == "paragraph" and not field_flag(style, "customStyle")
                 and names == ["heading 1"] and len(style.findall(Q("name"))) == 1
                 and style.find(Q("autoRedefine")) is None
                 and len(style.findall(Q("pPr"))) == 1
                 and style.xpath("./w:pPr/w:outlineLvl/@w:val", namespaces=N) == ["0"],
                 "anonymous_operand_builtin_heading_required")
            targets.append(style)
        else:
            need(not style.xpath("./w:pPr/w:outlineLvl[@w:val='0']", namespaces=N),
                 "anonymous_operand_ambiguous_outline")
        tokens = aliases if is_target else [sid, *names, *aliases]
        need(not any("".join(t.split()).casefold() in {"heading1", "1"} for t in tokens),
             "anonymous_operand_ambiguous_identifier")
    need(len(targets) == 1, "anonymous_operand_builtin_heading_required")


def heading_one_scope(z, dynamic, before):
    """Synthetic pre-TOC split only. Never repurpose an existing story."""
    from saved_docx_guard import inspect_structure
    from native_toc_folio_gate import footer_identity

    inspect_structure(z, for_write=True)
    settings = parse(z.read("word/settings.xml"))
    need(not val(settings.find(Q("updateFields"))) and settings.find(Q("linkStyles")) is None,
         "anonymous_operand_automatic_update")
    part = dynamic["default"]
    need(set(dynamic) == {"default"} and not before["sections"][-1]["evenAndOdd"]
         and part["style"] == "Heading1" and part["instruction"] == NAMED_HEADING_ONE,
         "anonymous_operand_expected_named_heading_one")
    for name in z.namelist():
        if name.endswith(".rels"):
            need(not any(r.get("TargetMode") == "External" for r in parse(z.read(name))),
                 "anonymous_operand_external_relationship")
        if not name.startswith("word/") or not name.endswith(".xml"):
            continue
        root = parse(z.read(name))
        if name in ("word/styles.xml", "word/stylesWithEffects.xml"):
            check_heading_one_definitions(root)
        elif name == "word/document.xml":
            need(not root.xpath(".//w:outlineLvl|.//w:sdt|.//w:hyperlink", namespaces=N),
                 "anonymous_operand_body_scope")
        if name == part["name"]:
            continue
        if re.fullmatch(r"word/footer[0-9]+\.xml", name) and has_fields(root):
            footer_identity(root)
        else:
            need(not has_fields(root), "anonymous_operand_additional_field")
    return {"anonymous_only": True, "before": NAMED_HEADING_ONE, "after": NUMBERED_HEADING_ONE,
            "source_part": part["name"], "parts": {}}


def number_heading_one(raw, styles):
    """Replace one literal, then prove byte reversibility and re-resolve the field."""
    root, code, sid, mode, _ = dynamic_partition(raw, styles)
    nodes = list(root.iter(Q("instrText")))
    old, new = NAMED_HEADING_ONE.encode(), NUMBERED_HEADING_ONE.encode()
    need(len(nodes) == 1 and not len(nodes[0]) and code == NAMED_HEADING_ONE
         and nodes[0].get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
         and raw.count(old) == 1 and new not in raw,
         "anonymous_operand_one_literal_required")
    updated = raw.replace(old, new, 1)
    nodes[0].text = NUMBERED_HEADING_ONE
    checked, instruction, new_sid, new_mode, _ = dynamic_partition(updated, styles)
    need((sid, mode) == (new_sid, new_mode) == ("Heading1", "first")
         and instruction == NUMBERED_HEADING_ONE and same(root, checked)
         and updated.replace(new, old, 1) == raw, "anonymous_operand_delta_unresolved")
    return updated


def prepare_candidate(source,destination,*,expected_sha256,body_start_section,format_spec=None,expected_format_spec_sha256=None,
                      anonymous_heading_one_number=False):
    source,destination=Path(source),Path(destination)
    result={"protocol":"word_web_section_local_styleref_candidate_v1","status":"hold","native_verified":False,
            "submission_ready":False,"toc_repair":False,"requires_section_plan_recompile":True,"school_section_plan_status":"not_supplied_diagnostic_candidate_only","findings":[]}
    temp=None
    try:
        need(source.is_file() and source.suffix.lower()==".docx" and destination.suffix.lower()==".docx", "docx_paths_required")
        need(source.resolve()!=destination.resolve() and not destination.exists() and not destination.is_symlink(),"destination_must_be_new")
        raw=source.read_bytes();need(re.fullmatch(r"[a-f0-9]{64}",expected_sha256 or "") and digest(raw)==expected_sha256,"source_sha256_mismatch")
        need(type(anonymous_heading_one_number) is bool, "anonymous_operand_option_invalid")
        if anonymous_heading_one_number:
            need(format_spec is None and expected_format_spec_sha256 is None, "anonymous_operand_school_scope")
            need(not source.is_symlink(), "anonymous_operand_source_alias")
        spec=None
        need((format_spec is None)==(expected_format_spec_sha256 is None),"paired_format_spec_binding_required")
        if format_spec is not None:
            specpath=Path(format_spec)
            specraw=specpath.read_bytes()
            need(re.fullmatch(r"[a-f0-9]{64}",expected_format_spec_sha256 or "") and digest(specraw)==expected_format_spec_sha256,
                 "format_spec_sha256_mismatch")
            spec=strict_json_loads(specraw.decode("utf-8"))
            need(isinstance(spec,dict),"format_spec_invalid")
            require_unambiguous_school_boundary_authority(spec)
        with ZipFile(BytesIO(raw)) as z:
            doc,body,secs,rels,relmap,d,heads,dynamic,before=analyze(source,raw,z,body_start_section)
            control = heading_one_scope(z, dynamic, before) if anonymous_heading_one_number else None
            original_count=len(z.namelist())
            if spec is not None:
                plan=compile_section_plan(spec,before)
                need(plan["valid"] and plan["body_start_section"]==body_start_section
                     and not audit_plan_against_docx(plan,before),"source_format_section_plan_unverified")
            original=copy.deepcopy(secs[-1])
            old_document=parse(z.read("word/document.xml"))
            front=unique_section_elements(old_document.find(Q("body")))[:-1]
            content=parse(z.read("[Content_Types].xml"))
            used=set(relmap);names=set(z.namelist());new={}
            # Do not repurpose an existing orphaned OPC override or target.
            names.update(x.get("PartName","").lstrip("/") for x in content if x.tag==f"{{{C}}}Override")
            names.update("word/"+x.get("Target","") for x in rels if x.get("TargetMode") is None)
            titles=[h[2] for h in heads]
            def fresh_header(raw,title):
                n=1
                while f"word/header{n}.xml" in names:n+=1
                name=f"word/header{n}.xml";names.add(name)
                k=1
                while f"rId{k}" in used:k+=1
                rid=f"rId{k}";used.add(rid)
                E.SubElement(rels,f"{{{P}}}Relationship",Id=rid,Type=f"{R}/header",Target=f"header{n}.xml")
                E.SubElement(content,f"{{{C}}}Override",PartName="/"+name,ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml")
                cached = cache(raw,title,d.styles)
                new[name] = cached if control is None else number_heading_one(cached, d.styles)
                if control is not None:
                    control["parts"][name] = {"before_sha256": digest(cached), "after_sha256": digest(new[name])}
                return rid
            bindings=[{v:fresh_header(x["raw"],title) for v,x in dynamic.items()} for title in titles]
            def local_section(i):
                s=copy.deepcopy(original)
                for ref in s.findall(Q("headerReference")):
                    v=ref.get(Q("type"))
                    if v in bindings[i]:ref.set(RID,bindings[i][v])
                if i:s.find(Q("pgNumType")).attrib.pop(Q("start"))
                return s
            moved=[]
            for i,(idx,p,_) in enumerate(heads[1:],1):
                ppr=p.find(Q("pPr"));pb=ppr.find(Q("pageBreakBefore"))
                prior=body[idx-1]; pr=prior.find(Q("pPr"));created=pr is None
                if created:pr=E.Element(Q("pPr"));prior.insert(0,pr)
                moved.append((idx,ppr.index(pb),copy.deepcopy(pb),created))
                ppr.remove(pb);pr.append(local_section(i-1))
            body.replace(secs[-1],local_section(len(heads)-1))
            # Independently reverse the structural changes to prove no other
            # paragraph/TOC/bookmark/section payload changed.
            inverse=copy.deepcopy(doc);ib=inverse.find(Q("body"));ib.replace(ib[-1],copy.deepcopy(original))
            for idx,pos,pb,created in moved:
                pr=ib[idx-1].find(Q("pPr"));pr.remove(pr.find(Q("sectPr")))
                if created:ib[idx-1].remove(pr)
                ib[idx].find(Q("pPr")).insert(pos,pb)
            need(same(inverse,old_document),"unexpected_body_or_toc_change")
            new_secs=header_write_sections(body)
            need(len(new_secs)==len(secs)+len(heads)-1 and all(same(a,b) for a,b in zip(front,new_secs[:-len(heads)])),
                 "unexpected_front_section_change")
            updates={"[Content_Types].xml":xml(content),"word/_rels/document.xml.rels":xml(rels),"word/document.xml":xml(doc)}
            # No source write, no replacement of an existing candidate.
            with NamedTemporaryFile(dir=destination.parent,suffix=".docx",delete=False) as f:temp=Path(f.name)
            with ZipFile(temp,"w") as out:
                out.comment=z.comment
                for n in z.infolist():out.writestr(copy.copy(n),updates.get(n.filename,z.read(n.filename)))
                for name,data in new.items():out.writestr(name,data,compress_type=ZIP_DEFLATED)
            with ZipFile(temp) as check:
                need(check.comment==z.comment and check.testzip() is None and set(check.namelist())==set(z.namelist())|set(new),"candidate_zip_integrity_failed")
                need(all(check.read(n)==z.read(n) for n in z.namelist() if n not in updates),"unapproved_package_member_change")
                if control is not None:
                    need(len(new) == len(heads) and all(check.read(n) == data for n, data in new.items()),
                         "anonymous_operand_output_unverified")
                    saved_rels = {r.get("Id"): r for r in parse(check.read("word/_rels/document.xml.rels"))}
                    saved_body = parse(check.read("word/document.xml")).find(Q("body"))
                    saved_chapters = header_write_sections(saved_body)[-len(heads):]
                    selected = [story(check, saved_rels, refs(sec, "header")["default"], "header")
                                for sec in saved_chapters]
                    need(selected == list(new), "anonymous_operand_header_binding")
        after=inspect_docx(temp)
        need(not after["findings"] and after["section_count"]==len(before["sections"])+len(heads)-1,"candidate_section_audit_failed")
        # Compare every prior section and every nonheader story to the input.
        n=body_start_section-1
        need(before["sections"][:n]==after["sections"][:n],"front_section_evidence_changed")
        source_section=before["sections"][-1]
        for i,sec in enumerate(after["sections"][n:]):
            expected=copy.deepcopy(source_section["page_number"])
            if i:expected.update(start=None,restart=False)
            need(sec["page_number"]==expected and sec["titlePg"]==source_section["titlePg"]
                 and sec["evenAndOdd"]==source_section["evenAndOdd"] and sec["stories"]["footer"]==source_section["stories"]["footer"],
                 "candidate_page_footer_contract_changed")
        if spec is not None:
            new_plan=compile_section_plan(spec,after)
            need(new_plan["valid"] and new_plan["body_start_section"]==body_start_section
                 and not audit_plan_against_docx(new_plan,after),"candidate_format_section_plan_unverified")
            need(digest(specpath.read_bytes())==expected_format_spec_sha256,"format_spec_changed_during_generation")
            result.update(school_section_plan_status="verified_same_format_spec",format_spec_sha256=expected_format_spec_sha256)
        need(digest(source.read_bytes())==expected_sha256,"source_changed_during_generation")
        data=temp.read_bytes();os.link(temp,destination) # atomic no-clobber publication of the *local candidate* only
        result.update(status="candidate_requires_native_review",source_sha256=expected_sha256,
                      candidate_sha256=digest(data),candidate_bytes=len(data),candidate_crc32=f"{zlib.crc32(data):08x}",body_start_section=body_start_section,
                      sections_before=len(before["sections"]),sections_after=len(after["sections"]),
                      headings=titles,original_members_changed=sorted(updates),new_members=sorted(new),
                      preserved_original_members=original_count-len(updates),input_members=original_count,
                      output_members=original_count+len(new),dynamic_variants=sorted(dynamic),
                      required_native_checks=["verify physical pagination/parity and logical footer values on all pages",
                        "edit a chapter title and verify original dynamic field still evaluates correctly",
                        "native TOC whole refresh and cached page values must be independently reverified; no repair claimed",
                        "reject any missing/wrong header, footer, link, or changed pagination in Word and WPS"])
        if control is not None:
            result["operand_control"] = control
            result["required_native_checks"].append(
                "Compare matching paper Print, editing view, saved cache and reopen after a real heading change")
    except (Hold,Unresolved,BadZipFile,PackageNotFoundError,ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,E.XMLSyntaxError) as exc:
        result["findings"]=[str(exc) or exc.__class__.__name__]
    finally:
        if temp is not None:temp.unlink(missing_ok=True)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("source",type=Path);p.add_argument("candidate",type=Path)
    p.add_argument("--source-sha256",required=True);p.add_argument("--body-start-section",type=int,required=True)
    p.add_argument("--format-spec",type=Path,help="exact previously accepted format spec; recommended for school-bound preparation")
    p.add_argument("--format-spec-sha256",help="required with --format-spec; binds the same rule set before and after")
    p.add_argument("--anonymous-heading-one-number",action="store_true",
                   help="anonymous pre-TOC probe only: use STYLEREF 1 in newly created Heading 1 chapter stories")
    a=p.parse_args();r=prepare_candidate(a.source,a.candidate,expected_sha256=a.source_sha256,body_start_section=a.body_start_section,
                                     format_spec=a.format_spec,expected_format_spec_sha256=a.format_spec_sha256,
                                     anonymous_heading_one_number=a.anonymous_heading_one_number)
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 0 if r["status"]=="candidate_requires_native_review" else 2

if __name__=="__main__":raise SystemExit(main())
