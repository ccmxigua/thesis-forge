"""Signed, exact-slot renewal for a retained single-host diagnostic campaign.

This module cannot enroll an authority, replace a protected checkpoint, issue
an approval, or relax the base campaign limits. An external trusted approval
bridge must attest the actual user decision first.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from semantic_contract import canonical_json, sha256_json, strict_json_read, strict_json_dumps

SCHEMA = 'thesis-validation-budget/v2'
GRANT_SCHEMA = 'thesis-validation-budget-renewal/v1'
HEAD = '.budget-extension-head.json'
PRINCIPAL = 'thesis-budget-authority'
NAMESPACE = 'thesis-validation-budget-renewal-v1'
SLOTS = {'candidate': ('candidate', None), 'word': ('full_render', 'word'),
         'wps': ('full_render', 'wps'), 'wps_acceptance': ('wps_acceptance', 'wps')}
IDENT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
SHA = re.compile(r'^[a-f0-9]{64}$')


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _trust_path():
    return Path.home()/'.config/thesis-latex2docx/budget-renewal.allowed-signers'


def _trusted_key():
    path = _trust_path()
    _require(path.is_file() and not path.is_symlink(), 'approval_authority_unconfigured')
    stat = path.stat()
    _require(stat.st_uid == os.getuid() and not stat.st_mode & 0o022 and stat.st_nlink == 1,
             'approval_authority_file_unprotected')
    raw = path.read_bytes()
    fields = raw.decode('utf-8').split()
    _require(len(fields) == 3 and fields[:2] == [PRINCIPAL, 'ssh-ed25519'],
             'approval_authority_pin_invalid')
    return raw, hashlib.sha256(base64.b64decode(fields[2], validate=True)).hexdigest()


def verify_grant(payload, signature):
    _require(isinstance(signature, str) and len(signature) < 8192, 'approval_signature_invalid')
    signature_bytes = base64.b64decode(signature, validate=True)
    raw, key_id = _trusted_key()
    # Use exact pinned bytes, not a mutable caller-selected signer path.
    with tempfile.TemporaryDirectory(prefix='thesis-budget-verify-') as tmp:
        trust = Path(tmp)/'allowed-signers'
        sig = Path(tmp)/'grant.sig'
        trust.write_bytes(raw)
        sig.write_bytes(signature_bytes)
        verified = subprocess.run(
            ['/usr/bin/ssh-keygen', '-Y', 'verify', '-f', str(trust), '-I', PRINCIPAL,
             '-n', NAMESPACE, '-s', str(sig)], input=canonical_json(payload),
            capture_output=True, timeout=10, check=False)
    _require(verified.returncode == 0 and _trusted_key() == (raw, key_id),
             'approval_signature_invalid_or_authority_changed')
    return key_id


def _identifier(value):
    return isinstance(value, str) and bool(IDENT.fullmatch(value))


def _sha(value):
    return isinstance(value, str) and bool(SHA.fullmatch(value))


def parse_grant(payload):
    fields = {'schema_version', 'campaign_id', 'grant_id', 'authorization_ref',
              'prior_ledger_sha256', 'prior_operations_sha256', 'prior_grant_ids', 'authorization_observed_at', 'authorization_choice_sha256',
              'candidate_id', 'candidate_sha256', 'slots', 'scope'}
    _require(isinstance(payload, dict) and set(payload) == fields
             and payload['schema_version'] == GRANT_SCHEMA
             and payload['scope'] == 'single-host-anonymous-native-diagnostic'
             and all(_identifier(payload[k]) for k in ('campaign_id','grant_id','candidate_id'))
             and _identifier(payload['authorization_ref'])
             and isinstance(payload['authorization_observed_at'], str)
             and bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})', payload['authorization_observed_at']))
             and _sha(payload['authorization_choice_sha256'])
             and all(_sha(payload[k]) for k in ('prior_ledger_sha256','prior_operations_sha256','candidate_sha256'))
             and isinstance(payload['prior_grant_ids'], list)
             and all(_identifier(i) for i in payload['prior_grant_ids'])
             and isinstance(payload['slots'], dict)
             and 'candidate' in payload['slots']
             and set(payload['slots']) <= set(SLOTS)
             and all(_identifier(x) for x in payload['slots'].values())
             and len(set(payload['slots'].values())) == len(payload['slots']),
             'approval_grant_shape_invalid')
    from datetime import datetime
    try: datetime.fromisoformat(payload['authorization_observed_at'].replace('Z','+00:00'))
    except ValueError as exc: raise ValueError('approval_time_invalid') from exc
    _require('wps_acceptance' not in payload['slots'] or 'wps' in payload['slots'],
             'approval_grant_wps_acceptance_requires_wps')
    return payload


def _monotone(before, after):
    """Previously charged work can be resolved, but never cleared/refunded."""
    if before == after:
        return True
    return (isinstance(after, dict) and before['candidate_id'] == after.get('candidate_id')
            and before['kind'] == after.get('kind') and before['outcome'] in {'unknown','reserved'}
            and after.get('outcome') in {'unknown','failed','completed'}
            and isinstance(after.get('evidence'), dict)
            and bool(after['evidence'].get('evidence_refs')))


def verify_extension(state):
    grants = state.get('renewals')
    _require(isinstance(grants, list) and bool(grants), 'renewal_history_missing')
    allowed_ops = {}
    seen_grants = []
    seen_candidates = set()
    seen_refs = set()
    prior_snapshot = {}
    for entry in grants:
        _require(isinstance(entry, dict) and set(entry) == {'grant','authority','prior_operations'},
                 'renewal_entry_invalid')
        p = parse_grant(entry['grant'])
        authority = entry['authority']
        _require(isinstance(authority, dict), 'approval_authority_missing')
        if authority.get('method') == 'pinned_signature':
            _require(set(authority) == {'method','signature','key_id'} and
                     authority['key_id'] == verify_grant(p, authority['signature']),
                     'approval_authority_pin_changed')
        else:
            _require(authority == host_assertion(p), 'host_observed_authorization_invalid')
        snapshot = entry['prior_operations']
        _require(isinstance(snapshot, dict) and sha256_json(snapshot) == p['prior_operations_sha256']
                 and p['campaign_id'] == state['campaign_id'] and p['prior_grant_ids'] == seen_grants
                 and p['grant_id'] not in seen_grants and p['authorization_ref'] not in seen_refs
                 and p['candidate_id'] not in seen_candidates
                 and p['candidate_id'] not in {op['candidate_id'] for op in snapshot.values()},
                 'renewal_history_or_scope_invalid')
        _require(all(key in snapshot and _monotone(op, snapshot[key]) for key, op in prior_snapshot.items()),
                 'prior_operation_rollback')
        if seen_grants:
            _require(set(snapshot) <= set(prior_snapshot) | set(allowed_ops), 'unapproved_operation_in_history')
        for slot, oid in p['slots'].items():
            _require(oid not in snapshot and oid not in allowed_ops, 'renewal_operation_id_reused')
            allowed_ops[oid] = (p, slot)
        prior_snapshot = snapshot
        seen_grants.append(p['grant_id'])
        seen_candidates.add(p['candidate_id'])
        seen_refs.add(p['authorization_ref'])
    now = state['operations']
    _require(all(key in now and _monotone(op, now[key]) for key, op in prior_snapshot.items()),
             'prior_operation_rollback')
    _require(set(now) <= set(prior_snapshot) | set(allowed_ops), 'unapproved_operation_in_renewed_ledger')
    for oid, (p, slot) in allowed_ops.items():
        if oid not in now:
            continue
        op = now[oid]
        kind, editor = SLOTS[slot]
        _require(op['candidate_id'] == p['candidate_id'] and op['kind'] == kind
                 and op['outcome'] != 'not_executed', 'renewal_operation_identity_changed_or_refunded')
        if op['outcome'] != 'reserved':
            validate_outcome(op['evidence'], p, editor, op['outcome'])
        if slot != 'candidate':
            bind = now.get(p['slots']['candidate'])
            _require(bind is not None and bind['outcome'] == 'completed',
                     'renewal_candidate_not_bound')
        if slot == 'wps_acceptance':
            render = now.get(p['slots']['wps'], {})
            _require(render.get('outcome') in {'reserved','completed','failed','unknown'},
                     'renewal_wps_full_render_not_reserved')
            if op['outcome']=='completed':
                _require(render.get('outcome')=='completed' and
                         all(render['evidence'].get(k)==op['evidence'].get(k)
                             for k in ('saved_docx_sha256','pdf_sha256')),
                         'renewal_wps_acceptance_not_bound_to_completed_full_render')
    return allowed_ops


def validate_outcome(evidence, grant, editor, outcome):
    _require(isinstance(evidence, dict) and evidence.get('candidate_sha256') == grant['candidate_sha256']
             and evidence.get('editor') == editor
             and isinstance(evidence.get('evidence_refs'), list) and bool(evidence['evidence_refs'])
             and all(isinstance(x, str) and x for x in evidence['evidence_refs']),
             'renewal_outcome_evidence_scope_mismatch')
    if editor is not None and outcome == 'completed':
        _require(_sha(evidence.get('saved_docx_sha256')) and _sha(evidence.get('pdf_sha256')),
                 'renewal_completed_editor_evidence_hashes_missing')


def candidate_file_sha(path):
    p = Path(path)
    _require(p.is_file() and not p.is_symlink(), 'renewal_candidate_file_missing')
    with p.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require_head(path, state):
    """Fail closed on loss, mismatch, or a ledger-only rollback."""
    head = path.parent/HEAD
    if state['schema_version'] != SCHEMA:
        _require(not os.path.lexists(head), 'renewed_ledger_rollback_detected')
        return
    _require(head.is_file() and not head.is_symlink(), 'renewed_ledger_head_missing')
    expected=head_record(state)
    _require(strict_json_read(head) == expected and hashlib.sha256(path.read_bytes()).hexdigest()==expected['ledger_sha256'],
             'renewed_ledger_head_mismatch')


def head_record(state):
    return {'campaign_id':state['campaign_id'], 'state_sha256':sha256_json(state),
            'ledger_sha256': hashlib.sha256((strict_json_dumps(state,indent=2,sort_keys=True)+'\n').encode()).hexdigest()}


def reject_protected(campaign):
    from durable_checkpoint import MARK, MANUAL_ENROLLMENT
    _require(not any(os.path.lexists(Path(campaign)/x) for x in (MARK, MANUAL_ENROLLMENT)),
             'renewal_protected_checkpoint_unsupported')

def host_assertion(p):
    """Host statement of an actual owner choice; NOT cryptographic authentication."""
    return {'method':'host_observed_owner_choice_unverified_cryptographically',
            'grant_sha256':sha256_json(p), 'authorization_ref':p['authorization_ref'],
            'observed_at':p['authorization_observed_at'],
            'choice_sha256':p['authorization_choice_sha256']}


def authorization(p, *, signature=None, owner_observed=False, expected_grant_sha256=None,
                  owner_ref=None, owner_observed_at=None, owner_choice_sha256=None):
    _require(bool(signature) != bool(owner_observed), 'exactly_one_external_authorization_method_required')
    if signature:
        _require(all(x is None for x in (expected_grant_sha256, owner_ref, owner_observed_at, owner_choice_sha256)),
                 'mixed_authorization_methods')
        return {'method':'pinned_signature','signature':signature,'key_id':verify_grant(p,signature)}
    _require((expected_grant_sha256, owner_ref, owner_observed_at, owner_choice_sha256) ==
             (sha256_json(p),p['authorization_ref'],p['authorization_observed_at'],p['authorization_choice_sha256']),
             'explicit_host_observed_authorization_pins_mismatch')
    return host_assertion(p)
