"""Bounded post-refresh standalone bookmark candidate, never native PASS.

Only exact unique whole-run main-body targets with immutable pre/post and
separately reopened download binding are eligible. Existing write guards
remain unchanged; explicitly inactive metadata is preserved byte-for-byte.
"""
from lxml import etree as E
from saved_docx_guard import inspect_structure
from word_web_header_candidate import need, parse

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
APP='{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}'
SETTINGS='word/settings.xml'
PROPS='docProps/app.xml'

# Strict known OPC layout for the initial paragraph-only candidate. A canonical
# settings.xml decoy must never mask the part selected by the real relationship.
import posixpath
CT='{http://schemas.openxmlformats.org/package/2006/content-types}'
PREL='{http://schemas.openxmlformats.org/package/2006/relationships}'
OFFICE_REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
PKG_REL='http://schemas.openxmlformats.org/package/2006/relationships/'
MS_REL='http://schemas.microsoft.com/office/2007/relationships/'
WORD_CT='application/vnd.openxmlformats-officedocument.wordprocessingml.'
OFFICE_CT='application/vnd.openxmlformats-officedocument.'
PACKAGE_CT='application/vnd.openxmlformats-package.'
RELS_CT=PACKAGE_CT+'relationships+xml'
DEFAULT_TYPES={'xml':'application/xml','rels':RELS_CT,'jpeg':'image/jpeg','jpg':'image/jpeg',
               'emf':'image/x-emf','png':'image/png'}

def known_part(name):
    fixed={'word/document.xml':('officeDocument',WORD_CT+'document.main+xml'),
           'word/settings.xml':('settings',WORD_CT+'settings+xml'),
           'word/styles.xml':('styles',WORD_CT+'styles+xml'),
           'word/stylesWithEffects.xml':('stylesWithEffects','application/vnd.ms-word.stylesWithEffects+xml'),
           'word/webSettings.xml':('webSettings',WORD_CT+'webSettings+xml'),
           'word/fontTable.xml':('fontTable',WORD_CT+'fontTable+xml'),
           'word/numbering.xml':('numbering',WORD_CT+'numbering+xml'),
           'word/footnotes.xml':('footnotes',WORD_CT+'footnotes+xml'),
           'word/endnotes.xml':('endnotes',WORD_CT+'endnotes+xml'),
           'word/comments.xml':('comments',WORD_CT+'comments+xml'),
           'docProps/core.xml':('core-properties',PACKAGE_CT+'core-properties+xml'),
           'docProps/app.xml':('extended-properties',OFFICE_CT+'extended-properties+xml'),
           'docProps/custom.xml':('custom-properties',OFFICE_CT+'custom-properties+xml')}
    if name in fixed:return fixed[name]
    if name=='_rels/.rels' or name=='word/_rels/document.xml.rels' or re.fullmatch(r'customXml/_rels/item[1-9][0-9]*\.xml\.rels',name):
        return ('rels',RELS_CT)
    m=re.fullmatch(r'word/(header|footer)[1-9][0-9]*\.xml',name)
    if m:return (m[1],WORD_CT+m[1]+'+xml')
    if re.fullmatch(r'word/theme/theme[1-9][0-9]*\.xml',name):return ('theme',OFFICE_CT+'theme+xml')
    if re.fullmatch(r'customXml/item[1-9][0-9]*\.xml',name):return ('customXml','application/xml')
    if re.fullmatch(r'customXml/itemProps[1-9][0-9]*\.xml',name):return ('customXmlProps',OFFICE_CT+'customXmlProperties+xml')
    m=re.fullmatch(r'docProps/thumbnail\.(jpeg|jpg|emf|png)',name)
    if m:return ('thumbnail',DEFAULT_TYPES[m[1]])
    raise ValueError('bookmark_unknown_package_part')

