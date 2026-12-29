"""Stage a source-bound external bibliography for explicit GB/T 7714-2025 rendering.

This is a citeproc display copy. It does not select a school edition, merge
Pandoc's inline metadata, edit an input, or grant native or release approval.
"""
from __future__ import annotations

import argparse
import copy
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import yaml

from semantic_contract import (sha256_bytes, sha256_file, sha256_json, strict_json_dumps,
                               strict_json_loads, strict_json_read)

ROOT = Path(__file__).resolve().parents[1]
EDITION = "GB/T 7714-2025"
STYLE_SHA = "3b5ab6249ce23b57954c9a4a67e0df422d8759b0573cae7e7de2f2ef94895faf"
BST = ROOT / "resources/article-identifiers.bst"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
ALIASES = ("eid", "article-number", "articleno")
CHECKED_NON_JOURNALS = frozenset({"thesis", "report", "patent"})
PLACE_TYPES = frozenset({"thesis", "report", "book"})
FIELDS = ("id", "type", *ALIASES, "pages", "number", "issue", "xdata", "crossref", "xref",
          "unsupported_fields")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique_records(rows):
    require(isinstance(rows, list) and rows, "nonempty bibliography array required")
    result = {}
    for row in rows:
        require(isinstance(row, dict), "invalid bibliography record")
        key = row.get("id")
        require(isinstance(key, str) and key.strip() == key and key and key not in result,
                "duplicate or missing source ID")
        result[key] = row
    return result


def conversion_failure_reason(stderr):
    """Summarize a single terminal projection hold without copying tool or source text."""
    generic = "LaTeX to DOCX conversion failed"
    prefix = "article-number projection on hold: "
    lines = stderr.splitlines() if isinstance(stderr, str) else []
    holds = [s for s in lines if s.startswith(prefix)]
    if len(holds) != 1 or holds[0] != lines[-1]:
        return generic
    detail = holds[0][len(prefix):]
    reviewed = {
        "source issue mismatch", "blank pagination or invalid pagination",
        "non-journal source type mismatch", "non-journal source number mismatch",
        "ambiguous non-journal fields", "missing or conflicting patent number",
        "unverified publication place", "conflicting publication places",
        "publication place changed or missing after citeproc",
        "unsupported pagination alias", "unsupported article identifier alias",
        "source page lost during conversion", "incomplete source pagination",
        "ambiguous CSL journal number or unsupported BibTeX alias",
        "unsupported article identifier", "conflicting article identifiers",
        "native BibTeX required for article identifier extraction",
        "native / CSL source ID mismatch", "duplicate or missing source ID",
        "inline article identifier needs a separate verified projection",
        "cross-reference inheritance unsupported", "conflicting bibliography sources",
        "verified 2025 numeric CSL required", "conflicting 2025 numeric CSL",
        "XDATA requires Biber", "XDATA requires Biber with --dieonwarning",
        "XDATA requires the BibLaTeX reader",
        "XDATA parent unresolved", "XDATA requires one EID-only parent",
        "XDATA conflicting explicit article identifier", "XDATA unexpected native BibTeX warning",
        "XDATA Biber datamodel or resolution error", "XDATA Biber did not verify inheritance",
    }
    key_prefix = "unsupported BibTeX article field "
    if detail.startswith(key_prefix):
        keys = detail[len(key_prefix):].split(" ")
        allowed = {"article_number", "articlenumber", "article-no", "article_no",
                   "page", "pagefirst", "page-first", "page_first"}
        if len(keys) == len(set(keys)) and set(keys) <= allowed:
            reviewed.add(detail)
    if detail not in reviewed:
        return generic
    return f"{generic} ({detail})"


def native_records(raw):
    records = []
    table = [line.split("|") for line in raw.splitlines()]
    mixed = any(len(p) > 1 and p[1] in CHECKED_NON_JOURNALS for p in table)
    for parts in table:
        fields = FIELDS
        if mixed and len(parts) > 1 and parts[1] in PLACE_TYPES:
            fields += ("location", "address")
        require(len(parts) == len(fields) + 1 and not parts[-1], "malformed native BibTeX row")
        records.append(dict(zip(fields, parts[:-1])))
    return unique_records(records)


def check_journal_input(row):
    """Reject incomplete pagination before deciding whether to display an identifier."""
    for key in row:
        require(isinstance(key, str), "invalid journal metadata key")
        normalized = re.sub(r"[\s_-]", "", key).casefold()
        if normalized in {"page", "pages", "pagefirst"}:
            require(key in ("page", "page-first"), "unsupported pagination alias")
        if normalized in {"articlenumber", "articleno", "eid"}:
            require(key in ALIASES, "unsupported article identifier alias")
    for key in ("page", "page-first"):
        value = row.get(key)
        if value in (None, ""):
            continue
        if type(value) is int and value >= 0:
            continue
        # A nonempty YAML scalar may render as nothing. Never discard an
        # identifier because of a zero-width control, entity or markup alone.
        from html import unescape
        from unicodedata import category
        require(isinstance(value, str) and any(c.isalnum() for c in value)
                and not any(category(c) in {"Cf", "Cc", "Cs"} or c in "<>\\{}" for c in value)
                and unescape(value) == value, "blank pagination or invalid pagination")
    require(row.get("page") not in (None, "") or row.get("page-first") in (None, ""),
            "incomplete source pagination")


def verify_publisher_places(rows, native, reader, read_biblatex):
    """Confirm locations dropped by the BibTeX reader in newly supported mixed sources."""
    if not any(item["type"] in CHECKED_NON_JOURNALS for item in native.values()):
        return []
    imported = unique_records(rows)
    require(set(imported) == set(native), "native / CSL source ID mismatch")
    other = None
    checks = []
    for key, raw in native.items():
        location = raw.get("location")
        if raw["type"] not in PLACE_TYPES or not location:
            continue
        require(not raw.get("address") or raw["address"] == location, "conflicting publication places")
        row = imported[key]
        if row.get("publisher-place") not in (None, ""):
            continue
        require(reader == "bibtex" and row.get("type") == raw["type"]
                and len(location) <= 256 and location.strip() == location and any(c.isalnum() for c in location)
                and all(c.isalnum() or c in " -.,'’·()/" for c in location),
                "unverified publication place")
        if other is None:
            other = unique_records(read_biblatex())
            require(set(other) == set(native), "unverified publication place")
        # The second reader must independently return this literal location.
        # No author, title, date, entry type or other field may also change.
        require(other[key] == {**row, "publisher-place": location}, "unverified publication place")
        checks.append({"id": key, "source_field": "location", "display_field": "publisher-place",
                       "confirmed_by": "biblatex", "source_type": raw["type"], "length": len(location),
                       "value_sha256": sha256_bytes(location.encode("utf8")),
                       "confirmation_row_sha256": sha256_json(other[key])})
    for check in checks:
        raw = native[check["id"]]
        raw["verified_publisher_place"] = raw["location"]
    return checks


