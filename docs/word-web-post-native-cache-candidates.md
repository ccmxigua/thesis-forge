# Bounded post-native cache candidates (not native refresh or release evidence)

The section-local header generation candidate does not give Word Web a new
field evaluator. If a real re-open shows an old STYLEREF cached title after
a body heading edit, or a native automatic TOC rebuild gives displayed
folios that disagree with independently observed target footers, record the
native failure and keep the native release HOLD. Do not change the school's
logical folio numbering, freeze a dynamic field, guess page offsets, or
turn a manually repaired cache into a claimed native whole-refresh PASS.

The following two separately staged operations preserve the document's
dynamic field structure within tightly bounded scopes. They are fallback
candidate preparation steps requiring a separate decision to use that
workflow, not automatic replacement of the only manuscript. Neither
establishes native provenance, full Word/WPS equivalence, or release readiness.

## A. Existing section-local dynamic chapter cache after a later title edit

Use only when the document already has independently owned section-local
STYLEREF fields, the exact saved source is available, the body start section
is independently established, and each stale chapter section was observed.
Do not call this on the unsplit body of an earlier document.

    python scripts/word_web_section_header_cache_refresh.py SOURCE.docx CANDIDATE.docx \
      --source-sha256 <exact-source-sha> --body-start-section <one-based> \
      --expected-stale-section <one-based> [--expected-stale-section <one-based> ...]

Supply stale section indices in ascending order, once each. For school-bound
preparation also pass `--format-spec ACCEPTED-SPEC.json
--format-spec-sha256 <exact-spec-sha>`; the same section plan must validate the
source and output. Without this pair the receipt marks diagnostic-only scope.

The candidate requires a terminal body range with multiple existing next-page
sections, each beginning with exactly one direct paragraph of the same
resolved chapter style. It requires one unlocked supported dynamic default
header per section and an existing explicitly referenced active PAGE footer.
Active even headers are either preserved static institutional text or
distinct dynamic headers with identical resolved field semantics. Front
matter, active first-page body variants, shared header ownership, mixed
format cache runs, uncertain style inheritance/heading identities, odd/even
forced starts, logical-number restarts in later body sections, and mismatched
observed stale section sets are protected boundaries. Unsupported cases
hold rather than altering their structure.

Both the initial split and a later STYLEREF cache preparation reject write
protection, document protection, permission ranges and revision markup.
A single direct trackRevisions setting with only a val attribute of 0, off
or false preserves the existing disabled state. Duplicates, other payloads
and other locations hold. REF preparation retains its stricter rule on
the presence of this setting. Never delete a marker to obtain a candidate.

Treat header preview as an operation that can change the saved file. In one
six-page Word Web control, entering preview without typing or updating a
field eventually added blank cover header and footer parts and a blank front
header. Their new references appeared after docGrid. An early download was
still unchanged despite the saved indicator. A later download already had
these changes while preview was open. Keep the source and both downloads
separate. Bind each print observation to matching downloads on both sides.
Avoid entering preview when checking only the visible page.

Inspect every saved section before splitting, binding or preparing header
results, including sections before the body. The header writers report
one-based section numbers in `header_section_order_unresolved`. The lower
level compatibility report stores a zero-based `evidence.section`. Preserve
a failing revision. Any order repair belongs on an independently reviewed
copy and needs fresh native observations. A matching print alone cannot
resolve this finding.

Check the effective document and character defaults, the chapter title and
all active body header and footer styles for hidden text. Each active
footer must resolve to a single visible decimal PAGE field with no other
visible content. A lock or dirty flag on any simple field or complex field
control, including a separator or end, blocks the relevant header or footer.
These checks also cover even-page stories when enabled.

Only the existing stale cached result strings may change. The XML change
is independently reversed to verify every other control, field instruction,
formatting node and paragraph. The original DOCX body including its TOC,
styles, sections, page numbering, footers, relationships, static headers,
and every other package member remain byte-identical. The output never
overwrites an existing path.

Cache preparation for STYLEREF and REF preserves the original header bytes
outside the bound result text. A changed run may need an expanded empty text
element or a local xml:space adjustment to retain spaces. The writer checks
the complete parsed result against the intended edit and rejects ambiguous
text markup. ZIP compression may differ. Compare uncompressed parts and
retain the distinct source and candidate file hashes.

A real native title edit that leaves an old cached header is **still a failed
native live-update test**. This command creates a proposed cache preparation
for the exact saved title state. It can need repeating after subsequent title
edits. Check the candidate itself on all affected native pages and continuation
pages after saving/reopening, with independent native acceptance as required.

## B. Post-automatic-TOC-refresh cache or split-link candidate

This operation is even narrower and is not enabled merely by observing the
wrong numbers in a Word Web screenshot. It requires:

1. The exact frozen DOCX from the failed native whole-table refresh, saved and
   reopened, and its SHA-256.
2. The exact independently exported native PDF from that same document
   version, and its SHA-256. A local LibreOffice PDF, screenshots alone, a
   manually transcribed physical/printed offset, or an old version is not
   native PDF evidence.
3. A separately supplied page-map observation manifest, with its own SHA,
   containing every exact source anchor, heading, old cached folio, target
   physical page and actual visible printed footer, plus the editor,
   object/session reference and independent observer/export binding.

The checked observation manifest has exactly these keys:

    {
      "protocol": "post_native_toc_page_map_binding_v1",
      "source_docx_sha256": "<exact>",
      "pdf_sha256": "<exact>",
      "evidence_class": "native_pdf",
      "app": "word_web",
      "object_ref": "<exact private saved/reopened object and version reference>",
      "action": "entire_table",
      "saved_reopened": true,
      "independently_observed": true,
      "reviewer_id": "<independent review identity>",
      "producer_id": "<different source/export operator identity>",
      "rows": [
        {
          "anchor": "<exact existing current TOC bookmark>",
          "heading": "<exact target source heading>",
          "old_folio": "<bound wrong rendered cache>",
          "physical_page": 1,
          "printed_footer": "<observed actual printed folio>"
        }
      ]
    }

This is an illustrative schema, not an observation receipt. Do not invent,
reuse or supply a claimed native object/identity on a synthetic test. Because
local code cannot authenticate the human or editor identity, even a checked
manifest never becomes a native release receipt. The script independently
matches the supplied page map to the actual bound PDF: a source-bound
directory interior, one printed same-line cached row, one unique visible
target heading outside that directory, its exact section/page geometry, and
a uniquely visible footer of the source-bound PAGE format. It checks all rows,
ordering and coverage. A broken or missing old directory link cannot provide
the target mapping; this operation reads actual target title and printed
footer ink instead. A duplicate or ambiguous style identity is a hold under
the existing strict source parser.

A native-normalized representation may have all result rows unstyled and one
TOC-styled paragraph containing only the unique outer complex TOC end control.
The bounded parser accepts this exact terminator identity, never an arbitrary
empty or visible TOC-styled paragraph outside the field. Every preceding result
row must be an adjacent direct body paragraph with an exact nested HYPERLINK
and PAGEREF to the same unique actual structural heading; no mixed controls,
ambiguous styles or stale title changes are accepted. This is a read-only
source recognition correction, not a page-number fix. The special shape can
be considered for `cache_only` only after all independent native evidence
requirements are satisfied; `split_hyperlinks` must still hold if its output
no longer satisfies the strict terminator-specific nested field representation.

    python scripts/post_native_toc_candidate.py SOURCE.docx NATIVE.pdf MAP.json CANDIDATE.docx \
      --source-sha256 <exact> --pdf-sha256 <exact> --receipt-sha256 <exact> \
      --mode split_hyperlinks

