---
name: thesis-latex2docx
description: Format or audit a thesis from LaTeX or DOCX against a school's .doc/.docx requirements. Use for template checks, Word/WPS page review, print layout, references and delivery evidence, including 天津财经大学博士论文. The host agent interprets the sources and local tools validate the DOCX.
---

# Thesis LaTeX/DOCX Formatting

This project is a host-runtime skill. The Agent invoking it supplies semantic
interpretation with the model it is currently using. The deterministic Python
commands do not require a Codex executable: any agent with local file and
Python access can use the packet workflow below. Automatic invocation exists
only for hosts with an implemented native adapter. Python does not gain access
to an arbitrary chat agent's model merely because that agent loaded this file.

## Runtime preflight

Read `docs/install-dot.md` when installing or moving this skill. Keep caller
inputs and run outputs outside the skill directory. Verify a distributed
bundle with `scripts/skill_bundle.py verify`. After supported ChatGPT installation,
use the explicit `verify --installation-platform chatgpt` mode described in
`docs/install-dot.md` for the exact observed UI metadata pair. All code, other
resources, and unexpected files remain strictly checked. Then run the read-only capability
probe `scripts/skill_runtime.py --request docx` (use `--request tex` for TEX).
Use the pinned project runtime, not an unrelated Python environment. Missing
optional renderers or Word do not prevent DOCX packet preparation. Actual
internal reviewer and WPS access must be observed in this host, not inferred
from a successful dependency probe. Never call a directory copy “installed.”

For reference-only blank leaves, use the [bounded diagnostic and optional causal correction](docs/guarded-reference-leaf.md). A diagnostic never authorizes editing; keep native Word/WPS acceptance and prior run records separate.

## Ordinary conversation: start here

Before changing a thesis layout, read the [template and page review guide](docs/layout-review.md).
Check the school, degree, discipline, cohort, language and applicable source versions
before trying to save space. Report conflicts separately from examples and author
preferences. Keep review-only requests read-only. Flag suspected content errors
for the author. Do not merge separate manuscripts or change formula meaning.

Use `layout_preflight.py` before and after edits. The generic route carries no school
defaults. Enable `tjufe-management-doctoral` only for verified matching materials.
For the author's three-renderer workflow select `personal-three` separately.
Use only virtualized Windows Word, Mac WPS and WPS cloud native exports there.
Run `layout_evidence.py` on changed and adjacent pages for trials, then on every
physical page per renderer at full resolution for formal delivery. Keep close-ups
and before/after evidence. Use `layout_probes.py` to check line breaks, blank
space and citation targets. Report template, visual, native release and authorized
cloud readback results separately. Missing evidence stays visible.

For fixed regions, directory entries and section headers, inspect the
[saved evidence](docs/bound-format-evidence.md) before native review.

For a linear cover, verify [title and field roles](docs/cover-font-precedence.md)
on the saved runs. Inspect direct TOC cache declarations separately from
the serialized level styles. Preserve the evidence for a pending refresh.

For LaTeX conversion, inherited editable DOCX, or recovery across Word/WPS,
read the [LaTeX-to-Word native workflow](references/latex-to-word-native-workflow.md)
before preparing a candidate. It covers input provenance, template/font evidence,
OMML preservation versus visible layout, TOC/reference refresh, save/reopen and
current-version readback, and two native PDFs bound to one DOCX. Preserve the
existing editable baseline when that is the authorized input; an undocumented
historical converter stays unknown. Record the exact editor/view/export route
and keep synthetic probes separate from thesis acceptance. This workflow adds
recovery guidance; the scoped and formal release gates below still apply.

Use this skill directly in the invoking conversation. The current Agent does
the semantic reading with its current model; do not launch another agent CLI,
choose a model, set provider credentials, or edit global settings by default.
A host needs file read/write access and a Python execution tool with the project
dependencies. A chat without those tools cannot execute the local pipeline;
report the missing capability rather than claim universal execution.

