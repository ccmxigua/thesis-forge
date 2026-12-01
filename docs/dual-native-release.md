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

## Freeze and render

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

## Record observations and release

Create one local observation JSON per editor with these fields.

| Field | Required observation |
|---|---|
| `observer`, `editor_version`, `platform` | Actual observer label, app version, and an object with `system` (`Darwin` or `Windows`) and numeric `version`. The trusted Word exporter currently runs on macOS. |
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