def canonical_package_xml(archive):
    """Validate actual OPC relationships/content types, then parse every XML
    part by its validated content type. Unknown or alternate parts hold.
    No lookup based solely on a member's .xml extension.
    """
    infos=archive.infolist();names=[i.filename for i in infos]
    need(len(names)==len(set(n.casefold() for n in names)), 'bookmark_package_case_alias')
    files=set()
    for info in infos:
        name=info.filename
        need(not name.startswith('/') and '\\' not in name and '%' not in name
             and not any(k in ('.','..','') for k in name.rstrip('/').split('/')),
             'bookmark_package_path_unresolved')
        if info.is_dir():
            need(info.file_size==0,'bookmark_package_directory_unresolved')
        else:files.add(name)
    required={'[Content_Types].xml','_rels/.rels','word/document.xml','word/_rels/document.xml.rels','word/settings.xml','word/styles.xml'}
    need(required<=files,'bookmark_package_canonical_parts_missing')
    expected={n:known_part(n) for n in files if n!='[Content_Types].xml'}
    ct=parse(archive.read('[Content_Types].xml'));need(ct.tag==CT+'Types' and not ct.attrib,'bookmark_content_types_unresolved')
    defaults={};overrides={}
    for entry in ct:
        if entry.tag==CT+'Default':
            ext=entry.get('Extension');kind=entry.get('ContentType')
            need(set(entry.attrib)=={'Extension','ContentType'} and not len(entry) and
                 ext in DEFAULT_TYPES and ext not in defaults and DEFAULT_TYPES[ext]==kind,
                 'bookmark_content_type_default_unresolved')
            defaults[ext]=kind
        elif entry.tag==CT+'Override':
            path=entry.get('PartName','');kind=entry.get('ContentType')
            need(set(entry.attrib)=={'PartName','ContentType'} and not len(entry)
                 and path.startswith('/') and path[1:] in expected and path[1:] not in overrides
                 and expected[path[1:]][1]==kind,'bookmark_content_type_override_unresolved')
            overrides[path[1:]]=kind
        else:raise ValueError('bookmark_content_type_entry_unresolved')
    parsed={'[Content_Types].xml':ct}
    for name,(kind,expected_type) in expected.items():
        ext='rels' if kind=='rels' else name.rsplit('.',1)[-1]
        actual=overrides.get(name,defaults.get(ext))
        need(actual==expected_type,'bookmark_content_type_part_mismatch')
        if actual.endswith('+xml') or actual=='application/xml':
            parsed[name]=parse(archive.read(name))
        else:need(kind=='thumbnail','bookmark_unresolved_binary_part')
    # Exact settings/main/extended property typing, including uniqueness,
    # defeats a separately typed false-protection decoy.
    need(sum(t[0]=='settings' for t in expected.values())==1 and
         sum(t[0]=='officeDocument' for t in expected.values())==1,'bookmark_canonical_part_duplicate')
    links={}
    for name,(k,_) in expected.items():
        if k!='rels':continue
        source=None if name=='_rels/.rels' else (name.replace('/_rels/','/')[:-5])
        need(source is None or source in expected,'bookmark_relationship_source_unresolved')
        need(source not in links,'bookmark_relationship_source_duplicate')
        root=parsed[name];need(root.tag==PREL+'Relationships' and not root.attrib,'bookmark_relationship_document_unresolved')
        ids=set();targets=[];seen=set()
        for rel in root:
            ident=rel.get('Id');typ=rel.get('Type');target=rel.get('Target')
            need(rel.tag==PREL+'Relationship' and set(rel.attrib) in ({'Id','Type','Target'},{'Id','Type','Target','TargetMode'})
                 and rel.get('TargetMode') in (None,'Internal') and len(rel)==0
                 and isinstance(ident,str) and ident and ident not in ids and isinstance(target,str) and target
                 and not any(c in target for c in ('\\','%',':','#','?')) and not target.startswith('/'),
                 'bookmark_relationship_entry_unresolved')
            ids.add(ident)
            path=posixpath.normpath(posixpath.join(posixpath.dirname(source or ''),target))
            need(path in expected and source!=path and expected[path][0]!='rels' and
                 target==posixpath.relpath(path,posixpath.dirname(source or '') or '.'),
                 'bookmark_relationship_target_unresolved')
            relkind=expected[path][0]
            expected_rel=(PKG_REL+'metadata/'+relkind if relkind in ('core-properties','thumbnail') else
                          MS_REL+relkind if relkind=='stylesWithEffects' else OFFICE_REL+relkind)
            need(typ==expected_rel,'bookmark_relationship_type_mismatch')
            if source is None:
                allowed={'officeDocument','core-properties','extended-properties','custom-properties','thumbnail'}
            elif source=='word/document.xml':
                allowed={'settings','styles','stylesWithEffects','webSettings','fontTable','numbering','footnotes','endnotes','comments','header','footer','theme','customXml'}
            elif re.fullmatch(r'customXml/item[1-9][0-9]*\.xml',source):
                allowed={'customXmlProps'}
            else:raise ValueError('bookmark_relationship_source_scope_unsupported')
            need(relkind in allowed and path not in seen,'bookmark_relationship_scope_unresolved')
            # Multiple distinct headers/footers/customXml are permitted. All
            # canonical singletons must not gain another effective relation.
            if relkind not in ('header','footer','customXml'):
                need(not any(expected[t][0]==relkind for t in targets),'bookmark_relationship_kind_duplicate')
            seen.add(path);targets.append(path)
        links[source]=targets
    need('word/document.xml' in links.get(None,[]) and 'word/settings.xml' in links.get('word/document.xml',[])
         and 'word/styles.xml' in links.get('word/document.xml',[]),'bookmark_actual_canonical_relationship_missing')
    reached=set();queue=list(links.get(None,[]))
    while queue:
        node=queue.pop()
        if node not in reached:reached.add(node);queue.extend(links.get(node,[]))
    need(reached=={n for n,(k,_) in expected.items() if k!='rels'},'bookmark_orphan_package_part')
    return parsed

def check_bookmark_write_scope(archive):
    """Explicitly inactive marker is metadata only in this narrow entry.
    Never delete/modify any protection marker or permit unknown/active state.
    Shared pre-existing guards are deliberately unchanged.
    """
    need(not any(i.flag_bits & 1 for i in archive.infolist()),'bookmark_package_encrypted')
    _, markers=inspect_structure(archive)
    need(markers in ([],['documentProtection']),'bookmark_protection_or_revision_scope_unresolved')
    found=[]; security=[]
    # Do not assume the canonical spelling is the part a renderer consumes.
    # Validate the complete actual relationship graph and type map first.
    parsed=canonical_package_xml(archive)
    for name,root in parsed.items():
        for node in root.iter():
            if not isinstance(node.tag,str):continue
            label=E.QName(node);low=label.localname.casefold()
            if node.tag==W+'documentProtection':
                found.append((name,node.getparent() is root,node))
                continue
            if label.localname=='DocSecurity':
                need(node.tag==APP+'DocSecurity' and name==PROPS and node.getparent() is root and not node.attrib and len(node)==0,
                     'bookmark_security_metadata_unresolved')
                security.append(node.text)
                continue
            # Markers in other namespaces or unexpected package stories remain
            # a HOLD, never interpreted as known inactive settings.
            need(not any(key in low for key in ('protect','permission','password','encrypt','crypt','permstart','permend','lock','security','formprot')),
                 'bookmark_other_security_marker_unresolved')
            for attr in node.attrib:
                token=E.QName(attr).localname.casefold()
                if (attr==W+'defLockedState' and node.tag==W+'latentStyles' and
                    name in ('word/styles.xml','word/stylesWithEffects.xml') and node.get(attr)=='0'):
                    continue
                need(not any(key in token for key in ('password','protect','encrypt','crypt','hash','salt','permission','security','lock','enforcement','formprot')),
                     'bookmark_other_security_attribute_unresolved')
    need(len(security)<=1 and (not security or security==['0']),'bookmark_security_metadata_unresolved')
    if not found:
        need(not markers,'bookmark_protection_marker_conflict')
        inspect_structure(archive,for_write=True)
        return 'marker_free'
    need(markers==['documentProtection'] and len(found)==1 and security==['0'],'bookmark_protection_marker_conflict')
    part,direct,marker=found[0]
    need(part==SETTINGS and direct and not len(marker)
         and not (marker.text or '').strip()
         and set(marker.attrib)=={W+'enforcement'}
         and marker.get(W+'enforcement')=='0','bookmark_protection_not_exact_explicit_inactive')
    return 'explicit_inactive_preserved'

