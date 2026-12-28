"""Private post-native literal body REF cache repair. No native/live acceptance."""
from pathlib import Path
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
from xml.parsers import expat
from xml.sax.saxutils import escape
from tempfile import NamedTemporaryFile
from copy import copy
import argparse,json,re,os
from lxml import etree as E
from docx import Document
import fitz
from pypdf import PdfReader
from post_native_bookmark_candidate import (W,DOC,XMLSPACE,check_bookmark_write_scope,
 canonical_package_xml,structural_heading_target)
from saved_docx_guard import check_style_defaults,check_visibility,check_title_runs
from toc_refresh import collect_field_ranges,flatten_fields
from native_toc_folio_gate import visible_ink_region,require_print_frames
from semantic_contract import strict_json_loads,canonical_json

def need(ok,code):
 if not ok:raise ValueError(code)
def digest(raw):return sha256(raw).hexdigest()
def get(path):
 p=Path(path);need(p.is_file() and not p.is_symlink(),'source_file_unresolved');return p.read_bytes()
def safe_text(s):
 return isinstance(s,str) and bool(s) and s==s.strip() and not any(ord(c)<32 for c in s)
def pure(node):
 need(node.tag==W+'r' and [c.tag for c in node] in ([W+'t'],[W+'rPr',W+'t']) and not len(node[-1]) and set(node[-1].attrib)<={XMLSPACE},'ref_plain_text_unresolved')
 return node[-1]
