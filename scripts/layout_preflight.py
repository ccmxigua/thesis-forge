#!/usr/bin/env python3
"""Read-only DOCX layout preflight. Keep rules, examples and author choices separate."""
from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.opc.exceptions import PackageNotFoundError
from docx.text.paragraph import Paragraph
from lxml import etree

from post_generation_format_audit import equal
from semantic_contract import sha256_file, strict_json_dumps, strict_json_read

PROFILE = Path(__file__).resolve().parents[1] / "resources/layout-profiles/tjufe-management-doctoral.json"
TITLE = {"h1": r"第\s*\d+\s*章", "h2": r"[\dA-Z]+\.\d+", "h3": r"[\dA-Z]+\.\d+\.\d+",
         "figure_title": r"图\s*(?:\d+-\d+|[A-Z]\d+)", "table_title": r"表\s*(?:\d+-\d+|[A-Z]\d+)"}
AUTHOR = "author"
STANDARD = "standard"
TEMPLATE = "template"


def supplied(value):
    return isinstance(value, str) and bool(value.strip())


def identify(spec, root):
    """Never infer a university, cohort or the effective edition from a filename."""
    selected = spec.get("profile", "generic")
    profile = strict_json_read(PROFILE) if selected == "tjufe-management-doctoral" else None
    missing, records = [], {}
    if selected != "generic" and profile is None:
        missing.append("profile.unsupported")
    for field in ("school", "degree", "cohort", "discipline", "language"):
        if not supplied(spec.get(field)):
            missing.append(field)
    if not re.fullmatch(r"[12][0-9]{3}", str(spec.get("cohort", ""))):
        missing.append("cohort.year")
    scope = spec.get("applicability")
    if not isinstance(scope, dict) or not all(supplied(scope.get(k)) for k in
                                               ("path", "sha256", "version", "locator", "basis")):
        missing.append("cohort.evidence")
    else:
        # The operator reads and cites the source. A packet date alone does
        # not establish whether a particular cohort is covered.
        try:
            if sha256_file(root / scope["path"]) != scope["sha256"]:
                missing.append("cohort.checksum")
        except OSError:
            missing.append("cohort.unreadable")
        if (type(scope.get("from_year")) is not int or type(scope.get("through_year")) is not int
                or "cohort.year" in missing
                or not 1000 <= scope["from_year"] <= int(spec["cohort"]) <= scope["through_year"] <= 2999):
            missing.append("cohort.outside_evidence")
    if profile:
        for field in ("school", "degree", "language", "packet"):
            if spec.get(field) != profile[field]:
                missing.append(field + ".mismatch")
        if spec.get("discipline") not in profile["disciplines"]:
            missing.append("discipline.mismatch")
    for kind in ("standard", "template"):
        rec = (spec.get("sources") or {}).get(kind, {})
        if not isinstance(rec, dict) or not all(supplied(rec.get(k)) for k in ("path", "version", "sha256")):
            missing.append(kind + ".record")
            continue
        path = root / rec["path"]
        try:
            digest = sha256_file(path)
        except OSError:
            missing.append(kind + ".unreadable")
            continue
        records[kind] = {"version": rec["version"], "sha256": digest}
        if rec["sha256"] != digest or (profile and profile["sources"][kind]["sha256"] != digest):
            missing.append(kind + ".checksum")
    if len(records) == 2 and records["standard"]["sha256"] == records["template"]["sha256"]:
        missing.append("sources.identical")
    if spec.get("conflicts"):
        missing.append("unresolved_conflict")
    return (profile if not missing else None), {
        "requested": selected, "applied": profile["id"] if profile and not missing else None,
        "details": {k: spec.get(k) for k in ("school", "degree", "cohort", "language", "discipline",
                                              "applicability", "packet", "conflicts")},
        "sources": records, "gaps": missing,
    }


def overlay(layers, name):
    """Merge serialized properties individually. Keep absent values observable."""
    values = {}
    for layer in layers:
        if layer is None:
            continue
        for element in layer.findall(qn("w:" + name)):
            values.update({etree.QName(k).localname: v for k, v in element.attrib.items()})
            if not element.attrib:
                values["val"] = "1"
    return values


