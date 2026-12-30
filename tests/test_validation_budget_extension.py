import base64
import concurrent.futures
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

SCRIPTS=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(SCRIPTS))
import validation_budget as budget
import validation_budget_extension as ext
from semantic_contract import canonical_json, sha256_json


def sha(b):return hashlib.sha256(b).hexdigest()


@pytest.fixture
def campaign(tmp_path):
    camp=tmp_path/'campaign'
    budget.initialize_campaign(camp)
    for n in (1,2):
        cid=f'base-{n}'
        for kind,oid in [('candidate',cid),('full_render',f'{cid}-word'),('full_render',f'{cid}-wps'),('wps_acceptance',f'{cid}-accept')]:
            assert budget.reserve_operation(camp,cid,kind,oid)['can_execute']
            budget.record_operation(camp,oid,'unknown' if oid.endswith('wps') else 'completed',{'evidence_refs':[oid]})
    candidate=tmp_path/'anonymous.docx'
    candidate.write_bytes(b'Synthetic anonymous bytes only')
    return camp,candidate


def grant(camp,candidate,n='3'):
    p=camp/'validation-budget.json'; raw=p.read_bytes(); state=json.loads(raw)
    return {'schema_version':ext.GRANT_SCHEMA,'campaign_id':state['campaign_id'],
            'grant_id':f'grant-{n}','authorization_ref':f'synthetic-owner-event-{n}',
            'authorization_observed_at':'2026-01-01T00:00:01Z','authorization_choice_sha256':sha(b'Approved synthetic test'),
            'prior_ledger_sha256':sha(raw),'prior_operations_sha256':sha256_json(state['operations']),
            'prior_grant_ids':[i['grant']['grant_id'] for i in state.get('renewals',[])],
            'candidate_id':f'synthetic-{n}','candidate_sha256':sha(candidate.read_bytes()),
            'slots':{s:f'{s}-{n}' for s in ext.SLOTS},'scope':'single-host-anonymous-native-diagnostic'}


def host(p):
    return dict(owner_observed=True,expected_grant_sha256=sha256_json(p),owner_ref=p['authorization_ref'],
                owner_observed_at=p['authorization_observed_at'],owner_choice_sha256=p['authorization_choice_sha256'])


def reserve(camp,candidate,p,slot):
    kind,editor=ext.SLOTS[slot]
    return budget.reserve_operation(camp,p['candidate_id'],kind,p['slots'][slot],editor=editor,candidate_file=candidate)


def evidence(p,slot):
    return dict(candidate_sha256=p['candidate_sha256'],editor=ext.SLOTS[slot][1],
                evidence_refs=['synthetic-only'],saved_docx_sha256='a'*64,pdf_sha256='b'*64)


def bind(camp,candidate,p):
    assert reserve(camp,candidate,p,'candidate')['can_execute']
    budget.record_operation(camp,p['slots']['candidate'],'completed',evidence(p,'candidate'))


def test_owner_asserted_exact_slots_preserve_base(campaign):
    c,f=campaign; p=grant(c,f)
    before=budget.read_budget(c,allow_diagnostic=True); assert before['used']['candidate']==2
    assert not budget.reserve_operation(c,'new','candidate','new')['can_execute']
    assert budget.append_renewal(c,p,**host(p))['authority_method'].endswith('unverified_cryptographically')
    assert budget.read_budget(c,allow_diagnostic=True)['operations']==before['operations']
    assert not reserve(c,f,p,'word')['can_execute']
    bind(c,f,p)
    assert not reserve(c,f,p,'wps_acceptance')['can_execute']
    assert reserve(c,f,p,'word')['can_execute']
    budget.record_operation(c,p['slots']['word'],'unknown',evidence(p,'word'))
    assert not reserve(c,f,p,'word')['can_execute']
    with pytest.raises(ValueError,match='never_refunds'):
        budget.record_operation(c,p['slots']['word'],'not_executed',{'execution_confirmed':False,'evidence_refs':['synthetic']})
    assert reserve(c,f,p,'wps')['can_execute']
    assert reserve(c,f,p,'wps_acceptance')['can_execute']
    with pytest.raises(ValueError,match='not_bound'):
        budget.record_operation(c,p['slots']['wps_acceptance'],'completed',evidence(p,'wps_acceptance'))
    budget.record_operation(c,p['slots']['wps'],'completed',evidence(p,'wps'))
    budget.record_operation(c,p['slots']['wps_acceptance'],'completed',evidence(p,'wps_acceptance'))
    assert budget.read_budget(c,allow_diagnostic=True)['renewals'][0]['consumed_slots']=={'candidate':'completed','word':'unknown','wps':'completed','wps_acceptance':'completed'}
    assert not budget.reserve_operation(c,p['candidate_id'],'full_render','unapproved',editor='word',candidate_file=f)['can_execute']
    assert not budget.reserve_operation(c,'another','candidate','another')['can_execute']


