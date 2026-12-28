# Bounded body REF cache candidate

This **optional private candidate** is for a plain main-story complex
`REF ExactBookmark` whose saved and native printed cache is demonstrably
stale. It is not a live field evaluator or a release gate.

Require an exact saved source, a separately downloaded copy after native
export/print, and a third standard download after an actual attempted native
field refresh. The three DOCX payloads must be exactly equal, and the native
PDF must be immutable. Native observations identify the private same-object
alias, approved application, refresh outcome, operator and separate file
verifier; file verification is not independent browser observation. The operator and
file-verifier role IDs must be distinct stable ASCII protocol identifiers;
whitespace and case aliases are rejected. These are declared identifiers,
not authenticated independent identities, and native_observer_authenticated
remains false.
Synthetic tests are explicitly labeled synthetic and cannot pass native gates.

First use the read-only inventory:

```sh
python3 -B scripts/post_native_body_ref_cache_candidate.py source.docx --inventory-only
```

Build a receipt using the exact inventory rows for every stale REF (plus the
physical page of the native stale line). The receipt schema is
`thesis-body-ref-cache-v1`: `source_sha256`, `pdf_sha256`,
`post_sha256`, `attempt_sha256`, `object_alias`, `app: wps_web`,
`synthetic: false`, `native_update_outcome: stale_unavailable`,
`operator`, `file_verifier`, `independent_browser_observation: false`,
`independent_file_verification: true`, and `rows`. All inventory keys in
each row are exact, not manually transcribed or guessed; add only `page`.
The exact UTF-8 receipt SHA-256 is required. Duplicate JSON keys, non-finite
numbers, unknown fields, symlink receipts, mismatched bytes or receipt changes
during proof are rejected before creating a candidate.
Then:

```sh
python3 -B scripts/post_native_body_ref_cache_candidate.py source.docx \
  --pdf native.pdf --post after-print.docx --attempt after-native-update.docx \
  --receipt receipt.json --receipt-sha256 EXACT_RECEIPT_SHA256 \
  --destination isolated-new-candidate.docx
```

Only literal no-switch complex REF controls in otherwise plain visible
direct body paragraphs, each one dedicated text result run, are eligible.
Bind the exact case-sensitive bookmark to a full nonempty visible structural
heading range (one or several pure text runs), not a heading string search.
Every overlapping target bookmark must cover exactly the same complete range;
a cross-paragraph bookmark overlapping a control paragraph is HOLD.
Repeated title text is not identity. Hidden/revised/malformed/numbered,
unsupported REF switches or stories, ambiguous references, duplicate names,
mixed cache runs, actual active or uncertain protection, or unsupported
OPC layout are HOLD. An exact inactive protection marker is preserved
byte-for-byte under the stricter canonical graph/security guard.

Native evidence is injective: the full visible control line must be unique in
all source stories and the native PDF, independently by PyMuPDF and pypdf,
at the exact physical page. A partial match or another control reusing one
printed occurrence is HOLD. Check physical page frame and actual source
sheet size, text trace/paint order and ink; arbitrary PDF clip paths,
hidden text render modes, XObjects and inline images are HOLD. Only default
unclipped content and the observed exact initial WPS full-page rectangular
clip are eligible, with no other clipping.

The candidate rewrites only approved cached text byte slices, not field
instructions, targets, ranges, source heading text, page numbering, TOC or
other caches. Raw XML inverse must exactly recreate the original; validate
all ZIP members, preserve all other payloads including settings, rebind the
candidate and recheck immutable evidence. Never overwrite the source or
existing destination.

Success means `candidate_requires_native_review` only; native flags and
submission-ready remain false. HOLD exits 2 and creates no output.
Upload a private isolated candidate, reopen, inspect both controls, click
the independent links, native export and standard readback again. Verify
every affected printed line, other fields, links, TOC and page geometry.
Even a correct saved/reopened/exported cache remains a cache correction:
a subsequent title edit or native Update Entire Table can leave new stale
REF values. Do not declare automatic real-time evaluation fixed. Numeric
TOC navigation, Word logical folios and live chapter headers are separate.
