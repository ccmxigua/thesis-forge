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


def ordinary_table(text='Anonymous cell'):
 """Use the supported python-docx writer, not a handbuilt lookalike."""
 from docx import Document
 from docx.shared import Inches
 tbl=Document().add_table(rows=2,cols=2)
 tbl.cell(0,0).text=text
 tbl.cell(0,1).text='Column two'
 tbl.cell(0,1).paragraphs[0].paragraph_format.tab_stops.add_tab_stop(Inches(1))
 tbl.cell(1,0).merge(tbl.cell(1,1)).text='Merged cells'
 return E.fromstring(E.tostring(tbl._tbl))


def test_inert_table_support_preserves_cover_body_and_nested_tables(source):
 def add_tables(root):
  b=root.find(W+'body')
  # A normal cover metadata table and a later body table; both are unreferenced
  # plain content, not possible TOC target locations.
  t=ordinary_table('Cover metadata');b.insert(0,t)
  t2=ordinary_table('Body values');b.insert(len(b)-1,t2)
  nested=ordinary_table('Nested content')
  cell=t2.find(W+'tr/'+W+'tc')
  cell.insert(len(cell)-1,nested)
 q=modify(source,source.parent/'with-tables.docx',add_tables)
 dest=source.parent/'table-candidate.docx';before=q.read_bytes();r=stabilize(q,dest,h(before))
 assert r['status']=='candidate_requires_native_review',r
 assert r['ordinary_table_count']==2 and r['ordinary_table_xml_unchanged'] and r['reference_count']==6
 assert not r['native_verified'] and not r['submission_ready']
 with ZipFile(q) as z,ZipFile(dest) as a:
  assert a.testzip() is None and z.namelist()==a.namelist()
  assert [n for n in z.namelist() if z.read(n)!=a.read(n)]==[DOC]
  x,y=E.fromstring(z.read(DOC)),E.fromstring(a.read(DOC))
  assert [E.tostring(n) for n in x.iter(W+'tbl')]==[E.tostring(n) for n in y.iter(W+'tbl')]
  assert [n.text for n in x.iter(W+'t')]==[n.text for n in y.iter(W+'t')]
 assert q.read_bytes()==before
 assert stabilize(dest,None,h(dest.read_bytes()))['status']=='not_applicable_no_automatic_consumers'


@pytest.mark.parametrize('bad',['bookmark','field','hyperlink','section','row_wrapper','hidden_property_content','malformed_layout_tab','duplicate_title','cross_toc'])
def test_table_unsafe_or_ambiguous_scope_holds(source,bad):
 def add_table(root):
  b=root.find(W+'body');t=ordinary_table('Anonymous inert cell');p=t.find(W+'tr/'+W+'tc/'+W+'p')
  if bad=='bookmark':
   p.insert(0,el('bookmarkStart',id='900001',name='UnsafeTableBookmark'));p.append(el('bookmarkEnd',id='900001'))
  elif bad=='field':
   rr=el('r');rr.append(el('fldChar',fldCharType='begin'));p.append(rr)
  elif bad=='hyperlink':
   hh=el('hyperlink',anchor='_Toc1903');rr=el('r');tt=el('t');tt.text='Table consumer';rr.append(tt);hh.append(rr);p.append(hh)
  elif bad=='section':
   pp=el('pPr');pp.append(el('sectPr'));p.insert(0,pp)
  elif bad=='row_wrapper':
   child=t.find(W+'tr');pos=t.index(child);wrapper=el('customXml');t.remove(child);wrapper.append(child);t.insert(pos,wrapper)
  elif bad=='hidden_property_content':
   pp=t.find(W+'tblPr');rr=el('r');tt=el('t');tt.text='Unexpected';rr.append(tt);pp.append(rr)
  elif bad=='malformed_layout_tab':
   pp=el('pPr');pp.append(el('tab'));p.insert(0,pp)
  elif bad=='duplicate_title':
   target=next(n for n in b.iter(W+'bookmarkStart') if n.get(W+'name')=='_Toc1903').getparent()
   p.find('.//'+W+'t').text=''.join(n.text or '' for n in target.iter(W+'t'))
  if bad=='cross_toc':
   ctrl=b.find(W+'sdt')
   if ctrl is not None:
    scope=ctrl.find(W+'sdtContent');scope.insert(2,t);return
   row=next(q for q in b if q.tag==W+'p' and any(' TOC ' in (n.text or '') for n in q.iter(W+'instrText')))
   b.insert(b.index(row)+1,t);return
  b.insert(0,t)
 q=modify(source,source.parent/'unsafe-table.docx',add_table)
 out=source.parent/'forbidden-table.docx';r=stabilize(q,out,h(q.read_bytes()))
 assert r['status']=='hold' and not out.exists(),r
 assert not r['native_verified'] and not r['submission_ready']


