"""Prepare a separate, order-only copy after a Word Web header preview.

Require the intact pre-preview and saved downloads. Only newly appended
references to blank default stories are eligible. Never update a field,
rewrite a setting or grant native, school or release approval.
"""
from __future__ import annotations

import argparse
from copy import copy
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as ET

from native_toc_cache_diagnostic import sections as story_sections
from ooxml_compatibility import audit_docx
from saved_docx_guard import check_cache_write_scope
from section_property_order import RANK, REFERENCES, inspect_section_order, normalize_sections
from section_story_diagnostic import observe_bindings
from word_web_header_candidate import (
    C, P, R, W, Q, RID, Hold, digest, field_flag, need, parse, refs, same, unique_section_elements, val,
)
from word_web_section_header_cache_refresh import part_for, sha_check

DOC = "word/document.xml"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
SETTINGS = "word/settings.xml"
CORE = "docProps/core.xml"
# Only the text-free paragraph and table shapes observed on preview saves.
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
CHILDREN = {Q(k): {Q(t) for t in v.split()} for k, v in {
    "hdr": "tbl p", "ftr": "tbl p", "tbl": "tblPr tblGrid tr",
    "tblPr": "tblStyle bidiVisual tblW tblLook", "tblGrid": "gridCol",
    "tr": "trPr tc", "trPr": "trHeight", "tc": "tcPr p", "tcPr": "tcW tcMar",
    "p": "pPr", "pPr": "pStyle bidi ind jc",
}.items()}
ATTRIBUTES = {Q(k): {Q(t) for t in v.split()} for k, v in {
    "tblStyle": "val", "bidiVisual": "val", "tblW": "w type",
    "tblLook": "val firstRow lastRow firstColumn lastColumn noHBand noVBand",
    "gridCol": "w", "tr": "rsidR rsidTr", "trHeight": "val", "tcW": "w type",
    "p": "rsidP rsidR rsidRDefault", "pStyle": "val", "bidi": "val",
    "ind": "left right", "jc": "val",
}.items()}
ATTRIBUTES[Q("p")].update({W14 + "paraId", W14 + "textId"})
ATTRIBUTES[Q("tr")].add(W14 + "paraId")


def _bindings(archive, data):
    """Resolve every existing reference before accepting a new relationship ID."""
    rels = parse(archive.read(RELS))
    need(rels.tag == f"{{{P}}}Relationships" and all(r.tag == f"{{{P}}}Relationship" for r in rels),
         "document_relationships_unresolved")
    ids = {r.get("Id") for r in rels}
    doc = Document(BytesIO(data))
    root = doc._element
    for node in root.iter():
        for key, rid in node.attrib.items():
            if key.startswith("{" + R + "}"):
                need(rid in ids, "unbound_document_relationship")
    parts = [r for r in rels if r.get("Type") == R + "/styles"]
    need(len(parts) == 1 and parts[0].get("Target") == "styles.xml"
         and parts[0].get("TargetMode") is None, "styles_relationship_unresolved")
    observe_bindings(doc, archive, parse(archive.read(SETTINGS)), story_sections(doc, archive))


def _marker_guard(saved, rels):
    """A paragraph with no text runs can still print a list label."""
    unresolved = "new_story_style_unresolved"
    numbering = "new_story_numbering_unresolved"

    def optional(reltype, part, root):
        matches = [r for r in rels if r.get("Type") == reltype]
        path = "word/" + part
        if not matches and path not in saved.namelist():
            return None
        need(len(matches) == 1 and matches[0].get("Target") == part
             and matches[0].get("TargetMode") is None and path in saved.namelist(), unresolved)
        node = parse(saved.read(path))
        need(node.tag == Q(root), unresolved)
        return node

    nums = optional(R + "/numbering", "numbering.xml", "numbering")
    linked = {s.get(Q("val")) for s in nums.iter(Q("pStyle"))} if nums is not None else set()
    effects = optional("http://schemas.microsoft.com/office/2007/relationships/stylesWithEffects",
                       "stylesWithEffects.xml", "styles")
    tables = []
    for root in (parse(saved.read("word/styles.xml")), effects):
        if root is None:
            continue
        entries = root.findall(Q("style"))
        styles = {s.get(Q("styleId")): s for s in entries}
        need(root.tag == Q("styles") and styles and all(styles) and len(styles) == len(entries), "ambiguous_style_id")
        for defaults in root.findall(Q("docDefaults")):
            need(not any(True for _ in defaults.iter(Q("numPr"), Q("numId"), Q("pStyle"))), numbering)
        tables.append(styles)

    def check(node):
        prefix, kind = ("p", "paragraph") if node.tag == Q("p") else ("tbl", "table")
        props = node.findall(Q(prefix + "Pr"))
        refs = node.findall(Q(prefix + "Pr") + "/" + Q(prefix + "Style"))
        need(len(props) <= 1 and len(refs) <= 1, unresolved)
        if refs:
            key = refs[0].get(Q("val"))
            need(key in tables[0], unresolved)
        else:
            keys = []
            for styles in tables:
                defaults = [k for k, s in styles.items() if s.get(Q("type")) == kind and field_flag(s, "default")]
                need(len(defaults) == 1, unresolved)
                keys.extend(defaults)
            need(len(set(keys)) == 1, unresolved)
            key = keys[0]
        # An effects part may omit ordinary styles. Check both definitions of
        # every used ID, including parents and conditional table properties.
        pending, visited = [key], set()
        while pending:
            sid = pending.pop()
            need(sid and sid in tables[0] and sid not in visited, unresolved)
            visited.add(sid)
            parents = set()
            for styles in tables:
                if sid not in styles:
                    continue
                style = styles[sid]
                need(style.get(Q("type")) == kind, unresolved)
                need(sid not in linked and not any(True for _ in style.iter(Q("numPr"), Q("numId"), Q("pStyle"))),
                     numbering)
                base = style.findall(Q("basedOn"))
                need(len(base) <= 1, unresolved)
                if base:
                    parents.add(base[0].get(Q("val")))
            need(len(parents) <= 1, unresolved)
            pending.extend(parents)
    return check


