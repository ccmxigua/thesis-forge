import unittest,copy
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from template_reconciliation import reconcile_template
class EditionBoundaryTests(unittest.TestCase):
 def run_case(self,written,template,external=None):
  spec={'status':'semantic_resolved','requirements':[],'roles':{},'completeness':{'unresolved_clause_ids':[]},'bibliography':{'csl_file':'keep-existing.csl'}}
  clauses=[{'id':'SYN-W'+str(i),'text':t,'evidence_ids':['E-W'+str(i)]} for i,t in enumerate(written if isinstance(written,list) else [written])]
  ev={'source':{'sha256':'a'*64},'items':[{'id':'TE1','category':'fixed_text','value':template,'normalized_text':template,'source_location':{'part':'word/document.xml','paragraph':1}}]}
  sources={'requirements_source':{'sha256':'b'*64},'official_template_source':{'sha256':'a'*64}}
  if external:sources['external_current_standard']=external
  before=copy.deepcopy((spec,clauses,ev,sources))
  out=reconcile_template(spec,clauses,[],ev,sources=sources,fill_silent_values=False)
  self.assertEqual((spec,clauses,ev,sources),before)
  self.assertEqual(out[0]['bibliography'],spec['bibliography'])
  return out
 def allowed(self,w,q,r):
  self.assertEqual(w['status'],'semantic_resolved');self.assertEqual(r['status'],'reconciled')
  self.assertFalse(q);self.assertFalse(w.get('blocking_errors'))
 def held(self,w,q,r):
  self.assertEqual(w['status'],'needs_clarification');self.assertEqual(r['status'],'needs_clarification')
  self.assertTrue(q[-1]['requires_clarification']);self.assertEqual(w['blocking_errors'][-1]['type'],'bibliography_standard_edition_confirmation_required')
  self.assertEqual(r['summary']['resolved_questions'],0)
 def test_same_school_template_explicit_edition(self):
  w,q,c,r=self.run_case('参考文献著录应遵照GB/T 7714-2015规定。','参考文献采用 GB/T 7714-2015。')
  self.allowed(w,q,r);b=r['bibliography_standard_edition'][0];self.assertEqual(b['written']['edition_years'],['2015']);self.assertEqual(b['status'],'school_written_edition_preserved')
 def test_no_external_version_template_example_other_edition_not_conflict(self):
  w,q,c,r=self.run_case('参考文献著录应遵照GB/T 7714-2015规定。','[1] 某标准 GB/T 7714-2025[S].')
  self.allowed(w,q,r);b=r['bibliography_standard_edition'][0];self.assertEqual(b['template_mentions'][0]['classification'],'observed_mention_only');self.assertEqual(b['explicit_template_different_years'],[])
 def test_external_same_version_not_conflict(self):
  ext={'edition':'GB/T 7714-2015','url':'https://example.invalid/standard'}
  w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。','参考文献示例',ext)
  self.allowed(w,q,r);self.assertEqual(r['bibliography_standard_edition'][0]['external_current_standard'],ext)
 def test_external_new_version_preserve_school_old_and_hold(self):
  ext={'edition':'GB/T 7714-2025','url':'https://example.invalid/standard','effective':'2026-07-01'}
  w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。','参考文献示例',ext)
  self.held(w,q,r);b=r['bibliography_standard_edition'][0];self.assertEqual(b['written']['edition_years'],['2015']);self.assertEqual(b['external_current_standard'],ext);self.assertEqual(b['reported_external_different_years'],['2025']);self.assertIsNone(b['school_adoption'])
 def test_explicit_template_other_edition_hold(self):
  w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。','参考文献著录应采用 GB/T 7714-2025。')
  self.held(w,q,r);self.assertEqual(r['bibliography_standard_edition'][0]['explicit_template_different_years'],['2025']);self.assertEqual(q[-1]['template_evidence_ids'],['TE1'])
 def test_numbered_written_sample_and_unrelated_clause_not_blocked(self):
  for written in ('[1] 某标准 GB/T 7714-2015[S].','参考文献字体楷体。'):
   w,q,c,r=self.run_case(written,'参考文献示例');self.allowed(w,q,r);self.assertEqual(r.get('bibliography_standard_edition',[]),[])
 def test_compact_school_directives_and_key_value_hold(self):
  ext={'edition':'GB/T 7714-2025'}
  for written in ('参考文献著录按 GB/T 7714-2015。','参考文献著录格式：GB/T 7714-2015。','参考文献执行标准：GB/T 7714-2015。','引用格式按GB/T 7714-2015规定。','参考文献格式 = GB/T 7714-2015','参考文献：按GB/T 7714-2015。','参考文献著录格式：按 GB/T 7714-2015。','参考文献按国家标准 GB/T 7714-2015。','参考文献著录格式：按国标《GB/T 7714-2015》。'):
   with self.subTest(written=written):
    w,q,c,r=self.run_case(written,'参考文献示例',ext)
    self.held(w,q,r)
    self.assertEqual(r['bibliography_standard_edition'][0]['written']['edition_years'],['2015'])
 def test_compact_template_directive_conflicts_with_written(self):
  for template in ('参考文献著录按GB/T 7714-2025。','参考文献著录格式：GB/T 7714-2025。'):
   with self.subTest(template=template):
    w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。',template)
    self.held(w,q,r)
    self.assertEqual(r['bibliography_standard_edition'][0]['explicit_template_different_years'],['2025'])
 def test_edition_observation_and_examples_not_adoption(self):
  ext={'edition':'GB/T 7714-2025'}
  for written in ('[1] 参考文献著录按 GB/T 7714-2015[S].','参考文献著录格式示例：GB/T 7714-2015。','文献讨论：参考文献著录格式的研究涉及 GB/T 7714-2015。','参考文献一例（GB/T 7714-2015）。'):
   with self.subTest(written=written):
    w,q,c,r=self.run_case(written,'参考文献示例',ext)
    self.allowed(w,q,r)
    self.assertEqual(r['bibliography_standard_edition'],[])
 def test_template_examples_and_negative_other_edition_do_not_adopt(self):
  for template in ('示例：参考文献采用 GB/T 7714-2025。','参考文献示例：采用 GB/T 7714-2025。','附注：文献著录规则相关研究采用 GB/T 7714-2025。','参考文献不采用 GB/T 7714-2025。'):
   with self.subTest(template=template):
    w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。',template)
    self.allowed(w,q,r)
    self.assertNotEqual(r['bibliography_standard_edition'][0]['template_mentions'][0]['classification'],'explicit_directive')
 def test_written_negative_is_not_affirmative_edition(self):
  w,q,c,r=self.run_case('参考文献不得采用 GB/T 7714-2015。','参考文献示例')
  self.held(w,q,r)
  self.assertEqual(r['bibliography_standard_edition'][0]['written']['classification'],'negative_directive')
 def test_template_negative_same_edition_requires_confirmation(self):
  w,q,c,r=self.run_case('参考文献采用 GB/T 7714-2015。','参考文献不得采用 GB/T 7714-2015。')
  self.held(w,q,r)
  self.assertEqual(r['bibliography_standard_edition'][0]['negative_template_matching_years'],['2015'])
 def test_template_only_edition_conflict_has_no_invented_written_clause(self):
  ext={'edition':'GB/T 7714-2025'}
  for written in ('参考文献格式要求统一整齐。','正文采用宋体小四号。'):
   with self.subTest(written=written):
    w,q,c,r=self.run_case(written,'参考文献著录按 GB/T 7714-2015。',ext)
    self.assertEqual(w['status'],'needs_clarification')
    self.assertEqual(r['status'],'needs_clarification')
    self.assertFalse(q)  # No invented C/E source, so no written-clause question.
    b=w['blocking_errors'][-1]
    self.assertEqual(b['type'],'template_external_bibliography_edition_confirmation_required')
    self.assertEqual(b['template_evidence_ids'],['TE1'])
    self.assertNotIn('clause_ids',b)
    self.assertNotIn('evidence_ids',b)
    self.assertIsNone(r['bibliography_standard_edition'][0]['written'])
    self.assertEqual(b['external_current_standard'],ext)
    self.assertFalse(b['draft_release_allowed'])
 def test_template_only_sample_never_adopts_an_edition(self):
  ext={'edition':'GB/T 7714-2025'}
  for template in ('[1] 某标准 GB/T 7714-2015[S].','示例：参考文献采用 GB/T 7714-2015。'):
   w,q,c,r=self.run_case('正文采用宋体小四号。',template,ext)
   self.allowed(w,q,r)
   self.assertEqual(r['bibliography_standard_edition'],[])
 def test_template_only_same_or_no_external_does_not_choose_csl(self):
  for ext in (None,{'edition':'GB/T 7714-2015'}):
   w,q,c,r=self.run_case('正文采用宋体小四号。','参考文献采用 GB/T 7714-2015。',ext)
   self.allowed(w,q,r)
   self.assertIsNone(r['bibliography_standard_edition'][0]['written'])
   self.assertEqual(r['bibliography_standard_edition'][0]['status'],'template_edition_observed_no_written_adoption')
 def test_template_only_negative_without_positive_is_unresolved(self):
  w,q,c,r=self.run_case('正文采用宋体小四号。','参考文献不得采用 GB/T 7714-2015。')
  self.assertEqual(w['status'],'needs_clarification')
  self.assertEqual(w['blocking_errors'][-1]['type'],'template_external_bibliography_edition_confirmation_required')
  self.assertIsNone(r['bibliography_standard_edition'][0]['written'])
  self.assertEqual(r['bibliography_standard_edition'][0]['template_negative_years'],['2015'])
 def test_competing_written_editions_hold(self):
  w,q,c,r=self.run_case(['参考文献采用 GB/T 7714-2015。','参考文献著录按 GB/T 7714-2025 执行。'],'参考文献示例')
  self.held(w,q,r);self.assertEqual(len(q),2);self.assertEqual(r['bibliography_standard_edition'][0]['other_written_different_years'],['2025'])
 def test_numbered_written_directives_retain_exact_conflict_provenance(self):
  external={'edition':'GB/T 7714-2025','effective_date':'2026-07-01','school_adoption':None}
  for written in ('【1】参考文献著录应遵照 GB/T 7714-2015 规定。',
                  '[1] 参考文献著录应遵照 GB/T 7714-2015 规定。',
                  '［ １２ ］参考文献著录格式：按国标《ＧＢ／Ｔ ７７１４—２０１５》。',
                  '【 3 】引用格式按 GB/T 7714-2015 规定。',
                  '[ 7 ] 本校参考文献统一采用 GB/T 7714-2015。',
                  '[8] 参考文献必须使用 GB/T 7714-2015。',
                  '[ 9 ] References shall follow GB/T 7714-2015.',
                  '[10] 参考文献应采用 GB/T 7714-2015，文献类型示例见 [M]。'):
   with self.subTest(written=written):
    w,q,_,r=self.run_case(written,'参考文献示例',external)
    self.held(w,q,r)
    self.assertEqual(len(q),1)
    self.assertEqual(q[0]['source_text'],written)
    self.assertEqual(q[0]['evidence_ids'],['E-W0'])
    self.assertEqual(q[0]['source_type'],'bibliography_standard_edition_confirmation')
    obs,=r['bibliography_standard_edition']
    self.assertEqual(obs['written']['classification'],'explicit_directive')
    self.assertEqual(obs['written']['edition_years'],['2015'])
    self.assertEqual(obs['reported_external_different_years'],['2025'])
    self.assertIsNone(obs['school_adoption'])

 def test_numbered_examples_with_real_directive_words_never_become_authority(self):
  external={'edition':'GB/T 7714-2025'}
  for written in ('【1】作者. 参考文献采用 GB/T 7714-2015 的研究[J]. 北京, 2019.',
                  '[1]作者.参考文献应遵照 GB/T 7714-2015 的探讨',
                  '[1] 参考文献著录按 GB/T 7714-2015[S].',
                  '【2】参考文献采用 GB/T 7714-2015[S/OL].',
                  '[3] 参考文献应采用 GB/T 7714-2015［EB/OL］.',
                  '[4] 参考文献示例：采用 GB/T 7714-2015。',
                  '[5] 示例：参考文献采用 GB/T 7714-2015。',
                  '[6] 参考文献著录采用 GB/T 7714-2015 的研究',
                  '[7] References shall follow GB/T 7714-2015[J/OL].',
                  '[8] 参考文献著录采用 GB/T 7714-2015. 北京: 示例出版社, 2018.',
                  '【9】相关研究采用参考文献标准 GB/T 7714-2015。'):
   with self.subTest(written=written):
    w,q,_,r=self.run_case(written,'参考文献示例',external)
    self.allowed(w,q,r)
    self.assertEqual(r['bibliography_standard_edition'],[])
    w,q,_,r=self.run_case('参考文献采用 GB/T 7714-2025。',written,external)
    self.allowed(w,q,r)
    mention,=r['bibliography_standard_edition'][0]['template_mentions']
    self.assertEqual(mention['classification'],'observed_mention_only')

 def test_numbered_negative_and_competing_rules_stay_pending(self):
  negative='【1】参考文献不得采用 GB/T 7714-2015。'
  w,q,_,r=self.run_case(negative,'正文')
  self.held(w,q,r)
  self.assertEqual(r['bibliography_standard_edition'][0]['written']['classification'],'negative_directive')
  w,q,_,r=self.run_case('参考文献采用 GB/T 7714-2015。',negative)
  self.held(w,q,r)
  self.assertEqual(r['bibliography_standard_edition'][0]['negative_template_matching_years'],['2015'])
  w,q,_,r=self.run_case(['【1】参考文献采用 GB/T 7714-2015。','[2] 参考文献采用 GB/T 7714-2025。'],'示例')
  self.held(w,q,r)
  self.assertEqual([x['clause_id'] for x in q],['SYN-W0','SYN-W1'])

 def test_numbered_template_only_rule_conflicts_without_inventing_written_evidence(self):
  w,q,_,r=self.run_case('正文使用宋体。','【1】参考文献采用 GB/T 7714-2015。',{'edition':'GB/T 7714-2025'})
  self.assertEqual(w['status'],'needs_clarification')
  self.assertEqual(q,[])
  blocker,=w['blocking_errors']
  self.assertEqual(blocker['type'],'template_external_bibliography_edition_confirmation_required')
  self.assertFalse(blocker['draft_release_allowed'])
  self.assertEqual(blocker['template_evidence_ids'],['TE1'])
  self.assertIsNone(r['bibliography_standard_edition'][0]['written'])

 def test_numbered_equivalent_editions_do_not_switch_the_selected_style(self):
  for external in (None,{'edition':'GB/T 7714-2015'}):
   with self.subTest(external=external):
    w,q,_,r=self.run_case('[1] 参考文献采用 GB/T 7714-2015。','【2】参考文献采用 GB/T 7714-2015。',external)
    self.allowed(w,q,r)
    self.assertEqual(w['bibliography'],{'csl_file':'keep-existing.csl'})
    obs,=r['bibliography_standard_edition']
    self.assertEqual(obs['status'],'school_written_edition_preserved')
    self.assertIsNone(obs['school_adoption'])

 def test_numbered_reconciliation_is_not_render_authority(self):
  from docx import Document
  from tempfile import TemporaryDirectory
  from article_number_projection import school_authority
  with TemporaryDirectory() as tmp:
   path=Path(tmp)/'written.docx'
   cfg=Path(tmp)/'overlay.yml'
   cfg.write_text('bibliography:\n  article_number_edition: GB/T 7714-2025\n')
   for rule in ('【1】参考文献采用 GB/T 7714-2025。','[1] 参考文献采用 GB/T 7714-2015。'):
    with self.subTest(rule=rule):
     doc=Document()
     doc.add_paragraph(rule)
     doc.save(path)
     with self.assertRaisesRegex(ValueError,'school bibliography edition'):
      school_authority(cfg,path)

 def test_numbered_docx_clause_and_template_bind_independent_evidence(self):
  import json,subprocess
  from docx import Document
  from tempfile import TemporaryDirectory
  engine=Path(__file__).resolve().parents[1]/'scripts'/'requirements_engine.py'
  rule='参考文献著录应遵照 GB/T 7714-2015 规定。'
  for prefix in ('【1】','[1] '):
   with self.subTest(prefix=prefix), TemporaryDirectory() as td:
    location=Path(td)
    written=location/'written.docx'
    template=location/'template.docx'
    out=location/'review'
    doc=Document()
    p=doc.add_paragraph()
    p.add_run(prefix)
    p.add_run(rule)
    doc.save(written)
    other=Document()
    other.add_paragraph('参考文献著录应采用 GB/T 7714-2025。')
    other.save(template)
    before=(written.read_bytes(),template.read_bytes())
    process=subprocess.run([sys.executable,'-B',str(engine),str(written),'--out',str(out),
                            '--official-template-evidence-docx',str(template)],
                           cwd=td,capture_output=True,text=True,timeout=120)
    self.assertEqual(process.returncode,0,process.stderr)
    self.assertEqual(before,(written.read_bytes(),template.read_bytes()))
    def read(name):return json.loads((out/(name+'.json')).read_bytes())
    clause,=read('requirement-clauses')
    self.assertEqual(clause['source_evidence_text'],prefix+rule)
    edition,=read('template-reconciliation')['bibliography_standard_edition']
    self.assertEqual(edition['status'],'manual_confirmation_required')
    self.assertIsNone(edition['school_adoption'])
    self.assertEqual(edition['explicit_template_different_years'],['2025'])
    question,=[q for q in read('questions') if q.get('source_type')=='bibliography_standard_edition_confirmation']
    self.assertEqual(question['clause_id'],clause['id'])
    self.assertEqual(question['source_text'],clause['source_span']['text'])
    self.assertEqual(question['evidence_ids'],[clause['source_span']['evidence_id']])
    self.assertEqual(question['template_evidence_ids'],[item['id'] for item in edition['template_mentions']])
    self.assertIn('bibliography_standard_edition_confirmation_required',
                  [v['type'] for v in read('format-spec')['blocking_errors']])

if __name__=='__main__': unittest.main(verbosity=2)
