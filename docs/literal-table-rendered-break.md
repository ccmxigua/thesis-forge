# Empty pagination markers in ordinary table text

The source preflight recognizes a cached pagination token in a narrow subset of
literal table runs during source-first heading reference stabilization.
It never uses cached pagination to count pages or certify layout.

The only additional accepted content shape is an optional validated
w:rPr, then one empty w:lastRenderedPageBreak without attributes, then
one w:t with a lexical base. Whitespace, formatting controls, fillers and
combining marks alone cannot provide that base. A letter with a combining
accent remains eligible. Existing text, namespace, attribute, style, visibility,
property order, grid and field boundary checks still apply. Multiple
markers in separate qualifying runs are permitted. In-run prefixes,
marker-only runs, payloads, extra siblings and other positions stay on
hold. Existing ordinary literal runs without a marker are unaffected.

The original XML is retained, including the marker. The CLI checks the
complete target mapping and exact inverse before publishing an isolated
candidate. No visibility or TOC scope guard is relaxed. Native application
evidence remains necessary. An inventory hold after a native save does
not qualify the file for a second rewrite.

Run the two source-first suites with the existing dependencies in a
clean checkout.

~~~sh
python3 -m pytest -q tests/test_literal_table_rendered_break.py \
    tests/test_pre_native_persistent_heading_refs.py
~~~