`cache_only` preserves the entire nested field representation and changes
only the exact independently validated incorrect cached PAGEREF text.
For this mode the writer binds each text node to the original XML byte
positions, reparses the edited part and verifies every other member.
The receipt records the number of changed results. XML comments, a byte
order mark and equal numbers elsewhere retain their original bytes.
Encoded or ambiguous result tokens hold. The ZIP container may be recompressed.

Both modes require readable, unrepaired PDF pages with matching geometry.
A word crossing into the footer band prevents attribution. Check each
active PAGE footer for visibility, field locks and pending updates, including
inherited styles and locked controls. Preserve dormant definitions. A lone
explicit disabled tracking flag in the original settings remains unchanged.
Active tracking, revision markup, permission ranges and protection hold.

`split_hyperlinks` additionally replaces the supported native-generated
per-row nested HYPERLINK wrapper with two explicit internal hyperlink
wrappers: one carrying the unchanged title runs, and one carrying the full
PAGEREF instruction/control/result runs. They share the exact existing
unique bookmark; tab and dot leader placement are preserved. The outer
automatic TOC instruction and every PAGEREF instruction remain dynamic.
The current candidate does not support arbitrary manual directories,
multiple TOC fields, unknown field structures, dirty/locked fields, unbound
style or bookmark identity, or ambiguous target rendering. It refuses to
repair when no evidenced folio mismatch exists.

The separate `--synthetic-fixture` flag is only for isolated fixtures
explicitly labeled `evidence_class=synthetic_fixture`,
`app=synthetic_fixture`, `saved_reopened=false`,
`independently_observed=false`; it cannot substitute a synthetic receipt
in the native route. No genuine native proof is generated by these tests.

After a candidate is created, bind its new exact DOCX and actual new native
output, verify every visible folio and both title/numeric links, and rerun
the existing full native release gate. Another whole-TOC refresh may replace
the repaired result. A repair candidate must not be presented as an
automatic refresh fix or used to bypass the school or native gate. If the
required independent PDF or exact map is unavailable, do not generate this
candidate or infer numbers from known physical pages.

Both commands return nonzero HOLD with no new output on unsupported or
unverified scope. Even a successful candidate-generation exit is
`candidate_requires_native_review`, not a native PASS.

## C. Read-only saved-cache observations, without a native PDF

`python scripts/native_source_cache_diagnostic.py SOURCE.docx` reports the exact
saved active STYLEREF cache, the resolved field operand, and an independently
read source first-heading candidate when its direct style matches the field.
It distinguishes exact known field error strings from a different saved
cache, a matching cache or an unbound source heading. A matching cache is not
proof of native display, pagination or live field refresh; the diagnostic
always reports native_verified=false and submission_ready=false. It does not
change any DOCX, protection setting, source style, native gate or required PDF
proof. It cannot fix a native evaluator that overwrites a cache or resolves a
field differently. Keep WPS/Word native acceptance separate from this source
observation.

### Mapped title checks

If a chapter opens under an earlier name, preserve the saved DOCX, its print
and the newly opened view separately. A plain-text content control can load
its value from a Custom XML part. The visible run and the cached header can
agree while that part still contains the previous name. See Microsoft's
[WordprocessingML binding](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.databinding)
and [Office 2013 binding](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.office2013.word.databinding)
descriptions.

Run `python scripts/native_source_cache_diagnostic.py SOURCE.docx`. For a
directly matched chapter style, inspect the row's `mapping` and
`classification`. An exact mapping records digests for the part, binding
and plain value. A mismatch reports `mapped_text_value_mismatch`, leaves
the heading candidate unresolved and preserves the observed header cache.
The report omits the stored text. Its exit code indicates whether the
diagnostic ran. Check the observations before using them.

The mechanical STYLEREF and TOC checks use the original package. They
resolve an explicit store ID through the document and item relationships,
then compare each measured inline plain-text control with its selected XML
element, including spaces and case. Supported paths have absolute named
element steps with optional positive numeric positions and either no
namespace or one explicit prefix. A step without a position must identify
a single element. Ambiguous relationships, unsupported bindings or paths,
and mapped field results hold the affected check. Unbound TOC galleries
and ordinary bookmarks retain their existing checks. An unresolved optional
body paragraph still counts when looking for a source-order contradiction.
It cannot establish the chapter for a continuation page. The report lists
such observed paragraphs separately under `unresolved_body_mappings`.

For the TOC, examine `strict_source_issue` in the saved-cache comparison.
Both cache preparation modes stop on unresolved mapped targets, even when
the current PDF shows the expected text. They leave the source untouched.
Never unlink the control, rewrite the store, guess a replacement element
or flatten the field to clear a hold. Keep print, saved cache, live title
change and independent native reopen as separate observations. Exact
serialized values alone establish none of the editor behaviors.

## D. Existing independent REF bookmark headers (diagnostic-only candidate)

In one paired five-page Word web control, only the second chapter header
instruction differed between the inputs. After the same title edit, a native
TOC rebuild and reopening, both REF and STYLEREF still showed the earlier
title in the editor and stored header results. Word Print used the changed
title for STYLEREF at each of those three observations. REF kept the earlier
title in print too. In the STYLEREF copy, all three title clicks and all
three number clicks reached the intended headings, yet the TOC displayed
1, 3, 4 against visible footers VII, 25, 26. Keep these observations scoped
to the tested files and record clicks, folios and live updates separately.

Do not replace STYLEREF with REF as a presumed fix. An isolated native WPS
experiment showed an existing REF field can retain its old heading after a
bookmark-internal heading edit, whole-TOC update, save, F9 and reopen. The
new operation is restricted to files already using an independent single
REF header per body section. It does not add sections or fields, rewrite
bookmarks, remove protection markup, update the TOC, or modify the school
format/acceptance requirements.

    python scripts/bookmark_ref_header_cache.py diagnose SOURCE.docx \
      --binding 3:StableChapterA --binding 4:StableChapterB
    python scripts/bookmark_ref_header_cache.py prepare SOURCE.docx NEW.docx \
      --source-sha256 EXACT_SHA --expected-stale 4 \
      --binding 3:StableChapterA --binding 4:StableChapterB

Supply exact existing stable names for every terminal body section and the
exact observed stale section set. The named reference must enclose the entire
unique direct section-first Heading 1 title, with a single heading of that
style in the section, and one independent default header/explicit PAGE footer;
only exact bare REF instructions are supported. Case aliases, cross-section
or partial ranges, shared headers, additional heading matches, odd/even or
first-page variants, uncertain numbering, locks/dirty fields, macros,
signatures, and any protection markup hold. The diagnostic can read protected
sources but preparation refuses them. Cache-only XML changes are inverted to
verify field controls and all formatting unchanged, and every other package
member is byte-identical. The candidate never overwrites an existing file.
A new native render/review is required; neither candidate generation nor
persisting the cache after a save/refresh proves live update or release.

## E. Anonymous stable-bookmark header controls

Use only in a separate authorized compatibility test. Never change an
institutional STYLEREF requirement based on an application-specific result.
Start from an unprotected copy with independently owned default headers,
a single direct chapter heading per terminal body section, a valid PAGE
footer and correct existing caches. Specify every target section in order.

    python scripts/bookmark_ref_header_cache.py bind SOURCE.docx BOUND.docx \
      --source-sha256 SOURCE-SHA --binding 3:StableChapterA --binding 4:StableChapterB

The bind mode surrounds whole heading runs with additional named bookmarks
and changes only the corresponding header instructions. It allocates unused
IDs by default. Optional `--first-id` selects the first ID for exact replay.
The original TOC targets, footer bytes, styles, settings and pagination must
survive review. The prepare mode recalculates only the exact specified stale
results on another copy. It refuses to write through document protection,
tracked revisions, unresolved bookmarks or unsafe field results. Hidden
defaults, cell revisions and heading characters outside the supported plain
text runs also block the write. The
read-only diagnosis can report a saved cache even when editing is forbidden.
A header that stays stale after renaming the chapter fails live update,
including when an explicit recalculation later displays the correct text.

