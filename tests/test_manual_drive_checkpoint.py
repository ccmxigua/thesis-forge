"""Portable workflow under a steward: all recorded Drive identities are synthetic."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest
from tests import test_durable_checkpoint as fixture

ROOT = Path(__file__).resolve().parents[1]
MANUAL = ROOT / 'scripts/manual_drive_checkpoint.py'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return path


class Flow:
    def __init__(self, case):
        self.case = case
        self.base = case.root.parent
        self.exchange = self.private('exchange')
        self.steward = self.private('steward')
        self.drive = self.private('simulated Drive')
        self.children = []
        self.current = None
        case.addCleanup(self.cleanup)

    def private(self, name):
        result = self.base/name
        result.mkdir(mode=0o700)
        return result

    def cleanup(self):
        for p in self.children:
            if p.poll() is None:
                p.terminate()
                p.communicate(timeout=10)

    def command(self, action, *options):
        return [sys.executable, '-B', str(MANUAL), action, *map(str, options)]

    def execute(self, action, *options, fail=False):
        p = subprocess.run(self.command(action, *options), capture_output=True, text=True, timeout=25)
        assert p.returncode == (2 if fail else 0), (p.args, p.stderr, p.stdout)
        return json.loads(p.stdout)

    def start(self, action, *args):
        before = set(self.exchange.glob('*.request.json'))
        p = subprocess.Popen(self.command(action, '--exchange', self.exchange, '--wait-seconds', 20, *args),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.children.append(p)
        return p, self.wait_for_request(p, before)

    def wait_for_request(self, p, seen):
        until = time.monotonic()+18
        while time.monotonic() < until:
            waiting = set(self.exchange.glob('*.request.json')) - seen
            if waiting:
                return waiting.pop()
            if p.poll() is not None:
                out, err = p.communicate()
                pytest.fail(f'Worker did not reach live handoff: {err}\n{out}')
            time.sleep(.035)
        pytest.fail('worker did not produce a supervised request')

    def start_protect(self):
        c = self.case
        return self.start('start', '--campaign', c.camp, '--campaign-id', c.cid, '--run-id', c.rid,
                          '--case-root', c.root, '--work-dir', c.work, '--spool', c.store,
                          '--runtime-archive', c.runtime, '--runtime-sha256', sha(c.runtime),
                          '--ledger-sha256', sha(c.ledger), '--authorized-new-campaign')

    def work_args(self):
        return ('--campaign', self.case.camp, '--trusted-receipt-sha256', self.current['receipt_sha256'])

    def start_work(self, step, *opts):
        return self.start('work', '--step', step, *self.work_args(), *opts)

    def start_restore(self, downloaded, owner_receipt, spool=None, **kw):
        c = self.case
        key = kw.get('trust', self.current['receipt_sha256'])
        return self.start('restore', '--capsule', downloaded, '--receipt', owner_receipt,
                          '--trusted-receipt-sha256', key, '--case-root', c.root, '--spool', spool or c.store,
                          '--former-writer-stopped', '--retirement-ref', 'fixture process terminated')

    def readback(self, request):
        raw = json.loads(request.read_text())
        archive = request.with_suffix('').with_suffix('.thesis-backup')
        assert raw['archive_sha256'] == sha(archive)
        remote = self.drive / archive.name
        shutil.copyfile(archive, remote)
        received = self.drive / ('redownload-'+archive.name)
        shutil.copyfile(remote, received)
        return received

    def witness(self, request, downloaded=None, fail=False, **overrides):
        downloaded = downloaded or self.readback(request)
        current = self.current
        prev = overrides.get('previous', current['receipt_sha256'] if current else 'none')
        opts = ['--request', request, '--download', downloaded, '--steward', self.steward,
                '--expected-prior-receipt', prev, '--folder-id', 'fixture-private-folder',
                '--item-id', request.name, '--revision-id', 'fixture-real-readback-v1',
                '--private-latest-single-writer-observed']
        if json.loads(request.read_text())['phase']=='TAKEOVER':
            opts += ['--former-writer-stopped']
        r = self.execute('witness', *opts, fail=fail)
        if not fail:
            self.current = r
        return r, downloaded

    def release(self, request, record, fail=False):
        return self.execute('release','--request',request,'--receipt',record['receipt_file'],
                            '--trusted-receipt-sha256',record['receipt_sha256'],fail=fail)

    def result(self, p, fail=False):
        out, err = p.communicate(timeout=22)
        assert p.returncode==(2 if fail else 0), (err,out)
        return json.loads(out)

    def settle(self, p, request):
        r, downloaded = self.witness(request)
        assert r['can_execute'] is False
        self.release(request, r)
        return self.result(p), r, downloaded


@pytest.fixture
def flow():
    case = fixture.DurableCheckpointTests('test_independent_workspace_loss_restores_latest_exact_bytes_and_spent_quota')
    case.setUp()
    f = Flow(case)
    yield f
    case.doCleanups()


def test_guarded_roundtrip_keeps_spent_attempt_and_recovers_from_drive_only(flow):
    c = flow.case
    worker, req = flow.start_protect()
    assert not (c.camp/'.durable-checkpoint.json').exists()
    protected, _, _ = flow.settle(worker, req)
    assert protected['can_execute'] is False
    worker, req = flow.start_work('reserve','--kind','candidate','--operation-id','candidate-once')
    assert json.loads(req.read_text())['phase']=='INTENT'
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    got, grant, _ = flow.settle(worker, req)
    assert got['can_execute'] is True and fixture.read_budget(c.camp)['used']['candidate']==1

    (c.work/'diagnostic.docx').write_bytes(b'synthetic diagnosed candidate')
    evidence = write_json(c.work/'evidence.json', {'evidence_refs':[str(c.work/'diagnostic.docx')]})
    worker, req = flow.start_work('record','--operation-id','candidate-once','--outcome','failed','--evidence',evidence)
    result, settled, downloaded = flow.settle(worker, req)
    assert result['outcome']=='failed'
    assert settled['receipt']['request']['phase']=='ACK'
    assert settled['receipt_sha256']!=grant['receipt_sha256']
    before = c.ledger.read_bytes()
    old_host=c.root.with_name('stopped original owner'); c.root.rename(old_host)
    c.store.rename(c.store.with_name('unavailable original spool'))
    c.store=flow.private('new blank volatile spool')
    worker, req = flow.start_restore(downloaded, settled['receipt_file'])
    assert not c.root.exists()
    restored, _, _ = flow.settle(worker, req)
    assert restored['restored_from']==settled['receipt']['request']['checkpoint']['head']
    assert restored['can_execute'] is False and c.ledger.read_bytes()==before
    assert (c.work/'diagnostic.docx').read_bytes()==b'synthetic diagnosed candidate'
    assert fixture.read_budget(c.camp)['used']['candidate']==1
    retry=flow.execute('work','--exchange',flow.exchange,'--step','reserve',*flow.work_args(),
                       '--kind','candidate','--operation-id','candidate-once')
    assert retry['can_execute'] is False


def test_intent_outside_lost_workspace_holds_and_old_ack_cannot_advance(flow):
    c=flow.case
    p,q=flow.start_protect()
    _, initial, initial_download=flow.settle(p,q)
    p,q=flow.start_work('reserve','--kind','candidate','--operation-id','uncertain')
    intent,charged_download=flow.witness(q)
    p.terminate();p.communicate(timeout=5)  # witness saved, execution outcome unknown
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    c.root.rename(c.root.with_name('old workspace held'))
    c.store.rename(c.store.with_name('old spool held'))
    c.store=flow.private('new spool')
    err=flow.execute('restore','--exchange',flow.exchange,'--capsule',charged_download,
                     '--receipt',intent['receipt_file'],'--trusted-receipt-sha256',intent['receipt_sha256'],
                     '--case-root',c.root,'--spool',c.store,'--former-writer-stopped',
                     '--retirement-ref','confirmed fixture stopped',fail=True)
    assert 'unsettled' in err['reason'] and not c.root.exists()
    p, q2=flow.start_restore(initial_download, initial['receipt_file'], trust=initial['receipt_sha256'])
    err,_=flow.witness(q2,fail=True)
    assert 'stale' in err['reason'] and not c.root.exists()
    err=flow.release(q2,intent,fail=True)
    assert 'receipt' in err['reason']


def test_bad_transport_or_reused_receipt_cannot_release_live_intent(flow):
    c=flow.case
    p,q=flow.start_protect()
    file=flow.readback(q); altered=file.with_name('damaged-backup')
    altered.write_bytes(file.read_bytes()[:-32])
    failed,_=flow.witness(q,altered,fail=True)
    assert 'archive' in failed['reason'] and not (c.camp/'.durable-checkpoint.json').exists()
    _,old,_=flow.settle(p,q)
    p,q=flow.start_work('reserve','--kind','candidate','--operation-id','real-op')
    assert 'receipt' in flow.release(q,old,fail=True)['reason']
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    p.terminate();p.communicate(timeout=5)


def test_pending_enrollment_blocks_local_only_and_concurrent_steward(flow):
    c=flow.case
    p,q=flow.start_protect()
    # Non-acknowledged genesis is already fenced from the legacy local escape.
    r=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/validation_budget.py'),'reserve','--campaign',str(c.camp),
                      '--local-only','--candidate-id',c.rid,'--kind','candidate','--operation-id','escape'],
                     text=True,capture_output=True,timeout=10)
    assert r.returncode!=0 and 'manual_enrollment' in (r.stdout+r.stderr)
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    file=flow.readback(q)
    two=[subprocess.Popen(flow.command('witness','--request',q,'--download',file,'--steward',flow.steward,
                         '--expected-prior-receipt','none','--folder-id','fixture-private-folder','--item-id',q.name,
                         '--revision-id','revision','--private-latest-single-writer-observed'),
                         text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(2)]
    calls=[child.communicate(timeout=15) for child in two]
    assert sorted(child.returncode for child in two)==[0,2]
    good=next(json.loads(out) for child,(out,_) in zip(two,calls) if child.returncode==0)
    flow.current=good
    flow.release(q,good)
    flow.result(p)
    next_p,next_q=flow.start_work('save')
    blocked=flow.execute('work','--exchange',flow.exchange,'--step','save',*flow.work_args(),fail=True)
    assert 'stale' in blocked['reason'] or 'already_active' in blocked['reason'] or 'current' in blocked['reason']
    flow.settle(next_p,next_q)


def test_precharge_crash_before_external_intent_restores_without_rollback(flow):
    c=flow.case
    p,q=flow.start_protect(); _, genesis, downloaded=flow.settle(p,q)
    p,q=flow.start_work('reserve','--kind','candidate','--operation-id','crash-before-witness')
    # No human saw/committed a Drive INTENT, so there was no possible grant.
    transport=flow.readback(q)
    p.terminate();p.communicate(timeout=10)
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    c.root.rename(c.root.with_name('retired host'))
    c.store.rename(c.store.with_name('retired spool'))
    c.store=flow.private('new volatile spool')
    p, takeover=flow.start_restore(downloaded,genesis['receipt_file'])
    out, now, _=flow.settle(p,takeover)
    assert fixture.read_budget(c.camp)['used']['candidate']==0 and not out['can_execute']
    obstruction,_=flow.witness(q,transport,fail=True,previous=genesis['receipt_sha256'])
    assert 'stale' in obstruction['reason']
    assert flow.current==now


def test_completed_receipt_never_allows_replay_from_retired_host_on_identical_path(flow):
    c=flow.case
    p,q=flow.start_protect();_,early,earlier_archive=flow.settle(p,q)
    p,q=flow.start_work('save');_,ready,latest_archive=flow.settle(p,q)
    old_spool=c.store
    old_host=c.root.with_name('stopped old host')
    c.root.rename(old_host)
    c.store=flow.private('new spool')
    p,bad=flow.start_restore(earlier_archive,early['receipt_file'],trust=early['receipt_sha256'])
    err,_=flow.witness(bad,fail=True,previous=early['receipt_sha256'])
    assert 'stale' in err['reason'] and not c.root.exists()
    p.terminate();p.communicate(timeout=10)
    c.store.rename(c.store.with_name('abandoned staging'))
    c.store=flow.private('authorized spool')
    p,new_request=flow.start_restore(latest_archive,ready['receipt_file'])
    flow.settle(p,new_request)
    active=c.root.with_name('recovered active'); c.root.rename(active);old_host.rename(c.root)
    # The stop is operational, not an API fence: if a stale machine reappears
    # it can propose an archive but cannot obtain another witnessed INTENT.
    p,old_request=flow.start('work','--step','reserve','--campaign',c.camp,'--trusted-receipt-sha256',ready['receipt_sha256'],
                             '--kind','candidate','--operation-id','old-writer')
    assert json.loads(old_request.read_text())['phase']=='INTENT'
    err,_=flow.witness(old_request,fail=True,previous=ready['receipt_sha256'])
    assert 'stale' in err['reason']
    assert fixture.read_budget(c.camp)['used']['candidate']==0
    assert old_spool.exists()


def test_wrong_ledger_and_fake_live_drive_vault_refuse_to_restore(flow):
    import sqlite3
    c=flow.case
    p,q=flow.start_protect()
    r= json.loads(q.read_text())
    r['checkpoint']['ledger_sha256']='a'*64
    good=q.read_bytes()
    write_json(q,r)
    err,_=flow.witness(q,fail=True)
    assert 'ledger' in err['reason']
    q.write_bytes(good)
    _, rec, download=flow.settle(p,q)
    trap=flow.private('not an active vault')
    shutil.copyfile(download,trap/'thesis-checkpoints.sqlite3')
    (trap/'thesis-checkpoints.sqlite3').chmod(0o600)
    assert c.call('status','--store',trap,'--campaign-id',c.cid,ok=False)['reason']=='portable_archive_is_not_a_working_vault'
    with sqlite3.connect(download) as db:
        assert db.execute('SELECT campaign,head FROM portable').fetchall()==[(c.cid,rec['receipt']['request']['checkpoint']['head'])]
        assert db.execute("SELECT name FROM sqlite_schema WHERE name IN ('project','latest')").fetchall()==[]


def test_latest_terminal_witness_survives_crash_before_local_outcome_publish(flow):
    c=flow.case
    p,q=flow.start_protect();flow.settle(p,q)
    p,q=flow.start_work('reserve','--kind','candidate','--operation-id','effect-completed')
    grant,intent,intent_download=flow.settle(p,q)
    assert grant['can_execute']
    err=flow.execute('restore','--exchange',flow.exchange,'--capsule',intent_download,
                     '--receipt',intent['receipt_file'],'--trusted-receipt-sha256',intent['receipt_sha256'],
                     '--case-root',c.root,'--spool',c.store,'--former-writer-stopped','--retirement-ref','synthetic',fail=True)
    assert 'unsettled' in err['reason']
    evidence=c.work/'actual-output.txt';evidence.write_text('Synthetic effect completed before ACK was recorded.')
    ref=write_json(c.work/'observed.json',{'evidence_refs':[str(evidence)]})
    p,q=flow.start_work('record','--operation-id','effect-completed','--outcome','completed','--evidence',ref)
    settled,downloaded=flow.witness(q)
    # ACK saved externally, process dies before receipt is handed to it.
    p.terminate();p.communicate(timeout=5)
    assert fixture.read_budget(c.camp)['operations']['effect-completed']['outcome']=='reserved'
    flow.execute('steward-status','--steward',flow.steward,'--campaign-id',c.cid,
                 '--trusted-receipt-sha256',intent['receipt_sha256'],fail=True)
    latest=flow.execute('steward-status','--steward',flow.steward,'--campaign-id',c.cid,
                        '--trusted-receipt-sha256',settled['receipt_sha256'])
    assert latest['receipt']==settled['receipt']
    c.root.rename(c.root.with_name('crashed after remote acknowledgement'))
    c.store=flow.private('replacement spool')
    p,q=flow.start_restore(downloaded,settled['receipt_file'])
    flow.settle(p,q)
    assert evidence.read_text().startswith('Synthetic effect completed')
    ledger=fixture.read_budget(c.camp)
    assert ledger['used']['candidate']==1 and ledger['operations']['effect-completed']['outcome']=='completed'


def test_logical_backup_does_not_copy_other_vault_page_or_wal(flow):
    import sqlite3
    c=flow.case
    p,q=flow.start_protect();flow.settle(p,q)
    source=c.store/'thesis-checkpoints.sqlite3'
    with sqlite3.connect(source) as db:
        assert db.execute('PRAGMA journal_mode=WAL').fetchone()==('wal',)
        unrelated=b'Synthetic unrelated private source that must never be included'
        db.execute('INSERT INTO blob VALUES(?,?)',(hashlib.sha256(unrelated).hexdigest(),unrelated))
        db.commit()
        assert (source.with_name(source.name+'-wal')).exists()
        p,q=flow.start_work('save')
        downloaded=flow.readback(q)
        assert unrelated not in downloaded.read_bytes()
        checked=flow.execute('verify','--request',q,'--download',downloaded)
        assert checked['status']=='verified_archive_bytes_and_lineage'
        assert not checked['remote_identity_verified'] and not checked['latest_head_verified']
        r,_=flow.witness(q,downloaded)
        flow.release(q,r)
        flow.result(p)


@pytest.mark.parametrize('legacy_without_case_index',[False,True])
def test_retained_case_path_cannot_bootstrap_another_campaign_after_total_loss(flow,legacy_without_case_index):
    from uuid import uuid4
    from validation_budget import initialize_campaign
    c=flow.case
    p,q=flow.start_protect();_,old,_=flow.settle(p,q)
    old_cid=c.cid; original=c.root
    if legacy_without_case_index:
        index=flow.steward/'case-owners.json'
        if index.exists():
            index.rename(flow.steward/'legacy-absent-case-registry')
    retired=c.root.with_name('retired original')
    c.root.rename(retired)
    c.store.rename(c.store.with_name('retired original spool'))
    c.store=flow.private('candidate new spool')
    shutil.copytree(retired,original,ignore=shutil.ignore_patterns('.durable-checkpoint.json',
                    '.manual-drive-enrolled.json','validation-budget.json','.budget.lock'))
    c.cid=initialize_campaign(c.camp)['campaign_id']; c.rid=str(uuid4())
    cfg=write_json(c.work/'current-session.json',dict(c.cfg,campaign_id=c.cid,run_id=c.rid))
    manifest=c.work/'pipeline-manifest.json'
    write_json(manifest,dict(json.loads(manifest.read_text()),run_id=c.rid))
    assert cfg.is_file() and c.cid!=old_cid
    # A host's equivalent spelling must not bypass the canonical case address.
    aliased=original.parent/'alias-of-existing-parent'
    aliased.symlink_to(original.parent,target_is_directory=True)
    c.root=aliased/original.name
    c.camp=c.root/'campaign';c.work=c.root/'work';c.runtime=c.root/c.runtime.name
    c.ledger=c.camp/'validation-budget.json'
    p,q=flow.start_protect()
    assert json.loads(q.read_text())['checkpoint']['case_root']==str(original)
    blocked,_=flow.witness(q,fail=True,previous='none')
    assert 'case_path_already' in blocked['reason']
    assert not (c.camp/'.durable-checkpoint.json').exists()
    valid=flow.execute('steward-status','--steward',flow.steward,'--campaign-id',old_cid,
                        '--trusted-receipt-sha256',old['receipt_sha256'])
    assert valid['receipt']==old['receipt']


def test_case_claim_precedes_head_crash_and_same_uuid_can_retry(flow):
    from unittest.mock import patch
    import manual_drive_checkpoint as manual
    p,q=flow.start_protect()
    download=flow.readback(q)
    real=manual.atomic_json
    def crash(path,value):
        if Path(path).name.endswith('.head.json'):
            raise OSError('injected interruption updating HEAD')
        return real(path,value)
    with patch.object(manual,'atomic_json',side_effect=crash):
        with pytest.raises(OSError,match='interruption'):
            manual.witness(request=q,download=download,steward=flow.steward,expected_prior_receipt='none',
                           folder_id='fixture-private-folder',item_id=q.name,revision_id='revision',
                           private_latest_single_writer_observed=True)
    assert json.loads((flow.steward/'case-owners.json').read_text())=={str(flow.case.root):flow.case.cid}
    assert not list(flow.steward.glob('*.head.json'))
    receipt,_=flow.witness(q,download)
    flow.release(q,receipt)
    assert flow.result(p)['generation']==1


def test_same_legacy_uuid_reuses_prior_head_and_populates_missing_case_registry(flow):
    p,q=flow.start_protect()
    _,initial,_=flow.settle(p,q)
    (flow.steward/'case-owners.json').rename(flow.steward/'held-legacy-registry')
    p,q=flow.start_work('save')
    _,current,_=flow.settle(p,q)
    assert current['receipt']['authority_id']==initial['receipt']['authority_id']
    assert current['receipt']['request']['previous_receipt_sha256']==initial['receipt_sha256']
    assert current['receipt']['request']['checkpoint']['generation']==2
    assert json.loads((flow.steward/'case-owners.json').read_text())=={str(flow.case.root):flow.case.cid}