def style_chain(style):
    seen, nodes = set(), []
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        nodes.insert(0, style.element)
        style = style.base_style
    return nodes


def twip(raw):
    return round(int(raw) / 20, 2) if raw is not None else None


def snapshot(paragraph, defaults):
    chain = style_chain(paragraph.style)
    properties = [defaults[0]] + [el.find(qn("w:pPr")) for el in chain] + [paragraph._p.pPr]
    spacing = overlay(properties, "spacing")
    ind = overlay(properties, "ind")
    # Word stores firstLineChars in 1/100 character units.
    result = {"alignment": overlay(properties, "jc").get("val", "left"),
              "outline": int(overlay(properties, "outlineLvl").get("val", 9)),
              "first": int(ind.get("firstLineChars", 0)) / 100 if "firstLineChars" in ind else None,
              "first_pt": twip(ind.get("firstLine", 0)),
              "other_indent": any(int(ind.get(k, 0)) != 0 for k in
                                  ("left", "right", "start", "end", "hanging", "hangingChars",
                                   "leftChars", "rightChars", "startChars", "endChars")),
              "exact_pt": twip(spacing.get("line")) if spacing.get("lineRule") == "exact" else None,
              "spacing": spacing, "runs": []}
    base = [defaults[1]] + [el.find(qn("w:rPr")) for el in chain]
    # Include text within hyperlinks. Skip embedded equations and drawings.
    for run in paragraph._p.xpath(".//w:r[w:t]"):
        text = "".join(t.text or "" for t in run.findall(qn("w:t")))
        if not text.strip():
            continue
        rp = run.find(qn("w:rPr"))
        rs = overlay([rp], "rStyle").get("val")
        styles = paragraph.part.document.styles
        char_style = styles.get_by_id(rs, 2) if rs else None
        layers = base + [s.find(qn("w:rPr")) for s in style_chain(char_style)] + [rp]
        fonts = overlay(layers, "rFonts")
        size = overlay(layers, "sz").get("val")
        result["runs"].append({
            "size": int(size) / 2 if size else None,
            **({"cjk": fonts.get("eastAsia")} if re.search(r"[\u3400-\u9fff]", text) else {}),
            **({"latin": fonts.get("ascii") or fonts.get("hAnsi")} if re.search("[a-zA-Z0-9]", text) else {})
        })
    return result


def classify(p, style_map, state, snap):
    text = p.text.strip()
    assigned = style_map.get(p.style.style_id) or style_map.get(p.style.name)
    if not text and not p._p.xpath(".//m:oMath|.//w:drawing|.//w:pict|.//w:object|.//w:br|.//w:sectPr"):
        return "blank"
    if assigned:
        return assigned
    if (re.match(r"^(toc|目录)\s*\d+", p.style.name, re.I)
            or p._p.xpath(".//w:hyperlink[starts-with(@w:anchor, '_Toc')]")
            and "\t" in text and text[-1:].isdigit()):
        return "toc"
    compact = re.sub(r"\s", "", text)
    if compact == "参考文献":
        return "references_title"
    if compact == "后记":
        return "postscript"
    if re.match(r"^附录\s*[A-Z](?![.0-9])", text) and snap["outline"] == 0:
        return "appendix"
    if re.match(r"^\[\d+\]", text):
        return "bibliography"
    if snap["outline"] in (0, 1, 2):
        level = "h" + str(snap["outline"] + 1)
        if re.match(TITLE[level], text) or p._p.xpath("./w:pPr/w:numPr"):
            return level
    for role in ("figure_title", "table_title"):
        if re.match(TITLE[role] + r"\s+", text) and (snap["alignment"] == "center"
                                                     or p.style.name.lower().startswith(("caption", "题注"))):
            return role
    if p._p.xpath(".//w:drawing|.//w:pict"):
        return "graphic"
    if p._p.xpath(".//m:oMath") and not text:
        return "equation"
    if state in {"body", "postscript_body"} and text and snap["outline"] == 9:
        return state
    return "unclassified"


