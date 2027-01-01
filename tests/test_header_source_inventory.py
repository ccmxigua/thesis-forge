"""A saved section boundary and a visible chapter anchor serve different purposes."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from native_source_cache_diagnostic import inspect_cached_headers
from native_toc_folio_gate import section_map
from settings_property_order import check_settings_protection, plan_settings
from tests.test_native_toc_folio_gate import node, field


def install(story, title):
    story.is_linked_to_previous = False
    field(story.paragraphs[0], ' STYLEREF 1 ', title)


def inspect(d):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'private.docx'
        d.save(path)
        before = path.read_bytes()
        report = inspect_cached_headers(path)
        assert before == path.read_bytes()
        return report


def sample(*, leading=True, styled_end=True, continuous=False):
    d = Document()
    if leading:
        p = d.add_paragraph()
        p.paragraph_format.tab_stops.add_tab_stop(Pt(240))
        p.add_run().font.size = Pt(11)
    d.add_paragraph('Cover marker')
    d.add_section(WD_SECTION_START.NEW_PAGE)
    d.add_heading('Earlier chapter', 1)
    d.add_paragraph('Earlier body')
    d.add_section(WD_SECTION_START.CONTINUOUS if continuous else WD_SECTION_START.NEW_PAGE)
    end = d.paragraphs[-1]
    if styled_end:
        end.style = 'Heading 1'
    d.add_heading('Later chapter', 1)
    d.add_paragraph('Later body')
    install(d.sections[1].header, 'Earlier chapter')
    install(d.sections[2].header, 'Later chapter')
    return d, end


class HeaderSourceTests(unittest.TestCase):
    def test_both_empty_sources_reported_without_promoting_a_cached_title(self):
        d, boundary = sample()
        report = inspect(d)
        self.assertEqual(report['status'], 'diagnostic_only')
        self.assertFalse(report['native_verified'] or report['submission_ready'] or report['native_live_update_pass'])
        summary = report['source_inventory']
        self.assertEqual('hold', summary['strict_source_status'])
        self.assertEqual('styleref_source_title_missing', summary['strict_source_issue'])
        failures = [(r['section'], r['scope'], r['ends_section']) for r in summary['empty_sources']]
        self.assertEqual([(1, 'section_anchor', False), (2, 'selected_style', True)], failures)
        self.assertEqual(summary['empty_sources'][1]['source_xpath'], boundary._p.getroottree().getpath(boundary._p))
        self.assertEqual([s['end_kind'] for s in summary['sections']],
                         ['paragraph_sectPr', 'paragraph_sectPr', 'body_sectPr'])
        self.assertEqual(summary['sections'][0]['plain_leading_blanks'], 1)
        self.assertTrue(summary['sections'][0]['first_text_xpath'].endswith('w:p[2]'))
        self.assertTrue(summary['sections'][2]['first_text_xpath'].endswith('w:p[7]'))
        self.assertTrue(all(r['first_rendered_page'] is None for r in summary['sections']))
        self.assertEqual(2, len(report['observations']))
        self.assertEqual('Later chapter', report['observations'][1]['section_start_heading_candidate'])

    def test_blank_boundary_belongs_only_to_its_ending_section(self):
        for leading, styled in ((False, False), (True, False), (False, True)):
            with self.subTest(leading=leading, styled=styled):
                d, boundary = sample(leading=leading, styled_end=styled)
                self.assertEqual(section_map(d)[boundary._p], 1)
                self.assertEqual(section_map(d)[d.paragraphs[-2]._p], 2)
                report = inspect(d)['source_inventory']
                self.assertEqual(len(report['empty_sources']), int(leading)+int(styled))
                self.assertEqual(report['strict_source_status'], 'hold' if leading or styled else 'source_bound')
                self.assertIsNone(report['sections'][-1]['first_rendered_page'])

    def test_ordinary_leading_blank_and_nonempty_layout_controls(self):
        for kind in ('plain', 'page_break', 'tab', 'heading', 'derived', 'drawing', 'numbered', 'hidden'):
            with self.subTest(kind=kind):
                d, _ = sample(leading=False, styled_end=False)
                p = d.paragraphs[-2].insert_paragraph_before()
                if kind == 'page_break':
                    p.paragraph_format.page_break_before = True
                elif kind == 'tab':
                    p.add_run().add_tab()
                elif kind == 'heading':
                    p.style = 'Heading 1'
                elif kind == 'derived':
                    style = d.styles.add_style('Derived title', WD_STYLE_TYPE.PARAGRAPH)
                    style.base_style = d.styles['Heading 1']
                    p.style = style
                elif kind == 'drawing':
                    p.add_run()._r.append(node('drawing'))
                elif kind == 'hidden':
                    p.add_run().font.hidden = True
                elif kind == 'numbered':
                    p._p.get_or_add_pPr().append(node('numPr'))
                r = inspect(d)
                observation = r['observations'][-1]
                self.assertEqual(observation['section_start_heading_candidate'],
                                 'Later chapter' if kind == 'plain' else None)
                self.assertEqual(r['source_inventory']['strict_source_status'], 'hold')

    def test_first_even_and_default_inherit_only_from_their_own_chain(self):
        d, _ = sample(leading=False, styled_end=False)
        d.settings.odd_and_even_pages_header_footer = True
        prior, last = d.sections[1:]
        prior.different_first_page_header_footer = False
        last.different_first_page_header_footer = True
        install(prior.first_page_header, 'First story')
        install(prior.even_page_header, 'Even story')
        last.header.is_linked_to_previous = True
        install(last.even_page_header, 'Local even story')
        report = inspect(d)
        rows = report['source_inventory']['sections']
        self.assertFalse(rows[1]['header_slots']['first']['enabled'])
        self.assertTrue(rows[2]['header_slots']['first']['enabled'])
        self.assertEqual([rows[2]['header_slots'][v]['declared_section'] for v in ('default','first','even')], [2,2,3])
        self.assertEqual([rows[2]['header_slots'][v]['binding'] for v in ('default','first','even')],
                         ['inherited','inherited','direct'])
        self.assertEqual(len({r['part'] for r in rows[2]['header_slots'].values()}), 3)
        self.assertEqual({r['variant']:r['cached_result'] for r in report['observations'] if r['section']==3},
                         {'default':'Earlier chapter','first':'First story','even':'Local even story'})

    def test_continuous_sections_and_unproved_builtin_ids_are_not_evidence(self):
        for kind in ('continuous', 'noncanonical'):
            with self.subTest(kind=kind):
                d, _ = sample(leading=False, styled_end=False, continuous=kind=='continuous')
                if kind == 'noncanonical':
                    d.styles['Heading 1'].element.set(qn('w:styleId'), 'NumericAlias')
                    for n in d._element.body.xpath('.//w:pStyle[@w:val="Heading1"]'):
                        n.set(qn('w:val'), 'NumericAlias')
                r = inspect(d)
                inventory = r['source_inventory']
                self.assertFalse(r['native_verified'] or r['submission_ready'])
                self.assertIsNone(inventory['sections'][-1]['first_rendered_page'])
                if kind == 'continuous':
                    self.assertEqual('styleref_section_boundary_unsupported', inventory['strict_source_issue'])
                    self.assertIsNone(r['observations'][-1]['section_start_heading_candidate'])
                else:
                    self.assertEqual(inventory['required_heading1_issue'], 'styleref_required_style_identity_unresolved')

    def test_malformed_section_and_activation_are_rejected(self):
        for kind in ('terminal_order', 'multiple_even', 'nested_first', 'missing_end', 'bad_ref'):
            with self.subTest(kind=kind):
                d, _ = sample(leading=False, styled_end=False)
                if kind == 'terminal_order':
                    d._element.body.append(node('p'))
                elif kind == 'multiple_even':
                    d.settings.element.extend([node('evenAndOddHeaders'),node('evenAndOddHeaders',val='0')])
                elif kind == 'nested_first':
                    container = node('sectPrChange')
                    container.append(node('titlePg'))
                    d.sections[-1]._sectPr.append(container)
                elif kind == 'bad_ref':
                    container = node('sectPrChange')
                    container.append(node('headerReference',type='first'))
                    d.sections[-1]._sectPr.append(container)
                else:
                    d._element.body.remove(d._element.body[-1])
                result = inspect(d)
                self.assertEqual('hold', result['status'])
                self.assertFalse(result['native_verified'])

    def test_settings_protection_markers_stay_fail_closed(self):
        for marker in ('documentProtection', 'writeProtection'):
            for enforcement in (None, '0', '1', 'false', 'true', 'off', 'unknown'):
                with self.subTest(marker=marker, enforcement=enforcement):
                    d = Document()
                    root = d.settings.element
                    root.insert(0, node(marker, **({} if enforcement is None else {'enforcement': enforcement})))
                    before = root.xml
                    with self.assertRaisesRegex(ValueError, 'settings_protected'):
                        check_settings_protection(root)
                    flag = node('updateFields', val='true')
                    with self.assertRaisesRegex(ValueError, 'settings_protected'):
                        plan_settings(root, {flag.tag: flag})
                    self.assertEqual(before, root.xml)
