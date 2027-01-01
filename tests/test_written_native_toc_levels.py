import copy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from docx import Document
from docx.oxml.ns import qn
from apply_format_spec import set_font,set_paragraph
from semantic_contract import sha256_file
from tests.test_toc_refresh_pipeline import field
from test_source_table_contract import clause
from toc_style_contract import (
    bound_toc_style_rules,corroborate_written_toc_levels,apply_toc_style_rules,
    audit_toc_style_rules,bound_complex_toc_scope,
)

class WrittenNativeTocLevels(TestCase):
    def test_no_cache_ordinary_field_gets_all_native_levels_and_keeps_conflict_guards(self):
        with TemporaryDirectory() as tmp:
            tmp=Path(tmp); r=tmp/'requirements.docx'; t=tmp/'template.docx'
            texts=[f'{i}级目录项：中文字体为宋体，西文字体为Times New Roman，四号，左缩进{2*(i-1)}字符，1.5倍行距' for i in range(1,4)]
            rd=Document()
            for s in texts:rd.add_paragraph(s)
            rd.save(r)
            td=Document();p=td.add_paragraph('目录')
            td.add_comment(p.runs,text='。'.join(texts),author='Synthetic')
            td.save(t)
            checks=[clause(f'C{i}',s,f'E{i}',i-1,s) for i,s in enumerate(texts,1)]
            src={'status':'verified','source_docx_sha256':sha256_file(r)}
            tmp_contract=bound_toc_style_rules(t)
            written={'paragraph':{'line_spacing':{'type':'multiple','value':1.5,'unit':'multiple'}}}
            d=Document()
            field(d.add_paragraph(),' TOC \\o "1-3" \\h \\z \\u ','')
            corroborated=corroborate_written_toc_levels(d,tmp_contract,written,checks,r,src)
            self.assertIsNotNone(corroborated)
            report=apply_toc_style_rules(d,corroborated,scope_resolver=bound_complex_toc_scope,set_font=set_font,set_paragraph=set_paragraph)
            self.assertEqual(report['status'],'style_definitions_applied')
            raw=BytesIO();d.save(raw);raw.seek(0);saved=Document(raw)
            audit=audit_toc_style_rules(saved,report)
            self.assertTrue(audit['valid']);self.assertFalse(audit['native_rebuild_verified'])
            for i in range(1,4):
                s=saved.styles['toc '+str(i)].element
                self.assertEqual(s.pPr.spacing.get(qn('w:line')),'360')
                self.assertEqual(s.pPr.spacing.get(qn('w:lineRule')),'auto')
                self.assertEqual(s.pPr.ind.get(qn('w:leftChars')),str(200*(i-1)))
            for badc,badwritten,badchecks in [(tmp_contract,written,checks[1:]),
                    (tmp_contract,{**written,'font':{'size_pt':12}},checks)]:
                self.assertIsNone(corroborate_written_toc_levels(d,badc,badwritten,badchecks,r,src))
            mismatch=copy.deepcopy(tmp_contract)
            mismatch['rules']['3']['paragraph']['line_spacing']['value']=2.0
            self.assertIsNone(corroborate_written_toc_levels(d,mismatch,written,checks,r,src))

    def test_partial_parser_cannot_discard_a_second_level_declaration(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            ordinary = '1级目录项：中文字体为宋体，四号，左缩进0字符，1.5倍行距'
            t = base / 'template.docx'
            template = Document()
            title = template.add_paragraph('目录')
            template.add_comment(title.runs, text=ordinary, author='Control')
            template.save(t)
            contract = bound_toc_style_rules(t)
            self.assertEqual('ready', contract['status'])
            doc = Document()
            field(doc.add_paragraph(), ' TOC \\o "1-1" \\h ', '')
            written = {'paragraph': {'line_spacing': {'type': 'multiple', 'value': 1.5, 'unit': 'multiple'}}}
            for extra in ('正文使用小四号宋体', '第一级目录项：行距固定值18磅',
                          '目录第一级标题：使用黑体', 'TOC level 1: Arial, 12pt'):
                with self.subTest(extra=extra):
                    r = base / 'guide.docx'
                    guide = Document()
                    rows = [ordinary, extra]
                    for text in rows:
                        guide.add_paragraph(text)
                    guide.save(r)
                    source = {'status': 'verified', 'source_docx_sha256': sha256_file(r)}
                    checks = [clause(f'C{i}', text, f'E{i}', i-1, text) for i, text in enumerate(rows, 1)]
                    actual = corroborate_written_toc_levels(doc, contract, written, checks, r, source)
                    self.assertEqual(extra.startswith('正文'), actual is not None)
