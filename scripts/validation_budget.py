#!/usr/bin/env python3
"""Atomic, explicit campaign reservations. Uncertain execution is never refunded."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile
import uuid
from semantic_contract import strict_json_read, strict_json_dumps, sha256_json
import validation_budget_extension as renewal

LIMITS={'candidate':2,'full_render':2,'wps_acceptance':1}
KINDS=set(LIMITS)
OUTCOMES={'reserved','completed','failed','unknown','not_executed'}


def atomic_json(path: Path, value: dict) -> None:
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.state-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            stream.write(strict_json_dumps(value,indent=2,sort_keys=True)+'\n');stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


@contextmanager
def _locked(campaign: Path):
    campaign=Path(campaign).resolve()
    if not campaign.is_dir():raise ValueError('initialize campaign explicitly before use')
    with (campaign/'.budget.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        yield campaign/'validation-budget.json'


def _validate(state: dict) -> dict:
    if not isinstance(state,dict) or state.get('schema_version') not in ('thesis-validation-budget/v1',renewal.SCHEMA):
        raise ValueError('invalid validation campaign')
    keys={'schema_version','campaign_id','limits','operations'}
    if state['schema_version']==renewal.SCHEMA:keys.add('renewals')
    if set(state)!=keys or state['limits']!=LIMITS or not isinstance(state['operations'],dict):
        raise ValueError('invalid validation campaign')
    for op in state['operations'].values():
        if not isinstance(op,dict) or set(op)!={'candidate_id','kind','outcome','evidence'} or op['kind'] not in KINDS or op['outcome'] not in OUTCOMES:
            raise ValueError('invalid validation operation')
    if state['schema_version']==renewal.SCHEMA:renewal.verify_extension(state)
    return state


def _read_state(path):
    state=_validate(strict_json_read(path))
    renewal.require_head(path,state)
    if state['schema_version']==renewal.SCHEMA:renewal.reject_protected(path.parent)
    return state


def _write_renewed(path,state):
    renewal.reject_protected(path.parent)
    _validate(state)
    # Head first: any interrupted cross-file commit mismatches and blocks.
    for target,value in ((path.parent/renewal.HEAD,renewal.head_record(state)),(path,state)):
        atomic_json(target,value)
        directory=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(directory)
        finally:os.close(directory)


def append_renewal(campaign,payload,*,signature=None,owner_observed=False,expected_grant_sha256=None,
                   owner_ref=None,owner_observed_at=None,owner_choice_sha256=None):
    p=renewal.parse_grant(payload)
    authority=renewal.authorization(p,signature=signature,owner_observed=owner_observed,
        expected_grant_sha256=expected_grant_sha256,owner_ref=owner_ref,
        owner_observed_at=owner_observed_at,owner_choice_sha256=owner_choice_sha256)
    with _locked(campaign) as path:
        renewal.reject_protected(path.parent)
        state=_read_state(path)
        grants=state.get('renewals',[])
        if not grants:
            used=_summary(state)['used']
            if used['candidate']!=LIMITS['candidate'] or any(
                counts[k]!=LIMITS[k] for counts in used['by_candidate'].values()
                for k in ('full_render','wps_acceptance')):
                raise ValueError('base_campaign_not_fully_exhausted')
        if p['campaign_id']!=state['campaign_id'] or p['prior_ledger_sha256']!=hashlib.sha256(path.read_bytes()).hexdigest() or p['prior_operations_sha256']!=sha256_json(state['operations']) or p['prior_grant_ids']!=[x['grant']['grant_id'] for x in grants]:
            raise ValueError('approval_prior_ledger_pin_mismatch')
        import copy
        grants.append({'grant':p,'authority':authority,'prior_operations':copy.deepcopy(state['operations'])})
        state['schema_version']=renewal.SCHEMA;state['renewals']=grants
        _write_renewed(path,state)
        return {'status':'renewed','campaign_id':state['campaign_id'],'grant_id':p['grant_id'],
                'authority_method':authority['method'],'slots':p['slots']}


def initialize_campaign(campaign: Path) -> dict:
    campaign=Path(campaign);campaign.mkdir(parents=True,exist_ok=True)
    with _locked(campaign) as path:
        if path.exists():return _read_state(path)
        if os.path.lexists(campaign/renewal.HEAD):raise ValueError('renewed_ledger_missing')
        from durable_checkpoint import MARK, MANUAL_ENROLLMENT
        if any(os.path.lexists(campaign/n) for n in (MARK,MANUAL_ENROLLMENT)):
            raise ValueError('protected_campaign_ledger_missing: restore the exact head, never initialize')
        state={'schema_version':'thesis-validation-budget/v1','campaign_id':str(uuid.uuid4()),'limits':dict(LIMITS),'operations':{}}
        atomic_json(path,state);return state


def _summary(state: dict) -> dict:
    charged=[op for op in state['operations'].values() if op['outcome']!='not_executed']
    candidates={op['candidate_id'] for op in charged if op['kind']=='candidate'}
    result={'campaign_id':state['campaign_id'],'limits':state['limits'],
            'used':{'candidate':len(candidates),'by_candidate':{c:{k:sum(op['candidate_id']==c and op['kind']==k for op in charged) for k in ('full_render','wps_acceptance')} for c in sorted(candidates)}},
            'operations':state['operations']}
    if state['schema_version']==renewal.SCHEMA:
        result['diagnostic_only']=True
        result['renewals']=[{'grant_id':x['grant']['grant_id'],'candidate_id':x['grant']['candidate_id'],
            'authority_method':x['authority']['method'],'slots':x['grant']['slots'],
            'consumed_slots':{slot:state['operations'][oid]['outcome'] for slot,oid in x['grant']['slots'].items()
                              if oid in state['operations']}} for x in state['renewals']]
    return result


def read_budget(campaign: Path, *, allow_diagnostic=False) -> dict:
    path=Path(campaign)/'validation-budget.json'
    if not path.is_file():raise ValueError('initialize campaign explicitly before use')
    state=_read_state(path)
    if state['schema_version']==renewal.SCHEMA and not allow_diagnostic:
        raise ValueError('diagnostic_renewal_not_production_budget')
    return _summary(state)


def _write_operation(path: Path, state: dict) -> None:
    # Called under the existing exclusive campaign lock. Write through the
    # complete protected state BEFORE granting any budgeted side effect.
    if state['schema_version']==renewal.SCHEMA:
        _write_renewed(path,state);return
    from durable_checkpoint import MARK, MANUAL_ENROLLMENT, refresh_locked
    if os.path.lexists(path.parent / MANUAL_ENROLLMENT) and not os.path.lexists(path.parent / MARK):
        raise ValueError('manual_enrollment_requires_authoritative_recovery')
    if os.path.lexists(path.parent / MARK):
        data=(strict_json_dumps(state,indent=2,sort_keys=True)+'\n').encode('utf-8')
        refresh_locked(path.parent,data)
    atomic_json(path,state)


def reservation_block_reason(state: dict, candidate_id: str, kind: str) -> str | None:
    charged=[op for op in state['operations'].values() if op['outcome']!='not_executed']
    candidates={op['candidate_id'] for op in charged if op['kind']=='candidate'}
    reason=None
    if kind=='candidate':
        if candidate_id in candidates:reason='candidate_already_reserved'
        elif len(candidates)>=LIMITS['candidate']:reason='candidate_limit_reached'
    elif candidate_id not in candidates:reason='candidate_not_reserved'
    elif sum(op['candidate_id']==candidate_id and op['kind']==kind for op in charged)>=LIMITS[kind]:reason=f'{kind}_limit_reached'
    return reason


def reserve_operation(campaign: Path,candidate_id: str,kind: str,operation_id: str,*,editor=None,candidate_file=None) -> dict:
    if kind not in KINDS or not all(isinstance(v,str) and v.strip() and len(v)<256 for v in (candidate_id,operation_id)):
        raise ValueError('invalid operation identity or kind')
    with _locked(campaign) as path:
        if not path.is_file():raise ValueError('initialize campaign explicitly before use')
        from durable_checkpoint import MARK, read_marker
        if os.path.lexists(path.parent/MARK) and read_marker(path.parent)['plan']['run_id']!=candidate_id:
            return {'status':'blocked','can_execute':False,'reason':'protected_run_mismatch'}
        state=_read_state(path);ops=state['operations']
        if operation_id in ops:
            old=ops[operation_id]
            if old['candidate_id']!=candidate_id or old['kind']!=kind:raise ValueError('operation identity conflict')
            return {'status':old['outcome'],'can_execute':False,'operation_id':operation_id,'replayed':True}
        if state['schema_version']==renewal.SCHEMA:
            allowed=renewal.verify_extension(state)
            grant,slot=allowed.get(operation_id,(None,None))
            if grant is None:return {'status':'blocked','can_execute':False,'reason':'unapproved_renewal_operation'}
            if grant['candidate_id']!=candidate_id or renewal.SLOTS[slot]!=(kind,editor):
                raise ValueError('renewal_operation_scope_mismatch')
            if candidate_file is None or renewal.candidate_file_sha(candidate_file)!=grant['candidate_sha256']:
                raise ValueError('renewal_candidate_hash_mismatch')
            if slot!='candidate' and ops.get(grant['slots']['candidate'],{}).get('outcome')!='completed':
                return {'status':'blocked','can_execute':False,'reason':'renewal_candidate_not_bound'}
            if slot=='wps_acceptance' and ops.get(grant['slots']['wps'],{}).get('outcome') not in {'reserved','completed'}:
                return {'status':'blocked','can_execute':False,'reason':'renewal_wps_full_render_not_reserved_or_completed'}
            reason=None
        else:reason=reservation_block_reason(state,candidate_id,kind)
        if reason:return {'status':'blocked','can_execute':False,'reason':reason}
        ops[operation_id]={'candidate_id':candidate_id,'kind':kind,'outcome':'reserved','evidence':{}}
        _write_operation(path,state)
        return {'status':'reserved','can_execute':True,'operation_id':operation_id,'replayed':False}


def record_operation(campaign: Path,operation_id: str,outcome: str,evidence: dict) -> dict:
    if outcome not in OUTCOMES-{'reserved'} or not isinstance(evidence,dict):raise ValueError('invalid operation outcome')
    if not isinstance(evidence.get('evidence_refs'),list) or not evidence['evidence_refs'] or not all(isinstance(x,str) and x for x in evidence['evidence_refs']):
        raise ValueError('outcome requires evidence references')
    if outcome=='not_executed' and evidence.get('execution_confirmed') is not False:
        raise ValueError('refund requires affirmative evidence of non-execution')
    with _locked(campaign) as path:
        state=_read_state(path);op=state['operations'].get(operation_id)
        if op is None:raise ValueError('unknown operation')
        if op['outcome'] in {'completed','failed','not_executed'}:
            if op['outcome']==outcome and op['evidence']==evidence:return dict(op)
            raise ValueError('terminal outcome is immutable')
        if state['schema_version']==renewal.SCHEMA:
            allowed=renewal.verify_extension(state)
            if outcome=='not_executed':raise ValueError('renewal_never_refunds_operations')
            if operation_id in allowed:
                grant,slot=allowed[operation_id]
                renewal.validate_outcome(evidence,grant,renewal.SLOTS[slot][1],outcome)
        op.update(outcome=outcome,evidence=evidence);_write_operation(path,state);return dict(op)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['init','status','reserve','record','renew']);p.add_argument('--campaign',type=Path,required=True)
    p.add_argument('--candidate-id');p.add_argument('--kind',choices=sorted(KINDS));p.add_argument('--operation-id');p.add_argument('--outcome',choices=sorted(OUTCOMES-{'reserved'}));p.add_argument('--evidence',type=Path)
    p.add_argument('--local-only',action='store_true',help='explicit single-host exception for an unprotected campaign')
    p.add_argument('--grant',type=Path);p.add_argument('--signature',type=Path)
    p.add_argument('--owner-observed',action='store_true')
    p.add_argument('--expected-grant-sha256');p.add_argument('--owner-ref')
    p.add_argument('--owner-observed-at');p.add_argument('--owner-choice-sha256')
    p.add_argument('--editor',choices=['word','wps']);p.add_argument('--candidate-file',type=Path)
    a=p.parse_args()
    if a.command in ('reserve','record'):
        from durable_checkpoint import MARK, MANUAL_ENROLLMENT, read_marker
        try:
            if os.path.lexists(a.campaign/MANUAL_ENROLLMENT) and not os.path.lexists(a.campaign/MARK):
                raise ValueError('manual_enrollment_requires_authoritative_recovery')
            if not a.local_only or os.path.lexists(a.campaign/MARK):
                m=read_marker(a.campaign)
                if m['plan'].get('checkpoint_mode'):
                    from manual_drive_checkpoint import active
                    active()
        except (ValueError,KeyError,TypeError,OSError) as exc:
            print(strict_json_dumps({'status':'blocked','reason':'durable_checkpoint_required','detail':str(exc),'can_execute':False}))
            return 2
    if a.command=='renew':
        if not a.local_only:raise ValueError('renewal_requires_explicit_single_host_scope')
        import base64
        r=append_renewal(a.campaign,strict_json_read(a.grant),
            signature=base64.b64encode(a.signature.read_bytes()).decode() if a.signature else None,
            owner_observed=a.owner_observed,expected_grant_sha256=a.expected_grant_sha256,
            owner_ref=a.owner_ref,owner_observed_at=a.owner_observed_at,owner_choice_sha256=a.owner_choice_sha256)
    elif a.command=='init':r=initialize_campaign(a.campaign)
    elif a.command=='status':r=read_budget(a.campaign,allow_diagnostic=True)
    elif a.command=='reserve':r=reserve_operation(a.campaign,a.candidate_id,a.kind,a.operation_id,editor=a.editor,candidate_file=a.candidate_file)
    else:r=record_operation(a.campaign,a.operation_id,a.outcome,strict_json_read(a.evidence))
    print(strict_json_dumps(r,indent=2));return 1 if r.get('status')=='blocked' else 0

if __name__=='__main__':raise SystemExit(main())
