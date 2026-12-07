from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from current_session import inspect_session, prepare_session, session_context, verify_overlay_binding
from validation_budget import initialize_campaign


class CurrentSessionTexOverlayTests(unittest.TestCase):
    def test_pinned_overlay_runs_real_prepare_without_consuming_candidate(self):
        if not shutil.which('pandoc'):
            self.skipTest('Pandoc unavailable')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            req = root / 'req.docx'
            doc = Document()
            doc.add_paragraph('正文采用宋体小四。')
            doc.save(req)
            tex = root / 'source.tex'
            tex.write_text(r'\documentclass{report}\begin{document}\chapter{Example}Demo\end{document}')
            overlay = root / 'overlay.yaml'
            overlay.write_text('cover:\n  top_lines: [Example University, Doctoral thesis]\n')
            campaign = root / 'campaign'
            initialize_campaign(campaign)
            work = root / 'work'
            status = prepare_session(req, tex, work, campaign, tex_overlay=overlay)
            self.assertFalse(status['blocked_reasons'])
            self.assertFalse((work / 'not-generated.docx').exists())
            ctx = session_context(work)
            self.assertEqual(ctx['config']['schema_version'], 'thesis-current-session/v4')
            verify_overlay_binding(ctx['config']['tex_overlay'], ctx['manifest'])
            linked = Document(work / 'source-conversion' / 'source.docx')
            self.assertEqual([p.text for p in linked.paragraphs if p.text.strip()][:2],
                             ['Example University', 'Doctoral thesis'])
            overlay.write_text('cover:\n  top_lines: [Substituted University]\n')
            self.assertIn('tex_overlay_changed_or_unbound', inspect_session(work)['blocked_reasons'])

    def test_docx_cannot_take_a_tex_overlay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            overlay = root / 'overlay.yaml'
            overlay.write_text('{}\n')
            campaign = root / 'campaign'
            initialize_campaign(campaign)
            with self.assertRaisesRegex(ValueError, 'TeX overlay requires TeX input'):
                prepare_session(root/'req.docx', root/'source.docx', root/'work', campaign, tex_overlay=overlay)