def bind(raw):
 with ZipFile(BytesIO(raw)) as z:
  protection=check_bookmark_write_scope(z)
  parsed=canonical_package_xml(z)
  d=Document(BytesIO(raw));body=d._element.body
  need(all(p.tag in (W+'p',W+'sectPr') for p in body),'ref_body_scope_unresolved')
  styles={s.style_id:s for s in d.styles}
  need(len(styles)==len(d.styles),'ref_duplicate_style')
  check_style_defaults(d.styles.element,styles)
  roots,errors=collect_field_ranges(d);need(not errors,'ref_fields_malformed')
  frames=list(flatten_fields(roots)); refs=[f for f in frames if f['opcode']=='REF']
  need(refs,'ref_no_supported_fields')
  for part,root in parsed.items():
   need(not any(re.match(r'\s*REF\b',s.get(W+'instr',''),re.I) for s in root.iter(W+'fldSimple')),'ref_simple_unsupported')
   if part!=DOC:
    # Whole story instruction stream, not individual fragments.
    from types import SimpleNamespace
    if any(True for _ in root.iter(W+'fldChar',W+'instrText')):
     r,err=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=root)))
     need(not err and not any(f['opcode']=='REF' for f in flatten_fields(r)),'ref_other_story_unsupported')
  starts=list(body.iter(W+'bookmarkStart'));ends=list(body.iter(W+'bookmarkEnd'))
  names=[x.get(W+'name','') for x in starts];ids=[x.get(W+'id') for x in starts]
  need(all(names) and None not in ids and len({x.casefold() for x in names})==len(names) and len(set(ids))==len(ids) and sorted(ids)==sorted(x.get(W+'id','') for x in ends),'ref_bookmarks_ambiguous')
  othernames={n.get(W+'name','').casefold() for part,r in parsed.items() if part!=DOC for n in r.iter(W+'bookmarkStart')}
  order={n:i for i,n in enumerate(body.iter())};nodes=list(body.iter(W+'t'));rows=[];bound=[]
  for f in refs:
   need(f in roots and not f['unsafe'] and not f['children'] and not f['simple_fields'],'ref_nested_or_unsafe')
   m=re.fullmatch(r'\s*REF\s+([A-Za-z][A-Za-z0-9_]{0,39})\s*',''.join(f['instruction']),re.I)
   need(m is not None,'ref_literal_no_switch_required');name=m[1]
   need(name in names and name.casefold() not in othernames,'ref_exact_target_missing')
   mark=starts[names.index(name)];end=next(x for x in ends if x.get(W+'id')==mark.get(W+'id'))
   target=mark.getparent();need(target.tag==W+'p' and target.getparent() is body and end.getparent() is target and structural_heading_target({'node':target},styles),'ref_target_not_heading')
   runs=target.findall(W+'r');check_title_runs(runs);check_visibility(target,styles)
   elems=list(target);a,b=elems.index(mark),elems.index(end)
   need(runs and all(a<elems.index(r)<b for r in runs) and all(x.tag in (W+'pPr',W+'r',W+'bookmarkStart',W+'bookmarkEnd') for x in elems),'ref_target_not_full_plain_range')
   for st in starts:
    en=next(x for x in ends if x.get(W+'id')==st.get(W+'id'))
    if order[st]<max(order[x] for x in target.iter()) and order[en]>order[target]:
     need(st.getparent() is target and en.getparent() is target and all(order[st]<order[r]<order[en] for r in runs) and set(st.attrib)=={W+'id',W+'name'} and set(en.attrib)=={W+'id'} and not len(st) and not len(en),'ref_range_overlap_unresolved')
   title=''.join(pure(r).text or '' for r in runs);need(safe_text(title),'ref_target_text_unresolved')
   # Explicit/inherited list numbering changes literal REF semantics.
   from word_web_header_candidate import style_chain
   sid=target.find(W+'pPr/'+W+'pStyle')
   need(not list(target.iter(W+'numPr')) and (sid is None or all(not list(s.element.iter(W+'numPr')) for s in style_chain(sid.get(W+'val'),styles))),'ref_target_numbering_unresolved')
   p=f['begin'].getparent().getparent();need(p.tag==W+'p' and p.getparent() is body and p is not target and not list(p.iter(W+'bookmarkStart',W+'bookmarkEnd')),'ref_control_not_direct_body')
   check_visibility(p,styles)
   lo,hi=order[p],max(order[x] for x in p.iter())
   for st in starts:
    en=next(x for x in ends if x.get(W+'id')==st.get(W+'id'))
    need(order[st]<order[en],'ref_reversed_bookmark_range')
    need(not (order[st]<hi and order[en]>lo),'ref_control_bookmark_overlap')
   children=[r for r in p if r.tag!=W+'pPr'];need(all(r.tag==W+'r' for r in children),'ref_control_shape_unresolved')
   def index(n):
    need(n is not None and n.getparent() in children and [x for x in n.getparent() if x.tag!=W+'rPr']==[n],'ref_control_shape_unresolved')
    return children.index(n.getparent())
   a,b,c=[index(f[k]) for k in ('begin','separator','end')]
   need(a<b and c==b+2,'ref_single_cache_required')
   for k,v in [('begin','begin'),('separator','separate'),('end','end')]:
    n=f[k];need(set(n.attrib)=={W+'fldCharType'} and n.get(W+'fldCharType')==v and not len(n),'ref_field_marker_unresolved')
   need([index(n) for n in f['instruction_nodes']]==list(range(a+1,b)),'ref_instruction_unresolved')
   cache=pure(children[b+1]);old=cache.text;need(safe_text(old),'ref_cache_text_unresolved')
   prefix=''.join(pure(r).text or '' for r in children[:a]);suffix=''.join(pure(r).text or '' for r in children[c+1:])
   line=prefix+old+suffix;need(safe_text(line) and (prefix or suffix),'ref_pdf_line_context_unresolved')
   rows.append(dict(target=name,target_text=title,target_range_sha256=digest(title.encode()),prefix=prefix,suffix=suffix,target_paragraph=body.index(target),control_paragraph=body.index(p),cache_node=nodes.index(cache),cached=old,line=line))
   bound.append(cache)
  need(len({r['cache_node'] for r in rows})==len(rows),'ref_cache_ambiguous')
  # A single printed occurrence cannot prove two XML controls, even if
  # repeated (page,line) values in a receipt are internally consistent.
  need(len({r['line'] for r in rows})==len(rows),'ref_source_pdf_line_not_injective')
  # Exclude identical ordinary paragraph text in any package story too.
  all_lines=[''.join(t.text or '' for t in p.iter(W+'t')).strip()
             for part,root in parsed.items() for p in root.iter(W+'p')]
  need(all(sum(r['line'] in value for value in all_lines)==1 for r in rows),'ref_source_pdf_line_not_unique')
  return d,rows,bound,protection