@pytest.mark.parametrize('bad',['vanish','webHidden','outline','heading_style','toc_style','unknown_property','unknown_property_attr','invalid_alignment','empty_grid','zero_span','row_span_mismatch','raw_p_text','raw_property_tail','unknown_table_style','vertical_continuation_without_restart'])
def test_table_scope_v2_rejects_independent_review_counterexamples(source,bad):
 def mutate(root):
  b=root.find(W+'body');table=ordinary_table();p=table.find(W+'tr/'+W+'tc/'+W+'p')
  r=p.find(W+'r');rp=r.find(W+'rPr')
  if rp is None:rp=el('rPr');r.insert(0,rp)
  pp=p.find(W+'pPr')
  if pp is None:pp=el('pPr');p.insert(0,pp)
  if bad in ('vanish','webHidden'):rp.append(el(bad))
  elif bad=='outline':pp.append(el('outlineLvl',val='0'))
  elif bad=='heading_style':pp.append(el('pStyle',val='Heading1'))
  elif bad=='toc_style':pp.append(el('pStyle',val='TOC1'))
  elif bad=='unknown_property':pp.append(el('UnsupportedArbitraryProperty',val='7'))
  elif bad=='unknown_property_attr':pp.append(el('jc',val='left',unexpected='1'))
  elif bad=='invalid_alignment':pp.append(el('jc',val='not-an-alignment'))
  elif bad=='empty_grid':
   grid=table.find(W+'tblGrid')
   for col in list(grid):grid.remove(col)
  elif bad in ('zero_span','row_span_mismatch'):
   cell=table.find(W+'tr/'+W+'tc');cp=cell.find(W+'tcPr');cp.append(el('gridSpan',val='0' if bad=='zero_span' else '2'))
  elif bad=='raw_p_text':p.text='Unexpected raw paragraph content'
  elif bad=='raw_property_tail':pp.tail='Unexpected property tail'
  elif bad=='unknown_table_style':table.find(W+'tblPr').append(el('tblStyle',val='NoSuchStyle'))
  elif bad=='vertical_continuation_without_restart':
   table.find(W+'tr/'+W+'tc/'+W+'tcPr').append(el('vMerge'))
  b.insert(0,table)
 q=modify(source,source.parent/'v2-bad-table.docx',mutate)
 out=source.parent/'no-v2-table.docx'
 r=stabilize(q,out,h(q.read_bytes()))
 assert r['status']=='hold' and not out.exists(),(bad,r)


def test_v2_inert_explicit_table_and_vertical_merge(source):
 from docx import Document
 from docx.shared import Inches
 def mutate(root):
  b=root.find(W+'body')
  t=Document().add_table(rows=3,cols=2);t.style='Table Grid'
  t.cell(0,0).text='Vertical merge control'
  t.cell(0,0).merge(t.cell(1,0))
  t.cell(1,1).text='Ordinary cell'
  t.cell(1,1).paragraphs[0].style='Normal'
  t.cell(1,1).paragraphs[0].paragraph_format.tab_stops.add_tab_stop(Inches(0.4))
  b.insert(0,E.fromstring(E.tostring(t._tbl)))
 q=modify(source,source.parent/'v2-vertical.docx',mutate)
 out=source.parent/'v2-vertical-candidate.docx'
 r=stabilize(q,out,h(q.read_bytes()))
 assert r['status']=='candidate_requires_native_review' and r['ordinary_table_xml_unchanged'],r