from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import re
from zipfile import ZipFile
from docx import Document
from native_toc_cache_diagnostic import standalone_targets, section_map, _STANDALONE_HYPERLINK, _STANDALONE_PAGEREF
from native_toc_folio_gate import folio
from toc_refresh import collect_field_ranges, flatten_fields
from saved_docx_guard import check_visibility, check_style_defaults
from word_web_header_candidate import field_flag

DOC='word/document.xml'
SHA=r'[a-f0-9]{64}'
NAME=r'[^\W\d]\w{0,79}'
XMLSPACE='{http://www.w3.org/XML/1998/namespace}space'

def digest(raw):return sha256(raw).hexdigest()
def text(p):return ''.join(n.text or '' for n in p.iter(W+'t'))
def inst(f):return ''.join(f['instruction'])
def local_anchor(f,op):
    pat=_STANDALONE_HYPERLINK if op=='HYPERLINK' else _STANDALONE_PAGEREF
    m=pat.fullmatch(inst(f).strip());need(m,'bookmark_local_field_syntax_unresolved')
    name=m[1] or m[2]
    need(re.fullmatch(NAME,name),'bookmark_local_field_syntax_unresolved')
    return name,m[3] is not None
def direct_p(node,body):
    p=next(node.iterancestors(W+'p'),None)
    need(p is not None and p.getparent() is body,'bookmark_paragraph_scope_unresolved')
    return p

def validate_receipt(record,before_sha,after_sha,synthetic,reopened_sha=None):
    keys={'protocol','before_sha256','after_sha256','after_reopen_sha256','evidence_class','app','object_ref','action',
          'same_object','after_saved_reopened','producer_id','browser_observer_id','file_verifier_id',
          'browser_observed','independent_browser_observation','independent_file_verification','requested'}
    need(isinstance(record,dict) and set(record)==keys,'bookmark_receipt_schema_unresolved')
    need(record['protocol']=='post_native_bookmark_binding_v2' and record['action']=='entire_table'
         and re.fullmatch(SHA,before_sha) and re.fullmatch(SHA,after_sha)
         and record['before_sha256']==before_sha and record['after_sha256']==after_sha
         and before_sha!=after_sha,'bookmark_receipt_source_mismatch')
    need(all(isinstance(record[k],str) and record[k].strip() for k in ('object_ref','producer_id','file_verifier_id'))
         and record['producer_id']!=record['file_verifier_id'],'bookmark_receipt_observer_unresolved')
    if synthetic:
        need(record['evidence_class']==record['app']=='synthetic_fixture'
             and record['browser_observer_id'] is None and record['after_reopen_sha256'] is None and reopened_sha is None
             and all(record[k] is False for k in ('same_object','after_saved_reopened','browser_observed',
                                                  'independent_browser_observation','independent_file_verification')),
             'bookmark_synthetic_scope_unresolved')
    else:
        # The browser producer may be the browser observer. Never
        # misrepresent independent file checks as independent UI review.
        need(record['evidence_class']=='native_refresh' and record['app'] in ('wps_web','wps_desktop')
             and isinstance(record['browser_observer_id'],str) and record['browser_observer_id'].strip()
             and record['file_verifier_id']!=record['browser_observer_id']
             and record['independent_browser_observation'] is (record['browser_observer_id']!=record['producer_id'])
             and record['after_reopen_sha256']==reopened_sha==after_sha
             and all(record[k] is True for k in ('same_object','after_saved_reopened','browser_observed','independent_file_verification')),
             'bookmark_native_same_object_receipt_required')
    rows=record['requested'];need(isinstance(rows,list) and rows,'bookmark_receipt_targets_missing')
    expected={'old_anchor','new_toc_anchor','paragraph_text_sha256','range_text_sha256'}
    need(all(isinstance(r,dict) and set(r)==expected and
             all(isinstance(r[k],str) and re.fullmatch(NAME,r[k]) for k in ('old_anchor','new_toc_anchor')) and
             all(isinstance(r[k],str) and re.fullmatch(SHA,r[k]) for k in ('paragraph_text_sha256','range_text_sha256'))
             for r in rows),'bookmark_receipt_targets_unresolved')
    need(len({r['old_anchor'].casefold() for r in rows})==len(rows) and
         len({r['new_toc_anchor'].casefold() for r in rows})==len(rows),'bookmark_receipt_duplicate_targets')
    return rows

def section_signature(s):
    result=[]
    for tag in ('pgNumType','pgSz','pgMar','type'):
        nodes=s.findall(W+tag);need(len(nodes)<=1,'bookmark_section_geometry_ambiguous')
        if nodes:result.append((tag,tuple(sorted(nodes[0].attrib.items()))))
    return tuple(result)

def p_tokens(p):
    """Exact semantic tokens: no dropped text/break/field or unidentified child."""
    result=[];props=p.findall(W+'pPr');need(len(props)<=1,'bookmark_paragraph_properties_ambiguous')
    if props:
        sections=props[0].findall(W+'sectPr');need(len(sections)<=1,'bookmark_section_geometry_ambiguous')
        if sections:result.append(('section',section_signature(sections[0])))
    for child in p:
        if child.tag in {W+'pPr',W+'bookmarkStart',W+'bookmarkEnd'}:continue
        need(child.tag==W+'r','bookmark_body_content_scope_unsupported')
        for x in child:
            if x.tag==W+'rPr':continue
            kind=E.QName(x).localname
            need(x.tag in {W+k for k in ('t','instrText','fldChar','br','tab')} and len(x)==0,
                 'bookmark_body_content_scope_unsupported')
            if kind in ('t','instrText'):
                need(set(x.attrib)<={XMLSPACE},'bookmark_body_text_attribute_unresolved')
                result.append((kind,x.text or ''))
            elif kind=='fldChar':
                need(set(x.attrib)=={W+'fldCharType'} and x.get(W+'fldCharType') in ('begin','separate','end'),
                     'bookmark_body_field_marker_unresolved')
                result.append((kind,x.get(W+'fldCharType')))
            else:
                need(not (x.text or '').strip() and set(x.attrib)<={W+'type',W+'clear'},
                     'bookmark_body_break_attribute_unresolved')
                result.append((kind,tuple(sorted(x.attrib.items()))))
    return tuple(result)

