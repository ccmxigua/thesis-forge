"""A local paragraph subject owns formatting, even near a mention of pages."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from requirements_engine import (
    analyse, identify_role, infer_role_from_context, parse_args, parse_page_properties,
)


def extract(folder, paragraphs):
    d = Document()
    for p in paragraphs:
        d.add_paragraph(p)
    source = folder / 'guide.docx'
    d.save(source)
    out = folder / 'audit'
    assert analyse(parse_args([str(source), '--out', str(out), '--analysis-mode', 'rule_only'])) == 0
    return [json.loads((out/name).read_text()) for name in
            ('format-spec.json', 'requirement-clauses.json', 'questions.json')]


class GuideScopeTests(unittest.TestCase):
    def test_level_scopes_are_independent_of_preceding_page_nouns(self):
        for token in ('定位符', '页码', '文中页码', '引文页码'):
            with self.subTest(token=token), TemporaryDirectory() as base:
                spec, clauses, questions = extract(Path(base), [
                    '（三）目录', '本节列出条目名称及其' + token + '。',
                    '一级目录项：中文字体为楷体，三号，左对齐。',
                    '二级目录项：中文字体为仿宋，小三号，左对齐。',
                    '三级目录项：中文字体为宋体，小四号，两端对齐。',
                ])
                self.assertNotIn('footer', spec['roles'])
                self.assertNotIn('toc', spec['roles'])
                self.assertEqual('needs_clarification', spec['status'])
                self.assertEqual(3, len([q for q in questions if q.get('requires_clarification')
                                        and q['candidate_roles'] == ['toc']]))
                for c in clauses:
                    self.assertEqual(c['text'], c['source_span']['text'])

    def test_folio_and_body_and_directory_heading_bind_distinct_role_evidence(self):
        for font, size, points, multiple, body in (
            ('Times New Roman', '六号', 7.5, 1.5, 20), ('Arial', '五号', 10.5, 1.25, 18),
        ):
            with self.subTest(font=font), TemporaryDirectory() as base:
                guide = [
                    f'目录标题三号黑体居中，大纲级别正文文本，无缩进，{multiple}倍行距。',
                    '页脚：前置部分的页码采用罗马数字。',
                    f'页码位于页面底端居中位置，采用{font}，{size}居中书写。',
                    f'正文内容中文字体为宋体，小四号，大纲级别正文文本，两端对齐，固定值{body}磅。',
                    '资料来源说明中标明作者、时间、页码。',
                    '5．表格较大时，需在续表上方居中注明“续表”，续表的表头应重复排出。',
                ]
                spec, clauses, questions = extract(Path(base), guide)
                roles = spec['roles']
                footer = roles['footer']
                self.assertEqual(footer['font'], {'latin': font, 'size_pt': points})
                self.assertEqual(footer['paragraph'], {'alignment': 'center'})
                self.assertEqual(spec['page']['page_number']['alignment'], 'center')
                self.assertEqual(roles['toc_title']['paragraph']['line_spacing']['value'], multiple)
                self.assertEqual(roles['body_text']['paragraph']['line_spacing'],
                                 {'type': 'exact', 'unit': 'pt', 'value': body})
                evidence = {c['id']: c['text'] for c in clauses}
                self.assertEqual([guide[2].rstrip('。')], [
                    evidence[k] for r in spec['requirements'] if r['role'] == 'footer' for k in r['clause_ids']
                ])
                self.assertFalse(any('续表' in r['source_text'] for r in spec['requirements']))
                self.assertTrue(any('续表' in q['source_text'] for q in questions))

    def test_local_fragment_does_not_inherit_from_incidental_or_superseded_mentions(self):
        for prior in (['参考文献含著者、引文页码'], ['页码', '表格说明'], ['标题及其页码'],
                      ['目录项及其页码'], ['摘要、正文与页码'], ['页脚：页码', '另起一页']):
            with self.subTest(prior=prior):
                local = {'context_before': prior, 'context_after': []}
                self.assertNotEqual('footer', infer_role_from_context(local, '字体为宋体，小四号。'))
        for prior in ('页码', '页脚：', '页码格式'):
            self.assertEqual('footer', infer_role_from_context(
                {'context_before': [prior]}, '采用Times New Roman，六号居中书写'))
        for text in ('三级目录项：宋体四号', '2级目录条目：黑体五号', '第三级目录项：小四号',
                     '续表上方居中标识', '引文页码的字体为黑体', '目录页码字号为五号'):
            self.assertNotEqual('footer', identify_role(text)[0])
            self.assertNotEqual('footer', infer_role_from_context({'context_before': ['页码']}, text))

    def test_folio_guards_keep_mixed_and_negative_scopes_out_of_the_footer(self):
        for text in ('目录页码居中，字号为五号', '一级目录项：页码居中，宋体四号'):
            self.assertNotIn('page_number', parse_page_properties(text))
        with TemporaryDirectory() as base:
            spec, _, _ = extract(Path(base), [
                '页码位于页面顶部居中位置，采用Arial，小五号居中书写。',
                '页码不得位于页面底端居中位置，采用Arial，五号居中书写。',
                '页码位于页面底端居中，正文使用四号宋体。',
            ])
            self.assertNotIn('footer', spec['roles'])
            self.assertEqual(14, spec['roles']['body_text']['font']['size_pt'])

    def test_nearby_occurrences_are_not_body_authority(self):
        for incidental, fragment in (
            ('表格应在正文中提及', '单位为黑体五号，段前0行'),
            ('图与上下正文之间空一行', '宋体五号，两端对齐'),
            ('后记正文下空两行', '参考说明小四号，首行缩进两字符'),
            ('大纲级别正文文本', '另列材料为宋体，段前一行'),
        ):
            for side in ('context_before', 'context_after'):
                with self.subTest(incidental=incidental, side=side):
                    c = {side: [incidental], 'source_text_full': fragment}
                    self.assertIsNone(infer_role_from_context(c, fragment))
        for label in ('正文', '（三）正文', '论文段落的文字', '附录正文'):
            self.assertEqual('body_text', infer_role_from_context(
                {'context_before': [label]}, '小四号宋体，首行缩进2字符'))

    def test_outline_continuation_requires_a_subject_from_the_same_sentence(self):
        fragment = '正文文本，无缩进，1.25倍行距'
        for lead, role in (
            ('目录标题为小三号，大纲级别', 'toc_title'),
            ('正文内容为小四号，大纲级别', 'body_text'),
            ('参考文献内容为小五号，大纲级别', 'bibliography_entry'),
            ('后记标题下空一行为后记内容，楷体，大纲级别', None),
            ('目录标题。另附说明，大纲级别', None),
            ('目录标题居中。', 'body_text'),
        ):
            with self.subTest(lead=lead):
                source = lead + fragment
                clause = {'text': fragment, 'source_evidence_text': source,
                          'source_span': {'text': fragment, 'start_offset': len(lead),
                                          'end_offset': len(source)}}
                self.assertEqual(role, identify_role(fragment, clause=clause)[0])

    def test_registered_heading_labels_and_display_math_keep_their_own_roles(self):
        for label, expected in (('致谢', 'heading_acknowledgments'), ('后记', 'heading_acknowledgments'),
                                ('附录', 'heading_appendix'), ('结论', 'heading_conclusion')):
            with self.subTest(label=label):
                self.assertEqual(expected, identify_role(label + '两字以小三号黑体居中打印')[0])
        self.assertIsNone(identify_role('示例两字以黑体打印')[0])
        self.assertEqual('equation', identify_role('数学表达式，应另起一行以小四号字居中书写')[0])
        self.assertNotEqual('equation', identify_role('段落中的数学表达式与文字大小一致')[0])

    def test_positional_fragment_cannot_transfer_a_negative_or_top_folio_declaration(self):
        for text in ('页码位于页面顶部居中位置，采用Arial，小五号居中书写',
                     '页码不得位于页面底端居中位置，采用Arial，五号居中书写',
                     '页码位于页面底端居中位置，采用Arial，五号右对齐'):
            with self.subTest(text=text), TemporaryDirectory() as base:
                spec, _, _ = extract(Path(base), [text])
                self.assertNotIn('footer', spec['roles'])
                if '不得' in text or '右对齐' in text:
                    self.assertNotIn('alignment', spec.get('page', {}).get('page_number', {}))

    def test_running_story_and_split_fonts_never_format_their_starting_region(self):
        for start, side, story, value in (
            ('摘要', '偶数页', '页眉', '论文题目'),
            ('目录', '奇数页', '页眉', '各章标题'),
            ('正文', '双数页', '页脚', '标识'),
            ('英文摘要', '单数页', '页眉', '题名'),
        ):
            guide = f'从{start}起{side}用“{value}”作为{story}，居中；中文宋体，五号；英文：Times New Roman，五号'
            with self.subTest(start=start, side=side), TemporaryDirectory() as base:
                spec, cs, questions = extract(Path(base), ['页码', guide])
                fragments = [c for c in cs if c['text'].startswith(('中文宋体', '英文：'))
                             or (story in c['text'] and '居中' in c['text'])]
                self.assertEqual(len(fragments), 3)
                ids = {c['id'] for c in fragments}
                self.assertFalse([r for r in spec['requirements'] if ids.intersection(r['clause_ids'])])
                self.assertEqual(ids, {q['clause_id'] for q in questions if q.get('requires_clarification')
                                       and q['candidate_roles'] == ['header' if story == '页眉' else 'footer']})
                self.assertEqual(spec['status'], 'needs_clarification')
                for c in fragments:
                    self.assertIsNone(infer_role_from_context(c, c['text']))

    def test_running_story_guard_keeps_explicit_subjects_and_new_sentences(self):
        for guide, role in (
            ('从摘要起奇数页设页眉；正文宋体，四号', 'body_text'),
            ('从摘要起偶数页设页眉；目录标题，四号黑体', 'toc_title'),
            ('从目录起奇数页设页脚；中文摘要内容为宋体，四号', 'abstract_body_zh'),
            ('从摘要起奇数页设页眉。页眉内容为中文宋体，四号', 'header'),
            ('页眉采用宋体，四号', 'header'),
            ('页脚采用宋体，四号', 'footer'),
        ):
            with self.subTest(guide=guide), TemporaryDirectory() as base:
                spec, _, _ = extract(Path(base), [guide])
                self.assertEqual(spec['roles'][role]['font']['size_pt'], 14)

    def test_printing_exception_has_no_single_paragraph_owner(self):
        for guide in (
            '纸张尺寸：采用160mm×230mm，行间距17磅（目录为1.25倍行距）',
            '2．纸型与页边距：学位论文使用国际标准16开纸型（185mm×253mm）打印，行间距19磅（目录为1.5倍行距）',
            '纸型：A4纸，行间距19磅（目录为2倍行距）',
        ):
            with self.subTest(guide=guide), TemporaryDirectory() as base:
                spec, cs, qs = extract(Path(base), [
                    '中文摘要内容为小四号宋体，固定值21磅。',
                    '从中文摘要起双面打印。', guide,
                ])
                cid, = [c['id'] for c in cs if '倍行距' in c['text']]
                self.assertFalse([r for r in spec['requirements'] if cid in r['clause_ids'] and r['role'] != 'page'])
                self.assertTrue(any(q.get('requires_clarification') and q['clause_id'] == cid for q in qs))
                self.assertEqual(spec['roles']['abstract_body_zh']['paragraph']['line_spacing'],
                                 {'type': 'exact', 'unit': 'pt', 'value': 21})
                self.assertEqual(spec['status'], 'needs_clarification')

    def test_local_content_and_signed_tail_do_not_become_global_heading_or_title_page(self):
        for name, role in (('后记', 'heading_acknowledgments'), ('致谢', 'heading_acknowledgments'),
                           ('结论', 'heading_conclusion'), ('附录', 'heading_appendix')):
            with self.subTest(name=name), TemporaryDirectory() as base:
                spec, cs, qs = extract(Path(base), [
                    name + '两字以黑体三号居中打印。',
                    name + '标题下方空两行为' + name + '内容，楷体，小四号，大纲级别正文文本，固定值17磅。',
                    name + '正文下空两行，于段尾处打印作者姓名，下一行打印写作日期，宋体五号，右对齐。',
                    '中文作者为仿宋，四号。',
                ])
                self.assertEqual(spec['roles'][role]['font']['size_pt'], 16)
                self.assertEqual(spec['roles']['thesis_author']['font']['size_pt'], 14)
                unsafe = {c['id'] for c in cs if any(k in c['text'] for k in ('楷体', '作者姓名'))}
                self.assertEqual(len(unsafe), 2)
                self.assertFalse([r for r in spec['requirements'] if unsafe.intersection(r['clause_ids'])])
                self.assertTrue(unsafe.issubset(q['clause_id'] for q in qs if q.get('requires_clarification')))

    def test_separate_title_and_subtitle_sizes_require_a_bound_mapping(self):
        for main, sub in (('中文题目为宋体二号加粗', '副标题为黑体小二号居中'),
                          ('英文题目为Times New Roman小三号', '副标题为Arial四号右对齐')):
            with self.subTest(main=main), TemporaryDirectory() as base:
                spec, cs, qs = extract(Path(base), [main + '，' + sub])
                self.assertEqual(len(cs), 1)
                self.assertFalse([r for r in spec['requirements'] if r['role'].startswith('thesis_title')])
                self.assertTrue(any(q.get('requires_clarification') and q['clause_id'] == cs[0]['id'] for q in qs))
            with self.subTest(main=main, single=True), TemporaryDirectory() as base:
                spec, _, _ = extract(Path(base), [main])
                self.assertTrue(any(r['role'].startswith('thesis_title') for r in spec['requirements']))

    def test_explicit_primary_title_is_separate_from_a_subtitle_or_a_section(self):
        for label, font, language, size in (
            ('英文主题目', 'Times New Roman，小三号', 'en', 15),
            ('论文中文主题目', '仿宋，三号', 'zh', 16),
            ('英文主标题', 'Arial，小二号', 'en', 18),
            ('中文主标题', '黑体，小四号', 'zh', 12),
        ):
            with self.subTest(label=label), TemporaryDirectory() as base:
                secondary = ('英文' if language == 'en' else '中文') + '副标题为宋体，四号。'
                spec, cs, qs = extract(Path(base), [label + '为' + font + '，居中。', secondary])
                name = 'thesis_title_' + language
                self.assertEqual(spec['roles'][name]['font']['size_pt'], size)
                self.assertEqual([r['clause_ids'] for r in spec['requirements'] if r['role'] == name], [[cs[0]['id']]])
                self.assertFalse([r for r in spec['requirements'] if cs[1]['id'] in r['clause_ids']])
                self.assertTrue(any(q.get('requires_clarification') and q['clause_id'] == cs[1]['id']
                                    and q['candidate_roles'] == ['unknown'] for q in qs))
        for text in ('英文主标题与副标题均用宋体四号', '章内英文主题目为黑体三号',
                     '英文主标题示例见附录', '中文主标题不得使用五号字'):
            self.assertNotIn(identify_role(text)[0], ('thesis_title_en', 'thesis_title_zh'))
