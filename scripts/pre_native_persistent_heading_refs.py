"""Conservative source-first stabilization of independent automatic TOC references.

Never asserts native acceptance. Only a proven same-source full heading range,
complete package inventory, literal main-body ANCHOR/HYPERLINK/PAGEREF/REF,
and one automatic nested TOC (plain or canonical TOC content control) qualify.
The TOC, old bookmarks, all cached text and unrelated package bytes stay intact.
"""
from __future__ import annotations
import argparse, json, os, re, zlib
from copy import copy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.parsers import expat
from zipfile import ZipFile, BadZipFile
from lxml import etree as E
from docx import Document
from post_native_bookmark_candidate import (W,DOC,check_bookmark_write_scope,inspect_structure,
    patch_bookmark_bytes,full_plain_target,structural_heading_target,section_map,anchor_table,
    check_style_defaults,check_visibility,local_anchor,inst,p_tokens,text,direct_p,literal_ref_target)
from word_web_header_candidate import need,parse
from word_reference_inventory import inspect_references,reject_control_range_intersection
from toc_refresh import collect_field_ranges,flatten_fields
from pre_native_toc_anchor_separation import replace_operand
from native_toc_folio_gate import folio

AUTO=('_toc','_tftoc','tf_toc_')

def digest(raw):return sha256(raw).hexdigest()
def flagged(n):return n.casefold().startswith(AUTO)
def getpath(n):return n.getroottree().getpath(n)

