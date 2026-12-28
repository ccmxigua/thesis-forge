"""Anonymous source-first shared-target prevention regressions."""
import sys, json, subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from copy import copy
from hashlib import sha256
from zipfile import ZipFile
from lxml import etree as E
import pytest
from tests.bookmark_recovery_fixture import generate_fixture
from pre_native_toc_anchor_separation import inventory_shared_targets,prepare_separated_candidate
from native_toc_cache_diagnostic import standalone_targets

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}';DOC='word/document.xml'
h=lambda b:sha256(b).hexdigest()
old=['StableFrontSynthetic','StableGammaSynthetic']
@pytest.fixture
def source(tmp_path):return generate_fixture(tmp_path)[0]
def change_part(p,name,change):
 q=p.with_name(p.stem+'-altered.docx')
 with ZipFile(p) as x,ZipFile(q,'w') as y:
  for info in x.infolist():
   raw=x.read(info.filename)
   if info.filename==name:
    r=E.fromstring(raw);change(r);raw=E.tostring(r,encoding='UTF-8',xml_declaration=True,standalone=True)
   y.writestr(copy(info),raw)
 return q

def test_readonly_inventory_exact_shared_names_and_counts(source):
 b=source.read_bytes();r=inventory_shared_targets(source,h(b))
 assert r['status']=='shared_targets_found' and r['native_verified'] is False
 assert [x['old_anchor'] for x in r['shared_targets']]==old
 assert [x['standalone_reference_count'] for x in r['shared_targets']]==[1,4]
 assert source.read_bytes()==b

def test_candidate_exact_toc_only_patch_and_inverse(source):
 raw=source.read_bytes();p=source.parent/'candidate.docx'
 result=prepare_separated_candidate(source,p,h(raw))
 assert result['status']=='candidate_requires_native_review',result
 assert result['native_verified'] is False and result['native_refresh_pass'] is False and result['submission_ready'] is False
 assert result['standalone_count']==5 and result['toc_instruction_nodes_changed']==4 and result['exact_inverse_xml'] is True
 assert source.read_bytes()==raw
 with ZipFile(source) as a,ZipFile(p) as b:
  assert a.namelist()==b.namelist() and b.testzip() is None
  assert [k for k in a.namelist() if a.read(k)!=b.read(k)]==[DOC]
  x,y=E.fromstring(a.read(DOC)),E.fromstring(b.read(DOC));raw_y=b.read(DOC)
  assert [n.text for n in x.iter(W+'t')]==[n.text for n in y.iter(W+'t')]
  xi=[n.text for n in x.iter(W+'instrText')];yi=[n.text for n in y.iter(W+'instrText')]
  assert xi[:5]==yi[:5] and len(xi)==len(yi)
  diff=[(o,n) for o,n in zip(xi,yi) if o!=n];assert len(diff)==4
  for o,n in diff:assert raw_y.count(n.encode())==1;raw_y=raw_y.replace(n.encode(),o.encode(),1)
  original_marks={n.get(W+'name'):n.get(W+'id') for n in x.iter(W+'bookmarkStart')};new_marks={n.get(W+'name'):n.get(W+'id') for n in y.iter(W+'bookmarkStart')}
  assert all(new_marks[k]==v for k,v in original_marks.items())
  new_names=set(new_marks)-set(original_marks);assert len(new_names)==2
  for name in new_names:
   ident=new_marks[name]
   for lit in (f'<w:bookmarkStart w:id="{ident}" w:name="{name}"/>',f'<w:bookmarkEnd w:id="{ident}"/>'):
    v=lit.encode();assert raw_y.count(v)==1;raw_y=raw_y.replace(v,b'',1)
  assert raw_y==a.read(DOC)
 obs=standalone_targets(p,h(p.read_bytes()));assert obs['target_status_counts']=={'bound':5}
 noout=source.parent/'nochange.docx';again=prepare_separated_candidate(p,noout,h(p.read_bytes()))
 assert again['status']=='not_applicable_no_shared_targets' and not noout.exists()

def test_deterministic_output_and_collision(source):
 raw=source.read_bytes();a=source.parent/'first.docx';b=source.parent/'repeat.docx'
 assert prepare_separated_candidate(source,a,h(raw))['status']=='candidate_requires_native_review'
 assert prepare_separated_candidate(source,b,h(raw))['status']=='candidate_requires_native_review'
 assert a.read_bytes()==b.read_bytes()
 for dest in (source,a):
  before=dest.read_bytes();assert prepare_separated_candidate(source,dest,h(raw))['status']=='hold';assert dest.read_bytes()==before
 assert prepare_separated_candidate(source,source.parent/'wrong-sha.docx','0'*64)['status']=='hold'

