#!/usr/bin/env python3
"""Read-only, same-object comparison of two native TOC exports.

This audits file bytes and compares explicitly supplied host observations. It
does not authenticate the operator, determine pages from OOXML, run refresh,
or grant native/document acceptance.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.text.paragraph import Paragraph
from lxml import etree
from semantic_contract import strict_json_read
from toc_refresh import BLOCKED, W
from visible_instance_format import collect_visible_instance_format

DOC = "word/document.xml"
META = {"docProps/core.xml", "docProps/custom.xml", "word/settings.xml"}
MAIN_PROPERTIES = {"font.size_pt", "font.bold", "paragraph.alignment"}
FONT_PROPERTIES = {"font.latin", "font.cjk", "font.complex"}
PAGEREF = re.compile(r'PAGEREF\s+(?:"([^"]+)"|([^\s"\\]+))\s+\\h', re.I)
HYPERLINK = re.compile(r'HYPERLINK\s+\\l\s+(?:"([^"]+)"|([^\s"\\]+))', re.I)


class ReviewRequired(ValueError):
    def __init__(self, finding, details=None):
        self.finding, self.details = finding, details
        super().__init__(finding)


def require(condition, finding, details=None):
    if not condition:
        raise ReviewRequired(finding, details)


def digest(data):
    return sha256(data).hexdigest()


def visible_text(node):
    return "".join(item.text or "" for item in node.iter(W + "t"))


def ancestor(node, tag):
    return next(node.iterancestors(W + tag), None)


def xml(archive, part):
    return etree.fromstring(archive.read(part), etree.XMLParser(resolve_entities=False, no_network=True))


def c14n(root):
    return etree.tostring(root, method="c14n")


def fields(body):
    stack, result = [], []
    for item in body.iter():
        if item.tag == W + "fldChar":
            kind = item.get(W + "fldCharType")
            if kind == "begin":
                current = {"begin": item, "parent": stack[-1] if stack else None,
                           "instruction": [], "cache": [], "separator": None}
                stack.append(current)
                result.append(current)
            elif kind == "separate":
                require(stack and stack[-1]["separator"] is None, "field_structure_unresolved")
                stack[-1]["separator"] = item
            elif kind == "end":
                require(stack and stack[-1]["separator"] is not None, "field_structure_unresolved")
                current = stack.pop()
                current["end"] = item
                current["code"] = "".join(current["instruction"]).strip()
                require(current["code"], "field_structure_unresolved")
            else:
                raise ReviewRequired("field_structure_unresolved")
        elif item.tag == W + "instrText":
            require(stack and stack[-1]["separator"] is None, "field_structure_unresolved")
            stack[-1]["instruction"].append(item.text or "")
        elif item.tag == W + "t" and stack and stack[-1]["separator"] is not None:
            stack[-1]["cache"].append(item)
    require(not stack, "field_structure_unresolved")
    return result


def tocs(body, parsed, count):
    scopes = [f for f in parsed if re.match(r"TOC\b", f["code"], re.I)]
    simple_tocs = [n for n in body.iter(W + "fldSimple")
                   if re.match(r"\s*TOC\b", n.get(W + "instr", ""), re.I)]
    require(not simple_tocs and len(scopes) == count, "toc_scope_count_unresolved")
    return scopes


def title_property_key(paragraph):
    return " ".join(visible_text(paragraph).split())


def check_title(doc, body, toc, contract):
    gallery = ancestor(toc["begin"], "sdt")
    field_p = ancestor(toc["begin"], "p")
    require(toc["parent"] is None and gallery is not None and gallery.getparent() is body
            and field_p is not None and ancestor(toc["end"], "sdt") is gallery,
            "toc_container_unresolved")
    container = field_p.getparent()
    require(container is not None and container.tag == W + "sdtContent"
            and container.getparent() is gallery, "toc_container_unresolved")
    requested = " ".join(contract["text"].split())
    preamble = [n for n in list(container)[:container.index(field_p)] if n.tag == W + "p"]
    authored = [n for n in preamble if title_property_key(n) == requested]
    for sibling in (gallery.getprevious(), gallery.getnext()):
        if sibling is not None and sibling.tag == W + "p" and title_property_key(sibling) == requested:
            raise ReviewRequired("adjacent_duplicate_title")
    require(len(authored) == 1, "title_binding_unresolved")
    title = authored[0]
    require(not any(n.tag in BLOCKED or n.tag in (W + "fldChar", W + "fldSimple")
                    for n in title.iter()), "title_binding_unresolved")
    para = list(doc._element.body.iter(W + "p"))[list(body.iter(W + "p")).index(title)]
    expected = contract["properties"]
    require(isinstance(expected, dict) and MAIN_PROPERTIES <= set(expected)
            and set(expected) <= MAIN_PROPERTIES | FONT_PROPERTIES, "title_contract_incomplete")
    data = collect_visible_instance_format(doc, {"toc_title": [Paragraph(para, doc._body)]},
                                          property_paths_by_role={"toc_title": tuple(expected)})
    known = data["role_observability"]["toc_title"]
    require(all(known.get(k, {}).get("observed") is True for k in expected),
            "title_effective_format_unresolved")
    actual = data["actual_by_role"]["toc_title"]
    mismatches = [k for k, v in expected.items()
                  if actual.get(k.split(".")[0], {}).get(k.split(".")[1]) != v]
    require(not mismatches, "title_format_changed", sorted(mismatches))
    return tuple(title_property_key(p) for p in preamble if title_property_key(p))


def page_rows(body, parsed, toc):
    related, output = [], []
    order = {node: index for index, node in enumerate(body.iter())}
    require(not any(n.tag in BLOCKED or n.tag == W + "fldSimple"
                    for n in ancestor(toc["begin"], "sdt").iter()), "toc_field_scope_unresolved")
    for f in parsed:
        target = f
        while target["parent"] is not None and target is not toc:
            target = target["parent"]
        if target is toc:
            related.append(f)
    for f in related:
        marker = f["begin"]
        require(not any(marker.get(W + k, "").casefold() not in ("", "0", "false", "off")
                        for k in ("fldLock", "dirty")), "toc_field_locked_or_dirty")
    starts, ends = list(body.iter(W + "bookmarkStart")), list(body.iter(W + "bookmarkEnd"))
    for f in related:
        match = PAGEREF.fullmatch(f["code"])
        if not match:
            continue
        anchor = next(x for x in match.groups() if x is not None)
        link = f["parent"]
        link_match = HYPERLINK.fullmatch(link["code"]) if link is not None else None
        require(link_match and link["parent"] is toc and anchor in link_match.groups()
                and ancestor(link["begin"], "p") is ancestor(f["begin"], "p")
                and order[toc["separator"]] < order[link["begin"]]
                and order[link["separator"]] < order[f["begin"]], "link_pageref_mismatch")
        heading = "".join(n.text or "" for n in link["cache"])
        require(len(f["cache"]) == 1 and f["cache"][0].text, "cached_page_unresolved")
        targets = [n for n in starts if n.get(W + "name") == anchor]
        require(len(targets) == 1, "bookmark_target_unresolved")
        start = targets[0]
        identifier = start.get(W + "id")
        paragraph = ancestor(start, "p")
        end = [n for n in ends if n.get(W + "id") == identifier]
        same_id = [n for n in starts if n.get(W + "id") == identifier]
        require(identifier and paragraph is not None and paragraph.getparent() is body
                and len(end) == len(same_id) == 1 and ancestor(end[0], "p") is paragraph
                and visible_text(paragraph) == heading, "bookmark_target_unresolved")
        tree = list(paragraph.iter())
        require(tree.index(start) < tree.index(end[0]), "bookmark_target_unresolved")
        output.append((anchor, heading, f["cache"][0]))
    require(output and len(related) == 1 + 2 * len(output)
            and len({r[0] for r in output}) == len(output), "toc_rows_unresolved")
    return output


def table_cell_entries(body, parsed, toc):
    """Identify table-cell destinations consumed by a single exact TOC envelope."""
    from collections import Counter
    order = {node: n for n, node in enumerate(body.iter())}
    require(toc["separator"] is not None, "toc_field_scope_unresolved")
    lower, upper = order[toc["separator"]], order[toc["end"]]
    marks = {}
    for mark in body.iter(W + "bookmarkStart"):
        marks.setdefault(mark.get(W + "name"), []).append(mark)
    # A native refresh can serialize links as nested fields or w:hyperlink.
    # Combine references by row and anchor so a matching PAGEREF isn't counted twice.
    row_targets = set()
    for node in body.iter(W + "hyperlink"):
        anchor = node.get(W + "anchor")
        if anchor and lower < order[node] < upper:
            row_targets.add((ancestor(node, "p"), anchor))
    for field in parsed:
        if lower < order[field["begin"]] < order[field["end"]] < upper:
            for pattern in (PAGEREF, HYPERLINK):
                match = pattern.fullmatch(field["code"])
                if match:
                    row_targets.add((ancestor(field["begin"], "p"), next(x for x in match.groups() if x is not None)))
    table_targets = Counter()
    for _, anchor in row_targets:
        targets = marks.get(anchor, [])
        require(len(targets) == 1, "bookmark_target_unresolved")
        target = targets[0]
        if ancestor(target, "tc") is not None:
            paragraph = ancestor(target, "p")
            require(paragraph is not None, "bookmark_target_unresolved")
            # Position disambiguates two different cells with equal displayed labels.
            table_targets[(paragraph.getroottree().getpath(paragraph), title_property_key(paragraph))] += 1
    return table_targets


def drop_caret(root):
    starts = [n for n in root.iter(W + "bookmarkStart") if n.get(W + "name") == "_GoBack"]
    require(len(starts) <= 1, "caret_bookmark_unresolved")
    if starts:
        start = starts[0]
        identifier = start.get(W + "id")
        all_starts = [n for n in root.iter(W + "bookmarkStart") if n.get(W + "id") == identifier]
        ends = [n for n in root.iter(W + "bookmarkEnd") if n.get(W + "id") == identifier]
        # A collapsed caret has adjacent sibling markers and no range metadata.
        require(identifier and len(ends) == len(all_starts) == 1
                and start.getnext() is ends[0]
                and set(start.attrib) == {W + "name", W + "id"}
                and set(ends[0].attrib) == {W + "id"}, "caret_bookmark_unresolved")
        start.getparent().remove(start)
        ends[0].getparent().remove(ends[0])


def compare_package(before, after):
    members = before.namelist()
    require(len(set(members)) == len(members) == len(after.namelist())
            and set(members) == set(after.namelist()), "package_members_changed")
    require(all(before.read(n) == after.read(n) for n in members if n not in META | {DOC}),
            "document_supporting_parts_changed")
    settings = [xml(a, "word/settings.xml") for a in (before, after)]
    for root in settings:
        for n in root.findall(W + "rsids"):
            root.remove(n)
    require(c14n(settings[0]) == c14n(settings[1]), "settings_changed_beyond_edit_metadata")
    footers = [n for n in members if re.fullmatch(r"word/footer\d+\.xml", n)]
    require(any(re.match(r"^\s*PAGE\b", node.text or "", re.I)
                for part in footers for node in xml(before, part).iter(W + "instrText")),
            "page_footer_field_unverified")


def compare_rows(first, second, evidence):
    require([(a, h) for a, h, _ in first] == [(a, h) for a, h, _ in second],
            "bookmark_or_heading_changed")
    require(isinstance(evidence, list) and len(evidence) == len(first),
            "native_footer_or_row_binding_mismatch")
    for key in ("before_ref", "after_ref"):
        references = [item[key] for item in evidence]
        require(all(isinstance(ref, str) and ref.strip() for ref in references)
                and len(set(references)) == len(evidence), "native_footer_or_row_binding_mismatch")
    changed = []
    for (anchor, heading, old), (_, _, new), observed in zip(first, second, evidence):
        require((anchor, heading, old.text) == (observed["anchor"], observed["heading"], observed["before_cache"])
                and new.text == observed["printed_page_before"] == observed["printed_page_after"]
                and observed["before_ref"] != observed["after_ref"], "native_footer_or_row_binding_mismatch")
        if old.text != new.text:
            changed.append(anchor)
            old.text = new.text
    require(changed, "no_observed_recomputation")
    return changed


def review_result():
    return {"protocol": "native_toc_refresh_pair_audit/v1", "status": "review_required",
            "entire_table_update_verified": False, "submission_ready": False,
            "host_observations_authenticated": False}


def audit_pair(before, after, evidence):
    """Compare exact bytes. Report review on unsupported or ambiguous structures."""
    result = review_result()
    try:
        action = evidence["action"]
        require(action in ("page_numbers_only", "entire_table")
                and evidence["app"] in ("wps_web", "word_web")
                and isinstance(evidence["object_ref"], str) and evidence["object_ref"].strip()
                and evidence["saved_and_reopened"] is True, "action_unverified")
        result["action"] = action
        raws = [Path(p).read_bytes() for p in (before, after)]
        result["sha_pair"] = [digest(x) for x in raws]
        require(result["sha_pair"] == evidence["sha_pair"], "sha_pair_mismatch")
        contracts = evidence["titles"]
        require(isinstance(contracts, list) and contracts, "title_contract_incomplete")
        with ZipFile(BytesIO(raws[0])) as z1, ZipFile(BytesIO(raws[1])) as z2:
            require(all(len(z.namelist()) == len(set(z.namelist())) for z in (z1, z2)),
                    "package_members_changed")
            roots = [xml(z, DOC) for z in (z1, z2)]
            parsed, preambles = [], []
            for raw, root in zip(raws, roots):
                body = root.find(W + "body")
                require(body is not None, "toc_container_unresolved")
                tree = fields(body)
                scopes = tocs(body, tree, len(contracts))
                require(len({ancestor(f["begin"], "sdt") for f in scopes}) == len(scopes),
                        "toc_container_unresolved")
                doc = Document(BytesIO(raw))
                preambles.append([check_title(doc, body, toc, contract)
                                  for toc, contract in zip(scopes, contracts)])
                parsed.append((body, tree, scopes))
            require(preambles[0] == preambles[1], "toc_preamble_changed")
            if action == "entire_table":
                for idx in range(len(contracts)):
                    [old, new] = [table_cell_entries(body, tree, scopes[idx])
                                  for body, tree, scopes in parsed]
                    delta = new - old
                    require(not delta, "toc_table_cell_target_added",
                            [text for (_, text) in sorted(delta)])
                result["status"] = "title_preserved_only"
                return result
            require(len(contracts) == 1, "page_only_scope_unresolved")
            compare_package(z1, z2)
            rows = [page_rows(body, field_tree, scopes[0]) for body, field_tree, scopes in parsed]
            changed = compare_rows(*rows, evidence["rows"])
            for root in roots:
                drop_caret(root)
            require(c14n(roots[0]) == c14n(roots[1]), "body_or_layout_changed_beyond_page_cache")
        result.update(status="page_only_consistent", changed_anchors=changed)
    except ReviewRequired as exc:
        result["finding"] = exc.finding
        if exc.details is not None:
            result["details"] = exc.details
    except (AttributeError, KeyError, OSError, TypeError, ValueError, BadZipFile, etree.XMLSyntaxError) as exc:
        result.update(finding="invalid_input_or_document", error_type=type(exc).__name__)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--observations", type=Path, required=True)
    args = parser.parse_args()
    try:
        evidence = strict_json_read(args.observations)
    except (OSError, ValueError) as exc:
        report = review_result()
        report.update(finding="invalid_observations_file", error_type=type(exc).__name__)
    else:
        report = audit_pair(args.before, args.after, evidence)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if report["status"] == "review_required" else 0


if __name__ == "__main__":
    raise SystemExit(main())