def prove(raw):
    with ZipFile(BytesIO(raw)) as z:
        mode=check_bookmark_write_scope(z);occupied,_=inspect_structure(z);xml=z.read(DOC)
    d=Document(BytesIO(raw));body=d._element.body
    original=parse(xml)
    need(original.prefix=='w' and original.nsmap.get('w')==W[1:-1],'persistent_prefix_unresolved')
    # Recognize only the gallery-defined automatic TOC content-control shape.
    # Unwrap exclusively in-memory for reference inventory, never in the output.
    controls=body.findall(W+'sdt');control_paras=[]
    if controls:
        need(len(controls)==1,'persistent_toc_control_ambiguous');s=controls[0]
        need([x.tag for x in s]==[W+'sdtPr',W+'sdtContent'] and not s.attrib,'persistent_toc_control_unresolved')
        props,content=s
        need([x.tag for x in props]==[W+'id',W+'docPartObj'] and not props.attrib and not content.attrib,
             'persistent_toc_control_metadata_unresolved')
        sid,obj=props
        need(set(sid.attrib)=={W+'val'} and re.fullmatch(r'-?[0-9]+',sid.get(W+'val','')) and not len(sid)
             and not obj.attrib and [x.tag for x in obj]==[W+'docPartGallery',W+'docPartUnique']
             and dict(obj[0].attrib)=={W+'val':'Table of Contents'} and not obj[1].attrib
             and all(not len(x) for x in obj),'persistent_toc_control_metadata_unresolved')
        control_paras=list(content);need(len(control_paras)>=2 and all(p.tag==W+'p' for p in control_paras),
             'persistent_toc_control_content_unresolved')
        need(not list(s.iter(W+'bookmarkStart',W+'bookmarkEnd',W+'hyperlink',W+'fldSimple',W+'sectPr')),
             'persistent_toc_control_extra_content')
        i=body.index(s)
        for p in control_paras:body.insert(i,p);i+=1
        body.remove(s)
    need(all(x.tag in (W+'p',W+'sectPr') for x in body) and body[-1].tag==W+'sectPr'
         and len(body.findall(W+'sectPr'))==1 and not list(body.iter(W+'sdt')),'persistent_body_scope_unsupported')
    fields,issues=collect_field_ranges(d);need(not issues,'persistent_field_graph_unresolved')
    toc=[f for f in fields if f['opcode']=='TOC'];need(len(toc)==1,'persistent_toc_count_unresolved');t=toc[0]
    need(not t['unsafe'] and not t['simple_fields'] and re.fullmatch(r'TOC\s+\\o\s+"[1-9]-[1-9]"(?:\s+\\[huz])+',inst(t).strip(),re.I),
         'persistent_toc_field_unresolved')
    begin,end=direct_p(t['begin'],body),direct_p(t['end'],body)
    scope=list(body)[body.index(begin):body.index(end)+1];need(scope and all(p.tag==W+'p' for p in scope),'persistent_toc_scope_unresolved')
    if control_paras:
        need(scope==control_paras[1:] and all(x[0]=='t' for x in p_tokens(control_paras[0])) and text(control_paras[0]).strip(),
             'persistent_toc_control_scope_unresolved')
    need(not any(list(p.iter(W+'bookmarkStart',W+'bookmarkEnd',W+'sectPr')) for p in scope),
         'persistent_toc_scope_unresolved')
    styles={s.style_id:s for s in d.styles};ids=[x.get(W+'styleId') for x in d.styles.element.findall(W+'style')]
    need(all(ids) and len(ids)==len(set(ids)),'persistent_style_ids_unresolved');check_style_defaults(d.styles.element,styles)
    starts,ends=anchor_table(body);order={n:i for i,n in enumerate(body.iter())}
    side=dict(body=body,starts=starts,ends=ends,order=order,toc_paragraphs=set(scope+control_paras),
              lineage_positions={p:i for i,p in enumerate(body) if p.tag==W+'p'},mapping=section_map(d),styles=styles)
    for p in scope:check_visibility(p,styles)
    def frame(f):return [('fldChar','begin'),('instrText',inst(f)),('fldChar','separate')]
    stop=[('fldChar','end')];expected=frame(t);targets={}
    for h in t['children']:
        need(h['opcode']=='HYPERLINK' and len(h['children'])==1 and not h['unsafe'] and not h['simple_fields'],'persistent_toc_row_unresolved')
        p=h['children'][0];need(p['opcode']=='PAGEREF' and not p['children'] and not p['unsafe'] and not p['simple_fields'],'persistent_toc_row_unresolved')
        a,sw=local_anchor(h,'HYPERLINK');b,sw2=local_anchor(p,'PAGEREF')
        need(a==b and not sw and sw2 and a not in targets and folio(''.join(p['cached_text'])),'persistent_toc_pair_unresolved')
        target=full_plain_target(side,a,unique_text=True)
        need(structural_heading_target(target,styles) and digest(''.join(h['cached_text']).encode())==target['paragraph_text_sha256'],'persistent_target_heading_unresolved')
        need(all(t['node'] is not target['node'] for t in targets.values()),'persistent_target_duplicate_range')
        need(not targets or target['lineage_position'] > next(reversed(targets.values()))['lineage_position'],
             'persistent_toc_target_order_unresolved')
        targets[a]=target
        expected+=frame(h)+[('t',''.join(h['cached_text'])),('tab',())]+frame(p)+[('t',''.join(p['cached_text']))]+stop+stop
    expected+=stop
    need(targets and [tok for p in scope for tok in p_tokens(p)]==expected,'persistent_toc_cache_not_exact')
    inv=inspect_references(d,toc_anchor_preflight=True)
    need(inv['valid'] and not inv['findings'],'persistent_reference_inventory_unresolved')
    names={b['name'] for b in inv['bookmarks']};need(len(names)==len(inv['bookmarks'])==len({n.casefold() for n in names}),'persistent_bookmark_alias')
    known={n.casefold() for n in names};known.update(r['target'].casefold() for r in inv['references'] if r.get('target'))
    rawstarts={n.get(W+'name'):n for n in original.iter(W+'bookmarkStart')}
    elements_by_tag={tag:list(body.iter(tag)) for tag in (W+'hyperlink',W+'instrText')}
    maps=[];edits=[];old_to_new={};seen_refs=set()
    for r in inv['references']:
        name=r.get('target');
        if name is None:continue
        need(name in names,'persistent_reference_unbound_or_alias')
        if r['in_toc_result']:
            need(name in targets and r['kind'] in ('HYPERLINK','PAGEREF'),'persistent_toc_inventory_unresolved');continue
        if not flagged(name):continue
        need(name in targets and r['part']=='/word/document.xml' and r['kind'] in ('ANCHOR','HYPERLINK','PAGEREF','REF')
             and not r.get('display_selection_unresolved'),'persistent_automatic_consumer_unsupported')
        target=targets[name];reject_control_range_intersection(target['node'])
        if name not in old_to_new:
            # The original marker identity, not the title string alone, fixes the mapping.
            new='TFStable_'+digest((name+'\0'+target['paragraph_text_sha256']+'\0'+str(target['section'])+'\0'+str(target['lineage_position'])).encode())[:24]
            need(new.casefold() not in known and new.encode() not in xml,'persistent_new_name_collision');known.add(new.casefold());old_to_new[name]=new
            orig=rawstarts[name].getparent();maps.append(dict(old_anchor=new,new_toc_anchor=name,after_paragraph_xpath=getpath(orig),paragraph_text_sha256=target['paragraph_text_sha256']))
        new=old_to_new[name]
        matches=body.getroottree().xpath(r['node'],namespaces={'w':W[1:-1]});need(len(matches)==1,'persistent_consumer_locator_unresolved');node=matches[0]
        p=direct_p(node,body);need(p not in scope and p not in control_paras,'persistent_consumer_inside_toc');check_visibility(p,styles);reject_control_range_intersection(p)
        if r['kind']=='ANCHOR':
            need(node.tag==W+'hyperlink' and node.get(W+'anchor')==name and set(node.attrib)<={W+'anchor',W+'history'} and all(x.tag==W+'r' for x in node),'persistent_markup_consumer_unresolved')
            tag=W+'hyperlink';old=name;updated=new
        else:
            hits=[f for f in fields if f['begin'] is node];need(len(hits)==1,'persistent_consumer_field_unresolved');f=hits[0]
            need(not f['unsafe'] and not f['children'] and not f['simple_fields'] and len(f['instruction_nodes'])==1 and direct_p(f['end'],body) is p,'persistent_consumer_field_unresolved')
            old=inst(f);need(old==r['instruction'],'persistent_consumer_instruction_unresolved')
            if r['kind']=='REF':
                need(literal_ref_target(old)==name,'persistent_consumer_instruction_unresolved')
                updated=re.sub(r'(?i)(\bREF\s+"?)'+re.escape(name)+r'(?="?\s|"?$)',lambda m:m.group(1)+new,old,count=1)
            else:updated=replace_operand(old,r['kind'],name,new)
            need(updated!=old,'persistent_consumer_operand_unresolved');node=f['instruction_nodes'][0];tag=W+'instrText'
        index=elements_by_tag[tag].index(node);need((tag,index) not in seen_refs,'persistent_consumer_duplicate');seen_refs.add((tag,index))
        edits.append((tag,index,old,updated,r['kind'],name,new))
    return dict(mode=mode,occupied=occupied,xml=xml,maps=maps,edits=edits,inv=inv,control=bool(controls),targets=targets)


