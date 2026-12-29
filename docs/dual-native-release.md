# WPS and Word native release

Formal release requires a native pass in both WPS Writer and Microsoft Word for
the same final DOCX. The submission audit and post-render coordinator each
reopen the evidence. They report `dual_native_release.status=hold` when either
app has missing, failed, unresolved, or stale evidence. Structure audits, review
drafts, scoped WPS receipts, and separated delivery keep their own results.

This gate measures formal render compatibility, not the serialized font
assignment in the DOCX. A mismatch between the requested font and a PDF's
embedded font remains a render finding; preserve the same-hash DOCX property
result separately. An alternate font name in the DOCX font table is not a run
assignment, and the choice shown in either editor's font menu is not an
independent measurement of the actual PDF embedding. Do not weaken the
dual-native gate or require a PDF for a separate DOCX-only diagnosis.

## Online editor work

Word for the web and WPS Docs are allowed for authorized DOCX editing and
scoped checks (e.g. font selection, pagination, and TOC navigation). Record
observations separately for each editor and identify the source version.
Continue scoped checks in either accessible editor when the other is
unavailable. Do not label a browser review as a desktop observation, invent
an app build, or treat a browser print/download, URL, or screenshot alone as a
signed native export. The formal gate below still requires two supported,
independently evidenced exports of the same final DOCX. If the available
online route cannot supply the required evidence, report formal release as
held and retain the scoped findings.

## Review route

For a private, authorized web review, use the original document. In Word for
the web open Navigation → Headings (导航 → 标题). In WPS Docs choose View →
Outline (视图 → 大纲). Check the destination body heading and adjacent text
in the actual editor. Do not trigger an automatic TOC rebuild for navigation.
Only if a title-only TOC is explicitly needed, use a distinct private review
copy and retain the original untouched. Keep that copy and its receipts out
of formal delivery. Never flatten STYLEREF or alter math for this route.

```sh
python scripts/dual_native_release.py review-route final.docx --out web-plan.json
```

The command reads local files and writes a new private JSON plan. Source
outline candidates are hints for visible heading checks. No upload, edit,
refresh, export or signing occurs. Keep successful single-section controls
and earlier web failures separate, including live display, reopen, ranged
output and full-document results. An outline success proves only that
navigation action. Record school and degree rules independently of the
chosen review tool.

## Freeze and render

