"""Exact body REF cache-only, never native acceptance."""
from pathlib import Path
import sys,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from hashlib import sha256
from shutil import copyfile
from zipfile import ZipFile
from lxml import etree as E
from docx import Document
import fitz,pytest
from tests.bookmark_recovery_fixture import field,heading,plain,W
from post_native_body_ref_cache_candidate import inventory,prepare
h=lambda p:sha256(p.read_bytes()).hexdigest()

@pytest.fixture
def fixture(tmp_path):
 d=Document()
 p=d.add_paragraph('Ref control: ')._p;field(p,' REF StableGamma ','OLD-CACHE')
 heading(d,'New & revised heading','StableGamma',1)
 source=tmp_path/'source.docx';d.save(source)
 post=tmp_path/'after.docx';attempt=tmp_path/'f9.docx';copyfile(source,post);copyfile(source,attempt)
 pdf=tmp_path/'native.pdf';f=fitz.open();p=f.new_page(width=612,height=792);p.insert_text((90,100),'Ref control: OLD-CACHE');f.save(pdf);f.close()
 return source,pdf,post,attempt

def receipt(fixture):
 s,p,a,f=fixture
 return dict(schema='thesis-body-ref-cache-v1',synthetic=True,app='synthetic',object_alias='synthetic-fixture',
 source_sha256=h(s),pdf_sha256=h(p),post_sha256=h(a),attempt_sha256=h(f),
 native_update_outcome='stale_unavailable',rows=[dict(x,page=1) for x in inventory(s)['rows']])

def test_exact_cache_inverse(fixture,tmp_path):
 s,p,a,f=fixture;r=receipt(fixture);out=tmp_path/'candidate.docx'
 result=prepare(s,p,a,f,r,out,synthetic=True)
 assert result['status']=='candidate_requires_native_review',result
 assert result['native_verified'] is False and result['native_live_update_pass'] is False
 with ZipFile(s) as x,ZipFile(out) as y:
  assert [k for k in x.namelist() if x.read(k)!=y.read(k)]==['word/document.xml']
  assert y.read('word/document.xml').replace(b'New &amp; revised heading</w:t></w:r><w:r><w:fldChar',b'OLD-CACHE</w:t></w:r><w:r><w:fldChar',1)==x.read('word/document.xml')
  assert y.testzip() is None
 assert inventory(out)['rows'][0]['cached']=='New & revised heading'

@pytest.mark.parametrize('case',['bad_sha','wrong_page','wrong_target','unapproved','wrong_pdf','duplicate_pdf','substring_pdf','covered_pdf','existing'])
def test_hold(fixture,tmp_path,case):
 s,p,a,f=fixture;r=receipt(fixture);out=tmp_path/'candidate.docx'
 if case=='bad_sha':r['source_sha256']='0'*64
 if case=='wrong_page':r['rows'][0]['page']=2
 if case=='wrong_target':r['rows'][0]['target']='Other'
 if case=='unapproved':r['rows']=[]
 if case in ('wrong_pdf','duplicate_pdf','substring_pdf','covered_pdf'):
  p.unlink();doc=fitz.open();page=doc.new_page(width=612,height=792)
  if case=='wrong_pdf':page.insert_text((90,100),'Other line')
  elif case=='substring_pdf':page.insert_text((90,100),'X Ref control: OLD-CACHE X')
  else:
   page.insert_text((90,100),'Ref control: OLD-CACHE')
   if case=='duplicate_pdf':page.insert_text((90,140),'Ref control: OLD-CACHE')
   else:page.draw_rect(fitz.Rect(80,80,300,120),color=None,fill=(1,1,1))
  doc.save(p);doc.close();r['pdf_sha256']=h(p)
 if case=='existing':out.write_bytes(b'keep')
 result=prepare(s,p,a,f,r,out,synthetic=True)
 assert result['status']=='hold',result
 assert out.read_bytes()==b'keep' if case=='existing' else not out.exists()

