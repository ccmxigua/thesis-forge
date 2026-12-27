"""Exact-source independent section REF cache preparation; no live/native pass."""
from pathlib import Path
from zipfile import ZipFile,BadZipFile
from hashlib import sha256
from io import BytesIO
from collections import Counter
from tempfile import NamedTemporaryFile
import argparse,copy,json,re,os
from lxml import etree as E
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from word_web_header_candidate import (W,R,N,Q,need,digest,xml,parse,same,val,field_flag,style_chain,style_id,effective_pflag,refs,source_heading,unique_section_elements,has_fields)
from word_web_section_header_cache_refresh import part_for
from page_field_ops import inspect_docx
from saved_docx_guard import (check_footer, check_style_defaults, check_title_runs,
                              check_visibility, inspect_structure, RESTRICTED_NAMES)
from uno_toc_evidence import _level
from docx.text.paragraph import Paragraph
SPACE="{http://www.w3.org/XML/1998/namespace}space"
def ref_partition(raw):
    """One paragraph, one unlocked supported field, direct cached result runs."""
    h=parse(raw)
    need(h.tag==Q("hdr") and len(h)==1 and h[0].tag==Q("p"),"header_paragraph_structure_unsupported")
    p=h[0]
    need(not h.xpath(".//w:ins|.//w:del|.//w:moveFrom|.//w:moveTo|.//w:drawing|.//w:pict|.//w:tbl|.//w:object|.//w:sdt|.//w:hyperlink|.//w:vanish|.//w:webHidden|.//w:specVanish",namespaces=N),
         "dynamic_header_content_unsupported")
    children=[c for c in p if c.tag!=Q("pPr")]
    need(len(p.findall(Q("pPr")))<=1,"header_paragraph_structure_unsupported")
    if len(children)==1 and children[0].tag==Q("fldSimple"):
        f=children[0]
        need(not field_flag(f,"fldLock") and not field_flag(f,"dirty"),"dynamic_header_field_locked_or_dirty")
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
        need(not field_flag(flat[0],"fldLock") and not field_flag(flat[0],"dirty"),"dynamic_header_field_locked_or_dirty")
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
    match=re.fullmatch(r'\s*REF\s+([A-Za-z][A-Za-z0-9_]{0,39})\s*',instruction,re.I)
    need(match is not None,"ref_operand_or_switch_unsupported")
    return h,instruction,match[1],result_runs

