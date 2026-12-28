"""Anonymous Word-like normalized field-end control, never native evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from tests.test_native_toc_folio_gate import docfile,node
from scripts.native_toc_folio_gate import source_rows

class EndControlTests(TestCase):
 def fixture(self,root,kind='ok'):
  p=root/'a.docx';docfile(p);d=Document(p);style=d.styles.add_style('TOC 1',WD_STYLE_TYPE.PARAGRAPH)
  row=d.paragraphs[2];from docx.shared import Inches
  from docx.enum.text import WD_TAB_ALIGNMENT,WD_TAB_LEADER
  row.paragraph_format.tab_stops.add_tab_stop(Inches(6),WD_TAB_ALIGNMENT.RIGHT,WD_TAB_LEADER.DOTS)
  end=row.runs[-1]._r;term=d.add_paragraph(style=style);row._p.addnext(term._p);term._p.append(end)
  if kind=='extra-empty':empty=d.add_paragraph(style=style);term._p.addnext(empty._p)
  elif kind=='separate-control':term._p.remove(end);other=d.add_paragraph();term._p.addnext(other._p);other._p.append(end)
  elif kind=='styled-row':row.style=style
  elif kind=='mixed':term.add_run('unexpected')
  elif kind=='mixed-row':row.add_run('x')
  elif kind=='plain-target':d.paragraphs[-1].style=d.styles['Normal']
  elif kind=='bare-control':term.add_run()
  elif kind=='ambiguous-style':s=d.styles.add_style('TOC1',WD_STYLE_TYPE.PARAGRAPH);s._element.set(qn('w:styleId'),'CustomOther')
  elif kind.startswith('endtab-'):
   from docx.shared import Twips
   sec=d.sections[0];width=sec.page_width.twips-sec.left_margin.twips-sec.right_margin.twips
   term.paragraph_format.tab_stops.add_tab_stop(Twips(width-(20 if kind=='endtab-wrong' else 0)),
      WD_TAB_ALIGNMENT.LEFT if kind=='endtab-left' else WD_TAB_ALIGNMENT.RIGHT,
      WD_TAB_LEADER.SPACES if kind=='endtab-no-dot' else WD_TAB_LEADER.DOTS)
   if kind=='endtab-double':term.paragraph_format.tab_stops.add_tab_stop(Twips(width-40),WD_TAB_ALIGNMENT.RIGHT,WD_TAB_LEADER.DOTS)
   elif kind=='endtab-mixed':term.add_run('unexpected')
   elif kind=='endtab-empty-run':term.add_run()
   elif kind=='endtab-extra-attribute':term._p.xpath('./w:pPr/w:tabs/w:tab')[0].set(qn('w:unknown'),'1')
   elif kind=='endtab-gutter':sec.gutter=Twips(20)
   elif kind=='endtab-multi-column':sec._sectPr.xpath('./w:cols')[0].set(qn('w:num'),'2')
   elif kind=='endtab-mirror':d.settings.element.append(node('mirrorMargins'))
   elif kind=='endtab-bookfold':d.settings.element.append(node('bookFoldPrinting'))
   elif kind=='endtab-tail':term._p.xpath('./w:pPr/w:tabs')[0].tail='unexpected'
   elif kind=='endtab-unknown-property':term._p.find(qn('w:pPr')).append(node('keepNext'))
  d.save(p);return Document(p)
 def test_exact_end_control(self):
  with TemporaryDirectory() as t:
   rows,_=source_rows(self.fixture(Path(t)));self.assertEqual([(r['title'],r['cached_folio']) for r in rows],[('Afterword','12')])
 def test_unrelated_or_mixed_controls_still_hold(self):
  for kind in ['extra-empty','separate-control','styled-row','mixed','mixed-row','plain-target','bare-control','ambiguous-style']:
   with self.subTest(kind=kind),TemporaryDirectory() as t:
    with self.assertRaises(ValueError):source_rows(self.fixture(Path(t),kind))

 def test_exact_empty_outer_end_with_right_edge_dot_tab(self):
  with TemporaryDirectory() as t:
   rows,_=source_rows(self.fixture(Path(t),'endtab-ok'));self.assertEqual([(r['title'],r['cached_folio']) for r in rows],[('Afterword','12')])
 def test_outer_end_tab_negative_shapes_remain_hold(self):
  for kind in ['wrong','left','no-dot','double','mixed','empty-run','extra-attribute','gutter','multi-column','mirror','unknown-property','bookfold','tail']:
   with self.subTest(kind=kind),TemporaryDirectory() as t:
    with self.assertRaises(ValueError):source_rows(self.fixture(Path(t),'endtab-'+kind))

class SharedScopeAnchorTests(TestCase):
 def anchor(self,kind):
  import fitz
  from scripts.native_toc_folio_gate import unique_scope_anchor
  with fitz.open() as pdf:
   page=pdf.new_page(width=612,height=792)
   text='Chapter Alpha anchor\nFollowing body line'
   if kind=='suffix':text='Chapter Alpha anchor extra\nFollowing body line'
   if kind=='prefix':text='extra Chapter Alpha anchor\nFollowing body line'
   point=(72,140) if kind!='outside-body' else (72,35)
   page.insert_text(point,text,render_mode=3 if kind=='hidden' else 0, rotate=90 if kind=='rotated' else 0)
   if kind=='duplicate':page.insert_text((72,300),'Chapter Alpha anchor')
   # The primary positive intentionally has the two complete lines in one
   # extracted block; a single line does not exercise the new scope.
   if kind=='ok':
    blocks=page.get_text('dict')['blocks']
    self.assertTrue(any(len(b.get('lines',[]))==2 for b in blocks),blocks)
   anchor=dict(title='Chapter Alpha anchor',section_index=0,source_xpath='/anonymous/p',kind='structural_heading')
   contracts=[dict(page_size_pt=[612,792],top_margin_pt=72,bottom_margin_pt=72)]
   return unique_scope_anchor(pdf,anchor,contracts)
 def test_exact_complete_visible_heading_in_shared_block(self):
  result=self.anchor('ok');self.assertEqual(result['physical_page'],1);self.assertEqual(result['title'],'Chapter Alpha anchor')
 def test_shared_block_does_not_turn_substring_duplicate_hidden_or_wrong_position_into_target(self):
  for kind in ['suffix','prefix','duplicate','hidden','outside-body','rotated']:
   with self.subTest(kind=kind):
    with self.assertRaises(ValueError):self.anchor(kind)