def _text_free(story, role, marker_guard):
    need(story.tag == Q("hdr" if role == "header" else "ftr")
         and any(True for _ in story.iter(Q("p"))), "new_story_not_blank")
    for node in story.iter():
        need(not (node.text or "").strip() and not (node.tail or "").strip()
             and all(c.tag in CHILDREN.get(node.tag, ()) for c in node)
             and set(node.attrib).issubset(ATTRIBUTES.get(node.tag, ())), "new_story_not_blank")
        if node.tag in (Q("p"), Q("tbl")):
            marker_guard(node)


def _positions(raw):
    """Map direct section children to bytes without serializing Word's XML."""
    reader = expat.ParserCreate(namespace_separator="}")
    depth, active, offsets = 0, None, []
    tag = W + "}sectPr"

    def start(name, attrs):
        nonlocal depth, active
        if name == tag:
            need(active is None, "nested_section")
            active = depth
            offsets.append([])
        elif active is not None and depth == active + 1:
            offsets[-1].append(reader.CurrentByteIndex)
        depth += 1

    def end(name):
        nonlocal depth, active
        depth -= 1
        if name == tag:
            offsets[-1].append(reader.CurrentByteIndex)
            active = None

    reader.StartElementHandler, reader.EndElementHandler = start, end
    reader.Parse(raw, True)
    return offsets


def _off(root, name):
    markers = list(root.iter(Q(name)))
    need(not markers or (len(markers) == 1 and markers[0].getparent() is root
         and not len(markers[0]) and set(markers[0].attrib) == {Q("val")}
         and not (markers[0].text or "").strip() and not val(markers[0])),
         "first_or_even_scope_unresolved")


def _utc_stamp(value):
    # Office can emit seven fractional digits. Keep all of them for ordering.
    matched = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", value or "", re.ASCII)
    need(matched, "core_modified_time_unresolved")
    return datetime.fromisoformat(matched[1]), (matched[2] or "").ljust(9, "0")


def _only_save_metadata(baseline, saved):
    """Allow only a revision ID increment and ordinary core save metadata."""
    a, b = [parse(z.read(SETTINGS)) for z in (baseline, saved)]
    _off(a, "evenAndOddHeaders")
    _off(b, "evenAndOddHeaders")
    if not same(a, b):
        need(len(a.findall(Q("rsids"))) == len(b.findall(Q("rsids"))) == 1, "settings_changed")
        older, newer = a.find(Q("rsids")), b.find(Q("rsids"))
        known = {n.get(Q("val")) for n in older}
        additions = [n for n in newer if n.get(Q("val")) not in known]
        need(len(additions) == 1, "revision_id_change_unresolved")
        n = additions[0]
        need(n.tag == Q("rsid") and set(n.attrib) == {Q("val")} and not len(n)
             and not n.text and re.fullmatch("[0-9A-Fa-f]{8}", n.get(Q("val"))), "revision_id_change_unresolved")
        newer.remove(n)
        need(same(a, b), "settings_changed")
    if CORE in baseline.namelist() and baseline.read(CORE) != saved.read(CORE):
        a, b = [parse(z.read(CORE)) for z in (baseline, saved)]
        tag = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
        changed = tag + "revision"
        modified = "{http://purl.org/dc/terms/}modified"
        need(a.tag == b.tag == tag + "coreProperties", "core_root_unresolved")
        for key in (changed, modified):
            need(len(a.findall(key)) == len(b.findall(key)) == 1, "core_property_change_unresolved")
            previous, current = a.find(key), b.find(key)
            need(not len(previous) and not len(current), "core_property_change_unresolved")
            if key == changed:
                need(all(re.fullmatch("[0-9]{1,10}", item.text or "") for item in (previous, current))
                     and int(current.text) == int(previous.text) + 1, "core_revision_unresolved")
            else:
                need(_utc_stamp(current.text) >= _utc_stamp(previous.text), "core_modified_time_unresolved")
            current.text = previous.text
        need(same(a, b), "core_properties_changed")