## F. Saved TOC comparison

    python scripts/native_toc_cache_diagnostic.py BEFORE.docx AFTER.docx \
      --before-sha256 BEFORE-SHA --after-sha256 AFTER-SHA

Use the separately downloaded bytes for each observed revision. The diagnostic
compares explicit section properties and page numbering, linked header/footer
parts, settings and compatibility mode, nested HYPERLINK and PAGEREF field
instructions, saved text and bookmark targets. It can observe a control
without an automatic TOC followed by a file containing one. It does not
identify a command from bytes. A renamed or reused automatic bookmark may
leave rows unmatched. Duplicate same-section heading texts and internal
space changes also leave targets unmatched. Story digests identify saved ZIP
member bytes. Nested conditional fields are excluded from standalone controls.
Inspect any strict-source issue separately. Duplicate
TOC styles remain subject to the full existing gate.

Add `--section-stories` when a save rewrites relationships or changes a
header or footer. The report resolves the document and settings parts before
checking each section's default, first-page and even-page definitions. Each
kind and variant has its own chain. A reference can be `direct`, `inherited`
from its last declaring section, or `absent`. An explicit part with zero
text characters can interrupt that chain. It may contain drawings or other
material. The `enabled` flag describes the section and document switches.
A stored first-page definition may be disabled in one section and inherited
in a later section that enables it.

Review `comparison.section_stories.changed_slots` alongside the two
`section_stories.sections` lists. Equal section counts allow an ordinal
comparison only. Different counts leave the list null. A change to a part
name or a relationship ID can preserve the exact bytes. A target swap can
change the selected part while the section XML stays identical. Every
referenced part keeps its own raw hash and local relationships-file hash.
These hashes do not follow dependencies or evaluate fields.

The auxiliary markup digest uses exclusive XML canonicalization with
comments after omitting just `w14:paraId` and `w14:textId` on `w:p`.
A separate count and hash retain those values by paragraph position.
The text digest joins all stored `w:t` nodes, including hidden text.
Instruction and cache digests cover the reported PAGE, REF and STYLEREF
fields in diagnostic order. Equal digests cannot establish visual identity,
actual page selection, printed page numbers or a live chapter update.
An unresolved settings relation or conflicting variant switch holds this
optional comparison. Omitting the option preserves the original report.

Add `--title-context` to inventory literal directory titles independently of
style-name resolution. This optional view adds `literal_directory_titles` to
each observed package and `literal_title_counts` to the comparison. It covers
plain paragraphs directly in the body or in a single block content control,
outside complex fields. It excludes mixed run markup, nested containers and
table cells. The recorded section, XML path, position relative to a TOC and
shared content control describe the saved text. They do not establish
visibility, host authorship or the title a school wants to keep. The default
comparison stays unchanged.

A manual heading may coexist with an application's built-in heading inside
a TOC control. On one anonymous WPS insertion the saved file contained both
`CONTENTS` and `Table of Contents`, along with two paragraph styles named
`toc 1` after normalization. The strict style ambiguity can mask a separate
unbound title. The title inventory does not choose a style or edit the file.
Check both conditions on anonymous controls before interpreting a native
result. Do not remove a required heading from a school document.

Keep the same-revision native print PDF, actual physical page, printed footer,
title-click result and numeric-glyph click result in independent observations.
A correct nested target, a cached PAGE result, a local PDF link and a working
standalone number each leave an automatic TOC number click unverified.

### Separate saved title changes from folio changes

Use an independent, untouched copy of the same synthetic input. Save a second
copy after an equal-length heading edit and an explicit page break, before
activating the automatic TOC command. Check that the downloaded body already
contains both edits and the old TOC. Keep each download and its hash. A saved
indicator can precede the updated download. If an early download lacks an
edit, preserve it and obtain a fresh download of the same object. Repeating
the editing command could introduce an extra break.

