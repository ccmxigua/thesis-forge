# Read-only TOC terminating-control alias diagnostic

The strict release classifier rejects ambiguous duplicate style definitions.
This diagnostic does **not** change that classifier, and never edits the
source style table or declares a native PASS.

Some WPS web whole-table refreshes preserve a distinct custom paragraph
style with the same normalized row style label as the real visible TOC
rows but used only by the empty outer-field terminating paragraph. Under
this narrow read-only proof:

* There is exactly one complete outer TOC and one such duplicate name group.
* The primary style has only visible result-row references wholly inside
  that TOC; the custom alias is used exactly once by its end control.
  No other story, dependency or style references use either identity.
* The end paragraph has exactly pPr, the dedicated outer field end run,
  and a matching _GoBack end, with no visible text or other content.
  Optional right-dot tab must equal the section's actual right text edge.
* The sole _GoBack starts immediately before the outer field begins,
  terminates immediately after its end, has no independent consumer (even
  split instruction runs or case alias), and is unambiguous. Any other
  bookmark overlapping this entire outer TOC range is HOLD.
* Only the documented bounded alias metadata/spacing/font properties are
  recognized; paragraph spacing is either absent or exactly the observed
  after=200, line=276, lineRule=auto tuple. Inheritance, numbering,
  visibility ambiguity or unknown
  protection/OPC relationships remain HOLD.

A transient style-table copy, used only in memory, verifies that removing
the one alias definition would not hide other ambiguity. Neither a DOCX
nor replacement style is produced. The original strict classifier must
still reject the source. The alias may affect paragraph spacing/pagination;
this diagnostic proves only the visible-row classification and non-visible
field-control identity, not layout equivalence.

    python3 -B scripts/toc_end_control_alias_diagnostic.py saved-copy.docx

empty_end_alias_proved_diagnostic_only (exit 0) is a research observation,
not a repair or gate pass. HOLD (exit 2) means insufficient proof.
Do not remove style metadata, renumber pages, or infer correct native TOC
folio/click/geometry evidence. These remain separate strict gates.
