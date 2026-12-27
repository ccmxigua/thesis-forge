# Section-local dynamic running heads: guarded Word Web candidate

## Diagnostic and adoption boundary

A native editor can use the same stored default STYLEREF result on all pages
instead of evaluating the dynamic field separately for each page. Diagnose
this from actual pages and stored fields, not from a header text cache alone.
A reversible one-field cache probe on an isolated synthetic file can establish
the cause: if changing just the shared cached result changes every header,
the cache—not the intended chapter-title source—is being used in that editor.

When the observed problem is the shared dynamic header cache, this entrypoint
creates a separate staged DOCX with independent chapter-local *dynamic* fields.
It does not lock fields or replace them with static text, remove a school's
first/even-page rules, infer chapter membership from keywords, manipulate
logical page numbers, or repair the native TOC.

Do not use this operation on the only manuscript or on a frozen release.
The existing native release gates are intentionally unchanged. After any
candidate changes the section topology, invalidate old receipts and compile
and audit a new SectionPlan against the same accepted school source rules.
The old section plan, native PDF, and any old PASS must not be reused.

## Preconditions and command

Use only a staged source DOCX with a captured SHA-256 and a separately
established one-based SectionPlan body-start section. The source-supported
body region must be a single terminal section with an explicit decimal page
numbering start. The current bounded implementation refuses other topologies
rather than guessing. The terminal section must start at the first actual
chapter-style paragraph; later chapter-style paragraphs must already start
new pages by a direct pageBreakBefore property. The header must have one
unlocked, non-dirty STYLEREF field with a uniquely resolved paragraph style
and plain cache runs. The selected style is not presumed to be Heading 1:
built-in heading IDs and uniquely named custom paragraph styles are resolved
using the existing dynamic header analyser.

Run:

    python scripts/word_web_header_candidate.py SOURCE.docx CANDIDATE.docx \
      --source-sha256 <immutable-source-sha256> \
      --body-start-section <confirmed-1-based-SectionPlan-body-section>

For a school-bound production preparation, also pass both
`--format-spec ACCEPTED-SPEC.json --format-spec-sha256 <exact-spec-sha256>`.
The same format specification and existing SectionPlan compiler/auditor must
validate both source and candidate, with the supplied body-start section
matching both plans; otherwise the operation holds. Without the paired spec
options this can only prepare an isolated diagnostic candidate, and the
receipt explicitly says `not_supplied_diagnostic_candidate_only`. Even the
bound SectionPlan result does not replace the full subsequent school and native
review; the changed topology invalidates prior release receipts. The bounded
candidate cannot establish equivalence with an explicit direct
`page_break_before` requirement (including a false or unresolved binding),
an appendix `page_break_each` duty, or an explicit odd/even start-parity or
non-nextPage boundary property anywhere in the bound specification. These
properties HOLD conservatively, even if the physical page layout looks the
same. A literal false `page_break_each` in the existing schema imposes no
positive new-break requirement. Do not remove or rewrite such accepted rules
to pass the candidate gate.

This is a candidate-generation step, not a production release or a native
validation step. Output status `candidate_requires_native_review`
(exit 0) means structural checks completed and a new file was prepared.
`hold` (exit 2) means an unsupported scope or integrity problem, and no new
output is published. An existing destination is never overwritten.

## Anonymous Heading 1 comparison

On a new anonymous pre-TOC specimen only, compare a named built-in heading
with the equivalent numeric heading level. Use a different empty output
path for each run. Keep a copy of the input and its hash.

```sh
python3 -B scripts/word_web_header_candidate.py anonymous.docx named.docx \
  --source-sha256 "$SOURCE_SHA256" --body-start-section 3
python3 -B scripts/word_web_header_candidate.py anonymous.docx level.docx \
  --source-sha256 "$SOURCE_SHA256" --body-start-section 3 \
  --anonymous-heading-one-number
```

Use the independently confirmed body start. The example starts at section
three. The switch requires one unambiguous built-in Heading 1, with the
literal instruction ` STYLEREF "Heading 1" ` in one complex field. It
changes the operand to ` STYLEREF 1 ` only in newly created default
chapter headers. Here 1 means the built-in heading level. Never substitute
an internal style ID for a style name. A custom style needs a separate
control with an unambiguous display name.

The switch rejects a school specification, automatic field updates,
linked styles, external relationships, other dynamic stories outside
the supported PAGE footers, protection and revisions. The
`operand_control` receipt binds the old and new bytes for each changed
part. Recheck the actual styles in each downloaded revision.

A level operand can fix an undefined style in printed headers while the
editor still displays the old chapter name. A saved copy can even store
the last title in both chapters. Test an actual title edit and compare
each chapter in the live view, the saved file, Print, Export and the
reopened editor. Keep every unresolved or contradictory observation.
This experiment leaves all release gates in force.

## What is preserved

- Original front matter sections, content and anchors are immutable; active
  front dynamic header rules with unproven scope hold.
- New chapter boundaries use the existing adjacent direct paragraph as the
  next-page section break host, replacing only the already explicit
  pageBreakBefore. Odd/even/continuous boundaries, active first-page story,
  non-single-column geometry, unsafe preceding paragraph, revisions, inherited
  break properties and section-sensitive note numbering hold.
- First body restart is retained; subsequent new sections continue numbering.
  Footer PAGE stories and original settings, styles, images, formula OOXML,
  bibliography, existing headers, and all other preexisting package members
  are byte-preserved except document XML, its relationship table, and content
  types. The document XML is reverse-audited before output to prove all
  other paragraphs, TOC fields and bookmarks are unchanged.
- Odd/even-page usage remains unchanged. When active, an explicit plain static
  even header is reused by reference. Equivalent dynamic even/odd variants get
  independent dynamic caches. A missing, differently resolved, or unsupported
  active variant holds. Existing first-page policies on front matter are not
  changed; active first-page body variants are currently unsupported.
- Header result text is sourced from the uniquely identified body chapter
  paragraph and inserted into a new header part preserving its instruction,
  formatting nodes, and fields. No existing header part is overwritten.

## Required acceptance after candidate creation

1. Download and bind exactly this candidate. Recompile and independently audit
   the original school/SectionPlan rules on the new topology. Missing/ambiguous
   provenance still holds. A structural preparation result is not a native
   or release receipt.
2. Check all pages natively in both required editors; verify original pages,
   chapter continuation and parity, front matter, running heads and logical
   footers. Check actual body title links, numeric links and all figure/table/
   formula controls. Test an anonymous dynamic chapter-title edit, field
   refresh and re-open separately; if Web still needs per-section caches
   manually updated, disclose that limitation and keep the applicable gate HOLD.
3. Run a native whole-table TOC refresh and save/reopen independently. In
   particular compare each rendered directory folio with the target's printed
   footer, not the physical page index. Verify both title and numeric
   links. The generated candidate deliberately does not change any TOC
   cache or refresh logic. If the native editor regenerates incorrect folios
   despite unchanged logical footer settings, do not freeze/lock the TOC or
   alter the school's numbering scheme simply to hide the discrepancy.
4. Require the existing both-native evidence gate; never convert a local
   LibreOffice comparison, structural receipt, or partial webpage screenshot
   to a release PASS.

The receipt always keeps `native_verified=false`,
`submission_ready=false`, and `toc_repair=false`.
