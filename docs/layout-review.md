# Template checks, page review and delivery

Use this guide for layout work. Keep drafts, production copies, evidence and
receipts in a private job directory outside the skill. Only the anonymous
regression fixtures and the derived rule profile belong in the package.
These commands create new evidence files. They do not edit the thesis, upload
files, approve a release, or provide a new model or subscription.

## 1. Establish the edition before touching layout

Confirm the one manuscript, its purpose, version and digest. If a newer original
exists, resolve the choice before editing. A personal preference is local to a
job. A school rule needs a source locator and evidence of applicability. Check
the actual files and effective date, including amendments. A template example
can inform layout where the standard is silent. Surface conflicts first.
Keep any authorized, unrelated diagnostics moving if evidence is missing.

Run from the skill root with the pinned environment. Use fresh outputs. Omit
`--before` for a first reading. After a change, pass the agreed prior DOCX.

```sh
python -B scripts/layout_preflight.py "$JOB/draft.docx" --spec "$JOB/school.json" \
  --before "$JOB/prior.docx" --out "$JOB/preflight.json"
```

The generic route checks identity, source availability, paragraph roles and
requested baseline comparisons. Use the existing template and format-spec
workflow for other schools. The following is a fictional input shape. Supply
real source file hashes, cited applicability and version information locally.

```json
{
  "profile": "generic", "school": "Example University", "degree": "Doctorate",
  "discipline": "Example discipline", "language": "en", "cohort": "2027",
  "sources": {
    "template": {"path": "template.docx", "version": "edition A", "sha256": "<digest>"},
    "standard": {"path": "standard.pdf", "version": "edition A", "sha256": "<digest>"}
  },
  "applicability": {
    "path": "notice.pdf", "sha256": "<digest>", "version": "edition A",
    "locator": "p. 2, first paragraph", "basis": "Scope stated in source",
    "from_year": 2026, "through_year": 2027
  },
  "conflicts": [], "styles": {"Institution chapter": "h1"}
}
```

The host interprets the notice and records the year bounds it actually covers.
The script checks the file digest, locator presence and inclusive interval.
It cannot infer the notice's meaning. For uncertain bounds leave the evidence
missing and state what is unknown. Use only verified IDs or names of
unambiguous paragraph styles in `styles`. A global mapping of Normal to body
can hide captions and references. Paragraph locations use the one-based child
index in the candidate's main body, counting tables. Inspect nested content,
section starts, theme fonts, unresolved styles and containers separately.

### 天津财经大学管理学博士论文

只有学校为天津财经大学、学位为博士、学科为工商管理或管理科学与工程、正文为中文时，才考虑
[管理学博士论文配置](../resources/layout-profiles/tjufe-management-doctoral.json)。
在上例中改用 `profile=tjufe-management-doctoral`、`degree=博士`、
`language=zh`、`packet=20260303`，并填写真实学校、学科、届别及依据。
资料包日期不能代替生效届别。两份官方文件须逐份匹配。文件有更新时先核对新旧条文，
不得把旧指纹替换为未经核验的新值。天津大学及硕士论文另行核定。
旧文件 `schema/config-tjufe-overlay.example.yaml` 仅供了解配置写法。学科和适用范围须以本次核准的文件为准。
条文序号按原件 XML 中含表格的段落次序计算。

- 条文 57 规定内封对齐。确认本稿中对应表格的序号后才填 `inner_table`，从 1 起算。
  双栏与两条填写横线按模板示例记录。另查粗细、下边线和补写内容是否同时保留。
- 条文 77–80 分别核对正文和三级标题。二级标题本段段前、段后均为零。
  直接下接三级标题时另空一行，固定 20 磅。接首段时比对原有留白，不套用前一条。
  若原有段距与条文冲突，分别列出。不得靠压缩规定间距、字号或页边距省页。
- 逐节查纸型、页边距、章首分页、页眉和页码，再查图题、续题、三线表、公式编号、
  参考文献、附录及后记。规范中的公式段距和行距选项保留选择余地。
  这一版书目按 GB/T 7714-2015 核对。规则表列出条文定位，`manual` 中的项目仍须看实页。

For the author's established bibliography style set `reference_wrap` to
`preserve` and use the approved current-numbering baseline. Retain the earlier
word and URL flow (including mid-path wraps where used). Compare visible line
ends in each PDF, field instructions, hyperlink targets and manual breaks.
The preflight compares paragraph wrapping, alignment, indents and spacing
through style inheritance. It cannot predict a given renderer's line endings.
When older entries were renumbered match by work and URL before comparing
layout. Never import the old numbering. A silent preflight only means no
static findings in its stated coverage.

## 2. Capture each output from the same frozen source

The school profile and renderer selection are independent. Use `personal-three`
only for this author's agreed three-renderer scope. Use `generic` for a declared
subset of supported routes elsewhere. Capture any other native editors using
the existing native workflow. Never recast a web preview as a PDF. Keep raw web
screens and editor builds alongside a separate record of the URL, version and
action actually observed. Do not distribute those records with the skill.

