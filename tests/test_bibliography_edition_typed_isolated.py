import unittest,copy
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from template_reconciliation import reconcile_template
from thesis_format_pipeline import _template_conflict_release_gates,_bind_template_only_edition_pending,requirement_blockers
from apply_format_spec import format_spec_blockers
class TypedEditionBinding(unittest.TestCase):
 def setup_case(self,template='参考文献采用 GB/T 7714-2025。',external=None):
  text='参考文献采用 GB/T 7714-2015。'
  self.clauses=[{'id':'C00001','text':text,'evidence_ids':['E00001']}]
  self.evidence_doc={'evidence':[{'id':'E00001','text':text}]}
  self.source={'kind':'official_template_docx','path':'/synthetic/template.docx','sha256':'a'*64,'bytes':123}
  self.ev={'source':copy.deepcopy(self.source),'items':[{'id':'TE00001','category':'fixed_text','value':template,'normalized_text':template,'source_location':{'part':'word/document.xml','paragraph':1},'provenance':{'source_kind':'official_template_docx','source_path':self.source['path'],'source_sha256':self.source['sha256']}}]}
  self.art={'path':'/synthetic/template-evidence.json','sha256':'b'*64,'bytes':456}
  spec={'status':'semantic_resolved','run_id':'synthetic-v4','requirements':[],'roles':{}}
  sources={'requirements_source':{'sha256':'c'*64},'official_template_source':self.source}
  if external:sources['external_current_standard']=external
  self.spec,self.questions,_,_=reconcile_template(spec,self.clauses,[],self.ev,sources=sources,fill_silent_values=False)
 def bind(self,q=None,ev=None):
  return _template_conflict_release_gates(copy.deepcopy(self.questions if q is None else q),clauses=self.clauses,evidence_doc=self.evidence_doc,template_evidence=self.ev if ev is None else ev,official_template_record=self.source,template_evidence_artifact_record=self.art)
 def test_typed_question_stays_pending_not_a_convertible_gate(self):
  self.setup_case();rem,gates=self.bind();self.assertEqual(gates,[]);self.assertEqual(len(rem),1)
  self.assertEqual(rem[0]['source_type'],'bibliography_standard_edition_confirmation');self.assertEqual(rem[0]['template_evidence_ids'],['TE00001'])
  self.assertEqual(rem[0]['edition_pending_binding']['template_source_sha256'],'a'*64);self.assertEqual(rem[0]['edition_pending_binding']['template_evidence_artifact_sha256'],'b'*64)
  self.assertEqual(rem[0]['edition_pending_binding']['template_evidence_items'][0]['value'],'参考文献采用 GB/T 7714-2025。')
  self.assertIn('blocking_errors',requirement_blockers(self.spec,rem,'supported_subset',{'C00001'},{'C00001'},allow_source_bound_review_draft_conflicts=True))
  self.assertIn('blocking_errors',format_spec_blockers(self.spec,'supported_subset',{'C00001'},allow_source_bound_review_draft_conflicts=True))
 def test_template_empty_ids_allowed_only_if_observed_none(self):
  self.setup_case(template='参考文献示例',external={'edition':'GB/T 7714-2025'})
  rem,gates=self.bind();self.assertEqual(gates,[]);self.assertEqual(rem[0]['template_evidence_ids'],[]);self.assertEqual(rem[0]['edition_pending_binding']['template_evidence_items'],[])
 def test_stale_missing_template_and_school_tamper_rejected(self):
  self.setup_case()
  for k,v in [('template_evidence_ids',[]),('template_evidence_ids',['TE-missing']),('evidence_ids',['E-foreign']),('source_text','wrong'),('requires_clarification',False)]:
   q=copy.deepcopy(self.questions);q[0][k]=v
   with self.subTest(k=k,v=v),self.assertRaises(ValueError):self.bind(q)
  ev=copy.deepcopy(self.ev);ev['items'][0]['provenance']['source_sha256']='f'*64
  with self.assertRaises(ValueError):self.bind(ev=ev)
 def test_template_only_pending_binds_current_template_without_fake_written_ids(self):
  self.setup_case(template='参考文献著录按 GB/T 7714-2015。')
  clauses=[{'id':'C00001','text':'正文采用宋体小四号。','evidence_ids':['E00001']}]
  external={'edition':'GB/T 7714-2025'}
  sources={'requirements_source':{'sha256':'c'*64},'official_template_source':self.source,'external_current_standard':external}
  spec,questions,_,report=reconcile_template({'status':'semantic_resolved','requirements':[],'roles':{}},clauses,[],self.ev,sources=sources,fill_silent_values=False)
  self.assertEqual(questions,[])
  pending=_bind_template_only_edition_pending(spec,clauses,report,self.ev,self.source,self.art,external)
  self.assertEqual(len(pending),1)
  self.assertIsNone(pending[0]['observation']['written'])
  self.assertEqual(pending[0]['template_evidence_artifact']['sha256'],'b'*64)
  self.assertFalse(pending[0]['draft_release_allowed'])
  self.assertIn('blocking_errors',requirement_blockers(spec,questions,'supported_subset',set(),set(),allow_source_bound_review_draft_conflicts=True))
  self.assertIn('blocking_errors',format_spec_blockers(spec,'supported_subset',set(),allow_source_bound_review_draft_conflicts=True))
  for which in ('report','blocker','provenance','external'):
   ss,rr,ee,xx=copy.deepcopy((spec,report,self.ev,external))
   if which=='report':rr['bibliography_standard_edition']=[]
   elif which=='blocker':ss['blocking_errors']=[]
   elif which=='provenance':ee['items'][0]['provenance']['source_sha256']='f'*64
   else:xx['edition']='GB/T 7714-2015'
   with self.subTest(which=which),self.assertRaises(ValueError):
    _bind_template_only_edition_pending(ss,clauses,rr,ee,self.source,self.art,xx)
if __name__=='__main__':unittest.main(verbosity=2)