Record the exact control or ribbon item used, any mode selected, editor,
visible revision and time. Use independent copies for page-only and whole
updates if both are available. The [Word update guide](https://support.microsoft.com/en-us/word/update-a-table-of-contents)
describes these choices. When the editor exposes only one command, record
its label and leave the unobserved modes unverified. Preserve the saved
result and a separate download after closing and reopening the same object.

    python scripts/native_toc_cache_diagnostic.py BEFORE.docx AFTER.docx \
      --before-sha256 "$BEFORE_SHA" --after-sha256 "$AFTER_SHA" \
      --refresh-signals --signal-control CONTROL.docx \
      --signal-control-sha256 "$CONTROL_SHA" --signal-reopened REOPENED.docx

Use independent regular files with exact hashes and paths free of traversal
components and user-created symlinks. Optional control and reopened files
can be omitted. A supplied reopened file must be byte-identical to AFTER.
If it differs, retain both revisions and compare them separately. Matching
bytes alone cannot establish that a reopen occurred.

This read-only option covers a single automatic heading-range TOC, in
direct body paragraphs or one unbound block content control. Each row has
one local HYPERLINK field or one local `w:hyperlink`, with a literal title, a
tab and a matching nested PAGEREF. Mixed shapes, relationship-backed links,
ambiguous ranges, hidden results, dirty or locked controls and unsupported
field instructions hold. The default parser, candidate writers and strict
native checks retain their existing scopes.

A newly inserted Word web directory can store `TOC \o \z \u \h`
without an explicit heading range. The read-only comparison recognizes
this form only in a plain, uniquely identified built-in directory control
with nested local fields, the first link in the opening paragraph and a
separate end-only paragraph. `signal_context.explicit_heading_range` stays
null in that case. A literal range is reported as a pair of levels.
Record the setting shown by the editor independently. A change in the
included rows can leave individual matches available but must withhold
the complete-set totals.

For each matched target, inspect `direct_page_break_before` separately from
the literal break counts. True and false report a direct paragraph setting.
Null means the paragraph has no direct declaration. Styles and defaults
can still affect layout. A malformed or ambiguous direct flag withholds
the comparison. None of these observations locates a rendered page.

In an anonymous Word web experiment, enabling only Page break before
on the first subheading moved that heading to the next page. Freshly
inserted directories on either side showed 2, 3, 4, 5 and 2, 3, 5, 6.
Only the last two labels changed. Showing just level one gave 2 and 5.
Showing two levels restored the four labels. After closing and reopening,
the four targets were on physical pages 3, 4, 6 and 6 with visible editor
footers 8, 9, 11 and 11. The two rows on page 6 alone rule out a uniform
offset for this case. Rebuilding a directory or filtering its levels
cannot stand in for observing a particular update command.

Some editors enclose the directory in a return bookmark. The read-only
comparison accepts an exact, unreferenced `_GoBack` pair in a single
`Table of Contents` gallery control. It must start before the literal title,
outside the field, and finish immediately after the outer field end on the
final row or a dedicated end paragraph. Other markers, additional content,
bindings and bookmark references in any saved story withhold this result.
Keep the bookmark and original package intact.

An editor can also save one zero-width `_GoBack` inside an existing heading
bookmark after a text edit. The read-only comparison identifies an exact,
unreferenced, adjacent start and end pair strictly inside the target. The
full heading must still be enclosed by every target alias. An optional
`editor_return_point` in `signal_context.targets` reports the location as
`before_text`, `between_runs` or `after_text`. The point supplies no evidence
about the last editor, current caret, link target or chapter identity.
A range, extra content, ambiguous ownership or any field or link consuming
the point blocks the observation. No bookmark is removed from the file.

Review `comparison.refresh_signals` alongside the ordinary bookmark comparison.
A rebuilt TOC can replace every automatic target name. For each match the
option requires the same valid, unique paragraph ID in both saved revisions,
an exact visible heading string, style, outline level, source and target
section, and consistent surviving bookmarks. [Paragraph IDs](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-docx/a0e7d2e2-2246-44c6-96e8-1cf009823615)
have local scope. These observations cannot establish common file identity.
Rows are never paired by ordinal. A conflict leaves the affected targets
unmatched, sets `correspondence_status` to `hold` and withholds the totals.
The outer `diagnostic_only` status describes the report. Check the nested
statuses before interpreting any counts.

An optional control requires the same exact original bookmarks, saved titles
and folios as BEFORE, matching control headings and compatible identifiers.
An untouched control may lack paragraph IDs. Invalid or conflicting IDs,
missing rows and contradictory aliases withhold the rename count. Review
`control_style_id_conflicts` when a saved style identifier changed under a
surviving bookmark. Matching display names cannot restore the control binding.
`same_length_renames` counts Unicode code points. Equal lengths cannot prove
equal layout. `page_break_counts` and each row's `preceding_body_page_breaks`
count direct explicit page breaks. Paragraph formatting and last-rendered
hints do not contribute. `signal_context.section_order_issues` lists the
one-based section numbers affected by a property ordering problem. Capture
a separate revision before entering header preview.

On a seven-page synthetic Word Web case, a title edit reached the directory
and four saved labels became 2, 3, 5 and 6. The two headings on each target
page shared visible footers 8 and 11 on physical pages 3 and 6. Even a
constant offset would leave conflicting labels within each page. Check the
heading and continuation header, actual footer, title link and numeral
center separately. Repeat after reopening. Bind any print and export to
their respective before and after downloads. A command, native page, click,
print result or live STYLEREF update cannot be inferred from these counts.

### Check saved chapter headers separately

Combine `--refresh-signals` and `--section-stories` for a bounded check of
`saved_chapter_headers` on each supplied revision. Inspect its own status and
findings. It traces the actual default header part for each of at least two
consecutive chapter sections, each starting at its single selected heading.
The active STYLEREF must select the first occurrence of the same heading style.
It compares literal saved text with chapter headings using exact equality.
The values `same_section`, `different_section` and `no_exact_heading` describe
that comparison. A matching section is identified by its one-based number.
Shared or inherited headers, first-page or even-page alternatives, ambiguous
headings and unsupported section boundaries withhold the chapter rows.
A chapter hold leaves the separate TOC observations available. No file is
rewritten and existing protection and release checks still apply.

For a resolved comparison, `cross_section_matches` lists sections whose
saved header text equals the exact title of another chapter. Inspect each
row for unrecognized text as well. `common_heading_section` gives the single
section whose title matches every observed header, or null if that cannot
be established. Inspect unchanged chapters as well as the edited one.
On an anonymous two-chapter control, replacing one ordinary body character
in the second, first and second chapters in turn changed both saved headers
to the title of the edited chapter each time. Neither headings nor page
breaks changed. After a separate title edit, reopening displayed the new
title over both chapters. The corresponding selected-page PDF had correct
headers on both chapters' opening and continuation pages. Preserve each
download and its hash. The ordering alone cannot identify the host's
internal selection rule.

For an online edit, inspect both the chapter start and a continuation page
before refreshing, after each command, after a real close and reopen, and in
any authorized output. A live header can retain old text while both saved
parts contain the same chapter. A later export can resolve both headers
correctly without changing either saved part. A range export covers only the
selected pages. For a two-digit label, record the whole-number center and
each digit center at a stable zoom and position. Right-edge probes help
diagnose hit areas and cannot replace failed center clicks.

## G. Optional PDF observations

Compare two saved DOCX revisions first. Save a PDF of the AFTER revision and,
where possible, download another DOCX immediately after producing that PDF.
Keep the original files private. Record the actual editor action separately.
Run once per PDF. Record print and export as separate operations even if both
show the same page numbers.

    python scripts/native_toc_cache_diagnostic.py BEFORE.docx AFTER.docx \
      --before-sha256 BEFORE-SHA --after-sha256 AFTER-SHA \
      --after-pdf AFTER.pdf --after-pdf-sha256 PDF-SHA \
      --pdf-origin print --post-pdf-docx POST-PRINT.docx --title-context

The PDF path and its SHA-256 must be supplied together. `--pdf-origin` is
an operator label (`print`, `export`, or the default `unspecified`). Omit
`--post-pdf-docx` if a separate download is unavailable. With the option,
the second file must be a distinct regular file whose bytes hash to AFTER.
A changed or missing requested copy holds the diagnostic. Even identical
downloads cannot establish the online revision or who produced the PDF.
Without the new options the earlier comparison and output are unchanged.

The optional `after.pdf_observations` result contains PDF points measured
from the upper left, 1-based physical pages and 1-based glyph indices.

- `pages` lists sizes and sections with matching dimensions. A PDF may have
  different paper from the source document. Size agreement alone cannot
  assign a section to a page. `directory_titles` counts literal title lines
  and indicates when another line shares a text block with a title.
- Each `rows` item is tied to a saved anchor. `candidate_count` counts
  single-line matches to its exact NFC title with a separated folio. A
  repeated saved title or multiple possible lines leave the row unresolved.
  Internal title spaces and Roman numeral case remain significant. Multiple
  lines, other text orientations and unsupported forms require review.
- `row.label` records extraction. `label_trace` summarizes the corresponding
  nonblank glyphs, without emitting unrelated text. A leader dot can overlap
  the folio. A failed ink check leaves the label comparisons null. Check
  `issues` for ink, document size, title, destination or value discrepancies.
- `annotations` gives the PDF rectangles, internal targets and the glyph
  centers they contain. A whole-folio center, an individual glyph center
  and the midpoint of a word containing leaders can differ. If extraction
  combines a folio with the leaders or title, a missed midpoint of that
  combined word is recorded under `geometry_notices` as
  `merged_word_midpoint_not_label_midpoint`; this is not evidence of a
  missed folio center. Retain the original `hits_word_center`,
  `label_is_one_word` and all glyph positions. `issues` still records an
  actual missed folio center, partial glyph coverage, a missed midpoint of
  a separately extracted folio word, non-GoTo overlap and destination
  discrepancies. The same notices are propagated to the optional target
  boundary report. This is only PDF geometry; the strict PDF gate and
  native/editor gates are unchanged. The tool never opens an action or
  emits an external link target.
- A body-heading candidate requires an unambiguous, matching source row and
  target, compatible page dimensions and a single matching body line. A
  footer candidate requires a single folio word and an independent ink
  check inside the declared bottom margin. The three comparisons among
  extracted label, saved cache and footer are separate. Null means unknown.
  There is no page-offset inference or fallback to a saved PAGE result.
- Unsupported, encrypted, repaired, cropped or rotated PDF inputs hold.
  A diagnostic run that finds anomalies can still return
  `diagnostic_only` with exit code 0. Inspect each issue. All native and
  release flags stay false. Keep the original strict PDF and host checks.

In one anonymous WPS web control the text extractor combined the directory
heading and the first row into one block. In a separate saved layout, the
first two printed folios were extracted together with dot leaders. The
number-only annotations covered their glyph centers while excluding the
midpoints of those words. The original strict audit held both layouts.
The underlying editor also gave different outcomes for neighboring points
on the same number. PDF evidence cannot verify a live editor click.

## H. Per-chapter STYLEREF control

Use this diagnostic only for an authorized anonymous DOCX before its first
automatic TOC insertion. It changes paragraph style identity. Keep school
templates, manuscripts, release inputs and the first saved failure untouched.
The caller must explicitly confirm the anonymous scope and supply the exact
source SHA-256 plus one new style name per terminal body section.

```bash
python scripts/chapter_styleref_candidate.py anonymous.docx new-probe.docx \
  --anonymous-control --source-sha256 "$SOURCE_SHA256" \
  --binding 3:ChapterThreeStyle --binding 4:ChapterFourStyle
```

Use fresh ASCII identifiers starting with a letter, up to 40 characters.
The remaining characters may be letters, digits and underscores. Require at
least two consecutive terminal sections beginning with a single, plain,
unnumbered Heading 1 paragraph each. Earlier front-matter headings keep
their original style. The first body section needs an explicit positive
decimal start. Later sections must continue without restarts. Each chapter
needs a private default header with an unlocked, switch-free Heading 1
STYLEREF and an exact, current title cache, plus a default PAGE footer.
Protection, revisions, shared headers, parity layouts, active automatic
field updates, ambiguous styles, unrelated fields and unsupported body
structures hold. The command never uploads a file or edits an input.

The candidate adds derived paragraph styles with outline level zero,
rebinds just those chapter paragraphs and changes the corresponding
STYLEREF operands. It reopens the output, checks field and page contracts,
and reverses the permitted XML edits in memory. The receipt hashes each
source title. Keep the full source and candidate hashes with the record.
Exit zero means the new diagnostic copy was written for native review.

For each editor observe four outcomes separately after a body-only change
in each direction. Record the live header before refreshing anything, the
saved DOCX caches, the editor after closing and reopening the same object,
and the corresponding print PDF. Compare a fresh TOC insertion and a later
entire-table rebuild with the original three headings, actual page footers
and both title and number click destinations. Recheck any school-specific
style selectors, numbering, hierarchy and field behavior on separately
authorized inputs. A correct saved cache or correct PDF cannot establish
immediate updates in an open editor. All native and release flags stay false.

## I. Independent page inventory for a print or export

Before reading a printed title, header, footer or link, record each
section's ordered width, height and explicit orientation. Inspect the
physical MediaBox, effective CropBox, rotation and unit on every sheet.
Use the style names and IDs from the **same saved revision** each time
you insert or rebuild a directory. Inserting a TOC can reassign a
chapter's old style ID to the TOC heading.

The bounded TOC and STYLEREF checks require a directly declared section
size with no conflicting orientation. They keep the order of custom
dimensions when orientation is omitted. The PDF checks compare the
inherited or direct MediaBox and effective CropBox with the renderer's
readings. They require a common zero origin, positive ordered extents,
unit scale, and no rotation. A renderer's default Letter rectangle
cannot supply a missing MediaBox. The two PDF readers must agree to
within 0.001 pt. The existing one-point section-size tolerance is
separate. Size compatibility alone cannot identify a section or confirm
the printed folio.

If the source specifies Letter, first try an unscaled Letter print in the
same application. If that option is unavailable, retain the mismatch
and use a separate anonymous A4 control where permitted. Keep each
print bracketed by its own saved and re-downloaded DOCX. Preserve the
original PDF bytes. Never resize a PDF or substitute an export for Print.

A host can print a Letter document on A4 paper. Keep the source-size
mismatch and the original native verdict. To review the actual PDF,
measure two horizontal lines in that particular rendering. The first
must separate the running header from the body and the second must
separate the body from the bottom text. Measure y downwards in PDF
points from the top edge. Use the following option only if both lines
are meaningful throughout the PDF.

    python scripts/native_toc_cache_diagnostic.py BEFORE.docx AFTER.docx \
      --before-sha256 "$BEFORE_SHA" --after-sha256 "$AFTER_SHA" \
      --after-pdf PRINT.pdf --after-pdf-sha256 "$PDF_SHA" \
      --pdf-origin print --post-pdf-docx POST-PRINT.docx \
      --pdf-body-y-pt "$MEASURED_TOP" "$MEASURED_BOTTOM"

This mode requires a saved nested automatic TOC, an explicit print or
export origin and a separate post-PDF download with the same bytes as
AFTER. The post-PDF file must be distinct from both supplied DOCX files,
including on disk. Matching bytes cannot establish who produced those
files, when the downloads happened, or what was clicked. Record that
evidence separately.

Read `after.pdf_observations.page_inventory.pages` in physical order.
`target_lines` matches the exact saved bookmark target text and
`entry_lines` matches the saved table title followed by a separator
and a printed label. The one-based `source_rows` arrays preserve
duplicate candidates. Every match is reported in its measured band,
including a repeated running header and any line crossing a boundary.
`lower_band.candidate` is populated only for one isolated and
observable number or Roman numeral. Inspect the actual PDF for every
ambiguity. The separately reported lower-band text is never bound to
a table row or substituted for a missing strict footer.

Entry geometry records PDF rectangles and the centers of non-space
title glyphs and folio glyphs. The one-based hit indices preserve
partial overlaps, simultaneous links and conflicts. Keep any ink issue
with the observation. Check real editor clicks separately, including
both the center of each token and the individual digits. A PDF action
cannot verify a browser click. The optional inventory leaves the
original comparison fields and all native acceptance checks unchanged.

## J. Compare ordinary numeral links and a native automatic directory

Use this read-only diagnostic when a title works in an editor but the
number beside it behaves differently. Work on anonymous controls. Keep the
first automatic TOC untouched. Use a separate comparison document with
the same headings, text and numbering, but ordinary links in its rows.
Do not replace a required TOC with ordinary links.

For each document obtain a saved DOCX, a PDF from the same output path
and a second independent DOCX download immediately after that PDF. Pin
the first DOCX and the PDF with SHA-256. Keep all six files separate.
Compare Print against Print or export against export. The two body
boundaries must be measured in points from the top of the page for both
PDFs. Run different paper paths separately. For example, after setting
the file and measurement variables for a pair of prints, run

```sh
python scripts/folio_link_control.py \
  --automatic "$TOC_DOCX" "$TOC_SHA" "$TOC_PRINT" "$TOC_PRINT_SHA" "$TOC_AGAIN" \
  --control "$LINK_DOCX" "$LINK_SHA" "$LINK_PRINT" "$LINK_PRINT_SHA" "$LINK_AGAIN" \
  --origin print --body-y-pt "$MEASURED_TOP" "$MEASURED_BOTTOM"
```

The first document must provide a fully attributed nested automatic TOC.
The control uses two separate links with a literal tab. Its title uses
an internal HYPERLINK field. Its number uses a second internal HYPERLINK,
a PAGEREF with a hyperlink switch, or an internal `w:hyperlink` anchor.
Both point to the same unique full-heading bookmark. A unique, empty
`_GoBack` pair immediately after a row is recorded as a return mark.
Unrelated links without a tab are counted separately. A stray title or
numeric cache cannot silently fall into that group. Mapped control text,
extra visible row content, external number links and ambiguous bookmarks
are outside this diagnostic.

Match by the exact title, saved folio, source section and target section.
Keep the order and numbering declarations identical. Bookmark names can
differ between the two documents. Inspect the following row fields.

- `same_extracted_geometry` compares the ordered page sizes, physical
  entry page and boxes of every non-space title and number glyph. The
  largest discrepancy for each group is in `max_box_delta_pt`.
- `same_measured_type` compares the PDF span font, size, flags, color
  and alpha. `different_properties` lists the differences. Dot leader
  fonts are separate. Matching span properties cannot establish exact
  rendering, decoration, visibility or editor placement. Keep every
  `ink_issue` and inspect the original PDF.
- `title_hits` and `folio_hits` list PDF actions at individual glyph
  centers. The corresponding `*_center_hits` refer to the whole label.
  Repeated destinations represent separate overlapping annotations.
  Empty arrays indicate no observed action at that point. The script
  neither opens a URI nor prints its address.
- `pages` preserves every matching heading line and lower-band candidate.
  These observations never assign a footer to a row. The control retains
  its own `strict_source_issue`, including an unresolved TOC scope when
  it only has a literal directory title. The original automatic TOC
  diagnostic continues to require a saved TOC for its inventory.

Exit zero means the observations are available. Exit two means the
pair was not interpretable. Neither result verifies an editor action,
print provenance, a refresh or release. In the actual editor, record the
viewport, zoom, font, title and number rectangles, starting caret and
visible heading after each action. Reset the start position before each
Ctrl-click. Distinguish a whole-number center, each digit center, an
explicit error, a stationary caret and an interrupted attempt. Keep
physical pages, printed footers, PDF actions and editor clicks separate.
Never translate PDF points to editor pixels.

## K. Section property order

Run the static audit on each saved input and on the generated copy. Keep
separate paths for both reports.

    python scripts/ooxml_compatibility.py INPUT.docx --out INPUT-audit.json
    python scripts/ooxml_compatibility.py OUTPUT.docx --out OUTPUT-audit.json

Review the zero-based section index, the actual and expected known child
order, and any duplicate or unresolved property. A nonzero result can have
other causes. Retain all findings. The command only inspects the package.
A successful static check carries no native or submission approval.

The [ECMA-376 Part 4 transitional schema](https://ecma-international.org/publications-and-standards/standards/ecma-376/)
defines the sequence in `wml.xsd` under `CT_SectPr`. Header and footer
references come first and keep their relative order. Numbering settings
belong after line numbering and before columns and the document grid.
Section-level notes precede page setup. Within footnote properties, the
number format comes before the starting number and restart rule.

The SectionPlan executor orders the existing direct children on output.
This step moves the original nodes. It keeps their attributes, section
breaks, page-number restarts, header and footer targets, and revision
subtrees intact. The compatibility builder checks any protected paragraph
after reordering and before writing. Ambiguous duplicates, conditional
section properties and moves across an unknown extension stop the write.
The order check covers known transitional section children only.

Keep the original DOCX for every controlled native trial. On an anonymous
copy, isolate an order change from changes to compatibility mode, page-number
format, restart values or cover visibility. Confirm all remaining ZIP members
and section attributes independently. Record initial insertion, save and
reopen, whole-table refresh, native print and actual title and number clicks
separately. A corrected sequence alone cannot explain a renderer's behavior.

### Compare a saved header preview with its exact baseline

Use this command only on two separately preserved downloads from an
observed preview operation. Obtain the hashes and affected section numbers
independently. The example covers sections 1 and 2. Supply each observed
section once, in ascending order.

    python scripts/preview_reference_order_candidate.py BEFORE.docx SAVED.docx ORDER-ONLY.docx \
      --baseline-sha256 "$BEFORE_SHA" --saved-sha256 "$SAVED_SHA" \
      --expected-section 1 --expected-section 2

A valid baseline, resolvable story bindings and an otherwise clean static
audit are required. Each extra reference must follow `docGrid` and point
to its own new text-free default header or footer. The baseline must have
no direct or inherited definition for that slot. First and even variants
must be disabled or absent. An explicit off value stays intact. The command
holds on protected or revised content, unbound relationships or styles,
unrelated edits and uncertain markup. It permits the narrow save metadata
changes seen in the control, including one new revision identifier and a
single core revision increment with a valid, nondecreasing UTC timestamp.

A header or footer can print a number or bullet even when its paragraphs
have no text runs. In a synthetic Writer print, a list marker was already
present in the saved copy and remained after reordering. A separate
control with the same visible text and ordinary paragraph style had no
marker. This observation describes the mechanical print only.

The command checks explicit and default paragraph and table styles, their
base styles, conditional properties, document defaults and associations
from numbering levels. It also checks applicable alternate style definitions.
It stops when numbering or style ownership is uncertain. A list elsewhere
in the document does not alone block this operation. Preserve both original
downloads and inspect the affected header or footer in the native editor.
Do not remove numbering, change a style or delete a blank story to make
the check pass.

Removing the added spans from the saved document must reconstruct the
original `word/document.xml` byte for byte. The candidate moves only those
spans to the end of the existing reference group. It retains the saved
settings, cached results, stories, relationships and other package members.
The receipt gives one-based sections, original and new byte offsets and a
digest per span. Exit code 2 leaves the candidate unwritten. A successful
write requires a new destination and returns `candidate_requires_native_review`.

Check the formerly empty slots visually. A text-free table can still affect
layout. Compare the editor, a matching Word print and fresh downloads on
both sides of the print, then repeat after reopening. On one six-page
control the saved references stayed in order through preview and reopen.
The editor still showed the old chapter title while print showed the new
one. In a separate cache-only control the prepared title appeared on the
chapter and continuation pages until the next title edit. Preserve the
failed live-update result and repeat all relevant school and native checks.
Keep TOC refresh, header cache changes and this ordering operation separate.

## L. Document settings and field requests

Read the input and output audit together with `word/settings.xml`. The
[ECMA-376 Part 4 transitional schema](https://ecma-international.org/publications-and-standards/standards/ecma-376/)
defines the child sequence of `CT_Settings`. Check these settings separately
from the section declarations in `word/document.xml`.

- `evenAndOddHeaders` comes before the drawing grid. An explicit request to
  enable separate odd and even pages must also change an existing disabled
  switch. Keep the input setting intact when the format rule is silent.
- `updateFields` comes before `hdrShapeDefaults`, `footnotePr`, `endnotePr`
  and `compat`. A request applies at the document level. Use the existing
  scoped refresh workflow when a global request is outside the approved
  operation. Dirty fields and a correctly placed switch prove no field
  recalculation, layout, click or page number.
- The converter writes document footnote settings before language and
  revision identifiers. The settings and each section have separate note
  declarations. Keep separator references and startup values intact.

The static audit reports the managed property and its conflicting sibling
using zero-based positions. Check duplicate, nested and invalid switch
findings before attempting a repair. A write that requires crossing a
foreign extension or a conditional definition stops. A compatibility
copy can move an existing setting with its original value. This step
creates no setting. Review `transformations.settings_properties_reordered`
and keep the original file and both audits. This scoped check does not
validate the complete settings part against an XSD.

When comparing output from different converter versions, retain each raw
hash. Test the intended property moves separately and compare the exact
remaining XML, saved references and source edition. Never assume that an
ordering fix explains an editor-specific numbering or refresh discrepancy.

## M. Verify first and even pages

First check whether the template authorizes changing a switch. Without a
rule, preserve the existing value, including an explicit `0`, `false` or
`off`. A missing element disables that option. An element without `w:val`,
or with `1`, `true` or `on`, enables it. Keep the stored first and even
parts available when they are inactive. Review duplicate, nested or malformed
switches, protection and shared inactive targets before editing content.

To verify an actual print, identify the beginning of **each section** from
the same revision. Record the physical PDF page, section index, page within
that section, printed footer, expected header slot, visible header and
the source of the observation. Leave the page within its section unresolved
if the boundary is ambiguous, including a section change within a page.

Use the [ISO section-page rule](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.evenandoddheaders)
to count from one in every section. Record a second expectation using
[Microsoft's Word implementation note, 2.1.294(a)](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/e9535962-4cf3-4279-9367-637241e4b195).
Word uses the parent section's explicit `pgNumType/@w:start` to determine
the first page's parity. For both comparisons, a
[separate first page](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.titlepage)
takes precedence. It still counts. Preserve disabled switches. The table
shows ISO expectations for a three-page section.

| Section page | Example footer | Odd/even on | Both options on | Both options off |
| --- | --- | --- | --- | --- |
| 1 | 10 | default | first | default |
| 2 | 11 | even | even | default |
| 3 | 12 | default | default | default |

With a start of 10, the Word expectation with odd/even enabled is even,
default, even. With both options enabled it is first, default, even.
Compare the editor and its Print PDF on the same physical pages. In an
anonymous single-section Word for the web comparison, only the explicit
start changed. First-page override was off and odd/even was on.

| Start | Footer labels in both views | ISO | Word expectation | Editor | Print |
| --- | --- | --- | --- | --- | --- |
| 25 | 25, 26, 27 | default, even, default | default, even, default | default, even, default | default, even, default |
| 26 | 26, 27, 28 | default, even, default | even, default, even | default, default, even | even, default, even |

The discrepancy on the first sheet remains open. Check each target editor,
version and output route separately. An enabled slot can be inherited
or empty. Never fill in a missing observation from a cached field. Keep
the editor, revision hashes, print source and explicit recalculation history
with the observation. A successful structure check leaves native acceptance
open.

For a one-variable comparison, keep the settings bytes fixed while changing
section order. In a separate pair, keep the main document bytes fixed while
changing settings order. Report any archive member that also changed and
avoid assigning a cause when the comparison changes both parts.

## N. Local bookmark targets in an automatic directory

When the editor opens the wrong page, record the actual title and number
clicks first. In the paired diagnostic, `title_target_quoted` describes the
title HYPERLINK operand. The separate `quoted` key describes the number
instruction. In an automatic row the outer HYPERLINK encloses the nested
PAGEREF, so the two keys can differ.

For a controlled comparison on an authorized copy, run the explicit candidate
command. Choose a new destination and pin the exact source bytes.

```sh
python3 -B scripts/toc_local_link_candidate.py source.docx quoted.docx \
  --source-sha256 "$SOURCE_SHA256"
```

The supported shape is one intact TOC with a local HYPERLINK around each
title, tab and matching PAGEREF. Each bookmark must cover the full heading
in a single body paragraph. The command adds double quotes around plain
unquoted ASCII bookmark names in the outer instruction only. For example,
`HYPERLINK \l _Toc100` becomes `HYPERLINK \l "_Toc100"`. It keeps every
PAGEREF, result, style, section and bookmark. It verifies the exact XML
delta and all parts before creating a separate file. A fully quoted input
returns `unchanged` without writing. A conflict, split instruction, locked
owner, hidden or unresolved style, protection marker, revision markup or
ambiguous target holds the entire operation.

This experiment has no automatic conversion hook. It cannot correct printed
page numbers. Retain the original verdict and obtain fresh evidence on the
new bytes in each editor. Try the same glyph positions and record missed
clicks as well as destinations. Check again after a whole-table rebuild,
which may regenerate every instruction. Never treat any PDF action or a
successful command exit as proof of live editor navigation.

## O. Printed headers by page within each section

With the same saved document downloaded before and after a native Print,
supply independently observed physical section starts and upper and lower
body limits in PDF points from the top edge. The example describes four
next-page sections on five sheets. Measure these values for each input.

```sh
python3 -B scripts/section_story_diagnostic.py before.docx print.pdf \
  --source-sha256 "$DOCX_SHA256" --pdf-sha256 "$PRINT_SHA256" \
  --post-pdf-docx after.docx --origin print \
  --section-first-pages 1 2 4 5 --body-y-pt 60 730
```

The ISO fields `expected_variant` and `expected_cache_relation` use a
fresh count from one within each section. The separate `ms_word_start`,
`ms_word_start_expected_variant` and `ms_word_start_cache_relation` fields
use the explicit starting value when present. The diagnostic supports
one to ten ASCII decimal digits below 2³¹. With no explicit start, any
comparison that requires its parity remains unresolved. Do not infer it
from a previous section, a physical page or a printed footer.

The report keeps matching saved text digests, the observed lower-band
token, and equality with the first body line independent. A
first-page override takes priority. Turning odd/even headers off keeps
the even slot dormant. A cache shared by two variants cannot identify which
one was rendered. Printed lines are trimmed and NFC-normalized before
comparison with the exact stored text digest. Complex or obscured lines may
remain unresolved. A changed heading in the printed header can coexist with
an old cache and an unchanged editor view.

Only independently supplied page maps for next-page sections are supported.
The input hashes and equal downloads bind the supplied files. They cannot
authenticate an application, establish the section map, or prove an editor
refresh. Keep the observed map, editor view, action history and private
source files with the report. Every formal verification flag stays false.

### Compare both header results with the source chapter

For a plain, section-local STYLEREF layout add the one-based
`--chapter-start-section` to the same Print diagnostic. A separate
six-page example has chapters beginning on physical pages three and five.

```sh
python3 -B scripts/section_story_diagnostic.py before.docx print.pdf \
  --source-sha256 "$DOCX_SHA256" --pdf-sha256 "$PRINT_SHA256" \
  --post-pdf-docx after.docx --origin print \
  --section-first-pages 1 2 3 5 --body-y-pt 56 698 --chapter-start-section 3
```

The optional check requires at least two consecutive terminal chapters.
Each must begin with one plain, unique source heading and own a distinct
default header containing only the matching STYLEREF. Inherited headers,
first or even chapter variants, ambiguous styles, unbound operands and
unsupported title markup hold. Protected downloads remain read-only.

`chapter_cache.sections` checks the exact stored result against the
body heading. `chapter_cache.pages` compares each printed upper band
with that heading after trimming and NFC normalization. Both comparisons
use digests. A match to another section identifies a misplaced title.
A stale cache, a different printed title or an unresolved printed line
returns `hold` and exit code 2. This also catches identical error text
in both results. A complete match returns `diagnostic_only`. The supplied
page map, editor refresh and live chapter linkage remain unverified.
Keep native Export files in their separate inventory.

## P. Check the position of a directory target

For each saved bookmark, inspect the paragraph immediately before the
heading. Add `--target-boundaries` to the paired comparison to record the
preceding section end, a standalone page break, or another body item. The
report counts intervening plain empty paragraphs separately. A styled
paragraph, a control and an inline break have distinct layout effects.
The XML alone cannot locate the heading on a printed page.

```sh
python3 -B scripts/native_toc_cache_diagnostic.py earlier.docx saved.docx \
  --before-sha256 "$EARLIER_SHA256" --after-sha256 "$SAVED_SHA256" \
  --target-boundaries --section-stories --after-pdf print.pdf \
  --after-pdf-sha256 "$PRINT_SHA256" --pdf-origin print \
  --post-pdf-docx second-download.docx
```

With a PDF, supply its origin and an independent download with exactly the
same bytes as the saved document. Use `export` for a separate export path.
Check the declared body geometry, a unique printed title and visible footer.
When a title, row, source binding or label is unresolved, leave the page
unassigned. A missing footer stays unknown even if the page is known.
Review `same_page_other_anchors` alongside the comparisons with the actual
footer, physical page and preceding physical page. A PDF link landing
outside the title rectangle remains a finding. Test editor clicks separately.

In one five-page Word for the web experiment, three headings immediately
after section breaks appeared on sheets 2, 4 and 5. The automatic directory
showed 1, 3 and 4 with both continuous and restarted numbering. A second
heading on sheet 4 showed 4 while the first showed 3. A plain empty paragraph
with exact one-twip spacing before each first heading produced 2, 4 and 5
but shifted the title and following line down by 8.25 points. The restarted
print labels remained VII, 25 and 26. A verified result-only copy retained
those labels through saving and reopening. Rebuilding the directory again
produced 1, 3 and 4. These observations describe the controlled files.
Never derive a page offset, insert spacer paragraphs, change a restart
or edit school styles on this evidence. Keep the failed refresh on hold.

## Q. Standalone local bookmark target inventory after a native refresh

Do not assume that a native whole-table update preserves every automatically
named bookmark or the ordinary fields that reference it. The independent
read-only report below does not require a supported nested TOC row shape.
Use two exact saved downloads; no write or bookmark repair is performed.

```sh
python3 -B scripts/native_toc_cache_diagnostic.py earlier.docx saved.docx \
  --before-sha256 "$EARLIER_SHA256" --after-sha256 "$SAVED_SHA256" \
  --standalone-targets-only
```

`references` covers direct complex or simple local HYPERLINK and PAGEREF
fields outside the TOC. It reports the actual saved cache, local anchor,
explicit hyperlink switch, source field location, exact direct-body target
paragraph digest and section when bound. It does not resolve an arbitrary
external hyperlink; unsupported codes or scopes disclose the cache digest
and length only. Names with a case-only alias or unsupported spelling,
other-story anchors, nested target paragraphs and missing anchors remain
separate statuses. Duplicate or unpaired bookmarks and malformed fields
hold the inventory. This is a narrow field-target inventory, not a complete
cross-reference or markup-hyperlink audit.

`formerly_bound_now_missing` compares counts for the same explicit anchor
name, not the order of field instances. A native refresh may create new TOC
bookmarks while leaving an ordinary field that refers to the old bookmark;
this is a saved structural finding, not a measured failed click. Even a
separately scoped, manually named anchor is not guaranteed to survive a
native whole-table refresh; check all bound independent references after
the actual operation, including a reference to a manually named anchor.
Never repair a missing target by guessing which newly generated bookmark
denotes the old title, deleting
protection, changing field types or overwriting a manuscript. Recheck the
actual native editor separately. All native, interactive, refresh, printed
folio and release verification flags remain false; the ordinary diagnostic
and existing strict gate are unchanged.


### Exact empty terminating control and complete rendered lines

A native whole-table refresh can retain an otherwise empty styled paragraph
containing only the outer TOC end marker. The strict source binder accepts
that original exact end-control shape. It also accepts the one observed
additional inert property: exactly one right-aligned dot-leader tab with
position equal to the section's declared raw page width minus left and
right margins. This applies only to the unique outer end control, with no
visible text, extra run, other paragraph property, ambiguous geometry,
nonzero gutter, multiple columns or mirrored/folded page settings. A
nonempty TOC-styled paragraph outside the field still holds.

An exact heading can share an extracted native PDF text block with a
following body line. The strict scope/target matcher retains its existing
exact block matches and additionally accepts only a complete, distinct,
horizontal shared-block line with the exact trimmed NFC source text.
It never matches a substring, drops repeated lines or bypasses body
position, source scope, page geometry, visible ink or destination checks.
A duplicate in another shared block is still a duplicate. A link that goes
to a point outside the exact heading rectangle still holds the native
mechanical gate even if it reaches the right physical page.

The `cache_only` candidate reverses only the explicitly bound result-text
nodes in its independent in-memory audit, then requires canonical equality
to the original. The raw XML writer still changes only those exact literal
byte slices and verifies the full canonical edited document and every
other package member. This preserves local namespace-prefix spelling and
detects non-cache mutations even inside an edited row. The structural split
mode keeps its original whole-row inverse check. A successful candidate
remains non-native, requires a fresh paired native review and can be
overwritten by a later whole-table refresh.

## R. Standalone PAGEREF saved cache versus PDF extraction

When a standalone page-reference result in a saved DOCX disagrees with
the corresponding export, do not treat it as a missing bookmark, a stale
literal REF title, or a failed automatic TOC rebuild. Record the independent
native export before/after saved hashes and exported PDF hash first.

```sh
python3 -B scripts/native_body_pageref_diagnostic.py saved.docx native.pdf \
  --docx-sha256 "$SAVED_SHA256" --pdf-sha256 "$PDF_SHA256" \
  --export-before-sha256 "$BEFORE_EXPORT_SHA256" \
  --export-after-sha256 "$AFTER_EXPORT_SHA256"
```

This new read-only investigation accepts the narrow standalone complex
main-body PAGEREF with explicit local hyperlink switch, a unique fully
bound literal heading range, a unique complete one-line source context and
uniquely rendered title. Source and target need compatible section geometry;
the matching searches the whole sheet, so a duplicate outside the expected
body margin also holds. Normalization ignores only Unicode canonical
equivalence and whitespace for text matching, preserving exact original
DOCX and PDF hashes. Split PDF spans/words may be grouped by the existing
line-band diagnostic. Ambiguous, malformed, hidden or unsafe source
representations are not repaired.

The report's `cache_comparison` describes extracted text only.
`visibility_comparison` separately reports mechanical ink observations;
`link_status=same_target_page` requires every result character center to
be covered by a local GoTo to the uniquely bound heading's physical page,
but does not prove a click or that the destination point falls inside the
heading rectangle. The exact destination points and
`all_gotos_inside_heading_rect` are separate. The strict existing footer
contract must succeed before a visible printed folio is asserted. In
particular, when a template declares a footer distance overlapping its
body margin, preserve that diagnostic HOLD; do not manufacture a footer
from the viewer's page index or a nearby number. A declared inactive
document-protection marker is reported as such, not treated as permission
to remove protection or rewrite a cache.

The export hashes are caller-provided claims checked against exactly
supplied bytes, not proof of export provenance. The report never
authenticates a native observer, changes either file, authorizes a cache
candidate, or grants native-live, interactive, school-specific or
submission acceptance. A true stale cache still requires a separate
actual editor field-update/save/reopen investigation. A fresh native export
must bind to the exact revision subsequently tested; the earlier PDF cannot
prove a changed DOCX. Keep the existing strict TOC, standalone bookmark,
post-REF, package protection and dual-native release gates unchanged.


### Native editor update and digit hit-area isolation

Use a separately saved, byte-bound anonymous control; never run this test on
an unrelated open manuscript. If a completed export dialog obstructs the
editor, close that exact dialog normally. Switch only the authorized test
document into its own workspace/window when the host supports it. This
helps distinguish a window-control problem from a field implementation
problem. Do not close the application or other unsaved documents.

For a stale standalone PAGEREF on an editor that supports these commands:

1. Locate the unique source line and place the caret inside the actual
   result, rather than selecting the adjacent title or entire paragraph.
   If the native update shortcut appears to do nothing, use the editor's
   **toggle field code** command on that selected field (on the verified
   macOS WPS route, Shift+F9). Check the displayed PAGEREF instruction and
   exact bookmark operand; stop if the field or target is not the one
   intended. Do not type over the code or result.
2. With the confirmed field selected and code displayed, invoke the actual
   native **update field** command (F9 on that tested desktop route).
   Read the resulting number and the editor's modification state. This
   is a tested recovery sequence, not a claim that all versions of Word,
   WPS or web editors expose identical shortcuts.
3. Save only the isolated control, close and reopen the exact path, read
   the field result and actual local target/printed footer with the native
   editor. Record before/after/reopened byte hashes, local field instruction,
   target bookmark name and matched destination. Do not manufacture a
   replacement cached numeral when a native update is available.
4. Compare the whole stored document again, not merely the tested field.
   A native save may rewrite dynamic STYLEREF header caches according to
   the editor's current chapter and move/renumber navigation bookmarks.
   Retain the full cache inventory, named target identity and active
   protection metadata. Verify chapter headers individually after reopen
   and in the authorized new-revision output. A successful single-field
   native update is not an automatic full native acceptance or a reason
   to reuse the earlier PDF for different bytes.

For a multi-character TOC page label, compare the title, each individual
glyph's **center**, and separately labeled interior/edge probes in the
same verified zoomed editor view. Restore the same physical origin/caret
between attempts and record actual visible heading and printed footer.
A correct jump from the left interior of the rightmost digit while its
center selects the field rather than navigating is evidence of a partial
editor hit area, not a completely missing hyperlink. Right-click may
show an update-field/toggle-code menu even while a neighboring point
follows the link. Preserve these observations; do not declare the whole
digit clickable, add hidden characters, touch school geometry or rebuild
the TOC solely to make an ambiguous center hit go away. Isolate the native
field/link representation in a separate synthetic experiment before
proposing a structural candidate. Existing PDF annotation coverage
and actual PDF reader tests remain distinct from editor hit testing.