### Windows Word

Use the running Windows guest, signed-in account, installed Word and existing
Parallels Home share. No Mac Word invocation for this personal workflow.
Use only a trusted DOCX. Refresh the TOC and fields as authorized in a separate
editable stage, save, close and freeze. Pin the exact file before export.
Use a plain new run directory below the shared home folder.

```sh
python -B scripts/dual_native_release.py prepare-capture "$JOB/final.docx" \
  --editor word --out "$JOB/word-request.json"
python -B scripts/word_render_export.py windows-vm "$JOB/final.docx" \
  --vm-id "$VM_UUID" --capture-request "$JOB/word-request.json" \
  --run-dir "$NEW_VM_RUN"
```

The dedicated `scripts/windows_word_export.py` takes the same arguments
without the subcommand. It uses a guest-local working copy, disables macros,
opens read-only, repaginates and calls Word's range PDF exporter. It checks
the returned DOCX, page counts, origin and PDF bytes. Only the host signs
`render.json` with the dedicated VM export key. This operation does not
request field refresh. Word can still recalculate fields in memory. Verify the
actual TOC, headers, references, bookmarks and first and last pages in the
result. A timeout can leave a process or temporary copy in the VM. Inspect
`progress.log`, the guest and returned artifacts before retrying in a fresh
directory. Never close other documents. Use the [independent witness and
release checks](dual-native-release.md) for formal native acceptance.
A signed host export without independent evidence remains on hold.

### Mac WPS and WPS cloud

Record each native export separately. Use one trusted, detached WPS observation
per route. The observer signs the exact JSON bytes using the existing WPS
principal, namespace and sibling `.sig` rules in the native guide. The
`layout-export/v1` payload contains these fields.

| Field | Value observed independently |
|---|---|
| `protocol`, `operation` | `layout-export/v1`, `native_pdf_export` |
| `route`, `system` | `wps_mac` and `Darwin`, or `wps_cloud` and `Cloud` |
| `capture_id`, `observed_at`, `editor_version` | Unique capture, zoned ISO time and actual build |
| `docx`, `docx_sha256_after_export` | Frozen source file record and measured final hash |
| `pdf`, `pages` | Native PDF file record and actual page count |
| `open_snapshot`, `export_snapshot` | Distinct, authorized PNG or JPEG file records showing the two events |

Never synthesize observations or enroll keys to make a run pass. If the host
cannot collect or sign these observations, keep the origin gap and continue
scoped page inspection. This receipt cannot replace an ordinary WPS native
release receipt. Approval to inspect locally never implies approval to send
a manuscript to a service or retain new screen captures.

## 3. Check changed pages, then the complete book

A file record contains an absolute `path`, integer `bytes` and lowercase
`sha256`. Generate one locally with the helper below. Replace the record
placeholders in the following examples with objects. Keep files in place.

```sh
PYTHONPATH=scripts python -B -c 'import json,sys; from pathlib import Path; from layout_evidence import record; print(json.dumps(record(Path(sys.argv[1]))))' "$JOB/final.docx"
```

```json
{
  "mode": "formal", "profile": "personal-three", "version": "<frozen version>",
  "docx": "<record>", "changes": ["legend"],
  "routes": {
    "word_vm": {"pdf": "<record>", "before_pdf": "<record>", "request": "<record>", "receipt": "<render.json record>"},
    "wps_mac": {"pdf": "<record>", "before_pdf": "<record>", "receipt": "<Mac WPS observation record>"},
    "wps_cloud": {"pdf": "<record>", "before_pdf": "<record>", "receipt": "<cloud WPS observation record>"}
  }
}
```

- For a trial use `mode=trial` and a same-route `before_pdf` for each candidate.
  Optional `changed_pages` is a list of physical page numbers in that route.
  The script compares every page's 300 dpi rendering, links and page label,
  then takes the union with the declared pages and includes adjacent pages
  in both versions. Check moved objects on both pages. Follow any downstream
  changes through the TOC, figures, tables, equation numbers and references.
- For formal delivery inventory every page from each separate export, even if
  two PDFs have the same page count. Include all actual edits or trials in
  `changes` and supply baselines for comparisons. For a read-only audit
  without changes, use an empty list and omit `before_pdf`. Confirm the identity
  and version of each prior PDF separately. Budget local disk space before
  rasterization. The job requires a fresh folder and replay uses the same renderer.

```sh
python -B scripts/layout_evidence.py prepare "$JOB/job.json" --folder "$JOB/pages"
python -B scripts/layout_evidence.py crop --folder "$JOB/pages" --route wps_mac \
  --physical 2 --box 30 70 190 150 --gray --out "$JOB/legend.json"
python -B scripts/layout_evidence.py audit --folder "$JOB/pages" \
  --reviews "$JOB/opinions.json" --personal-delivery --out "$JOB/visual.json"
```

