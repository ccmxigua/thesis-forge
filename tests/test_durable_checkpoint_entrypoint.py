import hashlib,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path
from zipfile import ZipFile
from docx import Document
R=Path(__file__).resolve().parents[1]; py=sys.executable
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def test_restore_prepared_session_from_verified_distribution():
 with tempfile.TemporaryDirectory() as tmp:
  base=Path(tmp).resolve(); physical=base/'physical-parent';physical.mkdir()
  alias=base/'macOS-style-parent-alias';alias.symlink_to(physical,target_is_directory=True)
  # Use the SAME alias spelling from input/preparation through restore, even on Linux.
  case=alias/'private-case';case.mkdir(); store=base/'private-vault';store.mkdir(mode=0o700)
  runtime=base/'installed';runtime.mkdir(); z=case/'approved-repair.zip'
  def cmd(*a,loc=None):
   r=subprocess.run([py,'-B',str((loc or runtime)/'scripts'/a[0]),*map(str,a[1:])],text=True,capture_output=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
   if r.returncode: raise AssertionError((r.returncode,r.stderr[-1500:],r.stdout[-2300:]))
   return json.loads(r.stdout)
  cmd('skill_bundle.py','build','--output',z,loc=R)
  with ZipFile(z) as zz:zz.extractall(runtime)
  assert cmd('skill_bundle.py','verify')['status']=='pass'
  campaign=case/'campaign'; cid=cmd('validation_budget.py','init','--campaign',campaign)['campaign_id']
  work=case/'work'
  req=case/'anonymous-spec.docx';doc=Document();doc.add_paragraph('正文使用宋体，小四号。');doc.save(req)
  src=case/'anonymous-input.docx';doc=Document();doc.add_heading('第1章 绪论',1);doc.add_paragraph('这是合成的无个体身份测试文本。');doc.save(src)
  template=case/'style-template.docx';doc=Document();doc.add_paragraph('Synthetic template');doc.save(template)
  info=cmd('current_session.py','run',req,src,'--style-template',template,'--work-dir',work,'--campaign',campaign,'--author-task-id','synthetic-durability')
  assert info['next_action']=='semantic_response',info
  assert json.loads((work/'current-session.json').read_bytes())['input']==str(src.resolve())
  companion=case/'explicit-companion.txt';companion.write_text('synthetic included resource')
  rid=info['binding']['run_id'];ledger=campaign/'validation-budget.json'; l0=digest(ledger)
  receipt=cmd('durable_checkpoint.py','protect','--case-root',case,'--store',store,'--campaign',campaign,'--campaign-id',cid,'--run-id',rid,'--work-dir',work,'--runtime-archive',z,'--runtime-sha256',digest(z),'--ledger-sha256',l0,'--include',companion,'--confirmed-private-durable-store')
  assert receipt['can_execute'] is False and receipt['case_root']==str(case.resolve())
  r=cmd('validation_budget.py','reserve','--campaign',campaign,'--operation-id','synthetic-check','--kind','candidate','--candidate-id',rid)
  assert r['can_execute'] is True
  evidence=case/'observation.json';evidence.write_text(json.dumps({'evidence_refs':['synthetic test only']}))
  cmd('validation_budget.py','record','--campaign',campaign,'--operation-id','synthetic-check','--outcome','unknown','--evidence',evidence)
  before=cmd('current_session.py','status','--work-dir',work); l1=digest(ledger); m=digest(runtime/'bundle-manifest.json')
  last=cmd('durable_checkpoint.py','status','--store',store,'--campaign-id',cid)
  assert last['head']!=receipt['head']
  shutil.rmtree(case)
  restored=cmd('durable_checkpoint.py','restore','--store',store,'--campaign-id',cid,'--run-id',rid,'--expected-head',last['head'],'--case-root',case)
  assert companion.read_text()=='synthetic included resource'
  assert restored['case_root']==str(case.resolve())
  assert restored['head']!=last['head'] and restored['restored_from']==last['head'] and digest(ledger)==l1
  assert cmd('durable_checkpoint.py','locate','--store',store,'--case-root',case)['head']==restored['head']
  # Reinstall the exact original archive, independent of both ephemeral case and runtime.
  shutil.rmtree(runtime);runtime.mkdir()
  with ZipFile(z) as zz: zz.extractall(runtime)
  status=cmd('current_session.py','resume','--work-dir',work)
  assert before==status and status['budgets']['used']['candidate']==1
  ready=cmd('startup_readiness.py','--manifest-sha256',m,'--campaign',campaign,'--campaign-id',cid,'--ledger-sha256',l1,'--phase','resume','--work-dir',work,'--run-id',rid)
  assert ready['status']=='ready' and ready['can_execute'] is False
  assert cmd('validation_budget.py','reserve','--campaign',campaign,'--operation-id','synthetic-check','--kind','candidate','--candidate-id',rid)['can_execute'] is False
  assert not status['submission_ready'] and not ready['can_execute']

  # Formal, separate same-campaign preparation; ordinary startup validates the
  # new run under the package actually invoked, with no reset of the first charge.
  ev=case/'work'/'test-observation.json';ev.write_text(json.dumps({'evidence_refs':['synthetic settled outcome']}))
  cmd('validation_budget.py','record','--campaign',campaign,'--operation-id','synthetic-check','--outcome','failed','--evidence',ev)
  previous=cmd('durable_checkpoint.py','status','--store',store,'--campaign-id',cid)
  newer=case/'new-work'
  new=cmd('current_session.py','run',req,src,'--style-template',template,'--work-dir',newer,'--campaign',campaign)
  rid2=new['binding']['run_id'];assert new['next_action']=='semantic_response'
  adopted=cmd('durable_checkpoint.py','adopt-run','--campaign',campaign,'--campaign-id',cid,'--from-run',rid,
      '--expected-head',previous['head'],'--ledger-sha256',digest(ledger),'--work-dir',newer,'--run-id',rid2,
      '--runtime-archive',z,'--runtime-sha256',digest(z),'--authorization-ref','synthetic authorized handover',
      '--new-preparation-authorized')
  assert adopted['run_id']==rid2 and not adopted['can_execute'] and adopted['ledger_sha256']==previous['ledger_sha256']
  shutil.rmtree(case)
  cmd('durable_checkpoint.py','restore','--store',store,'--campaign-id',cid,'--run-id',rid2,'--expected-head',adopted['head'],'--case-root',case)
  assert (work/'current-session.json').is_file() and cmd('current_session.py','resume','--work-dir',newer)['budgets']['used']['candidate']==1
