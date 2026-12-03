# TOC style persistence and native refresh

`apply_format_spec.py` consumes level declarations only from an explicitly supplied
`--official-template`, via the source-bound comment contract. A thesis input or
cached field run formatting does not independently grant style-write authority.
The contract records source hash, comment identities, raw declaration hash and
unexecuted layout clauses. Unsupported or ambiguous declarations are preserved.

Only complete dynamic TOC field intervals authorize a cache target. Locked,
malformed, mixed cache/prose paragraphs, ambiguous level styles and styles shared
with non-TOC content are preserved. Existing dependent styles retain their old
inheritance through the contract's private snapshot mechanism.

`toc-style-application.json` records application and a serialized style-definition
audit before the output is committed. This is configuration evidence only:
`native_verified` remains false. It does not refresh fields, validate page numbers,
close manual requirements, prove installed fonts or certify visual pagination.
A separate native refresh and visual inspection remain mandatory. Do not replace
cached TOC results with inferred page numbers.

If the written specification already contains nonempty TOC role or requirement
properties, template-level extension is conservatively skipped, including when
one property matches. Existing written-rule execution is preserved; the receipt
records `toc_style_written_authority_present`. This does not assert that the
written rule itself survives native refresh; that remains to be independently
verified. No implicit property-priority merge is performed.

Explicit script faces replace competing theme attributes in the same selected
TOC style slots. For example, writing `eastAsia="SimSun"` while retaining
`eastAsiaTheme` does not establish an effective explicit CJK face: the theme
can take precedence. The shared script-slot helper removes only the theme tokens
for faces authorized by the bound contract; unspecified Latin/CJK slots remain
unchanged. Synthetic CLI tests exercise both replacement and preservation.

A separate conservative compatibility projection now compacts redundant direct
CJK heading faces only when a bound TOC/PAGEREF entry resolves to one uniquely
owned source heading and a unique, paired, ordered bookmark within that heading.
The cached title must agree with the source, and every effective heading run face
must already equal its resolved paragraph-style face. Only redundant `eastAsia`
attributes are removed; the heading's effective CJK face remains unchanged.
Mixed/intentional overrides, character-style CJK declarations, themes, ambiguous
ownership, protected or unresolved fields/styles/revisions are preserved.

`toc-heading-fonts.json` records each removed attribute, source identities and
before/after XML hashes, skipped-source reasons and a serialized effective-face
audit before commit. No TOC cached text, run formatting or page number is repaired
or invented. This is not a native TOC rebuild: `native_font_retention_verified`
remains false. A native application may still copy other heading properties.
A passing configuration audit must not be reported as native font retention or
full-document acceptance; fresh native refresh/visual evidence remains required.

The CLI preserves two distinct ownership captures. `toc-source-role-bindings.json`
binds the original input before header, cover, section and style mutations,
and only that capture authorizes TOC heading projection. The broader
`source-role-bindings.json` is captured later, after layout preparation, for
the 1.0.3 execution scope. Neither receipt is native Word/WPS acceptance.
Other TOC receipts remain `toc-style-application.json`,
`toc-heading-fonts.json` and `toc-refresh-request.json`.

Both TOC audits are rerun on the final review-draft serialization after manual
markers and the scorecard are added. Successful receipts bind that final DOCX
SHA-256. A failing final audit aborts the second commit. The first-stage DOCX
and its prior receipts may remain for diagnostics: an unsuccessful run is HOLD,
not a final deliverable, even if that intermediate receipt reports valid.

## Verify an observed native refresh before accepting a derived file

Use two exact downloaded DOCX files from the same authorized native object:
one immediately before the explicit menu command, and one after save, close,
and reopen. Retain distinct version/readback references for the operator.
Refresh mode must come from what the operator actually selected, not from a
dirty field or from noticing that numbers changed.

- **Page numbers only:** use when titles, entries and scope have not changed.
  For the supported scope (one complex TOC in a gallery with nested, matched
  internal HYPERLINK/PAGEREF rows), require identical title formatting, TOC
  instructions, links, bookmark targets and all non-cache document XML, apart
  from a uniquely paired automatic caret marker. Each destination's actual
  printed footer before and after the refresh must agree with the new cache.
  Do not compute a printed page from a physical page, or equate Roman with
  decimal. If cache bytes are unchanged, the report cannot prove recomputation.
- **Entire table:** use for changed headings, levels or scope. The paired
  command only checks title placement/appearance. It does not certify links,
  destination page numbers, or a full refresh. Save and retain the uncorrected
  export when the editor changes appearance. Restore the title manually only
  on an authorized working copy when its role is unambiguous, then save,
  reopen and recheck the affected title and all destinations. Do not delete a
  same-name neighboring paragraph, especially one containing a bookmark or
  revision. A changed gallery preamble is flagged regardless of its language. Additional scopes or unsupported layouts require review, never
  guessed numbering or a simplified replacement of the TOC.
- Neither mode attests a native renderer or approves release by itself. Compare
  the actual editor-rendered title and linked destinations; keep all other
  independent native and release checks. No school, title language, font or
  numbering style is built into the audit.

Run `python scripts/native_toc_refresh_audit.py before.docx after.docx
--observations observed.json`. The observation supplies `app` (`wps_web` or
`word_web`), `action` (`page_numbers_only` or `entire_table`), same-object
`object_ref`, `saved_and_reopened: true`, the two `sha_pair` digests in order,
and `titles` in TOC field order. Each title specifies `text` and `properties`
from the bound formatting requirement: `font.size_pt`, `font.bold`, and
`paragraph.alignment` are required; include the required script-specific faces
(`font.latin`, `font.cjk`, `font.complex`) when the contract specifies them.
For page-only checks also supply `rows` in actual order, each with `anchor`,
`heading`, `before_cache`, `printed_page_before`, `printed_page_after`,
`before_ref`, and `after_ref`. These are observed values, never synthetic or
inferred. A successful structural result is `page_only_consistent` or
`title_preserved_only`; an unsupported, ambiguous or changed scope exits 2
with `review_required`. No output DOCX is produced.
