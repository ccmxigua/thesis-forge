"""Synthetic-only source-first stable consumer regressions; no renderer claims."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from copy import copy
from hashlib import sha256
from zipfile import ZipFile
from lxml import etree as E
import pytest
from tests.bookmark_recovery_fixture import generate_fixture,el
from pre_native_persistent_heading_refs import stabilize,prove,W,DOC
h=lambda b:sha256(b).hexdigest()

def modify(p,q,fn,part=DOC):
 with ZipFile(p) as z,ZipFile(q,'w') as out:
  out.comment=z.comment
  for i in z.infolist():
   raw=z.read(i.filename)
   if i.filename==part:
    r=E.fromstring(raw);fn(r);raw=E.tostring(r,encoding='UTF-8',xml_declaration=True,standalone=True)
   out.writestr(copy(i),raw)
 return q

@pytest.fixture(params=[False,True],ids=['plain','toc-content-control'])
def source(tmp_path,request):
 p,_=generate_fixture(tmp_path)
 def change(r):
  b=r.find(W+'body');mapping={'StableFrontSynthetic':'_Toc1901','LegacyAlphaSynthetic':'_Toc1902','StableGammaSynthetic':'_Toc1903'}
  for n in b.iter(W+'bookmarkStart'):n.set(W+'name',mapping[n.get(W+'name')])
  for n in b.iter(W+'instrText'):
   for a,z in mapping.items():n.text=n.text.replace(a,z)
  if request.param:
   rows=[];active=False
   for p in b:
    if any(' TOC ' in (n.text or '') for n in p.iter(W+'instrText')):active=True
    if active and any(' PAGEREF ' in (n.text or '') for n in p.iter(W+'instrText')):rows.append(p)
   title=b[b.index(rows[0])-1];s=el('sdt');pr=el('sdtPr');pr.append(el('id',val='123'));obj=el('docPartObj');obj.append(el('docPartGallery',val='Table of Contents'));obj.append(el('docPartUnique'));pr.append(obj);s.append(pr);c=el('sdtContent');s.append(c);b.insert(b.index(title),s)
   for p in [title]+rows:c.append(p)
  # Add direct markup hyperlink to exercise both field and link forms.
  p=b[-2];a=el('hyperlink',anchor='_Toc1903',history='1');run=el('r');t=el('t');t.text='Independent markup';run.append(t);a.append(run);p.append(a)
 return modify(p,tmp_path/'source.docx',change)

def test_stabilization_exact_inverse_and_synthetic_refresh(source):
 raw=source.read_bytes();p=source.parent/'candidate.docx';r=stabilize(source,p,h(raw));assert r['status']=='candidate_requires_native_review',r
 assert r['reference_count']==6 and len(r['mapping'])==2 and r['exact_inverse_xml'] and not r['native_verified'] and not r['submission_ready']
 assert source.read_bytes()==raw
 with ZipFile(source) as z,ZipFile(p) as a:
  assert [n for n in z.namelist() if z.read(n)!=a.read(n)]==[DOC]
  x,y=E.fromstring(z.read(DOC)),E.fromstring(a.read(DOC));assert [n.text for n in x.iter(W+'t')]==[n.text for n in y.iter(W+'t')]
  assert [(n.get(W+'name'),n.get(W+'id')) for n in x.iter(W+'bookmarkStart')]==[(n.get(W+'name'),n.get(W+'id')) for n in y.iter(W+'bookmarkStart') if n.get(W+'name').startswith('_Toc')]
  assert [n.text for n in x.iter(W+'instrText') if ' TOC ' in n.text or '\\h' in n.text]==[n.text for n in y.iter(W+'instrText') if ' TOC ' in n.text or '\\h' in n.text]
  if x.find(W+'body/'+W+'sdt') is not None:assert E.tostring(x.find(W+'body/'+W+'sdt'))==E.tostring(y.find(W+'body/'+W+'sdt'))
 assert stabilize(p,None,h(p.read_bytes()))['status']=='not_applicable_no_automatic_consumers'
 # A synthetic replacement deliberately destroys every old _Toc bookmark.
 # It models the observed failure mechanism; it is not native evidence.
 def refresh(root):
  mp={}
  for n in root.iter(W+'bookmarkStart'):
   name=n.get(W+'name');
   if name.startswith('_Toc'):mp[name]='_TocRebuilt'+name[4:];n.set(W+'name',mp[name])
  in_toc=False
  for n in root.iter(W+'instrText'):
   if ' TOC ' in n.text:in_toc=True
   if in_toc:
    for a,b in mp.items():n.text=n.text.replace(a,b)
  # Existing fixture puts all standalone fields before TOC; markup after is independent.
 q=modify(p,p.parent/'simulated.docx',refresh);after=prove(q.read_bytes());assert not after['maps'];assert len([r for r in after['inv']['references'] if not r['in_toc_result'] and (r.get('target') or '').startswith('TFStable_')])==6

@pytest.mark.parametrize('case',['case_alias','missing','range','unsupported_mode','split','control_metadata','active_protection','scope_collision'])
def test_fail_closed(source,case):
 def mutate(root):
  b=root.find(W+'body');links=list(b.iter(W+'hyperlink'));fields=list(b.iter(W+'instrText'))
  if case=='case_alias':links[-1].set(W+'anchor','_toc1903')
  elif case=='missing':links[-1].set(W+'anchor','_TocMissing')
  elif case=='range':
   mark=next(n for n in b.iter(W+'bookmarkStart') if n.get(W+'name')=='_Toc1903');p=mark.getparent();p.remove(mark);p.insert(p.index(p.find(W+'r'))+1,mark)
  elif case=='unsupported_mode':links[-1].set(W+'tooltip','unsupported member')
  elif case=='split':
   n=next(n for n in fields if ' HYPERLINK ' in n.text and '_Toc1903' in n.text);t=n.text;n.text=t[:10];r=el('r');n2=el('instrText');n2.text=t[10:];r.append(n2);p=n.getparent().getparent();p.insert(p.index(n.getparent())+1,r)
  elif case=='control_metadata':
   s=b.find(W+'sdt')
   if s is None:
    s=el('sdt');b.insert(0,s)
   else:s.find(W+'sdtPr/'+W+'docPartObj/'+W+'docPartGallery').set(W+'val','Unrelated')
  elif case=='scope_collision':
   n=next(n for n in b.iter(W+'bookmarkStart') if n.get(W+'name')=='_Toc1903');n.set(W+'name','_Toc1901')
  else:raise AssertionError(case)
 if case=='active_protection':q=modify(source,source.parent/'bad.docx',lambda root:root.append(el('documentProtection',enforcement='1')),'word/settings.xml')
 else:q=modify(source,source.parent/'bad.docx',mutate)
 dest=source.parent/'no.docx';r=stabilize(q,dest,h(q.read_bytes()));assert r['status']=='hold' and not dest.exists(),r

def test_wrong_sha_and_existing_destination(source):
 assert stabilize(source,None,'0'*64)['status']=='hold'
 assert stabilize(source,source,h(source.read_bytes()))['status']=='hold'

@pytest.mark.parametrize('case',['duplicate_title','swapped_duplicate_titles','reordered_unique_rows'])
def test_no_guessing_duplicate_titles_or_reordered_rows(source,case):
 def mutate(root):
  b=root.find(W+'body');a=next(n for n in b.iter(W+'bookmarkStart') if n.get(W+'name')=='_Toc1902').getparent();c=next(n for n in b.iter(W+'bookmarkStart') if n.get(W+'name')=='_Toc1903').getparent()
  at=next(a.iter(W+'t'));ct=next(c.iter(W+'t'));title_a,title_c=at.text,ct.text
  rows=[p for p in b.iter(W+'p') if any(' PAGEREF _Toc1902 \\h '==(n.text or '') for n in p.iter(W+'instrText')) or any(' PAGEREF _Toc1903 \\h '==(n.text or '') for n in p.iter(W+'instrText'))]
  assert len(rows)==2
  if case in ('duplicate_title','swapped_duplicate_titles'):
   ct.text=title_a
   for n in rows[1].iter(W+'t'):
    if n.text==title_c:n.text=title_a
  if case in ('swapped_duplicate_titles','reordered_unique_rows'):
   for p in rows:
    for n in p.iter(W+'instrText'):
     n.text=n.text.replace('_Toc1902','_TocDummy').replace('_Toc1903','_Toc1902').replace('_TocDummy','_Toc1903')
    if case=='reordered_unique_rows':
     for n in p.iter(W+'t'):
      if n.text==title_a:n.text=title_c
      elif n.text==title_c:n.text=title_a
 q=modify(source,source.parent/'ambiguous.docx',mutate);out=source.parent/'forbidden.docx';r=stabilize(q,out,h(q.read_bytes()))
 assert r['status']=='hold' and not out.exists(),r
 assert r['findings']==(['persistent_toc_target_order_unresolved'] if case=='reordered_unique_rows' else ['bookmark_target_text_not_unique'])
