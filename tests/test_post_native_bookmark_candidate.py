"""Anonymous generated standalone bookmark proof/write regressions."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from zipfile import ZipFile
from copy import copy,deepcopy
from hashlib import sha256
from lxml import etree as E
import pytest
from post_native_bookmark_candidate import prove_bookmark_recovery

from tests.bookmark_recovery_fixture import generate_fixture
W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'; DOC='word/document.xml'
names=['StableFrontSynthetic','StableGammaSynthetic']
new=['_TocSyntheticNew1','_TocSyntheticNew3']
texts=['Synthetic front anchor 97','Synthetic second chapter 29']
h=lambda b:sha256(b).hexdigest()
def receipt(before,after):
 return {'protocol':'post_native_bookmark_binding_v2','before_sha256':h(before.read_bytes()),'after_sha256':h(after.read_bytes()),'after_reopen_sha256':None,'evidence_class':'synthetic_fixture','app':'synthetic_fixture','object_ref':'Anon-R37-synthetic-only','action':'entire_table','same_object':False,'after_saved_reopened':False,'producer_id':'synthetic-generator','browser_observer_id':None,'file_verifier_id':'independent-fixture-check','browser_observed':False,'independent_browser_observation':False,'independent_file_verification':False,'requested':[{'old_anchor':old,'new_toc_anchor':newname,'paragraph_text_sha256':h(text.encode()),'range_text_sha256':h(text.encode())} for old,newname,text in zip(names,new,texts)]}
@pytest.fixture
def inputs(tmp_path):
 return generate_fixture(tmp_path)
def mutate(path,fn):
 newpath=path.with_name(path.stem+'-edited.docx')
 with ZipFile(path) as a,ZipFile(newpath,'w') as b:
  for i in a.infolist():
   raw=a.read(i.filename)
   if i.filename==DOC:
    root=E.fromstring(raw);fn(root);raw=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
   b.writestr(copy(i),raw)
 return newpath
def title_p(root,value):
 return next(p for p in root.find(W+'body').findall(W+'p') if ''.join(p.itertext())==value)
def test_proof_names_exact_and_new_toc_bookmarks_intact(inputs):
 a,b=inputs;r=receipt(a,b)
 result=prove_bookmark_recovery(a,b,r,synthetic=True)
 assert result['status']=='proof_only'
 assert result['reference_count']==5
 assert [x['old_anchor'] for x in result['mappings']]==names
 assert [x['new_toc_anchor'] for x in result['mappings']]==new
 assert all(x['paragraph_text_sha256']==x['range_text_sha256'] for x in result['mappings'])
 assert result['native_verified'] is False and result['submission_ready'] is False
def test_stale_or_ambiguous_receipt_holds(inputs):
 a,b=inputs
 for key,val in [('after_sha256','0'*64),('object_ref',''),('file_verifier_id','synthetic-generator'),('same_object',True),('browser_observed',True),('evidence_class','native_refresh')]:
  r=receipt(a,b);r[key]=val
  with pytest.raises(ValueError):prove_bookmark_recovery(a,b,r,synthetic=True)
def test_missing_extra_or_changed_receipt_target_holds(inputs):
 a,b=inputs
 for fn in [lambda m:m.pop(),lambda m:m.append(deepcopy(m[0])),lambda m:m[0].__setitem__('range_text_sha256','0'*64),lambda m:m[0].__setitem__('new_toc_anchor',new[1]),lambda m:m.append({'old_anchor':'LegacyAlphaSynthetic','new_toc_anchor':'_TocSyntheticNew2','paragraph_text_sha256':h(b'Synthetic first chapter 53'),'range_text_sha256':h(b'Synthetic first chapter 53')})]:
  r=receipt(a,b);fn(r['requested'])
  with pytest.raises(ValueError):prove_bookmark_recovery(a,b,r,synthetic=True)
@pytest.mark.parametrize('which',['changed_title','duplicate_title','changed_context','partial_range','cross_range','other_section','manual_field_changed','wrong_new_toc_target'])
def test_post_refresh_body_or_field_drift_holds(inputs,which):
 a,b=inputs
 def f(r):
  body=r.find(W+'body');p=title_p(r,texts[1])
  if which=='changed_title':next(p.iter(W+'t')).text+='!'
  elif which=='duplicate_title':
   q=E.Element(W+'p');run=E.SubElement(q,W+'r');E.SubElement(run,W+'t').text=texts[1];body.insert(body.index(p)+1,q)
  elif which=='changed_context':next(title_p(r,'Synthetic context gamma 61').iter(W+'t')).text+='!'
  elif which=='partial_range':
   run=p.find(W+'r');old=p.find(W+'bookmarkStart');p.remove(old);p.insert(p.index(run)+1,old)
  elif which=='cross_range':
   end=p.find(W+'bookmarkEnd');p.remove(end);title_p(r,'Synthetic context gamma 61').append(end)
  elif which=='other_section':body.remove(p);front=title_p(r,texts[0]);body.insert(body.index(front)+1,p)
  elif which=='manual_field_changed':
   n=next(t for t in body.iter(W+'instrText') if 'PAGEREF StableGammaSynthetic ' in (t.text or ''));n.text=n.text.replace('StableGammaSynthetic','StableFrontSynthetic')
  elif which=='wrong_new_toc_target':
   q=title_p(r,texts[0]);x=p.find(W+'bookmarkStart');y=q.find(W+'bookmarkStart');x.set(W+'name',new[0]);y.set(W+'name',new[1])
 b=mutate(b,f);rr=receipt(a,b)
 with pytest.raises(ValueError):prove_bookmark_recovery(a,b,rr,synthetic=True)

def test_excluded_toc_extra_text_not_silently_ignored(inputs):
 a,b=inputs
 def change(r):
  p=next(p for p in r.find(W+'body').findall(W+'p') if any(' TOC ' in (x.text or '') for x in p.iter(W+'instrText')))
  begin=p.find(W+'r');t=E.Element(W+'t');t.text='Unexpected source outside outer field';begin.insert(0,t)
 b=mutate(b,change)
 with pytest.raises(ValueError):prove_bookmark_recovery(a,b,receipt(a,b),synthetic=True)

def test_recovery_candidate_exact_inverse_and_all_refs_rebound(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 from native_toc_cache_diagnostic import standalone_targets
 from saved_docx_guard import inspect_structure
 a,b=inputs
 out=b.parent/'candidate.docx';orig=a.read_bytes();post=b.read_bytes()
 result=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert result['status']=='candidate_requires_native_review'
 assert result['native_refresh_pass'] is False and result['native_verified'] is False and result['submission_ready'] is False
 assert result['reference_count']==5 and result['exact_inverse_xml'] is True
 assert out.is_file() and a.read_bytes()==orig and b.read_bytes()==post
 with ZipFile(b) as x,ZipFile(out) as y:
  assert x.namelist()==y.namelist() and y.testzip() is None
  assert [n for n in x.namelist() if x.read(n)!=y.read(n)]==[DOC]
  old=x.read(DOC);newxml=y.read(DOC)
  z=E.fromstring(newxml);marks={x.get(W+'name'):x for x in z.iter(W+'bookmarkStart')}
  assert 'LegacyAlphaSynthetic' not in marks
  assert all(n in marks for n in names+new)
  for n in names:
   m=marks[n];ident=m.get(W+'id');p=m.getparent();assert p.find(W+'r') is not None
   end=[x for x in p.findall(W+'bookmarkEnd') if x.get(W+'id')==ident][0]
   # Independent exact removal of the candidate generator's literal nodes.
   for node in (m,end):
    literal=E.tostring(node,encoding='UTF-8',with_tail=False)
    # XML namespace declarations are attached by standalone serialization;
    # use exact unique qualified marker lexical representation in raw bytes.
    if node.tag==W+'bookmarkStart':raw=f'<w:bookmarkStart w:id="{ident}" w:name="{n}"/>'.encode()
    else:raw=f'<w:bookmarkEnd w:id="{ident}"/>'.encode()
    assert newxml.count(raw)==1;newxml=newxml.replace(raw,b'',1)
  assert newxml==old
  inspect_structure(y,for_write=True)
 obs=standalone_targets(out,h(out.read_bytes()));assert obs['target_status_counts']=={'bound':5}

def test_recovery_collision_and_inplace_rejected(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs;orig=b.read_bytes();r=receipt(a,b)
 for path in (a,b):
  out=prepare_bookmark_candidate(a,b,r,path,synthetic=True)
  assert out['status']=='hold'
 assert b.read_bytes()==orig
 target=b.parent/'collision.docx';target.write_bytes(b'keep me')
 assert prepare_bookmark_candidate(a,b,r,target,synthetic=True)['status']=='hold'
 assert target.read_bytes()==b'keep me'

def modify_part(path,member,modify):
 newp=path.with_name(path.stem+'-part-edited.docx')
 with ZipFile(path) as a,ZipFile(newp,'w') as b:
  for i in a.infolist():
   raw=a.read(i.filename)
   if i.filename==member:
    root=E.fromstring(raw);modify(root);raw=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
   b.writestr(copy(i),raw)
 return newp
@pytest.mark.parametrize('kind',['inactive','active','ambiguous'])
def test_recovery_preserves_exact_explicit_inactive_metadata_only(inputs,kind):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 from saved_docx_guard import inspect_structure
 a,b=inputs
 def marker(root):
  x=E.SubElement(root,W+'documentProtection');x.set(W+'enforcement','0' if kind!='active' else '1')
  if kind=='ambiguous':x.set(W+'edit','readOnly')
 b=modify_part(b,'word/settings.xml',marker);out=b.parent/'candidate-inactive.docx';before=b.read_bytes()
 result=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert b.read_bytes()==before
 if kind=='inactive':
  assert result['status']=='candidate_requires_native_review' and result['explicit_inactive_metadata_preserved'] is True
  with ZipFile(b) as x,ZipFile(out) as y:
   assert x.read('word/settings.xml')==y.read('word/settings.xml')
   assert [n for n in x.namelist() if x.read(n)!=y.read(n)]==[DOC]
   with pytest.raises(ValueError):inspect_structure(y,for_write=True)
 else:
  assert result['status']=='hold' and not out.exists()

def test_unsupported_split_reference_in_other_story_holds(inputs):
 a,b=inputs
 def ref(root):
  p=root.find(W+'p')
  for kind,v in [('fldChar','begin'),('instrText',' REF StableGamma'),('instrText','Synthetic '),('fldChar','separate'),('t','synthetic result'),('fldChar','end')]:
   n=E.SubElement(E.SubElement(p,W+'r'),W+kind)
   if kind=='fldChar':n.set(W+'fldCharType',v)
   else:n.text=v
 b=modify_part(b,'word/footer1.xml',ref)
 with pytest.raises(ValueError):prove_bookmark_recovery(a,b,receipt(a,b),synthetic=True)

def test_old_target_partial_run_not_manufactured(inputs):
 a,b=inputs
 def old_range(root):
  p=title_p(root,texts[1]);r=p.find(W+'r');m=p.find(W+'bookmarkStart');p.remove(m);p.insert(p.index(r)+1,m)
 a=mutate(a,old_range)
 with pytest.raises(ValueError):prove_bookmark_recovery(a,b,receipt(a,b),synthetic=True)

def test_declared_native_receipt_requires_separate_reopen_and_honest_roles(inputs):
 from post_native_bookmark_candidate import validate_receipt,reopen_copy_bytes
 a,b=inputs;rr=receipt(a,b)
 # Artificial declaration to test schema only; not native evidence nor
 # used to generate a real native candidate.
 rr.update(evidence_class='native_refresh',app='wps_web',same_object=True,after_saved_reopened=True,
           browser_observed=True,browser_observer_id=rr['producer_id'],independent_file_verification=True,
           independent_browser_observation=False,after_reopen_sha256=h(b.read_bytes()))
 with pytest.raises(ValueError):prove_bookmark_recovery(a,b,rr)
 with pytest.raises(ValueError):reopen_copy_bytes(a,b,b,False)
 reopened=b.parent/'reopen.docx';reopened.write_bytes(b.read_bytes())
 assert reopen_copy_bytes(a,b,reopened,False)==b.read_bytes()
 assert len(validate_receipt(rr,h(a.read_bytes()),h(b.read_bytes()),False,h(reopened.read_bytes())))==2
 rr['independent_browser_observation']=True
 with pytest.raises(ValueError):validate_receipt(rr,h(a.read_bytes()),h(b.read_bytes()),False,h(reopened.read_bytes()))
 rr['independent_browser_observation']=False
 rr['file_verifier_id']=rr['producer_id']
 with pytest.raises(ValueError):validate_receipt(rr,h(a.read_bytes()),h(b.read_bytes()),False,h(reopened.read_bytes()))
 reopened.write_bytes(a.read_bytes())
 with pytest.raises(ValueError):reopen_copy_bytes(a,b,reopened,False)

def test_formal_cli_synthetic_exact_sha_and_no_native_pass(inputs):
 import json,subprocess
 a,b=inputs;r=receipt(a,b);p=b.parent/'receipt.json';p.write_text(json.dumps(r))
 out=b.parent/'cli-candidate.docx';entry=Path(__file__).resolve().parents[1]/'scripts'/'post_native_bookmark_candidate.py'
 def command(dest,obs_sha,source_sha=None):
  return subprocess.run([sys.executable,'-B',str(entry),str(a),str(b),str(p),str(dest),
      '--before-sha256',source_sha or h(a.read_bytes()),'--after-sha256',h(b.read_bytes()),
      '--receipt-sha256',obs_sha,'--synthetic-fixture'],capture_output=True,text=True,check=False)
 first=command(out,h(p.read_bytes()))
 assert first.returncode==0,first.stdout+first.stderr
 result=json.loads(first.stdout);assert result['status']=='candidate_requires_native_review' and result['evidence_class']=='synthetic_fixture'
 assert result['native_verified'] is False and result['native_refresh_pass'] is False and result['submission_ready'] is False and result['native_observer_authenticated'] is False
 assert out.is_file()
 stale=b.parent/'stale.docx';v=command(stale,'0'*64);assert v.returncode==2 and not stale.exists()
 assert json.loads(v.stdout)['status']=='hold'
 bad=b.parent/'bad.docx';v=command(bad,h(p.read_bytes()),'0'*64);assert v.returncode==2 and not bad.exists()
 original=p.read_text();p.write_text(original[:-1]+',"action":"entire_table"}')
 duplicate=b.parent/'duplicate.docx';v=command(duplicate,h(p.read_bytes()));assert v.returncode==2 and not duplicate.exists()

# Independent reviewer reproductions: no real input, every case must HOLD.
def test_review_redirected_actual_active_settings_not_canonical_decoy(inputs):
 from docx import Document
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs;newpath=b.parent/'redirected-settings.docx'
 ctns='{http://schemas.openxmlformats.org/package/2006/content-types}'
 settings='word/settings.xml';alt='word/settings-alt.bin'
 with ZipFile(b) as src,ZipFile(newpath,'w') as dst:
  active=E.fromstring(src.read(settings));m=E.SubElement(active,W+'documentProtection');m.set(W+'enforcement','1')
  for i in src.infolist():
   raw=src.read(i.filename)
   if i.filename==settings:
    root=E.fromstring(raw);E.SubElement(root,W+'documentProtection').set(W+'enforcement','0');raw=E.tostring(root)
   if i.filename=='[Content_Types].xml':
    root=E.fromstring(raw);item=next(c for c in root if c.get('PartName')=='/'+settings)
    E.SubElement(root,ctns+'Override',PartName='/'+alt,ContentType=item.get('ContentType'));raw=E.tostring(root)
   if i.filename=='word/_rels/document.xml.rels':
    root=E.fromstring(raw);item=next(c for c in root if c.get('Type','').endswith('/settings'));item.set('Target','settings-alt.bin');raw=E.tostring(root)
   dst.writestr(copy(i),raw)
  dst.writestr(alt,E.tostring(active))
 assert Document(newpath).settings.element.find(W+'documentProtection').get(W+'enforcement')=='1'
 out=b.parent/'redirected-unsafe-output.docx';r=prepare_bookmark_candidate(a,newpath,receipt(a,newpath),out,synthetic=True)
 assert r['status']=='hold' and not out.exists(),r

def test_review_section_form_protection_with_inactive_global_holds(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs
 def mark(r):E.SubElement(r,W+'documentProtection').set(W+'enforcement','0')
 b=modify_part(b,'word/settings.xml',mark)
 def form(r):E.SubElement(r.find(W+'body').find(W+'sectPr'),W+'formProt').set(W+'val','1')
 b=mutate(b,form)
 out=b.parent/'protected-form-output.docx';r=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert r['status']=='hold' and not out.exists(),r

def test_review_case_alias_reference_in_other_story_holds(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs
 def ref(root):
  p=root.find(W+'p')
  for kind,v in [('fldChar','begin'),('instrText',' REF stablegammasynthetic '),('fldChar','separate'),('t','case alias'),('fldChar','end')]:
   n=E.SubElement(E.SubElement(p,W+'r'),W+kind)
   if kind=='fldChar':n.set(W+'fldCharType',v)
   else:n.text=v
 a=modify_part(a,'word/footer1.xml',ref);b=modify_part(b,'word/footer1.xml',ref)
 out=b.parent/'case-alias-output.docx';r=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert r['status']=='hold' and not out.exists(),r

def test_review_hidden_toc_participating_title_holds(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs
 def hide(root):
  p=next(p for p in root.find(W+'body').findall(W+'p') if any(' TOC ' in (x.text or '') for x in p.iter(W+'instrText')))
  n=next(x for x in p.iter(W+'t') if x.text==texts[0]);r=n.getparent();pr=E.Element(W+'rPr');E.SubElement(pr,W+'vanish');r.insert(0,pr)
 b=mutate(b,hide)
 out=b.parent/'hidden-toc-output.docx';r=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert r['status']=='hold' and not out.exists(),r

def test_review_canonical_relation_explicit_internal_is_legal(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs
 def add_internal(root):
  rel=next(x for x in root if x.get('Type','').endswith('/settings'));rel.set('TargetMode','Internal')
 b=modify_part(b,'word/_rels/document.xml.rels',add_internal)
 out=b.parent/'explicit-internal.docx';r=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert r['status']=='candidate_requires_native_review' and out.exists(),r

def test_review_noncanonical_w_prefix_returns_explicit_hold(inputs):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs;changed=b.parent/'alternate-prefix.docx'
 with ZipFile(b) as x,ZipFile(changed,'w') as y:
  for info in x.infolist():
   raw=x.read(info.filename)
   if info.filename==DOC:
    raw=raw.replace(b'xmlns:w=',b'xmlns:z=').replace(b'w:',b'z:')
    assert E.fromstring(raw).tag==W+'document'
   y.writestr(copy(info),raw)
 out=b.parent/'nonw-output.docx'
 result=prepare_bookmark_candidate(a,changed,receipt(a,changed),out,synthetic=True)
 assert result['status']=='hold' and not out.exists() and result['findings'],result

@pytest.mark.parametrize('mutation',['duplicate_settings','external_mode','unknown_mode','noncanonical_target','custom_xml_protection','hidden_control'])
def test_additional_review_security_mutations_hold(inputs,mutation):
 from post_native_bookmark_candidate import prepare_bookmark_candidate
 a,b=inputs
 if mutation in ('duplicate_settings','external_mode','unknown_mode','noncanonical_target'):
  def change(root):
   x=next(x for x in root if x.get('Type','').endswith('/settings'))
   if mutation=='duplicate_settings':
    y=deepcopy(x);y.set('Id','rIdSyntheticSecondSettings');root.append(y)
   elif mutation=='noncanonical_target':x.set('Target','./settings.xml')
   else:x.set('TargetMode','External' if mutation=='external_mode' else 'Unknown')
  b=modify_part(b,'word/_rels/document.xml.rels',change)
 elif mutation=='custom_xml_protection':
  def change(root):E.SubElement(root,W+'documentProtection').set(W+'enforcement','1')
  b=modify_part(b,'customXml/item1.xml',change)
 else:
  def change(root):
   t=next(n for n in root.iter(W+'t') if n.text=='Gamma title manual')
   r=t.getparent();pr=E.Element(W+'rPr');E.SubElement(pr,W+'vanish');r.insert(0,pr)
  b=mutate(b,change)
 out=b.parent/('additional-'+mutation+'.docx')
 r=prepare_bookmark_candidate(a,b,receipt(a,b),out,synthetic=True)
 assert r['status']=='hold' and not out.exists(),r
