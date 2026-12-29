"""Source-first WPS shared TOC-anchor prevention candidate.

For a narrow, exactly proven nested automatic TOC, detach its operands
from independently consumed existing bookmarks before a requested native
whole-table refresh. Never modifies independent fields, cached text,
numbering or protection metadata. This is a separate private candidate
and not a native refresh/release receipt.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import copy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from xml.parsers import expat
from zipfile import BadZipFile,ZipFile
import zlib

from lxml import etree as E

from post_native_bookmark_candidate import (
    W,DOC,load_side,patch_bookmark_bytes,check_bookmark_write_scope,
    local_anchor,inst,inspect_structure,literal_ref_target,full_plain_target,direct_p,check_visibility,
)
from word_web_header_candidate import need,parse
from word_reference_inventory import inspect_references
from toc_refresh import collect_field_ranges

SHA=re.compile(r'[a-f0-9]{64}')
DOC_PART='/word/document.xml'

def digest(data):return sha256(data).hexdigest()

def base_result():
    return {'protocol':'pre_native_toc_anchor_separation_v1','status':'hold',
            'native_verified':False,'native_refresh_pass':False,'submission_ready':False,
            'native_observer_authenticated':False,'findings':[]}

def safe_error(exc):
    token=str(exc)
    return token if re.fullmatch(r'[a-z][a-z0-9_]{0,95}',token) else 'preventive_anchor_scope_unresolved'

def lexical_ref_signature(records,*,inside):
    keys=('part','kind','target','node','owner','instruction','in_toc_result',
          'display_selection_unresolved','consumer_class')
    return tuple(tuple(r.get(k) for k in keys) for r in records if bool(r['in_toc_result']) is inside)

def exact_main_ref_bindings(side,inventory):
    """Explicit literal text REF fields to complete existing ranges.
    Only root complex fields within one visible main-body paragraph.
    Their original ranges and caches never become point bookmarks.
    """
    roots,issues=collect_field_ranges(side['doc']);need(not issues,'preventive_ref_field_scope_unresolved')
    result=[]
    for f in roots:
        if f['opcode']!='REF':continue
        target=literal_ref_target(inst(f))
        body=side['body'];source=direct_p(f['begin'],body)
        need(f['end'] is not None and direct_p(f['end'],body) is source and
             not f['children'] and not f['simple_fields'] and not f['unsafe'],
             'preventive_ref_field_scope_unresolved')
        check_visibility(source,side['styles'])
        t=full_plain_target(side,target,unique_text=False)
        locator=f['begin'].getroottree().getpath(f['begin'])
        matches=[r for r in inventory['references'] if r['kind']=='REF' and not r['in_toc_result']
                 and r['part']==DOC_PART and r['node']==locator and r['target']==target and
                 r['instruction']==inst(f) and r['consumer_class']=='text_copy' and not r['display_selection_unresolved']]
        need(len(matches)==1,'preventive_ref_inventory_binding_unresolved')
        result.append(dict(anchor=target,opcode='REF',target_status='bound',
                           source_field_xpath=locator,cache_sha256=digest(''.join(f['cached_text']).encode()),
                           target_text_sha256=t['paragraph_text_sha256'],range_text_sha256=t['range_text_sha256'],
                           target_section=t['section'],target_paragraph_xpath=t['xpath']))
    return result

def complete_scope(source,expected):
    source=Path(source)
    need(source.is_file() and not source.is_symlink() and isinstance(expected,str) and SHA.fullmatch(expected),
         'preventive_source_unresolved')
    raw=source.read_bytes();need(digest(raw)==expected,'preventive_source_sha_mismatch')
    side=load_side(source,expected,[],structural_toc_targets=True)
    inventory=inspect_references(side['doc'],toc_anchor_preflight=True)
    need(inventory['valid'] is True and not inventory['findings'],'preventive_reference_inventory_unresolved')
    rows=side['rows'];toc_names=[name for name,target in rows]
    folded={name.casefold():name for name in toc_names}
    need(len(folded)==len(toc_names),'preventive_toc_alias_unresolved')
    known_standalone=side['refs']
    need(all(r['target_status']=='bound' for r in known_standalone),
         'preventive_existing_standalone_unbound')
    # Whole-field refresh can also delete/cache-rewrite bookmarks inside the
    # actual TOC RANGE, not only its row destination names. A separately
    # consumed _GoBack (or spanning range) cannot be repaired by separating
    # row operands. Also do not claim safety for independent consumers of a
    # conventional automatic-name prefix; native sweep behavior is unproved.
    registered={b['name'] for b in inventory['bookmarks']}
    need(len(registered)==len({n.casefold() for n in registered})==len(inventory['bookmarks']),
         'preventive_global_bookmark_alias')
    order=side['order'];scope=side['toc_paragraphs']
    low=min(order[p] for p in scope);high=max(order[n] for p in scope for n in p.iter())
    intersects=set()
    for name,start in side['starts'].items():
        end=side['ends'].get(start.get(W+'id'));need(end is not None,'preventive_bookmark_range_unresolved')
        if order[start]<=high and order[end]>=low:intersects.add(name)
    for r in inventory['references']:
        target=r.get('target')
        if target is None:continue
        need(isinstance(target,str) and target in registered,'preventive_any_reference_target_unbound_or_alias')
        if not r['in_toc_result']:
            need(target not in intersects,'preventive_independent_toc_cache_range_consumer')
            need(not target.casefold().startswith(('_toc','_tftoc','tf_toc_')),
                 'preventive_independent_automatic_name_unproved')
    literal_refs=exact_main_ref_bindings(side,inventory)
    all_standalone=list(known_standalone)+literal_refs
    toc_consumers={name:[] for name in toc_names};other={name:[] for name in toc_names}
    for item in inventory['references']:
        target=item.get('target')
        if item['in_toc_result']:
            need(isinstance(target,str) and target.casefold() in folded,
                 'preventive_other_toc_target_unresolved')
        if not isinstance(target,str) or target.casefold() not in folded:
            continue
        exact=folded[target.casefold()]
        need(target==exact,'preventive_target_case_alias')
        if item['in_toc_result']:toc_consumers[exact].append(item)
        else:other[exact].append(item)
    for name,refs in toc_consumers.items():
        need(len(refs)==2 and {r['kind'] for r in refs}=={'HYPERLINK','PAGEREF'}
             and all(r['part']==DOC_PART and not r['display_selection_unresolved'] for r in refs)
             and len({r['owner'] for r in refs})==1,'preventive_toc_consumers_unresolved')
    shared=[name for name in toc_names if other[name]]
    # A complete inventory, not a HYPERLINK/PAGEREF-only absence, is required
    # before saying no shared anchors were found. Other ref types/stories
    # remain an explicit HOLD when they consume a TOC name.
    for name in shared:
        records=other[name]
        need(all(r['part']==DOC_PART and r['kind'] in ('HYPERLINK','PAGEREF','REF')
                 and not r['display_selection_unresolved'] for r in records),
             'preventive_shared_consumer_unsupported')
        actual=Counter(r['kind'] for r in records)
        recognized=Counter(r['opcode'] for r in all_standalone if r['anchor']==name)
        need(actual==recognized and sum(actual.values())>0,'preventive_shared_consumer_ambiguous')
    if shared:
        # Reuse the hardened candidate scope check with explicit names. This
        # also rejects split/case-alias or unsupported other-story consumers.
        allowed={r['anchor'] for r in literal_refs if r['anchor'] in shared}
        side=load_side(source,expected,shared,structural_toc_targets=True,allowed_literal_ref_targets=allowed)
        literal_refs=exact_main_ref_bindings(side,inventory)
        all_standalone=list(side['refs'])+literal_refs
    side['preventive_refs']=all_standalone
    side['style_reference_headers']=sorted(r['part'] for r in inventory['references']
                                           if r['kind']=='STYLEREF')
    targets=dict(side['rows'])
    occupied_names={b['name'].casefold() for b in inventory['bookmarks']}
    occupied_names.update(r['target'].casefold() for r in inventory['references'] if isinstance(r['target'],str))
    changes=[]
    with ZipFile(BytesIO(raw)) as z:
        xml=z.read(DOC)
    for name in shared:
        target=targets[name]
        key='\x00'.join((name,target['paragraph_text_sha256'],target['xpath'])).encode()
        private='_TocSep_'+digest(key)[:24]
        need(private.casefold() not in occupied_names and private.encode() not in xml,
             'preventive_new_anchor_collision')
        occupied_names.add(private.casefold())
        changes.append(dict(old_anchor=name,new_toc_anchor=private,
             target_paragraph_xpath=target['xpath'],paragraph_text_sha256=target['paragraph_text_sha256'],
             range_text_sha256=target['range_text_sha256'],target_section=target['section'],
             lineage_position=target['lineage_position'],standalone_reference_count=len(other[name])))
    need(source.read_bytes()==raw,'preventive_source_changed_during_proof')
    return side,inventory,changes,raw

def inventory_shared_targets(source,expected_sha256):
    result=base_result()
    try:
        side,inventory,changes,raw=complete_scope(source,expected_sha256)
        result.update(status='shared_targets_found' if changes else 'not_applicable_no_shared_targets',
                      source_sha256=expected_sha256,source_bytes=len(raw),write_scope=side['mode'],
                      standalone_count=len(side['preventive_refs']),shared_targets=changes,
                      complete_reference_inventory=True,changed_package_members=[],
                      style_reference_headers=side['style_reference_headers'])
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,
            E.XMLSyntaxError,E.XPathError) as exc:
        result['findings']=[safe_error(exc)]
    return result

def replace_operand(instruction,opcode,old,new):
    prefix=r'\s*HYPERLINK\s+\\l\s+' if opcode=='HYPERLINK' else r'\s*PAGEREF\s+'
    match=re.fullmatch(prefix+r'(?:"([^"]+)"|([^\s"\\]+))(?:\s+\\h)?\s*',instruction,re.I)
    need(match,'preventive_toc_operand_unresolved')
    group=1 if match[1] is not None else 2
    need(match[group]==old,'preventive_toc_operand_unresolved')
    a,b=match.span(group)
    return instruction[:a]+new+instruction[b:]

def patch_toc_operand_bytes(xml,name_map):
    root=parse(xml);body=root.find(W+'body')
    roots,issues=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=body)))
    need(not issues,'preventive_toc_field_unresolved')
    outer=[f for f in roots if f['opcode']=='TOC'];need(len(outer)==1,'preventive_toc_field_unresolved')
    nodes=list(root.iter(W+'instrText'));indices={n:i for i,n in enumerate(nodes)};wanted={};seen=set()
    for h in outer[0]['children']:
        need(h['opcode']=='HYPERLINK' and len(h['children'])==1,'preventive_toc_pair_unresolved')
        p=h['children'][0];need(p['opcode']=='PAGEREF','preventive_toc_pair_unresolved')
        old,_=local_anchor(h,'HYPERLINK');other,_=local_anchor(p,'PAGEREF')
        need(old==other,'preventive_toc_pair_unresolved')
        if old not in name_map:continue
        need(old not in seen,'preventive_toc_pair_duplicate');seen.add(old)
        for f in (h,p):
            need(len(f['instruction_nodes'])==1,'preventive_toc_operand_split_unresolved')
            idx=indices[f['instruction_nodes'][0]];original=inst(f)
            updated=replace_operand(original,f['opcode'],old,name_map[old])
            need(idx not in wanted and original!=updated,'preventive_toc_operand_duplicate')
            wanted[idx]=(original,updated)
    need(seen==set(name_map) and len(wanted)==2*len(name_map),'preventive_toc_operand_count_mismatch')
    parser=expat.ParserCreate(namespace_separator='}');tag_name=W[1:]+'instrText'
    active=None;count=0;patches=[]
    def start(tag,attrs):
        nonlocal active,count
        if tag==tag_name:
            need(active is None,'preventive_toc_operand_nested')
            active=count;count+=1
    def end(tag):
        nonlocal active
        if tag!=tag_name:return
        if active in wanted:
            original,updated=wanted[active];o,n=original.encode(),updated.encode()
            hi=parser.CurrentByteIndex;lo=hi-len(o)
            need(lo>0 and xml[lo-1:hi]==b'>'+o and xml[hi:hi+14]==b'</w:instrText>',
                 'preventive_toc_operand_literal_unresolved')
            patches.append((lo,hi,o,n))
        active=None
    parser.StartElementHandler=start;parser.EndElementHandler=end
    try:parser.Parse(xml,True)
    except (expat.ExpatError,LookupError,UnicodeError):raise ValueError('preventive_toc_operand_offsets_unresolved') from None
    need(count==len(nodes) and len(patches)==len(wanted),'preventive_toc_operand_offsets_unresolved')
    changed=bytearray(xml)
    for lo,hi,o,n in reversed(patches):
        need(changed[lo:hi]==o,'preventive_toc_operand_literal_unresolved');changed[lo:hi]=n
    raw=bytes(changed)
    inverse=raw
    for lo,hi,o,n in patches:
        need(inverse.count(n)==1,'preventive_toc_operand_inverse_ambiguous')
        inverse=inverse.replace(n,o,1)
    need(inverse==xml,'preventive_toc_operand_inverse_mismatch')
    return raw,patches

def verify_inverse(original,edited,patches,added):
    undo=edited
    for _,_,before,after in patches:
        need(undo.count(after)==1,'preventive_toc_operand_inverse_ambiguous')
        undo=undo.replace(after,before,1)
    for item in added:
        title=item['old_anchor'];ident=item['new_id']
        # New names are strictly generated ASCII token names.
        for marker in (f'<w:bookmarkStart w:id="{ident}" w:name="{title}"/>',f'<w:bookmarkEnd w:id="{ident}"/>'):
            b=marker.encode();need(undo.count(b)==1,'preventive_anchor_inverse_ambiguous')
            undo=undo.replace(b,b'',1)
    need(undo==original,'preventive_xml_inverse_mismatch')

def prepare_separated_candidate(source,destination,expected_sha256):
    source,destination=map(Path,(source,destination));temporary=None;answer=base_result()
    try:
        need(destination.parent.is_dir() and not destination.parent.is_symlink()
             and not destination.exists() and not destination.is_symlink(),'preventive_destination_collision')
        before,inventory,changes,raw=complete_scope(source,expected_sha256)
        if not changes:
            answer.update(status='not_applicable_no_shared_targets',source_sha256=expected_sha256,
                          shared_targets=[],standalone_count=len(before['preventive_refs']),complete_reference_inventory=True,
                          style_reference_headers=before['style_reference_headers'])
            return answer
        name_map={r['old_anchor']:r['new_toc_anchor'] for r in changes}
        rows=[dict(old_anchor=new,new_toc_anchor=old,after_paragraph_xpath=r['target_paragraph_xpath'],
                   paragraph_text_sha256=r['paragraph_text_sha256'])
              for r in changes for old,new in [(r['old_anchor'],r['new_toc_anchor'])]]
        with ZipFile(BytesIO(raw)) as z:
            occupied,_=inspect_structure(z)
            original=z.read(DOC)
            marked,added=patch_bookmark_bytes(original,rows,occupied)
            edited,patches=patch_toc_operand_bytes(marked,name_map)
            verify_inverse(original,edited,patches,added)
            with NamedTemporaryFile(dir=destination.parent,suffix='.docx',delete=False) as tmp:
                temporary=Path(tmp.name)
            with ZipFile(temporary,'w') as out:
                out.comment=z.comment
                for info in z.infolist():out.writestr(copy(info),edited if info.filename==DOC else z.read(info.filename))
            with ZipFile(temporary) as check:
                need(check.testzip() is None and check.namelist()==z.namelist() and check.comment==z.comment and
                     check.read(DOC)==edited and all(check.read(k)==z.read(k) for k in z.namelist() if k!=DOC),
                     'preventive_candidate_package_changed')
                need(check_bookmark_write_scope(check)==before['mode'],'preventive_candidate_guard_changed')
        candidate_bytes=temporary.read_bytes()
        after,after_inventory,remaining,_=complete_scope(temporary,digest(candidate_bytes))
        need(not remaining,'preventive_remaining_shared_targets')
        need(before['lineage_signature']==after['lineage_signature'] and before['ref_signature']==after['ref_signature'],
             'preventive_independent_or_body_content_changed')
        need(lexical_ref_signature(inventory['references'],inside=False)==lexical_ref_signature(after_inventory['references'],inside=False),
             'preventive_independent_reference_inventory_changed')
        def target_sig(items):
            return [(r['anchor'],r['opcode'],r['cache_sha256'],r['target_text_sha256'],r['target_section'],
                     r.get('range_text_sha256'),r.get('target_paragraph_xpath')) for r in items]
        need(target_sig(before['preventive_refs'])==target_sig(after['preventive_refs']),
             'preventive_independent_binding_changed')
        expected_rows=[(name_map.get(a,a),t['paragraph_text_sha256'],t['range_text_sha256'],t['section'],t['lineage_position'])
                       for a,t in before['rows']]
        got=[(a,t['paragraph_text_sha256'],t['range_text_sha256'],t['section'],t['lineage_position']) for a,t in after['rows']]
        need(expected_rows==got,'preventive_toc_target_changed')
        need(set(after['starts'])==set(before['starts'])|set(name_map.values()) and
             all(after['starts'][k].get(W+'id')==before['starts'][k].get(W+'id') for k in before['starts']),
             'preventive_existing_anchors_changed')
        # The recovery helper adds an old name next to an existing TOC name.
        # Prevention adds a new TOC name next to the original independent one.
        # Read each new ID from the serialized file and verify both directions
        # before publishing a receipt in the same orientation as shared_targets.
        added_pairs=[dict(old_anchor=r['old_anchor'],new_toc_anchor=r['new_toc_anchor'],
                          new_id=after['starts'][r['new_toc_anchor']].get(W+'id'),
                          paragraph_text_sha256=r['paragraph_text_sha256']) for r in changes]
        need(Counter((r['old_anchor'],r['new_toc_anchor'],r['new_id'],r['paragraph_text_sha256'])
                     for r in added_pairs) ==
             Counter((r['new_toc_anchor'],r['old_anchor'],r['new_id'],r['paragraph_text_sha256'])
                     for r in added),'preventive_added_anchor_mismatch')
        # Byte-exact inverse and complete inventory prove cached folios and
        # all other field instructions are kept. Verify every actual new
        # name has exactly two TOC consumers and no independent consumers.
        for name,new in name_map.items():
            refs=[r for r in after_inventory['references'] if r['target']==new]
            need(len(refs)==2 and {r['kind'] for r in refs}=={'HYPERLINK','PAGEREF'} and all(r['in_toc_result'] for r in refs),
                 'preventive_new_anchor_consumer_unresolved')
            oldrefs=[r for r in after_inventory['references'] if r['target']==name]
            need(oldrefs and not any(r['in_toc_result'] for r in oldrefs),
                 'preventive_old_anchor_still_shared')
        need(not source.is_symlink() and not destination.parent.is_symlink() and source.read_bytes()==raw
             and temporary.read_bytes()==candidate_bytes,'preventive_source_changed_during_generation')
        os.link(temporary,destination)
        answer.update(status='candidate_requires_native_review',source_sha256=expected_sha256,
                      candidate_sha256=digest(candidate_bytes),candidate_bytes=len(candidate_bytes),
                      candidate_crc32=f'{zlib.crc32(candidate_bytes):08x}',write_scope=before['mode'],
                      shared_targets=changes,standalone_count=len(before['preventive_refs']),bookmark_pairs_added=added_pairs,
                      toc_instruction_nodes_changed=len(patches),exact_inverse_xml=True,changed_package_members=[DOC],
                      complete_reference_inventory=True,remaining_shared_targets=[],
                      style_reference_headers=before['style_reference_headers'],
                      required_followups=['open exact new candidate in required private native editor',
                         'check saved and reopened ordinary reference jumps and printed folios',
                         'actually execute whole-table refresh and close/reopen same object, re-check links and same-version PDF',
                         'never claim native or submission pass from a structural candidate'])
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,
            E.XMLSyntaxError,E.XPathError) as exc:
        answer['findings']=[safe_error(exc)]
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return answer

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('--source-sha256',required=True)
    scope=p.add_mutually_exclusive_group(required=True)
    scope.add_argument('--inventory-only',action='store_true');scope.add_argument('--destination',type=Path)
    a=p.parse_args()
    r=inventory_shared_targets(a.source,a.source_sha256) if a.inventory_only else prepare_separated_candidate(a.source,a.destination,a.source_sha256)
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 2 if r['status']=='hold' else 0

if __name__=='__main__':raise SystemExit(main())
