# Reviewed external standard evidence
The written requirements and official template remain authoritative for their
actual program, cohort and scope. An independently reviewed national standard
catalogue observation does not establish school adoption, and a date alone
does not authorize a new CSL. When declared bibliography editions conflict,
the deterministic reconciler records a typed, non-convertible pending question
and blocks generation, not merely submission. A reference-list example that
mentions another standard is not automatically a normative instruction.

A numbered list can also contain school requirements. A leading `[1]`,
`【1】` or equivalent full-width digits do not suppress a direct, dated
bibliography instruction. The reconciliation record keeps the original
number, text, evidence and source role. Numbered references with an author,
a publication-type suffix or title prose remain observations. Verify other
wording during semantic review. A numbered rule can hold generation for an
edition conflict. It does not independently authorize an unattended 2025
render or change the school edition.

Optional: `current_session.py run ... --style-template <actual-template.docx>
--external-standard-evidence <exact-reviewed-html-file>`. The file must remain
outside the run directory and match a release-reviewed digest and byte length.
The current registry includes one public SAMR catalogue HTML snapshot for
GB/T 7714-2025; this is not the full standard, a school policy, or certification
of school compliance. The registry is packaged, included in the runtime
fingerprint, and not caller-editable through the CLI. Unknown bytes, missing or
invalid metadata, conflicting identities and changed bindings fail closed.
A new snapshot or source family requires independent review and a new normal
release. No automated search, download, update, selection of CSL, or school
adoption inference occurs. The external input is optional; omission preserves
the ordinary written/template workflow and cannot remove an already-bound
external source from a retained run.

The complete bound record stays in the extraction, request, reconciliation,
session and execution receipts. Compact host model packets expose only the
semantic observation, without the file path or trusted digests. Both external
file bytes and the registry binding must survive prepare/resume and durable
checkpoint protection. A changed external source requires a new controlled
review, never replacement of an existing receipt.

Do not map raw BibTeX `number` to article number: Pandoc maps a journal article's
`number` to issue and may omit `eid`. Preserve source fields and qualify an
unverified identifier as a separate issue. The optional external observation
does not change bibliography conversion or release criteria. Native Word/WPS
visual acceptance remains separate.

## Dated article identifiers in an external database

Leave the 2015 numeric style in place by default. The host may opt in only
after checking the actual school rule and template for the program in scope.
Use the explicit 2025 numeric option below for page-less journal articles
only. The preparation step requires a direct, affirmative 2025 rule in a
written DOCX source. A conflicting 2015 instruction, an example, a suggested
or undecided edition, a negative rule or wording outside the supported scope
needs review before conversion. A catalogue observation cannot resolve that
choice. The preflight checks the rule, its containing section and parent
headings. A school rule can still conflict when it identifies a bibliography
edition without repeating the catalogue number. Check the written rules and
template, including headings, table rows, headers and footers. An explicit
withdrawal of the reference rule or a notice that the entire document is a
draft can span sections. These checks can stop a run. They cannot establish
adoption. A dated standard title such as 《信息与文献 参考文献著录规则》（2015）
or a revision date attached to a national standard can still conflict.
An abbreviated correction beside a dated instruction stays in the same
section. A new heading for paper sizes or cover design ends that context.
Publication and enrolment years alone do not establish a conflicting edition.
A separate label such as 三、参考文献著录要求 can bind an edition on a
following line in the same body, header, footer or table cell. Check
numbered and plain subject boundaries. In a grid of school rules, compare
the edition in the matching reference row or column. A conflicting date
in an ambiguous merged grid requires review before conversion. Dates for
cover design and ordinary publication years must stay separate. These
layout checks can veto unattended rendering. They do not authorize an
edition on their own. Unrecognized wording and the final interpretation
of school rules still require semantic review.
Without paragraph heading styles the entire passage is reviewed as one section. An example, draft, withdrawal or limit on applicability in
that context holds unattended conversion for review. Explicitly hidden,
struck out or white text cannot supply the rule. Check the document
defaults and the default character and paragraph styles as well as named
styles and their ancestors. Unresolved or conflicting style links and tracked
formatting in a directive require review. These checks conservatively flag
explicit white RGB values even when the background or an override might
change visibility. Actual appearance still needs the native review. A conflicting date or an unaccounted marker
inside a table, content control or other story requires review. A hidden rule,
prohibition, example or withdrawal cannot authorize this conversion. Regular
semantic review and native gates still apply.