def edit_operands(xml,edits):
    wanted={(tag[1:],index):(old,new) for tag,index,old,new,*_ in edits};counts={};active={};spans=[]
    parser=expat.ParserCreate(namespace_separator='}');depth=0
    def start(tag,attrs):
        nonlocal depth
        depth+=1;i=counts.get(tag,0);counts[tag]=i+1
        if (tag,i) not in wanted:return
        lo=parser.CurrentByteIndex;old,new=wanted[tag,i]
        if tag==W[1:]+'hyperlink':
            hi=xml.index(b'>',lo);raw=xml[lo:hi];needle=b'w:anchor="'+old.encode()+b'"';need(raw.count(needle)==1,'persistent_markup_byte_scope_unresolved');at=lo+raw.index(needle)+len(b'w:anchor="');spans.append((at,at+len(old.encode()),old.encode(),new.encode()))
        else:active[depth]=(old,new)
    def end(tag):
        nonlocal depth
        if depth in active:
            old,new=active.pop(depth);hi=parser.CurrentByteIndex;ob=old.encode();lo=hi-len(ob)
            need(xml[lo-1:hi]==b'>'+ob and xml[hi:hi+14]==b'</w:instrText>','persistent_field_byte_scope_unresolved');spans.append((lo,hi,ob,new.encode()))
        depth-=1
    parser.StartElementHandler=start;parser.EndElementHandler=end;parser.Parse(xml,True)
    need(not active and len(spans)==len(edits),'persistent_operand_count_mismatch')
    result=bytearray(xml)
    for lo,hi,old,new in sorted(spans,reverse=True):need(result[lo:hi]==old,'persistent_operand_source_mismatch');result[lo:hi]=new
    # Inverse displacements accommodate repeated exact instructions safely.
    inverse=[];offset=0
    for lo,hi,old,new in sorted(spans):inverse.append((lo+offset,old,new));offset+=len(new)-len(old)
    undo=bytearray(result)
    for lo,old,new in reversed(inverse):need(undo[lo:lo+len(new)]==new,'persistent_operand_inverse_mismatch');undo[lo:lo+len(new)]=old
    need(bytes(undo)==xml,'persistent_operand_inverse_mismatch');return bytes(result)