@pytest.mark.parametrize('case',['partial_target','hidden_toc','hidden_control','duplicate_title','case_alias','unsupported_ref','other_story_ref','missing_target'])
def test_unsafe_shared_target_never_creates_candidate(source,case):
 def modify(root):
  body=root.find(W+'body')
  p=next(q for q in body.findall(W+'p') if ''.join(q.itertext())=='Synthetic second chapter 29')
  if case=='partial_target':
   mark=p.find(W+'bookmarkStart');run=p.find(W+'r');p.remove(mark);p.insert(p.index(run)+1,mark)
  elif case=='hidden_toc':
   q=next(q for q in body.findall(W+'p') if any(' TOC ' in (n.text or '') for n in q.iter(W+'instrText')))
   r=next(n for n in q.iter(W+'t') if n.text=='Synthetic front anchor 97').getparent();pr=E.Element(W+'rPr');E.SubElement(pr,W+'vanish');r.insert(0,pr)
  elif case=='hidden_control':
   r=next(n for n in body.iter(W+'t') if n.text=='Gamma title manual').getparent();pr=E.Element(W+'rPr');E.SubElement(pr,W+'vanish');r.insert(0,pr)
  elif case=='duplicate_title':
   q=E.Element(W+'p');E.SubElement(E.SubElement(q,W+'r'),W+'t').text='Synthetic second chapter 29';body.insert(body.index(p)+1,q)
  elif case in ('case_alias','unsupported_ref','missing_target'):
   n=next(n for n in body.iter(W+'instrText') if 'HYPERLINK' in n.text and 'StableGammaSynthetic' in n.text)
   if case=='case_alias':n.text=n.text.replace('StableGammaSynthetic','stablegammasynthetic')
   elif case=='unsupported_ref':n.text=' REF StableGammaSynthetic \\p '
   else:n.text=n.text.replace('StableGammaSynthetic','AbsentSynthetic')
 if case=='other_story_ref':
  def story(r):
   p=r.find(W+'p')
   for kind,v in [('fldChar','begin'),('instrText',' REF StableGammaSynthetic '),('fldChar','separate'),('t','synthetic'),('fldChar','end')]:
    n=E.SubElement(E.SubElement(p,W+'r'),W+kind)
    if kind=='fldChar':n.set(W+'fldCharType',v)
    else:n.text=v
  source=change_part(source,'word/footer1.xml',story)
 else:source=change_part(source,DOC,modify)
 out=source.parent/'unsafe.docx';r=prepare_separated_candidate(source,out,h(source.read_bytes()))
 assert r['status']=='hold' and not out.exists(),r

@pytest.mark.parametrize('enforced',['0','1'])
def test_precise_inactive_preserved_active_hold(source,enforced):
 def protect(r):E.SubElement(r,W+'documentProtection').set(W+'enforcement',enforced)
 source=change_part(source,'word/settings.xml',protect)
 p=source.parent/'candidate.docx';result=prepare_separated_candidate(source,p,h(source.read_bytes()))
 if enforced=='0':
  assert result['status']=='candidate_requires_native_review'
  with ZipFile(source) as a,ZipFile(p) as b:assert a.read('word/settings.xml')==b.read('word/settings.xml')
 else:assert result['status']=='hold' and not p.exists()

def test_formal_cli_readonly_and_candidate(source):
 entry=Path(__file__).resolve().parents[1]/'scripts'/'pre_native_toc_anchor_separation.py'
 cmd=[sys.executable,'-B',str(entry),str(source),'--source-sha256',h(source.read_bytes())]
 r=subprocess.run(cmd+['--inventory-only'],capture_output=True,text=True)
 assert r.returncode==0 and json.loads(r.stdout)['status']=='shared_targets_found'
 dest=source.parent/'cli-candidate.docx';r=subprocess.run(cmd+['--destination',str(dest)],capture_output=True,text=True)
 assert r.returncode==0 and dest.exists() and json.loads(r.stdout)['status']=='candidate_requires_native_review'

def test_complete_inventory_does_not_claim_no_shared_on_ref_only(source):
 def convert(root):
  for n in root.find(W+'body').iter(W+'instrText'):
   if ' TOC ' in (n.text or ''):break
   if 'StableGammaSynthetic' in (n.text or ''):n.text=' REF StableGammaSynthetic '
 source=change_part(source,DOC,convert)
 r=inventory_shared_targets(source,h(source.read_bytes()))
 assert r['status']=='shared_targets_found',r
 assert any(x['old_anchor']=='StableGammaSynthetic' and x['standalone_reference_count']==4 for x in r['shared_targets'])
 assert prepare_separated_candidate(source,source.parent/'ref-only-separated.docx',h(source.read_bytes()))['status']=='candidate_requires_native_review'