def inventory(source):
 try:
  _,rows,_,protection=bind(get(source));return dict(status='inventory_only',rows=rows,protection=protection,native_verified=False,native_observer_authenticated=False)
 except Exception as e:return dict(status='hold',rows=[],findings=[str(e)],native_verified=False,native_observer_authenticated=False)
def patch(xml,doc,bound,rows):
 need(b'<!DOCTYPE' not in xml,'ref_dtd_unsupported')
 nodes=list(doc._element.body.iter(W+'t'));wanted={nodes.index(n):(escape(r['cached']).encode(),escape(r['target_text']).encode()) for n,r in zip(bound,rows) if r['cached']!=r['target_text']}
 parser=expat.ParserCreate(namespace_separator='}');i=0;active=None;patches=[]
 def start(tag,attrs):
  nonlocal i,active
  if tag==W[1:]+'t':need(active is None,'ref_nested_text');active=i;i+=1
 def end(tag):
  nonlocal active
  if tag!=W[1:]+'t':return
  if active in wanted:
   old,new=wanted[active];hi=parser.CurrentByteIndex;lo=hi-len(old)
   need(xml[lo-1:hi]==b'>'+old and xml[hi:hi+2]==b'</','ref_cache_literal_unresolved');patches.append((lo,hi,old,new))
  active=None
 parser.StartElementHandler=start;parser.EndElementHandler=end;parser.Parse(xml,True)
 need(i==len(nodes) and len(patches)==len(wanted) and patches,'ref_patch_offsets_unresolved')
 out=bytearray(xml)
 for lo,hi,old,new in reversed(patches):out[lo:hi]=new
 inverse=bytearray(out);shift=0;undo=[]
 for lo,hi,old,new in patches:undo.append((lo+shift,lo+shift+len(new),old));shift+=len(new)-len(old)
 for lo,hi,old in reversed(undo):inverse[lo:hi]=old
 need(bytes(inverse)==xml,'ref_inverse_mismatch')
 return bytes(out)
def verify_pdf_clipping(pg):
 # Accept only no clipping or the exact full-page WPS rectangular clip
 # before all content. Arbitrary paths, clipping text and recursively
 # interpreted XObjects cannot establish physical visibility here.
 need(int(pg.get('/Rotate',0))==0 and float(pg.get('/UserUnit',1))==1 and
      tuple(map(float,pg.mediabox))==tuple(map(float,pg.cropbox)) and
      tuple(map(float,pg.mediabox))[:2]==(0.,0.),'ref_pdf_frame_unresolved')
 stream=pg.get_contents();need(stream is not None,'ref_pdf_stream_unresolved')
 ops=stream.operations;clips=[i for i,(_,op) in enumerate(ops) if op in (b'W',b'W*')]
 need(not any(op in (b'Do',b'INLINE IMAGE',b'BI',b'ID',b'EI') for _,op in ops),'ref_pdf_nested_paint_unresolved')
 need(all(op!=b'Tr' or len(v)==1 and int(v[0])==0 for v,op in ops),'ref_pdf_text_render_mode_unresolved')
 if not clips:return
 width,height=map(float,(pg.mediabox.width,pg.mediabox.height))
 expected=[([],b'q'),([1,0,0,-1,0,height],b'cm'),([],b'q'),([0,0,width,height],b're'),([],b'W*'),([],b'n')]
 need(clips==[4] and ops[:6]==expected,'ref_pdf_clipping_unresolved')
