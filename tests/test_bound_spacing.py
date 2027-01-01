"""A spacing alias needs proof of the unit and value on the same target."""
from io import BytesIO
from pathlib import Path
import sys
import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from apply_format_spec import _serialized_paragraph_instance_snapshot, diff_expected, style_snapshot
from property_receipts import build_property_receipts
from visible_instance_format import collect_visible_instance_format


def spacing(kind='multiple', value=1.5, unit='multiple'):
    return {'paragraph': {'line_spacing': {'type': kind, 'value': value, 'unit': unit}}}


def receipts(role, expected, actual, observations=None):
    return {r['property_path'].split('.')[-1]: r for r in build_property_receipts(
        [{'id': 'SPACE', 'role': role, 'properties': expected}], {}, {role: actual},
        serialized_docx_sha256='3' * 64, role_observability=observations,
    )}


def set_spacing(p, raw, rule):
    node = OxmlElement('w:spacing')
    if raw is not None:
        node.set(qn('w:line'), raw)
    if rule is not None:
        node.set(qn('w:lineRule'), rule)
    p._p.get_or_add_pPr().append(node)


class BoundSpacingTests(unittest.TestCase):
    def test_named_multiples_roundtrip_without_relabeling_the_evidence(self):
        for role, alias, value in (
            ('toc_title', 'one_point_five', 1.5), ('toc', 'single', 1.0),
            ('body_text', 'double', 2.0), ('heading_1', 'one_point_five', 1.5),
        ):
            with self.subTest(role=role):
                d = Document()
                s = d.styles.add_style('Declared', WD_STYLE_TYPE.PARAGRAPH)
                s.paragraph_format.line_spacing = value
                p = d.add_paragraph('Sample', style=s)
                buf = BytesIO()
                d.save(buf)
                d = Document(buf)
                expected = spacing(value=value)
                visible = collect_visible_instance_format(d, {role: d.paragraphs})
                actual = visible['actual_by_role'][role]
                observed = receipts(role, expected, actual, visible['role_observability'])
                self.assertEqual(observed['type']['actual'], alias)
                self.assertEqual(observed['type']['expected'], 'multiple')
                self.assertEqual(set(r['status'] for r in observed.values()), {'verified'})
                self.assertFalse(diff_expected(style_snapshot(d.styles['Declared']), expected))
                self.assertFalse(diff_expected(expected, spacing(alias, value)))

    def test_alias_cannot_cover_ambiguous_or_incompatible_evidence(self):
        for other in (
            spacing('one_point_five', 1.0), spacing('one_point_five', 1.5, 'pt'),
            spacing('one_point_five', None), spacing('single', True), spacing('single', 1.0),
            spacing('double', 1.5), spacing('exact', 18, 'pt'), spacing('at_least', 18, 'pt'),
            spacing('exact', 20, 'pt'), spacing(['multiple', 'one_point_five']),
            spacing('one_point_five', [1.5, 1.496]),
        ):
            with self.subTest(other=other):
                self.assertTrue(diff_expected(other, spacing()))
                self.assertNotEqual('verified', receipts('toc', spacing(), other)['type']['status'])
        for missing in ('value', 'unit'):
            with self.subTest(missing=missing):
                obs = {'toc': {'paragraph.line_spacing.' + missing: {'observed': False}}}
                r = receipts('toc', spacing(), spacing('one_point_five'), obs)
                self.assertEqual(r['type']['status'], 'unverified')

    def test_three_levels_and_title_read_their_own_effective_spacing(self):
        for raw, rule, actual_type, numeric in (
            ('360', 'auto', 'one_point_five', 1.5), ('360', 'exact', 'exact', 18),
            ('360', 'atLeast', 'at_least', 18), ('400', 'exact', 'exact', 20),
            ('359', 'auto', 'multiple', 1.496), ('361', 'auto', 'multiple', 1.504),
            (None, 'exact', 'exact', 18), ('240', None, 'single', 1),
        ):
            for target in range(4):
                with self.subTest(target=target, rule=rule, raw=raw):
                    d = Document()
                    d.styles['Normal'].paragraph_format.line_spacing = Pt(20)
                    base = d.styles.add_style('Base', WD_STYLE_TYPE.PARAGRAPH)
                    base.base_style = d.styles['Normal']
                    base.paragraph_format.line_spacing = 1.5
                    for i in range(4):
                        s = d.styles.add_style('Group ' + str(i), WD_STYLE_TYPE.PARAGRAPH)
                        s.base_style = base
                        p = d.add_paragraph('Index' + str(i), style=s)
                        if i == target:
                            set_spacing(p, raw, rule)
                    buf = BytesIO()
                    d.save(buf)
                    d = Document(buf)
                    original = d._element.xml
                    evidence = collect_visible_instance_format(
                        d, {'toc_title': d.paragraphs[:1], 'toc': d.paragraphs[1:]})
                    self.assertEqual(original, d._element.xml)
                    all_instances = sum(evidence['instance_evidence'].values(), [])
                    for index, item in enumerate(all_instances):
                        line = item['actual']['paragraph']['line_spacing']
                        self.assertEqual(line['type'], actual_type if index == target else 'one_point_five')
                        self.assertEqual(line['value'], numeric if index == target else 1.5)
                    for role, actual in evidence['actual_by_role'].items():
                        observed = receipts(role, spacing(), actual, evidence['role_observability'])
                        correct = numeric == 1.5 or (role == 'toc_title') != (target == 0)
                        self.assertEqual(correct, all(r['status'] == 'verified' for r in observed.values()))
                    if raw in ('359', '361'):
                        actual = all_instances[target]['actual']
                        self.assertTrue(diff_expected(actual, spacing()))
                        self.assertEqual('failed', receipts('toc', spacing(), actual)['value']['status'])

    def test_invalid_or_duplicate_spacing_is_not_an_observation(self):
        for bad in ('duplicate', 'invalid_rule', 'decimal', 'non_finite', 'invalid_base'):
            with self.subTest(bad=bad):
                d = Document()
                p = d.add_paragraph('Entry')
                if bad == 'invalid_base':
                    p.style = d.styles.add_style('Corrupt', WD_STYLE_TYPE.PARAGRAPH)
                    p.style.base_style = p.style
                    p.style.paragraph_format.line_spacing = 1.5
                else:
                    set_spacing(p, {'decimal': '360.01', 'non_finite': 'NaN'}.get(bad, '360'),
                                'unknown' if bad == 'invalid_rule' else 'auto')
                    if bad == 'duplicate':
                        set_spacing(p, '360', 'exact')
                evidence = collect_visible_instance_format(d, {'toc': [p]})
                states = evidence['role_observability']['toc']
                self.assertFalse(any(states['paragraph.line_spacing.' + key]['observed']
                                     for key in ('type', 'unit', 'value')))

    def test_line_sources_record_the_effect_of_direct_and_inherited_values(self):
        d = Document()
        base = d.styles.add_style('Parent', WD_STYLE_TYPE.PARAGRAPH)
        base.paragraph_format.line_spacing = 1.5
        child = d.styles.add_style('Real', WD_STYLE_TYPE.PARAGRAPH)
        child.base_style = base
        p = d.add_paragraph('Kept', style=child)
        set_spacing(p, None, 'exact')
        v = collect_visible_instance_format(d, {'toc_title': [p]})['instance_evidence']['toc_title'][0]
        read = v['line_spacing_evidence']
        self.assertEqual(read['paragraph_style_id'], child.style_id)
        self.assertEqual(read['line'], {'source': 'style:' + base.style_id, 'value': '360'})
        self.assertEqual(read['lineRule'], {'source': 'direct', 'value': 'exact'})
        self.assertEqual(v['actual']['paragraph']['line_spacing']['value'], 18)
        self.assertFalse(read['native_verified'])


    def test_partial_line_inheritance_is_resolved_before_converting_units(self):
        for base_value, raw, rule, want in (
            (Pt(20), '360', None, ('exact', 18, 'pt')),
            (Pt(18), None, 'auto', ('one_point_five', 1.5, 'multiple')),
            (1.5, None, 'exact', ('exact', 18, 'pt')),
            (Pt(18), '400', 'atLeast', ('at_least', 20, 'pt')),
            (1.5, '276', None, ('multiple', 1.15, 'multiple')),
        ):
            for target in ('style', 'direct'):
                with self.subTest(target=target, raw=raw, rule=rule):
                    d = Document()
                    base = d.styles.add_style('Original', WD_STYLE_TYPE.PARAGRAPH)
                    base.paragraph_format.line_spacing = base_value
                    child = d.styles.add_style('Specific', WD_STYLE_TYPE.PARAGRAPH)
                    child.base_style = base
                    p = d.add_paragraph('Row', style=child)
                    set_spacing(p, raw, rule)
                    if target == 'style':
                        child.element.get_or_add_pPr().append(p._p.pPr.find(qn('w:spacing')))
                    buf = BytesIO()
                    d.save(buf)
                    d = Document(buf)
                    p = d.paragraphs[0]
                    expected = spacing(*want)['paragraph']['line_spacing']
                    if target == 'style':
                        self.assertEqual(style_snapshot(p.style, d)['paragraph']['line_spacing'], expected)
                    serialized, reason = _serialized_paragraph_instance_snapshot(p, d, 'Row')
                    self.assertIsNone(reason)
                    self.assertEqual(serialized['paragraph']['line_spacing'], expected)
                    visible = collect_visible_instance_format(d, {'toc': [p]})
                    self.assertEqual(visible['actual_by_role']['toc']['paragraph']['line_spacing'], expected)

    def test_undeclared_or_invalid_style_cannot_prove_line_spacing(self):
        for case in ('no_declaration', 'duplicate', 'cycle', 'bad_rule', 'bad_line'):
            with self.subTest(case=case):
                d = Document()
                child = d.styles.add_style('Custom', WD_STYLE_TYPE.PARAGRAPH)
                if case != 'no_declaration':
                    child.paragraph_format.line_spacing = 1.5
                    raw = child.element.pPr.find(qn('w:spacing'))
                    if case == 'duplicate':
                        child.element.pPr.append(OxmlElement('w:spacing'))
                    elif case == 'cycle':
                        child.base_style = child
                    elif case == 'bad_rule':
                        raw.set(qn('w:lineRule'), 'unknown')
                    else:
                        raw.set(qn('w:line'), 'NaN')
                self.assertIsNone(style_snapshot(child, d)['paragraph']['line_spacing'])


    def test_source_scoped_spacing_requires_each_independently_bound_measurement(self):
        for case in ('consistent', 'mixed', 'unobserved', 'ambiguous', 'unbound', 'missing', 'repeated'):
            with self.subTest(case=case):
                scope = {'kind': 'explicit_clause_set', 'target_clause_ids': ['C1', 'C2']}
                req = {'id': 'R_SCOPE', 'role': 'body_text', 'properties': spacing(),
                       'source_scope': scope, 'field_instance_ids': ['I1', 'I2']}
                obs = []
                for instance, clause in zip(req['field_instance_ids'], scope['target_clause_ids']):
                    proof = {'clause_id': clause, 'source_scope_requirement_id': req['id'],
                             'source_scope_target_clause_ids': scope['target_clause_ids'],
                             'source_scope_kind': scope['kind'], 'source_scope_binding_sha256': 'a' * 64,
                             'source_scope_source_document_sha256': 'b' * 64}
                    obs.append({'field_instance_id': instance, 'source_bindings': [proof],
                                'serialized_target_status': 'verified', 'actual': spacing('one_point_five')})
                if case == 'mixed':
                    obs[1]['actual'] = spacing('exact', 18, 'pt')
                elif case == 'ambiguous':
                    obs[1]['actual'] = spacing('one_point_five', [1.5, 1.25])
                elif case == 'unobserved':
                    obs[1]['serialized_target_status'] = 'unverified'
                elif case == 'unbound':
                    obs[1]['source_bindings'][0]['source_scope_binding_sha256'] = '2' * 64
                elif case == 'missing':
                    obs.pop()
                elif case == 'repeated':
                    obs.append(obs[-1])
                result = build_property_receipts(
                    [req], {}, {'body_text': spacing()}, actual_by_requirement={'R_SCOPE': obs},
                    serialized_docx_sha256='8' * 64)
                self.assertEqual(len(result), 3)
                type_read = next(item for item in result if item['property_path'].endswith('.type'))
                self.assertEqual(type_read['status'] == 'verified', case == 'consistent')
                if case == 'consistent':
                    self.assertEqual([v['value'] for v in type_read['actual']], ['one_point_five'] * 2)

    def test_ambiguous_style_links_cannot_supply_a_measurement(self):
        from copy import deepcopy
        for case in ('two_parents', 'two_pstyles', 'same_id', 'wrong_type', 'broken', 'duplicate_group'):
            with self.subTest(case=case):
                d = Document()
                base = d.styles.add_style('Control', WD_STYLE_TYPE.PARAGRAPH)
                base.paragraph_format.line_spacing = 1.5
                child = d.styles.add_style('Candidate', WD_STYLE_TYPE.PARAGRAPH)
                child.base_style = base
                p = d.add_paragraph('Entry', style=child)
                if case == 'two_parents':
                    child.element.append(deepcopy(child.element.find(qn('w:basedOn'))))
                elif case == 'two_pstyles':
                    p._p.pPr.append(deepcopy(p._p.pPr.find(qn('w:pStyle'))))
                elif case == 'same_id':
                    d.styles.element.append(deepcopy(base.element))
                elif case == 'wrong_type':
                    base.element.set(qn('w:type'), 'character')
                elif case == 'broken':
                    child.element.find(qn('w:basedOn')).set(qn('w:val'), 'Missing')
                else:
                    base.element.append(deepcopy(base.element.pPr))
                visible = collect_visible_instance_format(d, {'toc_title': [p]})
                for k in ('type', 'unit', 'value'):
                    self.assertFalse(visible['role_observability']['toc_title']['paragraph.line_spacing.' + k]['observed'])
                if case != 'two_pstyles':
                    self.assertIsNone(style_snapshot(child, d)['paragraph']['line_spacing'])
                serialized, _ = _serialized_paragraph_instance_snapshot(p, d, 'Entry')
                self.assertIsNone(serialized['paragraph']['line_spacing'])

    def test_conflicting_default_paragraph_layers_cannot_resolve_partial_spacing(self):
        from copy import deepcopy
        for duplicate in (None, 'docDefaults', 'pPrDefault', 'pPr'):
            with self.subTest(duplicate=duplicate):
                d = Document()
                child = d.styles.add_style('Layered entry', WD_STYLE_TYPE.PARAGRAPH)
                p = d.add_paragraph('Contents row', style=child)
                set_spacing(p, None, 'auto')
                child.element.get_or_add_pPr().append(p._p.pPr.find(qn('w:spacing')))
                defaults = d.styles.element.find(qn('w:docDefaults'))
                default_p = defaults.find(qn('w:pPrDefault'))
                default_ppr = default_p.find(qn('w:pPr'))
                default_ppr.find(qn('w:spacing')).set(qn('w:line'), '360')
                if duplicate:
                    node = {'docDefaults': defaults, 'pPrDefault': default_p, 'pPr': default_ppr}[duplicate]
                    other = deepcopy(node)
                    other.find('.//' + qn('w:spacing')).set(qn('w:line'), '400')
                    node.getparent().append(other)
                snapshot = BytesIO()
                d.save(snapshot)
                d = Document(snapshot)
                p = d.paragraphs[0]
                expected = None if duplicate else spacing('one_point_five')['paragraph']['line_spacing']
                self.assertEqual(style_snapshot(p.style, d)['paragraph']['line_spacing'], expected)
                serialized, _ = _serialized_paragraph_instance_snapshot(p, d, 'Contents row')
                self.assertEqual(serialized['paragraph']['line_spacing'], expected)
                visible = collect_visible_instance_format(d, {'toc': [p]})
                trace = visible['instance_evidence']['toc'][0]['line_spacing_evidence']
                self.assertEqual(trace['resolved'], duplicate is None)
                if not duplicate:
                    self.assertEqual(trace['line']['source'], 'document_defaults')
                    self.assertEqual(trace['lineRule']['source'], 'style:' + p.style.style_id)
                for key in ('type', 'unit', 'value'):
                    status = visible['role_observability']['toc']['paragraph.line_spacing.' + key]
                    self.assertEqual(status['observed'], duplicate is None)
