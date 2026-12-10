# Manually back up and restore a Thesis Skill run with Google Drive

Use this opt-in route only for the owner-authorized campaign, authorized private
Google Drive folder, and one designated steward. Existing protected POSIX
campaigns remain on their original workflow. Never migrate a lost case into a
new budget. A DOCX, a downloaded capsule without its trusted witness, or a
guessed file version is not a resumable campaign.

## What lives where

- **Worker:** exact installed runtime and freshly prepared case, and separate
  0700 volatile local spool and exchange directories. The spool is a local
  SQLite working copy. Neither directory belongs in Drive or a sync folder.
- **Private Drive:** new, immutable capsule objects. Each contains exactly one
  campaign's verified runtime, authorized inputs, selected evidence, current
  ledger, candidate/review files and retained lineage. Files absent from the
  checkpoint scope cannot be reconstructed. Retained versions may take space.
  Do not share, convert, save as native Google format, overwrite an earlier
  object, or upload an active SQLite DB, WAL, temporary spool, keys, or secrets.
- **Steward:** on a different, retained machine such as the owner's existing
  Mac, one 0700 local folder for the small, exclusive HEAD journal and receipt
  JSON. No paper or SQLite in that journal. Keep it outside the worker, Drive
  sync, archive, or disposable workspace. Do not clone it or create a second
  steward. Keep trusted receipt SHA-256 values in the authorized handoff.
  If the steward journal was lost or rolled back, stop rather than bootstrap.
  The journal binds each original canonical case path to one campaign UUID.
  Starting a different authorized campaign requires its own distinct case
  path. A missing workspace is not authority to register a different UUID
  at the old path. Interrupted journal writes leave the owner binding in
  place and may be retried only for the same UUID and trusted predecessor.

The worker program does not contact Drive or authenticate a Drive account,
remote object, clock, or newly reported HEAD. The steward checks the live
private folder and matching immutable object/revision, downloads the uploaded
bytes as a new file, checks prior HEAD in the independent journal, and confirms
there is only one authorized live writer. The program checks those locally
received bytes and the journal's exact parent under a lock. The human observes
Drive, prior worker retirement, and operation outcomes; entering strings or
copying the outbound file is not evidence of any of those. An old receipt
hash proves bytes, not that no later charge occurred.

## First case and each backup

For a new explicitly authorized campaign only, initialize, prepare and verify
normally. Run the installed version's manual entry point with its exact bundle.
Use this discipline after important non-budget work and before handing off:

    python -B scripts/manual_drive_checkpoint.py start \
      --case-root CASE --work-dir RUN --campaign CAMPAIGN --campaign-id UUID \
      --run-id RUN_ID --ledger-sha256 EXACT_LEDGER_SHA --runtime-archive APPROVED_ZIP \
      --runtime-sha256 APPROVED_ZIP_SHA --spool LOCAL_SPOOL --exchange LOCAL_EXCHANGE \
      --authorized-new-campaign

Use repeated `--include ABSOLUTE_CASE_MEMBER` for authorized TeX resources,
assets or retained evidence outside the selected default paths. The case stays
fenced even if the initial handoff is interrupted; do not choose `--local-only`.

The waiting worker produces a private `CHALLENGE.request.json` plus
`CHALLENGE.thesis-backup`. Read only the new request's exact fields. Transfer the
capsule to the confirmed private Drive folder, wait for completion and download
that exact object as original bytes into an owner-controlled location. Transfer
the request JSON privately to the steward. Verify that the latest trusted
receipt still matches the proposed parent and that no previous writer is active
for a takeover. Use stable observed Drive folder/item/revision identifiers or
a real recorded immutable version identifier, never a place-holder. To check
bytes without advancing the journal, use `verify --request REQUEST_JSON
--download REDOWNLOADED_CAPSULE`; this alone never authenticates Drive or
shows that the snapshot is the latest:

    python -B scripts/manual_drive_checkpoint.py witness \
      --request REQUEST_JSON --download REDOWNLOADED_CAPSULE --steward RETAINED_STEWARD_DIR \
      --expected-prior-receipt TRUSTED_PREVIOUS_RECEIPT_SHA \
      --folder-id OBSERVED_PRIVATE_FOLDER --item-id OBSERVED_NEW_ITEM \
      --revision-id OBSERVED_REVISION --private-latest-single-writer-observed

