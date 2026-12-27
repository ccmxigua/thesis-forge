import tempfile,unittest
from pathlib import Path
from docx import Document
from docx.enum.section import WD_SECTION_START
from tests.test_native_toc_folio_gate import field,node
from scripts.native_source_cache_diagnostic import inspect_cached_headers
class DiagnosticTests(unittest.TestCase):
 def fixture(self,root,*,simple=False,cache='错误！未定义样式。',prefix='',wrong_style=False):
  path=root/'anon.docx';d=Document();d.add_paragraph('Anonymous cover');s=d.add_section(WD_SECTION_START.NEW_PAGE);d.add_heading('Chapter A',1);s.header.is_linked_to_previous=False;p=s.header.paragraphs[0];p.add_run(prefix) if prefix else None
  code=' STYLEREF "Heading 2" ' if wrong_style else ' STYLEREF "Heading 1" '
  if simple:
   f=node('fldSimple',instr=code);r=node('r');t=node('t');t.text=cache;r.append(t);f.append(r);p._p.append(f)
  else:field(p,code,cache)
  d.save(path);return path
 def test_errors_and_mismatch(self):
  for simple,cache,want in [(False,'错误！未定义样式。','recognized_field_error_cache'),(True,'Error! No text of specified style in document.','recognized_field_error_cache'),(False,'Old title','section_start_heading_cache_differs'),(True,'Chapter A','section_start_heading_cache_matches')]:
   with self.subTest(cache=cache),tempfile.TemporaryDirectory() as t:
    p=self.fixture(Path(t),simple=simple,cache=cache);original=p.read_bytes();q=inspect_cached_headers(p);self.assertEqual(q['observations'][0]['classification'],want);self.assertFalse(q['native_verified']);self.assertFalse(q['submission_ready']);self.assertEqual(p.read_bytes(),original)
 def test_prefix_and_unmatched_style(self):
  with tempfile.TemporaryDirectory() as t:
   p=self.fixture(Path(t),cache='Chapter A',prefix='错误！未定义样式。');q=inspect_cached_headers(p);self.assertEqual(q['observations'][0]['classification'],'section_start_heading_cache_matches')
  with tempfile.TemporaryDirectory() as t:
   p=self.fixture(Path(t),cache='Other',wrong_style=True);q=inspect_cached_headers(p);self.assertEqual(q['observations'][0]['classification'],'cache_observed_no_section_start_binding')

 def test_malformed_package_or_field_holds(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'bad.docx';p.write_bytes(b'not a zip');q=inspect_cached_headers(p);self.assertEqual(q['status'],'hold');self.assertFalse(q['native_verified'])
  with tempfile.TemporaryDirectory() as t:
   p=self.fixture(Path(t));d=Document(p);header=d.sections[1].header.paragraphs[0];header._p.remove(header.runs[-1]._r);d.save(p);q=inspect_cached_headers(p);self.assertEqual(q['status'],'hold');self.assertFalse(q['submission_ready'])