def document_defaults(doc):
    default = doc.styles.element.find(qn("w:docDefaults"))
    return [default.find("w:" + name + "Default/w:" + name, namespaces=default.nsmap)
            if default is not None else None for name in ("pPr", "rPr")]


def scan(doc, styles):
    defaults = document_defaults(doc)
    state, result = "", []
    index = {p._p: p for p in doc.paragraphs}
    for n, element in enumerate(doc._element.body, 1):
        if element.tag == qn("w:sectPr"):
            continue
        if element not in index:
            result.append((n, "table" if element.tag == qn("w:tbl") else "container", "", {}))
            continue
        p = index[element]
        snap = snapshot(p, defaults)
        role = classify(p, styles, state, snap)
        if role in {"h1", "h2", "h3", "appendix"}:
            state = "body"
        elif role == "postscript":
            state = "postscript_body"
        elif role == "references_title":
            state = "references"
        result.append((n, role, p.text.strip(), snap))
    return result


def gap_at(rows, i):
    end = i + 1
    while end < len(rows) and rows[end][1] == "blank":
        end += 1
    if end == len(rows):
        return "end", [], {}
    return rows[end][1], [s for _, _, _, s in rows[i + 1:end]], rows[end][3]


def nonzero(spacing, side):
    return (any(int(spacing.get(side + k, "0")) != 0 for k in ("", "Lines"))
            or spacing.get(side + "Autospacing") in {"true", "1", "on"})


def heading_history(rows):
    counts, gaps = Counter(), {}
    for i, (_, role, text, snap) in enumerate(rows):
        if role not in {"h1", "h2", "h3", "appendix"}:
            continue
        key = (role, re.sub(r"\s+", "", text))
        counts[key] += 1
        following, blanks, next_snap = gap_at(rows, i)
        gaps[key + (counts[key],)] = (following, [b["spacing"] for b in blanks],
                                      snap["spacing"], next_snap.get("spacing"))
    return gaps


def check_refs(doc):
    defaults = document_defaults(doc)
    found = {}
    for node in doc._element.body.xpath(".//w:p"):
        p = Paragraph(node, doc)
        if (m := re.match(r"^\[(\d+)\]", p.text.strip())):
            text = p.text.strip()
            targets = [(h.address, h.fragment) for h in p.hyperlinks]
            links = ["".join(el.text or "" for el in p._p.xpath(".//w:instrText")),
                     *p._p.xpath(".//w:fldSimple/@w:instr")]
            key = int(m[1])
            if key in found:
                raise ValueError("duplicate bibliography number " + str(key))
            layers = [defaults[0]] + [s.find(qn("w:pPr")) for s in style_chain(p.style)] + [p._p.pPr]
            # Paragraph, inherited style and document defaults can each move
            # the same URL onto a different line without changing any text.
            wrap = {name: overlay(layers, name) for name in
                    ("wordWrap", "overflowPunct", "jc", "suppressAutoHyphens", "kinsoku",
                     "autoSpaceDE", "autoSpaceDN", "ind", "spacing")}
            found[key] = {"text": re.sub(r"[\r\n\u200b\u00ad]", "", text), "targets": targets,
                          "link_fields": links, "breaks": [i for i, c in enumerate(text)
                                                           if c in "\r\n\u200b\u00ad"],
                          "wrap": wrap}
    return found