def anchor_table(body):
    return ({x.get(W+'name'):x for x in body.iter(W+'bookmarkStart')},
            {x.get(W+'id'):x for x in body.iter(W+'bookmarkEnd')})

def full_plain_target(side,name,*,unique_text=True):
    body=side['body'];starts,ends=side['starts'],side['ends']
    need(name in starts,'bookmark_requested_name_missing')
    m=starts[name];end=ends.get(m.get(W+'id'));need(end is not None,'bookmark_range_unpaired')
    p=m.getparent()
    need(p.tag==W+'p' and p.getparent() is body and end.getparent() is p and p not in side['toc_paragraphs'],
         'bookmark_range_not_full_plain_paragraph')
    need(set(m.attrib)=={W+'name',W+'id'} and set(end.attrib)=={W+'id'} and not len(m) and not len(end),
         'bookmark_marker_metadata_unresolved')
    elems=list(p);runs=p.findall(W+'r');need(len(runs)==1,'bookmark_range_not_single_run')
    r=runs[0];idx=elems.index(r)
    need(elems.index(m)<idx<elems.index(end),'bookmark_range_not_single_run')
    need(all((x.tag==W+'pPr' and i==0) or (i<idx and x.tag==W+'bookmarkStart') or
             (i>idx and x.tag==W+'bookmarkEnd') or x is r for i,x in enumerate(elems)),
             'bookmark_range_not_full_plain_paragraph')
    need([x.tag for x in r] in ([W+'t'],[W+'rPr',W+'t']) and len(r[-1])==0
         and set(r[-1].attrib)<={XMLSPACE} and (r[-1].text or '').strip(),
         'bookmark_range_not_single_plain_text')
    # Every pre-existing mark around the same run must cover that whole run.
    # No range originating elsewere may cross our target paragraph.
    order=side['order'];prank=order[p];rrank=order[r];last=max(order[x] for x in p.iter())
    for mark in starts.values():
        stop=ends.get(mark.get(W+'id'))
        if order[mark]<last and order[stop]>prank:
            need(mark.getparent() is p and stop.getparent() is p and order[mark]<rrank<order[stop]
                 and set(mark.attrib)=={W+'name',W+'id'} and set(stop.attrib)=={W+'id'},
                 'bookmark_overlap_unresolved')
    target=text(p)
    need(target==r[-1].text,'bookmark_target_plain_text_unresolved')
    if unique_text:
        need(sum(text(q)==target for q in body.iter(W+'p'))==1,'bookmark_target_text_not_unique')
    need(p in side['lineage_positions'] and p in side['mapping'],'bookmark_target_lineage_unresolved')
    check_visibility(p,side['styles'])
    return dict(node=p,run=r,paragraph_text_sha256=digest(target.encode()),range_text_sha256=digest(r[-1].text.encode()),
                section=side['mapping'][p]+1,lineage_position=side['lineage_positions'][p],
                xpath=p.getroottree().getpath(p),name=name,old_id=m.get(W+'id'))

def literal_ref_target(code):
    """Only the supported literal REF target; no position/number switches."""
    m=re.fullmatch(r'\s*REF\s+(?:"([^"]+)"|([^\s"\\]+))(?:\s+\\h)?\s*',code,re.I)
    need(m,'bookmark_literal_ref_syntax_unresolved')
    name=m[1] or m[2]
    need(re.fullmatch(NAME,name),'bookmark_literal_ref_syntax_unresolved')
    return name

def structural_heading_target(target,styles):
    p=target['node']
    direct=p.find(W+'pPr/'+W+'outlineLvl')
    if direct is not None:return direct.get(W+'val') in tuple(str(i) for i in range(9))
    sid=p.find(W+'pPr/'+W+'pStyle')
    if sid is None:return False
    from word_web_header_candidate import style_chain
    for style in style_chain(sid.get(W+'val'),styles):
        level=style.element.find(W+'pPr/'+W+'outlineLvl')
        if level is not None:return level.get(W+'val') in tuple(str(i) for i in range(9))
    return False

