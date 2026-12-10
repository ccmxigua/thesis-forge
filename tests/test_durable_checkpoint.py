import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from validation_budget import initialize_campaign, reserve_operation, read_budget, record_operation

def sha(b): return hashlib.sha256(b).hexdigest()

def write_json(p, d): p.write_text(json.dumps(d))

class DurableCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()  # match canonical paths emitted by current_session.prepare_session
        self.root = base / 'one private case'; self.root.mkdir()
        self.store = base / 'independent volume'; self.store.mkdir(mode=0o700)
        self.camp = self.root / 'campaign'
        self.cid = initialize_campaign(self.camp)['campaign_id']
        self.work = self.root / 'work'; self.work.mkdir()
        self.rid = str(uuid4())
        code = b'print("synthetic repair")'; name = 'scripts/demo.py'
        code_sha = sha(name.encode() + b'\0' + sha(code).encode() + b'\n')
        self.runtime = self.root / 'reviewed-runtime.zip'
        with ZipFile(self.runtime, 'w') as z:
            z.writestr(name, code)
            z.writestr('bundle-manifest.json', json.dumps({'schema_version':'thesis-skill-bundle/v1',
                'name':'thesis-latex2docx','files':[{'path':name,'sha256':sha(code),'size':len(code)}]}))
        src = self.root / 'source.tex'; req = self.root / 'requirements.docx'
        src.write_text('synthetic source'); req.write_bytes(b'synthetic requirement')
        self.cfg = {'schema_version':'thesis-current-session/v1','campaign_id':self.cid, 'run_id':self.rid,
            'campaign':str(self.camp), 'input':str(src),'requirements':str(req),'code_sha256':code_sha,
            'packet_hashes':{}, 'author_task_id':'synthetic'}
        write_json(self.work/'current-session.json', self.cfg)
        write_json(self.work/'pipeline-manifest.json', {'run_id':self.rid,'code_fingerprint':{
            'sha256':code_sha,'files':[{'path':name,'bytes':len(code),'sha256':sha(code)}]},
            'inputs': {k:{'path':str(p),'sha256':sha(p.read_bytes())} for k,p in [('source',src),('requirements',req)]}})
        self.ledger = self.camp / 'validation-budget.json'
    def call(self, action, *args, ok=True):
        cmd = [sys.executable, '-B', str(SCRIPTS/'durable_checkpoint.py'), action, *map(str,args)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0 if ok else 2, p.stdout+p.stderr)
        return json.loads(p.stdout)
    def protect(self, ok=True):
        return self.call('protect','--case-root',self.root,'--store',self.store,'--work-dir',self.work,
            '--campaign',self.camp,'--campaign-id',self.cid,'--run-id',self.rid,'--runtime-archive',self.runtime,
            '--runtime-sha256',sha(self.runtime.read_bytes()),'--ledger-sha256',sha(self.ledger.read_bytes()),
            '--confirmed-private-durable-store',ok=ok)
    def restore(self, receipt, ok=True, **kw):
        return self.call('restore','--store',self.store,'--campaign-id',kw.get('cid',self.cid),
            '--run-id',kw.get('rid',self.rid),'--expected-head',receipt,'--case-root',self.root,
            *(['--recover-interrupted'] if kw.get('interrupted') else []),ok=ok)
    def current(self):
        return self.call('status','--store',self.store,'--campaign-id',self.cid)
    def test_independent_workspace_loss_restores_latest_exact_bytes_and_spent_quota(self):
        first = self.protect()
        reserve_operation(self.camp,self.rid,'candidate','first')
        (self.work/'finding.json').write_text('independent hold')
        record_operation(self.camp,'first','failed',{'evidence_refs':[str(self.work/'finding.json')]})
        latest = self.current()['head']; self.assertNotEqual(latest,first['head'])
        before = {f.relative_to(self.root):f.read_bytes() for f in self.root.rglob('*') if f.is_file() and not f.name.startswith('.')}
        shutil.rmtree(self.root)
        self.restore(first['head'],ok=False); self.assertFalse(self.root.exists())
        self.restore(latest,ok=False,rid=str(uuid4())); self.assertFalse(self.root.exists())
        out = self.restore(latest); self.assertFalse(out['can_execute'])
        self.assertEqual({f:self.root.joinpath(f).read_bytes() for f in before},before)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)
        self.assertFalse(reserve_operation(self.camp,self.rid,'candidate','first')['can_execute'])
    def test_tampered_blob_never_restores_or_changes_destination(self):
        h = self.protect()['head']
        with sqlite3.connect(self.store/'thesis-checkpoints.sqlite3') as db:
            db.execute("UPDATE blob SET data=x'00' WHERE digest=?", (sha(self.runtime.read_bytes()),))
        shutil.rmtree(self.root)
        self.restore(h,ok=False)
        self.assertFalse(self.root.exists())
    def test_lost_vault_fails_before_quota_charge(self):
        self.protect(); initial=self.ledger.read_bytes()
        self.store.rename(self.store.with_name('offline'))
        with self.assertRaises((ValueError,OSError,sqlite3.Error)):
            reserve_operation(self.camp,self.rid,'candidate','do-not-spend')
        self.assertEqual(self.ledger.read_bytes(),initial)
        self.assertFalse(self.store.exists())
    def test_stale_workspace_cannot_republish_or_consume(self):
        self.protect(); copy=self.root.with_name('old bytes');shutil.copytree(self.root,copy)
        reserve_operation(self.camp,self.rid,'candidate','charged'); head=self.current()['head']
        shutil.rmtree(self.root);copy.rename(self.root)
        self.call('save','--campaign',self.camp,ok=False)
        with self.assertRaises((ValueError,OSError)):
            reserve_operation(self.camp,self.rid,'candidate','stale')
        self.assertEqual(self.current()['head'],head)
    def test_refuses_existing_destination_and_mismatched_repair(self):
        head=self.protect()['head']
        self.restore(head,ok=False)
        self.runtime.write_bytes(b'wrong repair')
        self.call('save','--campaign',self.camp,ok=False)
        self.assertEqual(self.current()['head'],head)
    def test_unregistered_cloud_generate_requires_protection_without_spending(self):
        p=subprocess.run([sys.executable,str(SCRIPTS/'current_session.py'),'generate','--work-dir',str(self.work),'--operation-id','unprotected'],text=True,capture_output=True)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('durable_checkpoint_required',p.stdout)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],0)
    def test_refuses_symlink_before_copying(self):
        (self.work/'other').symlink_to(self.tmp.name,target_is_directory=True)
        self.protect(ok=False)
    def test_refuses_private_store_inside_case(self):
        self.store=self.root/'not-independent';self.store.mkdir(mode=0o700)
        self.protect(ok=False)
    def test_committed_reservation_interrupted_local_write_stays_charged(self):
        # The external commit happened but the local ledger write never returned.
        import validation_budget as budget
        import durable_checkpoint  # bind marker writer before injecting a local-ledger failure
        from unittest.mock import patch
        initial=self.protect()['head']; original=self.ledger.read_bytes()
        with patch.object(budget,'atomic_json',side_effect=OSError('simulated local disk loss')):
            with self.assertRaises(OSError):
                reserve_operation(self.camp,self.rid,'candidate','uncertain')
        new=self.current()['head'];self.assertNotEqual(initial,new)
        self.assertEqual(self.ledger.read_bytes(),original)
        with self.assertRaisesRegex(ValueError,'ledger_or_binding_drift'):
            reserve_operation(self.camp,self.rid,'candidate','different')
        shutil.rmtree(self.root)
        self.restore(initial,ok=False);self.restore(new)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)
        self.assertEqual(read_budget(self.camp)['operations']['uncertain']['outcome'],'reserved')
        self.assertFalse(reserve_operation(self.camp,self.rid,'candidate','uncertain')['can_execute'])

    def test_store_loss_after_charge_cannot_refund_or_replay(self):
        self.protect()
        reserve_operation(self.camp,self.rid,'candidate','charged')
        latest=self.current()['head']
        offline=self.store.with_name('offline');self.store.rename(offline)
        with self.assertRaises((ValueError,OSError,sqlite3.Error)):
            record_operation(self.camp,'charged','not_executed',{'evidence_refs':['synthetic'],'execution_confirmed':False})
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)
        offline.rename(self.store)
        self.assertEqual(self.current()['head'],latest)
        shutil.rmtree(self.root);self.restore(latest)
        self.assertFalse(reserve_operation(self.camp,self.rid,'candidate','charged')['can_execute'])

    def test_live_copy_with_changed_path_cannot_act_or_fork(self):
        self.protect(); alternate=self.root.with_name('concurrent workspace');shutil.copytree(self.root,alternate)
        with self.assertRaisesRegex(ValueError,'campaign_location_mismatch'):
            reserve_operation(alternate/'campaign',self.rid,'candidate','new-op')
        self.assertEqual(read_budget(self.camp)['used']['candidate'],0)

    def test_partial_restore_fence_blocks_quota(self):
        self.protect();(self.root/'.restore-in-progress').touch()
        with self.assertRaisesRegex(ValueError,'restore_incomplete'):
            reserve_operation(self.camp,self.rid,'candidate','do-not-run')
        self.assertEqual(read_budget(self.camp)['used']['candidate'],0)

    def test_unrelated_siblings_are_not_read_or_restored(self):
        (self.root/'unrelated').symlink_to(self.tmp.name,target_is_directory=True)
        h=self.protect()['head'];shutil.rmtree(self.root);self.restore(h)
        self.assertFalse((self.root/'unrelated').exists())

    def test_lost_receipt_cannot_be_blessed_as_fresh_head(self):
        self.protect()
        target=self.work/'new-receipt';target.write_text('synthetic receipt')
        h=self.call('save','--campaign',self.camp)['head'];target.unlink()
        self.call('save','--campaign',self.camp,ok=False)
        self.assertEqual(self.current()['head'],h)

    def test_protected_campaign_missing_ledger_cannot_be_reinitialized(self):
        self.protect();self.ledger.unlink()
        with self.assertRaisesRegex(ValueError,'protected_campaign_ledger_missing'):
            initialize_campaign(self.camp)
        self.assertFalse(self.ledger.exists())

    def test_local_only_does_not_turn_off_a_protected_campaign(self):
        self.protect()
        self.store.rename(self.store.with_name('offline'))
        p=subprocess.run([sys.executable,str(SCRIPTS/'validation_budget.py'),'reserve','--campaign',str(self.camp),
            '--candidate-id',self.rid,'--kind','candidate','--operation-id','unexpected','--local-only'],capture_output=True)
        self.assertNotEqual(p.returncode,0)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],0)

    def test_protected_campaign_cannot_spend_on_unbound_run(self):
        self.protect()
        r=reserve_operation(self.camp,str(uuid4()),'candidate','wrong-run')
        self.assertFalse(r['can_execute']);self.assertEqual(read_budget(self.camp)['used']['candidate'],0)

    def test_absolute_operation_evidence_must_be_in_snapshot(self):
        self.protect();reserve_operation(self.camp,self.rid,'candidate','charged')
        other=self.root.parent/'outside-evidence';other.write_text('private unrelated object')
        with self.assertRaisesRegex(ValueError,'outside_checkpoint_selection'):
            record_operation(self.camp,'charged','completed',{'evidence_refs':[str(other)]})
        self.assertEqual(read_budget(self.camp)['operations']['charged']['outcome'],'reserved')

    def next_preparation(self):
        rid=str(uuid4());work=self.root/'new-preparation';work.mkdir()
        archive=self.root/'new-repair.zip';name='scripts/demo.py';code=b'print("new synthetic repair")'
        with ZipFile(archive,'w') as z:
            z.writestr(name,code)
            z.writestr('bundle-manifest.json',json.dumps({'schema_version':'thesis-skill-bundle/v1','name':'thesis-latex2docx',
                'files':[{'path':name,'sha256':sha(code),'size':len(code)}]}))
        code_sha=sha(name.encode()+b'\0'+sha(code).encode()+b'\n')
        cfg=dict(self.cfg,run_id=rid,code_sha256=code_sha);write_json(work/'current-session.json',cfg)
        manifest=json.loads((self.work/'pipeline-manifest.json').read_bytes())
        manifest.update(run_id=rid,status='host_review_required',
            code_fingerprint={'sha256':code_sha,'files':[{'path':name,'sha256':sha(code),'bytes':len(code)}]})
        write_json(work/'pipeline-manifest.json',manifest)
        return rid,work,archive
    def adopt(self,new,h,ok=True):
        rid,work,archive=new
        # Isolate storage state-machine tests. The distributed CLI integration
        # test below this module exercises the real preparation validator.
        from unittest.mock import patch
        import durable_checkpoint as durable
        opts=dict(campaign=self.camp,campaign_id=self.cid,from_run=self.rid,expected_head=h,
                  ledger_sha256=sha(self.ledger.read_bytes()),work_dir=work,run_id=rid,runtime_archive=archive,
                  runtime_sha256=sha(archive.read_bytes()),authorization_ref='synthetic decision',new_preparation_authorized=True)
        with patch.object(durable,'confirm_preparation',return_value=None):
            if ok:
                return durable.adopt_run(**opts)
            with self.assertRaises(ValueError): durable.adopt_run(**opts)

    def test_skeletal_new_run_not_admissible_via_public_cli(self):
        head=self.protect()['head']; rid,work,archive=self.next_preparation()
        self.call('adopt-run','--campaign',self.camp,'--campaign-id',self.cid,'--from-run',self.rid,
            '--expected-head',head,'--ledger-sha256',sha(self.ledger.read_bytes()),'--work-dir',work,
            '--run-id',rid,'--runtime-archive',archive,'--runtime-sha256',sha(archive.read_bytes()),
            '--authorization-ref','synthetic decision','--new-preparation-authorized',ok=False)
        self.assertEqual(self.current()['head'],head)

    def test_same_ledger_authorized_new_preparation_preserves_prior_history(self):
        old=self.protect()['head']
        reserve_operation(self.camp,self.rid,'candidate','once')
        record_operation(self.camp,'once','failed',{'evidence_refs':[str(self.work/'pipeline-manifest.json')]})
        ledger=self.ledger.read_bytes();h=self.current()['head'];new=self.next_preparation()
        self.adopt(new,old,ok=False)
        nxt=self.adopt(new,h);self.assertFalse(nxt['can_execute'])
        self.assertEqual(ledger,self.ledger.read_bytes())
        self.assertFalse(reserve_operation(self.camp,self.rid,'candidate','old-again')['can_execute'])
        a=reserve_operation(self.camp,new[0],'candidate','new-once');self.assertTrue(a['can_execute'])
        latest=self.current()['head'];shutil.rmtree(self.root)
        self.restore(latest,rid=new[0])
        self.assertTrue(self.runtime.is_file());self.assertTrue(new[2].is_file())
        self.assertEqual(json.loads((self.work/'current-session.json').read_bytes())['run_id'],self.rid)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],2)
        (self.work/'current-session.json').write_text('changed historical input')
        self.call('save','--campaign',self.camp,ok=False)
    def test_replan_refuses_unknown_or_still_reserved_operation(self):
        self.protect();reserve_operation(self.camp,self.rid,'candidate','one')
        new=self.next_preparation();self.adopt(new,self.current()['head'],ok=False)
        record_operation(self.camp,'one','unknown',{'evidence_refs':['not known']})
        self.adopt(new,self.current()['head'],ok=False)
    def test_replan_rejects_modified_predecessor_and_new_authorized_source(self):
        head=self.protect()['head'];new=self.next_preparation()
        p=self.work/'current-session.json';previous=p.read_bytes();p.write_bytes(previous+b' ')
        self.adopt(new,head,ok=False);p.write_bytes(previous)
        p=new[1]/'current-session.json';cfg=json.loads(p.read_bytes());cfg['input']=str(self.root/'other.tex')
        (self.root/'other.tex').write_text('different protected source');write_json(p,cfg)
        self.adopt(new,head,ok=False)

    def test_lost_campaign_is_locatable_without_initializing_or_substituting_an_id(self):
        h=self.protect()['head'];shutil.rmtree(self.root)
        found=self.call('locate','--store',self.store,'--case-root',self.root)
        self.assertEqual((found['head'],found['campaign_id']),(h,self.cid))
        self.assertFalse(self.root.exists())
        restored=self.restore(h)['head']
        (self.camp/'.durable-checkpoint.json').unlink()
        self.ledger.unlink()
        self.cid=initialize_campaign(self.camp)['campaign_id']
        self.cfg['campaign_id']=self.cid;write_json(self.work/'current-session.json',self.cfg)
        self.protect(ok=False)
        self.assertEqual(self.call('locate','--store',self.store,'--case-root',self.root)['head'],restored)

    def test_restore_fences_pre_loss_host_at_same_absolute_case_before_next_charge(self):
        # Sequentially mount each host's original files at the SAME logical
        # path. The old host has an exact copy, including the original marker.
        old=self.protect(); oldhost=self.root.with_name('old host')
        self.root.rename(oldhost)
        recovered=self.restore(old['head'])
        self.assertNotEqual(recovered['head'],old['head'])
        self.assertEqual((recovered['restored_from'],recovered['generation'],recovered['ledger_sha256']),
                         (old['head'],old['generation']+1,old['ledger_sha256']))
        verified=self.call('status','--store',self.store,'--campaign-id',self.cid,'--verify-restore-from',old['head'])
        self.assertEqual(verified['head'],recovered['head'])
        self.assertEqual(verified['verified_restore_anchor'],old['head'])
        recovered_host=self.root.with_name('new host');self.root.rename(recovered_host)
        oldhost.rename(self.root)
        with self.assertRaisesRegex(ValueError,'stale_workspace'):
            reserve_operation(self.camp,self.rid,'candidate','old-host-charge')
        self.call('save','--campaign',self.camp,ok=False)
        self.assertEqual(read_budget(self.camp)['used']['candidate'],0)
        self.assertEqual(self.current()['head'],recovered['head'])
        self.root.rename(oldhost);recovered_host.rename(self.root)
        self.assertTrue(reserve_operation(self.camp,self.rid,'candidate','new-host-charge')['can_execute'])
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)

    def test_lost_restore_ack_fences_old_host_and_only_latest_recovery_can_publish(self):
        from unittest.mock import patch
        import durable_checkpoint as cp
        self.protect()
        reserve_operation(self.camp,self.rid,'candidate','already-spent')
        old=self.current();oldhost=self.root.with_name('old host');self.root.rename(oldhost)
        opts=dict(store=self.store,campaign_id=self.cid,run_id=self.rid,expected_head=old['head'],case_root=self.root)
        with patch.object(cp,'install_restored_files',side_effect=OSError('injected publication failure')):
            with self.assertRaisesRegex(OSError,'publication failure'):cp.restore(**opts)
        self.assertFalse(self.root.exists())
        pending=self.current()
        self.assertNotEqual(pending['head'],old['head'])
        self.assertEqual((pending['restored_from'],pending['ledger_sha256']),(old['head'],old['ledger_sha256']))
        oldhost.rename(self.root)
        with self.assertRaisesRegex(ValueError,'stale_workspace'):
            record_operation(self.camp,'already-spent','not_executed',{'evidence_refs':['test'], 'execution_confirmed':False})
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)
        self.root.rename(oldhost)
        self.restore(old['head'],ok=False)
        # A second crash after the next committed fence must still allow
        # recovery starting solely from the original external trusted receipt.
        with patch.object(cp,'install_restored_files',side_effect=OSError('second simulated crash')):
            with self.assertRaises(OSError):cp.restore(**opts,recover_interrupted=True)
        latest=self.current()
        self.assertEqual(latest['restored_from'],pending['head'])
        new=self.restore(old['head'],interrupted=True)
        self.assertEqual(new['restored_from'],latest['head']);self.assertNotEqual(new['head'],latest['head'])
        self.assertEqual(self.current()['head'],new['head'])
        self.assertEqual(read_budget(self.camp)['used']['candidate'],1)
        self.assertFalse(reserve_operation(self.camp,self.rid,'candidate','already-spent')['can_execute'])
    def test_interrupted_retry_rejects_intervening_normal_save_even_with_identical_ledger(self):
        baseline=self.protect();self.root.rename(self.root.with_name('original old host'))
        restored=self.restore(baseline['head'])
        saved=self.call('save','--campaign',self.camp)
        self.assertEqual(saved['ledger_sha256'],baseline['ledger_sha256'])
        self.root.rename(self.root.with_name('restored host'))
        latest=self.restore(saved['head'])
        self.root.rename(self.root.with_name('third host'))
        for h in (baseline['head'],restored['head']):
            self.call('status','--store',self.store,'--campaign-id',self.cid,'--verify-restore-from',h,ok=False)
            failure=self.restore(h,ok=False,interrupted=True)
            self.assertIn('not_a_restore_only_successor',failure['reason'])
            self.assertFalse(self.root.exists())
            self.assertEqual(self.current()['head'],latest['head'])
    def test_only_parent_alias_is_normalized_not_final_case_or_member_links(self):
        # macOS /var -> /private/var has a link ABOVE the original case. An
        # alias to the case itself or a descendant is not that convention.
        h=self.protect()['head']; canonical=self.root
        alias=self.root.parent/'parent-alias'
        alias.symlink_to(self.root.parent,target_is_directory=True)
        self.addCleanup(alias.unlink)
        requested=alias/self.root.name
        self.assertEqual(self.call('locate','--store',self.store,'--case-root',requested)['head'],h)
        gone=self.root.with_name('preserved');self.root.rename(gone)
        self.root.symlink_to(gone,target_is_directory=True)
        self.call('locate','--store',self.store,'--case-root',requested,ok=False)
        self.restore(h,ok=False);self.assertTrue(canonical.is_symlink())
        self.root.unlink();self.root=requested
        restored=self.restore(h);self.assertEqual(restored['case_root'],str(canonical))
        self.assertNotEqual(restored['head'],h)
        (canonical/'work'/'link').symlink_to(canonical/'requirements.docx')
        self.call('save','--campaign',self.root/'campaign',ok=False)
        self.assertEqual(self.current()['head'],restored['head'])
    def test_explicit_archive_alias_inside_case_cannot_redirect_selection(self):
        alias=self.root/'runtime-alias.zip';alias.symlink_to(self.runtime)
        self.runtime=alias
        error=self.protect(ok=False)
        self.assertIn('linked_input',error['reason'])
        self.assertFalse((self.camp/'.durable-checkpoint.json').exists())
    def test_explicit_save_includes_unmetered_progress_and_preserves_old_ledger(self):
        first=self.protect()['head']; before=self.ledger.read_bytes()
        (self.work/'batch-1.response.json').write_text('a completed response')
        second=self.call('save','--campaign',self.camp)['head']
        self.assertNotEqual(first,second);self.assertEqual(before,self.ledger.read_bytes())
        shutil.rmtree(self.root)
        self.restore(second)
        self.assertEqual((self.work/'batch-1.response.json').read_text(),'a completed response')
if __name__=='__main__':unittest.main()
