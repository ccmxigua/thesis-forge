"""Saved display formatting, independent of native rebuilds or click claims."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import sys
import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from apply_format_spec import _capture_role_instance_targets, _resolve_role_instance_targets
from toc_refresh import request_toc_refresh
from visible_instance_format import collect_visible_instance_format
from tests.test_native_toc_folio_gate import field, node
from tests.test_bound_spacing import receipts, set_spacing, spacing


def example(levels=(1, 2, 3, 1), *, own_end=True, lang='TOC', multiple=1.5):
    d = Document()
    d.styles['Normal'].paragraph_format.line_spacing = Pt(20)
    base = d.styles.add_style('Index base', WD_STYLE_TYPE.PARAGRAPH)
    base.paragraph_format.line_spacing = multiple
    styles = {}
    for i in sorted(set(levels)):
        st = d.styles.add_style(f'{lang} {i}', WD_STYLE_TYPE.PARAGRAPH, builtin=True)
        st.base_style = base
        styles[i] = st
    title = d.add_paragraph('Contents')
    title.paragraph_format.line_spacing = multiple
    rows = []
    for i, level in enumerate(levels):
        p = d.add_paragraph(style=styles[level])
        p.paragraph_format.tab_stops.add_tab_stop(Pt(287))
        if i == 0:
            field(p, f' TOC \\o "1-{max(levels)}" \\h \\z \\u ')
        field(p, f' HYPERLINK \\l "Dest{i}" ')
        p.add_run(f'Unit {i}')
        p.add_run().add_tab()
        field(p, f' PAGEREF Dest{i} \\h ', 'IV' if i == 0 else str(i + 8))
        p.add_run()._r.append(node('fldChar', fldCharType='end'))
        rows.append(p)
    end = d.add_paragraph() if own_end else rows[-1]
    end.add_run()._r.append(node('fldChar', fldCharType='end'))
    for i, level in enumerate(levels):
        p = d.add_heading(f'Unit {i}', level)
        p._p.insert(1, node('bookmarkStart', id=str(8 + i), name=f'Dest{i}'))
        p._p.append(node('bookmarkEnd', id=str(8 + i)))
    return d, title, rows, end


def capture(d, title, rows):
    request_toc_refresh(d, apply=True, request_document_update=False)
    return _capture_role_instance_targets(d, {'toc': [rows[0]], 'toc_title': [title]})


def readback(d, targets):
    buf = BytesIO()
    d.save(buf)
    d = Document(buf)
    before = d._element.xml, d.styles.element.xml
    reading = collect_visible_instance_format(d, _resolve_role_instance_targets(d, targets))
    if before != (d._element.xml, d.styles.element.xml):
        raise AssertionError('format observations mutated the package')
    return reading


def checks(reading, multiple=1.5):
    return receipts('toc', spacing(value=multiple), reading['actual_by_role']['toc'],
                    reading['role_observability'])


class ResultBindingTests(unittest.TestCase):
    def test_exact_serialized_range_retains_all_visible_rows_and_skips_only_controls(self):
        for levels, separate, language, value in (
            ((1, 2, 3, 1), True, 'TOC', 1.5), ((1, 2, 2), False, '目录', 1.0),
            ((1, 1), True, 'TOC', 2.0), ((1, 2, 3, 4), False, 'TOC', 1.25),
        ):
            with self.subTest(levels=levels):
                d, title, rows, _ = example(levels, own_end=separate, lang=language, multiple=value)
                targets = capture(d, title, rows)
                title.insert_paragraph_before('A separate review note')
                reading = readback(d, targets)
                actual = reading['instance_evidence']['toc']
                self.assertEqual(len(actual), len(rows))
                self.assertEqual([item['text'] for item in actual],
                                 [f'Unit {i}' + ('IV' if not i else str(i + 8)) for i in range(len(rows))])
                self.assertEqual([r['toc_result']['level'] for r in targets['toc']], list(levels))
                self.assertEqual(len({r['toc_result']['range_sha256'] for r in targets['toc']}), 1)
                self.assertTrue(all(r['status'] == 'verified' for r in checks(reading, value).values()))
                self.assertEqual(len(reading['instance_evidence']['toc_title']), 1)

    def test_title_requires_the_complete_visible_text_separately_from_saved_entries(self):
        for mode in ('plain', 'styled', 'one_hidden', 'ambiguous', 'blank_only',
                     'nonbreaking', 'duplicate_rpr', 'tracked', 'partially_deleted'):
            with self.subTest(mode=mode):
                d, title, rows, _ = example()
                title.clear()
                title.add_run('   ')
                left = title.add_run('Cont')
                right = title.add_run('ents')
                if mode in ('styled', 'one_hidden', 'ambiguous'):
                    st = d.styles.add_style('Title fragment', WD_STYLE_TYPE.CHARACTER)
                    st.font.bold = True
                    right.style = st
                    if mode == 'one_hidden':
                        st.font.hidden = True
                    elif mode == 'ambiguous':
                        st.delete()
                elif mode in ('blank_only', 'nonbreaking'):
                    left.text = '\u00a0' if mode == 'nonbreaking' else '\u3000'
                    right.text = ' '
                elif mode == 'duplicate_rpr':
                    right._r.get_or_add_rPr()
                    right._r.append(node('rPr'))
                elif mode == 'tracked':
                    right._r.get_or_add_rPr().append(node('rPrChange', id='77'))
                elif mode == 'partially_deleted':
                    deleted = node('del', id='71')
                    right._r.addprevious(deleted)
                    deleted.append(right._r)
                direct = collect_visible_instance_format(d, {'toc_title': [title]})
                saved = readback(d, capture(d, title, rows))
                for result in (direct, saved):
                    record = result['role_observability']['toc_title']
                    for key in ('type', 'value', 'unit'):
                        self.assertEqual(record['paragraph.line_spacing.'+key]['observed'],
                                         mode in ('plain', 'styled'))
                self.assertEqual({c['status'] for c in checks(saved).values()}, {'verified'})

    def test_second_or_third_level_direct_conflict_survives_aggregation(self):
        for index, raw, rule in ((0, '360', 'exact'), (1, '400', 'exact'),
                                 (2, '359', 'auto'), (3, '361', 'auto')):
            with self.subTest(index=index):
                d, title, rows, _ = example()
                set_spacing(rows[index], raw, rule)
                observed = readback(d, capture(d, title, rows))
                self.assertEqual('failed', checks(observed)['value']['status'])
                self.assertEqual(4, len(observed['instance_evidence']['toc']))

    def test_missing_or_unsupported_saved_results_never_grant_complete_evidence(self):
        for bad in ('locked', 'malformed', 'ref_changed', 'bookmark_changed', 'nested_wrong',
                    'outer_content', 'control_tab', 'extra_row', 'unlinked', 'hidden_title',
                    'hidden_folio', 'level_missing', 'style_conflict', 'custom', 'conditional',
                    'empty_title', 'opaque', 'suppressed', 'unproven'):
            with self.subTest(bad=bad):
                d, title, rows, end = example()
                p = rows[1]
                if bad == 'locked':
                    p._p.xpath('.//w:fldChar')[2].set(qn('w:fldLock'), '1')
                elif bad == 'malformed':
                    end.clear()
                elif bad == 'ref_changed':
                    p._p.xpath('.//w:instrText')[-1].text = ' PAGEREF Dest2 \\h '
                elif bad == 'bookmark_changed':
                    d.paragraphs[-3].add_run(' suffix')
                elif bad == 'nested_wrong':
                    p._p.xpath('.//w:instrText')[0].text = ' REF Dest1 '
                elif bad == 'outer_content':
                    end.add_run('unrelated')
                elif bad == 'control_tab':
                    end.add_run().add_tab()
                elif bad == 'extra_row':
                    p.insert_paragraph_before('manual')
                elif bad == 'unlinked':
                    p.insert_paragraph_before(' ')
                elif bad in ('hidden_title', 'hidden_folio', 'empty_title'):
                    text = [r for r in p.runs if r.text.strip()][int(bad == 'hidden_folio')]
                    if bad == 'empty_title':
                        text.text = '  '
                    else:
                        text.font.hidden = True
                elif bad == 'level_missing':
                    rows[2]._p.getparent().remove(rows[2]._p)
                elif bad == 'style_conflict':
                    p.style = rows[2].style
                elif bad == 'custom':
                    p.style.element.set(qn('w:customStyle'), '1')
                elif bad == 'conditional':
                    p._p.append(node('ins'))
                elif bad == 'opaque':
                    p.add_run()._r.append(node('sym'))
                elif bad == 'suppressed':
                    rows[0]._p.xpath('.//w:instrText')[0].text += ' \\n '
                else:
                    rows = [title]
                observed = readback(d, capture(d, title, rows))
                self.assertTrue(all(r['status'] == 'unverified' for r in checks(observed).values()))

    def test_full_interval_rechecked_after_save(self):
        for bad in ('shift', 'marker', 'reorder', 'duplicate', 'insert', 'remove', 'change',
                    'end_changed', 'missing_binding', 'wrong_digest', 'title_retarget'):
            with self.subTest(bad=bad):
                d, title, rows, end = example()
                targets = capture(d, title, rows)
                if bad == 'shift':
                    rows[1].insert_paragraph_before('Additional row')
                elif bad == 'marker':
                    rows[0]._p.xpath('.//w:fldChar')[0].attrib.pop(qn('w:dirty'))
                elif bad == 'reorder':
                    rows[2]._p.addnext(rows[1]._p)
                elif bad == 'duplicate':
                    rows[2]._p.addnext(deepcopy(rows[2]._p))
                elif bad == 'insert':
                    end.insert_paragraph_before()
                elif bad == 'remove':
                    rows[1]._p.getparent().remove(rows[1]._p)
                elif bad == 'change':
                    rows[2].paragraph_format.line_spacing = Pt(18)
                elif bad == 'end_changed':
                    end.paragraph_format.keep_together = True
                elif bad == 'missing_binding':
                    targets['toc'].pop()
                elif bad == 'wrong_digest':
                    targets['toc'][0].setdefault('toc_result', {})['range_sha256'] = '0' * 64
                else:
                    d.paragraphs[-1].add_run(' different')
                observed = readback(d, targets)
                self.assertTrue(all(r['status'] == 'unverified' for r in checks(observed).values()))

    def test_unambiguous_switch_order_does_not_change_saved_format_evidence(self):
        for instruction in (' TOC \\h \\o "1-3" \\u ', ' TOC \\z \\u \\o "1-3" \\h '):
            with self.subTest(code=instruction):
                d, title, rows, _ = example()
                rows[0]._p.xpath('.//w:instrText')[0].text = instruction
                read = readback(d, capture(d, title, rows))
                self.assertTrue(all(r['status'] == 'verified' for r in checks(read).values()))

    def test_repeated_levels_cannot_hide_missing_or_reordered_saved_titles(self):
        for invalid in ('same_depth_omission', 'out_of_order', 'extra_heading',
                        'tab_before_title', 'tab_after_folio', 'hidden_target',
                        'extra_instruction', 'truncated_records', 'duplicate_outline'):
            with self.subTest(invalid=invalid):
                d, title, rows, _ = example()
                if invalid == 'same_depth_omission':
                    rows[-1]._p.getparent().remove(rows[-1]._p)
                elif invalid == 'out_of_order':
                    rows[2]._p.addnext(rows[1]._p)
                elif invalid == 'extra_heading':
                    d.add_heading('Unmapped display title', 2)
                elif invalid in ('tab_before_title', 'tab_after_folio'):
                    tab = rows[1]._p.xpath('w:r/w:tab')[0].getparent()
                    text = rows[1]._p.xpath('w:r/w:t')
                    other = text[int(invalid == 'tab_after_folio')].getparent()
                    if invalid == 'tab_before_title':
                        other.addprevious(tab)
                    else:
                        other.addnext(tab)
                elif invalid == 'hidden_target':
                    d.paragraphs[-1].runs[0].font.hidden = True
                elif invalid == 'extra_instruction':
                    instr = node('instrText')
                    instr.text = 'unowned'
                    rows[1].add_run()._r.append(instr)
                elif invalid == 'duplicate_outline':
                    props = d.paragraphs[-1]._p.get_or_add_pPr()
                    props.extend((node('outlineLvl', val='0'), node('outlineLvl', val='1')))
                targets = capture(d, title, rows)
                if invalid == 'truncated_records':
                    targets['toc'] = targets['toc'][1:2]
                    for t in targets['toc']:
                        t.pop('toc_result', None)
                observed = readback(d, targets)
                self.assertTrue(all(r['status'] == 'unverified' for r in checks(observed).values()))


    def test_cache_cannot_settle_unresolved_style_or_source_authority(self):
        for case in ('unsupported', 'source_conflict', 'template_conflict', 'unknown',
                     'wrong_style', 'missing_level', 'bound', 'no_style_contract'):
            with self.subTest(case=case):
                d, title, rows, end = example()
                request_toc_refresh(d, apply=True, request_document_update=False)
                report = {
                    'status': 'style_definitions_applied',
                    'source_contract': {'status': 'ready', 'rules': {str(i): {} for i in (1, 2, 3)}},
                    'changes': [{'level': i, 'style_id': rows[i-1].style.style_id} for i in (1, 2, 3)],
                }
                if case == 'unsupported':
                    report['status'] = 'unhandled_preserved'
                elif case == 'source_conflict':
                    report['source_contract']['status'] = 'unhandled_preserved'
                elif case == 'template_conflict':
                    report['template_level_contract'] = {'status': 'unhandled_preserved'}
                elif case == 'unknown':
                    report['status'] = 'new_status'
                elif case == 'wrong_style':
                    report['changes'][2]['style_id'] = 'Another'
                elif case == 'missing_level':
                    report['changes'].pop()
                elif case == 'no_style_contract':
                    report = {'status': 'not_required', 'source_contract': {'status': 'not_required'}}
                targets = _capture_role_instance_targets(
                    d, {'toc': [rows[0]], 'toc_title': [title]}, toc_application=report)
                observed = readback(d, targets)
                ok = case in ('bound', 'no_style_contract')
                state = 'verified' if ok else 'unverified'
                self.assertEqual({r['status'] for r in checks(observed).values()}, {state})
                self.assertEqual(len(observed['instance_evidence']['toc_title']), 1)
                binding = report['saved_result_binding']
                self.assertEqual(binding['status'], 'bound' if ok else 'hold')
                self.assertEqual(binding['entry_count'], len(rows) if ok else 0)
                self.assertFalse(binding['native_verified'])


    def test_every_level_keeps_its_target_and_raw_evidence(self):
        d, title, rows, end = example()
        set_spacing(rows[2], '360', 'exact')
        captured = capture(d, title, rows)
        records = readback(d, captured)['instance_evidence']
        self.assertNotIn('toc_result', records['toc_title'][0])
        for i, (entry, target) in enumerate(zip(records['toc'], captured['toc'], strict=True)):
            self.assertEqual(entry['toc_result'], target['toc_result'])
            self.assertEqual(entry['toc_result']['anchor'], 'Dest' + str(i))
            trace = entry['line_spacing_evidence']
            self.assertEqual(trace['line']['value'], '360')
            self.assertEqual(trace['lineRule']['value'], 'exact' if i == 2 else 'auto')
            self.assertEqual(trace['line']['source'], 'direct' if i == 2 else 'style:Indexbase')

    def test_malformed_inner_tabs_and_ambiguous_target_styles_are_unverified(self):
        for case in ('tab_missing_pos', 'invalid_leader', 'extra_tabs', 'hidden_target_style',
                     'repeated_outline', 'two_heading_styles', 'two_parents', 'unknown_heading'):
            with self.subTest(case=case):
                d, title, rows, end = example()
                tabs = rows[1]._p.xpath('w:pPr/w:tabs')[0]
                target = d.paragraphs[-2]
                if case == 'tab_missing_pos':
                    del tabs[0].attrib[qn('w:pos')]
                elif case == 'invalid_leader':
                    tabs[0].set(qn('w:leader'), 'undefined')
                elif case == 'extra_tabs':
                    tabs.getparent().append(deepcopy(tabs))
                elif case == 'hidden_target_style':
                    target.style.font.hidden = True
                elif case == 'repeated_outline':
                    target.style.element.pPr.append(node('outlineLvl', val='1'))
                elif case == 'two_heading_styles':
                    target._p.pPr.append(node('pStyle', val='Normal'))
                elif case == 'two_parents':
                    target.style.element.append(node('basedOn', val='Normal'))
                else:
                    target._p.pPr.pStyle.set(qn('w:val'), 'Missing')
                    target._p.pPr.append(node('outlineLvl', val='2'))
                evidence = readback(d, capture(d, title, rows))
                self.assertEqual({r['status'] for r in checks(evidence).values()}, {'unverified'})


class SerializedTocAuditTests(unittest.TestCase):
    @staticmethod
    def audit(document):
        from submission_audit import audit_docx
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'saved.docx'
            document.save(path)
            before = path.read_bytes()
            report = audit_docx(path)
            assert path.read_bytes() == before
            assert report['submission_ready'] is False
            assert report['dual_native_release']['status'] == 'hold'
            return report

    def test_count_from_bound_visible_fields_not_style_identifiers(self):
        for language, numeric, split, separate in (
            ('目录', True, False, True), ('TOC', True, True, False), ('TOC', False, False, True),
        ):
            with self.subTest(language=language, numeric=numeric, split=split):
                d, _, rows, _ = example(lang=language, own_end=separate)
                if numeric:
                    for n in (1, 2, 3):
                        d.styles[f'{language} {n}'].style_id = str(100 + n)
                    for row, n in zip(rows, (1, 2, 3, 1)):
                        row._p.pPr.pStyle.set(qn('w:val'), str(100 + n))
                if split:
                    first = rows[0]._p.xpath('.//w:instrText')[0]
                    rest = deepcopy(first.getparent())
                    rest[0].text = first.text[3:]
                    first.text = first.text[:3]
                    first.getparent().addnext(rest)
                result = self.audit(d)
                self.assertNotIn('toc_cache_not_visible', {w['code'] for w in result['warnings']})
                self.assertEqual(result['evidence']['field_counts']['TOC'], 1)
                witness = result['evidence']['saved_toc']
                self.assertEqual(witness['status'], 'bound')
                self.assertEqual(witness['cached_toc_entries'], 4)
                self.assertEqual(witness['levels'], {'1': 2, '2': 1, '3': 1})
                self.assertFalse(witness['native_verified'] or witness['page_numbers_verified'])
                self.assertEqual(result['render_validation']['status'], 'not_run')

    def test_a_toc_looking_style_never_guarantees_a_serialized_result(self):
        for case in ('missing', 'broken', 'wrong_ref', 'hidden', 'extra', 'locked', 'untrusted_headings',
                     'wrong_level', 'simple', 'repeated'):
            with self.subTest(case=case):
                d, _, rows, end = example()
                if case == 'missing':
                    for p in rows:
                        p.clear()
                    end.clear()
                    field(rows[0], r' TOC \o "1-3" \h ', '')
                elif case == 'broken':
                    end.clear()
                elif case == 'wrong_ref':
                    rows[2]._p.xpath('.//w:instrText')[-1].text = r' PAGEREF Dest1 \h '
                elif case == 'hidden':
                    next(r for r in rows[1].runs if r.text.strip()).font.hidden = True
                elif case == 'extra':
                    end.add_run('not a directory row')
                elif case == 'locked':
                    rows[0]._p.xpath('.//w:fldChar')[0].set(qn('w:fldLock'), 'true')
                elif case == 'untrusted_headings':
                    d.paragraphs[-1].add_run(' changed')
                elif case == 'wrong_level':
                    rows[2].style = rows[0].style
                elif case == 'simple':
                    for p in [*rows, end]:
                        p.clear()
                    rows[0]._p.append(node('fldSimple', instr=r'TOC \o "1-3" \h'))
                else:
                    field(d.add_paragraph(), r'TOC \o "1-3" \h', 'different')
                result = self.audit(d)
                self.assertIn('toc_cache_not_visible', {w['code'] for w in result['warnings']})
                witness = result['evidence']['saved_toc']
                self.assertEqual(witness['status'], 'unverified')
                self.assertIsNone(witness['cached_toc_entries'])
                self.assertFalse(witness['native_verified'] or witness['page_numbers_verified'])

    def test_hidden_or_ambiguous_linked_characters_never_authenticate_a_result(self):
        for location in ('heading', 'row', 'folio'):
            for mutation in ('normal', 'inherited', 'missing', 'cycle', 'dupe', 'kind',
                             'unresolved', 'default', 'duplicate_props', 'web_hidden'):
                with self.subTest(location=location, mutation=mutation):
                    d, title, rows, _ = example()
                    p = d.paragraphs[-1] if location == 'heading' else rows[-1]
                    run = [r for r in p.runs if r.text.strip()][int(location == 'folio')]
                    base = d.styles.add_style('Indirect text', WD_STYLE_TYPE.CHARACTER)
                    child = d.styles.add_style('Leaf text', WD_STYLE_TYPE.CHARACTER)
                    child.base_style = base
                    base.font.italic = True
                    run.style = child
                    direct = run._r.get_or_add_rPr()
                    if mutation == 'inherited':
                        base.font.hidden = True
                    elif mutation == 'missing':
                        child.delete()
                    elif mutation == 'cycle':
                        base.base_style = child
                    elif mutation == 'dupe':
                        direct.append(node('rStyle', val='absent'))
                    elif mutation == 'kind':
                        child.base_style = d.styles['Normal']
                    elif mutation == 'unresolved':
                        base.element.append(node('basedOn', val='absent'))
                    elif mutation == 'default':
                        d.styles['Default Paragraph Font'].font.hidden = True
                        run.style = None
                    elif mutation == 'duplicate_props':
                        base.element.append(node('rPr'))
                    elif mutation == 'web_hidden':
                        base.element.get_or_add_rPr().append(node('webHidden'))
                    before = d.styles.element.xml, d._element.xml
                    seen = self.audit(d)['evidence']['saved_toc']
                    self.assertEqual((d.styles.element.xml, d._element.xml), before)
                    valid = mutation == 'normal'
                    self.assertEqual(seen['status'], 'bound' if valid else 'unverified')
                    self.assertEqual(seen['cached_toc_entries'], 4 if valid else None)
                    results = checks(readback(d, capture(d, title, rows)))
                    self.assertEqual({v['status'] for v in results.values()},
                                     {'verified'} if valid else {'unverified'})

    def test_token_context_is_locatable_and_never_auto_approved(self):
        for text in ('研究方向：待确认', '进一步核对之前，目标仍有待确认。', 'Note: TBD'):
            with self.subTest(text=text):
                d = Document()
                d.add_paragraph('First line')
                p = d.add_paragraph(text[:-2])
                p.add_run(text[-2:])
                data = self.audit(d)
                self.assertFalse(data['serialized_docx_valid'])
                checks = [x for x in data['issues'] if x['code'] == 'submission_placeholder_unconfirmed_metadata']
                self.assertEqual(len(checks), 1)
                self.assertEqual(checks[0]['severity'], 'critical')
                observed, = checks[0]['evidence']
                full = 'First line\n' + text
                self.assertEqual(observed['part'], 'word/document.xml')
                start, end = observed['story_text_span']
                self.assertEqual(full[start:end], 'TBD' if 'TBD' in text else '待确认')
                self.assertNotIn('saved_toc', data['evidence'])

    def test_a_bound_result_is_not_a_format_or_refresh_observation(self):
        d, title, rows, _ = example()
        set_spacing(rows[1], '360', 'exact')
        report = self.audit(d)
        witness = report['evidence']['saved_toc']
        self.assertEqual(witness['scope'], 'serialized_rows_only')
        self.assertEqual(witness['cached_toc_entries'], 4)
        self.assertFalse(witness['format_verified'] or witness['field_refresh_verified'])
        reading = readback(d, capture(d, title, rows))
        self.assertEqual(checks(reading)['value']['status'], 'failed')