@pytest.mark.parametrize('case',['partial','point','hidden_target','hidden_cache','unsupported_switch','wrong_case','locked','mixed_result','numbered','other_story','active','revision','duplicate_name'])
def test_unsafe_source(fixture,tmp_path,case):
 s,p,a,f=fixture
 d=Document(s)
 body=d._element.body
 control,target=d.paragraphs
 cp,tp=control._p,target._p
 if case=='partial':
  r=tp.findall(W+'r')[0];tp.remove(r);tp.append(r)
 elif case=='point':
  end=tp.find(W+'bookmarkEnd');tp.remove(end);tp.insert(tp.index(tp.find(W+'bookmarkStart'))+1,end)
 elif case in ('hidden_target','hidden_cache'):
  r=tp.findall(W+'r')[0] if case=='hidden_target' else next(x.getparent() for x in cp.iter(W+'t') if x.text=='OLD-CACHE')
  E.SubElement(r.get_or_add_rPr(),W+'vanish')
 elif case=='unsupported_switch':next(cp.iter(W+'instrText')).text=' REF StableGamma \\p '
 elif case=='wrong_case':next(cp.iter(W+'instrText')).text=' REF stablegamma '
 elif case=='locked':next(cp.iter(W+'fldChar')).set(W+'fldLock','1')
 elif case=='mixed_result':
  n=next(x for x in cp.iter(W+'t') if x.text=='OLD-CACHE');r=E.Element(W+'r');E.SubElement(r,W+'t').text='MORE';cp.insert(cp.index(n.getparent())+1,r)
 elif case=='numbered':E.SubElement(tp.get_or_add_pPr(),W+'numPr')
 elif case=='other_story':field(d.sections[0].footer.paragraphs[0]._p,' REF StableGamma ','other')
 elif case=='active':E.SubElement(d.settings.element,W+'documentProtection').set(W+'enforcement','1')
 elif case=='revision':E.SubElement(cp,W+'ins')
 elif case=='duplicate_name':heading(d,'Different','StableGamma',2)
 d.save(s);copyfile(s,a);copyfile(s,f)
 r=inventory(s);assert r['status']=='hold',r
 result=prepare(s,p,a,f,receipt(fixture),tmp_path/'unsafe.docx',synthetic=True)
 assert result['status']=='hold' and not (tmp_path/'unsafe.docx').exists()

def test_multirun_heading_exact(fixture,tmp_path):
 s,p,a,f=fixture;d=Document(s);p2=d.paragraphs[1]._p
 first=p2.findall(W+'r')[0];first[-1].text='New ';r=E.Element(W+'r');E.SubElement(r,W+'rPr');E.SubElement(r,W+'t').text='& revised heading';p2.insert(p2.index(first)+1,r)
 d.save(s);copyfile(s,a);copyfile(s,f)
 r=receipt(fixture);out=tmp_path/'candidate.docx';result=prepare(s,p,a,f,r,out,synthetic=True)
 assert result['status']=='candidate_requires_native_review',result

def test_same_stale_text_prefix_patch_exact(fixture,tmp_path):
 s,p,a,f=fixture;d=Document(s);d.paragraphs[0]._p.findall(W+'r')[0][-1].text='OLD-CACHE control: ';d.save(s);copyfile(s,a);copyfile(s,f)
 p.unlink();pdf=fitz.open();pdf.new_page(width=612,height=792).insert_text((90,100),'OLD-CACHE control: OLD-CACHE');pdf.save(p);pdf.close()
 out=tmp_path/'candidate.docx';result=prepare(s,p,a,f,receipt(fixture),out,synthetic=True)
 assert result['status']=='candidate_requires_native_review',result
 assert inventory(out)['rows'][0]['line']=='OLD-CACHE control: New & revised heading'

@pytest.mark.parametrize('case',['reused_pdf_line','crossing_control_range'])
def test_independent_redteam(fixture,tmp_path,case):
 s,p,a,f=fixture;d=Document(s);body=d._element.body;cp=d.paragraphs[0]._p
 if case=='reused_pdf_line':
  q=d.add_paragraph('Ref control: ')._p;field(q,' REF StableGamma ','OLD-CACHE')
 elif case=='crossing_control_range':
  first=d.add_paragraph('Before control')._p;last=d.add_paragraph('After control')._p
  body.remove(first);body.insert(body.index(cp),first);body.remove(last);body.insert(body.index(cp)+1,last)
  m=E.SubElement(first,W+'bookmarkStart');m.set(W+'id','7');m.set(W+'name','UnrelatedFlow')
  E.SubElement(last,W+'bookmarkEnd').set(W+'id','7')
 d.save(s);copyfile(s,a);copyfile(s,f)
 result=prepare(s,p,a,f,receipt(fixture),tmp_path/'unsafe.docx',synthetic=True)
 assert result['status']=='hold' and not (tmp_path/'unsafe.docx').exists(),result