@pytest.mark.parametrize('bad',['hidden_style','heading_inherited','cyclic_style','unknown_style_property','heading_alias','conditional_table_style'])
def test_v2_table_style_chain_rejects_inheritance_and_conditional_scope(source,bad):
 def insert_style(root):
  # Test a real style ID used by the table; direct text remains ordinary.
  if bad=='conditional_table_style':
   st=el('style',type='table',styleId='AnOrdinaryTable')
  else:st=el('style',type='paragraph',styleId='AnOrdinaryCell')
  st.append(el('name',val='Ordinary custom'))
  if bad=='hidden_style':
   rp=el('rPr');rp.append(el('vanish'));st.append(rp)
  elif bad=='heading_inherited':st.append(el('basedOn',val='Heading1'))
  elif bad=='cyclic_style':st.append(el('basedOn',val='AnOrdinaryCell'))
  elif bad=='unknown_style_property':
   pp=el('pPr');pp.append(el('UnsupportedArbitraryProperty',val='1'));st.append(pp)
  elif bad=='heading_alias':st.append(el('aliases',val='Heading 1'))
  else:st.append(el('tblStylePr',type='firstRow'))
  root.append(st)
 def insert_table(root):
  b=root.find(W+'body');table=ordinary_table();p=table.find(W+'tr/'+W+'tc/'+W+'p')
  if bad=='conditional_table_style':table.find(W+'tblPr').append(el('tblStyle',val='AnOrdinaryTable'))
  else:
   pp=p.find(W+'pPr')
   if pp is None:pp=el('pPr');p.insert(0,pp)
   pp.append(el('pStyle',val='AnOrdinaryCell'))
  b.insert(0,table)
 x=modify(source,source.parent/'v2-style-extra.docx',insert_style,'word/styles.xml')
 q=modify(x,source.parent/'v2-style-table.docx',insert_table)
 out=source.parent/'no-v2-style-table.docx'
 r=stabilize(q,out,h(q.read_bytes()))
 assert r['status']=='hold' and not out.exists(),(bad,r)


@pytest.mark.parametrize('case',['inherited_grid_span','inherited_vertical_continue','inherited_grid_before','inherited_grid_after'])
def test_table_v3_rejects_inherited_grid_geometry(source,case):
 def style(root):
  st=next(x for x in root.findall(W+'style') if x.get(W+'styleId')=='TableNormal')
  if case in ('inherited_grid_span','inherited_vertical_continue'):
   p=el('tcPr');p.append(el('gridSpan',val='2') if case=='inherited_grid_span' else el('vMerge',val='continue'))
  else:
   p=el('trPr');p.append(el('gridBefore' if case=='inherited_grid_before' else 'gridAfter',val='1'))
  st.append(p)
 first=modify(source,source.parent/'inherited-grid-style.docx',style,'word/styles.xml')
 def insert(root):root.find(W+'body').insert(0,ordinary_table())
 q=modify(first,source.parent/'inherited-grid-table.docx',insert)
 dest=source.parent/'forbidden-inherited-grid.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='hold' and not dest.exists(),(case,r)


@pytest.mark.parametrize('kind',['paragraph','character','table','all'])
def test_table_v3_requires_effective_default_style_chains(source,kind):
 def style(root):
  for st in root.findall(W+'style'):
   if kind=='all' or st.get(W+'type')==kind:
    st.attrib.pop(W+'default',None)
 first=modify(source,source.parent/'missing-default-style.docx',style,'word/styles.xml')
 def insert(root):root.find(W+'body').insert(0,ordinary_table())
 q=modify(first,source.parent/'missing-default-table.docx',insert)
 dest=source.parent/'forbidden-missing-default.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='hold' and not dest.exists(),(kind,r)