def _blank_stories(baseline, saved, additions):
    """Each new reference must own a new, local, text-free header or footer."""
    old, new = set(baseline.namelist()), set(saved.namelist())
    need(old < new and len(new - old) == len(additions), "story_count_unresolved")
    need(all(baseline.read(k) == saved.read(k) for k in old - {DOC, RELS, TYPES, SETTINGS, CORE}),
         "other_member_changed")
    _only_save_metadata(baseline, saved)
    rels, types = parse(saved.read(RELS)), parse(saved.read(TYPES))
    marker_guard = _marker_guard(saved, rels)
    by_id = {r.get("Id"): r for r in rels}
    claimed = set()
    for ref in additions:
        role = "header" if ref.tag == Q("headerReference") else "footer"
        rid = ref.get(RID)
        part = part_for(saved, by_id, rid, role)
        rel = by_id[rid]
        need(part in new - old and part not in claimed and rel.tag == f"{{{P}}}Relationship"
             and set(rel.attrib) == {"Id", "Type", "Target"} and not len(rel) and not rel.text,
             "new_story_relationship_unresolved")
        claimed.add(part)
        rels.remove(rel)
        matches = [n for n in types if n.get("PartName") == "/" + part]
        mime = f"application/vnd.openxmlformats-officedocument.wordprocessingml.{role}+xml"
        need(len(matches) == 1 and matches[0].tag == f"{{{C}}}Override" and not len(matches[0])
             and not matches[0].text and matches[0].attrib == {"PartName": "/" + part, "ContentType": mime},
             "story_type_unresolved")
        types.remove(matches[0])
        _text_free(parse(saved.read(part)), role, marker_guard)
    need(same(rels, parse(baseline.read(RELS))) and same(types, parse(baseline.read(TYPES))),
         "other_relationship_or_type_changed")


def _order(baseline, saved, expected):
    before, raw = baseline.read(DOC), saved.read(DOC)
    base, tree = parse(before), parse(raw)
    first, last = [unique_section_elements(d.find(Q("body"))) for d in (base, tree)]
    need(tree.getroottree().docinfo.encoding.lower().replace("-", "") == "utf8", "preview_encoding_unsupported")
    offsets = _positions(raw)
    need(len(first) == len(last) == len(offsets), "section_count_changed")
    moves, added, inherited = [], [], set()
    pieces, reduced = [], []
    cursor = 0
    for number, (old, section, starts) in enumerate(zip(first, last, offsets), 1):
        need(not inspect_section_order(old)[1], "baseline_order_invalid")
        _off(old, "titlePg")
        _off(section, "titlePg")
        for kind in ("header", "footer"):
            if "default" in refs(old, kind):
                inherited.add(kind)
            refs(section, kind)
        if number not in expected:
            need(not inspect_section_order(section)[1], "unexpected_section_order")
            continue
        extra = list(section)[len(old):]
        need(len(starts) == len(section) + 1 and all(n.tag in RANK for n in section)
             and len(old) and old[-1].tag == Q("docGrid") and 1 <= len(extra) <= 2,
             "preview_suffix_unresolved")
        for node in extra:
            need(node.tag in REFERENCES and not len(node) and not node.text and not node.tail
                 and set(node.attrib) == {Q("type"), RID} and node.get(Q("type")) == "default",
                 "preview_reference_unresolved")
            need(("header" if node.tag == Q("headerReference") else "footer") not in inherited,
                 "previous_binding_would_be_hidden")
        added.extend(extra)
        index = next(i for i, child in enumerate(old) if child.tag not in REFERENCES)
        at, lo, hi = starts[index], starts[len(old)], starts[-1]
        need(cursor <= at < lo < hi <= len(raw), "preview_span_unresolved")
        span = raw[lo:hi]
        pieces.extend((raw[cursor:at], span, raw[at:lo]))
        reduced.append(raw[cursor:lo])
        cursor = hi
        moves.append(dict(section=number, count=len(extra), original_offset=lo, new_offset=at,
                          bytes=hi - lo, sha256=digest(span)))
    need([m["section"] for m in moves] == expected and b"".join(reduced) + raw[cursor:] == before,
         "baseline_does_not_match_removed_spans")
    edited = b"".join(pieces) + raw[cursor:]
    _blank_stories(baseline, saved, added)
    need(normalize_sections(last) == len(expected) and same(tree, parse(edited)), "order_scope_unresolved")
    return edited, moves