def proof_pdf(raw,rows,doc=None):
 with fitz.open(stream=raw,filetype='pdf') as pdf:
  require_print_frames(pdf,raw)
  if doc is not None:
   sizes={(float(s.page_width.pt),float(s.page_height.pt)) for s in doc.sections
          if s.page_width is not None and s.page_height is not None}
   need(sizes and all(any(abs(p.rect.width-w)<.001 and abs(p.rect.height-h)<.001 for w,h in sizes) for p in pdf),'ref_pdf_source_sheet_size_unresolved')
  other=PdfReader(BytesIO(raw));need(len(other.pages)==len(pdf),'ref_pdf_page_count_unresolved')
  for p in other.pages:verify_pdf_clipping(p)
  lines=[]
  for i,p in enumerate(pdf,1):
   for block in p.get_text('dict')['blocks']:
    for line in block.get('lines',[]):
     lines.append((i,''.join(s['text'] for s in line['spans']),line['bbox']))
  second=[(i,s.strip()) for i,p in enumerate(other.pages,1) for s in p.extract_text().splitlines()]
  for r in rows:
   line=r['line'];hits=[(i,b) for i,s,b in lines if s==line]
   need(len(hits)==1 and hits[0][0]==r['page'] and [i for i,s in second if s==line]==[r['page']],'ref_pdf_exact_visible_line_unresolved')
   visible_ink_region(pdf[r['page']-1],hits[0][1])