def test_new_deterministic_name_collision_in_source_text_holds(source):
 r=inventory_shared_targets(source,h(source.read_bytes()))
 assert r['status']=='shared_targets_found';newname=r['shared_targets'][0]['new_toc_anchor']
 def add(root):
  body=root.find(W+'body');q=E.Element(W+'p');E.SubElement(E.SubElement(q,W+'r'),W+'t').text=newname;body.insert(len(body)-1,q)
 source=change_part(source,DOC,add)
 result=prepare_separated_candidate(source,source.parent/'collision-new-anchor.docx',h(source.read_bytes()))
 assert result['status']=='hold' and 'preventive_new_anchor_collision' in result['findings']

def test_operand_replacement_preserves_lexical_spacing_and_quotes():
 from pre_native_toc_anchor_separation import replace_operand
 for op,original,expected in [
  ('HYPERLINK','  HYPERLINK   \\l  "StableExample"  ','  HYPERLINK   \\l  "_TocSep_Example"  '),
  ('PAGEREF',' PAGEREF  StableExample   \\h  ',' PAGEREF  _TocSep_Example   \\h  ')]:
  assert replace_operand(original,op,'StableExample','_TocSep_Example')==expected
  with pytest.raises(ValueError):replace_operand(original,op,'Another','_TocSep_Example')

def test_nonw_prefix_is_safe_hold_at_candidate_write(source):
 p=source.parent/'source-prefix.docx'
 with ZipFile(source) as a,ZipFile(p,'w') as b:
  for info in a.infolist():
   raw=a.read(info.filename)
   if info.filename==DOC:raw=raw.replace(b'xmlns:w=',b'xmlns:z=').replace(b'w:',b'z:');assert E.fromstring(raw).tag==W+'document'
   b.writestr(copy(info),raw)
 out=source.parent/'nonw-dest.docx';r=prepare_separated_candidate(p,out,h(p.read_bytes()))
 assert r['status']=='hold' and not out.exists()

def add_complex_ref(p,instruction):
 for kind,v in [('fldChar','begin'),('instrText',instruction),('fldChar','separate'),('t','independent reference'),('fldChar','end')]:
  x=E.SubElement(E.SubElement(p,W+'r'),W+kind)
  if kind=='fldChar':x.set(W+'fldCharType',v)
  else:x.text=v

@pytest.mark.parametrize('case',['toc_cache_bookmark','cross_toc_range','reserved_old_shared_name','unbound_nonshared_ref'])
def test_review_unsupported_consumers_beyond_row_targets_hold(source,case):
 def mutate(root):
  body=root.find(W+'body');ps=body.findall(W+'p')
  toc=next(p for p in ps if any(' TOC ' in (n.text or '') for n in p.iter(W+'instrText')))
  last=next(p for p in ps if any(n.text=='Synthetic second chapter 29' for n in p.iter(W+'t')) and p is not toc and any('PAGEREF' in (n.text or '') for n in p.iter(W+'instrText')))
  before=ps[1]
  if case in ('toc_cache_bookmark','cross_toc_range'):
   q=E.Element(W+'bookmarkStart',{W+'name':'_GoBack',W+'id':'7'});z=E.Element(W+'bookmarkEnd',{W+'id':'7'})
   if case=='toc_cache_bookmark':
    toc.insert(1 if toc.find(W+'pPr') is not None else 0,q);last.append(z)
   else:
    before.insert(1 if before.find(W+'pPr') is not None else 0,q)
    ps[ps.index(last)+1].append(z)
   add_complex_ref(before,' REF _GoBack ')
  elif case=='reserved_old_shared_name':
   for n in root.iter(W+'bookmarkStart'):
    if n.get(W+'name')=='StableGammaSynthetic':n.set(W+'name','_TocStableGammaSynthetic')
   for n in root.iter(W+'instrText'):
    if 'StableGammaSynthetic' in (n.text or ''):n.text=n.text.replace('StableGammaSynthetic','_TocStableGammaSynthetic')
  else:add_complex_ref(before,' REF MissingUnrelatedSynthetic ')
 source=change_part(source,DOC,mutate);out=source.parent/'review-unsafe-extra.docx'
 r=prepare_separated_candidate(source,out,h(source.read_bytes()))
 assert r['status']=='hold' and not out.exists(),r