def _audit(path, bound, issues):
    a = audit_docx(path)
    found = [(i["code"], i.get("evidence", {}).get("section")) for i in a["findings"]]
    need(a["artifact_sha256"] == bound and found == [("section_property_order", i-1) for i in issues]
         and a["compatible"] == (not issues), "static_scope_unresolved")


def prepare_preview_order(baseline, saved, destination, *, baseline_sha256, saved_sha256, expected_sections):
    """Require a witnessed pair, quarantine the invalid save, and create a fresh candidate only."""
    report = dict(protocol="preview_reference_order_candidate_v1", status="hold",
                  native_verified=False, submission_ready=False, native_live_update_pass=False,
                  toc_repair=False, school_verified=False, findings=[])
    temp = None
    try:
        baseline, saved, destination = map(Path, (baseline, saved, destination))
        need(destination.suffix.lower() == ".docx" and not destination.exists() and not destination.is_symlink()
             and destination.resolve() not in (baseline.resolve(), saved.resolve()), "destination_must_be_new")
        need(isinstance(expected_sections, list) and expected_sections
             and all(type(i) is int and i > 0 for i in expected_sections)
             and expected_sections == sorted(set(expected_sections)), "expected_sections_unresolved")
        b, s = baseline.read_bytes(), saved.read_bytes()
        sha_check(b, baseline_sha256, "baseline_sha256_mismatch")
        sha_check(s, saved_sha256, "saved_sha256_mismatch")
        with ZipFile(BytesIO(b)) as old, ZipFile(BytesIO(s)) as new:
            for z, data in ((old, b), (new, s)):
                check_cache_write_scope(z)
                need(len({n.casefold() for n in z.namelist()}) == len(z.namelist()), "package_part_collision")
                _bindings(z, data)
            edited, moves = _order(old, new, expected_sections)
            _audit(baseline, baseline_sha256, [])
            _audit(saved, saved_sha256, expected_sections)
            with NamedTemporaryFile(dir=destination.parent, suffix=".docx", delete=False) as f:
                temp = Path(f.name)
            with ZipFile(temp, "w") as out:
                out.comment = new.comment
                for info in new.infolist():
                    out.writestr(copy(info), edited if info.filename == DOC else new.read(info.filename))
            with ZipFile(temp) as out:
                need(out.testzip() is None and out.namelist() == new.namelist()
                     and out.comment == new.comment and out.read(DOC) == edited
                     and all(out.read(n) == new.read(n) for n in new.namelist() if n != DOC),
                     "order_candidate_readback_failed")
        token = digest(temp.read_bytes())
        _audit(temp, token, [])
        sha_check(baseline.read_bytes(), baseline_sha256, "baseline_changed")
        sha_check(saved.read_bytes(), saved_sha256, "saved_changed")
        os.link(temp, destination)
        report.update(status="candidate_requires_native_review", baseline_sha256=baseline_sha256,
                      saved_sha256=saved_sha256, candidate_sha256=token, changed_sections=expected_sections,
                      moves=moves, changed_parts=[DOC],
                      required_followups=["verify the exact saved download and each previously blank story",
                                          "check the editor and a same-revision print again before any further preparation"])
    except Hold as exc:
        report["findings"] = [str(exc)]
    except (KeyError, ValueError, TypeError, IndexError, LookupError, OSError, BadZipFile, RuntimeError,
            CompressionError, ET.LxmlError, expat.ExpatError, OverflowError, PackageNotFoundError):
        report["findings"] = ["preview_order_unresolved"]
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "saved", "candidate"):
        p.add_argument(name, type=Path)
    p.add_argument("--baseline-sha256", required=True)
    p.add_argument("--saved-sha256", required=True)
    p.add_argument("--expected-section", type=int, action="append", required=True)
    a = p.parse_args()
    r = prepare_preview_order(a.baseline, a.saved, a.candidate, baseline_sha256=a.baseline_sha256,
                              saved_sha256=a.saved_sha256, expected_sections=a.expected_section)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["status"] == "candidate_requires_native_review" else 2


if __name__ == "__main__":
    raise SystemExit(main())