def load_side(path,expected,requested,*,structural_toc_targets=False,allowed_literal_ref_targets=()):
    # The structural duplicate-title mode is exclusively for source-first
    # prevention; R37 cross-version recovery retains the unique-text proof.
    need(not allowed_literal_ref_targets or structural_toc_targets,'bookmark_literal_ref_scope_unresolved')

    raw=Path(path).read_bytes();need(digest(raw)==expected,'bookmark_source_sha_mismatch')
    with ZipFile(BytesIO(raw)) as z:
        mode=check_bookmark_write_scope(z)
        d=Document(BytesIO(raw));body=d._element.body
        need(all(x.tag in (W+'p',W+'sectPr') for x in body) and len(body.findall(W+'sectPr'))==1
             and body[-1].tag==W+'sectPr','bookmark_main_body_scope_unsupported')
        roots,problems=collect_field_ranges(d);need(not problems,'bookmark_malformed_body_fields')
        toc=[f for f in roots if f['opcode']=='TOC']
        need(len(toc)==1 and toc[0]['end'] is not None and not toc[0]['unsafe'] and not toc[0]['simple_fields'],
             'bookmark_toc_scope_unresolved')
        tc=toc[0]
        # Deliberately support only an outer plain automatic TOC made of
        # nested HYPERLINK/PAGEREF children, not a literal directory.
        need(re.fullmatch(r'TOC\s+\\o(?:\s+"[1-9]-[1-9]")?(?:\s+\\[huz])+',inst(tc).strip(),re.I),
             'bookmark_toc_instruction_unsupported')
        start,end=direct_p(tc['begin'],body),direct_p(tc['end'],body)
        i,j=body.index(start),body.index(end);need(i<=j,'bookmark_toc_scope_unresolved')
        scope=list(body)[i:j+1]
        need(all(p.tag==W+'p' for p in scope),'bookmark_toc_scope_unresolved')
        first=[x for x in start if x.tag==W+'r'];last=[x for x in end if x.tag==W+'r']
        need(first and last and tc['begin'].getparent() is first[0] and tc['end'].getparent() is last[-1],
             'bookmark_toc_boundary_not_exclusive')
        for p in scope:
            p_tokens(p)
            need(not list(p.iter(W+'sectPr')),'bookmark_toc_has_section_change')
            for m in p.findall(W+'bookmarkStart'):
                need(m.get(W+'name')=='_GoBack' and p is start,'bookmark_toc_bookmark_scope_unsupported')
            for m in p.findall(W+'bookmarkEnd'):
                need(p is end,'bookmark_toc_bookmark_scope_unsupported')
        mapping=section_map(d)
        starts,ends=anchor_table(body)
        if any(p.findall(W+'bookmarkStart') or p.findall(W+'bookmarkEnd') for p in scope):
            marks=[m for p in scope for m in p if m.tag in (W+'bookmarkStart',W+'bookmarkEnd')]
            need(len(marks)==2 and marks[0].tag==W+'bookmarkStart' and marks[1].tag==W+'bookmarkEnd' and
                 marks[0].get(W+'id')==marks[1].get(W+'id'),'bookmark_toc_bookmark_scope_unsupported')
        lineage=[p for p in body if p.tag==W+'p' and p not in scope]
        signature=tuple(p_tokens(p) for p in lineage)+(('final_section',section_signature(body[-1])),)
        styles={s.style_id:s for s in d.styles}
        sr=d.styles.element;ids=[x.get(W+'styleId') for x in sr.findall(W+'style')]
        need(all(ids) and len(ids)==len(set(ids)),'bookmark_style_id_ambiguous');check_style_defaults(sr,styles)
        # Source/TOC fields and standalone control text all participate in
        # the proof. Hidden or inherited hidden runs cannot be ignored.
        for p in scope:check_visibility(p,styles)
        side=dict(path=Path(path),sha=expected,mode=mode,body=body,doc=d,starts=starts,ends=ends,
                  order={n:i for i,n in enumerate(body.iter())},toc_paragraphs=set(scope),
                  lineage_positions={p:i for i,p in enumerate(lineage)},mapping=mapping,
                  lineage_signature=signature,styles=styles)
        rows=[]
        for f in tc['children']:
            need(f['opcode']=='HYPERLINK' and len(f['children'])==1 and not f['unsafe'] and not f['simple_fields'],
                 'bookmark_toc_nested_scope_unsupported')
            g=f['children'][0]
            need(g['opcode']=='PAGEREF' and not g['children'] and not g['unsafe'] and not g['simple_fields'],
                 'bookmark_toc_nested_scope_unsupported')
            a,sw=local_anchor(f,'HYPERLINK');b,sw2=local_anchor(g,'PAGEREF')
            need(a==b and not sw and sw2 and folio(''.join(g['cached_text'])),'bookmark_toc_anchor_mismatch')
            t=full_plain_target(side,a,unique_text=not structural_toc_targets)
            need(digest(''.join(f['cached_text']).encode())==t['paragraph_text_sha256'],'bookmark_toc_target_text_mismatch')
            rows.append((a,t))
        # Verify excluded paragraphs contain only the recognized outer field and
        # its literal nested rows. No extra hidden/control/source text is skipped.
        def frame(f):return [('fldChar','begin'),('instrText',inst(f)),('fldChar','separate')]
        field_end=[('fldChar','end')]
        exact=frame(tc)
        for f in tc['children']:
            g=f['children'][0]
            exact+=frame(f)+[('t',''.join(f['cached_text'])),('tab',())]+frame(g)+[('t',''.join(g['cached_text']))]+field_end+field_end
        exact+=field_end
        need(list(token for p in scope for token in p_tokens(p))==exact,'bookmark_toc_excluded_scope_not_exact')
        need(rows and len({a for a,t in rows})==len(rows),'bookmark_toc_target_duplicate')
        if structural_toc_targets:
            # A same-source exact explicit bookmark identity does not require
            # unique title text. All duplicate occurrences must themselves
            # be explicit different TOC target paragraphs, in different
            # sections with structural heading outline, not guessed prose.
            need(len({t['lineage_position'] for _,t in rows})==len(rows),
                 'bookmark_structural_target_duplicate')
            from collections import defaultdict
            groups=defaultdict(list)
            for _,target in rows:groups[text(target['node'])].append(target)
            for value,targets in groups.items():
                occurrences={p for p in body.iter(W+'p') if text(p)==value}
                need(occurrences=={t['node'] for t in targets},
                     'bookmark_structural_unowned_duplicate')
                if len(targets)>1:
                    need(len({t['section'] for t in targets})==len(targets) and
                         all(structural_heading_target(t,styles) for t in targets),
                         'bookmark_structural_duplicate_heading_unresolved')
        else:
            need(len({t['paragraph_text_sha256'] for a,t in rows})==len(rows),'bookmark_toc_target_duplicate')
        standalone=standalone_targets(path,expected)
        refs=standalone['references']
        direct=[f for f in roots if f['opcode'] in ('HYPERLINK','PAGEREF')]
        need(len(direct)==len(refs) and all(x['field_kind']=='complex' for x in refs),'bookmark_standalone_scope_unsupported')
        for f,x in zip(direct,refs):
            check_visibility(direct_p(f['begin'],body),styles)
            need(direct_p(f['begin'],body) is direct_p(f['end'],body),'bookmark_standalone_range_unsupported')
            a,_=local_anchor(f,f['opcode'])
            need(a==x['anchor'] and f['opcode']==x['opcode'] and not f['unsafe']
                 and not f['children'] and not f['simple_fields']
                 and all(not field_flag(n,'fldLock') and not field_flag(n,'dirty') for n in (f['begin'],f['end'])),
                 'bookmark_standalone_scope_unsupported')
        # No undisclosed target references in other stories or unsupported
        # field classes. External relationships are not in the initial scope.
        names={x.casefold() for x in requested}
        def mentions(s):return bool(names.intersection(x.casefold() for x in re.findall(NAME,s or '')))
        for f in roots:
            if f not in direct and f is not tc:
                if structural_toc_targets and f['opcode']=='REF' and any(mentions(inst(k)) for k in flatten_fields([f])):
                    target=literal_ref_target(inst(f))
                    need(target in allowed_literal_ref_targets and not f['children'] and not f['simple_fields'] and not f['unsafe']
                         and direct_p(f['begin'],body) is direct_p(f['end'],body),
                         'bookmark_literal_ref_scope_unresolved')
                    check_visibility(direct_p(f['begin'],body),styles)
                    continue
                need(not any(mentions(inst(k)) for k in flatten_fields([f])),
                     'bookmark_other_field_targets_unsupported')
        for member in z.namelist():
            if member.endswith('.rels'):
                need(all(x.get('TargetMode')!='External' for x in parse(z.read(member))),
                     'bookmark_external_relationship_unsupported')
            if not member.startswith('word/') or not member.endswith('.xml'):continue
            r=parse(z.read(member))
            need(not any(mentions(x.get(W+'anchor')) for x in r.iter(W+'hyperlink')),
                 'bookmark_explicit_anchor_reference_unsupported')
            if member!=DOC:
                need(not any(mentions(x.get(W+'instr')) for x in r.iter(W+'fldSimple')),
                     'bookmark_other_story_reference_unsupported')
                if any(True for _ in r.iter(W+'instrText',W+'fldChar')):
                    story_roots,errors=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=r)))
                    need(not errors and not any(mentions(inst(f)) for f in flatten_fields(story_roots)),
                         'bookmark_other_story_reference_unsupported')
        side.update(rows=rows,refs=refs,ref_signature=tuple((f['opcode'],inst(f),''.join(f['cached_text']),
                    side['lineage_positions'][direct_p(f['begin'],body)]) for f in direct))
        need(Path(path).read_bytes()==raw,'bookmark_source_changed_during_proof')
        return side

