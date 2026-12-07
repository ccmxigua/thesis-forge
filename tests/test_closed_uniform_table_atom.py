from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from docx import Document
from docx.oxml.ns import qn
from apply_format_spec import apply_table_rules,audit_table_rules
from source_table_contract import compile_source_table_contract
from test_source_table_contract import clause

class Border(TestCase):
    def compile(self,fragment, atom=None):
        with TemporaryDirectory() as td:
            f=Path(td)/"test.docx"; doc=Document()
            full="正文说明；"+fragment+"。";doc.add_paragraph(full);doc.save(f)
            c=clause("C1",full,"E1",0,fragment)
            c["text"]=atom or fragment
            spec={'roles':{'table_caption':{'position':'above'}},'requirements':[],
              'clause_compliance':[{'clause_id':'C1','status':'input_provided_unverified','requirement_ids':[]}]}
            result=compile_source_table_contract(f,[c],spec)
            return result, spec['clause_compliance'][0]['status']
    def test_closed_uniform_atom_promotes_to_pending_only(self):
        result,status=self.compile("表格用三线表，黑色单线，线粗3/4磅")
        self.assertEqual(result['status'],'compiled')
        self.assertEqual(status,'pending_execution')
    def test_extra_content_cannot_be_implicitly_promoted(self):
        s="表格用三线表，黑色单线，线粗3/4磅"
        for fragment,atom in [(s+"，表头居中",None),(s+"，表头居中",s)]:
            result,status=self.compile(fragment,atom)
            self.assertEqual(result['status'],'blocked')
            self.assertEqual(status,'input_provided_unverified')
    def test_three_black_rules_reject_nonblack_and_theme_override(self):
        doc=Document();table=doc.add_table(rows=2,cols=2);spec={'style':'three_line'}
        apply_table_rules(doc,spec)
        self.assertEqual(audit_table_rules(doc,spec),[])
        node=table._tbl.tblPr.find(qn('w:tblBorders')).find(qn('w:top'))
        node.set(qn('w:color'),'FF0000')
        self.assertTrue(audit_table_rules(doc,spec))
        node.set(qn('w:color'),'000000')
        node.set(qn('w:themeColor'),'accent1')
        self.assertTrue(audit_table_rules(doc,spec))