@pytest.mark.parametrize('mutation',['missing','grant_pin','ref','choice','time','prior','campaign','extra_slot','duplicate_id','protected'])
def test_unapproved_or_mismatched_claim_does_not_write(campaign,mutation):
    c,f=campaign;p=grant(c,f); path=c/'validation-budget.json'; before=path.read_bytes(); opts=host(p)
    if mutation=='missing':opts={}
    elif mutation=='grant_pin':opts['expected_grant_sha256']='0'*64
    elif mutation=='ref':opts['owner_ref']='wrong'
    elif mutation=='choice':opts['owner_choice_sha256']='0'*64
    elif mutation=='time':opts['owner_observed_at']='wrong'
    elif mutation=='prior':p['prior_ledger_sha256']='0'*64;opts=host(p)
    elif mutation=='campaign':p['campaign_id']=str(uuid4());opts=host(p)
    elif mutation=='extra_slot':p['slots']['extra']='extra';opts=host(p)
    elif mutation=='duplicate_id':p['slots']['word']=p['slots']['wps'];opts=host(p)
    elif mutation=='protected':
        from durable_checkpoint import MARK
        (c/MARK).write_text('{}')
    with pytest.raises(ValueError):budget.append_renewal(c,p,**opts)
    assert path.read_bytes()==before and not (c/ext.HEAD).exists()


def test_concurrent_approval_and_reservation_no_double_charge(campaign):
    c,f=campaign;p=grant(c,f)
    def attempt(_):
        try:return budget.append_renewal(c,p,**host(p))['status']
        except ValueError:return 'blocked'
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(attempt,range(4))).count('renewed')==1
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _:reserve(c,f,p,'candidate')['can_execute'],range(4))).count(True)==1


def test_replay_stale_ledger_unknown_slots_tamper(campaign):
    c,f=campaign;p=grant(c,f); path=c/'validation-budget.json'; old=path.read_bytes()
    budget.append_renewal(c,p,**host(p)); bind(c,f,p)
    snapshot=path.read_bytes()
    with pytest.raises(ValueError):budget.append_renewal(c,p,**host(p))
    assert path.read_bytes()==snapshot
    path.write_bytes(old)
    with pytest.raises(ValueError,match='rollback'):budget.read_budget(c,allow_diagnostic=True)
    path.write_bytes(snapshot)
    d=json.loads(snapshot);d['operations'].pop('base-1-wps');path.write_text(json.dumps(d))
    with pytest.raises(ValueError):budget.read_budget(c,allow_diagnostic=True)
    path.write_bytes(snapshot)
    d=json.loads(snapshot);d['renewals'][0]['grant']['slots']['word']='changed';path.write_text(json.dumps(d))
    with pytest.raises(ValueError):budget.read_budget(c,allow_diagnostic=True)
    path.write_bytes(snapshot);(c/ext.HEAD).unlink()
    with pytest.raises(ValueError,match='head_missing'):budget.read_budget(c,allow_diagnostic=True)
    with pytest.raises(ValueError):budget.initialize_campaign(c)