def reopen_copy_bytes(before,after,reopened_after,synthetic):
    if synthetic:
        need(reopened_after is None,'bookmark_synthetic_scope_unresolved')
        return None
    need(reopened_after is not None,'bookmark_native_reopened_copy_required')
    a,b,c=map(Path,(before,after,reopened_after))
    need(c.is_file() and not c.is_symlink() and not c.samefile(a) and not c.samefile(b),
         'bookmark_native_reopened_copy_required')
    raw=c.read_bytes();need(raw==b.read_bytes(),'bookmark_native_reopened_copy_mismatch')
    return raw

def prove_bookmark_recovery(before,after,receipt,*,synthetic=False,reopened_after=None):
    before_sha=digest(Path(before).read_bytes());after_sha=digest(Path(after).read_bytes())
    reopened_raw=reopen_copy_bytes(before,after,reopened_after,synthetic)
    req=validate_receipt(receipt,before_sha,after_sha,synthetic,digest(reopened_raw) if reopened_raw is not None else None)
    requested=[r['old_anchor'] for r in req]
    a=load_side(before,before_sha,requested);b=load_side(after,after_sha,requested)
    need(a['lineage_signature']==b['lineage_signature'],'bookmark_body_lineage_changed')
    need(a['ref_signature']==b['ref_signature'],'bookmark_standalone_instruction_changed')
    oldrows={x:t for x,t in a['rows']};newrows={x:t for x,t in b['rows']}
    need([t['paragraph_text_sha256'] for x,t in a['rows']]==[t['paragraph_text_sha256'] for x,t in b['rows']],
         'bookmark_toc_heading_sequence_changed')
    lost=Counter()
    for x,y in zip(a['refs'],b['refs']):
        need(x['target_status']=='bound' and x['anchor']==y['anchor'],'bookmark_before_reference_unbound')
        if x['anchor'] in requested:
            need(y['target_status']=='missing','bookmark_requested_target_not_missing');lost[x['anchor']]+=1
        else:
            need(y['target_status']=='bound' and x['target_text_sha256']==y['target_text_sha256']
                 and x['target_section']==y['target_section'],'bookmark_other_reference_changed')
    need(set(lost)==set(requested),'bookmark_requested_target_not_referenced')
    out=[]
    for row in req:
        old=row['old_anchor'];new=row['new_toc_anchor']
        need(old in oldrows and new in newrows and old!=new and old not in b['starts'],
             'bookmark_receipt_toc_target_unresolved')
        x,y=oldrows[old],newrows[new]
        for k in ('paragraph_text_sha256','range_text_sha256'):
            need(x[k]==y[k]==row[k],'bookmark_receipt_target_hash_mismatch')
        need(x['section']==y['section'] and x['lineage_position']==y['lineage_position'],
             'bookmark_target_lineage_changed')
        out.append({**row,'before_paragraph_xpath':x['xpath'],'after_paragraph_xpath':y['xpath'],
                    'section':y['section'],'lineage_position':y['lineage_position'],'reference_count':lost[old]})
    return {'protocol':'post_native_bookmark_recovery_proof_v1','status':'proof_only','before_sha256':before_sha,
            'after_sha256':after_sha,'before_guard':a['mode'],'after_guard':b['mode'],
            'evidence_class':receipt['evidence_class'],'mappings':out,'reference_count':sum(lost.values()),
            'native_observer_authenticated':False,'independent_browser_observation':receipt['independent_browser_observation'],
            'independent_file_verification':receipt['independent_file_verification'],
            'after_reopen_sha256':receipt['after_reopen_sha256'],'native_verified':False,'native_refresh_pass':False,'submission_ready':False}

import json,os,zlib
from copy import copy
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

