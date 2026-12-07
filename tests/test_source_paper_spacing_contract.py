from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from docx import Document
from source_paper_spacing_contract import compile_source_paper_spacing
from test_source_table_contract import clause

class PaperSpacing(TestCase):
    text="纸张尺寸：采用 145 mm × 210 mm，行间距 18 磅（目录为 1.25 倍行距）"
    def test_arbitrary_dimensions_and_separate_scope(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"requirements.docx";d=Document();d.add_paragraph(self.text);d.save(p)
            c=clause("C1",self.text,"E1",0,self.text)
            spec={"page":{"margins_pt":{"top":50}},"requirements":[],
                  "clause_compliance":[{"clause_id":"C1","status":"input_provided_unverified"}]}
            result=compile_source_paper_spacing(p,[c],spec,source_binding={"status":"verified"})
            self.assertEqual(result["status"],"compiled_pending_execution")
            self.assertEqual(spec["page"],{"size":[145,210],"margins_pt":{"top":50}})
            self.assertEqual(spec["roles"]["body_text"]["paragraph"]["line_spacing"]["value"],18)
            self.assertEqual(spec["roles"]["toc"]["paragraph"]["line_spacing"]["value"],1.25)
            self.assertEqual(spec['clause_compliance'][0]['status'],'pending_execution')
            self.assertEqual(len(spec['clause_compliance'][0]['requirement_ids']),4)
    def test_tampered_extra_unbound_and_conflicting_values_fail_without_partial_write(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"requirements.docx";d=Document();d.add_paragraph(self.text);d.save(p)
            c=clause("C1",self.text,"E1",0,self.text)
            for record,binding,pages in [(c,{},{}),(c,{"status":"verified"},{"size":"A4"}),
               ({**c,"text":self.text+"，禁止空行"},{"status":"verified"},{}),
               ({**c,"source_span":{**c["source_span"],"start_offset":1}},{"status":"verified"},{})]:
                spec={'page':pages,'requirements':[],'clause_compliance':[{'clause_id':'C1','status':'pending_execution'}]}
                before=deepcopy(spec)
                result=compile_source_paper_spacing(p,[record],spec,source_binding=binding)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(spec,before)
