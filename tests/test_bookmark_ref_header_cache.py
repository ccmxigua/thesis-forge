from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from hashlib import sha256
from zipfile import ZipFile
from docx import Document
from docx.oxml.ns import qn
from tests.test_word_web_header_cache_refresh import edit_fixture
from tests.test_native_toc_folio_gate import node
from scripts.bookmark_ref_header_cache import prepare_candidate

def fixture(root,kind='ok',complex=False):
 p=edit_fixture(root,complex_header=complex);d=Document(p)
 for j,sec in enumerate(d.sections[-2:],3):
  h=sec.header.paragraphs[0]._p;nodes=h.xpath('.//w:instrText') if complex else h.xpath('.//w:fldSimple');f=nodes[0];code=' REF StableHeading'+str(j)+' '
  if complex:f.text=code
  else:f.set(qn('w:instr'),code)
  title=[x for x in d.paragraphs if x.text==('First heading' if j==3 else 'Second heading revised')][0];start=node('bookmarkStart',name='StableHeading'+str(j),id=str(100+j));end=node('bookmarkEnd',id=str(100+j));title._p.insert(1,start);title._p.append(end)
  if j==4 and kind=='partial':title._p.remove(start);title._p.insert(2,start)
  if j==4 and kind=='missing':title._p.remove(end)
  if j==4 and kind=='duplicate':title._p.append(node('bookmarkStart',name='StableHeading4',id='999'));title._p.append(node('bookmarkEnd',id='999'))
 if kind=='protection':d.settings.element.append(node('documentProtection',enforcement='0'))
 if kind=='extra':d.add_heading('Other heading',1)
 if kind=='shared':d.sections[-1]._sectPr.xpath('./w:headerReference')[0].set(qn('r:id'),d.sections[-2]._sectPr.xpath('./w:headerReference')[0].get(qn('r:id')))
 d.save(p);return p

def run(p,out,**kw):
 args=dict(expected_sha=sha256(p.read_bytes()).hexdigest(),bindings={3:'StableHeading3',4:'StableHeading4'},expected_stale=[4]);args.update(kw);return prepare_candidate(p,out,**args)
class RefTests(TestCase):
 def test_exact_simple_and_complex(self):
  for complex in [False,True]:
   with self.subTest(complex=complex),TemporaryDirectory() as t:
    root=Path(t);p=fixture(root,complex=complex);out=root/'new.docx';before=p.read_bytes();q=run(p,out);self.assertEqual(q['status'],'candidate_requires_native_review',q);self.assertFalse(q['native_verified']);self.assertEqual(before,p.read_bytes());
    with ZipFile(p) as a,ZipFile(out) as b:self.assertEqual([n for n in a.namelist() if a.read(n)!=b.read(n)],q['changed_parts']);self.assertEqual(len(q['changed_parts']),1)
    d=Document(out);self.assertEqual(''.join(d.sections[-1].header.paragraphs[0]._p.xpath('.//w:t/text()')),'Second heading revised')
 def test_reject_scope_and_protection(self):
  for kind in ['partial','missing','duplicate','protection','extra','shared']:
   with self.subTest(kind=kind),TemporaryDirectory() as t:
    root=Path(t);p=fixture(root,kind);out=root/'new.docx';q=run(p,out);self.assertEqual(q['status'],'hold',q);self.assertFalse(out.exists())
 def test_wrong_exact_bindings_hash_and_no_overwrite(self):
  for kw in [dict(expected_sha='0'*64),dict(bindings={3:'StableHeading4',4:'StableHeading3'}),dict(expected_stale=[3])]:
   with self.subTest(kw=kw),TemporaryDirectory() as t:
    root=Path(t);p=fixture(root);out=root/'new.docx';self.assertEqual(run(p,out,**kw)['status'],'hold');self.assertFalse(out.exists())
  with TemporaryDirectory() as t:
   root=Path(t);p=fixture(root);out=root/'new.docx';out.write_bytes(b'KEEP');self.assertEqual(run(p,out)['status'],'hold');self.assertEqual(out.read_bytes(),b'KEEP')