def patch_bookmark_bytes(xml,proof_rows,occupied):
    """Insert two literal markers around each exact full-run target only.
    Original XML bytes are recovered by inverse deletion; no reserialization.
    """
    root=parse(xml)
    need(root.prefix=='w' and root.nsmap.get('w')==W[1:-1],'bookmark_patch_prefix_unresolved')
    text_utf8=xml.decode('utf-8')
    decl=re.match(r'\ufeff?<\?xml\s+([^?]+)\?>',text_utf8)
    if decl and 'encoding' in decl[1]:
        need(re.search(r"""encoding\s*=\s*['"]UTF-8['"]""",decl[1],re.I),
             'bookmark_xml_encoding_unresolved')
    runs=list(root.iter(W+'r'));indices={node:i for i,node in enumerate(runs)}
    wanted={};changes=[];seen=set(occupied)
    for row in proof_rows:
        target=root.xpath(row['after_paragraph_xpath'],namespaces={'w':W[1:-1]})
        need(len(target)==1,'bookmark_patch_paragraph_unresolved')
        p=target[0];r=p.findall(W+'r')
        need(len(r)==1 and r[0].prefix=='w' and r[0].nsmap.get('w')==W[1:-1]
             and digest(text(p).encode())==row['paragraph_text_sha256'],'bookmark_patch_run_unresolved')
        r=r[0];marks=p.findall(W+'bookmarkStart')
        need(any(m.get(W+'name')==row['new_toc_anchor'] for m in marks)
             and not any(m.get(W+'name')==row['old_anchor'] for m in root.iter(W+'bookmarkStart')),
             'bookmark_patch_anchor_unresolved')
        ident=max(seen,default=-1)+1;need(ident<2**31,'bookmark_id_capacity_unresolved');seen.add(ident)
        name=row['old_anchor'];start=f'<w:bookmarkStart w:id="{ident}" w:name={quoteattr(name)}/>'.encode('utf-8')
        stop=f'<w:bookmarkEnd w:id="{ident}"/>'.encode('ascii')
        idx=indices[r];need(idx not in wanted,'bookmark_patch_duplicate_run')
        wanted[idx]=(start,stop)
        changes.append(dict(old_anchor=name,new_toc_anchor=row['new_toc_anchor'],new_id=str(ident),paragraph_text_sha256=row['paragraph_text_sha256']))
    parser=expat.ParserCreate(namespace_separator='}')
    label=W[1:]+'r';depth=0;run_count=0;active=None;patches=[]
    def start(tag,attrs):
        nonlocal depth,run_count,active
        depth+=1
        if tag==label:
            if run_count in wanted:
                need(active is None,'bookmark_patch_nested_run_unresolved')
                offset=parser.CurrentByteIndex
                need(xml[offset:offset+4]==b'<w:r' and xml[offset+4:offset+5] in (b'>',b' ',b'\r',b'\n',b'\t'),'bookmark_patch_prefix_unresolved')
                active=(run_count,depth,offset)
            run_count+=1
    def end(tag):
        nonlocal depth,active
        if active is not None and tag==label and depth==active[1]:
            idx,_,lo=active;hi=parser.CurrentByteIndex
            need(xml[hi:hi+6]==b'</w:r>','bookmark_patch_run_end_unresolved')
            a,b=wanted[idx];patches.extend([(lo,a),(hi+6,b)]);active=None
        depth-=1
    parser.StartElementHandler=start;parser.EndElementHandler=end
    try:parser.Parse(xml,True)
    except (expat.ExpatError,LookupError,UnicodeError):raise ValueError('bookmark_patch_offsets_unresolved') from None
    need(active is None and run_count==len(runs) and len(patches)==len(wanted)*2
         and len({n for n,b in patches})==len(patches),'bookmark_patch_offsets_unresolved')
    chunks=[];source_cursor=0;destination_cursor=0;inverse=[]
    for offset,marker in sorted(patches):
        unchanged=xml[source_cursor:offset];chunks.append(unchanged);destination_cursor+=len(unchanged)
        chunks.append(marker);inverse.append((destination_cursor,marker));destination_cursor+=len(marker);source_cursor=offset
    chunks.append(xml[source_cursor:])
    result=b''.join(chunks);undo=bytearray(result)
    for offset,marker in reversed(inverse):
        need(undo[offset:offset+len(marker)]==marker,'bookmark_inverse_span_unresolved')
        del undo[offset:offset+len(marker)]
    need(bytes(undo)==xml,'bookmark_inverse_bytes_mismatch')
    # Independently invert parsed nodes as well and compare canonical trees.
    after=parse(result);added_ids={x['new_id'] for x in changes};added_names={x['old_anchor'] for x in changes}
    starts=[x for x in after.iter(W+'bookmarkStart') if x.get(W+'id') in added_ids]
    ends=[x for x in after.iter(W+'bookmarkEnd') if x.get(W+'id') in added_ids]
    need(len(starts)==len(ends)==len(changes) and {x.get(W+'name') for x in starts}==added_names,
         'bookmark_inverse_marker_unresolved')
    for x in starts+ends:x.getparent().remove(x)
    need(E.tostring(after,method='c14n')==E.tostring(root,method='c14n'),
         'bookmark_inverse_structure_mismatch')
    return result,changes