1. For a restart or recovery, require `scripts/startup_readiness.py` to
   return `ready` against the selected bundle and **the same** existing campaign
   before preparing or generating. Use the pinned manifest, current ledger SHA
   and campaign UUID from the authorized retained record; see the command in
   [installation and recovery](docs/install-dot.md#recover-an-existing-startup-checkpoint).
   A missing or incompatible checkpoint is not a new campaign. Only for an
   explicitly authorized first run, initialize one new campaign with
   `python scripts/validation_budget.py init --campaign /absolute/campaign`.
   Keep its original limits, receipts and charged attempts across candidates
   and resumes; do not reinitialize or replay an uncertain operation.
2. Inventory every supplied school formatting source before preparation.
   Distinguish the written requirements, the actual official Word template,
   and the author's thesis or LaTeX source. Whenever both school sources are
   available, **read and bind both by default**, including attachments supplied
   previously for this task. Check school, degree/program, version and
   applicability from the actual documents; filenames are hints, not proof.
   Resolve real contradictions at the affected scope, not by dropping a source.
   Never substitute the thesis, neutral reference, or prior profile for the
   official template. Run `python scripts/current_session.py run
   /absolute/requirements.docx /absolute/thesis.docx
   --style-template /absolute/official-template.docx --work-dir /absolute/new-run
   --campaign /absolute/campaign --author-task-id <actual-current-task-id>`.
   Only when the actual template is unavailable, replace the style-template
   argument with `--requirements-only` and record the missing source.
   The default CLI requires that source-mode declaration. Use the existing
   provider-free preparation workflow, not another model CLI. Written explicit
   rules supply normative scope; direct template facts corroborate and may fill
   silent scalar details. A missing sample is not a prohibition and a direct
   conflict remains unresolved with both sources bound.
   An explicit reference-standard edition conflict remains a hard unresolved
   question, not a draft-release exception. For an independently reviewed
   exact external catalogue snapshot only, use the optional
   `--external-standard-evidence` with the actual school template; see
   [reviewed external standard evidence](docs/reviewed-external-standard-evidence.md).
   Do not assume that a national effective date changes school adoption or CSL.
   For explicitly applicable GB/T 7714-2025 numeric rendering, follow the
   [case overlay, original database and literal article identifier checks](docs/reviewed-external-standard-evidence.md#dated-article-identifiers-in-an-external-database).
   Keep 2015 as the default. Refuse to guess missing issues or identifiers.
   Check the saved journal locator before the URL and DOI. Repeated text in
   a title, journal name or link cannot establish an identifier match.
   In mixed databases keep thesis, report and patent numbers separate from
   journal identifiers. Review competing patent and call numbers. Check any
   recovered publication place against its saved reference and source evidence.
   Keep source manifests private. Review user metadata and links separately
   from the generated paths excluded by the DOCX converter.
   Before remote work proceeds, [protect the prepared run and its exact repair
   package on a separately retained private store](docs/durable-checkpoint.md).
   The normal generation command refuses an unprotected case. Do not treat a
   second workspace folder as durable. Without a verified retained store, follow
   the expressly authorized [manual Google Drive handoff](docs/manual-drive-checkpoint.md)
   or stop before spending quota. Drive holds immutable capsules, never the live
   database. A manual writer requires the steward's upload/readback receipt for
   every pending charge and outcome; no receipt, no continuation. Neither route
   replaces a missing case or resets the budget.
3. Read **all** packets named by `review/requirements/host-agent-review-manifest.json`
   and `llm-request-chunks.json`. With a template supplied, also read the
   original template and `template-evidence.json` and `template-reconciliation.json`.
   Every semantic review chunk includes observational template context;
   never turn template placeholders into author metadata or invented written
   clauses. Preparation reconciliation is pending; check the final reconciliation
   after generation. Write each declarative response to the exact
   `batch.response_filename`. Checkpoint accepted response batches before handing off. Use the current conversation's model; do not
   invent model identity. Run the existing `merge_host_agent_review.py` against
   that review directory. Missing/stale chunks block continuation.
4. Use `current_session.py status`, `next`, or `resume --work-dir <run>` to
   inspect the existing authoritative artifacts. Resume is read-only and
   never repeats a pending or uncertain operation. When the next action is
   `prepare_semantic_review`, run `current_session.py prepare-semantic-review
   --work-dir <run>`. It stages the exact request without reserving a candidate.
   Review the resulting checks against the actual staged text and author a
   response bound to that request. For `generate_candidate`, use
   `current_session.py generate --work-dir <run> --operation-id <stable-unique-id>
   --semantic-response <response.json>`; omit the response only when the
   request contains no checks. Missing or drifted review does not reserve a
   candidate. This is a review draft, not independent or native approval.
5. Issue `session_review.py issue --work-dir <run> --role source_format`.
   Give the immutable task snapshots to a fresh internal read-only reviewer,
   retaining the real host task identity. With both school sources supplied,
   independently read the original written requirements, official template,
   template-evidence, reconciliation and actual candidate; incomplete artifact
   reads or byte drift cannot count as PASS. Do not have the author review itself.
   Import the exact response with `session_review.py import`. A reviewer JSON
   alone is `pending_host_verification`, never an independent pass.
6. The current host may call `record_host_observation` **only** using an actual
   observed `collaboration.list_agents` tool result, its real conversation
   reference, and the exact completed review text. Never use reviewer-supplied
   or invented tool JSON. The resulting `host_observed_scoped` is a scoped
   conversation observation, **not** offline cryptographic authentication.
   Unobservable host provenance stays pending. Test fixtures cannot be promoted.
   A HOLD requires correction and a fresh review task, not an edited PASS.
7. Before a full render or WPS acceptance, reserve that operation in the same
   campaign and check `can_execute`. Unknown consumes the reservation; only
   actual evidence of non-execution can release it. For visual review, save
   the exact candidate-bound render inventory and completed render operation
   in `render/render-binding.json`, then issue role `visual`. All page images
   must be observed; absent image-tool evidence remains pending.

## Separate paper and issue delivery (required)

`candidate/review.docx` is an internal diagnostic candidate, not the paper
handoff. Preserve it and its entire run directory, especially
`application/review-scorecard.json`, source bindings, review receipts and render
bindings. A DOCX/PDF alone cannot reconstruct that audit data.

Use the external-ledger sequence in `references/engine-contract.md`: `strip`
with the original bound scorecard, then authorized TOC refresh/render,
`reconcile_current_output --external-scorecard-out`, then `export`. Deliver the
paper DOCX and editable issue-ledger DOCX as **separate files**, with the short
summary and machine-readable ledger. Keep only compact MR ID pointers in the
paper. Never strip diagnostics by text heuristics or reconstruct a ledger from
visible paragraphs. Missing original bindings block separation, not permission
to fabricate them. Preserve originals; respect the existing render budget.

Before handing off the derived paper, run:
`python scripts/separated_delivery.py /absolute/paper.docx --ledger-json
/absolute/ledger.json --ledger-docx /absolute/issues.docx`.
`current_session complete_scoped` concerns the original candidate review only;
its separate `delivery` field remains pending. The standalone gate receipt
checks the derived handoff without rebinding original reviewer evidence.
A zero exit checks artifact separation and ledger bindings only, not visual,
formatting, native Word/WPS, or submission acceptance. A diagnostic candidate
may be shared for explicit inspection only when clearly labelled as such.

Figure groups with unresolved subcaption roles remain pending source review;
do not force keep-next chains across prose, page/section breaks or ambiguous
captions. Cover overflow under substituted fonts requires same-font/native
comparison; never delete template borders or shrink fonts merely to fit.

### Font diagnosis: start with the DOCX

For a DOCX font or color question, inspect the exact file without generating a
PDF. Locate the literal text/run and its Unicode code points; inspect effective
font slots and size/color through direct properties, styles, defaults and
themes. Distinguish ASCII digits, full-width characters and CJK symbols; honor
the applicable script hint/slot. A font-table alternate name is not a run font
assignment. Use the school's source requirement by role, not a global
replacement. Keep a qualified or inherited property unverified if it cannot
be resolved, and do not rewrite correct runs to work around a renderer.

For a Chinese cover date, use the actual reviewed school template when
available: bind its DOCX SHA and date paragraph text SHA in the
[scoped cover-date rule](docs/scoped-template-profile.md). Preserve the
template's specific zero spelling (○ U+25CB or 〇 U+3007), four script font
slots, hint and size; do not infer one character from the phrase “Chinese
uppercase” or flatten a mixed-font template. A contrary source is retained,
not silently normalized. Verify the circle glyph in the native editor
against the same template; do not claim that XML alone proves visual fidelity.

Report three separate observations: serialized DOCX properties, actual
Word/WPS DOCX editor display (including exactly what was selected), and, only
when required, the exact exported PDF's embedded font/appearance. The editor
font menu displays the selected setting, not necessarily the glyph provider.
A PDF substitution cannot fail a matching DOCX property receipt or prove a
different editor glyph. It can still block a required rendered-output or
dual-native release check. If only DOCX diagnosis was requested, do not
export on its behalf or make PDF evidence a prerequisite for reporting DOCX.
Use `current_output_instance` / `docx_property_status` for the DOCX layer
and `rendered_output_instance` for the PDF layer. The combined result never
overrides the DOCX-layer evidence or waives formal release gates.

For [web review and formal acceptance](docs/dual-native-release.md#review-route),
keep the original private DOCX. Use Word Navigation → Headings (导航 → 标题)
or WPS View → Outline (视图 → 大纲). A title-only TOC belongs only in a
separate review copy when expressly needed. Preserve the formal numbered
TOC, active STYLEREF, page fields and math. Use `dual_native_release.py
review-route` to prepare source headings or a blank per-editor worksheet.

Use Microsoft Word for the web or WPS Docs (online Writer) for authorized DOCX
editor inspection, review, or editing; desktop apps are not a prerequisite
for those tasks. Use the accessible editor to keep scoped work moving if the
other is unavailable, without claiming the other editor passed. Record the
actual editor, online document identity, visible version (or unknown),
selection and observed result. Use the exact downloaded DOCX and its hash
when an operation requires byte-level verification. An online view or online
export is not automatically evidence for the formal dual-native gate below.

For native TOC updates, separate page-only refresh from full-table rebuild; use
the read-only paired check in [TOC refresh boundaries](docs/toc-style-refresh-boundary.md)
before reusing native exports. Do not infer footer pages or delete a nearby title.
For an anonymous heading edit and page break, preserve the untouched control,
edited pre-command download, saved result and independent reopened copy.
Verify the edited body and old TOC before activating the command. A saved
indicator can precede the actual download revision. Use the
[saved refresh signals](docs/word-web-post-native-cache-candidates.md#separate-saved-title-changes-from-folio-changes)
option when a save converts local links or a rebuild changes bookmark names.
Check the target's `direct_page_break_before` separately from literal break
counts. Keep an omitted `explicit_heading_range` unknown. Compare the same
targets after changing a directory level and retain any unmatched rows.
If the editor offers only one update command, leave unobserved modes open.
For section-local chapter headers, combine `--refresh-signals` with
`--section-stories` and inspect each `saved_chapter_headers` result. Record
a cache matching another chapter even if the export is correct. Check both
the edited chapter and an unchanged chapter on reopening. Inspect
`cross_section_matches` and any `editor_return_point` without using a
return point as a link or title. Keep live display, reopened display, print
and export results separate.

When comparing an automatic TOC number with a separate ordinary bookmark,
use the [paired link diagnostic](docs/word-web-post-native-cache-candidates.md#j-compare-ordinary-numeral-links-and-a-native-automatic-directory).
Check the label center and each digit in the editor separately from PDF actions.
For an authorized copy with a wrong local destination, try the
[explicit bookmark quoting comparison](docs/word-web-post-native-cache-candidates.md#n-local-bookmark-targets-in-an-automatic-directory).
Keep the original and repeat native checks on the new bytes.

For [mapped headings](docs/word-web-post-native-cache-candidates.md#mapped-title-checks),
compare the saved title with its own Custom XML value. A conflict holds the
dependent page or header review even when a printout and cache agree.
Keep the original file intact and obtain a fresh native reopen observation.

For a confirmed Word Web shared STYLEREF cache defect, use the guarded
[section-local dynamic header candidate](docs/word-web-header-candidate.md)
on a separately staged, source-hash-bound DOCX and a validated body-start
section. For school-bound preparation, pass the exact accepted format-spec
and its SHA as well; the same SectionPlan must validate before and after.
Explicit school page-break or start-parity authority that conflicts or cannot
be bound to equivalent section semantics holds. It is a bounded
compatibility preparation step, not automatic adoption
or release; it preserves the original dynamic fields, front and parity policies,
and footer numbering. Recompile the SectionPlan and redo native verification.
The candidate does not repair TOC refresh or make a native gate pass.

For both section-local STYLEREF operations keep protection and revision
markers intact. Hold on hidden title or story text, missing or non-decimal
active PAGE fields, or any locked or dirty field control. Check stored
results, live editor pages and native print pages separately after edits.

Opening header preview in Word for the web can save changes to section
references. Keep the last independently verified download. Recheck all
sections, including front matter, before preparing a header candidate.
A misplaced reference or ambiguous property order blocks preparation.
Preserve the failing revision and [compare the downloads](docs/word-web-post-native-cache-candidates.md#a-existing-section-local-dynamic-chapter-cache-after-a-later-title-edit).
When a preview appends new default references after the document grid,
use the [order-only comparison](docs/word-web-post-native-cache-candidates.md#compare-a-saved-header-preview-with-its-exact-baseline)
on a separate copy with both original downloads and their hashes. Recheck
the saved slots, visible page contents and print before any later cache work.
A header without text runs can still display a list marker. Preserve the
downloads and stop on unresolved numbering or style inheritance in a new
header or footer. Reordering cannot remove an existing marker.

If a later title edit leaves the section-local cached header stale, or a
native TOC whole-table refresh returns incorrect printed folios, preserve
the failed native verdict. The [post-native cache candidates](docs/word-web-post-native-cache-candidates.md)
are separate bounded preparation workflows only. The TOC fallback requires
a separately bound exact native PDF and full independently observed row/folio
map validated against the actual PDF; no screenshot-only or inferred offset
substitution. Neither fallback supplies a native or release PASS.
Before an explicitly requested WPS whole-table refresh of an existing or
imported editable DOCX, check for shared automatic TOC and independent
reference targets using the [source-first shared-anchor preflight](docs/pre-native-toc-anchor-separation.md).
Do not interpret an unsupported or incomplete inventory as absence. If an
independent consumer uses a conventional automatic bookmark name, use the
[bounded persistent-heading preflight](docs/pre-native-persistent-heading-references.md)
first: retain the automatic TOC unchanged and assign a distinct persistent title
anchor to the independent consumer, only with a proven literal source binding.
The existing separation route applies to the supported nonautomatic independent
names and assigns distinct automatic-only targets while preserving independent fields.
For either route, create an isolated candidate only with owner authorization;
then require the actual native whole-table update, save/reopen and link/PDF
checks. Never relax the existing native gates, write restrictions or school
numbering contract.

An [empty cached table break](docs/literal-table-rendered-break.md) can
accompany a literal run in the bounded preflight. Keep the table intact.
For a local field converted to hyperlink markup, compare the two saved
revisions with the [opt-in body inventory](docs/standalone-markup-readback.md).

For an owner-authorized isolated anonymous whole-table-refresh case with
standalone local references that actually lost their exact targets, see the
[bounded post-refresh bookmark recovery candidate](docs/post-native-bookmark-recovery.md).
It requires exact before/after/reopened download binding, explicitly named
whole-run unique target ranges, and preserves new native TOC anchors and
original package bytes outside inserted bookmark nodes, including inactive
protection metadata. It is never automatic or a native release/refresh PASS;
other write guards and all native validation remain unchanged.

For an actually stale literal main-body REF result, the optional
[post-native body REF cache candidate](docs/post-native-body-ref-cache.md)
binds exact full bookmark ranges, immutable paired native exports/standard
downloads and a failed actual field-update readback. Only independently
bound visible cached text bytes can be corrected into a new private file.
Never equate a correct saved or exported cache with live field evaluation.
All native acceptance and school gates remain unchanged.

For a standalone body PAGEREF whose saved result differs from the same
revision's exported PDF, use the [read-only saved-versus-rendered diagnostic](docs/word-web-post-native-cache-candidates.md#r-standalone-pageref-saved-cache-versus-pdf-extraction).
Keep byte-bound revision declarations, result glyph links, destination
heading bounds and visible footer evidence separate. A different extracted
result is not permission to rewrite a cache or relax footer/protection guards.

For a WPS native whole-table refresh rejected solely on duplicate TOC style
identity, the [read-only terminating-control alias diagnostic](docs/toc-end-control-alias-diagnostic.md)
can test one narrow non-visible outer-end style hypothesis. It cannot
replace the unchanged strict style/physical-page/link release classifier.

When a strictly bound native print comparison rejects a GoTo because its
point lies before (not within) the exact visible heading, the opt-in
[paragraph-start destination diagnostic](docs/toc-paragraph-start-diagnostic.md)
can distinguish one conservative first-body-heading geometry from arbitrary
page-top points. It requires the independently bound DOCX/PDF hashes, checks
actual PDF annotations and the source break/spacing/blank band, and preserves
the original strict HOLD. It cannot authenticate native origin or count as a
successful editor click, native refresh, release, or submission test.

Use the [read-only saved TOC comparison](docs/word-web-post-native-cache-candidates.md#f-saved-toc-comparison)
for separately hashed revisions. Use `--section-stories` to trace each
header and footer to its declaring section and distinguish renumbered parts
from changes in their saved content. Check [section property order](docs/word-web-post-native-cache-candidates.md#k-section-property-order)
and [document settings](docs/word-web-post-native-cache-candidates.md#l-document-settings-and-field-requests)
before diagnosing a numbering mismatch. For [first and even pages](docs/word-web-post-native-cache-candidates.md#m-verify-first-and-even-pages),
record the ISO section-page count and Word's explicit numbering start
separately. Preserve disabled settings and check the editor and print on
each physical page.
Compare the [printed headers by section page](docs/word-web-post-native-cache-candidates.md#o-printed-headers-by-page-within-each-section)
with the saved slots and editor observations using measured section starts.
For plain chapter headers add `--chapter-start-section` to compare the
saved and printed results independently with each source heading.
Record a document-wide field request separately from the observed refresh.
For [targets after section or page breaks](docs/word-web-post-native-cache-candidates.md#p-check-the-position-of-a-directory-target),
use `--target-boundaries` to compare heading positions, including multiple
targets on a sheet. Never infer an offset or add a spacer from that report.
If the AFTER document has a corresponding PDF,
use [PDF observations](docs/word-web-post-native-cache-candidates.md#g-optional-pdf-observations)
to separate printed text, page geometry, and link rectangles. Keep print and
export results separate. In the editor check the title, whole folio center,
and individual characters. Preserve conflicting or indeterminate observations.
Before interpreting text or link positions, check each section's ordered
paper dimensions, orientation and actual PDF page boxes. A cropped view
can hide a different physical sheet. Resolve chapter styles from the
current saved revision after every directory insertion or refresh.
If print and source page sizes differ, preserve the mismatch. Use a separate
[page inventory](docs/word-web-post-native-cache-candidates.md#i-independent-page-inventory-for-a-print-or-export)
with measured PDF bounds and a fresh post-print DOCX to review the actual
paper layout. Never use those bounds to override a section contract.
With separate pinned files, use the [layout risk observations](docs/rendered-layout-risks.md)
to inspect trailing front matter, individual table rows and per-character
link clearances. Keep nominal boxes, visible ink and actual clicks separate.
Use the stable REF binding experiment only on approved anonymous controls.
An explicitly regenerated header cache leaves live title refresh unverified.
For anonymous pre-TOC controls only, the [chapter STYLEREF experiment](docs/word-web-post-native-cache-candidates.md#h-per-chapter-styleref-control)
uses distinct derived heading styles in a new copy. Record immediate editor,
saved field cache, reopened editor and print observations separately. Keep
school-bound styles and every native gate unchanged.
Use the [anonymous Heading 1 comparison](docs/word-web-header-candidate.md#anonymous-heading-1-comparison)
only on new pre-TOC controls. The numeric operand selects a built-in
heading level. Never infer it from a saved internal style ID.

For native acceptance, read `references/wps-native-acceptance.md` before any
upload or edit. Import real observations with `native_acceptance.py record`.
`pass_scoped` never changes Word/provider/submission flags. A missing export
is null, not the input hash. Native URL/version changes invalidate reuse.

For formal release, complete the [dual native visual gate](docs/dual-native-release.md)
through `post_render_acceptance.py`. Both WPS Writer and Microsoft Word must
independently pass full-page review, actual font checks, and key-page layout
checks on the same final DOCX SHA-256. For linked contents and dynamic
headers, include witnessed editor actions on that saved and reopened file.
Keep web navigation, live edits and selected-page output separate.
A missing, unresolved, or mismatched
receipt holds release. Bind both reviews again when the final DOCX bytes change.

For an explicit school text-color requirement, bind `font.color` to the
applicable roles or template declarations. Review actual color in WPS and Word
exports of the same final file. See [text color](references/engine-contract.md#text-color).

When source requirements cover continued tables, read
`docs/continued-table-acceptance.md`. Preserve source-bound manual fragments
and distinguish observed native pagination from automatic XML header flags.
Draft generation remains available, but the formal release gate stays pending
for this scope; a generic WPS or Word review does not verify repeated headers.

These commands are orchestration steps for the Agent, not options the user
must configure. Use absolute script paths when running outside the skill
directory. DOCX input needs no LaTeX converter; `.tex` needs Pandoc and legacy
`.doc` needs an available Word conversion tool. The skill never selects a model
for this conversation or verifies an unexposed model identity. Missing
independent review remains explicitly unverified, and `submission_ready=false`.
Inspect generated drafts and report unresolved duties; creation is not Word
visual acceptance. Formal submission still requires the release gates below.
Only explicit authorization for `--auto-host-agent` selects the separate native
subprocess workflow and its model policy. A requested pinned BSU benchmark is
that exception, not the ordinary skill default.

## Operating contract

- Preserve the current Agent model for every semantic review decision.
- Treat every user-supplied requirements/template `.doc` or `.docx` as a fresh full-review
  input: extract it again and send the resulting evidence-bound clauses to the
  current Host Agent for contract-3.0 semantic review. Contract-2.1 remains a
  read-only compatibility path for already-bound legacy responses; new native
  runs must use 3.0. Existing files, template
  profiles, or prior responses must never silently disable this path.
- Do not set `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `THESIS_FORMAT_LLM_*`, or a
  provider/model override for this skill. The bridge may copy the current
  parent session's route; `--host-agent-model` is reserved for an explicit
  intentional override, not an independent provider client.
- Keep semantic output declarative JSON only. Never let a model emit OOXML
  edits, shell commands, or executable code.
- Treat the local scripts as the authority for extraction, provenance,
  contract validation, merging, formatting, and release gates.
- Treat the frozen request and its deterministic chunk projection as immutable
  source data. The bridge and merge stages rebuild and compare that projection
  before accepting any native response; a model-supplied hash or provenance
  replacement is never an authorization to continue.
- Bind every batch case, fresh run, code fingerprint, and explicitly confirmed
  thesis profile into the request/runtime receipt. A profile may resolve
  conditional metadata only when its schema, confirmation flag, and source-byte
  provenance are valid; missing metadata remains unresolved and is not guessed.
- A batch manifest may name a per-case `thesis_profile` for confirmed metadata;
  the batch runner passes it through as an explicit source-bound input rather
  than treating `template_profile` or a prior run as a metadata substitute.
- Fail closed when a clause is missing, ambiguous, unsupported, stale, or not
  backed by the supplied evidence. Never fill gaps with a plausible guess.

Metadata prerequisites may select the exact aggregate key `thesis_profile`
for the whole supplied profile, or a registered dotted field/sub-object.
Only `kind: metadata` may use this aggregate. It resolves the current explicit
metadata object (or the explicitly namespaced legacy profile), never unrelated
source data. Supplied stable field types and contradictory profile inputs are
checked; presence is not completeness, provenance validation, approval or
compliance. Specific missing fields require their own prerequisites and checks.
The whole profile and `thesis_profile.cover_metadata` are distinct scopes;
neither code nor schema feedback may silently substitute one for the other.
Raw responses, source bindings and ordinary retry/independent-review gates
remain unchanged.

## Detailed contracts

Before interpreting semantic packets or diagnosing source/merge failures, read
`references/engine-contract.md` using its reading map. It preserves the existing
source-reference, scoped repair, review-draft and formal release contracts.
Read the native-adapter sections only for explicit legacy opt-in; ordinary
current-conversation execution must not launch those CLIs. A previous benchmark
budget never grants a new campaign or a new current-session validation budget. A new explicit owner decision may renew exact
slots of a retained unprotected anonymous diagnostic campaign, only through
[the budget renewal contract](docs/validation-budget-renewal.md). Diagnostic
renewal is not native formal acceptance or a protected checkpoint renewal.

## Evidence handoff formats

An internal reviewer must return its complete structured report as the final
result: task_id, role, binding, artifact_manifest_sha256, reviewer_task_id,
verdict, findings, read_artifacts, schema_version, and source_kind. The host
copies that exact returned JSON text into result_text when importing. A free
text PASS cannot attest a candidate or be reused for a new task.

For visual review, render/render-binding.json must contain candidate_sha256,
operation_id, a pdf record (path and sha256), and pages ordered 1..N with each
page number, path and sha256. The completed full_render budget operation's
evidence must bind candidate_sha256, pdf_sha256, and page_inventory_sha256
computed by session_review.render_inventory_sha256 from the complete inventory. N is checked from the
actual PDF; omitted or duplicate pages are rejected. All PDF/source files and
page images are included in the immutable review snapshot.