Use `--personal-delivery` for the author's formal run. Omit that switch for
a trial or generic review. Keep new runs for different input hashes.
`prepare` can return 1 with a complete inventory and missing origin evidence.
Use `pages.json` to open each full 300 dpi image at readable scale. Populate
a copy of `review-starter.json` without changing any identity fields.

1. Enter the observed `printed` folio or `unprinted`, `reviewer`, `status`,
   location-specific `opinion` and `checks`. Use all six keys
   `page_flow`, `toc_and_targets`, `equations_and_numbers`, `figures_tables_and_gray`,
   `citations_urls`, `headers_footers`. Record observations or a concrete reason
   a check is inapplicable. Review every formula and caption on the page.
2. Use `read` and an empty `issues` list for a reviewed page without findings.
   For `issue` or `uncertain`, each item needs `where`, `observation` and
   `evidence` containing the parsed crop receipt, including its full-page
   binding. Add `category=grayscale` for a gray finding. Crop at 600 dpi.
   Use PDF points from the top left. The command also writes a 300 dpi
   `-locator.png` with the region outlined on a copy of the full page. The
   original and the detail remain unmarked. Report content suspicions separately.
3. For `thumbnail` or `missing`, record the reason. These rows do not count.
   Keep retries and independent reads. The total counts each renderer and
   physical page once. Later clean opinions cannot erase an earlier finding.
   With the author's authorization, if Neon High loses subscription capacity
   the current session continues the remaining pages. Resume Neon only within
   that authorization and retry budget. No extra charges. Record who read
   each page and report per-reviewer sets and their union.
4. For each change and route create two crop receipts, using `--before`
   only for the earlier PDF. Save `pages/comparisons.json` keyed by change
   and route. The value is an object with `before` and `after` file records
   for the two receipt JSONs and an observed `outcome`. The page numbers may
   differ. Keep the rejected trials and the reason for the chosen version.

`audit` recomputes the inventory, verifies the detail images and reports gaps
and coverage. It cannot prove the reviewer actually looked. A documented
scope is only as good as the observations. Missing or unresolved evidence
needs follow-up. Preserve the separate native release decision.

## 4. Reproduce a suspected layout problem

Run `python -B scripts/layout_probes.py "$JOB/probes.json" --out "$JOB/readings.json"`.
Input keys are `pdf` (file record) and `probes` (list). Each item needs `type`
and a one-based `physical` number. Use top-left rectangles in PDF points on
unrotated pages. Read the measurements even when the command succeeds.

| Type | Additional fields and interpretation |
|---|---|
| `free_space` | `body` excludes headers and footers. `next_block` encloses the actual first line or smallest permissible group on the next page. Include required blank lines and spacing in `clearance_pt`. A positive difference merits a trial. Check keep-with-next, row breaks, section boundaries and final native pagination. |
| `lines` | Supply `box` and optional `expected_lines`. Compare chapter headings and refreshed TOC entries, final words, URLs, isolated superscripts and stops. Text extraction can split runs. Inspect the actual image before changing layout. |
| `equation_trial` | Supply the formula `box`, ordered non-overlapping row rectangles in `rows`, and `variant` of `one_line`, `between_terms` or `inside_term`. Compare ink height, margins and extracted sizes at the original scale on each route. Keep the editable structure, symbols, indices, limits, signs, fences, matrix baselines and number. Verify meaning before accepting a break within a term. |
| `citation` | Supply `box` around a single `digit` (string), `target_physical`, one `target_entry` rectangle and literal `target_label`. Check the last digit before a comma as well as the next number. Measure the center and both ink edges. A page-only destination cannot verify a particular entry. |

For grayscale, compare matching color and `--gray` crops of both the legend and
crossing. Inspect dashes between markers, coincident curves, overly heavy axes
or borders, ticks, labels, clipped subscripts and color scales at print size.
Keep plotted data fixed. If editing is authorized, verify the series still
match their legends after any line or marker change.

For links, report annotation overlap, PDFium hit and reader clicks separately.
Record the actual reader build, pointer position, destination and evidence
when clicked. `not_clicked` and `not_tested` are open checks. Verify the number
and location of the actual target, even if two entries share a page.

## 5. Report delivery separately

Write back only when authorized and only to the specified original entries.
After save, close, reopen and download each DOCX and total work log independently.
Keep original entry identity, source version, observed transfer history and
evidence private. Run the local comparison with
`python -B scripts/layout_evidence.py readback "$JOB/downloads.json" --out "$JOB/matches.json"`.

The input holds `authorized` (boolean), `expected` with `docx` and `worklog`
file records, and two maps `original_entries` and `readbacks`, each indexed
by service (`wps`, `onedrive`) then artifact (`docx`, `worklog`). Original
entry values are local identifiers. Each readback has `entry`, zoned ISO
`written_at` and `downloaded_at`, and a separate `file` record.
`local_readbacks_match` proves the four supplied files match the expected
bytes. Only actual service observations establish origin and synchronization.
Report source compliance, per-renderer coverage and findings, independent
native acceptance, then readbacks. Link the real evidence and list all gaps.