def test_pdf_partial_clip_hold(fixture,tmp_path):
 s,p,a,f=fixture
 doc=fitz.open(p);pg=doc[0];xref=pg.get_contents()[0];stream=doc.xref_stream(xref)
 doc.update_stream(xref,b'q 0 0 612 792 re 180 688 6 25 re W* n\n'+stream+b'\nQ')
 doc.saveIncr();doc.close()
 r=prepare(s,p,a,f,receipt(fixture),tmp_path/'unsafe.docx',synthetic=True)
 assert r['status']=='hold' and not (tmp_path/'unsafe.docx').exists(),r

def test_same_line_outside_ref_hold(fixture,tmp_path):
 s,p,a,f=fixture;d=Document(s);d.add_paragraph('Ref control: OLD-CACHE');d.save(s);copyfile(s,a);copyfile(s,f)
 result=prepare(s,p,a,f,receipt(fixture),tmp_path/'unsafe.docx',synthetic=True)
 assert result['status']=='hold' and not (tmp_path/'unsafe.docx').exists(),result

def test_exact_full_page_clip_positive(fixture,tmp_path):
 s,p,a,f=fixture
 # Retain native y-up text coordinates under the exact WPS clipping
 # prefix by explicitly undoing the initial full-page transformation.
 doc=fitz.open(p);pg=doc[0];xref=pg.get_contents()[0];stream=doc.xref_stream(xref)
 doc.update_stream(xref,b'q 1 0 0 -1 0 792 cm q 0 0 612 792 re W* n\n1 0 0 -1 0 792 cm\n'+stream+b'\nQ Q')
 doc.saveIncr();doc.close()
 r=prepare(s,p,a,f,receipt(fixture),tmp_path/'candidate.docx',synthetic=True)
 assert r['status']=='candidate_requires_native_review',r

def test_wrong_physical_sheet_hold(fixture,tmp_path):
 s,p,a,f=fixture;p.unlink();doc=fitz.open();doc.new_page(width=595,height=842).insert_text((90,100),'Ref control: OLD-CACHE');doc.save(p);doc.close()
 r=prepare(s,p,a,f,receipt(fixture),tmp_path/'unsafe.docx',synthetic=True)
 assert r['status']=='hold' and not (tmp_path/'unsafe.docx').exists(),r

def test_formal_cli_and_malformed_receipt(fixture,tmp_path):
 import subprocess
 s,p,a,f=fixture;out=tmp_path/'cli.docx';record=tmp_path/'receipt.json';record.write_text(json.dumps(receipt(fixture)))
 cmd=[sys.executable,'-B',str(Path(__file__).resolve().parents[1]/'scripts'/'post_native_body_ref_cache_candidate.py'),str(s),'--pdf',str(p),'--post',str(a),'--attempt',str(f),'--receipt',str(record),'--receipt-sha256',h(record),'--destination',str(out),'--synthetic']
 r=subprocess.run(cmd,capture_output=True,text=True);assert r.returncode==0 and json.loads(r.stdout)['status']=='candidate_requires_native_review' and out.exists()
 out.unlink();record.write_text('{broken');cmd[cmd.index('--receipt-sha256')+1]=h(record);r=subprocess.run(cmd,capture_output=True,text=True);assert r.returncode==2 and json.loads(r.stdout)['status']=='hold' and not out.exists()