def bind_ref(z,raw,bindings):
    need(len(z.namelist())==len(set(z.namelist())) and sum(i.file_size for i in z.infolist())<=512*1024*1024 and z.testzip() is None,'source_package_unresolved')
    need(not any(n.startswith('_xmlsignatures/') or n.lower().endswith('vbaproject.bin') for n in z.namelist()),'signed_or_macro_package_unsupported')
    doc=Document(BytesIO(raw));styles={s.style_id:s for s in doc.styles};need(len(styles)==len(doc.styles),'style_id_duplicate')
    check_style_defaults(parse(z.read('word/styles.xml')), styles)
    defaults=[s.style_id for s in doc.styles if s.type==1 and s.element.get(Q('default'),'0').lower() in {'1','true','on'}];need(len(defaults)<=1,'default_style_ambiguous');default=defaults[0] if defaults else None
    body=parse(z.read('word/document.xml')).find(Q('body'));sections=unique_section_elements(body)
    need(type(bindings) is dict and len(bindings)>=2 and all(type(k) is int and type(v) is str for k,v in bindings.items()) and sorted(bindings)==list(range(min(bindings),len(sections)+1)) and min(bindings)>=1 and len({v.casefold() for v in bindings.values()})==len(bindings),'explicit_terminal_section_bookmark_bindings_required')
    settings=parse(z.read('word/settings.xml'));need(len(settings.findall(Q('evenAndOddHeaders')))<=1 and not val(settings.find(Q('evenAndOddHeaders'))),'odd_even_scope_unsupported')
    rel_doc=parse(z.read('word/_rels/document.xml.rels'));rels={x.get('Id'):x for x in rel_doc};need(len(rels)==len(rel_doc) and None not in rels,'document_relationship_ambiguous')
    all_refs=Counter(part_for(z,rels,r,'header') for s in sections for r in refs(s,'header').values())
    starts=list(body.iter(Q('bookmarkStart')));ends=list(body.iter(Q('bookmarkEnd')));other_names=[]
    for name in z.namelist():
        if name.startswith('word/') and name.endswith('.xml') and name!='word/document.xml':
            other_names.extend(parse(z.read(name)).xpath('.//w:bookmarkStart/@w:name',namespaces=N))
    prev=-1;result=[];heading_style=None;titles=[]
    for i,s in enumerate(sections,1):
        end=body.index(s if s is body[-1] else s.getparent().getparent());kids=list(body)[prev+1:end+1];prev=end
        if i not in bindings:continue
        typ=s.find(Q('type'));pn=s.find(Q('pgNumType'))
        need(all(len(s.findall(Q(k)))<=1 for k in ('type','pgNumType','titlePg')) and (typ is None or typ.get(Q('val'))=='nextPage') and s.find(Q('titlePg')) is None,'body_section_boundary_unsupported')
        need(pn is None or (set(pn.attrib)<={Q('fmt'),Q('start')} and pn.get(Q('fmt'),'decimal')=='decimal'),'body_page_numbering_unresolved')
        if i==min(bindings):need(pn is not None and re.fullmatch(r'[1-9][0-9]*',pn.get(Q('start'),'')),'explicit_first_body_start_required')
        else:need(pn is None or pn.get(Q('start')) is None,'later_body_restart_unsupported')
        href=refs(s,'header');fref=refs(s,'footer');need(set(href)=={'default'} and set(fref)=={'default'},'explicit_default_story_required')
        part=part_for(z,rels,href['default'],'header');need(all_refs[part]==1 and 'word/_rels/'+Path(part).name+'.rels' not in z.namelist(),'shared_or_related_header_unresolved')
        h,code,bookmark,runs=ref_partition(z.read(part));need(bookmark==bindings[i] and bookmark.casefold() not in {x.casefold() for x in other_names},'ref_bookmark_binding_mismatch')
        need(kids and kids[0].tag==Q('p'),'section_heading_missing');p=kids[0];sid=style_id(p)
        need(sid and sid in styles and _level(Paragraph(doc._element.body[body.index(p)],doc._body))==0 and not effective_pflag(p,'pageBreakBefore',styles,default),'section_first_heading_identity_unresolved')
        check_title_runs(list(p.findall(Q("r"))))
        check_visibility(p, styles)
        check_visibility(h, styles)
        check_footer(z.read(part_for(z, rels, fref["default"], "footer")), styles)
        if heading_style is None:heading_style=sid
        need(heading_style==sid,'body_heading_style_mismatch');title=source_heading(p,styles,sid);titles.append(title)
        matches=[x for child in kids for x in child.iter(Q('p')) if any(st.style_id==sid for st in style_chain(style_id(x) or default,styles))]
        need(matches==[p],'single_section_heading_required')
        found=[x for x in starts if x.get(Q('name'),'').casefold()==bookmark.casefold()];need(len(found)==1,'stable_bookmark_name_ambiguous');start=found[0];need(start.get(Q('name'))==bookmark,'stable_bookmark_case_identity_unresolved');bid=start.get(Q('id'));end_nodes=[x for x in ends if x.get(Q('id'))==bid]
        need(bid and len([x for x in starts if x.get(Q('id'))==bid])==1 and len(end_nodes)==1 and start.getparent() is p and end_nodes[0].getparent() is p,'stable_bookmark_range_unresolved')
        end_node=end_nodes[0];children=list(p);a,b=children.index(start),children.index(end_node)
        need(a<b and all(a<children.index(x)<b for x in children if x.tag==Q('r')) and all(x.tag in {Q('pPr'),Q('r'),Q('bookmarkStart'),Q('bookmarkEnd')} for x in children),'bookmark_not_entire_heading')
        need(''.join(x.text or '' for child in children[a+1:b] for x in child.iter(Q('t')))==title,'bookmark_title_text_mismatch')
        old=''.join(x.find(Q('t')).text or '' for x in runs);need(old.strip(),'header_cache_empty')
        result.append({'section':i,'bookmark':bookmark,'part':part,'instruction':code,'cached':old,'source_title':title})
    need(len(result)==len(bindings) and len(titles)==len(set(titles)),'body_title_identity_ambiguous')
    return result

def diagnose(source,bindings):
    p=Path(source);out={'status':'hold','native_verified':False,'submission_ready':False,'source_sha256':None,'observations':[],'findings':[]}
    try:
        need(p.is_file() and not p.is_symlink() and p.suffix.lower()==".docx", "source_unresolved")
        raw=p.read_bytes()
        out["source_sha256"]=digest(raw)
        with ZipFile(BytesIO(raw)) as z:
            _, restrictions = inspect_structure(z)
            out["write_restriction_markers"] = restrictions
            out["protection_markup_present"] = bool(set(RESTRICTED_NAMES).intersection(restrictions))
            out["observations"] = bind_ref(z,raw,bindings)
        out['status']='diagnostic_only'
    except (ValueError,KeyError,OSError,BadZipFile,PackageNotFoundError,E.XMLSyntaxError) as exc:out['findings'].append(str(exc))
    return out

def changed_cache(raw,title):
    root,code,name,runs=ref_partition(raw);before=parse(raw);nodes=[r.find(Q('t')) for r in runs];baseline=[(n.text,dict(n.attrib)) for n in nodes]
    for i,n in enumerate(nodes):
        n.text=title if i==0 else ''
        if (n.text or '').startswith(' ') or (n.text or '').endswith(' '):n.set(SPACE,'preserve')
    out=xml(root);new,code2,name2,runs2=ref_partition(out);need((code,name)==(code2,name2) and ''.join(x.find(Q('t')).text or '' for x in runs2)==title,'ref_field_changed')
    for run,(t,attrs) in zip(runs2,baseline):n=run.find(Q('t'));n.text=t;n.attrib.clear();n.attrib.update(attrs)
    need(same(new,before),'non_cache_xml_changed');return out