def check_non_journal_source(row, raw):
    """Preserve source type and document number without borrowing the journal fallback."""
    require(row.get("type") == raw["type"], "non-journal source type mismatch")
    require(not raw.get("unsupported_fields") and not raw.get("inherited_eid")
            and all(not raw.get(k) and row.get(k) in (None, "") for k in (*ALIASES, "issue")),
            "ambiguous non-journal fields")
    number = row.get("number")
    require((number in (None, "") and not raw.get("number")) or
            (type(number) in (str, int) and str(number) == raw.get("number")),
            "non-journal source number mismatch")
    if raw["type"] == "patent":
        # The pinned CSL prints a call-number before a patent number. A library
        # field can populate it even though the original number was retained.
        require(raw.get("number") and any(c.isalnum() for c in str(number))
                and row.get("call-number") in (None, "", number),
                "missing or conflicting patent number")
    if raw.get("pages"):
        require(row.get("page") not in (None, ""), "source page lost during conversion")


def project(rows, native=None):
    """Project only the external database. Pandoc still decides which entries win."""
    display = copy.deepcopy(rows)
    by_key = unique_records(display)
    candidates = []
    if native is not None:
        require(set(by_key) == set(native), "native / CSL source ID mismatch")
    for key, row in by_key.items():
        raw = native[key] if native is not None else {}
        if "verified_publisher_place" in raw:
            require(raw["type"] in PLACE_TYPES and raw["type"] == row.get("type")
                    and raw["verified_publisher_place"] == raw.get("location")
                    and row.get("publisher-place") in (None, ""), "unverified publication place")
            row["publisher-place"] = raw["verified_publisher_place"]
        if raw.get("type") in CHECKED_NON_JOURNALS:
            check_non_journal_source(row, raw)
            continue
        if raw.get("type") == "article" and raw.get("unsupported_fields"):
            raise ValueError("unsupported BibTeX article field " + raw["unsupported_fields"].strip())
        if row.get("type") != "article-journal":
            require(not (raw.get("type") == "article" and any(raw.get(k) for k in ALIASES)),
                    "non-journal source identifier needs review")
            continue
        check_journal_input(row)
        require(not any(row.get(k) not in (None, "") for k in ("eid", "articleno"))
                and (row.get("page") not in (None, "") or row.get("number") in (None, "")),
                "ambiguous CSL journal number or unsupported BibTeX alias")
        if native is not None:
            require(raw["type"] == "article", "native journal type mismatch")
        fields = {k: raw[k] for k in ALIASES if raw.get(k)}
        if raw.get("inherited_eid"):
            fields["xdata.eid"] = raw["inherited_eid"]
        existing = row.get("article-number")
        if existing not in (None, ""):
            if type(existing) is int:
                existing = str(existing)
            require(isinstance(existing, str) and TOKEN.fullmatch(existing),
                    "unsupported CSL article identifier")
            if "article-number" in fields:
                require(fields["article-number"] == existing, "conflicting article identifiers")
            fields["article-number"] = existing
        for issue_key in ("number", "issue"):
            if raw.get(issue_key):
                require(str(row.get("issue")) == raw[issue_key], "source issue mismatch")
        if not fields:
            continue
        require(all(TOKEN.fullmatch(v) for v in fields.values()), "unsupported article identifier")
        require(len(set(fields.values())) == 1, "conflicting article identifiers")
        if raw.get("pages"):
            require(row.get("page") not in (None, ""), "source page lost during conversion")
        if row.get("page") not in (None, ""):
            continue
        ident = next(iter(fields.values()))
        # This specific upstream style has a literal number fallback when page
        # is missing. Feeding a page instead expands identifiers like 124-8.
        row["number"] = ident
        candidates.append({"id": key, "source_fields": list(fields), "identifier": ident,
                           "display_field": "number"})
    return display, candidates


def run_tool(command, cwd, *, env=None):
    proc = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=60)
    require(proc.returncode == 0, f"{Path(command[0]).name} failed during bibliography extraction")
    return proc.stdout.decode("utf-8", "strict")


def resolve_xdata(native, directory, log, reader):
    """A single EID-only parent, no guessing when child and parent disagree."""
    from lxml import etree
    from skill_runtime import BIBER_XDATA_OPTIONS, biber_xdata_version

    def check(test, reason):
        require(test, "XDATA " + reason)

    check(reader == "biblatex", "requires the BibLaTeX reader")
    bindings = []
    for key, row in native.items():
        parent = row["xdata"]
        if not parent:
            continue
        check(row["type"] == "article" and parent in native and key != parent, "parent unresolved")
        base = native[parent]
        check(not base["type"] and TOKEN.fullmatch(base["eid"])
              and not any(value for k, value in base.items() if k not in {"id", "eid"}),
              "requires one EID-only parent")
        check(not row["article-number"] and not row["articleno"] and row["eid"] in ("", base["eid"]),
              "conflicting explicit article identifier")
        bindings.append({"child": key, "parent": parent, "eid": base["eid"]})
    parents = {r["parent"] for r in bindings}
    check(parents == {key for key, row in native.items() if not row["type"]}, "container set differs")
    # BibTeX cannot define a type function and a field with the same name.
    # The only accepted warnings are these exact containers, also proven by Biber.
    warnings = [s for s in log.splitlines() if s.startswith("Warning--")]
    expected = [f'Warning--entry type for "{k}" isn\'t style-file defined' for k in parents]
    check(sorted(warnings) == sorted(expected), "unexpected native BibTeX warning")
    biber = shutil.which("biber")
    check(biber, "requires Biber")
    version = biber_xdata_version(biber)
    check(version, "requires Biber with --dieonwarning")
    try:
        native_log = run_tool([biber, *BIBER_XDATA_OPTIONS,
                               "--output-file=resolved.xml", "source.bib"], directory)
    except ValueError as exc:
        raise ValueError("XDATA Biber datamodel or resolution error") from exc
    check(not re.search(r"(?im)^(WARN|ERROR|FATAL) ", native_log), "unresolved Biber diagnostic")
    raw = (directory / "resolved.xml").read_bytes()
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    ns = "{http://biblatex-biber.sourceforge.net/biblatexml}"
    entries = {e.get("id"): e for e in root.findall(ns + "entry")}
    check(root.tag == ns + "entries" and len(entries) == len(root) and set(entries) == set(native),
          "Biber source set differs")
    for binding in bindings:
        key, parent, eid = (binding[k] for k in ("child", "parent", "eid"))
        container, child = entries[parent], entries[key]
        check(container.get("entrytype") == "xdata" and len(container) == 1
              and container.findtext(ns + "eid") == eid, "parent is not EID-only")
        check(child.get("entrytype") == "article" and len(child.findall(ns + "eid")) == 1
              and child.findtext(ns + "eid") == eid, "Biber did not verify inheritance")
        native[key]["inherited_eid"] = eid
    for parent in parents:
        del native[parent]
    # Retain the post-resolution version check and reject tool changes.
    check(run_tool([biber, "--version"], directory).splitlines() == [version],
          "requires Biber with --dieonwarning")
    return {"version": version,
            "resolved_xml_sha256": sha256_bytes(raw), "bindings": bindings}