def test_explicit_duplicate_headings_in_distinct_sections_preserve_ref_and_pageref_ranges(source):
 def mutate(root):
  body=root.find(W+'body')
  for n in body.iter(W+'t'):
   if n.text in ('Synthetic first chapter 53','Synthetic second chapter 29'):n.text='Repeated Chapter Heading'
  # Insert independent text and page references before the actual TOC.
  q=body.findall(W+'p')[1]
  add_complex_ref(q,' REF LegacyAlphaSynthetic ')
  add_complex_ref(q,' PAGEREF LegacyAlphaSynthetic ')
  add_complex_ref(q,' REF StableGammaSynthetic ')
 source=change_part(source,DOC,mutate)
 r=inventory_shared_targets(source,h(source.read_bytes()))
 assert r['status']=='shared_targets_found',r
 targets={x['old_anchor']:x for x in r['shared_targets']}
 assert targets['LegacyAlphaSynthetic']['paragraph_text_sha256']==targets['StableGammaSynthetic']['paragraph_text_sha256']
 assert targets['LegacyAlphaSynthetic']['target_section']!=targets['StableGammaSynthetic']['target_section']
 assert targets['LegacyAlphaSynthetic']['target_paragraph_xpath']!=targets['StableGammaSynthetic']['target_paragraph_xpath']
 assert targets['LegacyAlphaSynthetic']['new_toc_anchor']!=targets['StableGammaSynthetic']['new_toc_anchor']
 out=source.parent/'duplicate-headings-separated.docx';result=prepare_separated_candidate(source,out,h(source.read_bytes()))
 assert result['status']=='candidate_requires_native_review',result
 with ZipFile(source) as a,ZipFile(out) as b:
  x,y=E.fromstring(a.read(DOC)),E.fromstring(b.read(DOC))
  n=7  # old controls plus added three independent fields in original order; use explicit outer TOC position
  def standalone(r):
   codes=[n.text for n in r.iter(W+'instrText')];outer=next(i for i,v in enumerate(codes) if ' TOC ' in v);return codes[:outer]
  assert standalone(x)==standalone(y)
  def range_text(root,name):
   m=next(n for n in root.iter(W+'bookmarkStart') if n.get(W+'name')==name)
   p=m.getparent();e=next(n for n in p.findall(W+'bookmarkEnd') if n.get(W+'id')==m.get(W+'id'))
   return ''.join(''.join(q.itertext()) for q in list(p)[p.index(m)+1:p.index(e)])
  for name in ('LegacyAlphaSynthetic','StableGammaSynthetic'):
   assert range_text(x,name)==range_text(y,name)=='Repeated Chapter Heading'
  assert [n.text for n in x.iter(W+'t')]==[n.text for n in y.iter(W+'t')]
 noout=source.parent/'duplicate-second-round.docx'
 assert prepare_separated_candidate(out,noout,h(out.read_bytes()))['status']=='not_applicable_no_shared_targets'
 assert not noout.exists()

def test_structural_duplicate_mode_does_not_weaken_r37_cross_version_default(source):
 from post_native_bookmark_candidate import load_side
 def mutate(root):
  for n in root.find(W+'body').iter(W+'t'):
   if n.text in ('Synthetic first chapter 53','Synthetic second chapter 29'):n.text='Repeated Chapter Heading'
 source=change_part(source,DOC,mutate)
 with pytest.raises(ValueError):load_side(source,h(source.read_bytes()),[])
 assert inventory_shared_targets(source,h(source.read_bytes()))['status']=='shared_targets_found'

def test_same_section_duplicate_heading_still_hold(source):
 def mutate(root):
  body=root.find(W+'body')
  for n in body.iter(W+'t'):
   if n.text in ('Synthetic first chapter 53','Synthetic second chapter 29'):n.text='Repeated Chapter Heading'
  ps=body.findall(W+'p')
  heads=[p for p in ps if ''.join(p.itertext())=='Repeated Chapter Heading']
  assert len(heads)==2
  for p in list(ps[ps.index(heads[0])+1:ps.index(heads[1])]):
   sp=p.find(W+'pPr/'+W+'sectPr')
   if sp is not None:sp.getparent().remove(sp)
 source=change_part(source,DOC,mutate)
 assert inventory_shared_targets(source,h(source.read_bytes()))['status']=='hold'

def test_independent_ref_point_range_cannot_be_assumed_complete(source):
 def mutate(root):
  body=root.find(W+'body');p=body.findall(W+'p')[1]
  # One separate point bookmark, outside all TOC destinations.
  point=E.Element(W+'bookmarkStart',{W+'name':'StablePointOnly',W+'id':'9'})
  stop=E.Element(W+'bookmarkEnd',{W+'id':'9'})
  p.insert(0,point);p.insert(1,stop);add_complex_ref(p,' REF StablePointOnly ')
 source=change_part(source,DOC,mutate)
 out=source.parent/'point-risk.docx';r=prepare_separated_candidate(source,out,h(source.read_bytes()))
 assert r['status']=='hold' and not out.exists()
