import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from postprocess_docx import _EXPLICIT_COVER_BOUNDARY, remove_writer_prelude_for_explicit_cover

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def paragraph(body, style, text):
    p = ET.SubElement(body, W + 'p')
    ET.SubElement(ET.SubElement(p, W + 'pPr'), W + 'pStyle', {W + 'val': style})
    ET.SubElement(ET.SubElement(p, W + 'r'), W + 't').text = text
    return p


class ExplicitOuterCoverTests(unittest.TestCase):
    def test_real_writer_with_and_without_configured_cover(self):
        if not shutil.which('pandoc'):
            self.skipTest('Pandoc unavailable')
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tex = d / 'input.tex'
            tex.write_text(r'''\documentclass{report}
\title{Preserved metadata title}
\author{Preserved author}
\begin{document}
\chapter{Main chapter}
Body line.
\end{document}
''')
            observed = []
            for name, lines in (('with', '[Example University, Doctoral thesis]'), ('without', '[]')):
                cfg = d / f'{name}.yaml'
                cfg.write_text(f'cover:\n  top_lines: {lines}\n')
                out = d / f'{name}.docx'
                subprocess.run(['bash', str(ROOT / 'convert.sh'), str(tex), str(out), '--config', str(cfg)],
                    check=True, capture_output=True, env={**os.environ, 'PYTHON': sys.executable})
                doc = Document(out)
                self.assertEqual(doc.core_properties.title, 'Preserved metadata title')
                self.assertEqual(doc.core_properties.author, 'Preserved author')
                self.assertNotIn(_EXPLICIT_COVER_BOUNDARY, '\n'.join(p.text for p in doc.paragraphs))
                rows = [(p.text, p.style.name) for p in doc.paragraphs if p.text.strip()]
                self.assertIn('Body line.', [text for text, _ in rows])
                observed.append(rows)
            self.assertEqual(observed[0][:2], [('Example University', 'Cover Top Line'), ('Doctoral thesis', 'Cover Top Line')])
            self.assertEqual(observed[1][0], ('Preserved metadata title', 'Title'))

    def test_refuses_real_objects_before_boundary(self):
        for collision in ('Normal', 'bookmarked_title', 'duplicate'):
            with self.subTest(collision=collision):
                body = ET.Element(W + 'body')
                before = paragraph(body, 'Normal' if collision == 'Normal' else 'Title', 'Keep me')
                if collision == 'bookmarked_title':
                    ET.SubElement(before, W + 'bookmarkStart', {W + 'id': '1', W + 'name': 'stay'})
                paragraph(body, 'Normal', _EXPLICIT_COVER_BOUNDARY)
                if collision == 'duplicate':
                    paragraph(body, 'Normal', _EXPLICIT_COVER_BOUNDARY)
                paragraph(body, 'CoverTopLine', 'University')
                previous = ET.tostring(body)
                with self.assertRaises(ValueError):
                    remove_writer_prelude_for_explicit_cover(body)
                self.assertEqual(ET.tostring(body), previous)

    def test_preserves_author_roles_after_cover_and_handles_multiple_writers(self):
        body = ET.Element(W + 'body')
        paragraph(body, 'Title', 'writer-emitted title')
        paragraph(body, 'Author', 'Writer A')
        paragraph(body, 'Author', 'Writer B')
        paragraph(body, 'Normal', _EXPLICIT_COVER_BOUNDARY)
        cover = paragraph(body, 'CoverTopLine', 'University')
        body_title = paragraph(body, 'Title', 'Authored title text')
        self.assertEqual(remove_writer_prelude_for_explicit_cover(body), 3)
        self.assertEqual(list(body), [cover, body_title])
