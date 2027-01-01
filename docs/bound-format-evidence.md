# Inspecting a saved thesis before native review

Use the original rule document, the matching blank template and a caller-approved
input. Keep a hash of each one. Keep source, review draft, refreshed documents
and each export in separate records.

## Fixed regions

Use the region graph and assembly executor for official fixed regions. A
metadata binding identifies a single plain paragraph. Check its prefix, visible
runs, whitespace and type sizes after assembly. A retained label or dash can
have a different size from the value that follows it. An ambiguous split,
hidden content, a field or a competing blank style can block the binding. A
single continuous underline can locate a uniform value area among blank
margins. The executor leaves the original run properties in place. Supply
a better source mapping before trying again. Do not trim the template to make
an oversized value fit.

The optional `chinese_year_month` transform accepts an ISO year and month.
It uses the zero spelling of that binding's source year. For a year containing
zero, a source with no clear spelling needs review. Literal strings stay
literal. Any additional size or calendar correction requires its own evidence.
Keep original protection markers intact. The settings writer stops when it
finds a document or write protection marker, including inactive declarations.

## Directory and body

Review the local subject and the exact written spans in the extraction ledger.
An outline value mentioning body text does not transfer a directory title's
spacing to the body. Level-specific fonts and indentation need individual
support. An isolated level question may remain open in the rule-only result
while a narrower source-bound contract has independent corroboration.
The same rule applies to a paper size with a parenthesized directory exception.
Only the complete, verified source can jointly supply the dimensions, body
spacing, directory title spacing and entry spacing.

Keep subject changes within the source visible to the reviewer. A page header
that starts at an abstract can have its own language-specific fonts. An odd or
even page limit cannot become a global style. A main title and subtitle with
different properties, the text below a heading and a local signature at the
end of a paragraph can each require a separate target.

For each saved draft, read the following together.

- `toc-style-application.json` records level authority, the saved definitions
  and any direct formatting conflicts. A source conflict leaves the cache
  unverified even if its spacing happens to match.
- `role-instance-targets.json` binds the exact field interval and each row.
  The supported path uses one complete, ordinary, linked table of contents,
  ordered outline headings and matching nested links and page references.
  Both the source heading and displayed result need unambiguous, visible
  character runs, including inherited styles. Hidden text, broken references
  and unsupported display modes leave the saved result unverified.
  Missing, unsupported and stale structures can remain unverified. Paragraph
  tab stops and the visible tab between title and folio have distinct roles.
- `visible-instance-format.json` separates the title and all visible rows.
  The plain title needs visible letters or numbers. Whitespace and partially
  hidden or revised titles leave its own observations unverified.
  Inspect the level, target and raw sources of `line` and `lineRule` per row.
  The cascade resolves the two attributes before conversion. A value of 360
  means 1.5 lines with `auto` and 18 pt with `exact`. A fixed 20 pt body
  setting uses 400 with `exact`. A preset comparison needs matching units
  and the same measured value on the same target. Conflicting declarations
  along a duplicated default-property path leave the measurement unverified.

## Submission audit

Read `evidence.saved_toc` for a separate count of rows in the final saved
field. It requires the linked range, outline targets and visible text.
A style identifier alone provides no count. An unsupported range reports
a null count and a warning. A bound count says nothing about applied
formatting, native refresh, pagination or live links.

For a suspected placeholder, `story_text_span` gives zero-based Unicode
offsets in the matching story's scanned text. Paragraphs are separated by
one newline. The ending offset is exclusive. Inspect the text in context.
A match in narrative text still holds the submission gate.

## Header sources

Run the read-only diagnostic on the exact file.

```sh
python3 scripts/native_source_cache_diagnostic.py path/to/anonymous.docx
```

Read the strict source issue, required style identity, empty sources and
per-section header slots separately. A neutral leading blank can be skipped
only in a cache lookup. A paragraph carrying section properties ends its own
section, even when blank. The final section ends at the body properties.
Default, even and first-page headers retain separate inheritance paths.

A cache match proves no physical page or live update. Check continuous
sections, chapter transitions, first and even pages, field refresh, fonts,
cover fit and link destinations in each approved native editor. Verify each
export mode and reader independently. A review draft never grants sign-off.

## Portable copies

The distribution excludes four one-off, machine-bound maintenance patches.
The original source repository still contains them for historical reference.
The same registered commands are available. The regression test builds a
fresh archive and inspects the distributed scripts without importing them.

## References

- [Section properties](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.sectionproperties?view=openxml-3.0.1)
- [Header references](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.headerreference?view=openxml-3.0.1)
- [Line spacing units](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.spacingbetweenlines.line?view=openxml-3.0.1)