def prepare_candidate(source,destination,*,expected_sha,bindings,expected_stale):
    p,d=Path(source),Path(destination);tmp=None;out={'status':'hold','native_verified':False,'native_live_update_pass':False,'submission_ready':False,'school_scope':'diagnostic_only','findings':[]}
    try:
        need(p.is_file() and not p.is_symlink() and p.suffix.lower()==".docx", "source_unresolved")
        need(not d.exists() and not d.is_symlink() and d.suffix.lower()=='.docx' and d.resolve()!=p.resolve(),'destination_must_be_new');raw=p.read_bytes();need(digest(raw)==expected_sha,'source_sha256_mismatch')
        need(type(expected_stale) is list and expected_stale and all(type(i) is int for i in expected_stale) and expected_stale==sorted(set(expected_stale)),'expected_stale_scope_unresolved')
        with ZipFile(BytesIO(raw)) as z:
            inspect_structure(z, for_write=True)
            observations=bind_ref(z,raw,bindings);before=inspect_docx(p,archive=z);need(not before['findings'],'source_section_audit_failed')
            for item in observations:
                st=before['sections'][item['section']-1]['stories']['footer']['default'];need(st['explicit'] and not st['broken_relationship'] and len(st['page_fields'])==1 and not st['malformed_fields'],'active_page_footer_unresolved')
            stale=[i for i in observations if i['cached']!=i['source_title']];need([i['section'] for i in stale]==expected_stale,'observed_stale_section_set_mismatch');changes={i['part']:changed_cache(z.read(i['part']),i['source_title']) for i in stale}
            with NamedTemporaryFile(dir=d.parent,suffix='.docx',delete=False) as f:tmp=Path(f.name)
            with ZipFile(tmp,'w') as outzip:
                outzip.comment = z.comment
                for info in z.infolist():outzip.writestr(copy.copy(info),changes.get(info.filename,z.read(info.filename)))
            with ZipFile(tmp) as check:
                need(check.testzip() is None and check.namelist()==z.namelist() and {n for n in z.namelist() if z.read(n)!=check.read(n)}==set(changes),'candidate_unapproved_member_change')
                reread=bind_ref(check,tmp.read_bytes(),bindings);need(all(i['cached']==i['source_title'] for i in reread),'candidate_cache_not_exact')
        after=inspect_docx(tmp);need(not after['findings'] and after['section_count']==before['section_count'],'candidate_section_audit_failed')
        for a,b in zip(before['sections'],after['sections']):need(a['page_number']==b['page_number'] and a['titlePg']==b['titlePg'] and a['evenAndOdd']==b['evenAndOdd'] and a['stories']['footer']==b['stories']['footer'],'candidate_page_footer_contract_changed')
        need(p.read_bytes()==raw and not d.exists(),'source_or_destination_changed');data=tmp.read_bytes();os.link(tmp,d);tmp.unlink();tmp=None;out.update(status='candidate_requires_native_review',source_sha256=digest(raw),candidate_sha256=digest(data),changed_parts=list(changes),observations=observations);return out
    except (ValueError,KeyError,OSError,BadZipFile,PackageNotFoundError,E.XMLSyntaxError) as exc:out['findings'].append(str(exc));return out
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['diagnose','prepare','bind']);p.add_argument('source');p.add_argument('destination',nargs='?');p.add_argument('--binding',action='append',required=True,help='one SECTION:exactBookmark per terminal body section');p.add_argument('--source-sha256');p.add_argument('--first-id',type=int,help='optional first new bookmark ID for bind only');p.add_argument('--expected-stale',type=int,action='append');a=p.parse_args()
    binds={}
    for token in a.binding:
        match=re.fullmatch(r'([1-9][0-9]*):([A-Za-z][A-Za-z0-9_]{0,39})',token)
        if match is None or int(match[1]) in binds:p.error('invalid or duplicate section binding')
        binds[int(match[1])]=match[2]
    if a.mode!='bind' and a.first_id is not None:
        p.error('--first-id applies only to bind')
    if a.mode=='bind':
        if a.destination is None or a.source_sha256 is None or a.expected_stale is not None:
            p.error('bind requires a new destination, exact hash and already-current cached titles')
        from bookmark_ref_header_candidate import prepare_binding
        q=prepare_binding(a.source,a.destination,expected_sha=a.source_sha256,
                          bindings=binds,first_id=a.first_id)
    elif a.mode=='diagnose':
        if a.destination is not None or a.source_sha256 is not None or a.expected_stale is not None:p.error('diagnose is read-only')
        q=diagnose(a.source,binds)
    else:
        if a.destination is None or a.source_sha256 is None or a.expected_stale is None:p.error('prepare requires new destination, source hash and exact stale set')
        q=prepare_candidate(a.source,a.destination,expected_sha=a.source_sha256,bindings=binds,expected_stale=a.expected_stale)
    print(json.dumps(q,indent=2,ensure_ascii=False));return 2 if q['status']=='hold' else 0
if __name__=='__main__':raise SystemExit(main())
