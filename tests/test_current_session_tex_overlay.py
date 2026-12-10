import hashlib
import json
from pathlib import Path
import shutil
import subprocess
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

    def test_bound_overlay_explicit_metadata_reaches_official_current_session_profile(self):
        if not shutil.which('pandoc'):
            self.skipTest('Pandoc unavailable')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            req, tex, overlay = [root / p for p in ('req.docx', 'source.tex', 'overlay.yaml')]
            doc = Document()
            doc.add_paragraph('正文采用宋体小四。')
            doc.save(req)
            tex.write_text(
                r'\documentclass{report}\title{合成\%甲}\author{占位作者}'
                '\n'
                r'% retired examples: \entitle{Retired Draft} \degreelevel{master}'
                '\n'
                r'\begin{document}\chapter{Example}Demo\end{document}', encoding='utf-8',
            )
            overlay.write_text(
                'metadata:\n  title_en: A Synthetic Thesis\n  student_id: "007-test"\n'
                '  degree_level: doctor\n  submit_date: Not an official date\n'
                'cover:\n  top_lines: [Example University, Doctoral thesis]\n'
                '  info_fields: [{label: Supervisor, value: Not an identity}]\n',
                encoding='utf-8',
            )
            campaign, work = root / 'campaign', root / 'work'
            initialize_campaign(campaign)
            status = prepare_session(req, tex, work, campaign, tex_overlay=overlay)
            self.assertFalse(status['blocked_reasons'])
            manifest = session_context(work)['manifest']
            verify_overlay_binding(session_context(work)['config']['tex_overlay'], manifest)
            profile = json.loads((work / 'thesis-profile.json').read_bytes())
            semantic = json.loads((work / 'semantic-metadata.json').read_bytes())
            self.assertEqual(profile['degree_level'], 'doctor')
            self.assertEqual(profile['student_id'], '007-test')
            self.assertEqual(semantic['title_en'], 'A Synthetic Thesis')
            self.assertEqual(semantic['en_title'], semantic['title_en'])
            self.assertEqual(semantic['title_zh'], r'合成\%甲')
            self.assertEqual(semantic['source_sha256'], hashlib.sha256(tex.read_bytes()).hexdigest())
            proof = {'path': str(overlay.resolve()), 'sha256': hashlib.sha256(overlay.read_bytes()).hexdigest()}
            self.assertEqual(semantic['tex_overlay_metadata']['source'], proof)
            for key in ('degree_level', 'student_id', 'cover_metadata.title_en'):
                self.assertIn(proof['sha256'], profile['provenance']['field_sources'][key])
            pending = {item['field']: item['reason'] for item in profile['pending_metadata']}
            self.assertNotIn('cover_metadata.title_en', pending)
            self.assertNotIn('cover_metadata.student_id', pending)
            self.assertEqual(pending['cover_metadata.completion_date'], 'invalid_source_value')
            self.assertEqual(pending['cover_metadata.supervisor_name'], 'missing_source_value')
            self.assertEqual(pending['degree_category'], 'missing_source_value')
            self.assertEqual(pending['security_level'], 'missing_source_value')
            self.assertNotIn('cover_metadata', profile)
            self.assertFalse((work / 'not-generated.docx').exists())

    def test_semantic_overlay_refuses_stale_bytes_and_conflicting_explicit_title(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tex, overlay, output = [root / p for p in ('source.tex', 'overlay.yaml', 'metadata.json')]
            tex.write_text(r'\documentclass{report}\entitle{Original Explicit Title}'
                           r'\begin{document}Demo\end{document}', encoding='utf-8')
            overlay.write_text('metadata:\n  title_en: Original Explicit Title\n', encoding='utf-8')
            old_sha = hashlib.sha256(overlay.read_bytes()).hexdigest()
            overlay.write_text('metadata:\n  title_en: A Different Title\n', encoding='utf-8')
            actual_sha = hashlib.sha256(overlay.read_bytes()).hexdigest()
            command = [sys.executable, str(ROOT / 'scripts/extract_semantic_metadata.py'),
                       str(tex), str(output), '--tex-overlay', str(overlay), '--tex-overlay-sha256']
            for proof, expected in ((old_sha, 'pinned TeX overlay digest mismatch'),
                                    (actual_sha, 'conflicting explicit TeX/overlay metadata: title_en')):
                with self.subTest(expected=expected):
                    failed = subprocess.run(command + [proof], capture_output=True, text=True)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn(expected, failed.stderr)
                    self.assertFalse(output.exists())

    def test_docx_cannot_take_a_tex_overlay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            overlay = root / 'overlay.yaml'
            overlay.write_text('{}\n')
            campaign = root / 'campaign'
            initialize_campaign(campaign)
            with self.assertRaisesRegex(ValueError, 'TeX overlay requires TeX input'):
                prepare_session(root/'req.docx', root/'source.docx', root/'work', campaign, tex_overlay=overlay)