def bibtex_records(data, directory, pandoc, reader):
    """Use one snapshot for both readers, with fixed names, AUX and BST."""
    executable = shutil.which("bibtex")
    require(executable, "native BibTeX required for article identifier extraction")
    (directory / "source.bib").write_bytes(data)
    bst = BST.read_bytes()
    (directory / "fields.bst").write_bytes(bst)
    (directory / "native.aux").write_text(
        "\\relax\n\\citation{*}\n\\bibstyle{fields}\n\\bibdata{source}\n", encoding="ascii")
    log = run_tool([executable, "native"], directory,
                   env={**os.environ, "BIBINPUTS": ".", "BSTINPUTS": "."})
    raw = (directory / "native.bbl").read_bytes()
    native = native_records(raw.decode("utf-8"))
    xdata = None
    require(not any(r["crossref"] or r["xref"] for r in native.values()),
            "cross-reference inheritance unsupported")
    if any(r["xdata"] for r in native.values()):
        xdata = resolve_xdata(native, directory, log, reader)
    else:
        require("Warning--" not in log, "ambiguous BibTeX input or unsupported entry type")
    require((directory / "source.bib").read_bytes() == data, "native bibliography changed")
    csl = run_tool([str(pandoc), "-f", reader, "-t", "csljson", "source.bib"], directory)
    proof = {"version": run_tool([executable, "--version"], directory).splitlines()[0],
             "bst_sha256": sha256_bytes(bst), "export_sha256": sha256_bytes(raw)}
    non_journals = [{"id": k, "type": r["type"], "number": r["number"] or None}
                    for k, r in native.items() if r["type"] in CHECKED_NON_JOURNALS]
    if non_journals:
        proof["non_journal_sources"] = non_journals
    if xdata:
        proof["xdata"] = xdata
    rows = strict_json_loads(csl)

    def read_biblatex():
        return strict_json_loads(run_tool(
            [str(pandoc), "-f", "biblatex", "-t", "csljson", "source.bib"], directory))

    places = verify_publisher_places(rows, native, reader, read_biblatex)
    if places:
        proof["publisher_place_checks"] = places
    require((directory / "source.bib").read_bytes() == data, "native bibliography changed")
    return rows, native, proof


def read_source(path, sources, role):
    path = Path(path).resolve(strict=True)
    require(path.is_file() and path.stat().st_size <= 32 * 1024 * 1024, f"invalid {role} source")
    data = path.read_bytes()
    data.decode("utf-8", "strict")
    sources[role] = {"path": str(path), "sha256": sha256_bytes(data)}
    return data


