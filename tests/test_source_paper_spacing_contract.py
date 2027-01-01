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


class PaperSpacingEquivalenceTests(TestCase):
    text = "纸张尺寸：采用 160 mm × 230 mm，行间距 17 磅（目录为 1.5 倍行距）"
    alias = {"type": "one_point_five", "value": 1.5, "unit": "multiple"}
    multiple = {"type": "multiple", "value": 1.5, "unit": "multiple"}

    def _fixture(self, root):
        source = Path(root) / "format-rules.docx"
        document = Document()
        document.add_paragraph(self.text)
        document.save(source)
        return source, clause("C1", self.text, "E1", 0, self.text)

    def _spec(self, spacing, status="input_provided_unverified"):
        return {
            "page": {"margins_pt": {"top": 45}},
            "roles": {"toc_title": {"paragraph": {"line_spacing": deepcopy(spacing)}}},
            "requirements": [],
            "clause_compliance": [{"clause_id": "C1", "status": status}],
        }

    def test_exact_source_accepts_equivalent_one_point_five_toc_title_spacing(self):
        with TemporaryDirectory() as tmp:
            source, record = self._fixture(tmp)
            spec = self._spec(self.alias)
            result = compile_source_paper_spacing(
                source, [record], spec, source_binding={"status": "verified"},
            )
            self.assertEqual(result["status"], "compiled_pending_execution", result)
            self.assertFalse(result["native_verified"])
            self.assertEqual(spec["page"], {"size": [160, 230], "margins_pt": {"top": 45}})
            self.assertEqual(spec["roles"]["toc_title"]["paragraph"]["line_spacing"], self.multiple)
            self.assertEqual(spec["roles"]["toc"]["paragraph"]["line_spacing"], self.multiple)
            self.assertEqual(spec["roles"]["body_text"]["paragraph"]["line_spacing"]["value"], 17)
            self.assertEqual(spec["clause_compliance"][0]["status"], "pending_execution")

    def test_different_values_units_and_malformed_aliases_still_conflict(self):
        cases = (
            {"type": "multiple", "value": 1.25, "unit": "multiple"},
            {"type": "exact", "value": 1.5, "unit": "pt"},
            {"type": "one_point_five", "value": 1.5, "unit": "pt"},
            {"type": "one_point_five", "value": 1.75, "unit": "multiple"},
        )
        with TemporaryDirectory() as tmp:
            source, record = self._fixture(tmp)
            for spacing in cases:
                with self.subTest(spacing=spacing):
                    spec = self._spec(spacing)
                    before = deepcopy(spec)
                    result = compile_source_paper_spacing(
                        source, [record], spec, source_binding={"status": "verified"},
                    )
                    self.assertEqual(result["status"], "blocked")
                    self.assertIn("spacing conflicts", result["reason"])
                    self.assertEqual(spec, before)

    def test_equivalent_spacing_does_not_relax_source_or_disposition_gates(self):
        with TemporaryDirectory() as tmp:
            source, record = self._fixture(tmp)
            unbound = deepcopy(record)
            unbound["source_span"]["source_sha256"] = "0" * 64
            for current, binding, status, reason in (
                (record, {"status": "blocked"}, "pending_execution", "unverified requirements source"),
                (unbound, {"status": "verified"}, "pending_execution", "source_literal_digest_mismatch"),
                (record, {"status": "verified"}, "unresolved", "incompatible disposition"),
            ):
                with self.subTest(reason=reason):
                    spec = self._spec(self.alias, status)
                    before = deepcopy(spec)
                    result = compile_source_paper_spacing(
                        source, [current], spec, source_binding=binding,
                    )
                    self.assertEqual(result["status"], "blocked")
                    self.assertIn(reason, result["reason"])
                    self.assertEqual(spec, before)


    def test_each_named_preset_requires_the_bound_multiple_and_an_exact_unit(self):
        for kind, number in (('single', 1), ('one_point_five', 1.5), ('double', 2)):
            text = self.text.replace('1.5', str(number))
            for label, measured, unit, allowed in (
                (kind, number, 'multiple', True), (kind, number + .01, 'multiple', False),
                ('multiple', number, 'pt', False), ('multiple', True, 'multiple', False),
                (kind, True, 'multiple', False), ('exact', 18, 'pt', False),
            ):
                with self.subTest(kind=kind, value=measured, unit=unit, label=label), TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'requirements.docx'
                    d = Document()
                    d.add_paragraph(text)
                    d.save(path)
                    spec = self._spec({'type': label, 'value': measured, 'unit': unit})
                    before = deepcopy(spec)
                    result = compile_source_paper_spacing(
                        path, [clause('C1', text, 'E1', 0, text)], spec, source_binding={'status': 'verified'})
                    if allowed:
                        self.assertEqual(result['status'], 'compiled_pending_execution', result)
                        self.assertFalse(result['native_verified'])
                        self.assertEqual(spec['roles']['toc_title']['paragraph']['line_spacing'],
                                         {'type': 'multiple', 'value': number, 'unit': 'multiple'})
                    else:
                        self.assertEqual(result['status'], 'blocked', result)
                        self.assertEqual(spec, before)
