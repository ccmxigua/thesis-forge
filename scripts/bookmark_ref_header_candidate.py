"""Opt-in STYLEREF to REF diagnostic for independently owned section headers.

Only anonymous compatibility copies are in scope. Stable bookmarks supplement
existing TOC targets. The cached title must already match. A successful bind
does not establish real-time refresh, pagination, navigation or school acceptance.
"""
from __future__ import annotations

from collections import Counter
from copy import copy
from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as ET

from bookmark_ref_header_cache import bind_ref, ref_partition
from page_field_ops import inspect_docx
from saved_docx_guard import inspect_structure, check_title_runs
from word_web_header_candidate import (
    Q, digest, dynamic_partition, need, parse, refs, same, source_heading,
    unique_section_elements, xml,
)
from word_web_section_header_cache_refresh import part_for


def new_ids(z, bindings, first_id):
    """Reserve fresh bookmark names and ids, without capturing unresolved references."""
    need(isinstance(bindings, dict) and len(bindings) >= 2
         and all(type(i) is int and i >= 1 and isinstance(s, str)
                 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", s) for i, s in bindings.items()),
         "explicit_section_bookmark_bindings_required")
    proposed = {name.casefold() for name in bindings.values()}
    need(len(proposed) == len(bindings), "duplicate_proposed_bookmark")
    occupied, _ = inspect_structure(z, for_write=True, proposed=proposed)
    if first_id is None:
        first_id = max(occupied, default=0) + 1
    need(type(first_id) is int and first_id >= 1 and first_id + len(bindings) <= 2**31,
         "new_bookmark_id_unresolved")
    ids = list(range(first_id, first_id + len(bindings)))
    need(not occupied.intersection(ids), "bookmark_id_in_use")
    return ids


def mark_title(p, name, index):
    """Wrap the entire run sequence inside any existing whole-title bookmarks."""
    children = list(p)
    if children and children[0].tag == Q("pPr"):
        children.pop(0)
    outer = []
    while children and children[0].tag == Q("bookmarkStart"):
        start = children.pop(0)
        need(set(start.attrib) == {Q("name"), Q("id")}, "existing_bookmark_scope_unsupported")
        outer.append(start.get(Q("id")))
    for old_id in outer:
        need(children and children[-1].tag == Q("bookmarkEnd") and children[-1].get(Q("id")) == old_id,
             "existing_heading_bookmark_scope_unsupported")
        children.pop()
    check_title_runs(children)
    start = ET.Element(Q("bookmarkStart"), {Q("name"): name, Q("id"): str(index)})
    end = ET.Element(Q("bookmarkEnd"), {Q("id"): str(index)})
    children[0].addprevious(start)
    children[-1].addnext(end)


def change_instruction(raw, styles, heading, name):
    h, code, sid, mode, runs = dynamic_partition(raw, styles)
    need(mode == "first" and "\\" not in code, "styleref_switch_not_equivalent")
    title = source_heading(heading, {s.style_id: s for s in styles}, sid)
    need(title == "".join(r.find(Q("t")).text or "" for r in runs), "source_title_cache_not_exact")

    def set_code(root, value):
        simple = list(root.iter(Q("fldSimple")))
        instructions = list(root.iter(Q("instrText")))
        need(len(simple) + len(instructions) == 1, "split_field_code_unsupported")
        if simple:
            simple[0].set(Q("instr"), value)
        else:
            instructions[0].text = value

    set_code(h, f" REF {name} ")
    changed = xml(h)
    result, _, bound, _ = ref_partition(changed)
    need(bound == name, "ref_field_conversion_failed")
    set_code(result, code)
    need(same(result, parse(raw)), "non_instruction_change")
    return changed


def build_changes(z, raw, bindings, ids, before):
    doc = Document(BytesIO(raw))
    original = z.read("word/document.xml")
    root = parse(original)
    body = root.find(Q("body"))
    need(body is not None, "body_missing")
    sections = unique_section_elements(body)
    need(sorted(bindings) == list(range(min(bindings), len(sections)+1)),
         "terminal_body_sections_required")
    rel_doc = parse(z.read("word/_rels/document.xml.rels"))
    rels = {r.get("Id"): r for r in rel_doc}
    need(len(rels) == len(rel_doc) and None not in rels, "ambiguous_story_relationship")
    owners = Counter(part_for(z, rels, rid, "header")
                     for s in sections for rid in refs(s, "header").values())
    changes = {}
    for (section, name), new_id in zip(sorted(bindings.items()), ids):
        s = sections[section-1]
        hdr = refs(s, "header")
        need(set(hdr) == {"default"}, "explicit_default_header_required")
        header = part_for(z, rels, hdr["default"], "header")
        need(owners[header] == 1, "shared_header_unsupported")
        story = before["sections"][section-1]["stories"]["footer"].get("default")
        need(story and story["explicit"] and not story["broken_relationship"]
             and len(story["page_fields"]) == 1 and not story["malformed_fields"],
             "active_page_footer_unresolved")
        prev = sections[section-2] if section > 1 else None
        first = body[0] if prev is None else prev.getparent().getparent().getnext()
        need(first is not None and first.tag == Q("p"), "body_heading_absent")
        changes[header] = change_instruction(z.read(header), doc.styles, first, name)
        mark_title(first, name, new_id)
    changes["word/document.xml"] = xml(root)
    reverse = parse(changes["word/document.xml"])
    for el in list(reverse.iter(Q("bookmarkStart"), Q("bookmarkEnd"))):
        if int(el.get(Q("id"))) in ids:
            el.getparent().remove(el)
    need(same(reverse, parse(original)), "non_bookmark_body_change")
    return changes


def prepare_binding(source, destination, *, expected_sha, bindings, first_id=None):
    """Produce a new compatibility probe. Reopen and audit the exact bytes before publishing."""
    result = {"status": "hold", "school_scope": "diagnostic_only", "native_verified": False,
              "native_live_update_pass": False, "submission_ready": False, "toc_repair": False,
              "findings": []}
    src, dest = Path(source), Path(destination)
    tmp = None
    try:
        need(src.suffix.lower() == ".docx" and src.is_file() and not src.is_symlink(), "source_unresolved")
        need(dest.suffix.lower() == ".docx" and not os.path.lexists(dest)
             and dest.resolve() != src.resolve(), "destination_must_be_new")
        raw = src.read_bytes()
        need(digest(raw) == expected_sha, "source_sha256_mismatch")
        with ZipFile(BytesIO(raw)) as z:
            ids = new_ids(z, bindings, first_id)
            before = inspect_docx(src, archive=z)
            need(not before["findings"], "source_section_audit_failed")
            changes = build_changes(z, raw, bindings, ids, before)
            with NamedTemporaryFile(dir=dest.parent, suffix=".docx", delete=False) as file:
                tmp = Path(file.name)
            with ZipFile(tmp, "w") as outzip:
                outzip.comment = z.comment
                for info in z.infolist():
                    name = info.filename
                    outzip.writestr(copy(info), changes[name] if name in changes else z.read(name))
            with ZipFile(tmp) as check:
                need(z.namelist() == check.namelist() and check.testzip() is None
                     and {n for n in z.namelist() if z.read(n) != check.read(n)} == set(changes),
                     "unapproved_member_change")
                observations = bind_ref(check, tmp.read_bytes(), bindings)
                need(all(row["cached"] == row["source_title"] for row in observations),
                     "ref_cache_not_exact")
        after = inspect_docx(tmp)
        need(not after["findings"] and before["section_count"] == after["section_count"],
             "candidate_section_audit_failed")
        for a, b in zip(before["sections"], after["sections"]):
            need(all(a[k] == b[k] for k in ("page_number", "titlePg", "evenAndOdd"))
                 and a["stories"]["footer"] == b["stories"]["footer"],
                 "candidate_page_footer_contract_changed")
        need(src.read_bytes() == raw, "source_changed")
        out_sha = digest(tmp.read_bytes())
        os.link(tmp, dest)
        result.update(status="candidate_requires_native_review", changed_parts=sorted(changes),
                      observations=observations, bookmark_ids=ids, source_sha256=expected_sha,
                      candidate_sha256=out_sha)
    except (OSError, ValueError, KeyError, BadZipFile, PackageNotFoundError, ET.XMLSyntaxError) as exc:
        result["findings"].append(str(exc))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return result
