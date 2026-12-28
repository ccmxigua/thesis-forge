# Bounded standalone bookmark recovery after a native whole-table refresh

This optional exploratory candidate is separate from a native refresh, a
release receipt, or a repair to the live editor. A renderer can rebuild its
TOC bookmarks and remove independently referenced old names, even manually
named targets. A saved dangling HYPERLINK/PAGEREF is not evidence of a failed
interactive click until the actual editor is tested. Do not use a candidate
to overwrite the source or any formal manuscript, or to silently replace
native acceptance. Subsequent whole-table refresh can remove the names again.

## Narrow eligibility

* Obtain the EXACT before and after saved DOCX versions of the same anonymous
  private object, and a separate standard download after reopening the
  after revision. The latter must be byte-identical to after. Record the
  actual app, operation, object reference, browser producer/observer and
  independently checked file reviewer. The browser observer can be the
  producer; independent file review is not independent browser observation.
  The receipt is evidence supplied by the operator, not authentication.
* A single automatic outer TOC is represented by exact nested local
  HYPERLINK/PAGEREF rows, with whole field boundaries and no extra text.
  Require matching unique heading sequence and exact non-TOC main-body
  semantic tokens (including original lexical standalone instructions and
  results), paragraph lineage and section numbering/geometry.
* The initial writable shape is intentionally limited to a paragraph-only
  top-level main body and whole single plain-text run target. Exact
  case-sensitive old name, complete paragraph and range UTF-8 SHA-256, unique
  text, same lineage position, same section, and exact corresponding current
  automatic TOC anchor are all needed. No guess by title substring,
  ordinal alone, old/new name resemblance, or locale normalization.
  Partial or multi-run targets, tables or unsupported body markup,
  cross-paragraph ranges, other stories, duplicate/hidden/unknown fields,
  changed independent instructions, other dangling refs and ambiguous
  geometry hold. A known external relationship is outside this initial scope.
* Only explicitly requested names with actually bound old standalone
  HYPERLINK/PAGEREF references now missing are restored. In this initial
  shape, the old name is itself the exact prior automatic TOC anchor;
  separate co-located old names remain outside this narrow scope. Unreferenced old
  TOC names are not restored. New TOC names and IDs are never rewritten.
* The shared existing write guards are unchanged. For this entry point only,
  exactly one direct settings.xml documentProtection with sole attribute
  w:enforcement="0", no children or text, DocSecurity=0, no other protection,
  permission, password/hash, unknown or revision markers or encryption may
  be recognized as inactive metadata. ISO/IEC 29500-1's documented
  documentProtection semantics apply only with enforcement on; off metadata
  persists ([Microsoft Learn, DocumentProtection](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.documentprotection)).
  Actual canonical document/settings/styles relationships and the complete
  OPC content-type map are validated first; orphan/alternate/unknown parts,
  external or unknown relationships, a section-level form protection
  marker, conflicting security metadata, and hidden participating TOC or
  independent reference text HOLD. A similarly named but unused settings
  part can never mask an effective protected part. No marker is removed or
  changed: settings.xml and all other parts are
  byte-identical in source and candidate. Any active, absent/unknown
  enforcement on a present marker, additional attribute or conflicting
  restriction remains HOLD. This is not an unlocking mechanism.

## Explicit entry point

Run only on owner-authorized isolated anonymous fixtures, with recorded
SHA-256 values and new nonexisting destination. Native mode requires the
separate reopened download and independently verified file evidence.

```shell
python3 -B scripts/post_native_bookmark_candidate.py BEFORE.docx AFTER.docx \
  BINDING.json CANDIDATE.docx --before-sha256 BEFORE_SHA256 \
  --after-sha256 AFTER_SHA256 --receipt-sha256 BINDING_SHA256 \
  --reopened-after AFTER-REOPENED.docx
```

The JSON binding protocol is strict, `post_native_bookmark_binding_v2`:
```json
{
  "protocol": "post_native_bookmark_binding_v2",
  "before_sha256": "64 lowercase hexadecimal characters",
  "after_sha256": "64 lowercase hexadecimal characters",
  "after_reopen_sha256": "same exact SHA-256 as after",
  "evidence_class": "native_refresh",
  "app": "wps_web",
  "object_ref": "private anonymous object alias",
  "action": "entire_table",
  "same_object": true,
  "after_saved_reopened": true,
  "producer_id": "actual browser session",
  "browser_observer_id": "actual browser session",
  "file_verifier_id": "independent file verifier",
  "browser_observed": true,
  "independent_browser_observation": false,
  "independent_file_verification": true,
  "requested": [
    {
      "old_anchor": "StableExample",
      "new_toc_anchor": "_TocExample",
      "paragraph_text_sha256": "exact whole paragraph UTF-8 SHA-256",
      "range_text_sha256": "exact whole bookmark range UTF-8 SHA-256"
    }
  ]
}
```

A synthetic test uses `--synthetic-fixture`, app/evidence_class
`synthetic_fixture`, no reopened path/SHA or browser observer ID, and
all observation/same-object/reopened/independent verification flags false.
Never pass synthetic proof as an observed native receipt.

Only `candidate_requires_native_review` (exit 0) means an isolated
candidate was generated; `hold` (exit 2) means no candidate. Insertion uses
namespace-aware raw XML offsets and fresh IDs, with both literal exact
inverse and parsed tree inverse. Original after XML is byte-identical when
only inserted nodes are removed; all other ZIP members are byte-identical.
The candidate is independently parsed again: same automatic TOC names/IDs,
same fields, unchanged lineage, and restored exact range binding to each
requested independent field. The original files and receipt are rechecked
before atomically producing a new nonexisting file.

The candidate always has `native_verified=false`,
`native_refresh_pass=false`, `native_observer_authenticated=false`, and
`submission_ready=false`. Actually open/save/reopen and standard-download
the exact candidate, exercise every applicable standalone link, compare
native page layout/TOC/field results and exact anchors, and reproduce the
next whole-table refresh separately. Never silently weaken native or
school-format gates. For unchanged title set, tested page-number-only
update may preserve existing standalone names; it is not a replacement for
whole-table refresh when heading content or hierarchy changes.
