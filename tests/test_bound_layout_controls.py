"""Regression checks for paragraph tab stops and reproducible review packages."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.shared import Pt

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from toc_style_contract import bound_complex_toc_scope
from tests.test_toc_refresh_pipeline import field


class PortableScriptTests(unittest.TestCase):
    def test_distributed_scripts_do_not_embed_a_personal_home_directory(self):
        # Inspect bytes in the actual archive. Never import maintenance scripts.
        import re
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        from skill_bundle import build_bundle

        home = re.compile(rb'(?:/(?:Users|home)/|[A-Za-z]:[\\/]Users[\\/])[^/\\\s\'"]+[\\/]')
        with TemporaryDirectory() as folder:
            archive = Path(folder) / 'portable.zip'
            config = build_bundle(SCRIPTS.parent, archive)['manifest']
            with ZipFile(archive) as package:
                scripts = [p for p in package.namelist() if p.startswith('scripts/') and p.endswith('.py')]
                self.assertTrue(scripts)
                self.assertTrue(set(config['entrypoints'].values()).issubset(package.namelist()))
                self.assertEqual([], [p for p in scripts if home.search(package.read(p))])


class StyleOrderTests(unittest.TestCase):
    def test_review_styles_are_byte_stable_across_processes(self):
        program = """
from docx import Document
from io import BytesIO
from zipfile import ZipFile
from hashlib import sha256
from manual_review_display import ensure_manual_review_styles
d = Document()
d.add_paragraph('Review')
ensure_manual_review_styles(d)
buf = BytesIO()
d.save(buf)
assert 'Thesis Manual Review' in d.styles and 'Thesis Manual Review Placeholder' in d.styles
print(sha256(ZipFile(buf).read('word/styles.xml')).hexdigest())
"""
        hashes = {
            subprocess.check_output(
                [sys.executable, "-B", "-c", program], cwd=SCRIPTS,
                env={**os.environ, "PYTHONHASHSEED": str(seed)}, timeout=40,
            ) for seed in (1, 2, 3)
        }
        self.assertEqual(1, len(hashes))


class TocTabScopeTests(unittest.TestCase):
    def test_layout_stops_are_not_visible_field_content(self):
        for width, align, leader in (
            (288, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS),
            (335, WD_TAB_ALIGNMENT.CENTER, WD_TAB_LEADER.SPACES),
            (296, WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.DASHES),
        ):
            with self.subTest(width=width):
                doc = Document()
                p = doc.add_paragraph()
                p.paragraph_format.tab_stops.add_tab_stop(Pt(width), align, leader)
                field(p, ' TOC \\o "1-3" \\h ', 'Chapter\t21')
                before = doc._element.xml
                scope, incomplete = bound_complex_toc_scope(doc, {"TOC"})
                self.assertEqual(scope, {p._p})
                self.assertFalse(incomplete)
                self.assertEqual(before, doc._element.xml)

    def test_layout_stop_cannot_authorize_visible_or_malformed_content(self):
        for variant in ("outside", "misplaced", "nested", "missing_position", "duplicate"):
            with self.subTest(variant=variant):
                doc = Document()
                p = doc.add_paragraph()
                p.paragraph_format.tab_stops.add_tab_stop(Pt(300))
                tabs = p._p.xpath("w:pPr/w:tabs")[0]
                if variant == "outside":
                    p.add_run().add_tab()
                elif variant == "misplaced":
                    p._p.append(OxmlElement("w:tab"))
                elif variant == "nested":
                    p.add_run()._r.append(tabs)
                elif variant == "missing_position":
                    tabs[0].attrib.clear()
                else:
                    p._p.get_or_add_pPr().append(OxmlElement("w:tabs"))
                field(p, ' TOC ', 'Chapter\t19')
                before = doc._element.xml
                self.assertTrue(bound_complex_toc_scope(doc, {"TOC"})[1])
                self.assertEqual(before, doc._element.xml)
