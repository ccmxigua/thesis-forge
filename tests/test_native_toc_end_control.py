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
  d.save(p);return Document(p)
 def test_exact_end_control(self):
  with TemporaryDirectory() as t:
   rows,_=source_rows(self.fixture(Path(t)));self.assertEqual([(r['title'],r['cached_folio']) for r in rows],[('Afterword','12')])
 def test_unrelated_or_mixed_controls_still_hold(self):
  for kind in ['extra-empty','separate-control','styled-row','mixed','mixed-row','plain-target','bare-control','ambiguous-style']:
   with self.subTest(kind=kind),TemporaryDirectory() as t:
    with self.assertRaises(ValueError):source_rows(self.fixture(Path(t),kind))
