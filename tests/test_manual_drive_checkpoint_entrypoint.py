"""Actual distributed preparation, semantic merge, candidate generation and restore."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile
import subprocess
import sys
from docx import Document

from tests.test_manual_drive_checkpoint import Flow, ROOT, sha, write_json


def test_real_packaged_generation_waits_for_intent_and_outcome_readback(tmp_path):
    base=tmp_path.resolve()
    case=base/'only-synthetic-case';case.mkdir()
    bundle=case/'approved.zip'
    installed=base/'installed';installed.mkdir()
    def cmd(script,*args, source=installed, returncode=0):
        p=subprocess.run([sys.executable,'-B',str(source/'scripts'/script),*map(str,args)],
                         text=True,capture_output=True,timeout=60,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        assert p.returncode==returncode, (p.args,p.stdout,p.stderr)
        return json.loads(p.stdout)
    cmd('skill_bundle.py','build','--output',bundle,source=ROOT)
    with ZipFile(bundle) as z:z.extractall(installed)
    assert cmd('skill_bundle.py','verify')['status']=='pass'
    spec=case/'private-test-spec.docx'
    d=Document();d.add_paragraph('本行仅为合成测试中的说明标题。');d.save(spec)
    source=case/'private-test-source.docx'
    d=Document();d.add_heading('第1章 绪论',1);d.add_paragraph('这里是独立生成的匿名合成正文。');d.save(source)
    camp=case/'campaign';work=case/'work'
    cid=cmd('validation_budget.py','init','--campaign',camp)['campaign_id']
    # This synthetic case deliberately supplies written requirements only, not a school template.
    result=cmd('current_session.py','run',spec,source,'--campaign',camp,'--work-dir',work,'--requirements-only')
    assert result['next_action']=='semantic_response',result
    rid=result['binding']['run_id'];store=base/'volatile';store.mkdir(mode=0o700)
    children=[]
    f=Flow(SimpleNamespace(root=case,camp=camp,cid=cid,rid=rid,work=work,store=store,runtime=bundle,
                           ledger=camp/'validation-budget.json',addCleanup=children.append))
    f.command=lambda action,*opts:[sys.executable,'-B',str(installed/'scripts/manual_drive_checkpoint.py'),action,*map(str,opts)]
    try:
        p,q=f.start_protect();f.settle(p,q)
        review=work/'review/requirements'
        for chunk in json.loads((review/'llm-request-chunks.json').read_text()):
            write_json(review/chunk['batch']['response_filename'],{
                'contract_version':'3.0','provenance':chunk['provenance'],'requirements':[],
                'clause_reviews':[{'clause_id':c['id'],'classification':'informational',
                                   'reason':'The synthetic paragraph is a heading, not a format instruction.'}
                                  for c in chunk['clauses']],
                'unsupported_items':[],'reported_conflicts':[]})
        p,q=f.start_work('merge');f.settle(p,q)
        assert cmd('current_session.py','status','--work-dir',work)['next_action']=='prepare_semantic_review'
        p,q=f.start_work('prepare-semantic');ready,_,_=f.settle(p,q)
        assert ready['next_action']=='generate_candidate',ready
        blocked=cmd('current_session.py','generate','--work-dir',work,'--local-only','--operation-id','cannot-bypass',returncode=1)
        assert blocked['can_execute'] is False
        earlier_q=set(f.exchange.glob('*.request.json'))
        p,q=f.start_work('generate','--operation-id','official-synthetic-attempt')
        outcome=work/'candidate/review.docx'
        assert not outcome.exists()
        charge,_=f.witness(q);f.release(q,charge)
        final_request=f.wait_for_request(p,earlier_q|{q})
        assert json.loads(final_request.read_text())['phase']=='ACK'
        assert p.poll() is None and outcome.is_file()
        actual, ack, downloaded=f.settle(p,final_request)
        assert actual['budgets']['used']['candidate']==1 and actual['submission_ready'] is False
        candidate_sha=sha(outcome)
        lost=case.with_name('retired synthetic writer');case.rename(lost)
        spool=base/'new-volatile';spool.mkdir(mode=0o700)
        p,q=f.start_restore(downloaded,ack['receipt_file'],spool=spool)
        assert not case.exists()
        f.settle(p,q)
        assert sha(outcome)==candidate_sha
        assert cmd('current_session.py','resume','--work-dir',work)['budgets']['used']['candidate']==1
        assert cmd('startup_readiness.py','--manifest-sha256',sha(installed/'bundle-manifest.json'),'--campaign',camp,
                   '--campaign-id',cid,'--ledger-sha256',sha(camp/'validation-budget.json'),
                   '--phase','resume','--work-dir',work,'--run-id',rid)['status']=='ready'
    finally:
        for cleanup in reversed(children):cleanup()
