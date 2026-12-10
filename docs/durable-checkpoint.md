# Recover a campaign after losing a workspace

**Protect before doing expensive work, not after a mount disappears.** For
long-lived jobs use a private, dedicated case root containing the authorized
sources (including TeX resources and templates), campaign, full preparation
directory, and the exact approved skill ZIP whose runtime prepared the session.
Put the SQLite vault on a separately provisioned **private persistent POSIX
volume** retained independently of that workspace. The operator must confirm
retention, privacy, locking and filesystem sync support with the host. A sibling
scratch directory, a second subdirectory of the same ephemeral disk, a public
repository, a shared/synced SQLite file, and an unverified mount are **not**
durable storage. No cloud service is provisioned or uploaded to by this tool.
It rejects overlapping roots but cannot infer storage lifetime from a path.
If no such store exists, report the infrastructure prerequisite. Do not set
the confirmation flag just to get past the guard.

Use the matching installed runtime and its pinned Python. For an **authorized
new** case only, initialize the budget and run ordinary packet preparation;
before authoring responses or reserving any candidate, protect it as below.
Keep the vault directory owner-only (0700), outside the case. Protecting a case
copies private original bytes, including review material; use only an explicitly
approved private store. Never use a home directory or a broad workspace as the
case root. Include all companion resources, linked evidence and older runs
needed for this campaign via repeated `--include /case/project/PATH`. Only
the named campaign and run trees, bound inputs/template/overlay/evidence file,
exact release ZIP and expressly included paths are copied. If the dependency
closure is uncertain, stop. Quiesce other writers. The CLI never initializes a campaign.

    python -B scripts/durable_checkpoint.py protect \
      --case-root /case/project --work-dir /case/project/run \
      --campaign /case/project/campaign --campaign-id EXISTING_UUID \
      --run-id EXISTING_RUN_ID --ledger-sha256 CURRENT_LEDGER_SHA \
      --runtime-archive /case/project/approved-runtime.zip --runtime-sha256 APPROVED_ZIP_SHA \
      --store /independent/private-vault --confirmed-private-durable-store

Record the returned head/identifiers in a trusted private handoff separate from
the case. The store maintains a per-campaign latest pointer. On protected
campaigns every successful budget reservation and outcome write snapshots the
exact proposed ledger and current files to the vault **before** updating the
local budget/returning execution authority. If the local update is interrupted
after the durable commit, the local copy can appear stale: stop; inspect the
authoritative vault and retain any uncertain reservation. Never refund by replay.
Candidate generation and CLI budget reservations require checkpoint protection;
`--local-only` is an explicit single-host exception, not appropriate for cloud
jobs and not a way to disable an already bound store.

Official current-session merge and semantic-request preparation checkpoint the protected case
before reporting success. Unmetered response files are authored by the host; checkpoint them after each
accepted batch, independent review or other unmetered change and before any
handoff. Data since the last successful save may not have been retained:

    python -B scripts/durable_checkpoint.py save --campaign /case/project/campaign
    python -B scripts/durable_checkpoint.py status --store /independent/private-vault --campaign-id EXISTING_UUID

If the campaign ID was lost, use `durable_checkpoint.py locate --store /independent/private-vault --case-root /case/project` to find that **exact** case, without creating anything. A new campaign ID cannot silently claim that same case path in this vault.

If the original workspace disappears, remount the same private store, fence
other writers, and corroborate its latest head with the latest trusted external
record; an older snapshot of the whole store cannot detect its own rollback.
Use the same original absolute case path on the new host, with that directory
**absent** (not merely empty), to preserve all original path-bound receipts.
The receipt's `case_root` is canonical: a system alias in its existing parent
(e.g. macOS `/var` for `/private/var`) is accepted consistently by protect,
locate and restore. Links at the case itself or within protected members are
not accepted. No path in a bound manifest, source or ledger is rewritten:

    python -B scripts/durable_checkpoint.py restore --store /independent/private-vault \
      --case-root /case/project --campaign-id EXISTING_UUID --run-id EXISTING_RUN_ID \
      --expected-head LATEST_TRUSTED_HEAD