def check_document(path, spec, root, before=None):
    profile, identity = identify(spec, root)
    report = {"schema": "layout-preflight/v1", "source_sha256": sha256_file(path),
              "identity": identity, "checks": [], "manual": [], "native_release": "not_assessed"}
    rows_out = report["checks"]

    def add(source, rule, at, expected, actual, status="mismatch"):
        locator = None
        if profile and source == STANDARD:
            locator = profile["rules"][rule][0]
        elif profile and source == TEMPLATE:
            locator = profile["examples"][rule][0]
        rows_out.append({"source": source, "rule": rule, "locator": locator, "at": at,
                         "expected": expected, "actual": actual, "status": status})

    doc = Document(path)
    styles = spec.get("styles", {})
    rows = scan(doc, styles)
    report["coverage"] = dict(Counter(r[1] for r in rows))
    report["coverage"]["nested_paragraphs_for_review"] = (
        len(doc._element.body.xpath(".//w:p")) - len(doc.paragraphs))
    report["locations"] = {"body": "1-based child of w:body, counting tables and containers",
                           "table": "1-based top-level table", "locator": "source w:p including table cells"}
    report["manual"] = ["native_pagination", "headers_footers", "refreshed_toc_links_and_spacing",
                        "equations_at_scale", "figures_grayscale", "table_continuations",
                        "bibliography_and_url_line_endings", "unclassified_or_nested_content"]
    if profile:
        report["rule_inventory"] = {"standard": profile["rules"], "template": profile["examples"]}
        report["profile_sha256"] = sha256_file(PROFILE)
        _school_checks(profile, doc, rows, add, spec)
    previous = None
    if before:
        previous = Document(before)
        report["before_sha256"] = sha256_file(before)
        old = heading_history(scan(previous, styles))
        current = heading_history(rows)
        for key in sorted(set(old) - set(current)):
            add("baseline", "heading_removed_or_changed", list(key), "present", None, "review")
        for key, item in current.items():
            if key in old and item != old[key]:
                add("baseline", "heading_gap_changed", list(key), old[key], item, "review")
    if "reference_wrap" in spec:
        if spec["reference_wrap"] != "preserve" or not previous:
            add(AUTHOR, "reference_wrap", "bibliography", "preserve + before DOCX", None, "missing")
        else:
            try:
                prior, now = check_refs(previous), check_refs(doc)
            except (ValueError, KeyError) as exc:
                add(AUTHOR, "reference_wrap", "bibliography", "unique numbers and targets", str(exc), "review")
                prior, now = {}, {}
            if not prior or not now:
                add(AUTHOR, "reference_wrap", "bibliography", "numbered entries", None, "missing")
            for no in sorted(set(prior) | set(now)):
                if prior.get(no) != now.get(no):
                    add(AUTHOR, "entry_text_target_or_break", no, prior.get(no), now.get(no), "review")
    if sha256_file(path) != report["source_sha256"] or before and sha256_file(before) != report["before_sha256"]:
        raise ValueError("input changed during layout preflight")
    report["status"] = "review" if identity["gaps"] or rows_out else "no_static_findings"
    return report


