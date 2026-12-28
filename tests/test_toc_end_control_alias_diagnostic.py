"""Read-only WPS empty TOC end alias proof; strict gate unchanged."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from hashlib import sha256
from docx import Document
from lxml import etree as E
from toc_refresh import collect_field_ranges,toc_style_definitions
from tests.bookmark_recovery_fixture import generate_fixture,el,field,W
from toc_end_control_alias_diagnostic import diagnose
import pytest

@pytest.fixture
def fixture(tmp_path):
 p,_=generate_fixture(tmp_path);d=Document(p);body=d._element.body
 styles=d.styles.element
 primary=next(x for x in styles.findall(W+'style') if x.find(W+'name') is not None and x.find(W+'name').get(W+'val')=='TOC 1')
 alias=el('style',type='paragraph',styleId='SyntheticEndAlias',customStyle='1')
 alias.append(el('name',val='toc 1'));styles.append(alias)
 toc=next(f for f in collect_field_ranges(d)[0] if f['opcode']=='TOC')
 first=toc['begin'].getparent().getparent();last=toc['end'].getparent().getparent()
 first.insert(first.index(toc['begin'].getparent()),el('bookmarkStart',id='99',name='_GoBack'))
 endrun=toc['end'].getparent();last.remove(endrun)
 endp=E.Element(W+'p');pr=el('pPr');pr.append(el('pStyle',val='SyntheticEndAlias'));tabs=el('tabs');tabs.append(el('tab',val='right',leader='dot',pos='8640'));pr.append(tabs);endp.append(pr);endp.append(endrun);endp.append(el('bookmarkEnd',id='99'));body.insert(body.index(last)+1,endp)
 d.save(p);return p

def test_exact_alias_proof(fixture):
 old=fixture.read_bytes();r=diagnose(fixture)
 assert r['status']=='empty_end_alias_proved_diagnostic_only',r
 assert r['native_verified'] is False and r['strict_gate_unchanged'] is True
 assert fixture.read_bytes()==old
 with pytest.raises(ValueError,match='toc_style_definition_ambiguous'):toc_style_definitions(Document(fixture).styles.element)

@pytest.mark.parametrize('case',['visible_alias','extra_reference','numbered_alias','goback_consumer','wrong_tab','unknown_property','cross_alias_dependency','duplicate_end'])
def test_ambiguous_alias_hold(fixture,case):
 d=Document(fixture);body=d._element.body
 alias=next(x for x in d.styles.element.findall(W+'style') if x.get(W+'styleId')=='SyntheticEndAlias')
 ep=next(p for p in body.findall(W+'p') if p.find(W+'pPr/'+W+'pStyle') is not None and p.find(W+'pPr/'+W+'pStyle').get(W+'val')=='SyntheticEndAlias')
 if case=='visible_alias':ep.append(el('r'));ep[-1].append(el('t'));ep[-1][-1].text='not empty'
 elif case=='extra_reference':d.add_paragraph('Extra')._p.get_or_add_pPr().append(el('pStyle',val='SyntheticEndAlias'))
 elif case=='numbered_alias':pr=el('pPr');pr.append(el('numPr'));alias.append(pr)
 elif case=='goback_consumer':field(d.add_paragraph('Control')._p,' REF _GoBack ','cached')
 elif case=='wrong_tab':ep.find(W+'pPr/'+W+'tabs/'+W+'tab').set(W+'pos','1')
 elif case=='unknown_property':ep.find(W+'pPr').append(el('keepNext'))
 elif case=='cross_alias_dependency':
  node=next(x for x in d.styles.element.findall(W+'style') if x.get(W+'styleId')=='Normal');node.append(el('next',val='SyntheticEndAlias'))
 elif case=='duplicate_end':ep.append(el('bookmarkEnd',id='99'))
 d.save(fixture);r=diagnose(fixture);assert r['status']=='hold',r

def test_goback_split_instruction_hold(fixture):
 d=Document(fixture);p=d.add_paragraph('Control')._p;field(p,' REF _GoBack ','cached')
 n=next(p.iter(W+'instrText'));n.text=' REF _Go';r=E.Element(W+'r');E.SubElement(r,W+'instrText').text='Back ';p.insert(p.index(n.getparent())+1,r)
 d.save(fixture);r=diagnose(fixture);assert r['status']=='hold',r

@pytest.mark.parametrize('case',['crossing_reference','unknown_style_attr','large_spacing'])
def test_independent_alias_redteam(fixture,case):
 d=Document(fixture);body=d._element.body
 ep=next(p for p in body.findall(W+'p') if p.find(W+'pPr/'+W+'pStyle') is not None and p.find(W+'pPr/'+W+'pStyle').get(W+'val')=='SyntheticEndAlias')
 alias=next(x for x in d.styles.element.findall(W+'style') if x.get(W+'styleId')=='SyntheticEndAlias')
 if case=='crossing_reference':
  first=body[0];first.append(el('bookmarkStart',id='98',name='OuterUnrelated'))
  q=d.add_paragraph('After range')._p;body.remove(q);body.insert(body.index(ep)+1,q);q.append(el('bookmarkEnd',id='98'))
  field(d.add_paragraph('Consumer')._p,' REF OuterUnrelated ','cached')
 elif case=='unknown_style_attr':
  pr=ep.find(W+'pPr');pr.remove(pr.find(W+'tabs'));pr[0].set(W+'other','x')
 elif case=='large_spacing':
  pr=el('pPr');pr.append(el('spacing',after='14400'));alias.append(pr)
 d.save(fixture);r=diagnose(fixture);assert r['status']=='hold',r