@pytest.mark.parametrize('case',['duplicate_key','nonfinite'])
def test_cli_strict_receipt_boundary(fixture,tmp_path,case):
 import subprocess
 s,p,a,f=fixture;out=tmp_path/'cli-unsafe.docx';record=tmp_path/'receipt-bad.json';raw=json.dumps(receipt(fixture))
 if case=='duplicate_key':raw='{"source_sha256":"wrong",'+raw[1:]
 else:raw='{"unexpected":NaN,'+raw[1:]
 record.write_text(raw)
 cmd=[sys.executable,'-B',str(Path(__file__).resolve().parents[1]/'scripts'/'post_native_body_ref_cache_candidate.py'),str(s),'--pdf',str(p),'--post',str(a),'--attempt',str(f),'--receipt',str(record),'--receipt-sha256',h(record),'--destination',str(out),'--synthetic']
 r=subprocess.run(cmd,capture_output=True,text=True)
 assert r.returncode==2 and json.loads(r.stdout)['status']=='hold' and not out.exists(),r.stdout

@pytest.mark.parametrize('case',['wrong_sha','symlink','receipt_changed','receipt_payload_mismatch','wrong_int_type','unexpected_key','unbound_native','path_sha_unpaired','receipt_source_alias','nested_duplicate'])
def test_exact_receipt_custody(fixture,tmp_path,monkeypatch,case):
 import post_native_body_ref_cache_candidate as m
 s,p,a,f=fixture;rec=receipt(fixture);path=tmp_path/'bound-receipt.json';path.write_text(json.dumps(rec));out=tmp_path/'custody.docx'
 sha=h(path);synthetic=True
 if case=='wrong_sha':sha='0'*64
 elif case=='symlink':
  real=path.with_suffix('.real.json');path.rename(real);path.symlink_to(real)
 elif case=='receipt_changed':
  old=m.proof_pdf
  def changed(*args,**kwargs):
   old(*args,**kwargs);path.write_bytes(path.read_bytes()+b' ')
  monkeypatch.setattr(m,'proof_pdf',changed)
 elif case=='receipt_payload_mismatch':rec['object_alias']='OtherObject'
 elif case=='wrong_int_type':
  rec['rows'][0]['target_paragraph']=float(rec['rows'][0]['target_paragraph']);path.write_text(json.dumps(rec));sha=h(path)
 elif case=='unexpected_key':
  rec['unexpected']='unknown';path.write_text(json.dumps(rec));sha=h(path)
 elif case=='unbound_native':
  synthetic=False;rec.update(synthetic=False,app='wps_web',operator='a',file_verifier='b',independent_browser_observation=False,independent_file_verification=True);path=sha=None
 elif case=='path_sha_unpaired':sha=None
 elif case=='receipt_source_alias':path=s;sha=h(s)
 elif case=='nested_duplicate':
  raw=path.read_text();path.write_text(raw.replace('"target":', '"target":"bad", "target":',1));sha=h(path)
 result=m.prepare(s,p,a,f,rec,out,synthetic=synthetic,receipt_path=path,expected_receipt_sha256=sha)
 assert result['status']=='hold' and not out.exists(),result

def test_exact_receipt_api_positive(fixture,tmp_path):
 s,p,a,f=fixture;r=receipt(fixture);record=tmp_path/'receipt.json';record.write_text(json.dumps(r));out=tmp_path/'candidate.docx'
 res=prepare(s,p,a,f,r,out,synthetic=True,receipt_path=record,expected_receipt_sha256=h(record))
 assert res['status']=='candidate_requires_native_review' and res['native_verified'] is False
 assert res['receipt_sha256']==h(record) and res['source_sha256']==h(s) and res['native_observer_authenticated'] is False

@pytest.mark.parametrize('verifier',['same-reviewer ','Same-Reviewer',' same-reviewer'])
def test_native_receipt_role_alias_hold(fixture,tmp_path,verifier):
 s,p,a,f=fixture;r=receipt(fixture)
 r.update(synthetic=False,app='wps_web',operator='same-reviewer',file_verifier=verifier,independent_browser_observation=False,independent_file_verification=True)
 record=tmp_path/'receipt.json';record.write_text(json.dumps(r));out=tmp_path/'unsafe.docx'
 result=prepare(s,p,a,f,r,out,receipt_path=record,expected_receipt_sha256=h(record))
 assert result['status']=='hold' and not out.exists(),result