Restore verifies receipts and every payload hash, **then rotates and reads back
a new ownership head in the vault before exposing the files**. It reports the
new head and `restored_from`; keep this new receipt in the trusted private
handoff. Ledger bytes, run and all protected contents are unchanged. Even if
the old host reappears at the identical absolute project path, its old marker
cannot save, obtain a new reservation, or change an outcome. Already-issued
effects are not revoked; quiesce old workers and handle uncertain operations
without replay.

If the vault commits the ownership fence but files or the result cannot be
published, the old host stays fenced. Preserve/isolate any partial directory
so the original path is absent. **Do not trust an uncorroborated new head from
`status`.** Explicitly retry with the **pre-restore trusted receipt**:

    python -B scripts/durable_checkpoint.py restore --recover-interrupted \
      --store /independent/private-vault --case-root /case/project \
      --campaign-id EXISTING_UUID --run-id EXISTING_RUN_ID \
      --expected-head ORIGINAL_TRUSTED_PRE_RESTORE_HEAD

This retry verifies the entire hash-linked chain back to that trusted head:
every step must be strictly a restore with unchanged case, files, run, ledger,
runtime and provenance. Any intervening ordinary save, charge, rebind or other
change rejects recovery from the old anchor, even if the ledger hash matches.
A successful retry acquires yet another new head before publishing. If the
original fence never committed and the trusted head is still current, use
ordinary restore instead. If the complete directory was published but the
return message was lost, do not overwrite it. Use read-only
`durable_checkpoint.py status --store PRIVATE_VAULT --campaign-id EXISTING_UUID --verify-restore-from ORIGINAL_TRUSTED_PRE_RESTORE_HEAD`.
Require a verified chain, an exact match between the returned head and that
directory's marker, no partial-restore fence, and normal startup verification
before using it. If checks fail, preserve the directory and investigate.

Restore
never overwrites an existing case, rewrites immutable paths, creates a new
ledger, executes stored code, reinstalls an environment, generates a paper,
or authorizes a retry. A restore interrupted during publication leaves
`.restore-in-progress`; retain/isolate that partial directory and restore to
the original **absent** path, never resume a partial copy. A missing private
mount, old head, wrong case/bundle, unresolved operation or corrupt payload is
a HOLD, not permission to fall back. Reinstall the exact restored skill release
at its bound location as necessary, use its verified runtime and pinned Python,
then run the normal startup readiness and independent/native checks. No Python
environment, remote issuer identity, platform credential, or trust decision is
migrated. Store and handoff access require the owner's separate backup policy.

### Authorized new preparation, same campaign

A repaired runtime cannot silently rebind old responses. When the owner
specifically authorizes preparing again under the **same** campaign, close
out existing operations using their authentic evidence and save the predecessor.
Prepare into a **different** run directory with the approved repair ZIP, preserving
the original run/ZIP, original source and requirements and exact existing ledger.
From the newly approved runtime, activate only that validated preparation:

    python -B scripts/durable_checkpoint.py adopt-run \
      --campaign /case/project/campaign --campaign-id SAME_UUID \
      --from-run OLD_RUN_ID --expected-head LATEST_TRUSTED_HEAD \
      --ledger-sha256 CURRENT_LEDGER_SHA --work-dir /case/project/new-run --run-id NEW_RUN_ID \
      --runtime-archive /case/project/new-approved-runtime.zip --runtime-sha256 NEW_APPROVED_ZIP_SHA \
      --authorization-ref NONSECRET_EXTERNAL_DECISION_REF --new-preparation-authorized

This action records an external decision reference; it does not authenticate
an owner or grant authority by itself. Reserved/unknown operations, attempts
already bound to the proposed run, altered predecessor bytes, source changes,
stale receipts and incomplete/nonmatching preparations block the switch.
Successful adoption keeps earlier run and release bytes sealed in subsequent
checkpoints; it neither spends nor refunds quota. Old runs are not writable
targets. Keep confirming any later candidate/acceptance steps as before.
