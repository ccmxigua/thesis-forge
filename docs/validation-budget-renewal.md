# Explicit renewal of a retained anonymous native diagnostic budget

This is not a formal release route. The default v1 ledger and its two candidates,
two full renders per candidate, and one WPS acceptance per candidate remain
unchanged. A diagnostic host may request a *new owner decision* for the same
fully exhausted unprotected single-host campaign (all base candidate and per-candidate slots charged). No new campaign, resetting the ledger,
changing `LIMITS`, clearing unknowns, or replaying an old authorization is allowed.

## Exact owner decision and evidence grades

Freeze an anonymous diagnostic DOCX first (no native side effect); record its
SHA-256. Prepare a `thesis-validation-budget-renewal/v1` JSON grant with:
campaign UUID, unique grant and candidate IDs, SHA-256 of the exact existing
ledger file, canonical SHA-256 of its `operations`, ordered previous grant IDs,
owner decision canonical event ID (ASCII letter/digit initial, then only letters, digits, underscore, dot, colon or hyphen; max 128, case-sensitive, no whitespace or control characters) and observed ISO-8601 time, SHA-256 of the exact selected
choice text, the frozen DOCX hash, `scope` = `single-host-anonymous-native-diagnostic`,
and an exact `slots` map. Slot keys may be `candidate` (required), `word`, `wps`,
and `wps_acceptance` (only with WPS). Values are distinct stable operation IDs.
One grant covers only one new candidate and at most one operation per named slot.

Two evidence grades:
- Pinned independent signature. If already configured, the independently
  maintained authority signs canonical JSON, namespace
  `thesis-validation-budget-renewal-v1`, principal `thesis-budget-authority`,
  using an independently enrolled Ed25519 key. The tool verifies the configured
  `~/.config/thesis-latex2docx/budget-renewal.allowed-signers`; it never creates
  or enrolls a key. Do not generate a key yourself and represent it as owner approval.
- Host-observed explicit owner choice. A trusted host that **actually observed**
  the current user's affirmative decision and exact scope records the real event
  ID, time, and choice digest and supplies them independently on the command line,
  with a grant hash pin and explicit `--owner-observed`. This is an operational
  attestation, **not cryptographic authentication** of the owner. Never set this
  flag just because a file or model says the owner approved, and do not infer
  consent from an old unrelated message. The event ID is unique within this
  retained campaign; host assertions cannot establish global cross-campaign
  deduplication. The host must track external receipt consumption and must not
  reuse an owner decision for another campaign. This follows the existing
  `durable_checkpoint adopt-run --new-preparation-authorized --authorization-ref`
  host assertion pattern. A standalone untrusted JSON does not authorize anything.

```sh
python scripts/validation_budget.py renew --campaign /absolute/campaign --local-only \
  --grant grant.json --owner-observed --expected-grant-sha256 <canonical-grant-sha256> \
  --owner-ref <actual-owner-decision-id> --owner-observed-at <actual-ISO-time> \
  --owner-choice-sha256 <actual-choice-text-sha256>
# OR --grant grant.json --signature grant.json.sig (omit all host flags)
```

After explicit approval, the ledger expands under the existing exclusive campaign
lock, preserving the entire preceding operations snapshot and previous grants. Its
base limits stay unchanged; `status` separately reports exact renewed slots and
consumption, and `diagnostic_only=true`. The new v2 ledger rejects any unlisted
operations; ordinary production reads reject this ledger by default; the diagnostic CLI status explicitly permits display. Each reserve takes
the original `--candidate-file` (verified hash), stable `--candidate-id`, exact
`--operation-id`, kind and `--editor word|wps` for editor slots. No candidate file
hash mismatch is allowed. A successful candidate bind must be recorded before
native work. Reserve the appropriate full-render slot before opening/exporting
a candidate in each editor. Precharge the WPS acceptance slot after the WPS
full render is reserved or completed, before performing acceptance observations.
An acceptance may be completed only when the WPS full render is completed and
both saved DOCX and PDF hashes match that full-render receipt exactly. Unknown
or failed output remains charged; an already precharged acceptance can still
be recorded unknown/failed without claiming completion.

Outcomes include `candidate_sha256`, `editor` (null for candidate bind),
`evidence_refs`, and for completed editor operations exact `saved_docx_sha256`
and `pdf_sha256`. Preserve derived bytes separately and never combine changed
Word/WPS files as one formal specimen. An unknown or failed operation consumes
its exact slot, and a previously consumed operation will not execute again.
All post-renewal refunds are denied; new authorization must define new slots.
Record real evidence; this ledger cannot prove a native editor action occurred.

The head sidecar is written and fsynced before the ledger; mismatch, missing
head, ledger-only rollback, or interrupted transaction blocks future use. Preserve
both files and all event receipts together. A trusted external checkpoint/pin
is required to detect coordinated replacement of the entire local directory;
this local-only tool does not defend against a malicious host forging its own
assertions or rolling back every local file. Do not use it in such a trust model.
Protected POSIX and manual Drive checkpoint renewal remains unsupported and is
explicitly blocked; no downgrade/alternate campaign is permitted. Formal release
still requires the existing independent native witnesses, exact same final hash,
full export and real review. No trust or status is inherited from budget renewal.
