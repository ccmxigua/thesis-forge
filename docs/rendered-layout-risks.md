# Inspect pre-directory pagination and link edges

Use the optional `--layout-risks` mode on owner-authorized local evidence.
It keeps the previous saved-TOC and PDF reports intact and adds
`after.pdf_observations.layout_risks`. Supply pinned, separate regular
files and absolute paths. The independent DOCX taken after PDF creation
must have the same bytes as AFTER. The bounds are measured PDF points from
the top edge for this render. Use `print` or `export` for the actual route.

~~~sh
python3 scripts/native_toc_cache_diagnostic.py "$BEFORE" "$AFTER" \
    --before-sha256 "$BEFORE_SHA" --after-sha256 "$AFTER_SHA" \
    --after-pdf "$PDF" --after-pdf-sha256 "$PDF_SHA" \
    --post-pdf-docx "$POST" --pdf-origin "$ORIGIN" \
    --pdf-body-y-pt "$TOP" "$BOTTOM" --layout-risks
~~~

The command holds file identities and checks them again after observation.
The extra mode requires the supported saved directory scope and the v2 local
body-link scope. Preserve HOLD if either scope fails. Use the
[standalone inventory](standalone-markup-readback.md) separately for local
links in documents whose directory representation is outside the PDF
comparison. Keep all reports private. Existing parent reports can contain
saved titles, fields and bookmark names.

## Interpret the measurements

- `prefix` covers top-level material before the directory field. Direct page
  breaks, section boundaries, tables and other containers delimit comparison
  groups. They make no assertion about how many pages a group should occupy.
  Review `blank_paragraphs_before`, the directly observed page of a trailing
  field, and individual table rows. A cached break count does not assign a page.
  A positive span records literals observed on distinct sheets. One measured
  sheet with incomplete observations gives an unknown span.
- `directory` keeps each overlapping annotation and each title or folio
  character separate. `body` binds the complete source line to a saved
  HYPERLINK or PAGEREF result. The destination comparison uses a full-paragraph
  bookmark and a unique literal target in the measured body band. Two targets
  on one page can have different rectangles. A different point on the same
  page deserves review. Native applications can also use paragraph-start
  coordinates, so this category alone cannot establish a broken link.
- `min_clearances_pt` is the smallest signed distance from each text extraction
  box to the four edges of one annotation. A negative value means some part
  of that nominal box protrudes. `center_only_indices` marks one-based
  non-space characters with an inside center and a protruding box.
  Separate annotations keep separate destinations. No union, guessed tolerance
  or minimum clickable width is used.
- Font identifiers hash the exact PDF span face name after removing a standard
  six-uppercase-letter subset prefix. Point sizes come from the same spans.
  A matching name cannot establish resource identity or installed coverage.

An exact horizontal line and visible-ink checks are required for the source
positions. Wrapped lines, duplicate strings, missing text, unsuitable controls
and unresolved target ranges can leave observations open. The command never
shrinks text, deletes blank lines, adjusts a grid, edits a link, exports a
document, or drives a reader. Glyph outlines, editor click behavior, PDF reader
behavior, the original renderer, same-revision provenance, layout compliance
and sign-off all require independent evidence.

~~~sh
python3 -m pytest -q tests/test_rendered_layout_risks.py \
    tests/test_native_print_inventory.py tests/test_native_toc_pdf_diagnostic.py
~~~
