#!/usr/bin/env python3
"""Manual private Drive handoff. The separately retained steward, not Drive, serializes writers."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, redirect_stdout
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import sys
import tempfile
import time
from uuid import uuid4
from zipfile import BadZipFile

sys.dont_write_bytecode = True
import durable_checkpoint as cp
from semantic_contract import canonical_json, strict_json_loads, strict_json_read
from validation_budget import _locked, _validate, atomic_json, reservation_block_reason

MODE = 'manual-drive-v1'
ARCHIVE_ID = cp.PORTABLE_ARCHIVE_ID  # Not a working vault.
REQUEST_SCHEMA = 'thesis-manual-drive-request/v1'
RECEIPT_SCHEMA = 'thesis-manual-drive-receipt/v1'
LIVE_RECEIPT = '.manual-drive-witness.json'
STABLE_PHASES = {'HEAD', 'ACK', 'TAKEOVER'}
DRIVER = None


def ensure(condition, reason):
    cp.check(condition, reason)


def private_dir(path):
    p = Path(path).resolve(strict=True)
    s = p.stat()
    ensure(p.is_dir() and s.st_uid == os.getuid() and not s.st_mode & 0o077,
           'owner_only_directory_required')
    return p


def disjoint(*paths):
    ensure(all(not a.is_relative_to(b) and not b.is_relative_to(a)
               for i,a in enumerate(paths) for b in paths[i+1:]), 'manual_scope_directories_overlap')


def pinned_sha(value):
    ensure(isinstance(value,str) and re.fullmatch(r'[a-f0-9]{64}',value), 'invalid_expected_sha')
    return value


def bounded_ref(value):
    ensure(isinstance(value,str) and value.strip()==value and 0<len(value)<=256 and
           not any(ord(c)<32 for c in value), 'invalid_external_reference')
    return value


def hash_json(obj):
    return cp.digest(canonical_json(obj))


def read_file(path):
    p = Path(path)
    ensure(p.is_file() and not p.is_symlink() and p.stat().st_uid == os.getuid() and
           p.stat().st_nlink == 1, 'input_must_be_owned_regular_file')
    return p


@contextmanager
def local_mutex(directory, name):
    with os.fdopen(os.open(directory/name,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),'rb+') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('manual_writer_or_steward_already_active') from exc
        yield


def ledger_state(db, record):
    out=io.BytesIO()
    cp.blob(db,record['ledger_sha256'],out=out)
    ledger=_validate(strict_json_loads(out.getvalue().decode()))
    ensure(ledger['campaign_id']==record['plan']['campaign_id'], 'capsule_wrong_ledger')
    return ledger


def pending_ops(ledger):
    return {key:op for key,op in ledger['operations'].items() if op['outcome'] in {'reserved','unknown'}}


def classify(previous, current, *, fresh=False, takeover=False):
    from validation_budget_extension import SCHEMA
    ensure(current.get('schema_version')!=SCHEMA and (previous is None or previous.get('schema_version')!=SCHEMA),
           'diagnostic_renewal_cannot_enter_manual_checkpoint')
    if previous is None:
        ensure(fresh and not current['operations'], 'manual_start_requires_new_unused_campaign')
        return 'HEAD', None
    ensure(previous['campaign_id']==current['campaign_id'] and previous['limits']==current['limits'],
           'manual_ledger_identity_changed')
    prior, now = previous['operations'], current['operations']
    if prior==now:
        ensure(not pending_ops(current), 'manual_ledger_has_unsettled_operation')
        return ('TAKEOVER' if takeover else 'HEAD'), None
    ensure(not takeover and not set(prior)-set(now), 'manual_ledger_rollback_or_takeover_changed_budget')
    changed=[key for key,op in now.items() if op!=prior.get(key)]
    ensure(len(changed)==1, 'manual_transition_must_change_one_operation')
    key=changed[0]; op=now[key]; before=prior.get(key)
    use={'operation_id':key, 'kind':op['kind'], 'candidate_id':op['candidate_id'], 'outcome':op['outcome']}
    if before is None:
        ensure(not pending_ops(previous) and op['outcome']=='reserved' and op['evidence']=={},
               'manual_ledger_has_unsettled_operation')
        ensure(reservation_block_reason(previous,op['candidate_id'],op['kind']) is None,
               'manual_precharge_exceeds_original_validation_budget')
        return 'INTENT', use
    ensure(before['kind']==op['kind'] and before['candidate_id']==op['candidate_id'] and
           before['outcome'] in {'reserved','unknown'} and op['outcome'] in {'completed','failed','unknown'} and
           op['evidence'].get('evidence_refs'), 'manual_refund_or_unproven_outcome_forbidden')
    return ('HOLD' if pending_ops(current) else 'ACK'), use


def lineage(db, h, cid):
    """Read an exact, contiguous campaign chain, never a live DB file copy."""
    history={}
    number=None
    project=None
    while h:
        ensure(h not in history, 'archive_lineage_loop')
        record=cp.receipt(db,pinned_sha(h),cid)
        plan=record['plan']
        ensure(plan.get('checkpoint_mode')==MODE and isinstance(record['generation'],int) and
               record['generation']>0, 'archive_is_not_manual_lineage')
        if number is None:
            number=record['generation']
            project=plan['root']
        ensure(record['generation']==number and number>0 and plan['root']==project,
               'archive_lineage_generation_or_project_mismatch')
        history[h]=record
        number-=1
        h=record['parent']
    ensure(history and number==0,'incomplete_archive_lineage')
    return history


def payloads(history):
    digests=set()
    for rec in history.values():
        files=rec['files']
        for name,(digest,mode) in files.items():
            cp.relative(name)
            ensure(isinstance(mode,int) and 0<=mode<=0o700, 'invalid_archive_file_mode')
            digests.add(pinned_sha(digest))
        for name in rec['dirs']:
            cp.relative(name)
        ensure(files[rec['plan']['campaign']+'/validation-budget.json'][0]==rec['ledger_sha256'] and
               files[rec['plan']['runtime']][0]==rec['plan']['runtime_sha256'], 'archive_manifest_binding_changed')
    return digests


def insert_history(source, destination, history):
    for h,r in history.items():
        destination.execute('INSERT INTO snapshot VALUES(?,?)',(h,canonical_json(r)))
    for digest in sorted(payloads(history)):
        row=source.execute('SELECT rowid,length(data) FROM blob WHERE digest=?',(digest,)).fetchone()
        ensure(row is not None,'archive_missing_blob')
        rowid,size=row
        target=destination.execute('INSERT INTO blob VALUES(?,zeroblob(?))',(digest,size))
        hasher=hashlib.sha256()
        if size:
            with source.blobopen('blob','data',rowid,readonly=True) as src, \
                 destination.blobopen('blob','data',target.lastrowid) as dst:
                while piece:=src.read(cp.CHUNK):
                    hasher.update(piece)
                    dst.write(piece)
        ensure(hasher.hexdigest()==digest,'archive_corrupt_blob')


def export_capsule(spool, dest, h, cid):
    # Filter via a consistent SQLite read transaction, then use the SQLite
    # backup API on that scoped snapshot. No unrelated vault pages or WAL files.
    with tempfile.TemporaryDirectory(prefix='.staging-',dir=dest.parent) as tmp:
        staged=Path(tmp)/'scoped.sqlite3'
        final=Path(tmp)/'sealed.sqlite3'
        for p in (staged, final):
            p.touch(mode=0o600,exist_ok=False)
        with cp.database(spool) as source, closing(sqlite3.connect(staged)) as filtered:
            ensure(cp.head(source,cid)[0]==h, 'manual_head_changed_before_export')
            history=lineage(source,h,cid)
            with filtered:
                filtered.execute(f'PRAGMA application_id={ARCHIVE_ID}')
                filtered.execute('CREATE TABLE blob(digest TEXT PRIMARY KEY,data BLOB NOT NULL)')
                filtered.execute('CREATE TABLE snapshot(head TEXT PRIMARY KEY,record BLOB NOT NULL)')
                filtered.execute('CREATE TABLE portable(campaign TEXT PRIMARY KEY,head TEXT NOT NULL)')
                insert_history(source,filtered,history)
                filtered.execute('INSERT INTO portable VALUES(?,?)',(cid,h))
            with closing(sqlite3.connect(final)) as target:
                filtered.backup(target)
        with final.open('rb') as raw:
            os.fsync(raw.fileno())
        size=final.stat().st_size
        sha=cp.file_digest(final)
        os.link(final,dest)
    cp.dir_sync(dest.parent)
    return sha,size


@contextmanager
def read_capsule(path, request):
    # Verify a local private copy before asking SQLite to parse anything; the
    # copied database is immutable and excludes sidecars/untrusted path races.
    with tempfile.TemporaryDirectory(prefix='thesis-manual-read-') as tmp:
        immutable=Path(tmp)/'archive.sqlite3'
        with read_file(path).open('rb') as raw, immutable.open('xb') as out:
            ensure(os.fstat(raw.fileno()).st_size==request['archive_bytes'],'archive_size_mismatch')
            h=hashlib.sha256()
            length=0
            while piece:=raw.read(cp.CHUNK):
                length+=len(piece)
                ensure(length<=request['archive_bytes'],'archive_size_mismatch')
                h.update(piece)
                out.write(piece)
        ensure(length==request['archive_bytes'] and h.hexdigest()==request['archive_sha256'],
               'archive_readback_sha_mismatch')
        with closing(sqlite3.connect(immutable.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            ensure(db.execute('PRAGMA application_id').fetchone()==(ARCHIVE_ID,) and
                   db.execute('PRAGMA quick_check').fetchall()==[('ok',)], 'invalid_portable_archive_database')
            ensure(db.execute("SELECT name,type FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
                   ==[('blob','table'),('portable','table'),('snapshot','table')], 'archive_unexpected_database_members')
            checkpoint=request['checkpoint']
            h,cid=checkpoint['head'],checkpoint['campaign_id']
            ensure(db.execute('SELECT campaign,head FROM portable').fetchall()==[(cid,h)],'archive_scope_mismatch')
            history=lineage(db,h,cid)
            ensure(set(history)=={r[0] for r in db.execute('SELECT head FROM snapshot')},'archive_unexpected_lineage')
            ensure(payloads(history)=={r[0] for r in db.execute('SELECT digest FROM blob')}, 'archive_unexpected_payloads')
            for digest in payloads(history):
                cp.blob(db,digest)
            ensure(cp.public(h,history[h])==checkpoint,'archive_wrong_head_or_ledger')
            yield db,history


def get_request(path):
    p=read_file(path)
    r=strict_json_read(p)
    check_request(r)
    ensure(p.name==r['challenge']+'.request.json','request_filename_does_not_bind_one_live_process')
    return r


def check_request(r):
    ensure(isinstance(r,dict) and set(r)=={'schema','challenge','archive_sha256','archive_bytes','checkpoint',
           'phase','operation','previous_receipt_sha256','retirement_ref'} and r['schema']==REQUEST_SCHEMA,
           'invalid_manual_request')
    ensure(re.fullmatch('[a-f0-9]{32}',r['challenge']) and type(r['archive_bytes']) is int and 0<r['archive_bytes'] and
           r['phase'] in STABLE_PHASES|{'INTENT','HOLD'}, 'invalid_manual_request')
    pinned_sha(r['archive_sha256'])
    if r['previous_receipt_sha256'] is not None:
        pinned_sha(r['previous_receipt_sha256'])
    fields=r['checkpoint']
    pinned_sha(fields['head'])
    pinned_sha(fields['ledger_sha256'])
    cp.uuid(fields['campaign_id'])
    ensure(type(fields['generation']) is int and fields['generation']>0 and fields['can_execute'] is False,
           'invalid_checkpoint_identity')
    if r['phase']=='TAKEOVER':
        bounded_ref(r['retirement_ref'])
    else:
        ensure(r['retirement_ref'] is None,'unexpected_retirement_reference')


def check_witness(rec, request, authority=None):
    ensure(isinstance(rec,dict) and set(rec)=={'schema','request','drive','authority_id','old_writer_stopped'} and
           rec['schema']==RECEIPT_SCHEMA and rec['request']==request,'receipt_does_not_bind_this_live_request')
    ensure(cp.uuid(rec['authority_id']) and (authority is None or authority==rec['authority_id']), 'receipt_steward_changed')
    d=rec['drive']
    ensure(set(d)=={'folder_id','item_id','revision_id','verified_readback_sha256'} and
           d['verified_readback_sha256']==request['archive_sha256'], 'receipt_does_not_bind_drive_readback')
    for k in ('folder_id','item_id','revision_id'):
        bounded_ref(d[k])
    ensure(rec['old_writer_stopped'] is (request['phase']=='TAKEOVER'),'retirement_not_witnessed')
    return rec


def canonical_project(value):
    p=PurePosixPath(value)
    ensure(p.is_absolute() and p.name and '..' not in p.parts and not value.startswith('//')
           and '\\' not in value and p.as_posix()==value, 'invalid_canonical_case_path')
    return value


def case_owners(directory, case_root, cid):
    """Caller holds the shared case-owner lock, before taking any per-case lock."""
    index=directory/'case-owners.json'
    owners=strict_json_read(read_file(index)) if os.path.lexists(index) else {}
    ensure(isinstance(owners,dict) and all(canonical_project(root) and cp.uuid(owner)
           for root,owner in owners.items()) and len(set(owners.values()))==len(owners),
           'invalid_steward_case_owners')
    if case_root not in owners:
        # Existing retained HEADs can predate the index. Register their exact
        # original scope, never replace them or reset their trusted receipt.
        for old_path in directory.glob('*.head.json'):
            prior=strict_json_read(read_file(old_path))['latest']
            req=prior['request']
            check_request(req)
            check_witness(prior,req)
            found=canonical_project(req['checkpoint']['case_root'])
            owner=cp.uuid(req['checkpoint']['campaign_id'])
            ensure(old_path.name==owner+'.head.json' and (found not in owners or owners[found]==owner)
                   and (owner not in owners.values() or owners.get(found)==owner),
                   'conflicting_existing_steward_case_claims')
            owners[found]=owner
    ensure(case_root not in owners or owners[case_root]==cid,'case_path_already_registered_to_other_campaign')
    ensure(cid not in owners.values() or owners.get(case_root)==cid,'campaign_already_registered_to_other_case_path')
    return index,owners


def witness(*,request,download,steward,expected_prior_receipt,folder_id,item_id,revision_id,
            private_latest_single_writer_observed,former_writer_stopped=False):
    ensure(private_latest_single_writer_observed,'latest_private_drive_and_single_writer_must_be_observed')
    path=read_file(request); req=get_request(path)
    directory=private_dir(steward)
    disjoint(directory,path.resolve().parent)
    cid=req['checkpoint']['campaign_id']
    case_root=canonical_project(req['checkpoint']['case_root'])
    previous=None if expected_prior_receipt=='none' else pinned_sha(expected_prior_receipt)
    ensure(previous==req['previous_receipt_sha256'], 'stale_request_or_wrong_trusted_predecessor')
    direct=path.parent/(req['challenge']+'.thesis-backup')
    if direct.exists():
        ensure(not os.path.samefile(direct,read_file(download)), 'drive_readback_is_original_upload')
    latest=directory/(cid+'.head.json')
    # Never acquire these locks in the reverse order. No head exchange can
    # race a different UUID's first claim for the same canonical case path.
    with local_mutex(directory,'.case-owners.lock'), local_mutex(directory,cid+'.lock'):
        index,owners=case_owners(directory,case_root,cid)
        journal=strict_json_read(read_file(latest)) if os.path.lexists(latest) else None
        old=journal['latest'] if journal else None
        used=journal['used_drive_ids'] if journal else []
        ensure((hash_json(old) if old else None)==previous,'stale_steward_head_or_missing_predecessor')
        ensure(item_id not in used,'drive_archive_item_already_used')
        ensure(former_writer_stopped==(req['phase']=='TAKEOVER'),'former_writer_not_confirmed_stopped')
        with read_capsule(download,req) as (db,history):
            leaf=history[req['checkpoint']['head']]
            if old:
                oldreq=old['request']
                check_witness(old,oldreq)
                old_head=oldreq['checkpoint']['head']
                ensure(leaf['parent']==old_head and old_head in history and
                       cp.public(old_head,history[old_head])==oldreq['checkpoint'] and
                       old['drive']['folder_id']==folder_id and old['drive']['item_id']!=item_id,
                       'stale_drive_generation_or_scope_change')
                before=ledger_state(db,history[old_head])
            else:
                ensure(leaf['generation']==1 and leaf['parent'] is None,'must_not_create_new_steward_for_existing_campaign')
                before=None
            if req['phase']=='TAKEOVER':
                ensure(old and oldreq['phase'] in STABLE_PHASES and
                       leaf==cp.restore_fence(history[old_head],old_head,leaf['restore_epoch']),
                       'unsettled_or_modified_takeover')
            phase,operation=classify(before,ledger_state(db,leaf),fresh=old is None,takeover=req['phase']=='TAKEOVER')
            ensure((phase,operation)==(req['phase'],req['operation']),'archive_operation_or_phase_mismatch')
            if phase=='INTENT':
                ensure(operation['candidate_id']==leaf['plan']['run_id'],'archive_reservation_wrong_run')
        receipt={'schema':RECEIPT_SCHEMA,'request':req,'drive':{'folder_id':folder_id,'item_id':item_id,
                 'revision_id':revision_id,'verified_readback_sha256':req['archive_sha256']},
                 'authority_id':old['authority_id'] if old else str(uuid4()),'old_writer_stopped':former_writer_stopped}
        check_witness(receipt,req)
        sha=hash_json(receipt)
        copy=directory/(sha+'.receipt.json')
        # Append receipt, then advance the external HEAD, both before the
        # in-flight worker can receive this acknowledgement.
        if not copy.exists():
            atomic_json(copy,receipt)
        else:
            ensure(strict_json_read(copy)==receipt,'receipt_file_conflict')
        after={'latest':receipt,'used_drive_ids':[*used,item_id]}
        owners[case_root]=cid
        # Persist path ownership FIRST. A crash before the HEAD update leaves a
        # claim only for this same UUID; it cannot authorize another campaign.
        atomic_json(index,owners)
        cp.dir_sync(directory)
        ensure(strict_json_read(index).get(case_root)==cid,'steward_case_registry_readback_failed')
        atomic_json(latest,after)
        cp.dir_sync(directory)
        ensure(strict_json_read(latest)==after,'steward_head_readback_failed')
    return {'receipt_sha256':sha,'receipt_file':str(copy),'receipt':receipt,'can_execute':False}


def release(*,request,receipt,trusted_receipt_sha256):
    path=read_file(request)
    req=get_request(path)
    ack=check_witness(strict_json_read(read_file(receipt)),req)
    ensure(hash_json(ack)==pinned_sha(trusted_receipt_sha256),'receipt_not_independently_pinned')
    target=path.parent/(req['challenge']+'.ack.json')
    ensure(not os.path.lexists(target),'receipt_already_delivered')
    with local_mutex(path.parent,req['challenge']+'.release.lock'):
        ensure(not os.path.lexists(target),'receipt_already_delivered')
        atomic_json(target,ack)
        cp.dir_sync(path.parent)
    return {'status':'ack_file_published_for_bound_request','can_execute':False}


class Live:
    def __init__(self, spool, exchange, wait_seconds, previous=None, retirement_ref=None):
        self.spool=private_dir(spool)
        self.exchange=private_dir(exchange)
        disjoint(self.spool,self.exchange)
        ensure(0<wait_seconds<=86400,'invalid_manual_wait_seconds')
        self.wait_seconds=wait_seconds
        self.previous=previous
        self.retirement_ref=retirement_ref

    def check_prior(self, plan, store, previous_head):
        disjoint(self.spool,self.exchange,Path(plan['root']))
        expected=self.previous['request']['checkpoint'] if self.previous else None
        ensure(Path(store)==self.spool and previous_head==(expected['head'] if expected else None),
               'manual_volatile_writer_is_not_current')
        if expected:
            ensure(expected['campaign_id']==plan['campaign_id'] and expected['case_root']==plan['root'],
                   'manual_receipt_campaign_or_case_changed')

    def handoff(self, store, h, record, phase, operation):
        challenge=uuid4().hex  # different for every live, waiting subprocess
        out=self.exchange/(challenge+'.thesis-backup')
        sha,size=export_capsule(self.spool,out,h,record['plan']['campaign_id'])
        req={'schema':REQUEST_SCHEMA,'challenge':challenge,'archive_sha256':sha,'archive_bytes':size,
             'checkpoint':cp.public(h,record),'phase':phase,'operation':operation,
             'previous_receipt_sha256':hash_json(self.previous) if self.previous else None,
             'retirement_ref':self.retirement_ref if phase=='TAKEOVER' else None}
        path=self.exchange/(challenge+'.request.json')
        atomic_json(path,req)
        cp.dir_sync(self.exchange)
        print(f'Manual {phase}: upload/re-download {out.name}, then witness {path.name}',file=sys.stderr,flush=True)
        ack=self.exchange/(challenge+'.ack.json')
        expiry=time.monotonic()+self.wait_seconds
        while time.monotonic()<expiry:
            if os.path.lexists(ack):
                received=check_witness(strict_json_read(read_file(ack)),req,
                                       self.previous['authority_id'] if self.previous else None)
                # Write this exact observed receipt once. A process that dies
                # before/after this point cannot resume an old grant.
                atomic_json(self.spool/LIVE_RECEIPT,received)
                cp.dir_sync(self.spool)
                self.previous=received
                return
            time.sleep(.1)
        raise ValueError('manual_witness_not_received_live_transaction_closed')


def active():
    ensure(DRIVER is not None,'manual_drive_live_witness_required')
    return DRIVER


def before_publish(plan,store,prior,ledger,staged):
    live=active()
    live.check_prior(plan,store,prior)
    before=None if prior is None else _validate(strict_json_loads(ledger.decode()))
    after=_validate(strict_json_loads(staged.decode()))
    return live,classify(before,after,fresh=prior is None)


@contextmanager
def live_transaction(spool,exchange,wait_seconds,prior=None,retirement_ref=None):
    global DRIVER
    ensure(DRIVER is None,'nested_manual_authority_not_allowed')
    d=Live(spool,exchange,wait_seconds,prior,retirement_ref)
    with local_mutex(d.spool,'.manual-writer.lock'):
        DRIVER=d
        try:
            yield d
        finally:
            DRIVER=None


def trusted_receipt(path, pin):
    rec=strict_json_read(read_file(path))
    req=rec['request']
    check_request(req)
    check_witness(rec,req)
    ensure(hash_json(rec)==pinned_sha(pin),'wrong_trusted_receipt_sha')
    return rec


def start(*,exchange,wait_seconds,spool,authorized_new_campaign,**kwargs):
    ensure(authorized_new_campaign,'manual_bootstrap_requires_new_campaign_authorization')
    with live_transaction(spool,exchange,wait_seconds) as d:
        ensure(not (d.spool/cp.DB).exists() and not (d.spool/LIVE_RECEIPT).exists(),'manual_spool_must_be_new_and_empty')
        return cp.protect(store=d.spool,confirmed_private_durable_store=False,checkpoint_mode=MODE,**kwargs)


def work(*,campaign,trusted_receipt_sha256,exchange,wait_seconds,step,**opts):
    marker=cp.read_marker(campaign)
    plan=marker['plan']
    ensure(plan.get('checkpoint_mode')==MODE,'not_manual_drive_campaign')
    spool=private_dir(marker['store'])
    previous=trusted_receipt(spool/LIVE_RECEIPT,trusted_receipt_sha256)
    with live_transaction(spool,exchange,wait_seconds,previous) as d:
        d.check_prior(plan,spool,marker['head'])
        with cp.database(spool) as db:
            ensure(cp.head(db,plan['campaign_id'])[0]==marker['head'],'manual_volatile_spool_is_ahead_or_stale')
        from current_session import generate_candidate, prepare_semantic_review
        from validation_budget import reserve_operation, record_operation
        work_dir=Path(plan['root'])/plan['work']
        oid=opts.get('operation_id')
        if step=='save':
            with _locked(campaign):
                return cp.refresh_locked(campaign)
        if step=='generate':
            return generate_candidate(work_dir,oid,semantic_response=opts.get('semantic_response'))
        if step=='reserve':
            return reserve_operation(campaign,plan['run_id'],opts.get('kind'),oid)
        if step=='record':
            result=record_operation(campaign,oid,opts.get('outcome'),strict_json_read(opts['evidence']))
            return dict(result,can_execute=False)
        if step=='prepare-semantic':
            return prepare_semantic_review(work_dir)
        if step=='merge':
            import merge_host_agent_review
            buffer=io.StringIO()
            with redirect_stdout(buffer):
                rc=merge_host_agent_review.main([str(work_dir/'review/requirements')])
            ensure(rc==0,'manual_merge_did_not_commit')
            return strict_json_loads(buffer.getvalue())
        if step=='native-record':
            from native_acceptance import record_native_observation
            return record_native_observation(work_dir,strict_json_read(opts['evidence']))
        if step=='adopt-run':
            return cp.adopt_run(campaign=campaign,campaign_id=plan['campaign_id'],from_run=plan['run_id'],
                                expected_head=marker['head'],work_dir=opts.get('work_dir'),run_id=opts.get('run_id'),
                                ledger_sha256=previous['request']['checkpoint']['ledger_sha256'],
                                runtime_archive=opts.get('runtime_archive'),runtime_sha256=opts.get('runtime_sha256'),
                                authorization_ref=opts.get('authorization_ref') or '',
                                new_preparation_authorized=opts.get('new_preparation_authorized'),
                                include=opts['include'])
        raise ValueError('unsupported_manual_step')


def restore(*,exchange,wait_seconds,spool,capsule,receipt,trusted_receipt_sha256,case_root,
            former_writer_stopped,retirement_ref):
    rec=trusted_receipt(receipt,trusted_receipt_sha256)
    req=rec['request']
    ensure(req['phase'] in STABLE_PHASES,'manual_restore_unsettled_operation_hold')
    ensure(former_writer_stopped and bounded_ref(retirement_ref),'former_writer_must_be_observed_stopped')
    destination=cp.original_case_path(case_root)
    claim=req['checkpoint']
    ensure(str(destination)==claim['case_root'] and not os.path.lexists(destination),'invalid_or_existing_original_case')
    with live_transaction(spool,exchange,wait_seconds,rec,retirement_ref) as d:
        disjoint(d.spool,d.exchange,destination)
        ensure(not (d.spool/cp.DB).exists() and not (d.spool/LIVE_RECEIPT).exists(),'manual_spool_must_be_new_and_empty')
        with read_capsule(capsule,req) as (src,history):
            ensure(not pending_ops(ledger_state(src,history[claim['head']])), 'manual_restore_unsettled_ledger')
            with cp.database(d.spool,create=True,write=True) as db:
                insert_history(src,db,history)
                db.execute('INSERT INTO latest VALUES(?,?)',(claim['campaign_id'],claim['head']))
                db.execute('INSERT INTO project VALUES(?,?)',(claim['case_root'],claim['campaign_id']))
        return cp.restore(store=d.spool,campaign_id=claim['campaign_id'],run_id=claim['run_id'],
                          expected_head=claim['head'],case_root=destination)


def verify(*,request,download):
    req=get_request(request)
    with read_capsule(download,req) as (db,history):
        ledger_state(db,history[req['checkpoint']['head']])
    return {'status':'verified_archive_bytes_and_lineage','archive_sha256':req['archive_sha256'],
            'archive_bytes':req['archive_bytes'],'checkpoint':req['checkpoint'],
            'remote_identity_verified':False,'latest_head_verified':False,'can_execute':False}


def steward_status(*,steward,campaign_id,trusted_receipt_sha256):
    directory=private_dir(steward)
    h=pinned_sha(trusted_receipt_sha256)
    data=strict_json_read(read_file(directory/(cp.uuid(campaign_id)+'.head.json')))
    rec=data['latest']
    ensure(hash_json(rec)==h and rec==trusted_receipt(directory/(h+'.receipt.json'),h),
           'steward_latest_differs_from_trusted_receipt')
    return {'receipt_file':str(directory/(h+'.receipt.json')),'receipt_sha256':h,'receipt':rec,'can_execute':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='action',required=True)
    start_p=subs.add_parser('start'); work_p=subs.add_parser('work'); rest_p=subs.add_parser('restore')
    see=subs.add_parser('witness'); send=subs.add_parser('release'); status=subs.add_parser('steward-status')
    probe=subs.add_parser('verify')
    def required(p, names, type=str):
        for name in names:
            p.add_argument('--'+name, required=True,type=type)
    for p in (start_p,work_p,rest_p):
        required(p,('exchange',),Path)
        p.add_argument('--wait-seconds',type=int,default=1800)
    for p in (start_p,rest_p):
        required(p,('case-root','spool'),Path)
    required(start_p,('campaign','work-dir','runtime-archive'),Path)
    required(start_p,('campaign-id','run-id','runtime-sha256','ledger-sha256'))
    start_p.add_argument('--include',type=Path,action='append',default=[])
    start_p.add_argument('--authorized-new-campaign',action='store_true',required=True)
    required(work_p,('campaign',),Path)
    for p in (work_p,rest_p,send,status):
        required(p,('trusted-receipt-sha256',))
    work_p.add_argument('--step',required=True,choices=('save','generate','reserve','record','merge','prepare-semantic','native-record','adopt-run'))
    work_p.add_argument('--operation-id'); work_p.add_argument('--kind',choices=('candidate','full_render','wps_acceptance'))
    work_p.add_argument('--outcome',choices=('completed','failed','unknown'))
    work_p.add_argument('--evidence',type=Path); work_p.add_argument('--semantic-response',type=Path)
    work_p.add_argument('--work-dir',type=Path); work_p.add_argument('--run-id')
    work_p.add_argument('--runtime-archive',type=Path); work_p.add_argument('--runtime-sha256')
    work_p.add_argument('--authorization-ref'); work_p.add_argument('--new-preparation-authorized',action='store_true')
    work_p.add_argument('--include',type=Path,action='append',default=[])
    required(rest_p,('capsule','receipt'),Path); required(rest_p,('retirement-ref',))
    rest_p.add_argument('--former-writer-stopped',action='store_true',required=True)
    required(see,('request','download','steward'),Path)
    required(probe,('request','download'),Path)
    required(see,('expected-prior-receipt','folder-id','item-id','revision-id'))
    for flag in ('private-latest-single-writer-observed','former-writer-stopped'):
        see.add_argument('--'+flag,action='store_true')
    required(send,('request','receipt'),Path)
    required(status,('steward',),Path); required(status,('campaign-id',))
    args=vars(parser.parse_args())
    action=args.pop('action')
    try:
        result={'start':start,'work':work,'restore':restore,'witness':witness,'release':release,'steward-status':steward_status,'verify':verify}[action](**args)
        print(json.dumps(result,ensure_ascii=False));return 0
    except (ValueError,OSError,KeyError,TypeError,AttributeError,RuntimeError,sqlite3.Error,BadZipFile) as exc:
        print(json.dumps({'status':'blocked','reason':str(exc),'can_execute':False}));return 2


if __name__=='__main__':
    sys.modules.setdefault('manual_drive_checkpoint',sys.modules[__name__])
    raise SystemExit(main())