def test_scope_candidate_hash_role_and_outcome(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p))
    with pytest.raises(ValueError,match='scope'):budget.reserve_operation(c,p['candidate_id'],'full_render',p['slots']['word'],editor='wps',candidate_file=f)
    f.write_bytes(b'changed')
    with pytest.raises(ValueError,match='candidate_hash'):reserve(c,f,p,'candidate')
    f.write_bytes(b'Synthetic anonymous bytes only')
    bind(c,f,p);assert reserve(c,f,p,'word')['can_execute']
    ev=evidence(p,'word');ev['editor']='wps'
    with pytest.raises(ValueError,match='scope'):budget.record_operation(c,p['slots']['word'],'completed',ev)
    assert budget.read_budget(c,allow_diagnostic=True)['operations'][p['slots']['word']]['outcome']=='reserved'


def test_additional_approval_preserves_prior_extension(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p));bind(c,f,p)
    assert reserve(c,f,p,'word')['can_execute'];budget.record_operation(c,p['slots']['word'],'unknown',evidence(p,'word'))
    p2=grant(c,f,'4');budget.append_renewal(c,p2,**host(p2));bind(c,f,p2)
    assert not reserve(c,f,p,'word')['can_execute']
    assert budget.read_budget(c,allow_diagnostic=True)['renewals'][0]['consumed_slots']['word']=='unknown'
    p3=grant(c,f,'5');p3['authorization_ref']=p['authorization_ref']
    with pytest.raises(ValueError):budget.append_renewal(c,p3,**host(p3))


def test_external_signature_and_tamper(campaign,tmp_path,monkeypatch):
    c,f=campaign;p=grant(c,f);key=tmp_path/'synthetic-key'
    subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
    trust=tmp_path/'synthetic-allowed-signers'
    trust.write_text(ext.PRINCIPAL+' '+' '.join(key.with_suffix('.pub').read_text().split()[:2])+'\n')
    trust.chmod(0o600)
    monkeypatch.setattr(ext,'_trust_path',lambda:trust)
    body=tmp_path/'synthetic-grant.json';body.write_bytes(canonical_json(p))
    subprocess.run(['/usr/bin/ssh-keygen','-Y','sign','-f',str(key),'-n',ext.NAMESPACE,str(body)],check=True,capture_output=True)
    sig=base64.b64encode(Path(str(body)+'.sig').read_bytes()).decode()
    p['candidate_id']='altered'
    with pytest.raises(ValueError,match='signature'):budget.append_renewal(c,p,signature=sig)
    p['candidate_id']='synthetic-3'
    assert budget.append_renewal(c,p,signature=sig)['authority_method']=='pinned_signature'
    assert budget.read_budget(c,allow_diagnostic=True)['renewals'][0]['authority_method']=='pinned_signature'
    trust.unlink()
    with pytest.raises(ValueError,match='unconfigured'):budget.read_budget(c,allow_diagnostic=True)


def test_interrupted_head_write_fails_closed(campaign,monkeypatch):
    c,f=campaign;p=grant(c,f); original=budget.atomic_json; old=(c/'validation-budget.json').read_bytes()
    def interrupt(path,value):
        if path.name=='validation-budget.json':raise OSError('synthetic interruption between head and ledger')
        return original(path,value)
    monkeypatch.setattr(budget,'atomic_json',interrupt)
    with pytest.raises(OSError):budget.append_renewal(c,p,**host(p))
    assert (c/'validation-budget.json').read_bytes()==old
    with pytest.raises(ValueError):budget.read_budget(c,allow_diagnostic=True)

def test_production_read_refuses_diagnostic_campaign(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p))
    with pytest.raises(ValueError,match='not_production_budget'):budget.read_budget(c)
    assert budget.read_budget(c,allow_diagnostic=True)['diagnostic_only']


