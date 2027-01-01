"""Read-only comparison of two saved DOCX TOC caches.

This reports declared section settings, saved field results and exact bookmark
relationships for a narrow, nested TOC shape. It does not infer what was clicked,
what command produced a file, which physical page printed, or whether a document
is releasable. It neither changes nor bypasses the strict native TOC gate.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from types import SimpleNamespace
from unicodedata import normalize
from zipfile import ZipFile, BadZipFile
from zlib import error as CompressionError

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as ET

from native_toc_folio_gate import (
    DIRECTORY_TITLES, HYPERLINK, PAGEREF, R, W, ancestor, anchor_from, compact, folio,
    need, section_map, source_rows, text_of,
)
from toc_refresh import collect_field_ranges, flatten_fields, toc_style_label_kind
from word_web_header_candidate import parse
from saved_docx_guard import RESTRICTED_NAMES, has_literal_base, inspect_structure


def digest(data):
    return sha256(data).hexdigest()


def attributes(element):
    if element is None:
        return None
    return {k[len(W):] if k.startswith(W) else k: v for k, v in sorted(element.attrib.items())}


def instruction(f):
    return "".join(f["instruction"]).strip()


def fields(story):
    roots, problems = collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=story)))
    need(not problems, "malformed_story_fields")
    result = []
    for f in flatten_fields(roots):
        if f["opcode"] in ("PAGE", "REF", "STYLEREF"):
            result.append({"instruction": instruction(f), "cache": "".join(f["cached_text"])})
    for simple in story.iter(W+"fldSimple"):
        instr = simple.get(W+"instr", "").strip()
        if re.match(r"^(?:PAGE|REF|STYLEREF)\b", instr, re.I):
            result.append({"instruction": instr, "cache": text_of(simple)})
    return result


def sections(doc, archive):
    observed = []
    for index, section in enumerate(doc.sections, 1):
        sp = section._sectPr
        need(all(len(sp.findall(W+key)) <= 1 for key in ("pgNumType", "type")), "ambiguous_section")
        stories = {}
        for kind in ("header", "footer"):
            explicit = {}
            for ref in sp.findall(W+kind+"Reference"):
                variant = ref.get(W+"type")
                need(variant in {"default","first","even"} and variant not in explicit,
                     "ambiguous_story_reference")
                rel = doc.part.rels[ref.get(R+"id")]
                need(not rel.is_external and rel.reltype == R[1:-1]+"/"+kind, "invalid_story_relationship")
                part = rel.target_part
                member = str(part.partname).lstrip("/")
                raw_story = archive.read(member)
                story = parse(raw_story)
                need(story.tag == W+("hdr" if kind == "header" else "ftr"), "wrong_story_type")
                explicit[variant] = {"part": member, "sha256": digest(raw_story), "fields": fields(story)}
            stories[kind] = explicit
        observed.append({"section": index, "pgNumType": attributes(sp.find(W+"pgNumType")),
                         "break": attributes(sp.find(W+"type")),
                         "sectPr_c14n_sha256": digest(ET.tostring(sp, method="c14n")),
                         "stories": stories})
    return observed


def style_conflicts(doc):
    usage = Counter(node.get(W+"val") for node in doc._element.body.iter(W+"pStyle"))
    groups = defaultdict(list)
    for s in doc.styles.element.findall(W+"style"):
        n = s.find(W+"name")
        if s.get(W+"type") == "paragraph" and n is not None:
            label = n.get(W+"val", "")
            if toc_style_label_kind(label):
                groups[re.sub(r"[\s_\-]+", "", label.casefold())].append(s.get(W+"styleId"))
    return {name: {sid: usage[sid] for sid in ids} for name, ids in groups.items() if len(ids) > 1}


def _nested_links(toc):
    need(toc["parent"] is None and toc["children"] and not toc["unsafe"]
         and not toc["simple_fields"] and not "".join(toc["cached_text"]).strip(),
         "unsupported_or_empty_toc_result")
    for link in toc["children"]:
        need(link["opcode"] == "HYPERLINK" and link["parent_result"] and not link["unsafe"]
             and not link["simple_fields"] and len(link["children"]) == 1, "unexpected_toc_row")
        ref = link["children"][0]
        need(ref["opcode"] == "PAGEREF" and ref["parent_result"] and not ref["unsafe"]
             and not ref["simple_fields"] and not ref["children"], "unexpected_pagination_field")
        anchor = anchor_from(HYPERLINK, link)
        need(anchor == anchor_from(PAGEREF, ref),
             "inconsistent_or_missing_target")
        lp = ancestor(link["begin"], "p")
        need(lp is not None and all(ancestor(x, "p") is lp for x in
             (link["end"], ref["begin"], ref["end"])), "cross_paragraph_row")
        yield lp, ref, anchor, "".join(link["cached_text"]).strip(), instruction(link)


def saved_rows(doc, *, refresh_signals=False, signal_archive=None):
    """Keep the writer-facing default restricted to complete nested fields."""
    body = doc._element.body
    mapping = section_map(doc)
    roots, errors = collect_field_ranges(doc)
    need(not errors, "malformed_body_fields")
    tocs = [f for f in flatten_fields(roots) if f["opcode"] == "TOC"]
    need(len(tocs) <= 1, "multiple_tocs_outside_diagnostic_scope")
    starts, ends = defaultdict(list), defaultdict(list)
    by_id = Counter()
    for mark in body.iter(W+"bookmarkStart"):
        starts[mark.get(W+"name")].append(mark)
        by_id[mark.get(W+"id")] += 1
    for end in body.iter(W+"bookmarkEnd"):
        ends[end.get(W+"id")].append(end)
    order = {node: i for i, node in enumerate(body.iter())}
    rows = []
    for toc in tocs:
        if refresh_signals:
            from toc_refresh_signals import signal_links
            links = signal_links(doc, toc, archive=signal_archive)
        else:
            links = _nested_links(toc)
        for lp, ref, anchor, title, code in links:
            need(len(starts[anchor]) == 1, "inconsistent_or_missing_target")
            start = starts[anchor][0]
            target = ancestor(start, "p")
            bid = start.get(W+"id")
            need(target is not None and target.getparent() is body and bid and by_id[bid] == 1
                 and len(ends[bid]) == 1 and ancestor(ends[bid][0], "p") is target
                 and order[start] < order[ends[bid][0]]
                 and not order[toc["begin"]] < order[start] < order[toc["end"]],
                 "ambiguous_heading_bookmark")
            token = "".join(ref["cached_text"]).strip()
            need(title and folio(token), "unresolved_saved_folio")
            names = []
            for mark in target.iter(W+"bookmarkStart"):
                name, key = mark.get(W+"name"), mark.get(W+"id")
                if (name and key and not name.casefold().startswith("_goback")
                        and len(starts[name]) == by_id[key] == len(ends[key]) == 1
                        and ancestor(ends[key][0], "p") is target and order[mark] < order[ends[key][0]]):
                    names.append(name)
            rows.append({"anchor": anchor, "target_bookmarks": sorted(names),
                         "title": title, "target": text_of(target),
                         "title_matches_target": compact(title) == compact(text_of(target)),
                         "source_section": mapping[lp]+1, "target_section": mapping[target]+1,
                         "field_path": ["TOC","HYPERLINK" if code else "w:hyperlink","PAGEREF"],
                         "hyperlink": code, "pageref": instruction(ref),
                         "title_target_quoted": None if code is None else HYPERLINK.fullmatch(code)[1] is not None,
                         "cached_folio": token, "physical_page": None, "printed_footer": None})
    need(len(rows) == len({r["anchor"] for r in rows}), "duplicate_toc_target")
    nested = {node for f in flatten_fields(roots) for node in f["simple_fields"]}
    def standalone(node):
        return node not in nested and next(node.iterancestors(W+"fldSimple", W+"hyperlink"), None) is None
    controls = [{"instruction": instruction(f), "cache": "".join(f["cached_text"])}
                for f in roots if f["opcode"] in ("PAGEREF", "HYPERLINK")
                and standalone(f["begin"]) and not f["simple_fields"] and not f["unsafe"]
                and not f["children"] and re.search(r"\\l\b|^PAGEREF\b", instruction(f), re.I)]
    for node in body.iter(W+"fldSimple"):
        if not standalone(node) or any(True for _ in node.iterdescendants(W+"fldSimple", W+"fldChar")):
            continue
        value = node.get(W+"instr", "").strip()
        if re.search(r"^(?:HYPERLINK\s+\\l\b|PAGEREF\b)", value, re.I):
            controls.append({"instruction": value, "cache": text_of(node)})
    return rows, [instruction(t) for t in tocs], controls


def literal_directory_titles(doc):
    """Inventory saved title text even if the strict style check stops first.

    This deliberately ignores style names. No title is selected, removed or
    taken as evidence of a host action, page position or visible formatting.
    """
    body = doc._element.body
    roots, errors = collect_field_ranges(doc)
    need(not errors and all(f["end"] is not None for f in roots), "malformed_body_fields")
    order = {node: i for i, node in enumerate(body.iter())}
    spans = [(order[f["begin"]], order[f["end"]]) for f in roots]
    tocs = [f for f in roots if f["opcode"] == "TOC"]
    need(len(tocs) <= 1, "multiple_tocs_outside_diagnostic_scope")
    toc = tocs[0]["begin"] if tocs else None
    toc_control = ancestor(toc, "sdt") if toc is not None else None
    sections = section_map(doc)
    records = []
    for p in body.iter(W+"p"):
        parent = p.getparent()
        control = None
        if parent is not body:
            if parent.tag != W+"sdtContent":
                continue
            control = parent.getparent()
            if control.tag != W+"sdt" or control.getparent() is not body:
                continue
        # A field result can contain ordinary paragraphs between begin and
        # end in different paragraphs. Never reclassify it as a source title.
        if any(c.tag not in {W+"pPr", W+"r", W+"bookmarkStart", W+"bookmarkEnd"} for c in p):
            continue
        if any(c.tag not in {W+"rPr", W+"t"} for r in p.findall(W+"r") for c in r):
            continue
        text = "".join(t.text or "" for t in p.findall(W+"r/"+W+"t"))
        if compact(text).casefold() not in DIRECTORY_TITLES:
            continue
        if any(start < order[p] < end for start, end in spans):
            continue
        position = "no_toc" if toc is None else ("before" if order[p] < order[toc] else "after")
        records.append({"text": text, "source_xpath": p.getroottree().getpath(p),
                        "section": sections[p]+1, "position": position,
                        "container": "content_control" if control is not None else "body",
                        "shares_toc_control": control is not None and control is toc_control})
    return records


def _empty_layout_paragraph(node):
    """Only a literal empty p with at most spacing. Never skip runs, styles or controls."""
    if node is None or node.tag != W+"p" or (node.text or "").strip():
        return False
    if not len(node):
        return True
    if len(node) != 1 or node[0].tag != W+"pPr":
        return False
    props = node[0]
    return (not (props.text or "").strip() and not (props.tail or "").strip() and
            (not len(props) or (len(props) == 1 and props[0].tag == W+"spacing"
             and not len(props[0]) and not (props[0].text or "").strip()
             and not (props[0].tail or "").strip())))


def _preceding_body_boundary(p):
    """Describe source siblings. A source break does not locate ink on a page."""
    count = 0
    item = p.getprevious()
    while _empty_layout_paragraph(item):
        count += 1
        item = item.getprevious()
    if item is None:
        return "document_start", count
    if item.tag != W+"p":
        return "other_body_item", count
    if item.find(W+"pPr/"+W+"sectPr") is not None:
        return "section_end", count
    if (len(item) == 1 and item[0].tag == W+"r" and len(item[0]) == 1
            and item[0][0].tag == W+"br" and item[0][0].get(W+"type") == "page"
            and not len(item[0][0]) and all(not (t.text or "").strip() for t in item.iter())):
        return "page_break", count
    return "other_paragraph", count


def target_boundary_report(doc, saved, sections_seen, source_issue, pdf=None):
    """Report position, printed label and physical page independently, by bookmark."""
    body = doc._element.body
    targets = {m.get(W+"name"):ancestor(m, "p") for m in body.iter(W+"bookmarkStart")}
    by_anchor = {}
    if pdf is not None:
        need(pdf["origin"] in ("print", "export") and pdf["post_pdf_copy_sha256"] == pdf["docx_sha256"],
             "target_boundary_requires_origin_and_copy")
        by_anchor = {r["anchor"]:r for r in pdf["rows"]}
        need(len(by_anchor) == len(pdf["rows"]) == len(saved)
             and set(by_anchor) == {row["anchor"] for row in saved}, "target_boundary_anchors_unresolved")
    reports = []
    per_page = defaultdict(list)
    for row in saved:
        anchor, value = row["anchor"], row["cached_folio"]
        p = targets.get(anchor)
        need(p is not None and p.getparent() is body, "target_boundary_unresolved")
        section = sections_seen[row["target_section"]-1]
        boundary, count = _preceding_body_boundary(p)
        hit = by_anchor.get(anchor)
        issues = ([source_issue] if source_issue else []) + (hit["issues"] if hit else [])
        page, footer = None, None
        # No geometric attribution with a stale PDF label, a failed source audit,
        # or a heading not independently identified in the declared body.
        if (not source_issue and row["title"] == row["target"] and hit and hit["heading"]
                and hit["pdf_label_matches_cache"] is True and hit["heading_candidate_count"] == 1):
            page = hit["heading"]["page"]
            footer = hit["footer_candidate"]
            per_page[page].append(anchor)
        reports.append({
            "anchor": anchor, "target_section": section["section"], "pgNumType": section["pgNumType"],
            "declared_section_break": section["break"], "boundary": boundary,
            "empty_paragraphs_before": count, "directly_after_section_end": boundary == "section_end" and count == 0,
            "cached_folio": value, "physical_page": page, "printed_footer": footer,
            "cached_equals_physical_page": None if page is None else value == str(page),
            "cached_equals_previous_physical_page": None if page is None or page < 2 else value == str(page-1),
            "cached_equals_printed_footer": None if footer is None else value == footer,
            "same_page_other_anchors": None, "issues": issues,
            "geometry_notices": hit["geometry_notices"] if hit else [], "editor_click": None,
        })
    for report in reports:
        if report["physical_page"] is not None:
            report["same_page_other_anchors"] = [
                other for other in per_page[report["physical_page"]] if other != report["anchor"]]
    return {"protocol":"saved_toc_target_boundaries_v1", "rows":reports, "suggested_offset":None,
            "same_revision_verified":False, "native_verified":False, "submission_ready":False,
            "interactive_click_verified":False, "whole_refresh_verified":False, "printed_folios_verified":False}


def observe(path, expected, *, title_context=False, pdf_request=None, section_stories=False,
            target_boundaries=False, refresh_signals=False, _held=None):
    raw = _held.raw if _held is not None else Path(path).read_bytes()
    need(digest(raw) == expected, "source_sha256_mismatch")
    with ZipFile(BytesIO(raw)) as z:
        names = z.namelist()
        _, restrictions = inspect_structure(z)
        settings_bytes = z.read("word/settings.xml")
        settings = parse(settings_bytes)
        for name in ("word/document.xml", "word/styles.xml"):
            parse(z.read(name))
        modes = [el.get(W+"val") for el in settings.iter(W+"compatSetting")
                 if el.get(W+"name") == "compatibilityMode"]
        need(len(modes) <= 1, "ambiguous_compatibility_mode")
        xml_parts = {name: digest(z.read(name)) for name in names if name.endswith((".xml", ".rels"))}
        doc = Document(BytesIO(raw))
        section_records = sections(doc, z)
        extra = {}
        if section_stories:
            from section_story_diagnostic import observe_bindings
            extra["section_stories"] = observe_bindings(doc, z, settings, section_records)
        rows, codes, controls = saved_rows(doc, refresh_signals=refresh_signals, signal_archive=z)
        if refresh_signals:
            from toc_refresh_signals import saved_chapter_headers, signal_context
            extra["signal_context"] = signal_context(
                doc, rows, toc_instructions=codes, archive=z)
            if section_stories:
                extra["saved_chapter_headers"] = saved_chapter_headers(
                    doc, z, extra["section_stories"], rows, extra["signal_context"])
    strict_issue = None
    try:
        strict_rows, _ = source_rows(doc, package=raw)
        if [(r["anchor"], r["cached_folio"]) for r in strict_rows] != [
                (r["anchor"], r["cached_folio"]) for r in rows]:
            strict_issue = "diagnostic_rows_differ_from_strict_source"
    except ValueError as exc:
        strict_issue = str(exc)
    if title_context or pdf_request is not None:
        titles = literal_directory_titles(doc)
        if title_context:
            extra["literal_directory_titles"] = titles
        if pdf_request is not None:
            from native_toc_pdf_diagnostic import inspect_pdf
            if pdf_request.get("layout_risks"):
                refs = _standalone_bytes(raw, expected, include_markup=True)["references"]
                pdf_request = {**pdf_request, "layout_references": refs}
                del pdf_request["layout_risks"]
            extra["pdf_observations"] = inspect_pdf(doc, rows, titles, path, expected, **pdf_request)
    if target_boundaries:
        extra["target_boundaries"] = target_boundary_report(
            doc, rows, section_records, strict_issue, extra.get("pdf_observations"))
    return {"sha256": expected, "bytes": len(raw), "xml_parts": xml_parts, **extra,
            "settings": {"sha256": digest(settings_bytes),
                         "compatibility_mode": modes[0] if modes else None,
                         "updateFields": attributes(settings.find(W+"updateFields")),
                         "protection_markup": bool(set(RESTRICTED_NAMES).intersection(restrictions)),
                         "write_restriction_markers": restrictions},
            "duplicate_toc_styles": style_conflicts(doc), "strict_source_issue": strict_issue,
            "toc_count": len(codes), "toc_instructions": codes,
            "sections": section_records, "rows": rows, "standalone_fields": controls}


def difference(left, right):
    before, after = left["rows"], right["rows"]
    shape = {(0,0): "no_complex_toc", (0,1): "toc_added", (1,0): "toc_removed",
             (1,1): "toc_present_in_both"}[left["toc_count"], right["toc_count"]]
    def fingerprint(side, keys):
        return [[section[k] for k in keys] for section in side["sections"]]
    def same(*keys):
        return fingerprint(left, keys) == fingerprint(right, keys)
    def identity(row):
        # Preserve internal spaces. A display-normalized comparison is insufficient for attribution.
        return row["target_section"], normalize("NFC", row["target"])
    old_counts, new_counts = (Counter(map(identity, rows)) for rows in (before, after))
    changes, matched, missing = [], set(), []
    for original in before:
        matches = [(other, sorted(set(original["target_bookmarks"]) & set(other["target_bookmarks"])))
                   for other in after]
        matches = [(other, names) for other, names in matches if names]
        need(len(matches) <= 1, "ambiguous_saved_target")
        # Reusing an auto-generated name after a rebuild is insufficient.
        # Multiple conflicting identities hold even if the visible text looks plausible.
        if matches:
            target, names = matches[0]
            key = identity(original)
            if (not key[1].strip() or key != identity(target)
                    or old_counts[key] != 1 or new_counts[key] != 1):
                matches = []
        if not matches:
            missing.append(original["anchor"])
            continue
        need(len(matches) == 1 and matches[0][0]["anchor"] not in matched, "ambiguous_saved_target")
        other, names = matches[0]
        matched.add(other["anchor"])
        if original["cached_folio"] != other["cached_folio"]:
            changes.append({"shared_bookmarks": names, "before": original["cached_folio"],
                            "after": other["cached_folio"], "before_anchor": original["anchor"],
                            "after_anchor": other["anchor"]})
    a, b = left["xml_parts"], right["xml_parts"]
    return {"operation_shape": shape, "numbering_equal": same("pgNumType"),
            "section_properties_equal": same("sectPr_c14n_sha256"),
            "settings_bytes_equal": left["settings"]["sha256"] == right["settings"]["sha256"],
            "changed_xml_parts": sorted(n for n in a.keys() | b.keys() if a.get(n) != b.get(n)),
            "cache_changes": changes, "unmatched_before": missing,
            "unmatched_after": [r["anchor"] for r in after if r["anchor"] not in matched]}


def compare(before, after, *, before_sha, after_sha, title_context=False, after_pdf=None,
            after_pdf_sha=None, pdf_origin=None, post_pdf_docx=None, pdf_body_y_pt=None,
            section_stories=False, target_boundaries=False, refresh_signals=False,
            signal_control=None, signal_control_sha=None, signal_reopened=None, layout_risks=False):
    result = {"protocol": "saved_toc_cache_comparison_v1", "status": "hold", "findings": [],
              "native_verified": False, "submission_ready": False, "whole_refresh_verified": False,
              "interactive_click_verified": False, "printed_folios_verified": False}
    stack = ExitStack()
    expected_errors = (OSError, ValueError, KeyError, BadZipFile, ET.XMLSyntaxError, PackageNotFoundError)
    if refresh_signals or layout_risks:
        expected_errors += (AttributeError, TypeError, LookupError, OverflowError, RuntimeError,
                            ET.LxmlError, CompressionError)
    try:
        pdf_request = None
        if any(x is not None for x in (after_pdf, after_pdf_sha, pdf_origin, post_pdf_docx, pdf_body_y_pt)):
            need(after_pdf is not None and after_pdf_sha is not None, "after_pdf_pair_required")
            pdf_request = dict(after_pdf=after_pdf, after_pdf_sha=after_pdf_sha,
                               pdf_origin=pdf_origin, post_pdf_docx=post_pdf_docx, pdf_body_y_pt=pdf_body_y_pt)
        if layout_risks:
            need(pdf_request is not None and pdf_body_y_pt is not None
                 and pdf_origin in ("print", "export") and post_pdf_docx is not None,
                 "layout_requires_pdf_bounds_origin_and_copy")
            pdf_request["layout_risks"] = True
        if signal_control is not None or signal_control_sha is not None:
            need(refresh_signals and signal_control is not None and signal_control_sha is not None,
                 "refresh_signal_control_pair_required")
        need(signal_reopened is None or refresh_signals, "refresh_signals_required")
        held = {}
        if refresh_signals or layout_risks:
            from toc_refresh_signals import capture_revisions, confirm_revisions
            held = capture_revisions(stack, {
                "before": (before, before_sha), "after": (after, after_sha),
                "control": (signal_control, signal_control_sha), "reopened": (signal_reopened, after_sha),
                "pdf": (after_pdf, after_pdf_sha), "post_pdf": (post_pdf_docx, after_sha)})
            need({"before", "after"} <= held.keys(), "refresh_signal_pair_required")
        if signal_control is not None:
            result["control"] = observe(signal_control, signal_control_sha, refresh_signals=True,
                                        section_stories=section_stories, _held=held["control"])
        result["before"] = observe(before, before_sha, title_context=title_context,
                                   section_stories=section_stories, refresh_signals=refresh_signals,
                                   _held=held.get("before"))
        if target_boundaries and pdf_request is not None:
            need(post_pdf_docx is not None and pdf_origin in ("print","export"),
                 "target_boundary_requires_origin_and_copy")
        if (pdf_body_y_pt is not None or target_boundaries) and post_pdf_docx is not None:
            try:
                need(not Path(before).samefile(post_pdf_docx), "post_pdf_copy_unresolved")
            except (OSError, TypeError):
                raise ValueError("post_pdf_copy_unresolved") from None
        result["after"] = observe(after, after_sha, title_context=title_context, pdf_request=pdf_request,
                                  section_stories=section_stories, target_boundaries=target_boundaries,
                                  refresh_signals=refresh_signals, _held=held.get("after"))
        result["comparison"] = difference(result["before"], result["after"])
        if refresh_signals:
            from toc_refresh_signals import compare_signals
            signals = compare_signals(result["before"], result["after"], result.get("control"))
            for side in ("before", "after", "control"):
                if side in result:
                    result[side]["signal_context"].pop("_bookmark_keys", None)
            signals["reopened_copy_sha256"] = after_sha if signal_reopened is not None else None
            signals["reopen_action_verified"] = False
        if section_stories:
            from section_story_diagnostic import compare_bindings
            result["comparison"]["section_stories"] = compare_bindings(
                result["before"]["section_stories"], result["after"]["section_stories"])
        if title_context:
            result["comparison"]["literal_title_counts"] = {
                side: len(result[side]["literal_directory_titles"]) for side in ("before", "after")}
        if refresh_signals or layout_risks:
            confirm_revisions(held)
        if refresh_signals:
            result["comparison"]["refresh_signals"] = signals
        result["status"] = "diagnostic_only"
    except expected_errors as exc:
        if refresh_signals or layout_risks:
            code = str(exc)
            result["findings"].append(code if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code)
                                      else "layout_scope_unresolved" if layout_risks else "refresh_signal_scope_unresolved")
            for key in ("before","after","control","comparison"):
                result.pop(key, None)
        else:
            result["findings"].append(str(exc))
    finally:
        stack.close()
    return result


# Standalone fields allow a wider local-reference syntax than nested TOC
# rows. The strict nested regexes / gate are intentionally not changed.
_STANDALONE_PAGEREF = re.compile(r'PAGEREF\s+(?:"([^"]+)"|([^\s"\\]+))(\s+\\h)?', re.I)
_STANDALONE_HYPERLINK = re.compile(r'HYPERLINK\s+\\l\s+(?:"([^"]+)"|([^\s"\\]+))(\s+\\h)?', re.I)


def standalone_targets(path, expected):
    """Read-only inventory of stand-alone local body reference targets.

    Not a renderer or click test. Unsupported complex/scope/syntax is not
    guessed, and URLs in unsupported instructions are never returned.
    """
    return _standalone_bytes(Path(path).read_bytes(), expected, include_markup=False)


def _standalone_bytes(raw, expected, *, include_markup):
    need(digest(raw) == expected, "source_sha256_mismatch")
    with ZipFile(BytesIO(raw)) as archive:
        _, restrictions = inspect_structure(archive)
        doc = Document(BytesIO(raw))
        body = doc._element.body
        mapping = section_map(doc)
        roots, problems = collect_field_ranges(doc)
        need(not problems, "malformed_body_fields")
        nested_simple = {n for f in flatten_fields(roots) for n in f["simple_fields"]}
        # inspect_structure has already rejected duplicate/unpaired bookmark
        # IDs, including aliases. Collect exact names from other XML stories
        # to distinguish a truly absent name from one outside this scope.
        all_names = set()
        for part in archive.namelist():
            if part.startswith("word/") and part.endswith(".xml"):
                all_names.update(n.get(W+"name") for n in parse(archive.read(part)).iter(W+"bookmarkStart"))
        starts = {mark.get(W+"name"): mark for mark in body.iter(W+"bookmarkStart")}
        ends = {mark.get(W+"id"): mark for mark in body.iter(W+"bookmarkEnd")}
        order = {n:i for i,n in enumerate(body.iter())}

        if include_markup:
            from saved_docx_guard import check_literal_defaults, check_literal_paragraph
            styles = {s.style_id:s for s in doc.styles}
            ids = [s.get(W+"styleId") for s in doc.styles.element.findall(W+"style")]
            need(all(ids) and len(set(ids))==len(ids), "standalone_style_ids_unresolved")
            check_literal_defaults(doc.styles.element, styles)
            _check_nested_consumers(body, roots)
            # Neither a position nor a style ID fixes target identity across
            # a native TOC rebuild. Refuse repeated literal targets per section.
            occurrences = Counter((mapping[p], text_of(p)) for p in body.findall(W+"p"))

        def observe(node, opcode, code, cache, scope_ok, field_kind, field=None):
            item = {"field_kind":field_kind, "opcode":opcode,
                    "source_field_xpath":node.getroottree().getpath(node),
                    "cache":None, "cache_sha256":digest(cache.encode()), "cache_characters":len(cache),
                    "anchor":None, "hyperlink_switch":None,
                    "target_status":"field_scope_unsupported" if not scope_ok else "unsupported_instruction",
                    "target_paragraph_xpath":None, "target_section":None,
                    "target_text_sha256":None}
            if include_markup:
                p = ancestor(node, "p")
                need(scope_ok and p is not None and p.getparent() is body
                     and has_literal_base(cache), "standalone_consumer_unresolved")
                check_literal_paragraph(p, styles)
                _check_standalone_consumer(p, node, field_kind, field)
                item.update(target_range_text_sha256=None, target_range_offset=None,
                            target_covers_paragraph_text=None)
            if not scope_ok:
                return item
            if field_kind == "markup":
                anchor = node.get(W+"anchor", "")
                switch = None
            else:
                pattern = _STANDALONE_PAGEREF if opcode == "PAGEREF" else _STANDALONE_HYPERLINK
                match = pattern.fullmatch(code)
                if not match:
                    need(not include_markup, "standalone_instruction_unresolved")
                    return item
                anchor = match[1] or match[2]
                switch = match[3] is not None
            # Never echo arbitrary quoted targets or unsupported instructions.
            if not re.fullmatch(r"[^\W\d]\w{0,79}", anchor):
                need(not include_markup, "standalone_anchor_unresolved")
                return item
            item.update(cache=None if include_markup else cache, anchor=anchor, hyperlink_switch=switch)
            if anchor not in starts:
                item["target_status"] = ("target_outside_main_body" if anchor in all_names else
                    "case_alias_unresolved" if any(n and n.casefold() == anchor.casefold() for n in all_names)
                    else "missing")
                return item
            start = starts[anchor]
            end = ends.get(start.get(W+"id"))
            p = ancestor(start, "p")
            if (p is None or p.getparent() is not body or end is None or
                    ancestor(end, "p") is not p or order[start] >= order[end] or p not in mapping):
                item["target_status"] = "target_paragraph_scope_unsupported"
                return item
            if include_markup:
                check_literal_paragraph(p, styles)
                need(occurrences[mapping[p], text_of(p)] == 1, "standalone_target_text_ambiguous")
                _literal_body_range(item, p, start, end)
            item.update(target_status="bound", target_paragraph_xpath=p.getroottree().getpath(p),
                        target_section=mapping[p]+1, target_text_sha256=digest(text_of(p).encode()))
            return item

        entries = []
        for f in roots:
            if f["opcode"] not in {"PAGEREF", "HYPERLINK"}:
                continue
            n = f["begin"]
            if next(n.iterancestors(W+"fldSimple", W+"hyperlink"), None) is not None:
                continue
            code = instruction(f)
            # Skip ordinary external HYPERLINK fields unless they purport to
            # refer locally. Unsupported local combinations remain visible
            # as a finding, never expose their instruction/URI.
            if f["opcode"] == "HYPERLINK" and not re.search(r"\\l\b", code, re.I):
                continue
            scope_ok = not f["unsafe"] and not f["children"] and not f["simple_fields"]
            entries.append(observe(n, f["opcode"], code, "".join(f["cached_text"]), scope_ok, "complex", field=f))
        for n in body.iter(W+"fldSimple"):
            if n in nested_simple or next(n.iterancestors(W+"fldSimple", W+"hyperlink"), None) is not None:
                continue
            code = n.get(W+"instr", "").strip()
            match = re.match(r"^(PAGEREF|HYPERLINK)\b", code, re.I)
            if not match or (match[1].upper()=="HYPERLINK" and not re.search(r"\\l\b",code,re.I)):
                continue
            scope_ok = not any(True for _ in n.iterdescendants(W+"fldSimple", W+"fldChar", W+"hyperlink"))
            entries.append(observe(n, match[1].upper(), code, text_of(n), scope_ok, "simple"))
        if include_markup:
            for n in _local_body_markup(body, roots, order):
                entries.append(observe(n, "HYPERLINK", None, text_of(n), True, "markup"))
        # Keep document order for the report, but never pair across revisions
        # by that order. Counts below require the same explicit anchor name.
        position = {n.getroottree().getpath(n):i for n,i in order.items()
                    if n.tag in {W+"fldChar", W+"fldSimple"} or include_markup and n.tag==W+"hyperlink"}
        entries.sort(key=lambda row:position[row["source_field_xpath"]])
        return {"sha256":expected, "bytes":len(raw), "references":entries,
                "target_status_counts":dict(sorted(Counter(x["target_status"] for x in entries).items())),
                "write_restriction_markers":restrictions}


_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_LITERAL = "standalone_nonliteral_run"


def _run_payload(run):
    need(run.tag == W+"r", _LITERAL)
    tokens = list(run)
    if tokens and tokens[0].tag == W+"rPr":
        tokens = tokens[1:]
    need(tokens and len(run.findall(W+"lastRenderedPageBreak")) <= 1, _LITERAL)
    for token in tokens:
        need(not len(token), _LITERAL)
        if token.tag in (W+"t", W+"instrText"):
            need(set(token.attrib) <= {_SPACE}
                 and token.get(_SPACE, "default") in ("preserve", "default"), _LITERAL)
        elif token.tag == W+"lastRenderedPageBreak":
            # A cached marker has no content and may not stand in for text.
            following = token.getnext()
            need(not token.attrib and token.text is None and following is not None
                 and following.tag == W+"t" and has_literal_base(following.text), _LITERAL)
        else:
            need(token.tag == W+"fldChar", _LITERAL)
    return tokens


def _plain_text_runs(runs):
    """Native saves split runs and can insert non-printing pagination markers."""
    for run in runs:
        need(all(t.tag in {W+"t", W+"lastRenderedPageBreak"} for t in _run_payload(run)),
             _LITERAL)


def _is_local_code(code):
    return re.match(r"^PAGEREF\b", code, re.I) or (
        re.match(r"^HYPERLINK\b", code, re.I) and re.search(r"\\l\b", code, re.I))


def _check_nested_consumers(body, roots):
    """Do not silently drop local fields wrapped in a non-TOC field or link."""
    reason = "standalone_nested_consumer"
    for root in roots:
        if root["opcode"] == "TOC":
            continue
        for f in flatten_fields([root]):
            if _is_local_code(instruction(f)):
                need(f is root and next(f["begin"].iterancestors(
                     W+"fldSimple", W+"hyperlink"), None) is None, reason)
            for n in f["simple_fields"]:
                need(not _is_local_code(n.get(W+"instr", "").strip()), reason)
    for n in body.iter(W+"fldSimple"):
        if _is_local_code(n.get(W+"instr", "").strip()):
            need(next(n.iterancestors(W+"fldSimple", W+"hyperlink"), None) is None, reason)


def _check_standalone_consumer(p, node, kind, f):
    reason = "standalone_consumer_unresolved"
    if kind == "markup":
        need(node.getparent() is p and set(node.attrib) <= {W+"anchor", W+"history"}
             and node.get(W+"history", "1").lower() in ("0", "1", "true", "false", "on", "off"),
             reason)
        _plain_text_runs(node)
        return

    def flags(n, attribute):
        need(set(n.attrib) <= {W+attribute, W+"fldLock", W+"dirty"}
             and all(n.get(W+key, "0").lower() in ("0", "false", "off")
                     for key in ("fldLock", "dirty")), reason)

    if kind == "simple":
        need(node.getparent() is p, reason)
        flags(node, "instr")
        _plain_text_runs(node)
        return
    # Require a complete literal field made from direct sibling runs in one
    # paragraph. No intervening result objects or instruction-like cache text.
    begin, sep, end = f["begin"], f["separator"], f["end"]
    for token in (begin, sep, end):
        flags(token, "fldCharType")
        need(token.getparent().getparent() is p, reason)
    first, last = p.index(begin.getparent()), p.index(end.getparent())
    tokens = [t for run in p[first:last+1] for t in _run_payload(run)]
    prefix = [begin, *f["instruction_nodes"], sep]
    need(tokens[:len(prefix)] == prefix and tokens[-1] is end
         and all(t.tag in {W+"t", W+"lastRenderedPageBreak"}
                 for t in tokens[len(prefix):-1]), reason)


def _literal_body_range(item, p, start, end):
    """Compare literal range text even when it covers only part of a paragraph."""
    need(start.getparent() is p and end.getparent() is p
         and all(x.tag in {W+"pPr", W+"r", W+"bookmarkStart", W+"bookmarkEnd"} for x in p)
         and all(not len(x) and set(x.attrib)==({W+"id",W+"name"} if x.tag==W+"bookmarkStart"
                 else {W+"id"}) for x in p.iter(W+"bookmarkStart",W+"bookmarkEnd")),
         "standalone_target_range_unresolved")
    _plain_text_runs(p.findall(W+"r"))
    literal = "".join(text_of(n) for n in list(p)[p.index(start)+1:p.index(end)] if n.tag==W+"r")
    need(has_literal_base(literal), "standalone_target_range_empty")
    offset = sum(len(text_of(n)) for n in list(p)[:p.index(start)] if n.tag == W+"r")
    item.update(target_range_text_sha256=digest(literal.encode()), target_range_offset=offset,
                target_covers_paragraph_text=literal == text_of(p))


def _local_body_markup(body, roots, order):
    """Select complete local markup outside complex field envelopes, never TOC rows."""
    # Iterate roots and hyperlinks in document order, avoiding N*M field scans.
    fields = iter(roots)
    current = next(fields, None)
    for n in body.iter(W+"hyperlink"):
        if W+"anchor" not in n.attrib:
            continue  # External-only links are not local targets.
        lo,hi = order[n], max(order[x] for x in n.iter())
        while current is not None and order[current["end"]] < lo:
            current = next(fields, None)
        if current is not None and order[current["begin"]] <= hi:
            need(current["opcode"]=="TOC" and not current["unsafe"]
                 and order[current["separator"]] < lo <= hi < order[current["end"]],
                 "standalone_markup_intersects_field")
            continue
        yield n


def _bound_groups(left, right):
    """Report counts by literal identities. Do not pair positional consumers."""
    keys = ("opcode", "anchor", "cache_sha256", "target_text_sha256", "target_range_text_sha256",
            "target_range_offset", "target_covers_paragraph_text", "target_section")

    def group(side):
        grouped = defaultdict(Counter)
        for entry in side["references"]:
            if entry["target_status"] != "bound":
                continue
            pageref_h = entry["hyperlink_switch"] if entry["opcode"] == "PAGEREF" else None
            key = tuple(entry[k] for k in keys) + (pageref_h,)
            grouped[key][entry["field_kind"]] += 1
        return grouped

    old, new = group(left), group(right)
    different, changes = [], []
    for k in sorted(old.keys() | new.keys()):
        a, b = old[k], new[k]
        row = dict(zip((*keys, "pageref_h"), k))
        row.update(before_kinds=dict(a), after_kinds=dict(b))
        if sum(a.values()) != sum(b.values()):
            different.append(row)
        elif a != b:
            changes.append(row)
    return {"different_bound_groups": different, "representation_changes": changes,
            "grouping_scope": "section, literal target, range offset, result, PAGEREF h and counts only"}


def compare_standalone_targets(before, after, *, before_sha, after_sha, include_local_markup=False):
    result = {"protocol":"saved_standalone_reference_diagnostic_v1",
              "scope":"main_document_standalone_local_complex_or_simple_HYPERLINK_and_PAGEREF",
              "status":"hold", "findings":[], "native_verified":False, "submission_ready":False,
              "whole_refresh_verified":False, "interactive_click_verified":False,
              "printed_folios_verified":False}
    try:
        if include_local_markup:
            from toc_refresh_signals import capture_revisions, confirm_revisions
            result.update(protocol="saved_standalone_reference_diagnostic_v2",
                          scope="main_body_literal_local_HYPERLINK_PAGEREF_and_hyperlink_markup")
            with ExitStack() as stack:
                snap = capture_revisions(stack, {"before":(before,before_sha), "after":(after,after_sha)})
                left = _standalone_bytes(snap["before"].raw, before_sha, include_markup=True)
                right = _standalone_bytes(snap["after"].raw, after_sha, include_markup=True)
                confirm_revisions(snap)
        else:
            left = standalone_targets(before, before_sha)
            right = standalone_targets(after, after_sha)
        old_bound = Counter(x["anchor"] for x in left["references"] if x["target_status"]=="bound")
        new_missing = Counter(x["anchor"] for x in right["references"] if x["target_status"]=="missing")
        groups = _bound_groups(left,right) if include_local_markup else {}
        result.update(before=left, after=right, status="diagnostic_only",
            comparison={**groups, "formerly_bound_now_missing":[{"anchor":name,"before_bound_count":old_bound[name],
                "after_missing_count":new_missing[name]} for name in sorted(old_bound.keys() & new_missing.keys())]})
    except (OSError, ValueError, KeyError, TypeError, BadZipFile, ET.XMLSyntaxError, PackageNotFoundError,
            CompressionError, EOFError, RuntimeError) as exc:
        token = str(exc)
        result["findings"].append(token if re.fullmatch(r"[a-z][a-z0-9_]{0,90}", token)
                                 else "standalone_reference_scope_unresolved")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--before-sha256", required=True)
    parser.add_argument("--after-sha256", required=True)
    parser.add_argument("--standalone-targets-only", action="store_true",
                        help="Inventory standalone local field targets, independently of TOC row shape")
    parser.add_argument("--include-local-markup", action="store_true",
                        help="Opt into local hyperlink markup in --standalone-targets-only. "
                             "Requires separate saved copies and explicit SHA-256 pins.")
    parser.add_argument("--refresh-signals", action="store_true",
                        help="Compare saved titles and folios separately across exact local field/link shapes")
    parser.add_argument("--signal-control", type=Path, help="Separate, unedited control for --refresh-signals")
    parser.add_argument("--signal-reopened", type=Path,
                        help="Separate post-reopen DOCX. Its bytes must match AFTER exactly.")
    parser.add_argument("--signal-control-sha256", help="Required SHA-256 of the optional control")
    parser.add_argument("--target-boundaries", action="store_true",
                        help="Compare the AFTER target's source position with independently observed "
                             "pages and footers. With a PDF, provide its origin and a separate post-print copy.")
    parser.add_argument("--section-stories", action="store_true",
                        help="Trace declared and inherited header/footer parts by section and variant")
    parser.add_argument("--title-context", action="store_true",
                        help="List literal directory titles outside fields without choosing one")
    parser.add_argument("--after-pdf", type=Path, help="PDF to inspect next to the AFTER revision")
    parser.add_argument("--after-pdf-sha256", help="Required SHA-256 of the optional PDF")
    parser.add_argument("--pdf-origin", choices=["print", "export", "unspecified"],
                        help="Operator label only. Does not establish a native export.")
    parser.add_argument("--post-pdf-docx", type=Path,
                        help="Optional separate download after PDF creation. Must match AFTER exactly.")
    parser.add_argument("--pdf-body-y-pt", type=float, nargs=2, metavar=("TOP", "BOTTOM"),
                        help="Inventory literal PDF lines and lower-band text at measured y coordinates. "
                             "Requires an origin and a separate identical post-PDF download.")
    parser.add_argument("--layout-risks", action="store_true",
                        help="Add literal pre-TOC page observations and individual annotation clearances. "
                             "Requires --pdf-body-y-pt, independent files and pinned revisions.")
    args = parser.parse_args()
    if args.include_local_markup and not args.standalone_targets_only:
        parser.error("--include-local-markup requires --standalone-targets-only")
    if args.standalone_targets_only:
        if any(x for x in (args.layout_risks, args.refresh_signals, args.signal_reopened, args.signal_control, args.signal_control_sha256,
                           args.target_boundaries, args.section_stories, args.title_context,
                           args.after_pdf, args.after_pdf_sha256, args.pdf_origin, args.post_pdf_docx, args.pdf_body_y_pt)):
            parser.error("--standalone-targets-only is a separate read-only scope")
        result = compare_standalone_targets(args.before, args.after, before_sha=args.before_sha256,
                                            after_sha=args.after_sha256, include_local_markup=args.include_local_markup)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result["status"] == "hold" else 0
    result = compare(args.before, args.after, before_sha=args.before_sha256, after_sha=args.after_sha256,
                     title_context=args.title_context, after_pdf=args.after_pdf,
                     after_pdf_sha=args.after_pdf_sha256, pdf_origin=args.pdf_origin,
                     post_pdf_docx=args.post_pdf_docx, pdf_body_y_pt=args.pdf_body_y_pt,
                     layout_risks=args.layout_risks,
                     section_stories=args.section_stories, target_boundaries=args.target_boundaries,
                     refresh_signals=args.refresh_signals, signal_control=args.signal_control,
                     signal_control_sha=args.signal_control_sha256, signal_reopened=args.signal_reopened)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["status"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