def prepare_bookmark_candidate(before,after,receipt,destination,*,synthetic=False,reopened_after=None,
                               receipt_path=None,expected_receipt_sha256=None):
    before,after,destination=map(Path,(before,after,destination));temporary=None
    answer={'protocol':'post_native_bookmark_candidate_v1','status':'hold','native_verified':False,
            'native_refresh_pass':False,'submission_ready':False,'native_observer_authenticated':False,'findings':[]}
    try:
        need(before.is_file() and after.is_file() and not before.is_symlink() and not after.is_symlink()
             and not before.samefile(after),'bookmark_source_copy_unresolved')
        need(destination.parent.is_dir() and not destination.parent.is_symlink() and
             not destination.exists() and not destination.is_symlink(),'bookmark_destination_collision')
        receipt_frozen=json.dumps(receipt,sort_keys=True,separators=(',',':'),ensure_ascii=False)
        raw_receipt=None
        if receipt_path is not None:
            from semantic_contract import strict_json_loads
            receipt_path=Path(receipt_path)
            need(receipt_path.is_file() and not receipt_path.is_symlink(),'bookmark_receipt_file_unresolved')
            raw_receipt=receipt_path.read_bytes()
            need(digest(raw_receipt)==expected_receipt_sha256 and strict_json_loads(raw_receipt.decode("utf-8"))==receipt,
                 'bookmark_receipt_file_mismatch')
        else:
            need(synthetic and expected_receipt_sha256 is None,'bookmark_native_receipt_file_required')
        raw_before,raw_after=before.read_bytes(),after.read_bytes()
        raw_reopened=reopen_copy_bytes(before,after,reopened_after,synthetic)
        proof=prove_bookmark_recovery(before,after,receipt,synthetic=synthetic,reopened_after=reopened_after)
        need(digest(raw_before)==proof['before_sha256'] and digest(raw_after)==proof['after_sha256'],'bookmark_source_changed_during_proof')
        requested=[m['old_anchor'] for m in proof['mappings']]
        original=load_side(after,proof['after_sha256'],requested)
        with ZipFile(BytesIO(raw_after)) as z:
            occupied,_=inspect_structure(z)
            with ZipFile(BytesIO(raw_before)) as bz:
                old_ids,_=inspect_structure(bz);occupied.update(old_ids)
            xml,added=patch_bookmark_bytes(z.read(DOC),proof['mappings'],occupied)
            with NamedTemporaryFile(dir=destination.parent,suffix='.docx',delete=False) as t:temporary=Path(t.name)
            with ZipFile(temporary,'w') as o:
                o.comment=z.comment
                for i in z.infolist():
                    o.writestr(copy(i),xml if i.filename==DOC else z.read(i.filename))
            with ZipFile(temporary) as check:
                need(check.testzip() is None and check.namelist()==z.namelist() and check.comment==z.comment and
                     check.read(DOC)==xml and all(check.read(n)==z.read(n) for n in z.namelist() if n!=DOC),
                     'bookmark_candidate_package_changed')
                need(check_bookmark_write_scope(check)==proof['after_guard'],'bookmark_candidate_guard_changed')
        data=temporary.read_bytes();candidate=load_side(temporary,digest(data),requested)
        need(candidate['lineage_signature']==original['lineage_signature'] and
             candidate['ref_signature']==original['ref_signature'],'bookmark_candidate_body_or_fields_changed')
        need([(a,t['paragraph_text_sha256'],t['section'],t['lineage_position'],t['old_id']) for a,t in candidate['rows']]==
             [(a,t['paragraph_text_sha256'],t['section'],t['lineage_position'],t['old_id']) for a,t in original['rows']],
             'bookmark_candidate_automatic_toc_changed')
        need(set(candidate['starts'])==set(original['starts'])|set(requested) and
             all(candidate['starts'][n].get(W+'id')==original['starts'][n].get(W+'id') for n in original['starts']),
             'bookmark_candidate_existing_anchor_changed')
        need(all(x['target_status']=='bound' for x in candidate['refs']),'bookmark_candidate_references_unbound')
        source=load_side(before,proof['before_sha256'],requested)
        need([(x['anchor'],x['opcode'],x['target_text_sha256'],x['target_section']) for x in candidate['refs']]==
             [(x['anchor'],x['opcode'],x['target_text_sha256'],x['target_section']) for x in source['refs']],
             'bookmark_candidate_reference_binding_changed')
        for m in proof['mappings']:
            t=full_plain_target(candidate,m['old_anchor'])
            need(t['paragraph_text_sha256']==m['paragraph_text_sha256'] and t['range_text_sha256']==m['range_text_sha256']
                 and t['section']==m['section'] and t['lineage_position']==m['lineage_position'],
                 'bookmark_candidate_restored_range_changed')
        need(not before.is_symlink() and not after.is_symlink() and not destination.parent.is_symlink()
             and before.read_bytes()==raw_before and after.read_bytes()==raw_after and temporary.read_bytes()==data and
             json.dumps(receipt,sort_keys=True,separators=(',',':'),ensure_ascii=False)==receipt_frozen and
             reopen_copy_bytes(before,after,reopened_after,synthetic)==raw_reopened and
             (receipt_path is None or (not receipt_path.is_symlink() and receipt_path.read_bytes()==raw_receipt)),
             'bookmark_source_changed_during_generation')
        os.link(temporary,destination)
        answer.update(proof)
        answer.update(protocol='post_native_bookmark_candidate_v1',status='candidate_requires_native_review',
                      candidate_sha256=digest(data),candidate_bytes=len(data),
                      receipt_sha256=digest(raw_receipt) if raw_receipt is not None else digest(receipt_frozen.encode()),
                      candidate_crc32=f'{zlib.crc32(data):08x}',
                      exact_inverse_xml=True,changed_parts=[DOC],explicit_inactive_metadata_preserved=proof['after_guard']=='explicit_inactive_preserved',
                      added_bookmarks=added,findings=[],
                      required_followups=['verify exact candidate in required native editors, save/reopen and standard-download',
                        'test each standalone reference to the exact body target',
                        'repeat native whole-table refresh separately; original native failure is not repaired',
                        'reject any change to document pages, fields, TOC, numbering, anchors or printed layout outside requested bookmarks'])
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,E.XMLSyntaxError,E.XPathError) as e:
        msg=str(e);answer['findings']=[msg if re.fullmatch(r'[a-z][a-z0-9_]{0,95}',msg) else 'bookmark_candidate_scope_unresolved']
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return answer


def main():
    import argparse
    from semantic_contract import strict_json_loads
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before',type=Path);parser.add_argument('after',type=Path)
    parser.add_argument('receipt',type=Path);parser.add_argument('destination',type=Path)
    parser.add_argument('--before-sha256',required=True);parser.add_argument('--after-sha256',required=True)
    parser.add_argument('--receipt-sha256',required=True);parser.add_argument('--reopened-after',type=Path)
    parser.add_argument('--synthetic-fixture',action='store_true')
    args=parser.parse_args()
    try:
        need(args.before.is_file() and args.after.is_file() and args.receipt.is_file()
             and not any(p.is_symlink() for p in (args.before,args.after,args.receipt)),
             'bookmark_source_file_unresolved')
        need(digest(args.before.read_bytes())==args.before_sha256 and digest(args.after.read_bytes())==args.after_sha256,
             'bookmark_cli_source_sha_mismatch')
        raw=args.receipt.read_bytes();need(digest(raw)==args.receipt_sha256,'bookmark_cli_receipt_sha_mismatch')
        record=strict_json_loads(raw.decode("utf-8"))
        need(isinstance(record,dict) and record.get('before_sha256')==args.before_sha256
             and record.get('after_sha256')==args.after_sha256,'bookmark_cli_receipt_source_mismatch')
        result=prepare_bookmark_candidate(args.before,args.after,record,args.destination,
              synthetic=args.synthetic_fixture,reopened_after=args.reopened_after,
              receipt_path=args.receipt,expected_receipt_sha256=args.receipt_sha256)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,E.XMLSyntaxError,E.XPathError) as e:
        msg=str(e);result={'protocol':'post_native_bookmark_candidate_v1','status':'hold','native_verified':False,
            'native_refresh_pass':False,'submission_ready':False,'native_observer_authenticated':False,
            'findings':[msg if re.fullmatch(r'[a-z][a-z0-9_]{0,95}',msg) else 'bookmark_cli_scope_unresolved']}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['status']=='candidate_requires_native_review' else 2

if __name__=='__main__':raise SystemExit(main())
