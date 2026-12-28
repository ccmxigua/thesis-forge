# Read-only TOC paragraph-start destination diagnostic

Use only after obtaining a corresponding saved DOCX and PDF through the
supported native workflow or an explicitly labeled synthetic control. Retain
standard-download hashes, native application/version and export-mode evidence,
and actual editor click observations separately. A caller-supplied hash binds
bytes; it does **not** authenticate native production or a native observer.

If `audit_toc_folios` reports only `toc_pdf_goto_target_unresolved`, an exact
PDF destination may lie in the blank leading space before the first structural
heading on its page. PDF `/XYZ` specifies a physical view location, not an
embedded semantic identity; a generic page-start destination can be physically
indistinguishable from a paragraph anchor. Do not weaken the strict classifier
or infer that the automatic directory, editor links or dynamic fields work.

With the original hashes already independently captured, run the formal,
read-only entry point in the pinned Skill environment:

```sh
python scripts/toc_paragraph_start_diagnostic.py \
  --docx SAVED.docx --pdf NATIVE.pdf \
  --docx-sha256 EXPECTED_DOCX_SHA256 --pdf-sha256 EXPECTED_PDF_SHA256
```

No artifact is modified. Use ordinary absolute or relative regular-file paths
without traversal (`..`) components. On an actual macOS host, the exact
root-owned system aliases `/var` → `/private/var` and `/tmp` → `/private/tmp`
are explicitly recognized and checked, including the canonical destination
directory's ownership and mode. This permits standard macOS temporary paths
without accepting arbitrary user-created symlinks or other system aliases.
Unsupported POSIX descriptor/path capabilities, symlink components (including
the file itself), pseudo-device paths and traversal components HOLD.

The diagnostic opens each path component without following symlinks, retains
its original regular-file descriptor, verifies its size/identity and exact
SHA, and gives the unchanged strict audit only the pinned descriptors. Before
returning it reopens the original authorized names and requires matching
canonical path, alias, directory/file identities and raw bytes. An observed
before/after identity mismatch or redirect remains HOLD even if the replacement
has the same content. A transient name change that is fully restored between
observations cannot be guaranteed detectable; the retained descriptor ensures
that such name switching does not change the artifact read by the strict audit.
No arbitrary input symlink is followed to obtain a target. The strict audit
retains its original finding codes. An already verified strict text-box
comparison is labeled `strict_text_box_only`, not a paragraph-start finding.

The narrow extra observation requires all of the following:

- Already-bound unique source bookmark, distinct physical target and full
  visible heading; one literal body paragraph and one full-source binding.
- Explicit source `pageBreakBefore`, supported direct paragraph properties,
  a resolved non-indented heading style with bounded declared positive
  spacing before (at most 36 pt), standard body geometry and a single column.
  Unknown style/section geometry, repeated source title (including the strict
  compact-text equivalence), unsupported bookmark-range attributes, or hidden
  text HOLD. Only the bounded supported theme-font declaration subset is
  considered; complex-script/RTL declarations, abnormal size, unknown run
  properties and other inherited ambiguity HOLD.
- Resolve the supported source size and declared RGB through the same style
  chain. A theme accent is accepted only under its identity mapping and an
  exact internal direct sRGB base. The optional supported shade uses HSL
  luminance as described in [Microsoft's Word compatibility notes for color](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/8229a077-7fc8-4fba-96cc-c77b6a4fc768);
  the derived RGB must agree with the declared cached value within one channel
  step of rounding. Other transforms/mappings are unsupported. Every observed
  heading trace fragment must agree with that declared RGB (one channel step)
  and size (0.25 pt). This is not a proof of font-family/theme-renderer identity.
- One complete internal row annotation; raw PDF direct `/Dest` numeric
  `/XYZ` page reference and operand values agree with the observed GoTo in a
  second parser, including an indirect annotation array if used. Conflicting
  actions, named destinations, null/viewport defaults, foreign link types,
  duplicate annotations and incomplete/extraneous source coverage HOLD. The
  annotation must stay inside the physical source page and supported body
  band, cover the complete row and have bounded vertical extension relative
  to its measured height; a giant sheet- or margin-spanning rectangle HOLD.
- The destination must be at the section's body-top bound (0.1 pt tolerance)
  and within 3 pt of the left body boundary; the whole visible target heading
  is a single full horizontal first body line at that boundary. Its leading
  gap is positive, no higher than the declared space before and at most 24 pt.
  A target annotation, another line, drawn or hidden object, or paint in the
  gap HOLD. The gap's rendered 2× RGB pixels must all be white; visible target
  glyph ink and paint ordering are checked independently.
- Printed and cached TOC folios match the exact single visible target footer;
  all directory rows, source links, scopes and section ordering remain bound.
  A correct footer by itself is never a successful link test.

`paragraph_start_consistent_diagnostic_only` means this local geometry is
consistent with the narrowly supported paragraph-start representation. It is
**not** an equivalent semantic-target proof or a native acceptance verdict.
`strict_status` remains `hold` and `strict_findings` remains the original
failure. Unresolved inputs return `hold` (exit 2), with no positive rows.
All outcomes explicitly have `diagnostic_only=true`, `native_verified=false`,
`native_observer_authenticated=false`, and `submission_ready=false`.

Retain this diagnostic alongside the original native evidence for independent
inspection; never import it as a native result, change the strict release gate,
rewrite the original PDF, or infer a page offset. If the origin, corresponding
save, actual click, field refresh, or semantic target remains unproven, keep
that criterion HOLD and report exactly what was observed.