Work on a private case copy. Put the original database, the unmodified pinned
CSL and the overlay under the approved TeX source root. The optional database
and style paths in this mode are relative to the overlay. Use a separate
source-evidence contract with the exact approved media and audits. For the
anonymous no-media case the contract is
`{"schema":"thesis-source-evidence-input/v1","figures":[],"audits":[]}`.
Use an overlay like this one.

    bibliography:
      citation_format: numeric
      article_number_edition: "GB/T 7714-2025"
      database_file: references.bib
      csl_file: china-national-standard-gb-t-7714-2025-numeric.csl

Use the ordinary prepared campaign and current host task identifier.

    python scripts/current_session.py run WRITTEN.docx CASE/main.tex \
      --style-template OFFICIAL.docx --work-dir NEW-RUN --campaign CAMPAIGN \
      --author-task-id CURRENT-TASK-ID --tex-overlay CASE/render.yaml \
      --source-evidence-contract CASE/source-selection.json

The lower-level conversion command operates on the same private case inputs
and requires a fresh output and manifest. It is useful for synthetic probes
and has no authority to declare a school edition.

If conversion stops, the failed pipeline manifest records the step and
its original diagnostic. The current-session summary carries specific
review reasons for known cases, including unresolved issues, incomplete
pagination and XDATA conflicts. Unrecognized tool output stays in the
private step log. Review the original source before retrying in a new run.

    bash convert.sh CASE/main.tex OUT/converted.docx --config CASE/render.yaml \
      --manifest OUT/conversion.json
    python scripts/validate_artifact.py OUT/converted.docx --source CASE/main.tex \
      --config CASE/render.yaml --manifest OUT/conversion.json --out OUT/validation.json