def stabilize(source,destination,expected_sha256):
    result=dict(protocol='pre_native_persistent_heading_refs_v1',status='hold',native_verified=False,native_refresh_pass=False,submission_ready=False,native_observer_authenticated=False,findings=[])
    temporary=None
    try:
        source=Path(source);need(source.is_file() and not source.is_symlink(),'persistent_source_unresolved');raw=source.read_bytes();need(digest(raw)==expected_sha256,'persistent_source_sha_mismatch')
        before=prove(raw);maps=before['maps'];edits=before['edits'];result.update(source_sha256=expected_sha256,reference_count=len(edits),mapping=maps,toc_content_control=before['control'])
        if not maps:result['status']='not_applicable_no_automatic_consumers';return result
        if destination is None:result['status']='automatic_consumers_found';return result
        destination=Path(destination);need(destination.parent.is_dir() and not destination.parent.is_symlink() and not destination.exists() and not destination.is_symlink(),'persistent_destination_collision')
        marked,added=patch_bookmark_bytes(before['xml'],maps,before['occupied']);edited=edit_operands(marked,edits)
        with NamedTemporaryFile(dir=destination.parent,suffix='.docx',delete=False) as t:temporary=Path(t.name)
        with ZipFile(BytesIO(raw)) as z,ZipFile(temporary,'w') as out:
            out.comment=z.comment
            for i in z.infolist():out.writestr(copy(i),edited if i.filename==DOC else z.read(i.filename))
        candidate=temporary.read_bytes();after=prove(candidate)
        need(not after['maps'] and after['mode']==before['mode'],'persistent_postcondition_failed')
        oldrefs=before['inv']['references'];newrefs=after['inv']['references'];relation={m['new_toc_anchor']:m['old_anchor'] for m in maps}
        need(len(oldrefs)==len(newrefs),'persistent_reference_inventory_changed')
        for r,s in zip(oldrefs,newrefs):
            target=r['target'];expected=relation.get(target,target) if not r['in_toc_result'] else target
            need((r['part'],r['kind'],r['in_toc_result'],expected)==(s['part'],s['kind'],s['in_toc_result'],s['target']),'persistent_reference_binding_changed')
        with ZipFile(BytesIO(raw)) as z,ZipFile(temporary) as out:
            need(out.testzip() is None and z.namelist()==out.namelist() and z.comment==out.comment and all(z.read(n)==out.read(n) for n in z.namelist() if n!=DOC),'persistent_other_package_member_changed')
        need(source.read_bytes()==raw and temporary.read_bytes()==candidate,'persistent_source_changed');os.link(temporary,destination)
        result.update(status='candidate_requires_native_review',candidate_sha256=digest(candidate),candidate_bytes=len(candidate),candidate_crc32=f'{zlib.crc32(candidate):08x}',bookmark_pairs_added=added,changed_package_members=[DOC],exact_inverse_xml=True)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,E.XMLSyntaxError,E.XPathError,expat.ExpatError) as exc:
        token=str(exc);result['findings']=[token if re.fullmatch(r'[a-z][a-z0-9_]{0,100}',token) else 'persistent_scope_unresolved']
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('--source-sha256',required=True);g=p.add_mutually_exclusive_group(required=True);g.add_argument('--inventory-only',action='store_true');g.add_argument('--destination',type=Path);a=p.parse_args();r=stabilize(a.source,a.destination,a.source_sha256);print(json.dumps(r,indent=2,ensure_ascii=False));return 2 if r['status']=='hold' else 0
if __name__=='__main__':raise SystemExit(main())
