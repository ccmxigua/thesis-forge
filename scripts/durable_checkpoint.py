#!/usr/bin/env python3
"""Private, read-back verified checkpoints. Preserving bytes does not authorize replay."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import sys
import tempfile
from uuid import UUID, uuid4
from zipfile import ZipFile, BadZipFile

sys.dont_write_bytecode = True
from semantic_contract import canonical_json, strict_json_loads, strict_json_read
from validation_budget import _locked, atomic_json

MARK = '.durable-checkpoint.json'
MANUAL_ENROLLMENT = '.manual-drive-enrolled.json'
DB = 'thesis-checkpoints.sqlite3'
CHUNK = 1024 * 1024
PORTABLE_ARCHIVE_ID = 0x54484350


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(condition, code):
    if not condition:
        raise ValueError(code)


def uuid(value):
    check(str(UUID(value)) == value, 'invalid_campaign_id')
    return value


def relative(name):
    p = PurePosixPath(name)
    check(p.parts and not p.is_absolute() and '..' not in p.parts and str(p) == name
          and '\\' not in name and '\0' not in name, 'unsafe_checkpoint_path')
    return name


def file_digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def dir_sync(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def database(store, *, create=False, write=False):
    store = Path(store)
    check(not store.is_symlink() and store.is_dir() and store.stat().st_uid == os.getuid()
          and not store.stat().st_mode & 0o077, 'private_durable_store_unavailable_or_not_owner_only')
    fp = store / DB
    if create and not fp.exists():
        try:
            os.close(os.open(fp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
    check(not fp.is_symlink() and fp.is_file() and fp.stat().st_uid == os.getuid()
          and not fp.stat().st_mode & 0o077, 'durable_database_unavailable')
    with closing(sqlite3.connect(fp.as_uri() + ('?mode=rw' if write else '?mode=ro'), uri=True,
                                 timeout=8)) as db:
        check(db.execute('PRAGMA application_id').fetchone()!=(PORTABLE_ARCHIVE_ID,),
              'portable_archive_is_not_a_working_vault')
        if write:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            if create:
                for stmt in ('CREATE TABLE IF NOT EXISTS blob(digest TEXT PRIMARY KEY,data BLOB NOT NULL)',
                             'CREATE TABLE IF NOT EXISTS snapshot(head TEXT PRIMARY KEY,record BLOB NOT NULL)',
                             'CREATE TABLE IF NOT EXISTS latest(campaign TEXT PRIMARY KEY,head TEXT NOT NULL)',
                             'CREATE TABLE IF NOT EXISTS project(root TEXT PRIMARY KEY,campaign TEXT UNIQUE NOT NULL)'):
                    db.execute(stmt)
        else:
            db.execute('BEGIN')
        yield db
        if write:
            db.commit()
            dir_sync(store)


def receipt(db, h, cid):
    row=db.execute('SELECT record FROM snapshot WHERE head=?',(h,)).fetchone()
    check(row and digest(row[0])==h,'durable_receipt_invalid')
    rec=strict_json_loads(row[0].decode())
    check(rec['schema']=='thesis-durable-checkpoint/v1' and rec['plan']['campaign_id']==cid,
          'durable_receipt_identity_mismatch')
    return rec


def head(db, cid):
    row = db.execute('SELECT head FROM latest WHERE campaign=?',(uuid(cid),)).fetchone()
    return (row[0],receipt(db,row[0],cid)) if row else (None,None)


def collect(plan):
    root = Path(plan['root'])
    files = {}
    dirs = {}
    skip = {plan['campaign']+'/'+n for n in (MARK, MANUAL_ENROLLMENT, '.budget.lock')}
    def visit(p):
        name=relative(p.relative_to(root).as_posix())
        st=p.lstat()
        parts=Path(name).parts
        check(not any((root.joinpath(*parts[:i])).is_symlink() for i in range(1,len(parts)+1)),
              'linked_checkpoint_member')
        check(not any(part in {'.git','.ssh','.aws','.gnupg','.codex','.env','.netrc','.kube',
                               '.azure','.config'} or part.startswith('.env.') for part in parts),
              'private_project_tree_contains_unrelated_credentials_or_repository')
        if name in skip:
            check(stat.S_ISREG(st.st_mode),'invalid_checkpoint_control_file')
        elif '__pycache__' in parts and stat.S_ISDIR(st.st_mode):
            return
        elif stat.S_ISDIR(st.st_mode):
            dirs[name]=stat.S_IMODE(st.st_mode)&0o700
            for child in sorted(p.iterdir()):
                visit(child)
        elif stat.S_ISREG(st.st_mode) and st.st_nlink==1:
            files[name]=(st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns,stat.S_IMODE(st.st_mode)&0o700)
        else:
            raise ValueError('nonregular_or_hardlinked_checkpoint_member')
    check(not (root/'.restore-in-progress').exists(), 'restore_incomplete')
    for name in plan['selection']:
        p=root/relative(name)
        for parent in p.parents:
            if parent==root:
                break
            dirs[parent.relative_to(root).as_posix()]=0o700
        visit(p)
    return files, dirs


def bound_external_standard_record(work, cfg, manifest):
    """A V5 checkpoint must preserve the same evidence in every authoritative stage."""
    def find(value, section):
        if not isinstance(value, dict):
            return None
        part = value.get(section)
        return part.get("external_current_standard") if isinstance(part, dict) else None
    stage = manifest.get("requirements_extraction")
    review_path = Path(work) / "review/requirements/extraction-manifest.json"
    extraction = strict_json_read(review_path) if review_path.is_file() else {}
    config_record = cfg.get("external_standard_evidence")
    records = [config_record, find(stage, "sources"), find(extraction, "sources"),
               find(extraction, "runtime_context")]
    present = ("external_standard_evidence" in cfg
               or cfg.get("schema_version") == "thesis-current-session/v5"
               or any(value is not None for value in records))
    if not present:
        return None
    check(cfg.get("schema_version") == "thesis-current-session/v5"
          and all(isinstance(value, dict) for value in records)
          and all(value == config_record for value in records),
          "external_standard_evidence_binding_missing_or_changed")
    check(config_record.get("registry_schema") == "thesis-reviewed-external-standards/v1"
          and isinstance(config_record.get("registry_sha256"), str)
          and re.fullmatch(r"[0-9a-f]{64}", config_record["registry_sha256"])
          and config_record.get("school_adoption") is None,
          "external_standard_registry_binding_invalid")
    return config_record


def projection_inputs(work, cfg, manifest):
    """Carry original CSL, bibliography and any metadata, never a temporary projection."""
    if "article_number_authority" not in manifest and "tex_overlay" not in cfg:
        return []
    from article_number_projection import bound_sources, requested
    overlay = cfg.get("tex_overlay")
    authority = manifest.get("article_number_authority")
    if not authority and (not overlay or not requested(overlay["path"])):
        return []
    check(overlay and requested(overlay["path"]) and authority, "projection_authority_missing")
    record = manifest["conversion_manifest"]
    path = Path(work) / "source-conversion" / "conversion-manifest.json"
    check(str(path) == record["path"] and not path.is_symlink() and file_digest(path) == record["sha256"],
          "projection_manifest_changed")
    sources = bound_sources(strict_json_read(path), authority=authority, inputs=manifest["inputs"],
                            expected_docx=path.with_name("source.docx"))
    check(sources["input_config"] == {k: overlay[k] for k in ("path", "sha256")}, "projection_overlay_changed")
    return [src["path"] for src in sources.values()]


def check_bindings(plan, ledger, files):
    root=Path(plan['root']); work=root/plan['work']; campaign=root/plan['campaign']
    cfg=strict_json_read(work/'current-session.json'); manifest=strict_json_read(work/'pipeline-manifest.json')
    external_record=bound_external_standard_record(work,cfg,manifest)
    raw=strict_json_loads(ledger.decode())
    check(raw['campaign_id'] == cfg['campaign_id'] == plan['campaign_id']
          and cfg['campaign'] == str(campaign) and cfg['run_id'] == manifest['run_id'] == plan['run_id'],
          'campaign_or_run_identity_changed')
    check(isinstance(raw.get('operations'),dict) and isinstance(raw.get('limits'),dict),
          'not_an_authoritative_ledger')
    for op in raw['operations'].values():
        # Opaque remote references are retained verbatim, not treated as proof.
        # An absolute reference to local outcome evidence must travel with it.
        evidence=op.get('evidence') or {}
        for ref in evidence.get('evidence_refs',[]):
            if isinstance(ref,str) and Path(ref).is_absolute():
                rp=Path(ref)
                check(rp.is_relative_to(root) and str(rp.relative_to(root)) in files,
                      'operation_evidence_outside_checkpoint_selection')
    for name, key in (('input','source'),('requirements','requirements')):
        src=Path(cfg[name]); rec=manifest['inputs'][key]
        check(src.is_absolute() and src.is_relative_to(root) and str(src.relative_to(root)) in files
              and str(src)==rec['path'] and file_digest(src)==rec['sha256'],'unbound_source_or_requirements')
    for optional in ('tex_overlay','style_template','source_evidence','external_standard_evidence'):
        if optional in cfg:
            src=Path(cfg[optional]['path'])
            check(src.is_absolute() and src.is_relative_to(root) and str(src.relative_to(root)) in files
                  and file_digest(src)==cfg[optional]['sha256'],'unbound_optional_input')
    for dependency in projection_inputs(work, cfg, manifest):
        path = case_member(dependency, root)
        check(str(path.relative_to(root)) in files, 'unbound_bibliography_projection_input')
    runtime=root/plan['runtime']
    check(file_digest(runtime)==plan['runtime_sha256'],'repair_archive_sha_mismatch')
    with ZipFile(runtime) as z:
        member=strict_json_loads(z.read('bundle-manifest.json').decode())
        check(member.get('name')=='thesis-latex2docx' and member.get('schema_version')=='thesis-skill-bundle/v1',
              'not_a_skill_bundle')
        declared={item['path']:(item['sha256'],item['size']) for item in member['files']}
        check(len(declared)==len(member['files']) and len(z.namelist())==len(set(z.namelist()))
              and set(z.namelist())==set(declared)|{'bundle-manifest.json'}, 'incomplete_or_ambiguous_runtime')
        for name,(sha,size) in declared.items():
            relative(name)
            zi=z.getinfo(name)
            check(stat.S_IFMT(zi.external_attr >> 16) in (0, stat.S_IFREG) and zi.file_size==size, 'runtime_member_type_or_size_mismatch')
            with z.open(name) as f:
                check(hashlib.file_digest(f,'sha256').hexdigest()==sha,'runtime_member_mismatch')
        if external_record is not None:
            registry_path="resources/reviewed-external-standards.json"
            check(registry_path in declared and registry_path in z.namelist(),
                  "external_standard_registry_missing_from_checkpoint_runtime")
            registry_bytes=z.read(registry_path)
            check(digest(registry_bytes)==external_record["registry_sha256"],
                  "external_standard_registry_sha_mismatch")
            registry=strict_json_loads(registry_bytes.decode("utf-8"))
            snapshot={k:v for k,v in external_record.items()
                      if k not in {"path","registry_schema","registry_sha256"}}
            check(isinstance(registry,dict) and registry.get("schema")==external_record["registry_schema"]
                  and isinstance(registry.get("snapshots"),list)
                  and sum(item==snapshot for item in registry["snapshots"])==1,
                  "external_standard_snapshot_not_in_bound_registry")
    records=manifest['code_fingerprint']; pairs=[]
    for x in records['files']:
        check(declared.get(x['path'])==(x['sha256'],x['bytes']),'runtime_differs_from_bound_code')
        pairs.append((x['path'],x['sha256']))
    check(pairs and pairs==sorted(set(pairs)) and
          digest(b''.join(n.encode()+b'\0'+s.encode()+b'\n' for n,s in pairs))
          == records['sha256']==cfg['code_sha256'], 'run_code_fingerprint_mismatch')
    # The installed pipeline remains authoritative for compatibility and semantic validation.
    return cfg['code_sha256']


def blob(db, h, *, out=None):
    row=db.execute('SELECT rowid FROM blob WHERE digest=?',(h,)).fetchone()
    check(row is not None,'missing_checkpoint_bytes')
    hh=hashlib.sha256()
    with db.blobopen('blob','data',row[0],readonly=True) as rd:
        while part:=rd.read(CHUNK):
            hh.update(part)
            if out is not None:
                out.write(part)
    check(hh.hexdigest()==h,'corrupt_checkpoint_bytes')


def put_blob(db, p, override=None):
    h=file_digest(p) if override is None else digest(override)
    if not db.execute('SELECT 1 FROM blob WHERE digest=?',(h,)).fetchone():
        if override is not None:
            db.execute('INSERT INTO blob VALUES(?,?)',(h,override))
        else:
            cur=db.execute('INSERT INTO blob VALUES(?,zeroblob(?))',(h,p.stat().st_size))
            with db.blobopen('blob','data',cur.lastrowid) as dest, p.open('rb') as f:
                while part:=f.read(CHUNK):
                    dest.write(part)
    blob(db,h)
    return h


def publish(plan, store, prior, ledger, *, override=None, adoption=None):
    root=Path(plan['root']); campaign=root/plan['campaign']; lp=plan['campaign']+'/validation-budget.json'
    cid=plan['campaign_id']
    staged=override if override is not None else ledger
    manual=None
    if plan.get('checkpoint_mode'):
        from manual_drive_checkpoint import MODE, before_publish
        check(plan['checkpoint_mode']==MODE,'unsupported_checkpoint_mode')
        manual, transition=before_publish(plan,store,prior,ledger,staged)
    with database(store,create=prior is None,write=True) as db:
        registered=db.execute('SELECT campaign FROM project WHERE root=?',(plan['root'],)).fetchone()
        if prior is None:
            check(registered is None,'case_path_already_has_an_authoritative_campaign')
            db.execute('INSERT INTO project VALUES(?,?)',(plan['root'],cid))
        else:
            check(registered==(cid,),'case_directory_campaign_mismatch')
        h,old=head(db,cid)
        check(h==prior,'stale_workspace_or_existing_campaign')
        if old:
            check(old['ledger_sha256']==digest(ledger),'ledger_or_binding_drift')
            if adoption:
                check(override is None and plan['sealed']==old['plan']['sealed']+[prior]
                      and old['plan']['run_id']==adoption['from_run']
                      and all(old['plan'].get(k)==plan.get(k) for k in ('root','campaign','campaign_id','checkpoint_mode')),
                      'invalid_transition_binding')
            else:
                check(old['plan']==plan,'ledger_or_binding_drift')
        files,dirs=collect(plan)
        if old:
            check(not set(old['files']).difference(files),'previously_retained_member_missing')
        code=check_bindings(plan,staged,files)
        members={n:[put_blob(db,root/n,staged if n==lp else None),st[-1]] for n,st in files.items()}
        if adoption:
            check(all(members[n]==value for n,value in old['files'].items()),
                  'old_case_changed_before_adoption')
        for previous in plan['sealed']:
            archived=receipt(db,previous,cid)
            past=archived['plan']
            check(plan['run_id']!=past['run_id'],'historical_run_may_not_be_reopened')
            def frozen(n):
                return n==past['runtime'] or n.startswith(past['work']+'/')
            check({n:v for n,v in archived['files'].items() if frozen(n)}==
                  {n:v for n,v in members.items() if frozen(n)},'sealed_run_or_release_changed')
        check((files,dirs)==collect(plan) and (root/lp).read_bytes()==ledger,'checkpoint_changed_during_copy')
        rec={'schema':'thesis-durable-checkpoint/v1','parent':h,'generation':old['generation']+1 if old else 1,
             'plan':plan,'adoption':adoption,'ledger_sha256':digest(staged),'code_sha256':code,'files':members,'dirs':dirs}
        b=canonical_json(rec); new=digest(b)
        db.execute('INSERT INTO snapshot VALUES (?,?)',(new,b))
        db.execute('INSERT OR REPLACE INTO latest VALUES (?,?)',(cid,new))
    # No write/reservation is acknowledged until a separate connection sees the new head and bytes.
    with database(store) as db:
        h,seen=head(db,cid);check(h==new,'durable_readback_failed');blob(db,seen['ledger_sha256'])
    if manual:
        manual.handoff(store,new,rec,*transition)
    atomic_json(campaign/MARK, {'store':str(store),'plan':plan,'head':new});dir_sync(campaign)
    return public(new,rec)


def public(h,r):
    info=dict(head=h,case_root=r['plan']['root'],campaign_id=r['plan']['campaign_id'],run_id=r['plan']['run_id'],
                ledger_sha256=r['ledger_sha256'],runtime_sha256=r['plan']['runtime_sha256'],
                generation=r['generation'],members=len(r['files']),can_execute=False)
    if 'restore_epoch' in r:
        info['restored_from']=r['parent']
    return info


def original_case_path(value):
    # Preserve the project's immutable logical identity while accepting the
    # same system-level parent spelling used to register it (e.g. macOS
    # /var and /private/var). The final case need not exist; do not follow it.
    raw=Path(value).absolute()
    check(raw.name and '..' not in raw.parts,'invalid_case_path')
    canonical=raw.parent.resolve(strict=True)/raw.name
    check(not canonical.is_symlink(),'case_root_must_not_be_a_link')
    return canonical


def case_member(value, root):
    raw=Path(value).absolute()
    check('..' not in raw.parts,'unbound_external_or_linked_input')
    path=raw
    if not raw.is_relative_to(root):
        # Find the literal case component, never a shortcut into its contents.
        # Only aliases in its existing parent chain are canonicalized.
        for ancestor in reversed(raw.parents):
            if (ancestor.name==root.name and not ancestor.is_symlink()
                    and original_case_path(ancestor)==root):
                path=root/raw.relative_to(ancestor)
                break
    check(path!=root and path.is_relative_to(root) and path==path.resolve(strict=True),
          'unbound_external_or_linked_input')
    return path


def make_plan(case_root,store,campaign,work_dir,runtime_archive,campaign_id,run_id,runtime_sha256,include):
    root=original_case_path(case_root); store=Path(store).resolve(strict=True)
    check(root.is_dir(),'missing_private_case_root')
    camp,work,archive=(case_member(p,root) for p in (campaign,work_dir,runtime_archive))
    check(root not in (Path('/'),Path.home(),Path(tempfile.gettempdir()).resolve()) and not root.is_relative_to(store) and not store.is_relative_to(root),
          'overlapping_or_broad_roots')
    names=[relative(p.relative_to(root).as_posix()) for p in (camp,work,archive)]
    check(work!=camp and archive.is_file() and re.fullmatch('[0-9a-f]{64}',runtime_sha256)
          and not (root/'.git').exists(),'invalid_project_layout_or_runtime_pin')
    cfg_path=work/'current-session.json'
    check(not cfg_path.is_symlink() and cfg_path.is_file(),'missing_session_binding')
    cfg=strict_json_read(cfg_path)
    manifest=strict_json_read(work/'pipeline-manifest.json')
    bound_external_standard_record(work,cfg,manifest)
    inputs=[cfg['requirements'],cfg['input']]
    inputs.extend(cfg[key]['path'] for key in ('style_template','source_evidence','tex_overlay','external_standard_evidence') if key in cfg)
    inputs.extend(projection_inputs(work, cfg, manifest))
    selection=set(names)
    for value in [*inputs,*include]:
        path=case_member(value,root)
        selection.add(relative(path.relative_to(root).as_posix()))
    # A selected parent covers its descendants; never scan unrelated siblings.
    minimal=sorted(n for n in selection if not any(str(x) in selection for x in Path(n).parents))
    return dict(sealed=[],selection=minimal,root=str(root),campaign=names[0],work=names[1],runtime=names[2],runtime_sha256=runtime_sha256,
              campaign_id=uuid(campaign_id),run_id=run_id)


def protect(*,case_root,store,campaign,work_dir,runtime_archive,campaign_id,run_id,
            runtime_sha256,ledger_sha256,confirmed_private_durable_store,include=(),checkpoint_mode=None):
    check(confirmed_private_durable_store or checkpoint_mode,'separate_private_storage_must_be_confirmed')
    plan=make_plan(case_root,store,campaign,work_dir,runtime_archive,campaign_id,run_id,runtime_sha256,include)
    if checkpoint_mode:
        plan['checkpoint_mode']=checkpoint_mode
    camp=Path(campaign).resolve();store=Path(store).resolve()
    with _locked(camp) as lp:
        check(not os.path.lexists(camp/MARK),'campaign_already_protected')
        ledger=lp.read_bytes();check(digest(ledger)==ledger_sha256,'ledger_pin_mismatch')
        from validation_budget_extension import HEAD, SCHEMA
        check(not os.path.lexists(camp/HEAD) and strict_json_loads(ledger.decode()).get('schema_version')!=SCHEMA,
              'diagnostic_renewal_cannot_enter_protected_checkpoint')
        if checkpoint_mode:
            from manual_drive_checkpoint import MODE, before_publish
            check(checkpoint_mode==MODE,'unsupported_checkpoint_mode')
            before_publish(plan,store,None,ledger,ledger)
            check(not os.path.lexists(camp/MANUAL_ENROLLMENT),'manual_campaign_already_enrolled')
            atomic_json(camp/MANUAL_ENROLLMENT, {'campaign_id':campaign_id,'mode':checkpoint_mode})
            dir_sync(camp)
        else:
            check(not os.path.lexists(camp/MANUAL_ENROLLMENT),'manual_campaign_cannot_rebind_as_posix')
        return publish(plan,store,None,ledger)


def confirm_preparation(work,run_id):
    from current_session import inspect_session
    ready=inspect_session(work,include_checks=False)
    check(ready.get('next_action') in {'semantic_response','merge_response','prepare_semantic_review','generate_candidate'}
          and (ready.get('binding') or {}).get('run_id')==run_id
          and (ready.get('binding') or {}).get('candidate_sha256') is None,
          'new_preparation_failed_official_validation')


def adopt_run(*,campaign,campaign_id,from_run,expected_head,ledger_sha256,work_dir,run_id,
              runtime_archive,runtime_sha256,authorization_ref,new_preparation_authorized,include=()):
    """Explicit same-ledger handover only; no authorization is issued by this tool."""
    check(new_preparation_authorized and authorization_ref.strip() and len(authorization_ref)<=256,
          'independently_authorized_new_preparation_required')
    camp=Path(campaign).resolve(strict=True)
    with _locked(camp) as lp:
        marker=read_marker(camp);old=marker['plan'];root=Path(old['root']);store=Path(marker['store'])
        check(marker['head']==expected_head and old['campaign_id']==uuid(campaign_id)
              and old['run_id']==from_run and run_id!=from_run,'old_head_campaign_or_run_mismatch')
        ledger=lp.read_bytes();check(digest(ledger)==ledger_sha256,'ledger_pin_mismatch')
        raw=strict_json_loads(ledger.decode())
        check(not any(o['outcome'] in {'reserved','unknown'} or o['candidate_id']==run_id
                      for o in raw['operations'].values()),'unsettled_or_previously_used_run')
        work=case_member(work_dir,root);previous_work=root/old['work']
        check(not work.is_relative_to(previous_work) and not previous_work.is_relative_to(work)
              and not work.is_relative_to(camp) and not camp.is_relative_to(work),'new_preparation_must_be_separate')
        plan=make_plan(root,store,camp,work,runtime_archive,campaign_id,run_id,runtime_sha256,
                       [*(root/n for n in old['selection']),*include])
        previous_cfg=strict_json_read(previous_work/'current-session.json')
        new_cfg=strict_json_read(work/'current-session.json')
        manifest=strict_json_read(work/'pipeline-manifest.json')
        check(all(previous_cfg[k]==new_cfg[k] for k in ('input','requirements'))
              and manifest.get('status') in {'host_review_required','semantic_review_request_ready'}
              and not (work/'candidate/review.docx').exists(), 'not_a_fresh_same_source_preparation')
        confirm_preparation(work,run_id)
        plan['sealed']=old['sealed']+[expected_head]
        if old.get('checkpoint_mode'):
            plan['checkpoint_mode']=old['checkpoint_mode']
        return publish(plan,store,expected_head,ledger,adoption={'from_run':from_run,'to_run':run_id,
                       'external_authorization_ref':authorization_ref})



def read_marker(campaign):
    m=Path(campaign)/MARK
    check(m.is_file() and not m.is_symlink(),'durable_checkpoint_required')
    v=strict_json_read(m)
    check(Path(v['plan']['root'])/relative(v['plan']['campaign'])==Path(campaign).resolve(),
          'campaign_location_mismatch')
    check(not (Path(v['plan']['root'])/'.restore-in-progress').exists(),'restore_incomplete')
    return v


def require_protected_work(work, *, local_only=False):
    cfg=strict_json_read(Path(work)/'current-session.json')
    campaign=Path(cfg['campaign'])
    if local_only and not os.path.lexists(campaign/MARK):
        check(not os.path.lexists(campaign/MANUAL_ENROLLMENT),'manual_enrollment_requires_authoritative_recovery')
        return
    marker=read_marker(campaign);plan=marker['plan']
    if plan.get('checkpoint_mode'):
        from manual_drive_checkpoint import active
        active()
    check(plan['run_id']==cfg['run_id'] and plan['campaign_id']==cfg['campaign_id']
          and Path(plan['root'])/relative(plan['work'])==work,'run_not_in_durable_checkpoint')


def refresh_locked(campaign, data=None):
    m=read_marker(campaign)
    return publish(m['plan'],Path(m['store']),m['head'],(Path(campaign)/'validation-budget.json').read_bytes(),
                   override=data)


def save_if_protected(work):
    if not (work/'current-session.json').is_file():
        return None
    cfg=strict_json_read(work/'current-session.json');campaign=Path(cfg['campaign'])
    if not os.path.lexists(campaign/MARK):
        return None
    require_protected_work(work)
    with _locked(campaign):
        return refresh_locked(campaign)


def locate(store,case_root):
    # Exact, read-only lookup. Survives loss of the entire original directory.
    with database(Path(store).resolve()) as db:
        path=str(original_case_path(case_root))
        row=db.execute('SELECT campaign FROM project WHERE root=?',(path,)).fetchone()
        check(row,'no_checkpoint_for_this_case_path')
        h,r=head(db,row[0]);check(r and r['plan']['root']==path,'invalid_project_index')
        return public(h,r)


def status(store,campaign_id,verify_restore_from=None):
    with database(Path(store).resolve()) as db:
        h,r=head(db,campaign_id);check(r is not None,'checkpoint_not_found')
        info=public(h,r)
        if verify_restore_from is not None:
            check_interrupted_chain(db,h,verify_restore_from,campaign_id)
            info['verified_restore_anchor']=verify_restore_from
        return info


def restore_fence(record, previous, epoch):
    # A restore may change only chain position/owner epoch, never case contents,
    # campaign, run, budget or provenance. The nonce distinguishes independent
    # restores, and is not an authorization to execute a reserved operation.
    check(str(UUID(epoch))==epoch, 'invalid_restore_epoch')
    return dict(record, parent=previous, generation=record['generation']+1,
                restore_epoch=epoch)


def check_interrupted_chain(db, current, anchor, cid):
    # The caller supplies its PREVIOUSLY TRUSTED anchor, not an untrusted value
    # scraped from 'status'. Every intervening edge must be restore-only.
    row=receipt(db,anchor,cid)
    seen=set(); tip=current
    check(current!=anchor,'no_interrupted_restore_fence')
    while tip!=anchor:
        check(tip and tip not in seen,'unrelated_restore_anchor')
        seen.add(tip); r=receipt(db,tip,cid)
        check(r.get('restore_epoch') and r.get('parent') and r['generation']>row['generation'],
              'latest_is_not_a_restore_only_successor_of_trusted_head')
        parent=receipt(db,r['parent'],cid)
        check(r==restore_fence(parent,r['parent'],r['restore_epoch']),
              'restore_fence_changed_protected_contents')
        tip=r['parent']


def install_restored_files(stage, destination):
    # No-replace publication. Never delete or overwrite an existing case.
    destination.mkdir(mode=0o700)
    pending=destination/'.restore-in-progress';pending.touch(exist_ok=False)
    dir_sync(destination);dir_sync(destination.parent)
    for p in stage.iterdir():
        p.rename(destination/p.name)
    dir_sync(destination);pending.unlink();dir_sync(destination);dir_sync(destination.parent)


def restore(*,store,campaign_id,run_id,expected_head,case_root,recover_interrupted=False):
    store=Path(store).resolve(strict=True); destination=original_case_path(case_root)
    with ExitStack() as staging:
        with database(store,write=True) as db:
            h,r=head(db,campaign_id)
            check(r is not None,'checkpoint_not_found')
            if recover_interrupted:
                check_interrupted_chain(db,h,expected_head,campaign_id)
            else:
                check(h==expected_head,'not_latest_trusted_checkpoint')
            plan=r['plan']
            manual=None
            if plan.get('checkpoint_mode'):
                from manual_drive_checkpoint import active
                manual=active()
                manual.check_prior(plan,store,h)
                check(manual.retirement_ref and not recover_interrupted,'manual_restore_requires_witnessed_takeover')
            check(run_id==plan['run_id'] and str(destination)==plan['root']
                  and destination.parent.resolve(strict=True)==destination.parent,'run_or_original_mount_mismatch')
            check(not os.path.lexists(destination),'target_must_not_exist')
            # Stage privately. Invalid/corrupt bytes do not even rotate ownership.
            stage=Path(staging.enter_context(tempfile.TemporaryDirectory(prefix='.thesis-restore-',dir=destination.parent)))
            for n in r['dirs']:
                (stage/relative(n)).mkdir(parents=True,exist_ok=True,mode=0o700)
            for n,(sha,mode) in r['files'].items():
                p=stage/relative(n)
                with p.open('xb') as out:
                    blob(db,sha,out=out);out.flush();os.fsync(out.fileno())
                p.chmod(0o600 | (mode & 0o100))
            ledger=stage/plan['campaign']/'validation-budget.json'
            check(file_digest(ledger)==r['ledger_sha256'] and file_digest(stage/plan['runtime'])==plan['runtime_sha256'],
                  'restored_binding_mismatch')

            # Re-own this identical case under a NEW immutable head before
            # publishing it. A surviving pre-loss machine at the same absolute
            # path will never pass the next ordinary protected-write CAS.
            new_record=restore_fence(r,h,str(uuid4()))
            raw=canonical_json(new_record); fresh=digest(raw)
            db.execute('INSERT INTO snapshot VALUES (?,?)',(fresh,raw))
            changed=db.execute('UPDATE latest SET head=? WHERE campaign=? AND head=?',(fresh,campaign_id,h))
            check(changed.rowcount==1,'restore_ownership_race')
        if manual:
            manual.handoff(store,fresh,new_record,'TAKEOVER',None)
        # Reopen after COMMIT; serialize publication against another restoring
        # host. An interruption does not return ownership to the previous host.
        with database(store,write=True) as db:
            current,seen=head(db,campaign_id)
            check(current==fresh and seen==new_record,'restore_owner_changed_before_publication')
            atomic_json(stage/plan['campaign']/MARK,{'store':str(store),'plan':plan,'head':fresh})
            if manual:
                atomic_json(stage/plan['campaign']/MANUAL_ENROLLMENT,
                            {'campaign_id':campaign_id,'mode':plan['checkpoint_mode']})
            for n in sorted(r['dirs'], key=lambda n:len(Path(n).parts),reverse=True):
                dir_sync(stage/relative(n))
            install_restored_files(stage,destination)
        return public(fresh,new_record)


def main():
    p=argparse.ArgumentParser(description=__doc__); subs=p.add_subparsers(dest='action',required=True)
    sub=subs.add_parser('protect')
    for n in ('case-root','store','campaign','work-dir','runtime-archive','campaign-id','run-id','runtime-sha256','ledger-sha256'):
        sub.add_argument('--'+n,required=True)
    sub.add_argument('--include',action='append',default=[],help='additional authorized project-contained input/evidence file or tree')
    sub.add_argument('--confirmed-private-durable-store',action='store_true',required=True)
    sub=subs.add_parser('adopt-run')
    for n in ('campaign','campaign-id','from-run','expected-head','ledger-sha256','work-dir','run-id',
              'runtime-archive','runtime-sha256','authorization-ref'):
        sub.add_argument('--'+n,required=True)
    sub.add_argument('--new-preparation-authorized',action='store_true',required=True)
    sub.add_argument('--include',action='append',default=[])
    subs.add_parser('save').add_argument('--campaign',type=Path,required=True)
    sub=subs.add_parser('locate');sub.add_argument('--store',required=True);sub.add_argument('--case-root',required=True)
    sub=subs.add_parser('status')
    sub.add_argument('--verify-restore-from',help='read-only verification of a restore-only chain from a trusted head')
    for n in ('store','campaign-id'): sub.add_argument('--'+n,required=True)
    sub=subs.add_parser('restore')
    sub.add_argument('--recover-interrupted',action='store_true',
                     help='validate a restore-only lineage from the original trusted --expected-head before re-fencing')
    for n in ('store','campaign-id','run-id','expected-head','case-root'): sub.add_argument('--'+n,required=True)
    args=vars(p.parse_args());action=args.pop('action')
    try:
        if action=='save':
            with _locked(args['campaign']): result=refresh_locked(args['campaign'])
        else:
            result={'protect':protect,'restore':restore,'status':status,'locate':locate,'adopt-run':adopt_run}[action](**args)
        print(json.dumps(result));return 0
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,sqlite3.Error,BadZipFile) as exc:
        print(json.dumps({'status':'blocked','reason':str(exc),'can_execute':False}));return 2

if __name__=='__main__':raise SystemExit(main())
