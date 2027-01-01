"""Metadata must stay on the bound template's run and calendar convention."""
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from assembly_executor import _replace_bound_node_text, execute_assembly_plan
from region_graph import compile_region_graph


def signature(p):
    return [(r.text, r.font.size.pt if r.font.size else None) for r in p.runs]


def patch(p, value, **options):
    plain = etree.fromstring(p._p.xml.encode())
    _replace_bound_node_text(plain, value, **options)
    from docx.oxml import parse_xml
    from docx.text.paragraph import Paragraph
    return Paragraph(parse_xml(etree.tostring(plain)), p._parent)


def paragraph(d, parts):
    p = d.add_paragraph()
    for text, size in parts:
        r = p.add_run(text)
        r.font.size = Pt(size)
    return p


class MetadataRunTests(unittest.TestCase):
    def test_preserve_unmodified_runs_and_the_exact_prefix(self):
        for old, replacement, options, expected in (
            ([('—', 11), ('Fixture', 16)], '—Second', {}, [('—', 11), ('Second', 16)]),
            ([('——', 15), ('原文', 18)], '——学术题目', {}, [('——', 15), ('学术题目', 18)]),
            ([('Before', 14), (' (fixed)', 9)], 'Rewritten (fixed)', {},
             [('Rewritten', 14), (' (fixed)', 9)]),
            ([('A', 10), (': ', 12), ('XXX', 16)], 'X', {'replace_mode': 'after_prefix', 'prefix': 'A: '},
             [('A', 10), (': ', 12), ('X', 16)]),
            ([('L', 9), ('abel: XXX', 17)], 'new', {'replace_mode': 'after_prefix', 'prefix': 'Label: '},
             [('L', 9), ('abel: new', 17)]),
            ([('作者：', 12), ('  ', 16), ('   ', 16)], '匿名甲', {'replace_mode': 'after_prefix', 'prefix': '作者：'},
             [('作者：', 12), ('匿名甲', 16), ('', 16)]),
            ([('Prof.', 14)], ' Sample', {'replace_mode': 'after_prefix', 'prefix': 'Prof.'},
             [('Prof. Sample', 14)]),
        ):
            with self.subTest(old=old):
                p = paragraph(Document(), old)
                after = patch(p, replacement, **options)
                self.assertEqual(signature(after), expected)
                self.assertEqual([r._r.rPr.xml for r in p.runs], [r._r.rPr.xml for r in after.runs])

    def test_opaque_or_ambiguous_payload_is_not_flattened(self):
        for kind in ('competing_sizes', 'prefix', 'tab', 'field', 'hidden', 'break', 'multiple_paragraphs'):
            with self.subTest(kind=kind):
                p = paragraph(Document(), [('Alpha', 11), ('Beta', 18)])
                options = {}
                if kind == 'prefix':
                    options = {'replace_mode': 'after_prefix', 'prefix': 'wrong'}
                if kind == 'tab':
                    p.add_run().add_tab()
                if kind == 'break':
                    p.add_run().add_break()
                if kind == 'hidden':
                    p.runs[0].font.hidden = True
                if kind == 'field':
                    from docx.oxml import OxmlElement
                    p._p.append(OxmlElement('w:fldSimple'))
                source = p._p if kind != 'multiple_paragraphs' else p._p.getparent()
                xml = etree.fromstring(source.xml.encode())
                before = etree.tostring(xml)
                value = 'Changed' if kind == 'competing_sizes' else 'AlphaNew'
                with self.assertRaises(ValueError):
                    _replace_bound_node_text(xml, value, **options)
                self.assertEqual(before, etree.tostring(xml))

    def assemble(self, base, parts, year_month, *, prefix=None, literal=False):
        source, template, output = [base / n for n in ('neutral.docx', 'control.docx', 'out.docx')]
        d = Document()
        d.add_paragraph('From')
        p = paragraph(d, parts)
        d.add_paragraph('To')
        d.save(template)
        Document().save(source)
        before = sha256(template.read_bytes()).digest()
        binding = {'field': 'cover_metadata.date', 'selector': {'kind': 'paragraph', 'text': p.text},
                   'required': True, 'missing_policy': 'error'}
        if not literal:
            binding['value_transform'] = 'chinese_year_month'
        if prefix:
            binding.update(replace_mode='after_prefix', prefix=prefix)
        graph = {'id': 'bound_front', 'kind': 'fixed_protected', 'range_policy': 'preserve_between',
                 'start_selector': {'text': 'From'}, 'end_selector': {'text': 'To'},
                 'metadata_bindings': [binding]}
        profile = {'profile_id': 'test', 'regions': {'graph_id': 'front', 'nodes': [graph], 'edges': []}}
        plan = compile_region_graph(profile, template_path=template)
        self.assertEqual('compiled', plan['status'], plan.get('findings'))
        try:
            result = execute_assembly_plan(plan, template, source, output,
                                           metadata={'cover_metadata': {'date': year_month}})
        finally:
            self.assertEqual(before, sha256(template.read_bytes()).digest())
        self.assertEqual('assembled', result['status'])
        return Document(output).paragraphs[1]

    def test_year_zero_is_local_month_length_preserves_position(self):
        for zero, month, text in (('○', '01', '一'), ('〇', '09', '九'), ('○', '10', '十'),
                                  ('〇', '11', '十一'), ('○', '12', '十二')):
            with self.subTest(zero=zero, month=month), TemporaryDirectory() as folder:
                parts = [('年月：', 10), ('二' + zero + '二', 14), ('五', 13),
                         ('年', 14), ('五', 15), ('月', 14)]
                out = self.assemble(Path(folder), parts, '2030-' + month, prefix='年月：')
                self.assertEqual(signature(out), [('年月：', 10), ('二' + zero + '三', 14),
                    (zero, 13), ('年', 14), (text, 15), ('月', 14)])
        with TemporaryDirectory() as folder:
            out = self.assemble(Path(folder), [('二○二五年五月', 14)], '二〇二九年六月', literal=True)
            self.assertEqual(out.text, '二〇二九年六月')

    def test_calendar_requires_a_real_month_and_an_unambiguous_bound_zero(self):
        original = '二○二五年五月'
        for text, value in (
            (original, '2027-00'), (original, '2027-13'), (original, '0000-01'),
            (original, '2027-2'), (original, '２０２７-０２'), (original, '2027-04-01'),
            ('二○二〇年二月', '2027-02'), ('二0二五年七月', '2027-07'),
            ('一九九九年十月', '2027-07'), ('〇提示二○二五年五月', '2027-05'),
        ):
            with self.subTest(text=text, value=value), TemporaryDirectory() as folder:
                here = Path(folder)
                with self.assertRaises(ValueError):
                    self.assemble(here, [(text, 14)], value)
                self.assertFalse((here / 'out.docx').exists())


    def test_blank_placeholder_does_not_authorize_guessing_between_distinct_sizes(self):
        src = paragraph(Document(), [('Unit ', 12), ('  ', 14), ('     ', 18)])
        xml = etree.fromstring(src._p.xml.encode())
        before = etree.tostring(xml)
        with self.assertRaises(ValueError):
            _replace_bound_node_text(xml, 'Value', replace_mode='after_prefix', prefix='Unit ')
        self.assertEqual(etree.tostring(xml), before)


    def test_uniform_blank_form_slot_with_underlined_fragments_and_unlined_padding(self):
        for leading, trailing in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(leading=leading, trailing=trailing):
                p = paragraph(Document(), [('Label ', 10)] + ([('   ', 14)] if leading else []) +
                              [(' ', 14), ('       ', 14), (' ', 14)] + ([('   ', 14)] if trailing else []))
                first = 1 + int(leading)
                for i in range(3):
                    run = p.runs[first+i]
                    run.underline = True
                    if i % 2 == 0:
                        run._r.rPr.get_or_add_rFonts().set(qn('w:hint'), 'eastAsia')
                out = patch(p, '合成甲', replace_mode='after_prefix', prefix='Label ')
                self.assertEqual(out.text, 'Label 合成甲')
                self.assertEqual(out.runs[first].text, '合成甲')
                self.assertTrue(out.runs[first].underline)
                self.assertIsNone(out.runs[0].underline)
                self.assertEqual([r._r.rPr.xml for r in p.runs], [r._r.rPr.xml for r in out.runs])

    def test_underline_does_not_override_ambiguity_in_a_blank_field(self):
        for case in ('two_slots', 'conflicting_size', 'conflicting_font', 'emphasis',
                     'mixed_lines', 'invalid_underline', 'competing_hints', 'extra_decoration'):
            with self.subTest(case=case):
                p = paragraph(Document(), [('K ', 11), ('  ', 16), ('   ', 16), (' ', 16)])
                for r in p.runs[1:]:
                    r.underline = True
                mid = p.runs[2]
                if case == 'two_slots':
                    mid.underline = None
                elif case == 'conflicting_size':
                    mid.font.size = Pt(14)
                elif case == 'conflicting_font':
                    mid.font.name = 'Other'
                elif case == 'emphasis':
                    mid.bold = True
                elif case == 'mixed_lines':
                    mid._r.rPr.find(qn('w:u')).set(qn('w:val'), 'double')
                elif case == 'invalid_underline':
                    mid._r.rPr.find(qn('w:u')).set(qn('w:val'), 'invalid')
                elif case == 'competing_hints':
                    mid._r.rPr.get_or_add_rFonts().set(qn('w:hint'), 'cs')
                    p.runs[1]._r.rPr.get_or_add_rFonts().set(qn('w:hint'), 'eastAsia')
                else:
                    mid._r.rPr.find(qn('w:u')).set(qn('w:color'), 'FF0000')
                xml = etree.fromstring(p._p.xml.encode())
                old = etree.tostring(xml)
                with self.assertRaises(ValueError):
                    _replace_bound_node_text(xml, 'Value', replace_mode='after_prefix', prefix='K ')
                self.assertEqual(etree.tostring(xml), old)