The 2025 numeric CSL is the unchanged [upstream style](https://github.com/citation-style-language/styles/blob/995f064bd45846c000080286186d81d0b97c96cc/china-national-standard-gb-t-7714-2025-numeric.csl)
by Zeping Lee, licensed under CC BY-SA 3.0 as recorded in its metadata.
The verified SHA-256 is `3b5ab6249ce23b57954c9a4a67e0df422d8759b0573cae7e7de2f2ef94895faf`.
An updated style requires fresh review and regression tests.

* CSL JSON accepts an explicit `article-number`. BibTeX and BibLaTeX
  additionally support `eid` and `articleno` in a native BibTeX snapshot.
  Original pages take precedence. Never guess an identifier from an issue,
  volume, DOI or arbitrary number. The controlled display copy alone sets
  the style's literal `number` fallback to a proven identifier when the
  page is missing. Using the page variable can expand `124-8` into `124-128`.
  An issue lost during import, a conflicting alias and partial pagination hold.
  In a journal entry the native reader flags common lookalikes such as
  `article_number`, `articlenumber`, `article-no`, `article_no`, `page` and
  variants of `page-first`. Resolve these in the bibliography before retrying.
  BibTeX uses `pages`. CSL JSON uses `page`, with optional `page-first`.
  This check covers those keys only. It cannot validate arbitrary custom fields.
* Mixed BibTeX and BibLaTeX databases can include `@thesis`, `@report`
  and `@patent` alongside journal articles. Compare the native entry type
  and original document number with the imported record. Keep the
  source files unchanged. The optional
  `bibtex.non_journal_sources` list records their source IDs, types and
  document numbers before inline precedence. It does not certify metadata
  completeness or prove which records were cited.
  A lost number, an ambiguous article field or issue on those types, or a
  missing patent number holds. The pinned CSL favors a patent's
  `call-number`, which Pandoc can read from `library`. A competing value
  needs review. A non-journal EID in this subset also needs review even
  when the underlying format allows it. Never put a report or patent number
  in a journal's article identifier field.
* In those mixed databases, the `.bibtex` reader can drop a literal
  `location` on a thesis, report or book. Restore a missing `publisher-place`
  on the display copy only when native BibTeX reads the location, the
  BibLaTeX reader returns the identical ID set and its matching entry
  differs only by that exact place. An ambiguous location, a conflicting
  address or an additional difference in that entry requires review.
  The check leaves an existing imported place alone. It makes no inference
  about patent geography or a different record with the same inline ID.
  `bibtex.publisher_place_checks` binds the source type, field and hashes
  of the place and confirmation row. `publisher_place_output` distinguishes
  uncited and inline entries from an actual match after the type marker in
  the saved DOCX reference. Review other metadata separately.
* Require exact agreement on IDs and source fields. A single EID-only XDATA
  parent may be resolved with a separate, warning-free Biber datamodel check.
  Conflicting child IDs, multiple bases, ambiguous inheritance and unverified
  parent fields hold. Biber 2.24 in both document and tool mode gave the
  parent EID for a conflicting child in the synthetic control. Keep the
  conflict on hold regardless of field order or tool version.
  [Biber 2.23 introduced `--dieonwarning`](https://github.com/plk/biber/blob/950d265f9b5d7a2b8e315125e1d5123e2a05fb9f/Changes#L8-L13).
  Check that option with the same flags used for resolution before submitting
  the database. A datamodel error switch alone can miss warning-only losses.
* Pandoc controls [inline reference priority](https://pandoc.org/MANUAL.html#specifying-bibliographic-data).
  Never merge inline records into the external database. If an inline record
  needs its own identifier projection, pause. Duplicate inline IDs, duplicate
  configuration keys, mixed manual bibliographies, unresolved citations and
  Pandoc warnings hold in this opt-in mode. A blank page or an isolated
  page-first value also requires review for inline and external entries.
  A string containing zero-width controls, encoded spaces or unsupported
  markup is not a verified locator. A missing page may use an explicit
  identifier, while unreadable pagination needs separate review.
* Bind one literal TeX database declaration to the selected external database.
  Supported forms include `\addbibresource{refs.bib}` and `\bibliography{refs}`.
  The path is relative to the main TeX file. The converter examines the
  expanded source tree with comments and code protected. A competing database,
  filename macro, option or multiple declarations require review. Without
  a declaration the overlay supplies the database. The conversion manifest
  records the original declaration, resolved path and database digest.
* The conversion manifest distinguishes external candidates, records absent
  from the emitted bibliography, inline precedence and actual matched DOCX
  bookmark paragraphs. It binds the original database, CSL, overlay, metadata
  and exact TeX and AUX graph. Verify the projection receipt digest and
  the locator following the journal marker in each saved reference. For the
  pinned style, check the exact identifier after the full-width colon at the
  end of the publication block. Combine text split across Word runs and
  exclude hyperlink text from the match. A title, journal name, URL, DOI or
  longer token containing the expected text cannot substitute for a missing
  locator. Preserve the source spelling in `external_candidates`. Pandoc can
  render both `e10` and `e10.` as `e10.` because the final period can do
  double duty. The printed text alone cannot distinguish those sources.
  Keep the original inputs available for review, reuse and durable checkpoint
  verification. This check does not certify the rest of the reference, the
  link destinations, PDF rendering or native editor behavior.
* Keep conversion paths in private receipts. `convert.sh` writes the full
  semantic record and gives Pandoc a separate rendering view. This view
  excludes the generated source path and the overlay provenance block.
  The configuration view omits the resolved config path. A final Lua filter
  removes the bibliography and CSL metadata after citeproc consumes them.
  Check custom properties in both the raw and postprocessed DOCX when
  reviewing a change in Pandoc behavior. These measures cover the four
  generated path properties only. Explicit metadata, text, links, images,
  references and private manifests still require a separate privacy review.
