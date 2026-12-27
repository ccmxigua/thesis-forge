"""Reversible, explicitly anonymous pre-TOC probe for section-local STYLEREF.

Only the selected heading pStyle, the new derived paragraph style and its
existing header operand may change. This cannot certify native live updates.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import copy
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as ET

from native_toc_folio_gate import footer_identity
from page_field_ops import _style_toc_ids, inspect_docx
from saved_docx_guard import (
    check_footer, check_style_defaults, check_title_runs, check_visibility, inspect_structure,
)
from word_web_header_candidate import (
    N, Q, digest, dynamic_partition, effective_pflag, field_flag, has_fields, need, parse,
    refs, same, source_heading, style_chain, style_id, unique_section_elements, val, xml,
)
from word_web_section_header_cache_refresh import part_for

DOCUMENT = "word/document.xml"
STYLES = "word/styles.xml"
NAME = r"[A-Za-z][A-Za-z0-9_]{0,39}"
BASE = "Heading1"


def proposed_names(bindings):
    need(type(bindings) is dict and len(bindings) >= 2
         and all(type(i) is int and i > 0 and type(n) is str and re.fullmatch(NAME, n)
                 for i, n in bindings.items()), "explicit_chapter_bindings_required")
    names = {n.casefold() for n in bindings.values()}
    need(len(names) == len(bindings), "duplicate_proposed_style")
    need(not any(re.fullmatch(r"(?:heading[1-9]|toc(?:heading|[1-9]))", n) for n in names),
         "reserved_heading_or_toc_style")
    return names


def inspect_scope(z, proposed, selected, footers):
    """Avoid binding a pre-existing unresolved reference, even outside the body."""
    style_keys = {Q(n) for n in ("pStyle", "rStyle", "tblStyle", "basedOn", "next",
                                 "link", "numStyleLink", "styleLink", "defaultTableStyle")}
    for part in z.namelist():
        if not part.startswith("word/") or not part.endswith(".xml"):
            continue
        root = parse(z.read(part))
        for item in root.iter():
            keys = []
            if item.tag == Q("style"):
                keys.append(item.get(Q("styleId"), ""))
                keys.extend(item.xpath("./w:name/@w:val", namespaces=N))
                for aliases in item.xpath("./w:aliases/@w:val", namespaces=N):
                    for alias in aliases.split(","):
                        need("".join(alias.split()).casefold() != BASE.casefold(),
                             "ambiguous_heading_alias")
                        keys.append(alias)
            elif item.tag == Q("lsdException"):
                keys.append(item.get(Q("name"), ""))
            elif item.tag in style_keys:
                keys.append(item.get(Q("val"), ""))
            if keys:
                need(not proposed.intersection("".join(s.split()).casefold() for s in keys),
                     "proposed_style_already_used_or_referenced")
        if has_fields(root) and part not in selected:
            need(part in footers and root.tag == Q("ftr"), "pre_toc_field_scope_unresolved")
            footer_identity(root)


def find_headings(body, styles, sections, bindings, default):
    """Only direct level-one chapter starts in a contiguous terminal section run."""
    need(sorted(bindings) == list(range(min(bindings), len(sections)+1)),
         "terminal_chapter_bindings_required")
    start, found = 0, {}
    for i, sec in enumerate(sections, 1):
        end = body.index(sec if sec is body[-1] else sec.getparent().getparent())
        children = body[start:end+1]
        first = start
        start = end+1
        if i not in bindings:
            continue
        typ, pn = sec.find(Q("type")), sec.find(Q("pgNumType"))
        need(all(len(sec.findall(Q(k))) <= 1 for k in ("type", "pgNumType"))
             and (typ is None or typ.get(Q("val")) == "nextPage") and sec.find(Q("titlePg")) is None,
             "chapter_boundary_unsupported")
        need(pn is None or (set(pn.attrib) <= {Q("fmt"), Q("start")}
                             and pn.get(Q("fmt"), "decimal") == "decimal"), "body_decimal_required")
        if i == min(bindings):
            need(pn is not None and re.fullmatch("[1-9][0-9]*", pn.get(Q("start"), "")),
                 "explicit_first_body_start_required")
        else:
            need(pn is None or pn.get(Q("start")) is None, "later_body_restart_unsupported")
        need(children and children[0].tag == Q("p") and style_id(children[0]) == BASE,
             "section_must_begin_with_heading_one")
        p = children[0]
        for child in children:
            for other in child.iter(Q("p")):
                sid = style_id(other) or default
                need(sid in styles and styles[sid].type == 1, "chapter_style_unresolved")
                chain = [s.element for s in style_chain(sid, styles)]
                for source in [other, *chain]:
                    direct = source.findall(Q("pPr"))
                    levels = source.findall(f"{Q('pPr')}/{Q('outlineLvl')}")
                    need(len(direct) <= 1 and len(levels) <= 1, "ambiguous_outline")
                    if other is p:
                        if source is p and levels:
                            need(levels[0].get(Q("val")) == "0", "chapter_outline_overridden")
                    else:
                        need(not levels or levels[0].get(Q("val")) != "0", "extra_chapter_heading")
        need(not effective_pflag(p, "pageBreakBefore", styles, default), "chapter_extra_page_break")
        check_visibility(p, styles)
        children = list(p)
        need(children and children[0].tag == Q("pPr")
             and len(children[0].findall(Q("pStyle"))) == 1, "heading_style_reference_unresolved")
        children.pop(0)
        while children and children[0].tag == Q("bookmarkStart"):
            a, b = children[0], children[-1]
            need(set(a.attrib) == {Q("name"), Q("id")} and b.tag == Q("bookmarkEnd")
                 and a.get(Q("id")) == b.get(Q("id")), "whole_heading_bookmarks_only")
            children = children[1:-1]
        check_title_runs(children)
        title = source_heading(p, styles, BASE)
        need(title == "".join(t.text or "" for t in p.iter(Q("t"))), "title_normalization_unsupported")
        found[i] = (first, title)
    need(len({t for _, t in found.values()}) == len(bindings), "duplicate_chapter_title")
    return found


def set_code(header, code):
    fields = list(header.iter(Q("fldSimple"), Q("instrText")))
    need(len(fields) == 1, "split_instruction_unsupported")
    if fields[0].tag == Q("fldSimple"):
        fields[0].set(Q("instr"), code)
    else:
        fields[0].text = code


def derived_style(styles, name, following):
    st = ET.SubElement(styles, Q("style"), {Q("type"): "paragraph", Q("customStyle"): "1", Q("styleId"): name})
    for key, value in (("name", name), ("basedOn", BASE), ("next", following)):
        ET.SubElement(st, Q(key), {Q("val"): value})
    ET.SubElement(st, Q("qFormat"))
    ET.SubElement(ET.SubElement(st, Q("pPr")), Q("outlineLvl"), {Q("val"): "0"})


def changes_for(z, raw, bindings, proposed):
    inspect_structure(z, for_write=True)
    names = z.namelist()
    need(len(names) == len({n.casefold() for n in names}), "ambiguous_package_part")
    original = z.read(DOCUMENT)
    root = parse(original)
    # Preserve expanded empty text elements when this is the source serialization.
    if xml(root) != original:
        for t in root.iter(Q("t")):
            if t.text is None and not len(t):
                t.text = ""
        if xml(root) != original:
            root = parse(original)
    body = root.find(Q("body"))
    sections = unique_section_elements(body)
    need(all(x.tag in (Q("p"), Q("sectPr")) for x in body)
         and not has_fields(body) and not body.xpath(".//w:sdt|.//w:altChunk|.//w:txbxContent", namespaces=N),
         "plain_pre_toc_body_required")
    need(not any(True for _ in body.iter(Q("drawing"), Q("object"), Q("pict"), Q("subDoc"))),
         "embedded_story_unsupported")
    targets = {m.get(Q("name")) for m in body.iter(Q("bookmarkStart"))}
    for link in body.iter(Q("hyperlink")):
        need(set(link.attrib) == {Q("anchor")} and link.get(Q("anchor")) in targets,
             "plain_resolved_internal_hyperlinks_only")
    settings = parse(z.read("word/settings.xml"))
    need(len(settings.findall(Q("evenAndOddHeaders"))) <= 1
         and not val(settings.find(Q("evenAndOddHeaders")))
         and not val(settings.find(Q("updateFields"))) and settings.find(Q("linkStyles")) is None,
         "automatic_field_or_parity_scope_unsupported")
    style_root = parse(z.read(STYLES))
    doc = Document(BytesIO(raw))
    need(str(doc.part.partname) == "/" + DOCUMENT
         and str(doc.part.part_related_by(RT.STYLES).partname) == "/" + STYLES, "nonstandard_style_part")
    styles = {s.style_id: s for s in doc.styles}
    need(len(styles) == len(doc.styles) == len({s.casefold() for s in styles if s})
         and BASE in styles and styles[BASE].type == 1 and styles[BASE].name == "Heading 1",
         "heading_style_identity_unresolved")
    check_style_defaults(style_root, styles)
    need(not set(body.xpath(".//w:pStyle/@w:val", namespaces=N)).intersection(_style_toc_ids(style_root)),
         "preexisting_toc_style")
    need(not style_root.xpath("./w:docDefaults//w:numPr|./w:docDefaults//w:pageBreakBefore",
                              namespaces=N), "implicit_numbering_or_page_break")
    base = styles[BASE].element
    need(styles[BASE].builtin and not any(st.element.find(Q("autoRedefine")) is not None
                                          for st in style_chain(BASE, styles)),
         "custom_or_automatically_redefined_heading")
    need(base.xpath("./w:pPr/w:outlineLvl/@w:val") == ["0"]
         and len(base.findall(Q("name"))) == 1 and len(base.findall(Q("basedOn"))) == 1
         and len(base.findall(Q("next"))) == 1 and len(base.findall(Q("qFormat"))) == 1
         and val(base.find(Q("qFormat"))), "heading_basis_or_outline_unresolved")
    default = next((sid for sid, s in styles.items() if s.type == 1 and field_flag(s.element, "default")), None)
    following = base.find(Q("next")).get(Q("val"))
    need(default and following == default and base.find(Q("basedOn")).get(Q("val")) == default
         and default != BASE, "heading_next_style_unresolved")
    headings = find_headings(body, styles, sections, bindings, default)
    rels = {r.get("Id"): r for r in parse(z.read("word/_rels/document.xml.rels"))}
    owners = Counter(part_for(z, rels, rid, "header")
                     for sec in sections for rid in refs(sec, "header").values())
    footers = {part_for(z, rels, rid, "footer") for sec in sections for rid in refs(sec, "footer").values()}
    changes, rows = {}, []
    for i, name in sorted(bindings.items()):
        sec = sections[i-1]
        hdr, ftr = refs(sec, "header"), refs(sec, "footer")
        need(set(hdr) == set(ftr) == {"default"}, "explicit_default_header_and_footer_required")
        part = part_for(z, rels, hdr["default"], "header")
        need(owners[part] == 1 and "word/_rels/" + Path(part).name + ".rels" not in names,
             "shared_or_related_header")
        check_footer(z.read(part_for(z, rels, ftr["default"], "footer")), styles)
        h, code, sid, mode, runs = dynamic_partition(z.read(part), doc.styles)
        check_visibility(h, styles)
        need(sid == BASE and mode == "first" and "\\" not in code, "heading_one_operand_required")
        pos, title = headings[i]
        need(title == "".join(r.find(Q("t")).text or "" for r in runs), "source_cache_not_exact")
        body[pos].find(f"{Q('pPr')}/{Q('pStyle')}").set(Q("val"), name)
        derived_style(style_root, name, following)
        set_code(h, f' STYLEREF "{name}" ')
        changes[part] = xml(h)
        rows.append({"section": i, "header": part, "style": name, "body_index": pos,
                     "old_instruction": code, "title_sha256": digest(title.encode())})
    inspect_scope(z, proposed, set(changes), footers)
    changes.update({DOCUMENT: xml(root), STYLES: xml(style_root)})
    return changes, rows


def verify_inverse(z, check, saved, changes, rows):
    """Reopen every changed story, restore only authorized nodes and compare canonical XML."""
    inspect_structure(check, for_write=True)
    need(z.comment == check.comment and z.namelist() == check.namelist()
         and all(check.read(n) == (changes[n] if n in changes else z.read(n)) for n in z.namelist())
         and all(z.read(n) != changes[n] for n in changes), "candidate_member_mismatch")
    repl = Document(BytesIO(saved))
    doc = parse(check.read(DOCUMENT))
    body = doc.find(Q("body"))
    styles = parse(check.read(STYLES))
    for row in reversed(rows):
        name, part = row["style"], row["header"]
        heading = body[row["body_index"]]
        need(style_id(heading) == name and len(body.xpath(".//w:pStyle[@w:val=$style]", namespaces=N,
                                                          style=name)) == 1, "candidate_heading_scope_mismatch")
        title = source_heading(heading, {s.style_id: s for s in repl.styles}, name)
        h, code, sid, mode, runs = dynamic_partition(check.read(part), repl.styles)
        need(sid == name and mode == "first" and code == f' STYLEREF "{name}" '
             and digest(title.encode()) == row["title_sha256"]
             and title == "".join(r.find(Q("t")).text or "" for r in runs), "candidate_binding_mismatch")
        set_code(h, row["old_instruction"])
        need(same(h, parse(z.read(part))), "non_instruction_header_change")
        heading.find(f"{Q('pPr')}/{Q('pStyle')}").set(Q("val"), BASE)
        last = styles[-1]
        need(last.tag == Q("style") and last.get(Q("styleId")) == name
             and last.find(Q("basedOn")).get(Q("val")) == BASE
             and last.xpath("./w:pPr/w:outlineLvl/@w:val", namespaces=N) == ["0"], "unexpected_style")
        styles.remove(last)
    need(same(doc, parse(z.read(DOCUMENT))) and same(styles, parse(z.read(STYLES))),
         "unauthorized_body_or_style_change")


def prepare_candidate(source, destination, *, expected_sha, bindings, anonymous_control=False):
    result = {"status": "hold", "school_scope": "diagnostic_only", "native_verified": False,
              "native_live_update_pass": False, "submission_ready": False, "toc_repair": False,
              "findings": []}
    src, dst = Path(source), Path(destination)
    tmp = None
    try:
        need(anonymous_control is True, "anonymous_control_required")
        proposed = proposed_names(bindings)
        need(src.suffix.lower() == ".docx" and src.is_file() and not src.is_symlink(), "source_unresolved")
        need(dst.suffix.lower() == ".docx" and not os.path.lexists(dst)
             and dst.resolve() != src.resolve(), "destination_must_be_new")
        raw = src.read_bytes()
        need(digest(raw) == expected_sha, "source_sha256_mismatch")
        with ZipFile(BytesIO(raw)) as z:
            changes, rows = changes_for(z, raw, bindings, proposed)
            before = inspect_docx(src, archive=z)
            need(not before["findings"], "source_section_audit_failed")
            with NamedTemporaryFile(dir=dst.parent, suffix=".docx", delete=False) as file:
                tmp = Path(file.name)
                with ZipFile(file, "w") as out:
                    out.comment = z.comment
                    for info in z.infolist():
                        n = info.filename
                        out.writestr(copy(info), changes[n] if n in changes else z.read(n))
            saved = tmp.read_bytes()
            with ZipFile(BytesIO(saved)) as check:
                verify_inverse(z, check, saved, changes, rows)
                after = inspect_docx(tmp, archive=check)
            need(not after["findings"] and before["section_count"] == after["section_count"],
                 "candidate_section_audit_failed")
            for a, b in zip(before["sections"], after["sections"]):
                need(all(a[k] == b[k] for k in ("page_number", "titlePg", "evenAndOdd"))
                     and a["stories"]["footer"] == b["stories"]["footer"], "page_contract_changed")
        need(src.read_bytes() == raw and tmp.read_bytes() == saved, "source_or_candidate_changed")
        os.link(tmp, dst)
        result.update(status="candidate_requires_native_review", changed_parts=sorted(changes),
                      observations=rows, source_sha256=expected_sha, candidate_sha256=digest(saved),
                      inverse_xml_verified=True)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, BadZipFile,
            PackageNotFoundError, ET.XMLSyntaxError) as exc:
        result["findings"].append(str(exc))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--anonymous-control", action="store_true", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--binding", action="append", required=True, help="SECTION:newStyleId")
    args = parser.parse_args()
    bindings = {}
    for item in args.binding:
        match = re.fullmatch(r"([1-9][0-9]{0,8}):(" + NAME + ")", item)
        if not match or int(match[1]) in bindings:
            parser.error("invalid or duplicate section binding")
        bindings[int(match[1])] = match[2]
    result = prepare_candidate(args.source, args.destination, anonymous_control=args.anonymous_control,
                               expected_sha=args.source_sha256, bindings=bindings)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "candidate_requires_native_review" else 2


if __name__ == "__main__":
    raise SystemExit(main())
