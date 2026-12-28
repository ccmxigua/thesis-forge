"""Read-only proof of a narrowly non-visible duplicate TOC end style; never release."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
from copy import deepcopy
from hashlib import sha256
import argparse,json,re
from lxml import etree as E
from docx import Document
from post_native_bookmark_candidate import W,DOC,check_bookmark_write_scope,canonical_package_xml
from saved_docx_guard import check_visibility,check_style_defaults
from toc_refresh import collect_field_ranges,flatten_fields,toc_style_definitions,toc_style_kind,toc_style_label_kind
from native_toc_folio_gate import _exact_end_control_style_properties,section_map

def need(ok,code):
 if not ok:raise ValueError(code)
def normalized(s):return re.sub(r'[\s_\-]+','',s.casefold())
def alias_style_shape(s):
 need(set(s.attrib)=={W+'type',W+'styleId',W+'customStyle'} and s.get(W+'customStyle')=='1','end_alias_metadata_unresolved')
 permitted={'name','uiPriority','pPr','rPr'}
 need(all(E.QName(n).namespace==W[1:-1] and E.QName(n).localname in permitted for n in s) and len({n.tag for n in s})==len(s),'end_alias_style_properties_unresolved')
 for p in s:
  if p.tag in (W+'name',W+'uiPriority'):
   need(not len(p) and set(p.attrib)=={W+'val'},'end_alias_style_properties_unresolved')
  elif p.tag==W+'pPr':
   need(not p.attrib and [n.tag for n in p]==[W+'spacing'],'end_alias_style_properties_unresolved')
   q=p[0];need(not len(q) and q.attrib=={W+'after':'200',W+'line':'276',W+'lineRule':'auto'},'end_alias_style_properties_unresolved')
  else:
   allowed={'rFonts':{'ascii','hAnsi','eastAsiaTheme','cstheme'},'sz':{'val'},'szCs':{'val'},'lang':{'val','eastAsia','bidi'}}
   need(not p.attrib and len({n.tag for n in p})==len(p),'end_alias_style_properties_unresolved')
   for q in p:
    local=E.QName(q).localname
    need(q.tag==W+local and local in allowed and not len(q) and set(q.attrib)<={W+k for k in allowed[local]},'end_alias_style_properties_unresolved')
def prove(raw):
 with ZipFile(BytesIO(raw)) as z:
  check_bookmark_write_scope(z);parts=canonical_package_xml(z);d=Document(BytesIO(raw));body=d._element.body
  need(all(p.tag in (W+'p',W+'sectPr') for p in body),'end_alias_body_scope_unresolved')
  roots,errors=collect_field_ranges(d);tocs=[f for f in flatten_fields(roots) if f['opcode']=='TOC']
  need(not errors and len(tocs)==1,'end_alias_outer_field_unresolved');toc=tocs[0]
  need(toc in roots and not toc['unsafe'] and not toc['simple_fields'] and toc['separator'] is not None and toc['end'] is not None,'end_alias_outer_field_unresolved')
  end=toc['end'];run=end.getparent();p=run.getparent();beg=toc['begin'];first=beg.getparent().getparent()
  need(p.getparent() is body and first.getparent() is body and p is not first,'end_alias_paragraph_unresolved')
  styled=p.find(W+'pPr/'+W+'pStyle');need(styled is not None,'end_alias_style_missing')
  pr=styled.getparent();alias_id=styled.get(W+'val')
  need(len(p)==3 and list(p)[:2]==[pr,run] and p[-1].tag==W+'bookmarkEnd' and list(run)==[end] and end.attrib=={W+'fldCharType':'end'} and not len(end) and not (end.text or '').strip(),'end_alias_paragraph_not_inert')
  need(not pr.attrib and not (pr.text or '').strip() and not (pr.tail or '').strip() and not len(styled) and set(styled.attrib)=={W+'val'} and not (styled.text or '').strip() and not (styled.tail or '').strip(),'end_alias_paragraph_style_properties_unresolved')
  need(_exact_end_control_style_properties(pr,styled,d,section_map(d)[end]),'end_alias_tab_geometry_unresolved')
  styles=d.styles.element;by_id={s.get(W+'styleId'):s for s in styles.findall(W+'style')}
  need(None not in by_id and len(by_id)==len(styles.findall(W+'style')) and alias_id in by_id,'end_alias_style_ambiguous')
  alias=by_id[alias_id];alias_style_shape(alias);name=alias.find(W+'name')
  need(name is not None and toc_style_label_kind(name.get(W+'val',''))=='row','end_alias_style_not_row')
  norm=normalized(name.get(W+'val',''));siblings=[s for s in by_id.values() if s.get(W+'type')=='paragraph' and s.find(W+'name') is not None and normalized(s.find(W+'name').get(W+'val',''))==norm]
  need(len(siblings)==2,'end_alias_style_group_unresolved');primary=next(s for s in siblings if s is not alias);primary_id=primary.get(W+'styleId')
  # Retain the strict default on the real source; transient copy only proves
  # removing the one proposed inert alias leaves no other ambiguity.
  try:toc_style_definitions(styles)
  except ValueError as e:need(str(e)=='toc_style_definition_ambiguous','end_alias_other_style_failure')
  else:raise ValueError('end_alias_original_not_ambiguous')
  temp=deepcopy(styles);temp.remove(next(s for s in temp.findall(W+'style') if s.get(W+'styleId')==alias_id))
  defs=toc_style_definitions(temp);need(toc_style_kind(primary_id,defs)=='row','end_alias_primary_not_row')
  use=[]
  for part,r in parts.items():
   for n in r.iter():
    if not isinstance(n.tag,str):continue
    local=E.QName(n).localname
    if n.get(W+'val') in (alias_id,primary_id) and (('style' in local.casefold()) or local in ('basedOn','next','link')):
     if part==DOC and n.tag==W+'pStyle':use.append((n.get(W+'val'),n.getparent().getparent()))
     else:raise ValueError('end_alias_extra_style_reference')
  aliases=[q for name,q in use if name==alias_id];need(len(aliases)==1,'end_alias_extra_style_reference')
  # Use fresh Document nodes for actual exact scope and controls.
  order={x:i for i,x in enumerate(body.iter())};lo,hi=order[toc['separator']],order[end]
  visible_rows=[]
  for q in body.findall(W+'p'):
   n=q.find(W+'pPr/'+W+'pStyle')
   if n is None or n.get(W+'val')!=primary_id:continue
   t=[x for x in q.iter(W+'t') if (x.text or '').strip()]
   need(t and all(lo<order[x]<hi for x in t),'end_alias_primary_outside_visible_result')
   visible_rows.append(q)
  need(visible_rows and len(visible_rows)==sum(name==primary_id for name,q in use),'end_alias_primary_row_scope_unresolved')
  marks=[n for n in body.iter(W+'bookmarkStart') if n.get(W+'name','').casefold()=='_goback']
  need(len(marks)==1 and marks[0].get(W+'name')=='_GoBack','end_alias_goback_unresolved')
  st=marks[0];bid=st.get(W+'id');finish=p[-1]
  need(st.getparent() is first and set(st.attrib)=={W+'name',W+'id'} and not len(st) and set(finish.attrib)=={W+'id'} and finish.get(W+'id')==bid and not len(finish) and list(first).index(st)+1==list(first).index(beg.getparent()) and len([n for n in body.iter(W+'bookmarkStart') if n.get(W+'id')==bid])==1 and len([n for n in body.iter(W+'bookmarkEnd') if n.get(W+'id')==bid])==1,'end_alias_goback_unresolved')
  # Other overlapping ranges are not an isolated end-control identity.
  starts=list(body.iter(W+'bookmarkStart'));ends=list(body.iter(W+'bookmarkEnd'))
  ids=[n.get(W+'id') for n in starts];end_ids=[n.get(W+'id') for n in ends]
  need(None not in ids+end_ids and len(set(ids))==len(ids) and len(set(end_ids))==len(end_ids) and set(ids)==set(end_ids),'end_alias_bookmark_pair_ambiguous')
  by_end={n.get(W+'id'):n for n in ends}
  for n in starts:
   e=by_end[n.get(W+'id')]
   need(order[n]<order[e],'end_alias_bookmark_reversed')
   if n is not st:need(not(order[n]<order[finish] and order[e]>order[st]),'end_alias_overlapping_bookmark')
  # No consumer of this range, even if differently cased.
  for part,r in parts.items():
   from types import SimpleNamespace
   story,err=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=r)))
   need(not err,'end_alias_story_field_malformed')
   code=' '.join(''.join(f['instruction']) for f in flatten_fields(story))+' '+' '.join(n.get(W+'instr','') for n in r.iter(W+'fldSimple'))+' '+' '.join(n.get(W+'anchor','') for n in r.iter(W+'hyperlink'))
   need(not re.search(r'(?i)(?<!\w)_goback(?!\w)',code),'end_alias_goback_consumer')
   if part!=DOC:need(not any(n.get(W+'name','').casefold()=='_goback' for n in r.iter(W+'bookmarkStart')),'end_alias_goback_unresolved')
  sty={s.style_id:s for s in d.styles};check_style_defaults(styles,sty)
  for q in [p]+visible_rows:check_visibility(q,sty)
  return dict(primary_style_id=primary_id,empty_alias_style_id=alias_id,normalized_style_label=norm,visible_rows=len(visible_rows),goback_full_outer_range=True)
def diagnose(path):
 out=dict(status='hold',strict_gate_unchanged=True,native_verified=False,submission_ready=False,findings=[])
 try:
  p=Path(path);need(p.is_file() and not p.is_symlink(),'end_alias_source_unresolved');raw=p.read_bytes()
  result=prove(raw);need(p.read_bytes()==raw,'end_alias_source_changed')
  out.update(status='empty_end_alias_proved_diagnostic_only',source_sha256=sha256(raw).hexdigest(),details=result)
 except Exception as e:out['findings'].append(str(e))
 return out
def main():
 a=argparse.ArgumentParser(description=__doc__);a.add_argument('source');args=a.parse_args();r=diagnose(args.source);print(json.dumps(r,indent=2));return 2 if r['status']=='hold' else 0
if __name__=='__main__':raise SystemExit(main())
