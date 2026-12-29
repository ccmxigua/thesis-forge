# Preflight shared automatic TOC and independent bookmarks

A native WPS whole-table rebuild may replace its current TOC bookmark names.
If an independently used HYPERLINK/PAGEREF uses the same name, it can become
dangling despite previously correct navigation. In one controlled anonymous
WPS A/B experiment, two previously working independent controls stopped
after native whole-table update and reopen when sharing names, but stayed
working when only the automatic TOC operands were assigned separate names.
Five standalone references remained bound in the separated case and
disappeared in the shared case. This is reproducible evidence for the tested
shape, not a universal capability claim about WPS, Word, or a real manuscript.

The direct TOC materializer already allocates dedicated automatic targets.
For existing/imported DOCX and repair routes that may reuse an existing
target, **check shared target names before the requested native whole-table
refresh**. Do not loosen the existing navigation transaction or native
release gates. Use the following bounded preflight when its scope is
supported:

```shell
python3 -B scripts/pre_native_toc_anchor_separation.py SOURCE.docx \
  --source-sha256 EXACT_SHA256 --inventory-only
```

The complete reference inventory (including non-TOC REF/NOTEREF/markup and
other-story consumers) must be valid. `shared_targets_found` describes the
exact shared names and their independently bound consumer counts;
`not_applicable_no_shared_targets` means this **supported** structure has no
shared targets. An unknown, malformed, alias, any unbound literal bookmark consumer,
unsupported other-story consumer, or unproved body/TOC shape is `hold`;
it cannot be interpreted as absence of shared names. Inventory never writes
a candidate or changes the source.

A supported source can contain chapter headers whose STYLEREF operand
selects a style. This preflight records their part names in
`style_reference_headers`. It accepts one complex field in a single
paragraph of a local, relationship-bound header. The instruction must
contain one literal heading level from 1 through 9 in one instruction run.
The style must resolve uniquely and the result must be visible, nonempty
and structurally unambiguous. Additional switches, named operands, mixed
or nested fields, uncertain controls and other stories hold. The part list
includes stored headers and makes no claim about which page displays them.

The style field still copies text. The limited proof allows the bookmark
preflight to distinguish it from a bookmark consumer while requiring every
header part and all source text to remain unchanged. Other reference
inventory callers keep their existing scope. A content-control TOC still
falls outside this paragraph-only write operation even when the separate
[saved comparison](word-web-post-native-cache-candidates.md#separate-saved-title-changes-from-folio-changes)
can observe its results.

After the owner authorizes an isolated candidate, use the same SHA and a
new destination:

```shell
python3 -B scripts/pre_native_toc_anchor_separation.py SOURCE.docx \
  --source-sha256 EXACT_SHA256 --destination CANDIDATE.docx
```

Initial writable shape is deliberately narrow: one whole automatic nested
HYPERLINK/PAGEREF TOC, paragraph-only body, unique complete plain single-run
body targets, supported main-body standalone HYPERLINK/PAGEREF and strictly
literal complex REF fields to complete existing plain-run bookmark ranges.
For repeated title text, the source-first route requires that every exact
occurrence itself has an explicit distinct TOC target bookmark and heading
outline, in mutually different declared sections. Each row is bound by its
own bookmark range and precise paragraph/section, never by text matching.
The earlier cross-version recovery proof still requires unique title text;
this mode is scoped only to source-first prevention. Other shared consumer
classes (including NOTEREF, uncertain REF or non-main-story fields),
independent consumers of bookmarks in or across the actual TOC cache range
(e.g. _GoBack), and independent names using conventional automatic prefixes
(_Toc, _TfToc, TF_TOC_) remain HOLD pending distinct native evidence.
Ambiguous text/ranges/visibility or unsupported glyphs/objects HOLD.
The canonical actual OPC relationship/content-type and security checks of
[post-refresh bookmark recovery](post-native-bookmark-recovery.md) apply,
not a filename-only settings lookup. A confirmed exact inactive marker is
preserved byte-for-byte; actual enabled or unknown protection is not edited.

The preventive operation does not create or rename independent references.
It allocates deterministic new automatic-only names and noncolliding numeric
IDs at the exact target boundary. It changes just the two corresponding
nested TOC operand instructions (preserving quotes and all other bytes) per
shared anchor. Existing bookmark IDs/names/coverage, independent references
and result caches, all text, the automatic field structure, numbering and
other package parts including settings stay exactly unchanged. The raw XML
inverse must reproduce the input byte-for-byte. The serialized candidate is
re-parsed: no remaining shared target, exactly two automatic consumers of
each new name, and every original independent consumer still bound to the
same target hash/section. If no shared names are present, no new file is
produced.

In the preventive receipt, both `shared_targets` and `bookmark_pairs_added`
identify the original independent name as `old_anchor` and the new automatic
name as `new_toc_anchor`. Each `new_id` belongs to that new automatic name
in the re-opened output XML. A mismatch with the inserted markers stops the
write. Older preventive receipts can show the opposite direction in
`bookmark_pairs_added`. For those receipts, recheck the source, the
plan in `shared_targets` and the actual output XML before using the mapping.
This change does not reinterpret post-refresh recovery receipts.

An isolated candidate's successful status is
`candidate_requires_native_review` (exit 0); HOLD has exit 2 and no output.
All native verification, native refresh, authenticated observer and
submission flags remain false. This cannot replace actual same-revision
native testing: open/save/reopen the candidate, click each independent
reference, perform actual native whole-table update, close/reopen the same
object, verify all independent links and exact saved result/printed pages.
Use separate before/after standard downloads and native PDF evidence. Do not
infer a complete native TOC pass from independent navigation, export, or a
single fixture. Numeric-center TOC navigation, correctly refreshed Word
logical folios, live headers and school constraints remain separate gates.