Choose the Word route before opening the document. Step 1 below describes
the original macOS route. For Windows Word follow the
[frozen VM export procedure](layout-review.md#windows-word) in its place.
First finalize and save the source in the authorized editor, close it and
issue the Word capture request. The VM exporter opens a verified copy
read-only, records the guest build and returns the PDF and a signed report.
The witness must independently establish the opening, export and visual
checks. A hidden COM run alone cannot supply those observations. Steps 2
onward, independent observation signatures and all release checks still apply.

1. Have the Word witness observe the existing Word export stage finalize and
   save the DOCX, then export the Word PDF. Retain a screenshot of the native
   export, the PDF and the signed Word report. Pin the saved DOCX with
   `prepare-capture --editor word` before reopening it in Word. The witness
   confirms the saved file in Word and records an opening screenshot.
2. Pin the same final DOCX with `prepare-capture --editor wps` before the WPS
   witness opens it. The witness records an opening screenshot, observes WPS
   Writer export its independent PDF, records a native export screenshot,
   and closes the DOCX without saving. Record the actual app build and
   operating system, and recheck the DOCX hash. Use a new review run for both
   apps if any update or save changes the final SHA-256.
3. Prepare a separate source-bound physical page map for each PDF. Review
   both full PDFs, including all fonts required by the school and the pages
   with formulas, tables, figures/captions, page breaks and folios, contents,
   and cover. An explainable layout difference is acceptable when the
   affected school requirements and readability still pass in each app.

Use local paths in the same authorized review workspace. The example uses
`python` from the existing skill environment.

```sh
python scripts/dual_native_release.py prepare-capture final.docx \
  --editor wps --out wps-capture.json

python scripts/dual_native_release.py describe-wps-export final.docx wps.pdf \
  --version 12.1.29182 --system Darwin --out wps-render.json

python scripts/visual_page_review.py final.docx wps.pdf \
  --render-report wps-render.json --format-spec format-spec.json \
  --source-clauses requirement-clauses.json --page-map wps-page-map.json \
  --work-dir wps-visual

python scripts/visual_page_review_human.py \
  --report wps-visual/visual-review-manifest.json --reviewer 'Actual reviewer'
```

Repeat preparation and the loopback visual review with the signed Word report,
Word PDF, independent Word page map, and a fresh Word review directory. The WPS
descriptor supplies file bindings for visual review. Native origin and
release eligibility are checked separately by the signed observation gate.

## Desktop witness worksheet

For each frozen pair, after generating its capture request and render report,
prepare a separate worksheet. Substitute Word's own files on its run.

```sh
python scripts/dual_native_release.py review-route final.docx \
  --pdf wps.pdf --capture-request wps-capture.json \
  --render-report wps-render.json --format-spec format-spec.json \
  --out wps-worksheet.json
```

Check the one-based physical page, actual printed TOC text, visible footer
and internal PDF GoTo target independently. Inspect the landing point against
the exact heading box even when the page is correct. The optional viewer
label comes from PDF page labels. It can be absent or disagree with the
printed number. Changing it repairs neither print nor navigation. Check
Roman front matter, each declared numbering restart, headings near sheet
boundaries, multi-character folios, continuation pages and chapter changes.
Page facts contain unconfirmed bottom-of-sheet text candidates. The TOC
check uses the independently located target title and bounded footer region.
It retains separate folio and link findings. A suppressed-number TOC (`\n`)
or a locked TOC, PAGEREF or target PAGE field holds even with matching
saved results. Preserve the failing version without unlocking it.

A binding or mechanical failure exits 2. A mechanically blocked worksheet
retains the measured findings without an observation template. Exit 0 for
planning means the plan was written. Its formal status remains HOLD, even
when the mechanical checks agree. Keep the plan private with its bound pair.

In each applicable editor's observation add `editor_interaction` using the
blank `editor_interaction_template`. Record only what the witness observed.
The signed receipt must bind that editor's capture ID. Existing receipts
missing these observations cannot establish this release. Retain the originals.

* Set `scope` to `desktop_full_document` only for a full desktop export.
  Record the actual `saved_docx_sha256`, `reopened_docx_sha256` and
  `pdf_sha256`. The saved hash is the existing frozen final file.
  Open it, inspect, close and reopen the same file through the editor. Set
  `closed_and_reopened` to true only after checking the reopened bytes.
  Close WPS without re-saving. If any source bytes change, discard the
  pairing and restart for both editors.
* Record `active` under each applicable `fields_after_reopen` entry only
  after checking the preserved TOC, target PAGE and STYLEREF fields.
  In `headers`, use the actual `opened` and `reopened` chapter-header text
  for every indicated physical page. Check both sides of a chapter change.
  This establishes no live update during a title edit.
* For each reopened `toc` anchor record the physical source page, displayed
  title and folio verbatim. Test `title` and `folio_center` independently.
  For several characters also check every `folio_char_1`, `folio_char_2`,
  and so on. Return to the same row for each direct first attempt.
  Record the actual `gesture` (`click`, `ctrl_click` or `cmd_click`),
  destination title, physical page and visible footer for each zone.
  Retain pre-click and destination screenshots in the private case record.
  Keep misses, retries and conflicting evidence. An outline jump, a hit on
  the edge, an open link card or a PDF click cannot fill a missing result.
  Never transcribe predicted values as observations. Keep missing checks
  blank and the observation pending until resolved.

## Record observations and release

Create one local observation JSON per editor with these fields.

| Field | Required observation |
|---|---|
| `observer`, `editor_version`, `platform` | Actual observer label, app version, and an object with `system` (`Darwin` or `Windows`) and numeric `version`. For Windows Word include the observed Parallels UUID in `platform.vm_id` in lowercase with hyphens and no braces. |
| `source`, `observed_at` | `trusted_observer_native_open_export_and_review` and when the witness completed the native and visual checks, recorded with a timezone. |
| `docx_sha256_before_open`, `docx_sha256_after_export` | Hashes the witness measured from the pinned final DOCX before native inspection and after the native checks. |
| `status`, `accepted_differences` | `passed` only after direct observation and checks. List any observed, permissible differences with their source requirements and rationale. Use an empty list if there are none. |
| `fonts` | An array of checks with `page`, literal PDF span `text` or a substring, actual PDF `font`, actual `size_pt`, `status: "passed"`, requirement ID (`requirement_id`), font slot (`font_slot`, either `cjk` or `latin`), and a brief `requirement` explanation. Include at least one check per text-bearing page and record the relevant labels or runs for every school-specific type requirement. The gate checks embedded font resources, explicit source font and size targets, and the rendered font/size pairs by page. |
| `font_absences` | For an unused source font slot, give the `requirement_id`, `font_slot`, `page`, complete role text in `text`, its 1-based DOCX body `source_paragraph` (including table-cell paragraphs in document order), the complete ordered `rendered_lines`, and an `observation` explaining why the glyphs are absent. For instance, a title written entirely in Chinese can have an unused Latin slot. |
| `layout` | One object per key `formula`, `table`, `figure_caption`, `pagination`, `toc`, and `cover`. Give `status: "passed"`, sorted physical `pages`, and a concrete `observation` with the relevant school rule and visible layout. For a genuinely absent item use `status: "not_applicable"`, empty `pages`, and the reason. Include all folio/page-break, mapped cover, and mapped TOC pages in their respective checks. |

The release owner pins a known witness's Ed25519 public key for each app in
`~/.config/thesis-latex2docx/native-release-word.allowed-signers` and
`~/.config/thesis-latex2docx/native-release-wps.allowed-signers`. Each file
contains a single line with its principal (`thesis-native-word` or
`thesis-native-wps`), `ssh-ed25519`, and the key data. It must be owned by the
release operator and protected from group/world writes. Keep the two distinct
private keys with their authorized witnesses and outside the release workspace.
The skill creates unsigned observations and checks signatures with system
OpenSSH on macOS or Linux. It never enrolls keys or signs observations.

The independent witness verifies the app build, OS, visible native document
identity, native export action and the capture request before signing the
precise receipt bytes. For Word this includes the trusted exporter output.
For WPS it includes the PDF generated during the witnessed session. The
opening and export images must show the actual native actions and belong to
that capture. The two reviewers can accept a documented source-compliant
difference through the existing visual disposition path.

```sh
python scripts/dual_native_release.py draft-observation final.docx wps.pdf --editor wps \
  --render-report wps-render.json --visual-review wps-visual/visual-review-human-manifest.json \
  --format-spec format-spec.json --source-clauses requirement-clauses.json \
  --capture-request wps-capture.json --native-open-snapshot wps-open.png \
  --native-export-snapshot wps-export.png \
  --observation wps-observations.json --out wps-native-receipt.json

/usr/bin/ssh-keygen -Y sign -f /secure/path/to/wps-witness-key \
  -n thesis-native-release-v1 wps-native-receipt.json
```

Create and sign the corresponding Word receipt with `--editor word`, its
signed render report, its independent PDF and its own visual report and
observations. Keep each detached `.json.sig` beside its JSON file.
Resume the existing `post_render_acceptance.py` command with the same final
DOCX and Word PDF, `--reuse-existing-word-render`, `--visual-review-report`
pointing to the Word visual report, and
`--word-native-receipt word-native-receipt.json --wps-native-receipt wps-native-receipt.json`.
These two receipt options also work on `submission_audit.py` with the existing
Word render, visual, format-spec, and source-clause inputs.

When the source sets a formula-number font, include the complete rendered
label as `formula_number` on each glyph or span observation. Mixed labels may
use different required fonts for the fullwidth brackets and the ASCII number.
The verifier checks the actual glyphs and sizes for every label in each PDF.
Ambiguous or unobservable instances hold release.

Both release entries check the exact DOCX, two independent native PDFs and
review runs, receipt signatures, rendered font observations, and key-page
findings. Each v2 review re-rasterizes its own PDF and checks full-page images,
crops, and review events against their bytes. A scoped WPS pass, a prior Word
pass, a LibreOffice preview, a renamed PDF, or an unobserved model result
leaves the formal gate on HOLD. Preserve historical reports with their
original claims and current diagnostic work with its original bindings.

### Mechanical TOC folio gate (candidate)

A passing visual checklist does not prove that an index number equals the
visible folio at the linked destination. For each editor's exact bound PDF,
the mechanical checker re-reads the frozen DOCX's complex TOC result rows
and their internal bookmark paragraphs, then locates a unique printed row
and its actual PDF GoTo rectangles, target heading and visible PAGE-footer
token. The printed label, DOCX cache and destination folio must be equal.
Independently reset labels (including Roman) are compared as visible tokens,
not physical-page offsets. Missing/ambiguous targets, links, title matches,
unsupported source/field/footer layouts, or a contents claim without a
serialized TOC are a HOLD; there is no proximity or offset fallback.

This bounded checker supports single-baseline linked rows, actual DOCX section
boundaries and geometry, and plain PAGE footers. A section without a PAGE
footer is not a blocker when no directory destination belongs to it (for
example an unnumbered cover). At a destination, every source section footer
variant that might be active must reference a real, unique and equivalent
PAGE instruction: missing, hidden, conflicting or unsupported first/even/
default variants HOLD because active variant selection is not inferred from
physical parity. Different left/center/right placements are acceptable only
inside the independently bounded footer region; variant-specific formatting
is still reviewed separately. Continuous-section or same-PDF-page
cross-section mapping, reverse section ordering, unsupported page geometry,
or footer distance at/over the bottom margin HOLD. No physical-page number or
constant offset is substituted for the section-specific visible folio. It does not establish native
refresh/click behavior or certify independently rendered dynamic STYLEREF
page headers. Keep the existing independent signature and full-page review
requirements; the mechanical result itself never marks native/submission
acceptance. Unsupported layouts require additional verified mechanisms.

The regression fixtures explicitly cover distinct headings on one physical
page and identical printed folios on different physical pages after a
numbering reset. Arabic and canonical upper/lower Roman tokens are supported;
Chinese-number or decorated/multiple footer labels, other numbering systems
and ambiguous source/physical mappings are not certified and remain HOLD.

An extra unattributed GoTo on a mapped contents page remains HOLD in this
bounded implementation (including other internal links outside the TOC).
It does not silently accept unmapped PDF navigation. Separate evidence for
those links and fuller multi-line/layout attribution would be needed.

Explicit non-rendering, transparent, subsequently overpainted or objectively
non-contrasting text in each bound PDF word region is rejected. The bounded
check compares actual PDF text-render color, paint order and 3× raster pixels:
a consistent contrasting background plus observed foreground ink is required.
Light text on a dark uniform background is supported; uncertain complexity
and non-uniform backgrounds hold rather than inferring visibility. This is
not full pixel-level typography/clipping certification; independent signed
visual review remains mandatory.

The parser rejects hidden/unsupported TOC scopes: simple fields, other Word
stories, textboxes, empty recognized TOC galleries and TOC-styled rows outside
the complete bound field. A layout review claiming applicable contents
cannot be satisfied by the mere absence of a serialized TOC.


The TOC style classifier is shared with the native layout and TOC cache
protection. TOC/Contents/目录/目錄 style IDs, declared names and provable
inheritance identify entry rows; explicit title/heading labels remain title
styles. A styled entry outside a complete bound field must hold, even
without a clickable PDF link. A known TOC title is never counted as an entry.

PAGE format switches retain semantic case, per Microsoft Support
[Format field results](https://support.microsoft.com/en-au/word/format-field-results):
lowercase roman and uppercase ROMAN produce different numeral case.
Without an explicit recognized switch, use the bound section's number format.
Unknown mixed-case Roman switches and unsupported formats hold.


A directory paragraph is only bound if **every nonempty displayed text node**
belongs to one complete TOC result interval. Source field-end markers alone
may share the final entry paragraph; additional display text crossing the
result boundary holds even in a non-TOC-styled paragraph.

R2d replaces page-presence and leader-style heuristics with a bounded
complete contents-region protocol. Each complete source TOC field must have
an adjacent unique source directory title (recognized title or explicit
directory-heading style) and first subsequent nonempty source structural
heading or next directory title as terminating anchor. The anchors must
uniquely match observable body text in the source-bound PDF, in source
order with compatible section/page size and body margins. The directory
region is the physical interval from below the title to above the terminating
anchor, with the next-section anchor required to begin its physical body
page. Arbitrary prior/following sections, unresolved titles or terminating
anchors, hidden or duplicate physical anchors, intervening unsupported
source content and overlapping ranges HOLD.

Every bound row and actual GoTo must be consumed inside its own directory
range. Every additional body text band or clickable link inside the range
that cannot be attributed to a bound row is HOLD, including leaderless
stale entries or a residual continued-contents page with no links. This is
an unknown-content finding, not a guess that all residual text is a TOC row.
Body text and links following a proved terminator on the very same physical
page are outside the range. Independently bound figure/table directories
retain their own title/termination anchors; a static unbound directory title
does not act as a valid exemption. No terminal-page guess from the last
observed link and no whole-book trailing-number scan. Unsupported complex
directory title/page arrangements remain HOLD.

Glyph paint-order evidence is checked for every contributing text trace
fragment and its relevant character boxes. The last fragment cannot conceal
overpainting of earlier fragments. Adjacent text-run advance boxes may touch
slightly; substantial or ambiguous overlap holds. Each fragment has its own
raster ink/contrast check. Normal split-run text and dark-background light
glyphs are supported; this bounded checker is not complete visual fidelity.

### Independent page-map cross-check and dynamic headers (isolated candidate)

Each editor's verified independent visual map must identify all measured source TOC row pages and each directory title's actual physical page as contents, and every declared contents page must lie within a proven source/visible-PDF directory region or begin with its bound title. An end-anchor-only body page need not be declared contents. A discrepancy is HOLD even with a passing signed checklist. A page shared by the end of a directory and the beginning of body text is allowed by the scope rule; physical page numbers are not treated as printed folios.

The gate separately audits active source STYLEREF fields against observed visible PDF headers and exact source title/section mappings, using the bounded desktop-print protocol in [dynamic header checker](dynamic-styleref-header-prototype.md). If the school rules require a dynamic heading, absence of the active field is HOLD (indeterminate applicability also requires evidence). An explicit `styleref_heading_1` requirement also binds the actual field operand to a unique built-in Heading1 paragraph style. An independently verified role-map is not provided to this formal entry: a custom style cannot be assumed equivalent to school heading_1 from chapter text or name similarity and holds until such evidence is supported. In a document with no active field and no applicable requirement the checker is not applicable, without needing a dynamic section pagination model. Unsupported fields or source mappings are HOLD, not approximated. The mechanical report must cover the same physical pages as the independently verified visual review. No fix or automatic refresh is performed.

The isolated candidate uses synthetic TEST-only receipts for regression tests, not actual Word or WPS evidence. Both real signed native captures and full independent visual evidence are still required. Mechanical report flags remain native_verified=false and submission_ready=false.

### Strict TOC style identity versus pre-mutation classification

DOCX conversion may produce duplicate non-TOC style identities. Neither the
formal release classifier nor pre-mutation cache classifier selects the first
definition: every duplicate branch and its entire declared ancestry must
independently resolve to a non-TOC classification, and no recognized TOC
style may depend on that ambiguous identity for the duplicate to be ignored.
Duplicate TOC IDs/names or dependent chains, cycles and missing ancestry
remain HOLD for the strict final mechanical gate.

The isolated pre-mutation cache-protection caller alone may classify duplicate
definitions as a **directory heading rather than a row** when every full
branch proves that same heading role and no TOC row depends on it. That narrow
exception emits the `toc_cache_equivalent_heading_duplicate` diagnostic and
does not establish unique style identity or allow a formal release. An additional narrow preservation-only case allows a duplicate TOC **row name** across distinct style IDs only if every full branch is a row, exactly one actual style reference in all XML parts belongs wholly to a complete TOC result, and no other style/default/story references or dependencies exist. It emits a preservation warning; ambiguous identities remain unhandled, not repaired. Same-ID duplicates, additional references, mixed/incomplete field contents, missing or cyclic ancestry remain HOLD. An explicit TOC role conflicts with this preservation-only permission and is stopped before style application. Exact canonical source style-node XML is also checked before staging and after both serialization steps; any mutation refuses commit. The strict release path does not use either preservation exception.