Use `none` for the prior receipt only on genesis. Use `--former-writer-stopped`
only on a takeover when actually verified. The steward first persists and
reads back the advancing journal, then returns the new receipt file and SHA.
Retain both independently of the worker. Return that exact JSON and its
independently trusted SHA to the waiting process:

    python -B scripts/manual_drive_checkpoint.py release \
      --request REQUEST_JSON --receipt RETAINED_RECEIPT_JSON --trusted-receipt-sha256 TRUSTED_NEW_SHA

The release command grants nothing by itself. The live worker verifies its
unique challenge and progresses once. Do not send an orphan receipt file from
a timed-out witness before verifying the steward's latest. If an observation
was legitimately recorded and only its result was lost, run `steward-status`
with the known trusted SHA and campaign UUID to read it back.

## Use the ordinary execution path through the manual wrapper

Use the same source, existing semantics and actual offline checks.
For each wrapper command pass `--campaign CAMPAIGN --exchange LOCAL_EXCHANGE
--trusted-receipt-sha256 LATEST_SEPARATELY_TRUSTED_RECEIPT_SHA`. The waiting
commands emit a new challenge every time. Handle each upload/download/witness
in order; current probes and inspection remain read-only.

- `work --step save` saves an unmetered batch. `--step merge` and
  `--step prepare-semantic` run the normal official merge/staging routines.
- `work --step generate --operation-id STABLE_ID` uses the official candidate
  generator. Give `--semantic-response EXACT_RESPONSE_JSON` when required.
  It stops before actual generation until you witness the **INTENT** capsule
  containing the proposed charge. Then witness the **ACK** (settled outcome)
  or **HOLD** (unknown) capsule containing actual evidence. No fake native pass.
- For a separately performed render or approved WPS action, use `work --step
  reserve --kind full_render|wps_acceptance --operation-id STABLE_ID`. Do the
  exact action once, only after actual hooked worker output says
  `can_execute=true`. Use `--step record --operation-id STABLE_ID --outcome
  completed|failed|unknown --evidence EVIDENCE_JSON` or `--step native-record
  --evidence OBSERVED_WPS_JSON`, then witness the outcome capsule. Mere
  observation JSON is not independent release approval.
- `work --step adopt-run` uses the normal same-ledger adoption checks and
  requires actual separate authorization (`--new-preparation-authorized
  --authorization-ref REF --work-dir NEW_RUN --run-id NEW_ID --runtime-archive
  APPROVED_ZIP --runtime-sha256 APPROVED_ZIP_SHA`). It does not refill attempts.

No new trial, format/Word/WPS acceptance, delivery or original-file change is
inferred. Manual mode never refunds a charge. Do not resume any earlier intent
by re-running a command or reusing its acknowledgement. When a Drive write or
side effect might have happened, inspect the authoritative private observations
and keep the case on HOLD while it is unresolved. Without a trusted, serialized
steward, no continuation is safe.

## Recover after workspace loss

Do not copy a spool onto Drive. Retire the old writer first (verify it is
stopped and any external effects are settled); keep a real retirement
reference. Use the independently known latest HEAD/ACK/TAKEOVER receipt from
the same steward, download its exact private capsule again and verify bytes.
Never substitute the "latest-looking" file, a latest search result, an older
receipt even with identical ledger hash, or a missing source/candidate.

    python -B scripts/manual_drive_checkpoint.py restore \
      --capsule REDOWNLOADED_CAPSULE --receipt LATEST_TRUSTED_RECEIPT_JSON \
      --trusted-receipt-sha256 LATEST_TRUSTED_SHA --case-root ORIGINAL_ABSENT_CASE_PATH \
      --spool NEW_EMPTY_LOCAL_SPOOL --exchange LOCAL_EXCHANGE \
      --former-writer-stopped --retirement-ref TRUSTED_STOP_OBSERVATION

Before exposing the case, the new process waits for a fresh **TAKEOVER**
capsule/receipt. Its parent must be the steward's exact latest HEAD; the
ledger and protected files remain byte-identical. The former writer cannot
receive a fresh witness on the old parent. This is human-supervised serial
handoff, not automatic Drive locking. If the latest state is INTENT or HOLD,
or old-worker retirement cannot be established, do not activate a writable
workspace, even with a valid hash. A crash before witness cannot have issued a
grant. A crash after witness but before a settled/verified ACK leaves the
charge pinned outside the old workspace; do not assume it did not execute.
If publication of a witnessed TAKEOVER was interrupted, isolate partial
material without overwriting it, verify the steward's latest receipt/readback
and retire the interrupted process before initiating another takeover from
that **latest** receipt. Original paths, external issuer access and Word/WPS
dependencies must still match. No missing final thesis or historical unbacked
checkpoint is magically recovered by enabling this mode.
