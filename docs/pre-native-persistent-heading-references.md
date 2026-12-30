# Protect independent references before a native TOC rebuild

Native full-table update is allowed to replace automatic TOC bookmark names.
A body link, PAGEREF or REF that still consumes an automatic `_Toc…`, `_TfToc…`,
or `TF_TOC_…` name can become dangling even while every TOC row remains
correct. In an authorized anonymous WPS desktop diagnostic, the updated TOC
retained 8/8/10/10 and correct running headers, but the original body link
went to the cover and the complete native PDF printed an undefined-bookmark
error for the independent PAGEREF. This observation is not a universal Word
or WPS claim.

The earlier [separation candidate](pre-native-toc-anchor-separation.md) is
for its narrower supported nonautomatic independent names: it changes the
TOC's cached operands while leaving the standalone fields alone. It explicitly
holds conventional automatic independent names and content-control TOCs.
Do not use that HOLD as a claim of safe refresh.

Use the source-first persistent-heading route **before** a native refresh:

```shell
python3 -B scripts/pre_native_persistent_heading_refs.py SOURCE.docx \
  --source-sha256 EXACT_SHA256 --inventory-only
python3 -B scripts/pre_native_persistent_heading_refs.py SOURCE.docx \
  --source-sha256 EXACT_SHA256 --destination PRIVATE-CANDIDATE.docx
```

The first command is read-only. The second creates a new isolated file;
never overwrites the source. `automatic_consumers_found` is the bounded
plan; `candidate_requires_native_review` is only structural evidence. The
`not_applicable_no_automatic_consumers` result is **not** a global safe-to-refresh
verdict; run the existing shared-anchor check for nonautomatic names and
respect all HOLDs. No result proves native, submission, or independent review
acceptance. The original candidate budget and authorized operations remain
unchanged; a new actual native test must be separately budgeted/authorized.

Support is intentionally conservative: a complete canonical OPC package with
one plain nested automatic TOC, or its exact gallery-defined `Table of
Contents` SDT wrapper, and visible complete single-run heading targets.
Resolve by existing exact bookmark identity and its structural heading,
not by guessing matching title text. Every title must be unique in the main
body, and successive TOC destinations must be strictly increasing in actual
body order (several headings may share one printed page). Duplicate title
text or reordered destinations HOLD; equal cache labels do not relax this. An explicit body `w:hyperlink/@w:anchor`
or root literal HYPERLINK/PAGEREF/REF in one main-body paragraph may consume
those automatic names. Unsupported/conditional fields, split operands, absent
or alias targets, cross-story automatic consumers, unproved target ranges,
noncanonical content controls, conflicting security metadata or ambiguous
inventory HOLD without output. A distinct stable name is deterministic,
ASCII, starts with a letter, under Word's 40-character bookmark limit, and
not an automatic-prefix name. Existing IDs and names remain intact. A new
numeric ID and identically complete title range are allocated per original
heading. Only the independent literal operand or anchor attribute changes.
The automatic TOC (including SDT), cached text/folios, numbering, existing
markers, headers and all other package members remain byte-identical; the
byte inverse of the additions and scoped operand edits must recover the source.

After an authorized real native full refresh, save/reopen, verify the actual
new stable names and all body consumers, click title and digit regions, inspect
printed footer/header and complete native PDF including independent reference
results. A synthetic automatic-name replacement test is mechanistic evidence,
not proof that a particular renderer will preserve the persistent names.