def _school_checks(profile, doc, rows, add, spec):
    height = profile["line_pt"]
    if not doc.sections:
        add(STANDARD, "paper", "sections", "serialized sections", None, "missing")
    for n, section in enumerate(doc.sections, 1):
        for field, wanted in profile["page_mm"].items():
            length = getattr(section, field)
            actual = round(length.mm, 3) if length is not None else None
            if actual is None or abs(wanted - actual) > 0.05:
                add(STANDARD, "paper", f"section:{n}/{field}", wanted, actual)
    # A template example is not a normative prohibition against other constructions.
    inner = spec.get("inner_table")
    if inner is None:
        add(TEMPLATE, "inner_pairs", "inner_table", "verified 1-based table index", None, "review")
    elif type(inner) is not int or not 1 <= inner <= len(doc.tables):
        add(TEMPLATE, "inner_pairs", "inner_table", "valid 1-based table index", inner, "missing")
    else:
        table = doc.tables[inner - 1]
        if len(table.rows) != 4:
            add(TEMPLATE, "inner_pairs", f"table:{inner}", "four paired rows", len(table.rows), "review")
        for i, row in enumerate(table.rows, 1):
            cells = row._tr.findall(qn("w:tc"))
            at = f"table:{inner}/row:{i}"
            if len(cells) != 4:
                add(TEMPLATE, "inner_pairs", at, 4, len(cells), "review")
                continue
            for j, tc in enumerate(cells, 1):
                loc = f"{at}/cell:{j}"
                if j in (2, 4):
                    line = tc.xpath("./w:tcPr/w:tcBorders/w:bottom")
                    if not line or line[0].get(qn("w:val")) != "single" or line[0].get(qn("w:sz")) != "4":
                        add(TEMPLATE, "inner_pairs", loc, "single 0.5 pt bottom", "check border or underline", "review")
                expected = "center" if j % 2 == 0 else "distribute"
                for para in tc.xpath("./w:p[w:r/w:t]"):
                    actual = para.xpath("./w:pPr/w:jc/@w:val")
                    if actual != [expected]:
                        add(STANDARD, "inner_alignment", loc, expected, actual, "review")
    for i, (index, role, text, snap) in enumerate(rows):
        if role not in profile["paragraphs"]:
            continue
        rule = {"postscript_body": "postscript", "references_title": "bibliography"}.get(role, role)
        at = f"body:{index}"
        align, font, size = profile["paragraphs"][role]
        spacing = snap["spacing"]
        for field, required in (("alignment", align), ("exact_pt", height), ("other_indent", False)):
            if snap[field] != required:
                add(STANDARD, rule, at + "/" + field, required, snap[field])
        if role == "references_title":
            # A point equivalent or manual blanks need a native check.
            for side in ("before", "after"):
                if (spacing.get(side + "Lines") != "200"
                        or spacing.get(side + "Autospacing") in {"true", "1", "on"}):
                    add(STANDARD, rule, at + "/" + side, "two lines", spacing, "review")
        elif any(nonzero(spacing, s) for s in ("before", "after")):
            add(STANDARD, rule, at + "/spacing", "zero before and after", spacing)
        indent = 2 if role in {"body", "postscript_body"} else 0
        actual = snap["first"] if snap["first"] is not None else snap["first_pt"] / size
        if abs(actual - indent) > 0.01:
            add(STANDARD, rule, at + "/indent_chars", indent, actual)
        for field, expected in (("size", size), ("cjk", font), ("latin", "Times New Roman")):
            issues = [r[field] for r in snap["runs"] if field in r and not equal("font." + field, expected, r[field])]
            if issues:
                add(STANDARD, rule, at + "/" + field, expected, list(dict.fromkeys(issues)), "review")
        if role in ("h1", "h2", "h3", "appendix", "postscript", "references_title"):
            outline = {"h2": 1, "h3": 2}.get(role, 0)
            if snap["outline"] != outline:
                add(STANDARD, rule, at + "/outline", outline + 1, snap["outline"] + 1)
            following, blanks, _ = gap_at(rows, i)
            count = profile["blank_lines"].get(role + "/" + following, profile["blank_lines"].get(role + "/*"))
            if count is not None:
                heights = [b["exact_pt"] for b in blanks]
                if heights != [height] * count or any(nonzero(b["spacing"], side)
                                                       for b in blanks for side in ("before", "after")):
                    add(STANDARD, rule, at + "/gap_to_" + following, [height] * count,
                        [b["spacing"] for b in blanks], "review" if None in heights else "mismatch")
            if following in ("container", "end"):
                add(STANDARD, rule, at + "/following", "resolve next paragraph", following, "review")
        if role in TITLE:
            match = re.match(TITLE[role] + r"(\s*)", text)
            gap = " " * (4 if role.endswith("_title") else 2)
            if not match or match[1] != gap or match.end() == len(text):
                add(STANDARD, rule, at + "/separator", gap, match[1] if match else "check field", "review")
        if role == "postscript" and text != "后 记":
            add(STANDARD, rule, at + "/title", "后 记", text)
        if role == "bibliography" and (not re.match(r"^\[\d+\]", text) or not text.endswith(".")):
            add(STANDARD, "reference_end", at, "[n] ... .", text[-4:], "review")
    for missing in ("h1", "h2", "body", "bibliography"):
        if not any(role == missing for _, role, _, _ in rows):
            add(STANDARD, missing, "mapping", "locate role or document exception", None, "missing")


def write_new(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(strict_json_dumps(report, ensure_ascii=False, indent=2) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = check_document(args.docx, strict_json_read(args.spec), args.spec.parent, args.before)
        write_new(args.out, report)
        return 1 if report["status"] == "review" else 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, PackageNotFoundError, BadZipFile,
            etree.XMLSyntaxError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    raise SystemExit(main())