@pytest.mark.parametrize('case',['tab_leader','spacing_before','spacing_rule','border_style','border_size','border_color','br_clear','geometry_width','theme_color','height_zero','style_obscure_heading_alias'])
def test_table_v3_rejects_unsupported_lexical_values(source,case):
 def insert(root):
  b=root.find(W+'body');t=ordinary_table();p=t.find(W+'tr/'+W+'tc/'+W+'p')
  pp=el('pPr');p.insert(0,pp)
  r=p.find(W+'r');rp=el('rPr');r.insert(0,rp)
  if case=='tab_leader':
   ts=el('tabs');ts.append(el('tab',val='left',pos='100',leader='INVALID'));pp.append(ts)
  elif case=='spacing_before':pp.append(el('spacing',before='NOT-A-NUMBER'))
  elif case=='spacing_rule':pp.append(el('spacing',line='240',lineRule='NOT-A-RULE'))
  elif case in ('border_style','border_size','border_color'):
   bdr=el('pBdr');kw={'val':'single','sz':'4','color':'000000'}
   if case=='border_style':kw['val']='NOT-A-BORDER'
   if case=='border_size':kw['sz']='garbage'
   if case=='border_color':kw['color']='NO-COLOR'
   bdr.append(el('bottom',**kw));pp.append(bdr)
  elif case=='br_clear':r.append(el('br',clear='UNKNOWN'))
  elif case=='geometry_width':t.find(W+'tblPr/'+W+'tblW').set(W+'w','900')
  elif case=='theme_color':rp.append(el('color',val='000000',themeColor='bogus'))
  elif case=='height_zero':
   tr=t.find(W+'tr');pr=el('trPr');pr.append(el('trHeight',val='0',hRule='exact'));tr.insert(0,pr)
  elif case=='style_obscure_heading_alias':pp.append(el('pStyle',val='AliasHiddenTOC'))
  b.insert(0,t)
 x=source
 if case=='style_obscure_heading_alias':
  def style(root):
   st=el('style',type='paragraph',styleId='AliasHiddenTOC')
   st.append(el('name',val='Plain custom'));st.append(el('aliases',val='T O C 1'));root.append(st)
  x=modify(source,source.parent/'alias-style.docx',style,'word/styles.xml')
 q=modify(x,source.parent/'invalid-lexical-table.docx',insert)
 dest=source.parent/'forbidden-lexical.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='hold' and not dest.exists(),(case,r)


def test_table_v3_valid_lexical_positive(source):
 def insert(root):
  t=ordinary_table();p=t.find(W+'tr/'+W+'tc/'+W+'p')
  pp=el('pPr');ts=el('tabs');ts.append(el('tab',val='left',pos='100',leader='dot'));pp.append(ts)
  pp.append(el('spacing',before='20',after='10',line='240',lineRule='auto'))
  bdr=el('pBdr');bdr.append(el('bottom',val='single',sz='4',color='auto',space='0'));pp.append(bdr)
  p.insert(0,pp);r=p.find(W+'r');r.append(el('br',type='textWrapping',clear='left'))
  root.find(W+'body').insert(0,t)
 q=modify(source,source.parent/'valid-lexical-table.docx',insert)
 dest=source.parent/'valid-lexical-candidate.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='candidate_requires_native_review' and r['ordinary_table_xml_unchanged'],r


@pytest.mark.parametrize('hidden',['text','break','tab'])
def test_table_v3_vertical_continuations_cannot_conceal_content(source,hidden):
 from docx import Document
 def insert(root):
  d=Document();t=d.add_table(rows=2,cols=1)
  t.cell(0,0).merge(t.cell(1,0)).text='Visible merge'
  raw=E.fromstring(E.tostring(t._tbl))
  continuation=raw.findall(W+'tr')[1].find(W+'tc/'+W+'p')
  r=el('r')
  if hidden=='text':
   token=el('t');token.text='Concealed cell data'
  else:token=el('br' if hidden=='break' else 'tab')
  r.append(token);continuation.append(r)
  root.find(W+'body').insert(0,raw)
 q=modify(source,source.parent/'hidden-merge.docx',insert)
 dest=source.parent/'forbidden-hidden-merge.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='hold' and not dest.exists(),r


def test_table_v3_refuses_impossible_grid_width(source):
 def insert(root):
  t=ordinary_table();t.find(W+'tblGrid/'+W+'gridCol').set(W+'w','99999999')
  root.find(W+'body').insert(0,t)
 q=modify(source,source.parent/'oversized-grid.docx',insert)
 dest=source.parent/'forbidden-oversized-grid.docx'
 r=stabilize(q,dest,h(q.read_bytes()))
 assert r['status']=='hold' and not dest.exists(),r