def read_overlay(data):
    """Duplicate keys or merge aliases must not silently choose a rendering policy."""
    class UniqueSettings(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            result = super().construct_mapping(node, deep)
            require(len(result) == len(node.value), "duplicate projection setting")
            return result
    return yaml.load(data, Loader=UniqueSettings)


def stage(args):
    options = yaml.safe_load(args.config.read_bytes())["bibliography"]
    edition = options.get("article_number_edition")
    configured = options.get("database_file")
    if not edition and not configured:
        require(not requested(args.overlay), "projection missing from resolved settings")
        return
    require(edition == EDITION, "explicit GB/T 7714-2025 rendering edition required")
    require(options.get("citation_format") == "numeric", "2025 numeric CSL required")
    require(args.manifest, "explicit article number projection requires a conversion manifest")
    require(not args.duplicates, "multiple bibliography options are ambiguous")
    require(not args.extra_count, "extra Pandoc arguments cannot override projected bibliography")
    require(not os.path.lexists(args.output) and not os.path.lexists(args.manifest)
            and Path(args.output).resolve() != Path(args.manifest).resolve(),
            "projection requires new, separate output and manifest paths")
    base = args.overlay.resolve().parent
    require(configured or args.bibliography, "one external bibliography required")
    db = (base / configured if configured else Path(args.bibliography)).resolve(strict=True)
    if args.bibliography:
        require(Path(args.bibliography).resolve() == db, "conflicting bibliography sources")
    sources = {}
    overlay = read_overlay(read_source(args.overlay, sources, "input_config"))["bibliography"]
    require(overlay.get("article_number_edition") == edition and
            overlay.get("database_file", "") == configured, "ambiguous projection settings")
    named_style = overlay.get("csl_file")
    require(named_style or args.csl, "explicit 2025 numeric CSL required")
    style = (base / named_style if named_style else Path(args.csl)).resolve(strict=True)
    if args.csl:
        require(Path(args.csl).resolve() == style, "conflicting 2025 numeric CSL")
    style_bytes = read_source(style, sources, "csl")
    require(sha256_bytes(style_bytes) == STYLE_SHA, "verified 2025 numeric CSL required")
    data = read_source(db, sources, "bibliography")
    tmp = args.directory
    inline = {}
    if args.metadata:
        metadata = read_source(args.metadata, sources, "metadata")
        meta = read_overlay(metadata)
        require(isinstance(meta, dict) and not {"bibliography", "csl", "citation-style"} & set(meta),
                "metadata may not supply another bibliography or style")
        if "references" in meta and meta["references"] != []:
            inline = unique_records(meta["references"])
            for row in inline.values():
                if row.get("type") != "article-journal":
                    continue
                check_journal_input(row)
                if row.get("page") in (None, ""):
                    require(not any(row.get(k) not in (None, "") for k in (*ALIASES, "number")),
                            "inline article identifier needs a separate verified projection")
        (tmp / "inline.yaml").write_bytes(metadata)
    ext = db.suffix.lower()
    native, proof = None, None
    if ext in {".bib", ".biblatex", ".bibtex"}:
        reader = "bibtex" if ext == ".bibtex" else "biblatex"
        rows, native, proof = bibtex_records(data, tmp, args.pandoc.resolve(strict=True), reader)
    else:
        require(ext == ".json", "expected BibTeX, BibLaTeX or CSL JSON")
        reader = "csljson"
        rows = strict_json_loads(data.decode("utf-8"))
    display, projected = project(rows, native)
    rendered = (strict_json_dumps(display, indent=2) + "\n").encode()
    receipt = {"schema": "external-article-number/v1", "edition": edition,
               "scope": "external_display_copy_before_inline_precedence", "school_adoption": None,
               "native_verified": False, "submission_ready": False, "sources": sources,
               "reader": reader, "bibtex": proof, "source_rows": len(rows),
               "source_ids_sha256": sha256_json([row["id"] for row in rows]),
               "csl_records_sha256": sha256_json(rows), "display_sha256": sha256_bytes(rendered),
               "inline_ids": list(inline),
               "inline_same_id": sorted(set(inline) & {row["id"] for row in rows}),
               "external_candidates": projected}
    (tmp / "display.json").write_bytes(rendered)
    (tmp / "style.csl").write_bytes(style_bytes)
    (tmp / "article-numbers.json").write_text(strict_json_dumps(receipt, indent=2), encoding="utf-8")


def check_projection(receipt, *, approved_root=None):
    require(isinstance(receipt, dict) and receipt.get("schema") == "external-article-number/v1"
            and receipt.get("scope") == "external_display_copy_before_inline_precedence"
            and receipt.get("edition") == EDITION and receipt.get("school_adoption") is None
            and receipt.get("native_verified") is False and receipt.get("submission_ready") is False,
            "invalid projection receipt")
    sources = receipt["sources"]
    required = {"bibliography", "csl", "input_config"}
    require(isinstance(sources, dict) and set(sources) in (required, required | {"metadata"})
            and sources["csl"]["sha256"] == STYLE_SHA,
            "invalid projection source binding")
    for role, record in sources.items():
        require(isinstance(record, dict) and set(record) == {"path", "sha256"}, "invalid projection input")
        path = Path(record["path"])
        require(approved_root is None or path.is_relative_to(approved_root), "source outside approved root")
        require(path.is_absolute() and path.resolve() == path and sha256_file(path) == record["sha256"],
                f"changed projection source: {role}")


def requested(overlay):
    if overlay is None:
        return False
    try:
        raw = Path(overlay).read_bytes()
        # Decode scalar tokens before checking for opt-in. Escaped YAML keys
        # must go through the same policy. Duplicate sections must not hide it.
        if not any(isinstance(token, yaml.tokens.ScalarToken)
                   and token.value in ("article_number_edition", "database_file")
                   for token in yaml.scan(raw)):
            return False
        values = read_overlay(raw)
    except yaml.YAMLError as exc:
        raise ValueError("invalid TeX overlay") from exc
    section = values.get("bibliography") if isinstance(values, dict) else None
    return isinstance(section, dict) and bool(section.get("article_number_edition") or section.get("database_file"))


def direct_edition_only(rows, source):
    """Limit unattended conversion to an affirmative, standalone dated school rule.

    The general reconciliation engine classifies broad mentions for human review.
    A mention, advice or example alone cannot authorize this render. A different
    dated mention, including 7714（2015 版）, needs reconciliation before use.
    """
    from unicodedata import normalize

    standard = r"GB/T7714[-–—−]2025"
    label = (r"(?:参考文献(?:著录(?:规则|格式|标准|规范)?|执行标准|格式|标准|规范)?"
             r"|文献著录(?:规则|格式|标准|规范)?|引用格式)")
    directive = re.compile(
        r"(?:(?:本校|本院|本专业)?"+label+r"(?:[:=]|(?:均|一律|统一)?(?:应当|必须|须|应)?"
        r"(?:按(?:照)?|遵照|遵循|执行|采用|使用|依据|符合))(?:国家标准|国标)?"
        r'[《“"]?' + standard + r'[》”"]?'
        r"(?:的?规定|著录|执行|编排|编写|著录规则)?"
        r"|(?:references?|bibliography)(?:shall|must)(?:follow|use)" + standard + r")[。.]*", re.I)

    context_warning = re.compile(
        r"示例|例句|样例|样本|范例|错例|反例|举例|错误|反面|不适用|仅供|仅适用|无效|草案|草稿|征求意见|"
        r"未(?:经)?(?:批准|审定|通过|生效)|待(?:批准|审定|确认|定稿)|撤回|撤销|废止|取消|"
        r"作废|失效|过期|过时|往届|不生效|不再(?:使用|执行|适用|采用|生效)|暂停执行|"
        r"(?:以下|下列|上述|以上|本条|本款|前述|下述|该项|本届|条款).*(?:不得|禁止|暂停|不予|请勿|切勿)|"
        r"(?:禁止|请勿|切勿|不得|不应|不许|暂缓).*(?:下列|以下|上述|以上|后述|前述|本条|规定|条款)|"
        r"example|sampleonly|illustration|donotuse|mustnotuse|nolonger|notinforce|inactive|"
        r"withdrawn|revoked|unapproved|draft|obsolete|outdated|superseded|forbidden", re.I)
    marker = re.compile(r"(?:GB/?T|国标|国家标准)7714|7714[-–—−(]?(?:19|20)\d\d", re.I)

    def norm(value):
        return re.sub(r"\s+", "", normalize("NFKC", value))

    # A school can name the standard or issue a correction without repeating
    # its catalogue number. Such text may veto automatic rendering but never
    # authorize it. A publication year alone is not an edition.
    ref_topic = re.compile(
        r"参考文献|文献著录|文献引用|引用格式|(?:中文|英文|外文)文献|引文(?:的)?著录|"
        r"references?|bibliograph(?:y|ic)|citations?", re.I)
    digits = "零〇一二三四五六七八九"
    year_digits = str.maketrans(digits, "00123456789")
    chinese_year = re.compile(rf"[一二][{digits}]{{3}}(?![{digits}])")

    def normalize_years(text):
        # Translate only date-shaped spans. Translating a whole sentence
        # also changes words such as 统一 and 一律.
        return chinese_year.sub(lambda m: m[0].translate(year_digits), text)

    year = r"(?<![0-9])(?:19|20)[0-9]{2}(?![0-9])"
    # Some rules name the standard with a year in parentheses or use
    # its issue/revision date. Tie the date directly to a standard name.
    # An isolated year in a reference or an enrolment date has no authority.
    standard_name = (r"(?:国标|国家标准|nationalstandard|"
                     r"《?(?:信息与文献|文后)?参考文献著录规则》?)")
    date_suffix = (r"(?:年(?:[01]?\d月(?:[0-3]?\d日)?)?)?"
                   r"(?:修订|修正|修改|颁布|发布|实施)?")
    version = re.compile(
        rf"({year}){date_suffix}(?:版|edition|version|ed\.|的?{standard_name})"
        rf"|(?:版本|版次|edition(?:of)?|version(?:of)?|ed\.|{standard_name})[:(《-]?({year})", re.I)
    bare_correction = re.compile(
        rf"(?:本届|本院|本校|本专业|本条|本款|以上|上述)?(?:仍|继续|统一|一律|须|必须|应|按|执行|沿用|采用|使用)*"
        rf"{year}{date_suffix}(?:版(?:本)?|的?{standard_name})(?:执行|使用|继续执行|为准)?[。.]*")
    withdrawal = re.compile(
        r"撤销|撤回|废止|作废|取消|禁用|(?:沿用|仍用)旧版|"
        r"不(?:再)?(?:执行|生效|适用|采用)|失效|停止执行|"
        r"withdrawn|revoked|nolonger(?:valid|effective|applicable)|superseded", re.I)
    whole_document = re.compile(
        r"本(?:文件|规范|办法|手册|细则|指南|通知|规定)|全文|全篇|(?:所有|全部)(?:章节|条款|规定)|"
        r"thisdocument|entiredocument|all(?:sections|provisions)", re.I)

    dated_title_notice = re.compile(
        r"论文(?:写作|撰写|编写|格式|排版|编制)?(?:规范|要求|指南|手册|细则|办法)"
        r"[(《:]?(?:已)?(?:征求意见|草案|草稿|撤销|撤回|作废|废止|失效)")

    def excludes_render(text, *, under_references=False, document_title=False):
        if dated_title_notice.search(text):
            return True
        if (document_title or whole_document.search(text)) and context_warning.search(text):
            return True
        if not under_references and not ref_topic.search(text):
            return False
        return (bool(withdrawal.search(text))
                or any((left or right) != "2025"
                       for left, right in version.findall(normalize_years(text))))

    def sections():
        # The entire section matters, including plain introductory paragraphs
        # and subsequent withdrawals. Fixed-sized context windows miss both.
        headings, group = {}, []
        for row in rows:
            style = norm(row.get("style_name") or row.get("style_id") or "")
            title = re.fullmatch(r"(?:heading|标题)([1-9])", style, re.I)
            if title and row["kind"] == "paragraph":
                if group:
                    yield tuple(headings.values()), group
                level = int(title[1])
                headings = {k: v for k, v in headings.items() if k < level}
                headings[level] = norm(row["text"])
                group = []
            group.append(row)
        if group:
            yield tuple(headings.values()), group

    def check_section(titles, group):
        rules = [row for row in group if marker.search(norm(row["text"]))]
        under_references = any(ref_topic.search(t) for t in titles)
        for row in group:
            style = norm(row.get("style_name") or row.get("style_id") or "").casefold()
            text = norm(row["text"])
            followup = bool(rules and bare_correction.fullmatch(normalize_years(text)))
            if excludes_render(text, under_references=under_references or followup,
                               document_title=style in {"title", "subtitle", "标题", "副标题"}):
                return False
        if not rules:
            return True
        if any(context_warning.search(s) for s in titles):
            return False
        for row in group:
            if context_warning.search(norm(row["text"])) or context_warning.search(norm(row.get("style_name") or "")):
                return False
        # A cell or a non-body story cannot independently authorize the edition.
        return all(row["kind"] == "paragraph" and directive.fullmatch(norm(row["text"]))
                   and plain_directive(row) for row in rules)

    from docx import Document
    from docx.oxml.ns import qn
    from saved_docx_guard import BOUNDARY_TAGS, check_style_defaults, check_visibility
    doc = Document(source)
    styles = {s.style_id: s for s in doc.styles}

    def appearance_scope(paragraph):
        """Follow explicit and implicit rule styles, including their bases.

        A missing parent is indistinguishable from an absent base through
        python-docx's base_style property. Check the saved links directly.
        Unused named styles do not supply the appearance of a directive.
        """
        from collections import defaultdict

        index = defaultdict(list)
        targets = set()
        for node in doc.styles.element.findall(qn("w:style")):
            sid, kind = node.get(qn("w:styleId")), node.get(qn("w:type"))
            index[sid].append(node)
            # check_style_defaults already checked these boolean values.
            if (kind in {"character", "paragraph"}
                    and node.get(qn("w:default"), "").lower() in {"1", "true", "on"}):
                targets.add((sid, kind))
        yield paragraph
        yield from doc.styles.element.findall(qn("w:docDefaults"))
        for st in paragraph.iter(qn("w:pStyle"), qn("w:rStyle")):
            targets.add((st.get(qn("w:val")), "paragraph" if st.tag == qn("w:pStyle") else "character"))
        for sid, kind in targets:
            seen = set()
            while True:
                require(sid and sid not in seen and len(index[sid]) == 1, "unresolved rule style")
                seen.add(sid)
                style = index[sid][0]
                require(style.get(qn("w:type")) == kind, "incompatible rule style")
                yield style
                bases = style.findall(qn("w:basedOn"))
                if not bases:
                    break
                require(len(bases) == 1, "ambiguous rule style parents")
                sid = bases[0].get(qn("w:val"))

    def plain_directive(row):
        paragraph = doc._element.body[row["location"]["child_index"]]
        if paragraph.tag != qn("w:p") or any(c.tag not in {qn("w:pPr"), qn("w:r")} for c in paragraph):
            return False
        if any(any(child.tag not in {qn("w:rPr"), qn("w:t")} for child in r)
               for r in paragraph.findall(qn("w:r"))):
            return False
        try:
            check_style_defaults(doc.styles.element, styles)
            check_visibility(paragraph, styles)
            from word_web_header_candidate import val
            for node in appearance_scope(paragraph):
                if next(node.iter(*BOUNDARY_TAGS), None) is not None:
                    return False
                if any(val(el) for el in node.iter(qn("w:strike"), qn("w:dstrike"))):
                    return False
                if any(el.get(qn("w:val"), "").upper() == "FFFFFF" for el in node.iter(qn("w:color"))):
                    return False
        except ValueError:
            return False
        return True

    # Independently compare all dated markers in saved Word text against
    # the body's supported evidence. Content controls and nested tables can
    # contain rules that were not extracted as direct paragraphs.
    from zipfile import ZipFile
    from lxml import etree as ET
    dated = re.compile(r"7714[-–—−(]?((?:19|20)\d\d)")
    body_count = sum(len(marker.findall(norm(row["text"]))) for row in rows
                     if row["kind"] == "paragraph")
    text_tags = [qn("w:" + k) for k in ("t", "instrText", "delText", "delInstrText")]
    # A template may put the subject and edition on separate lines. Bind
    # explicit label/value pairs in the same story, including content controls.
    # These labels can only stop conversion, never establish a school directive.
    label_number = (r"(?:第[一二三四五六七八九十百零〇0-9]{1,6}[章节]|\([一二三四五六七八九十百0-9]{1,6}\)"
                    r"|[一二三四五六七八九十百]{1,6}[.、)]|[0-9]{1,3}(?:\.[0-9]{1,3}){0,4}[.、)]?)?")
    topic_label = re.compile(label_number +
        r"(?:(?:本校|本院|本专业)?(?:参考文献|文献著录|引用格式|引文著录)"
        r"(?:著录|格式|标准|规范|规定|要求|补充|通知|规则|说明|编写|编排){0,6}"
        r"|(?:references?|bibliography|citations?)(?:requirements?|rules?|format|style)?):?", re.I)
    other_label = re.compile(label_number +
        r"(?:[\u4e00-\u9fff]{1,18}(?:要求|规范|规定|格式|设计|装订|尺寸|说明|通知)"
        r"|(?:cover|binding|paper|margins?)(?:requirements?|rules?|format|style|design)?):?", re.I)
    edition_label = re.compile(
        r"(?:(?:本校|本院|本届|本专业)?(?:统一|一律)?(?:(?:执行|采用|使用|适用|当前|指定|标准)?"
        r"(?:标准)?(?:版本|版次)|(?:执行|使用|采用|适用)标准)"
        r"|(?:required|current|applicable)?(?:edition|version))[:=]?", re.I)
    number_only = re.compile(rf"\(?({year})年?\)?[。.]*")
    standard_cue = re.compile(r"国标|国家标准|nationalstandard", re.I)

    def conflicting_value(value, *, numeric, original=None):
        value = normalize_years(value)
        short = numeric and number_only.fullmatch(value)
        return bool(short and short[1] != "2025") or excludes_render(original or value, under_references=True)

    def split_rules_conflict(root):
        def saved_text(node):
            return norm("".join(t.text or "" for t in node.iter(*text_tags)))

        owners = {qn("w:" + name) for name in ("body", "hdr", "ftr", "tc", "footnote",
                                               "endnote", "comment", "txbxContent")}
        # Presence means a reference subject is active. True means the last
        # paragraph was an edition key with a value still to follow.
        pending_value = {}
        for paragraph in root.iter(qn("w:p")):
            line = saved_text(paragraph)
            if not line:
                continue
            owner = next((a for a in paragraph.iterancestors() if a.tag in owners), root)
            style = paragraph.find("./" + qn("w:pPr") + "/" + qn("w:pStyle"))
            style_id = style.get(qn("w:val")) if style is not None else None
            name = getattr(styles.get(style_id), "name", "") or style_id or ""
            if topic_label.fullmatch(line):
                pending_value[owner] = False
            elif other_label.fullmatch(line) or re.fullmatch(r"(?:heading|标题)[1-9]", norm(name), re.I):
                pending_value.pop(owner, None)
            elif owner in pending_value:
                label = edition_label.match(line)
                following = pending_value[owner]
                if (following or label or standard_cue.search(line)
                        or bare_correction.fullmatch(normalize_years(line))):
                    value = line[label.end():].lstrip("为:=") if label else line
                    if conflicting_value(value, numeric=bool(label or following), original=line):
                        return True
                pending_value[owner] = bool(edition_label.fullmatch(line))

        # The edition may run down a named column or across a named row.
        # Keep the matched column, so an unrelated cover edition is distinct.
        for table in root.iter(qn("w:tbl")):
            grid = [[saved_text(cell) for cell in row.findall(qn("w:tc"))]
                    for row in table.findall(qn("w:tr"))]
            cells = [v for row in grid for v in row]
            if not (any(topic_label.fullmatch(v) for v in cells)
                    and any(edition_label.fullmatch(v) for v in cells)):
                continue
            irregular = ("gridBefore", "gridAfter", "gridSpan", "vMerge", "hMerge")
            changed = next(table.iter(*(qn("w:" + tag) for tag in irregular)), None)
            if changed is not None or len({len(row) for row in grid}) != 1:
                # A merged or incomplete grid cannot establish a unique column.
                if any(conflicting_value(v, numeric=True) for v in cells):
                    return True
                continue
            for columns, key in ((topic_label, edition_label), (edition_label, topic_label)):
                active = set()
                for row in grid:
                    if any(key.fullmatch(v) for v in row) and any(
                            conflicting_value(row[j], numeric=True) for j in active):
                        return True
                    for j, value in enumerate(row):
                        if columns.fullmatch(value):
                            active.add(j)
                        elif other_label.fullmatch(value):
                            active.discard(j)
        return False

    with ZipFile(source) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            return False
        for name in archive.namelist():
            if not re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml", name):
                continue
            root = ET.fromstring(archive.read(name), parser=ET.XMLParser(resolve_entities=False, no_network=True))
            if split_rules_conflict(root):
                return False
            # Keep the topic and edition together within a saved paragraph
            # or table row, including split runs and unextracted nested cells.
            for scope in root.iter(qn("w:p"), qn("w:tr")):
                line = norm("".join(t.text or "" for t in scope.iter(*text_tags)))
                if excludes_render(line):
                    return False
            joined = norm("".join(t.text or "" for t in root.iter(*text_tags)))
            observed = len(marker.findall(joined))
            if observed != (body_count if name == "word/document.xml" else 0):
                return False
            if any(year != "2025" for year in dated.findall(joined)):
                return False
    return all(check_section(titles, group) for titles, group in sections())


def school_authority(overlay, requirements, template=None):
    """Check this optional render before conversion. Full semantic review still runs."""
    if not requested(overlay):
        return None
    from requirements_engine import extract_document_evidence, split_clauses
    from template_reconciliation import _bibliography_edition_holds, extract_template_evidence

    error = "school bibliography edition must explicitly support GB/T 7714-2025 without conflict"
    require(requirements.suffix.lower() == ".docx", error)
    written = extract_document_evidence(requirements)
    clauses = split_clauses(written)
    require(direct_edition_only(written["evidence"], requirements), error)
    if template:
        require(direct_edition_only(extract_document_evidence(template)["evidence"], template), error)
    evidence = extract_template_evidence(template) if template else {}
    observations = _bibliography_edition_holds(clauses, evidence, {})
    require(observations and all(row.get("status") == "school_written_edition_preserved"
                                 and row["written"]["classification"] == "explicit_directive"
                                 and row["written"]["edition_years"] == ["2025"]
                                 for row in observations), error)
    return {"written_edition": EDITION, "scope": "render_preflight_only",
            "requirements_sha256": sha256_file(requirements),
            "official_template_sha256": sha256_file(template) if template else None,
            "clause_ids": [row["written"]["clause_id"] for row in observations],
            "observations_sha256": sha256_json(observations)}


def bound_sources(conversion, *, authority=None, inputs=None, expected_docx=None):
    """Recheck consumed original files at reuse. A render receipt is not school authority."""
    receipt = conversion.get("article_number_projection")
    require((receipt is not None) == (authority is not None),
            "projection and school bibliography edition evidence differ")
    if receipt is None:
        return {}
    require(isinstance(authority, dict) and authority.get("written_edition") == EDITION
            and authority.get("scope") == "render_preflight_only", "invalid school bibliography edition")
    if inputs is not None:
        official = inputs.get("official_template_evidence")
        school = Path(inputs["requirements"]["path"])
        profile = Path(official["path"]) if official else None
        expected = school_authority(Path(inputs["tex_overlay"]["path"]), school, profile)
        require(authority == expected and sha256_file(school) == inputs["requirements"]["sha256"]
                and (not official or sha256_file(profile) == official["sha256"]),
                "changed school bibliography edition evidence")
        for key, role in (("source", "tex"), ("tex_overlay", "input_config")):
            require(conversion["sources"][role] == {k: inputs[key][k] for k in ("path", "sha256")},
                    "article conversion input differs from pinned source")
    return verify_conversion(conversion, expected_docx=expected_docx)


def verify_conversion(conversion, *, expected_docx=None, approved_root=None):
    """Re-read actual bytes and emitted bookmark results without recreating a display copy."""
    require(conversion["schema_version"] == "1.0" and conversion["pipeline"] == "thesis-forge"
            and conversion["citation_mode"] == "citeproc", "unexpected projection pipeline")
    receipt = conversion["article_number_projection"]
    check_projection(receipt, approved_root=approved_root)
    require(conversion.get("article_number_projection_sha256") == sha256_json(receipt),
            "changed article projection receipt")
    sources = receipt["sources"]
    require(all(conversion["sources"].get(k) == record for k, record in sources.items()),
            "projection source binding changed")
    config = Path(sources["input_config"]["path"])
    require(requested(config), "projection not declared by overlay")
    opts = read_overlay(config.read_bytes())["bibliography"]
    require(opts["article_number_edition"] == EDITION, "projection edition changed")
    for name, role in (("database_file", "bibliography"), ("csl_file", "csl")):
        if opts.get(name):
            require((config.parent / opts[name]).resolve() == Path(sources[role]["path"]),
                    "projection overlay source mismatch")
    declaration = conversion["source_dependencies"].get("bibliography_declaration")
    require(receipt["tex_bibliography"] == declaration and (declaration is None or
            declaration["source"] == sources["bibliography"]), "changed TeX bibliography declaration")
    dependencies = conversion["source_dependencies"]["files"]
    require(dependencies and all(dependencies[0][k] == conversion["sources"]["tex"][k]
                                 for k in ("path", "sha256")), "missing source dependency graph")
    verified = dict(sources)
    for index, item in enumerate(dependencies):
        path = Path(item["path"])
        require(approved_root is None or path.is_relative_to(approved_root),
                "source outside approved root")
        require(path.is_absolute() and path.resolve() == path and sha256_file(path) == item["sha256"],
                "changed TeX or AUX dependency")
        verified[f"dependency_{index}"] = item
    artifact = conversion["artifact"]
    path = Path(artifact["path"])
    require((expected_docx is None or path == Path(expected_docx).resolve())
            and path.is_absolute() and path.resolve() == path and sha256_file(path) == artifact["sha256"],
            "changed article conversion output")
    require(confirmed_rows(receipt, path) == receipt["output_check"], "changed article display evidence")
    if (receipt.get("bibtex") or {}).get("publisher_place_checks"):
        require(confirmed_rows(receipt, path, places=True) == receipt.get("publisher_place_output"),
                "changed publication place evidence")
    else:
        require("publisher_place_output" not in receipt, "unexpected publication place evidence")
    return verified


def document(path):
    from zipfile import BadZipFile, ZipFile
    from lxml import etree
    try:
        with ZipFile(path) as archive:
            return etree.fromstring(archive.read("word/document.xml"),
                                    etree.XMLParser(resolve_entities=False, no_network=True))
    except (BadZipFile, etree.XMLSyntaxError) as exc:
        raise ValueError("invalid article conversion document") from exc


def citation_bookmarks(receipt, directory):
    from postprocess_docx import normalize_citation_bookmarks_for_wps

    raw = document(directory / "raw.docx")
    normalized = normalize_citation_bookmarks_for_wps(raw)
    display = unique_records(strict_json_read(directory / "display.json"))
    available = set(display) | set(receipt["inline_ids"])
    require(all(k[4:] in available for k in normalized),
            "unbound or changed citeproc bookmark identity")
    return {name[4:]: value for name, value in normalized.items()}


def check_place_text(item, text):
    """Bind the literal place to the publication block of the cited entry."""
    label = {"book": "M", "report": "R", "thesis": "D"}.get(item.get("source_type"))
    size = item.get("length")
    require(label and type(size) is int and 0 < size <= 256, "invalid publication place binding")
    parts = re.split(r"\[" + label + r"(?:/[^\[\]]+)?\]", text)
    # This CSL starts the publication block after a full stop, following
    # the document type and optional edition. A title match is insufficient.
    tail = parts[-1]
    require(len(parts) == 2 and any(
        re.match(r"[：，]|\.(?=\s|$)", tail[m.end() + size:])
        and sha256_bytes(tail[m.end():m.end() + size].encode("utf8")) == item["value_sha256"]
        for m in re.finditer(r"\.\s+", tail)), "publication place changed or missing after citeproc")


def article_locator_matches(paragraph, identifier, w):
    """Match the final locator before the pinned style's optional URL and DOI."""
    # Exclude link text from the number search. NUL cannot occur in an XML text node,
    # so each linked span remains distinguishable even when split over several runs.
    masked = "".join(
        "\x00" if next(node.iterancestors(w + "hyperlink"), None) is not None else (node.text or "")
        for node in paragraph.iter(w + "t")
    ).rstrip()
    periodical = re.split(r"\[J(?:/[^\[\]]+)?\]", masked)
    if len(periodical) < 2:
        return False
    # The verified 2025 numeric CSL uses a full-width colon and ends its
    # publication block with a period. A number in the journal name or the
    # trailing access information is not evidence for the article locator.
    access = r"(?:\s+\x00+\.?)?(?:\s+DOI:\s*\x00+\.?)?"
    # Citeproc does not append another dot when the source ends with one.
    # The original spelling is bound to the source in external_candidates.
    printed = identifier if identifier.endswith(".") else identifier + "."
    return re.search("：" + re.escape(printed) + access + r"\Z", periodical[-1]) is not None


def confirmed_rows(receipt, staged, *, places=False):
    """Check the saved text for emitted references. No visual acceptance is inferred."""
    from postprocess_docx import W_NS

    w = "{" + W_NS + "}"
    inline = set(receipt["inline_same_id"])
    normalized = receipt["citation_bookmarks"]
    require(isinstance(normalized, dict) and len(normalized) == len(set(normalized.values())),
            "ambiguous citation bookmarks")
    body = document(staged).find(w + "body")
    require(body is not None, "missing projected document body")
    anchor_names = set(normalized.values())
    anchors = {}
    for node in body.iter(w + "bookmarkStart"):
        name = node.get(w + "name")
        if name in anchor_names:
            require(name not in anchors, "duplicate citation bookmark")
            anchors[name] = node
    require(set(anchors) == anchor_names, "citation bookmark lost during postprocessing")
    results = []
    checks = receipt["bibtex"]["publisher_place_checks"] if places else receipt["external_candidates"]
    for item in checks:
        key = item["id"]
        link = normalized.get(key)
        if link is None:
            results.append({"id": key, "state": "absent_from_bibliography"})
            continue
        if key in inline:
            results.append({"id": key, "state": "inline_precedence", "bookmark": link})
            continue
        start = anchors[link]
        para = start.getnext()
        end = para.getnext() if para is not None else None
        require(start.getparent() is body and para is not None and para.tag == w + "p"
                and para.find(w + "pPr/" + w + "pStyle") is not None
                and para.find(w + "pPr/" + w + "pStyle").get(w + "val") == "Bibliography"
                and end is not None and end.tag == w + "bookmarkEnd"
                and end.get(w + "id") == start.get(w + "id"), "ambiguous article bookmark range")
        text = "".join(node.text or "" for node in para.iter(w + "t"))
        if places:
            check_place_text(item, text)
        else:
            require(article_locator_matches(para, item["identifier"], w),
                    "article identifier changed or missing after citeproc")
        results.append({"id": key, "state": "matched", "bookmark": link,
                        "paragraph_sha256": sha256_bytes(text.encode("utf-8"))})
    return results


def attach_projection(data, path):
    receipt = strict_json_read(path)
    check_projection(receipt)
    sources = data["sources"]
    require(sources["input_config"] == receipt["sources"]["input_config"]
            and sources["bibliography"]["sha256"] == receipt["display_sha256"]
            and sources["csl"]["sha256"] == STYLE_SHA,
            "conversion did not consume the staged bibliography or style")
    if "metadata" in receipt["sources"]:
        require(sha256_file(path.parent / "inline.yaml") == receipt["sources"]["metadata"]["sha256"],
                "changed metadata snapshot")
    declaration = data["source_dependencies"].get("bibliography_declaration")
    require(declaration is None or declaration["source"] == receipt["sources"]["bibliography"],
            "TeX bibliography declaration does not match projection")
    receipt["tex_bibliography"] = declaration
    receipt["citation_bookmarks"] = citation_bookmarks(receipt, path.parent)
    artifact = Path(data["artifact"]["path"])
    receipt["output_check"] = confirmed_rows(receipt, artifact)
    if (receipt.get("bibtex") or {}).get("publisher_place_checks"):
        receipt["publisher_place_output"] = confirmed_rows(receipt, artifact, places=True)
    sources.update(receipt["sources"])
    data["article_number_projection"] = receipt
    data["article_number_projection_sha256"] = sha256_json(receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "overlay", "directory", "pandoc", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("manifest", "bibliography", "csl", "metadata"):
        parser.add_argument("--" + name, default="")
    parser.add_argument("--duplicates", type=int, default=0)
    parser.add_argument("--extra-count", type=int, default=0)
    try:
        stage(parser.parse_args())
    except (ValueError, OSError, yaml.YAMLError, subprocess.SubprocessError) as exc:
        print(f"article-number projection on hold: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
