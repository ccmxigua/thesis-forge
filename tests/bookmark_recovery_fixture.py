"""Independent synthetic baseline and synthetic refresh, no native source copied."""
from pathlib import Path
from copy import copy
from hashlib import sha256
from zipfile import ZipFile
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.shared import Inches
from lxml import etree as E
import json
from saved_docx_guard import inspect_structure
from native_toc_cache_diagnostic import compare_standalone_targets
W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}';xsp='{http://www.w3.org/XML/1998/namespace}space'
DOC='word/document.xml'
def el(k,**kw):return E.Element(W+k,{W+a:b for a,b in kw.items()})
def run(p,node):
 r=el('r');r.append(node);p.append(r)
def plain(p,v):
 t=el('t');t.text=v
 if v.startswith(' ') or v.endswith(' '):t.set(xsp,'preserve')
 run(p,t)
def instruction(p,s):
 n=el('instrText');n.text=s;n.set(xsp,'preserve');run(p,n)
def mark(p,f):run(p,el('fldChar',fldCharType=f))
def field(p,code,cache):
 mark(p,'begin');instruction(p,code);mark(p,'separate')
 plain(p,cache);mark(p,'end')
def heading(doc,text,name,ident):
 p=doc.add_paragraph(style='Heading 1')._p
 p.append(el('bookmarkStart',name=name,id=str(ident)))
 plain(p,text);p.append(el('bookmarkEnd',id=str(ident)))
def code_local(op,name):return (' HYPERLINK \\l "'+name+'" ') if op=='HYPERLINK' else ' PAGEREF '+name+' '

def generate_fixture(here:Path):
    names=['StableFrontSynthetic','LegacyAlphaSynthetic','StableGammaSynthetic']
    texts=['Synthetic front anchor 97','Synthetic first chapter 53','Synthetic second chapter 29']
    folios=['VII','9','10']
    new=['_TocSyntheticNew1','_TocSyntheticNew2','_TocSyntheticNew3']
    a=here/'synthetic-before.docx';b=here/'synthetic-after.docx'

    doc=Document(); styles=doc.styles
    from docx.enum.style import WD_STYLE_TYPE
    if 'TOC 1' not in styles:styles.add_style('TOC 1',WD_STYLE_TYPE.PARAGRAPH)
    def configure(section):
     section.page_width=Inches(8.5);section.page_height=Inches(11);section.left_margin=section.right_margin=Inches(1.25)
     section.top_margin=section.bottom_margin=Inches(1)
    def add_section(start,fmt):
     s=doc.add_section(WD_SECTION_START.NEW_PAGE);configure(s)
     # python-docx carries previous section props to new sections; set the
     # new synthetic section's intended number contract exactly once.
     for prior in list(s._sectPr.findall(W+'pgNumType')):s._sectPr.remove(prior)
     num=el('pgNumType',start=start,fmt=fmt)
     # generated section order, before cols/docGrid
     target=next((v for v in s._sectPr if v.tag in (W+'cols',W+'docGrid')),None)
     if target is not None:s._sectPr.insert(s._sectPr.index(target),num)
     else:s._sectPr.append(num)
     s.footer.is_linked_to_previous=False;p=s.footer.paragraphs[0]._p
     field(p,' PAGE '+('\\* ROMAN ' if fmt=='upperRoman' else ''), start)
    configure(doc.sections[0])
    doc.add_paragraph('Synthetic cover 11')
    add_section('7','upperRoman')
    heading(doc,texts[0],names[0],1)
    doc.add_paragraph('Synthetic context front 37')
    controls=[('HYPERLINK',names[2],'Gamma title manual'),('HYPERLINK',names[2],'Gamma number manual'),('PAGEREF',names[2],'77'),('PAGEREF',names[2],'88'),('PAGEREF',names[0],'XI')]
    for i,(op,target,cache) in enumerate(controls):
     p=doc.add_paragraph('Synthetic control '+str(i)+': ')._p;field(p,code_local(op,target),cache)
    doc.add_page_break();doc.add_paragraph('Table of Contents')
    for i,(name,txt,label) in enumerate(zip(names,texts,folios)):
     p=doc.add_paragraph(style='TOC 1')._p
     if i==0:mark(p,'begin');instruction(p,' TOC \\o "1-9" \\h \\u ');mark(p,'separate')
     mark(p,'begin');instruction(p,code_local('HYPERLINK',name));mark(p,'separate')
     plain(p,txt);run(p,el('tab'));field(p,' PAGEREF '+name+' \\h ',label);mark(p,'end')
     if i==2:mark(p,'end')
    add_section('9','decimal');heading(doc,texts[1],names[1],2);doc.add_paragraph('Synthetic context alpha 41')
    add_section('10','decimal');heading(doc,texts[2],names[2],3);doc.add_paragraph('Synthetic context gamma 61')
    doc.save(a)
    with ZipFile(a) as z:
     inspect_structure(z,for_write=True);root=E.fromstring(z.read(DOC));assert z.testzip() is None
    body=root.find(W+'body')
    for i,(old,newname) in enumerate(zip(names,new)):
     starts=[s for s in body.iter(W+'bookmarkStart') if s.get(W+'name')==old];assert len(starts)==1
     s=starts[0];oldid=s.get(W+'id');end=[t for t in body.iter(W+'bookmarkEnd')if t.get(W+'id')==oldid][0]
     s.set(W+'name',newname);s.set(W+'id',str(50+i));end.set(W+'id',str(50+i))
     # Mark precisely the one generated TOC row using literal full row/result,
     # never replace standalone controls' operands.
     rows=[p for p in body.findall(W+'p') if ''.join(p.itertext()).find(texts[i])!=-1 and any('PAGEREF '+old+' \\h' in (n.text or '') for n in p.iter(W+'instrText'))];assert len(rows)==1
     p=rows[0]; changed=0
     for n in p.iter(W+'instrText'):
      if old in (n.text or ''):n.text=n.text.replace(old,newname);changed+=1
     assert changed==2
    with ZipFile(a) as z,ZipFile(b,'w') as y:
     y.comment=z.comment
     for i in z.infolist():y.writestr(copy(i),E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True) if i.filename==DOC else z.read(i.filename))
    with ZipFile(b) as z:inspect_structure(z,for_write=True);assert z.testzip() is None
    digest=lambda p:sha256(p.read_bytes()).hexdigest()
    r=compare_standalone_targets(a,b,before_sha=digest(a),after_sha=digest(b));assert r['status']=='diagnostic_only'
    assert r['before']['target_status_counts']=={'bound':5}
    assert r['after']['target_status_counts']=={'missing':5}
    assert r['comparison']['formerly_bound_now_missing']==[{'anchor':names[0],'before_bound_count':1,'after_missing_count':1},{'anchor':names[2],'before_bound_count':4,'after_missing_count':4}]
    return a,b