def prepare(source,pdf,post,attempt,receipt,destination,*,synthetic=False,receipt_path=None,expected_receipt_sha256=None):
 result=dict(status='hold',native_verified=False,native_live_update_pass=False,native_observer_authenticated=False,submission_ready=False,findings=[]);tmp=None
 try:
  paths=[Path(x) for x in (source,pdf,post,attempt)];dest=Path(destination)
  need(len({p.resolve() for p in paths})==4 and len({p.stat().st_ino for p in paths})==4,'ref_distinct_readbacks_required')
  need(not dest.exists() and not dest.is_symlink() and dest.suffix=='.docx','ref_new_destination_required')
  raw,praw,araw,fraw=map(get,paths)
  # Formal calls bind the precise immutable UTF-8 receipt payload. Synthetic
  # unit-level API controls may omit it, but the actual native path may not.
  rraw=None;rp=None
  need((receipt_path is None)==(expected_receipt_sha256 is None),'ref_receipt_path_sha_pair_required')
  need(synthetic or receipt_path is not None,'ref_native_exact_receipt_required')
  if receipt_path is not None:
   rp=Path(receipt_path);need(rp.resolve() not in {x.resolve() for x in paths+[dest]} and rp.stat().st_ino not in {x.stat().st_ino for x in paths},'ref_receipt_distinct_source_required')
   rraw=get(rp)
   need(digest(rraw)==expected_receipt_sha256,'ref_receipt_sha_mismatch')
   parsed=strict_json_loads(rraw.decode('utf-8'))
   need(type(parsed) is dict and canonical_json(parsed)==canonical_json(receipt),'ref_receipt_payload_mismatch')
  required={'schema','synthetic','app','object_alias','source_sha256','pdf_sha256','post_sha256','attempt_sha256','native_update_outcome','rows'}
  if not synthetic:required|={'operator','file_verifier','independent_browser_observation','independent_file_verification'}
  need(type(receipt) is dict and set(receipt)==required and type(receipt.get('object_alias')) is str and bool(receipt['object_alias'].strip()),'ref_receipt_schema_unresolved')
  need(raw==araw==fraw,'ref_native_version_mismatch')
  expected={k:digest(v) for k,v in zip(('source_sha256','pdf_sha256','post_sha256','attempt_sha256'),(raw,praw,araw,fraw))}
  need(all(receipt.get(k)==v for k,v in expected.items()) and receipt.get('schema')=='thesis-body-ref-cache-v1' and receipt.get('synthetic') is synthetic and receipt.get('native_update_outcome')=='stale_unavailable' and bool(receipt.get('object_alias')),'ref_receipt_unresolved')
  need(receipt.get('app')==('synthetic' if synthetic else 'wps_web'),'ref_app_unresolved')
  if not synthetic:
   operator,verifier=receipt.get('operator'),receipt.get('file_verifier')
   # These are declared stable protocol identifiers, not authenticated
   # humans. Reject whitespace/case aliases and confusable free-form names.
   valid_id=lambda v:type(v) is str and bool(re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',v))
   need(valid_id(operator) and valid_id(verifier) and operator.casefold()!=verifier.casefold() and receipt.get('independent_browser_observation') is False and receipt.get('independent_file_verification') is True,'ref_observation_scope_unresolved')
  d,rows,bound,protection=bind(raw);stale=[r for r in rows if r['cached']!=r['target_text']]
  rr=receipt.get('rows');need(stale and isinstance(rr,list) and len(rr)==len(stale) and canonical_json([{k:v for k,v in r.items() if k!='page'} for r in rr])==canonical_json(stale) and all(type(r.get('page')) is int and r['page']>0 for r in rr),'ref_exact_stale_scope_unresolved')
  proof_pdf(praw,rr,d)
  with ZipFile(BytesIO(raw)) as z:
   xml=patch(z.read(DOC),d,bound,rows)
   with NamedTemporaryFile(dir=dest.parent,suffix='.docx',delete=False) as f:tmp=Path(f.name)
   with ZipFile(tmp,'w') as y:
    y.comment=z.comment
    for i in z.infolist():y.writestr(copy(i),xml if i.filename==DOC else z.read(i.filename))
   with ZipFile(tmp) as y:
    need(y.testzip() is None and y.namelist()==z.namelist() and [n for n in z.namelist() if z.read(n)!=y.read(n)]==[DOC],'ref_unapproved_member_change')
  data=tmp.read_bytes();_,after,_,mode=bind(data)
  need(mode==protection and after==[dict(r,cached=r['target_text'],line=r['prefix']+r['target_text']+r['suffix']) if r['cached']!=r['target_text'] else r for r in rows],'ref_candidate_rebind_failed')
  need([get(p) for p in paths]==[raw,praw,araw,fraw],'ref_source_changed')
  if rp is not None:need(get(rp)==rraw and digest(rraw)==expected_receipt_sha256,'ref_receipt_changed_during_proof')
  os.link(tmp,dest);result.update(status='candidate_requires_native_review',candidate_sha256=digest(data),changed_parts=[DOC],changed_nodes=len(stale),exact_inverse_xml=True,rows=rr,protection=protection,receipt_sha256=expected_receipt_sha256,**expected)
 except Exception as e:result['findings'].append(str(e))
 finally:
  if tmp is not None:tmp.unlink(missing_ok=True)
 return result

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('--inventory-only',action='store_true');p.add_argument('--pdf');p.add_argument('--post');p.add_argument('--attempt');p.add_argument('--receipt');p.add_argument('--receipt-sha256');p.add_argument('--destination');p.add_argument('--synthetic',action='store_true');a=p.parse_args()
 if a.inventory_only:r=inventory(a.source)
 else:
  if not all((a.pdf,a.post,a.attempt,a.receipt,a.receipt_sha256,a.destination)):p.error('exact paired source, PDF, post-readback, attempt-readback, receipt SHA and new destination required')
  try:
   raw=get(a.receipt);need(digest(raw)==a.receipt_sha256,'ref_receipt_sha_mismatch')
   record=strict_json_loads(raw.decode('utf-8'))
   r=prepare(a.source,a.pdf,a.post,a.attempt,record,a.destination,synthetic=a.synthetic,receipt_path=a.receipt,expected_receipt_sha256=a.receipt_sha256)
  except (OSError,ValueError) as e:r=dict(status='hold',native_verified=False,native_live_update_pass=False,native_observer_authenticated=False,submission_ready=False,findings=[str(e)])
 print(json.dumps(r,ensure_ascii=False,indent=2));return 2 if r['status']=='hold' else 0
if __name__=='__main__':raise SystemExit(main())
