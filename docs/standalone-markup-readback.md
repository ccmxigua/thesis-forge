# Read local body links after a native save

This optional read-only diagnostic compares two separate saved DOCX files.
It can report when a local HYPERLINK field becomes a direct w:hyperlink element.
Existing callers of --standalone-targets-only keep the field-only v1 inventory.

Use regular files, independent SHA-256 values and absolute paths without
parent traversal or symbolic links.

~~~sh
python3 scripts/native_toc_cache_diagnostic.py "$BEFORE" "$AFTER" \
    --before-sha256 "$BEFORE_SHA" --after-sha256 "$AFTER_SHA" \
    --standalone-targets-only --include-local-markup
~~~

The v2 report reads held snapshots. It checks literal body paragraphs and
excludes local markup inside the result of a complete top-level TOC.
A cached break in a participating text run must be empty, occur once at
most and be followed by literal text. Formatting properties cannot contain
a pagination token. Formatting controls and combining marks alone cannot
supply the literal result or bookmark range.
A local bookmark name can appear in the output. Cache text is represented
by its hash and length. Keep the result private.

## Interpretation

- Inspect reference statuses on both sides first. Unbound references
  are omitted from bound-group counts. The affected anchors still appear
  in the per-side inventory.
- A bound group uses the opcode, literal anchor, result hash, target
  paragraph and range hashes, offset in Unicode characters within the
  paragraph, full-range flag, section, and the PAGEREF hyperlink switch.
- different_bound_groups lists groups whose counts changed.
  representation_changes requires equal counts with different XML forms.
  A page-number change can change a result hash even when the target is correct.
- No positional consumer pairing is attempted. Changes to source order,
  styling, target position within the same section or semantics may escape
  this comparison. A partial bookmark remains explicitly marked partial.
  An empty diff is never proof of correct labeling, clickability or layout.

Unsupported field shapes, mixed local and external hyperlinks, hidden content
in participating paragraphs, duplicate literal target paragraphs in one
section, empty target ranges, edited or aliased inputs, or uncertain scope
return hold with exit 2. External-only links are ignored. Detailed results for
unresolved names may appear in a diagnostic_only inventory. Exit 0 means a
report was generated. It confers no native, pagination, approval, sign-off
or release status and does not relax any existing gate.

## Reproduce with synthetic fixtures

~~~sh
python3 -m pytest -q tests/test_standalone_markup_readback.py \
    tests/test_native_toc_cache_diagnostic.py tests/test_native_toc_folio_gate.py \
    tests/test_pre_native_persistent_heading_refs.py
~~~