def test_actual_cli_owner_pins_and_exact_role(campaign):
    c,f=campaign;p=grant(c,f);path=c.parent/'grant.json';path.write_text(json.dumps(p))
    def cli(*args):
        return subprocess.run([sys.executable,'-B',str(SCRIPTS/'validation_budget.py'),*args,'--campaign',str(c)],
                              capture_output=True,text=True)
    assert cli('renew','--grant',str(path),'--local-only').returncode!=0
    args=['renew','--grant',str(path),'--local-only','--owner-observed','--expected-grant-sha256',sha256_json(p),
          '--owner-ref',p['authorization_ref'],'--owner-observed-at',p['authorization_observed_at'],
          '--owner-choice-sha256',p['authorization_choice_sha256']]
    r=cli(*args);assert r.returncode==0,r.stderr
    assert json.loads(r.stdout)['status']=='renewed'
    assert cli(*args).returncode!=0
    r=cli('status');assert json.loads(r.stdout)['diagnostic_only']
    r=cli('reserve','--local-only','--candidate-id',p['candidate_id'],'--kind','candidate',
          '--operation-id',p['slots']['candidate'],'--candidate-file',str(f))
    assert json.loads(r.stdout)['can_execute']

def test_unspent_base_budget_is_not_silently_retired(tmp_path):
    c=tmp_path/'fresh';budget.initialize_campaign(c); f=tmp_path/'fixture';f.write_bytes(b'anon')
    p=grant(c,f);before=(c/'validation-budget.json').read_bytes()
    with pytest.raises(ValueError,match='not_fully_exhausted'):budget.append_renewal(c,p,**host(p))
    assert (c/'validation-budget.json').read_bytes()==before
    assert budget.reserve_operation(c,'old-normal','candidate','old-normal')['can_execute']

@pytest.mark.parametrize('suffix',[' ','\t','\n','\r','\x00','\u200b'])
@pytest.mark.parametrize('prefix',[False,True])
def test_owner_event_variant_cannot_replay(campaign,suffix,prefix):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p))
    fresh=grant(c,f,'4');fresh['authorization_ref']=(suffix+p['authorization_ref'] if prefix else p['authorization_ref']+suffix)
    before=(c/'validation-budget.json').read_bytes()
    with pytest.raises(ValueError):budget.append_renewal(c,fresh,**host(fresh))
    assert (c/'validation-budget.json').read_bytes()==before


def test_wps_precharged_acceptance_cannot_complete_without_matching_pdf(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p));bind(c,f,p)
    assert reserve(c,f,p,'wps')['can_execute'];assert reserve(c,f,p,'wps_acceptance')['can_execute']
    budget.record_operation(c,p['slots']['wps'],'completed',evidence(p,'wps'))
    wrong=evidence(p,'wps_acceptance');wrong['pdf_sha256']='c'*64
    with pytest.raises(ValueError,match='not_bound'):
        budget.record_operation(c,p['slots']['wps_acceptance'],'completed',wrong)
    assert budget.read_budget(c,allow_diagnostic=True)['operations'][p['slots']['wps_acceptance']]['outcome']=='reserved'
    budget.record_operation(c,p['slots']['wps_acceptance'],'completed',evidence(p,'wps_acceptance'))


def test_wps_unknown_render_can_be_recorded_with_precharged_acceptance(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p));bind(c,f,p)
    assert reserve(c,f,p,'wps')['can_execute'];assert reserve(c,f,p,'wps_acceptance')['can_execute']
    budget.record_operation(c,p['slots']['wps'],'unknown',evidence(p,'wps'))
    with pytest.raises(ValueError,match='not_bound'):
        budget.record_operation(c,p['slots']['wps_acceptance'],'completed',evidence(p,'wps_acceptance'))
    budget.record_operation(c,p['slots']['wps_acceptance'],'unknown',evidence(p,'wps_acceptance'))
    assert not reserve(c,f,p,'wps')['can_execute'] and not reserve(c,f,p,'wps_acceptance')['can_execute']


def test_wps_unknown_render_blocks_new_acceptance_precharge(campaign):
    c,f=campaign;p=grant(c,f);budget.append_renewal(c,p,**host(p));bind(c,f,p)
    assert reserve(c,f,p,'wps')['can_execute']
    budget.record_operation(c,p['slots']['wps'],'unknown',evidence(p,'wps'))
    assert not reserve(c,f,p,'wps_acceptance')['can_execute']
