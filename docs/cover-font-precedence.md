# Generated cover roles and saved font declarations

The formal format-spec path passes its filtered role properties to the linear
cover compiler. Source trust, display policies and placeholders remain in the
compiled cover contract. A fixed-region cover still requires the official
assembly route. The linear compiler rejects that request before editing the
existing cover or its styles.

## What the compiler applies

- Title roles can set the requested font, size, emphasis, color and paragraph
  properties. A missing title setting retains the previous fallback. Interior
  paragraphs continue to suppress inherited page breaks. An explicit terminal
  break separates a generated cover from the following content.
- A label includes its original delimiter or the delimiter already selected
  by the contract. Labels and values use separate runs when applicable. The
  compiler binds their source intervals when creating the text. A label that
  recurs inside a value cannot change the boundary.
- The label and value may share one paragraph. A paragraph request applies
  when the supplied layouts agree or only one layout is supplied. Conflicting
  layouts still need review. A placeholder cannot establish trusted metadata.
- The role readback uses the saved XML identity, full visible paragraph and
  exact font interval. Check `visible-instance-format.json` for unavailable
  or mixed values. Style existence alone cannot establish rendered appearance.

A prior linear cover is replaceable only when it starts the document, has
a unique matching institution marker, and ends in an isolated page-break run.
The compiler checks contiguous literal paragraphs, permitted styles, field
order and exact label prefixes before retiring any paragraph. Values may
change. Unrecognized styles, extra material, a later body break or an
ambiguous structure stop generation with `cover_ownership_unresolved`.
Inspect `validation-report.json` and the unmodified input. An existing output
stays intact. A separate title with the same style beyond a verified end
remains a live source witness. This check cannot establish who authored
arbitrary text that exactly imitates the generated structure.

A requested East Asian face replaces the competing East Asian theme token.
A requested Latin face covers the existing Latin and complex-script slots
used by this formatter. Every unspecified slot and the script hint survive.
A size-only change preserves all theme slots. Direct active header and footer
requests leave the shared style and inactive stories intact. The output
contains declarations. Installed fonts and exported glyphs require separate
evidence for each renderer.

## Directory style and cached result

Inspect `serialized_audit.saved_result_declarations` in
`toc-style-application.json`. The style definition audit checks exact XML
and built-in identities. The separate result inventory reports directly
declared size, selected font-slot and line-spacing disagreements in actual
field-result paragraphs. It counts text-bearing runs only. It never uses a
cached size to set a school rule or edits a cache.

The comparison covers direct `w:sz`, CJK and ASCII alphanumeric face slots,
and explicit multiple-line spacing. Missing identities, uncertain declarations
and incomplete scopes stay open. Direct cache counts cannot establish
character-style inheritance, physical visibility or what a whole-table
refresh will produce. Recheck the re-opened DOCX and its actual render.

Run the synthetic formal checks with the pinned test dependencies.

~~~sh
python3 -m pytest -q tests/test_cover_role_precedence.py \
    tests/test_saved_result_declarations.py tests/test_generated_cover_break_inheritance.py
~~~
