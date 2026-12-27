"""Trace the saved section bindings behind a DOCX header/footer comparison.

A section definition, a relationship, and its target part may each change
independently. A slot describes a stored definition, never a printed page.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import PurePosixPath

from docx.opc.constants import CONTENT_TYPE as CT, RELATIONSHIP_TYPE as RT
from lxml import etree as ET

from native_toc_folio_gate import R, W, flag, need
from word_web_header_candidate import parse

VARIANTS = ("default", "first", "even")
KINDS = {"header": CT.WML_HEADER, "footer": CT.WML_FOOTER}
ATTRIBUTES = ("declared_section", "relationship_id", "part", "sha256", "relationships_sha256",
              "paragraph_id_count", "paragraph_ids_sha256", "markup_without_paragraph_ids_sha256",
              "text_characters", "text_sha256", "field_count", "field_instruction_sha256",
              "field_cache_sha256")


def _switch(parent, key):
    items = list(parent.iter(W + key))
    need(len(items) <= 1 and items == parent.findall(W + key), "section_story_switch_ambiguous")
    if not items:
        return False
    item = items[0]
    need(not len(item) and set(item.attrib).issubset({W + "val"}), "section_story_switch_unresolved")
    return flag(item)


def _check_settings(doc):
    # Resolve the same parts that the comparison reads. Never call doc.settings,
    # which could silently create a relationship absent from the saved package.
    main = [r for r in doc.part.package.rels.values() if r.reltype == RT.OFFICE_DOCUMENT]
    need(len(main) == 1 and not main[0].is_external and main[0].target_part is doc.part
         and str(doc.part.partname) == "/word/document.xml", "section_document_relationship_unresolved")
    links = [r for r in doc.part.rels.values() if r.reltype == RT.SETTINGS]
    need(len(links) == 1 and not links[0].is_external
         and str(links[0].target_part.partname) == "/word/settings.xml"
         and links[0].target_part.content_type == CT.WML_SETTINGS, "section_settings_relationship_unresolved")


def _paragraph_view(content):
    # A local parse of the story only. Keep raw byte hashes and a separate
    # record of every removed value and ordinal. No package bytes are written.
    namespace = "{http://schemas.microsoft.com/office/word/2010/wordml}"
    ids = []
    for ordinal, paragraph in enumerate(content.iter(W + "p"), 1):
        for name in ("paraId", "textId"):
            value = paragraph.attrib.pop(namespace + name, None)
            if value is not None:
                ids.append((ordinal, name, value))
    try:
        view = ET.tostring(content, method="c14n", exclusive=True, with_comments=True)
    except ET.C14NError:
        raise ValueError("section_story_markup_unresolved") from None
    return {"paragraph_id_count": len(ids), "paragraph_ids_sha256": _list_hash(ids),
            "markup_without_paragraph_ids_sha256": sha256(view).hexdigest()}


def _list_hash(values):
    return sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _fingerprint(archive, info):
    name = PurePosixPath(info["part"])
    rels = str(name.parent / "_rels" / (name.name + ".rels"))
    content = parse(archive.read(info["part"]))
    text = "".join(n.text or "" for n in content.iter(W + "t"))

    def fields_hash(key):
        return _list_hash([f[key] for f in info["fields"]])

    return {"part": info["part"], "sha256": info["sha256"], **_paragraph_view(content),
            "relationships_sha256": sha256(archive.read(rels)).hexdigest() if rels in archive.namelist() else None,
            "text_characters": len(text), "text_sha256": sha256(text.encode()).hexdigest(),
            "field_count": len(info["fields"]), "field_instruction_sha256": fields_hash("instruction"),
            "field_cache_sha256": fields_hash("cache")}


def observe_bindings(doc, archive, settings, section_records):
    """Keep an independent definition chain for each same-kind, same-variant slot."""
    _check_settings(doc)
    even = _switch(settings, "evenAndOddHeaders")
    previous, by_part, sections = {}, {}, []
    for section, saved in zip(doc.sections, section_records, strict=True):
        sp = section._sectPr
        first = _switch(sp, "titlePg")
        enabled = {"default": True, "first": first, "even": even}
        slots = {}
        for kind, content_type in KINDS.items():
            key = W + kind + "Reference"
            refs = sp.findall(key)
            need(refs == list(sp.iter(key)), "section_story_reference_indirect")
            # sections() already checks variant uniqueness, relation type,
            # internal targets, story root names and field structure.
            direct = {n.get(W + "type"): n.get(R + "id") for n in refs}
            slots[kind] = {}
            for variant in VARIANTS:
                pair = (kind, variant)
                if variant in direct:
                    rid = direct[variant]
                    part = doc.part.rels[rid].target_part
                    info = saved["stories"][kind][variant]
                    need(part.content_type == content_type, "section_story_content_type_unresolved")
                    if info["part"] not in by_part:
                        by_part[info["part"]] = _fingerprint(archive, info)
                    previous[pair] = {"declared_section": saved["section"], "relationship_id": rid,
                                      **by_part[info["part"]]}
                    binding = "direct"
                else:
                    binding = "inherited" if pair in previous else "absent"
                slots[kind][variant] = {"enabled": enabled[variant], "binding": binding,
                                        **previous.get(pair, dict.fromkeys(ATTRIBUTES))}
        sections.append({"section": saved["section"], "different_first_page": first, "slots": slots})
    return {"protocol": "saved_section_stories_v1", "even_and_odd_headers": even, "sections": sections}


def compare_bindings(a, b):
    """Compare storage by section ordinal only. Do not identify pages or match chapters."""
    left, right = a["sections"], b["sections"]
    result = {"even_and_odd_headers_changed": a["even_and_odd_headers"] != b["even_and_odd_headers"],
              "alignment": "section_count_changed", "changed_slots": None}
    if len(left) != len(right):
        return result
    differences = []
    for old, new in zip(left, right):
        for kind in KINDS:
            for variant in VARIANTS:
                x, y = (s["slots"][kind][variant] for s in (old, new))
                changed = [k for k in ("enabled", "binding", *ATTRIBUTES) if x[k] != y[k]]
                if changed:
                    differences.append({"section": old["section"], "kind": kind,
                                        "variant": variant, "changes": changed})
    result.update(alignment="section_ordinal_only", changed_slots=differences)
    return result


def _band_evidence(page, top, bottom):
    """Keep the printed string private. Report exact visible-line comparisons only."""
    import fitz
    from native_toc_pdf_diagnostic import _ink_issue, _lower_band, literal, box

    lines = []
    for block in page.get_text("rawdict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            chars = [ch for span in line["spans"] for ch in span["chars"]]
            value = literal("".join(c["c"] for c in chars))
            if value:
                lines.append((line, chars, value))
    above = [item for item in lines if item[0]["bbox"][1] < top]
    body = sorted((item for item in lines if item[0]["bbox"][1] >= top and item[0]["bbox"][3] <= bottom),
                  key=lambda item: item[0]["bbox"][1])

    def single_line(items):
        result = {"text_sha256": None, "rect_pt": None, "issue": None}
        if not items:
            result["issue"] = "no_text_line"
        elif len(items) != 1:
            result["issue"] = "text_not_isolated"
        else:
            line, chars, text = items[0]
            rect = box(line["bbox"])
            result["rect_pt"] = rect
            if rect[1] < top < rect[3]:
                result["issue"] = "boundary_overlap"
            elif (tuple(line["dir"]) != (1, 0) or line["wmode"]
                    or not page.rect.contains(fitz.Rect(rect))):
                result["issue"] = "line_geometry_unresolved"
            else:
                result["issue"] = _ink_issue(page, chars)
                if result["issue"] is None:
                    result["text_sha256"] = sha256(text.encode()).hexdigest()
        return result

    upper = single_line(above)
    first = single_line([item for item in body if item[0]["bbox"][1] < body[0][0]["bbox"][3]])
    if any(line["bbox"][1] < top < line["bbox"][3] for line, _, _ in lines):
        first.update(text_sha256=None, issue="boundary_overlap")
    a, b = upper["text_sha256"], first["text_sha256"]
    return dict(upper_band=upper, first_body_line=first, lower_band=_lower_band(page, bottom, lines),
                upper_equals_first_body_line=a == b if a and b else None)


def _word_number_starts(doc):
    """Read explicit section starts only, without populating or inheriting a value."""
    import re

    direct = [node for sec in doc.sections for node in sec._sectPr.findall(W + "pgNumType")]
    need(direct == list(doc._element.body.iter(W + "pgNumType")), "section_number_start_indirect")
    starts = []
    for section in doc.sections:
        nodes = section._sectPr.findall(W + "pgNumType")
        need(len(nodes) <= 1, "section_number_start_ambiguous")
        if not nodes:
            starts.append(None)
            continue
        node = nodes[0]
        need(not len(node) and not (node.text or "").strip()
             and all(k == W + "start" or ET.QName(k).localname != "start" for k in node.attrib),
             "section_number_start_ambiguous")
        value = node.get(W + "start")
        if value is None:
            starts.append(None)
            continue
        # The diagnostic supports bounded nonnegative ASCII decimal values.
        need(re.fullmatch(r"[0-9]{1,10}", value) and int(value) < 2**31,
             "section_number_start_unsupported")
        starts.append(int(value))
    return starts


def _word_expected_variant(first, even, ordinal, start):
    # [MS-OI29500] 2.1.294(a). Do not infer an omitted start from a
    # footer, the physical page, or the previous section's declaration.
    if first and ordinal == 1:
        return "first"
    if not even:
        return "default"
    if start is None:
        return None
    return "even" if (start + ordinal - 1) % 2 == 0 else "default"


def _print_pages(pdf, bindings, contracts, starts, bounds, number_starts):
    """Section boundaries are supplied independently of the footer numbers."""
    import math
    from bisect import bisect_right
    from native_toc_folio_gate import page_geometry_matches

    sections = bindings["sections"]
    need(type(starts) in (list, tuple) and len(starts) == len(sections) > 0
         and all(type(v) is int and 1 <= v <= len(pdf) for v in starts)
         and starts[0] == 1 and list(starts) == sorted(set(starts)), "section_page_map_unresolved")
    need(all(s["start_type"] == "nextPage" for s in contracts), "section_break_unsupported")
    need(type(bounds) in (list, tuple) and len(bounds) == 2
         and all(type(v) in (int, float) and math.isfinite(v) for v in bounds)
         and 0 < bounds[0] < bounds[1], "story_print_bounds_unresolved")
    # Validate the supplied section map against every sheet before reading
    # the first header. A later sheet may use a different section size.
    for page in pdf:
        index = bisect_right(starts, page.number + 1) - 1
        need(page_geometry_matches(page, contracts[index]), "story_print_geometry_unresolved")
        need(bounds[1] < page.rect.height, "story_print_bounds_unresolved")
    pages = []
    for page in pdf:
        physical = page.number + 1
        index = bisect_right(starts, physical) - 1
        section = sections[index]
        ordinal = physical - starts[index] + 1
        # ECMA-376 evenAndOddHeaders counts from 1 within each section, including
        # the first sheet when titlePg selects the first-page override.
        variant = ("first" if ordinal == 1 and section["different_first_page"] else
                   "even" if bindings["even_and_odd_headers"] and ordinal % 2 == 0 else "default")
        slots = section["slots"]["header"]
        expected = slots[variant]
        start = number_starts[index]
        word_variant = _word_expected_variant(section["different_first_page"],
                                              bindings["even_and_odd_headers"], ordinal, start)
        evidence = _band_evidence(page, *bounds)
        value = evidence["upper_band"]["text_sha256"]
        # All exact stored text matches are reported, including dormant slots.
        # Equal text cannot identify a renderer-selected part or prove a field update.
        hits = [v for v in VARIANTS if value and slots[v]["text_sha256"] == value]
        def relation(candidate):
            if candidate is None or not value or not slots[candidate]["text_characters"]:
                return "unresolved"
            return "match" if candidate in hits else "different"

        pages.append(dict(physical_page=physical, section=index + 1, section_page=ordinal,
                          expected_variant=variant, expected_binding=expected["binding"],
                          expected_cache_relation=relation(variant), ms_word_start=start,
                          ms_word_start_expected_variant=word_variant,
                          ms_word_start_cache_relation=relation(word_variant),
                          matching_saved_variants=hits, **evidence))
    return pages


def _chapter_targets(doc, archive, bindings, package, start):
    """One direct chapter style at each section start, one owned dynamic story.

    This is a read-only check, including when a saved package carries a
    protection marker. It never grants permission to write those bytes.
    """
    from dynamic_styleref_header_gate import section_header_contracts, source_bindings
    from native_toc_pdf_diagnostic import literal
    import re
    from saved_docx_guard import check_style_defaults, check_title_runs, check_visibility
    from word_web_header_candidate import dynamic_partition, field_flag

    saved = bindings["sections"]
    need(type(start) is int and 1 <= start < len(saved), "chapter_start_section_unresolved")
    need(not bindings["even_and_odd_headers"] and not any(
        row["different_first_page"] for row in saved[start - 1:]), "chapter_variant_scope_unresolved")
    links = [r for r in doc.part.rels.values() if r.reltype == RT.STYLES]
    need(len(links) == 1 and not links[0].is_external
         and str(links[0].target_part.partname) == "/word/styles.xml"
         and links[0].target_part.content_type == CT.WML_STYLES, "chapter_style_part_unresolved")
    styles = {st.style_id: st for st in doc.styles}
    need(len(styles) == len(doc.styles) and all(styles), "chapter_ambiguous_styles")
    names, aliases = set(), set()
    for st in styles.values():
        need(len(st.element.findall(W + "name")) == 1 and st.name, "chapter_ambiguous_styles")
        names.add(st.name.strip().casefold())
        for group in st.element.findall(W + "aliases"):
            aliases.update(s.strip().casefold() for s in group.get(W + "val", "").split(","))
    check_style_defaults(doc.styles.element, styles)
    parts = {slot["part"] for row in saved for slot in row["slots"]["header"].values()
             if slot["enabled"] and slot["part"]}
    contents = {name: parse(archive.read(name)) for name in parts}
    contracts = section_header_contracts(doc, contents)
    indices = list(range(start - 1, len(saved)))
    need([i for i, item in enumerate(contracts) if item["dynamic"]] == indices,
         "chapter_dynamic_scope_unresolved")
    for p in doc._element.body.iter(W + "p"):
        need(len(p.findall(W + "pPr")) <= 1 and len(p.findall(W + "pPr/" + W + "pStyle")) <= 1,
             "chapter_paragraph_style_ambiguous")
    anchors, titles, _ = source_bindings(doc, contracts, package=package)
    need([entry["section_index"] for entry in titles] == indices, "chapter_title_count_unresolved")
    direct = [p for p in doc._element.body if p.tag == W + "p"]
    targets, used = {}, set()

    def fingerprint(value):
        return sha256(value.encode()).hexdigest()

    for i, title in zip(indices, titles):
        ident = contracts[i]["dynamic"]
        slot = saved[i]["slots"]["header"]["default"]
        part = slot["part"]
        need(slot["binding"] == "direct" and part and part not in used
             and slot["declared_section"] == i + 1 and slot["field_count"] == 1,
             "chapter_header_ownership_unresolved")
        used.add(part)
        need(title["source_body_index"] == anchors[i]["source_body_index"]
             and title["style_id"] == ident["style_id"] and not ident["prefix"] and not ident["suffix"],
             "chapter_title_binding_unresolved")
        paragraph = direct[title["source_body_index"]]
        need(len(paragraph.findall(W + "pPr")) == len(paragraph.findall(W + "pPr/" + W + "pStyle")) == 1
             and all(child.tag in {W + "pPr", W + "r", W + "bookmarkStart", W + "bookmarkEnd"}
                     for child in paragraph), "chapter_title_markup_unresolved")
        check_title_runs(paragraph.findall(W + "r"))
        need("".join(t.text or "" for t in paragraph.iter(W + "t")) == title["title"],
             "chapter_title_text_unresolved")
        check_visibility(paragraph, styles)
        check_visibility(contents[part], styles)
        _, code, sid, mode, runs = dynamic_partition(archive.read(part), doc.styles)
        need((sid, mode) == (title["style_id"], ident["selection"]), "chapter_style_mismatch")
        # STYLEREF 1 is a heading-level operand. An unrelated styleId of
        # "1" is harmless, but a literal name or alias of "1" is ambiguous.
        numeric = re.match(r'\s*STYLEREF\s+"?([1-9])"?(?:\s|$)', code, re.I)
        need(styles[sid].name.strip().casefold() not in aliases
             and (not numeric or numeric[1] not in names | aliases), "chapter_ambiguous_styles")
        if numeric:
            target = styles[sid].element
            levels = target.findall(W + "pPr/" + W + "outlineLvl")
            need(not field_flag(target, "customStyle") and len(target.findall(W + "pPr")) == 1
                 and len(levels) == 1 and levels[0].get(W + "val") == str(int(numeric[1]) - 1),
                 "chapter_numeric_level_unresolved")
        cache = "".join(run.find(W + "t").text or "" for run in runs)
        need(cache.strip() and fingerprint(cache) == slot["text_sha256"], "chapter_cache_unresolved")
        targets[i + 1] = {
            "section": i + 1, "source_body_index": title["source_body_index"],
            "source_style_id_sha256": fingerprint(sid), "source_title_sha256": fingerprint(title["title"]),
            "normalized_title_sha256": fingerprint(literal(title["title"])),
            "stored_text_sha256": slot["text_sha256"],
            "cache_relation": "match" if cache == title["title"] else "different",
        }
    for key in ("source_title_sha256", "normalized_title_sha256"):
        need(len({item[key] for item in targets.values()}) == len(targets), "chapter_title_ambiguous")
    return targets


def _chapter_comparison(start, targets, pages):
    """Separate the file cache from printed ink, with an operator-supplied page map."""
    titles = {v["source_title_sha256"]: i for i, v in targets.items()}
    ink_titles = {v["normalized_title_sha256"]: i for i, v in targets.items()}
    findings, physical = [], []
    for item in targets.values():
        item["cache_matches_title_of_section"] = titles.get(item["stored_text_sha256"])
    if any(item["cache_relation"] != "match" for item in targets.values()):
        findings.append("chapter_saved_cache_mismatch")
    for row in pages:
        number = row["section"]
        if number not in targets:
            continue
        band = row["upper_band"]
        matched = ink_titles.get(band["text_sha256"])
        relation = ("unresolved" if band["issue"] or not band["text_sha256"] else
                    "match" if matched == number else "different")
        physical.append({"section": number, "physical_page": row["physical_page"],
                         "printed_title_relation": relation, "print_matches_title_of_section": matched})
    need({item["section"] for item in physical} == set(targets), "chapter_page_range_unresolved")
    for value, code in (("different", "chapter_printed_title_mismatch"),
                        ("unresolved", "chapter_printed_title_unresolved")):
        if any(item["printed_title_relation"] == value for item in physical):
            findings.append(code)
    return {"chapter_start_section": start, "sections": list(targets.values()), "pages": physical,
            "editor_observed": False, "mapping_verified": False,
            "scope": "one_styleref_title_per_section_exact_cache_and_trimmed_nfc_print"}, findings


def observe_print(source, pdf_path, *, source_sha, pdf_sha, post_pdf_docx, section_first_pages,
                  body_y_pt, origin, chapter_start_section=None):
    """Observe section-local expectations and printed bands. Never authorize release."""
    from io import BytesIO
    from pathlib import Path
    from zipfile import ZipFile, BadZipFile
    import fitz
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError
    from native_toc_folio_gate import section_map, section_contracts, require_print_frames, Unresolved
    from native_toc_cache_diagnostic import sections
    from saved_docx_guard import inspect_structure
    from word_web_header_candidate import Hold

    result = dict(protocol="section_story_print_diagnostic_v1", status="hold", findings=[],
                  submission_ready=False, native_verified=False, native_live_update_pass=False,
                  same_revision_verified=False, section_mapping_verified=False, whole_refresh_verified=False,
                  interactive_click_verified=False, printed_folios_verified=False)
    try:
        need(origin == "print" and post_pdf_docx is not None, "story_print_and_copy_required")
        src, pdf_file, post = map(Path, (source, pdf_path, post_pdf_docx))
        need(all(f.is_file() and not f.is_symlink() for f in (src, pdf_file, post)) and not src.samefile(post),
             "story_print_input_unresolved")
        raw, printed = src.read_bytes(), pdf_file.read_bytes()
        need(sha256(raw).hexdigest() == source_sha, "source_sha256_mismatch")
        need(sha256(printed).hexdigest() == pdf_sha, "pdf_sha256_mismatch")
        need(post.read_bytes() == raw, "post_pdf_copy_sha256_mismatch")
        need(printed.startswith(b"%PDF-"), "story_print_pdf_unresolved")
        with ZipFile(BytesIO(raw)) as archive:
            inspect_structure(archive)
            settings = parse(archive.read("word/settings.xml"))
            doc = Document(BytesIO(raw))
            section_map(doc)
            records = sections(doc, archive)
            bindings = observe_bindings(doc, archive, settings, records)
            contracts = section_contracts(doc)
            number_starts = _word_number_starts(doc)
            if chapter_start_section is not None:
                targets = _chapter_targets(doc, archive, bindings, raw, chapter_start_section)
        with fitz.open(stream=printed, filetype="pdf") as pdf:
            need(pdf.is_pdf and len(pdf) and not pdf.needs_pass and not pdf.is_repaired, "story_print_pdf_unresolved")
            require_print_frames(pdf, printed, code="story_print_geometry_unresolved")
            pages = _print_pages(pdf, bindings, contracts, section_first_pages, body_y_pt, number_starts)
            need(not pdf.is_repaired, "story_print_pdf_unresolved")
        status = "diagnostic_only"
        if chapter_start_section is not None:
            report, issues = _chapter_comparison(chapter_start_section, targets, pages)
            result.update(chapter_cache=report, findings=issues)
            if issues:
                status = "hold"
        result.update(status=status, source_sha256=source_sha, pdf_sha256=pdf_sha,
                      post_pdf_docx_sha256=source_sha, origin=origin, map_origin="operator_supplied",
                      bounds_origin="operator_supplied", section_first_pages=list(section_first_pages),
                      body_y_pt=list(body_y_pt), section_stories=bindings, pages=pages,
                      comparison_scope="printed_trimmed_nfc_line_to_exact_stored_text_digest")
    except (Hold, Unresolved) as exc:
        import re
        code = str(exc)
        result["findings"] = [code if re.fullmatch(r"[a-z][a-z0-9_]{0,90}", code)
                              else "story_print_unresolved"]
    except (ValueError, TypeError, KeyError, IndexError, OSError, AttributeError, RuntimeError,
            ArithmeticError, ET.XMLSyntaxError, PackageNotFoundError, BadZipFile):
        result["findings"] = ["story_print_unresolved"]
    return result


def main():
    import argparse
    p = argparse.ArgumentParser(description="Read-only comparison of printed headers and section-local slots.")
    p.add_argument("source")
    p.add_argument("pdf")
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--pdf-sha256", required=True)
    p.add_argument("--post-pdf-docx", required=True)
    p.add_argument("--origin", choices=("print",), required=True)
    p.add_argument("--section-first-pages", type=int, nargs="+", required=True,
                   help="One independently observed first physical page per next-page section.")
    p.add_argument("--body-y-pt", nargs=2, type=float, required=True, metavar=("TOP", "BOTTOM"))
    p.add_argument("--chapter-start-section", type=int,
                   help="Also compare one section-local STYLEREF and each printed header to the source title.")
    a = p.parse_args()
    data = observe_print(a.source, a.pdf, source_sha=a.source_sha256, pdf_sha=a.pdf_sha256,
                         post_pdf_docx=a.post_pdf_docx, section_first_pages=a.section_first_pages,
                         body_y_pt=a.body_y_pt, origin=a.origin, chapter_start_section=a.chapter_start_section)
    print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if data["status"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
