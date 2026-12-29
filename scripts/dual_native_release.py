#!/usr/bin/env python3
"""Issue and verify local, editor-specific evidence for formal DOCX release."""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import subprocess
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from artifact_io import atomic_write_text, paths_alias
from render_attestation import default_key_path, load_key as load_word_export_key
from render_attestation import is_vm_report, verify as verify_word_export
from semantic_contract import sha256_file, strict_json_dumps, strict_json_loads, strict_json_read

if TYPE_CHECKING:
    import fitz

PROTOCOL = "dual_native_release_v1"
CAPTURE_SOURCE = "trusted_observer_native_open_export_and_review"
CAPTURE_REQUEST = "native_release_capture_request_v1"
SIGNATURE_NAMESPACE = "thesis-native-release-v1"
EDITOR_NAMES = {"word": "Microsoft Word", "wps": "WPS Office"}
LAYOUT_CHECKS = {
    "formula": ("equations_and_symbols",),
    "table": ("tables_and_splits",),
    "figure_caption": ("figures_and_captions",),
    "pagination": ("visible_folio_and_page_mapping", "whitespace_and_page_breaks"),
    "toc": ("contents_entries_and_targets",),
    "cover": ("source_rule_and_section_mapping",),
}
FORMULA_NUMBER_ROLES = {"equation_number", "equation_label", "formula_number", "formula_label"}
FORMULA_NUMBER = re.compile(r"\((?:[A-Za-z0-9]+[.-])?\d+\)$")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, BadZipFile, ElementTree.ParseError, RuntimeError,
          ImportError, subprocess.SubprocessError)


@dataclass(frozen=True)
class ReleaseInputs:
    """The Word inputs are also checked by the existing Word release gates."""

    word_receipt: Path | None
    wps_receipt: Path | None
    word_render: Path | None
    word_review: Path | None
    format_spec: Path | None
    source_clauses: Path | None


def _object(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"no regular JSON evidence file at {path}")
    value = strict_json_read(path)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _trust_path(editor: str) -> Path:
    return default_key_path().with_name(f"native-release-{editor}.allowed-signers")


def _signature_path(receipt: Path) -> Path:
    return receipt.with_name(receipt.name + ".sig")


def _verified_observer(editor: str, receipt: Path, payload: bytes) -> dict:
    trust_path = _trust_path(editor)
    if trust_path.is_symlink() or not trust_path.is_file():
        raise ValueError(f"trusted {editor} native observation key is unconfigured")
    info = trust_path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError("trusted native observation key file must be owned by the operator and protected from writes")
    trust = file_record(trust_path)
    principal = f"thesis-native-{editor}"
    fields = trust_path.read_text(encoding="utf-8").split()
    if len(fields) != 3 or fields[:2] != [principal, "ssh-ed25519"]:
        raise ValueError("expected a single pinned Ed25519 observation key for this editor")
    key_id = hashlib.sha256(base64.b64decode(fields[2], validate=True)).hexdigest()
    signature_path = _signature_path(receipt)
    if not signature_path.is_file():
        raise ValueError("independent native observer signature is missing")
    signature = file_record(signature_path)
    verified = subprocess.run(
        ["/usr/bin/ssh-keygen", "-Y", "verify", "-f", trust["path"], "-I", principal,
         "-n", SIGNATURE_NAMESPACE, "-s", signature["path"]],
        input=payload, capture_output=True, timeout=10, check=False,
    )
    if verified.returncode != 0:
        raise ValueError("independent native observer signature is invalid")
    _bound_file(trust)
    _bound_file(signature)
    return {
        "method": "pinned_ssh_signature", "principal": principal, "key_id": key_id,
        "signature": signature, "trust_pin": trust,
    }


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _version(value: Any) -> bool:
    return isinstance(value, str) and re.match(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)*\b", value) is not None


def _bound_file(record: dict) -> Path:
    path = Path(record["path"])
    if not path.is_absolute() or file_record(path) != record:
        raise ValueError("referenced evidence path or bytes changed")
    return path


def file_record(path: Path) -> dict:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"no regular evidence file at {path}")
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256_file(path)}


def _file_references(value: Any, label: str = ""):
    if isinstance(value, dict):
        if {"bytes", "sha256", "path"} <= value.keys() and isinstance(value["path"], str):
            path = Path(value["path"])
            if path.is_absolute():
                yield label, value
            return
        for key, child in value.items():
            yield from _file_references(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from _file_references(child, label)


def _review_dependencies(path: Path) -> dict[str, dict]:
    """Walk the evidence references used in a v2 review, including its nested receipts."""
    dependencies = {}
    visited = set()
    pending = [path.resolve()]
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        for label, record in _file_references(_object(current)):
            record_path = record["path"]
            if record_path in dependencies and dependencies[record_path] != record:
                raise ValueError("conflicting versions of one visual evidence file")
            dependencies[record_path] = record
            if label in {"base_manifest", "human_review_receipt", "issue_ledger", "source_report"}:
                pending.append(Path(record_path).resolve())
    return dependencies


def receipt_dependencies(receipt_path: Path | None, editor: str) -> set[Path]:
    """Expose referenced input paths so a caller can protect them from output aliasing."""
    if receipt_path is None:
        return set()
    paths = {_signature_path(receipt_path).resolve(), _trust_path(editor).resolve()}
    try:
        files = _object(receipt_path)["files"]
        paths.update(Path(record["path"]).resolve() for _, record in _file_references(files))
    except ERRORS:
        return paths
    try:
        paths.update(Path(path).resolve() for path in _review_dependencies(Path(files["visual_review"]["path"])))
    except ERRORS:
        pass
    return paths


def _pdf_origin(pdf: fitz.Document, editor: str, system: str) -> dict:
    origin = {field: pdf.metadata.get(field, "") for field in ("creator", "producer")}
    labels = " ".join(origin.values()).casefold().replace("®", "")
    if any(name in labels for name in ("libreoffice", "openoffice", "soffice", "pandoc")):
        raise ValueError("PDF identifies a non-native renderer")
    creator = origin["creator"].strip().casefold()
    if editor == "wps" and creator not in {"wps 文字", "wps writer", "wps office", "wps office writer"}:
        raise ValueError("PDF creator does not identify WPS Writer")
    if editor == "word" and "microsoft word" not in labels and creator != "word":
        raise ValueError("PDF does not identify Microsoft Word")
    if "quartz pdfcontext" in labels and system != "Darwin":
        raise ValueError("PDF origin conflicts with the observed operating system")
    return origin


def _docx_layout(docx: Path) -> set[str]:
    """Identify evidence that makes a layout category applicable."""
    from toc_refresh import toc_style_definitions,toc_style_kind
    present = {"pagination"}
    with ZipFile(docx) as archive:
        definitions=toc_style_definitions(ElementTree.fromstring(archive.read("word/styles.xml"))
                                          if "word/styles.xml" in archive.namelist() else None)
        for name in archive.namelist():
            if not re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes)\.xml", name):
                continue
            xml = ElementTree.fromstring(archive.read(name))
            tags = {item.tag for item in xml.iter()}
            fields = " ".join(item.text or "" for item in xml.iter(f"{W}instrText"))
            fields += " " + " ".join(item.get(f"{W}instr", "") for item in xml.iter(f"{W}fldSimple"))
            legacy_math = any(
                item.get("ProgID", "").casefold().startswith(("equation.", "mathtype"))
                for item in xml.iter()
            )
            if legacy_math or {f"{M}oMath", f"{M}oMathPara"} & tags or re.search(r"\bSEQ\s+(?:equation|formula|公式)", fields, re.I):
                present.add("formula")
            if f"{W}tbl" in tags:
                present.add("table")
            if {f"{W}drawing", f"{W}pict"} & tags or re.search(r"\bSEQ\s+(?:fig|figure|图)", fields, re.I):
                present.add("figure_caption")
            if re.search(r"(?:^|\s)TOC(?:\s|$)", fields, re.I):
                present.add("toc")
            for item in xml.iter(f"{W}pStyle"):
                style = item.get(f"{W}val", "").casefold()
                if style.startswith(("cover", "titlepage", "封面")):
                    present.add("cover")
                if toc_style_kind(item.get(f"{W}val"),definitions):
                    present.add("toc")
    return present


def _layout_checks(layout: dict, review: dict, docx: Path) -> dict:
    if set(layout) != set(LAYOUT_CHECKS):
        raise ValueError("all six layout categories must have a reviewed disposition")
    pages = {row["page_number"]: row for row in review["pages"]}
    dispositions = {
        number: {check["item_id"]: check["status"] for check in row["checklist"]}
        for number, row in pages.items()
    }
    required_pages = {
        "pagination": set(pages),
        "cover": {number for number, row in pages.items() if row["page_map"]["page_type"] == "cover"},
        "toc": {number for number, row in pages.items()
                if row["page_map"]["page_type"] == "contents"
                or row["page_map"]["applicability"]["contents_entries_and_targets"]},
    }
    for area in ("formula", "table", "figure_caption"):
        required_pages[area] = {
            number for number, checks in dispositions.items() if checks.get(LAYOUT_CHECKS[area][0]) in {"pass", "issue"}
        }
    present = _docx_layout(docx) | {key for key, numbers in required_pages.items() if numbers}
    for area, relevant_checks in LAYOUT_CHECKS.items():
        row = layout[area]
        selected = row["pages"]
        if (not isinstance(selected, list) or any(type(number) is not int for number in selected)
                or sorted(set(selected)) != selected or not set(selected) <= pages.keys()
                or not _text(row.get("observation"))):
            raise ValueError(f"{area} has invalid pages or a missing observation")
        if row["status"] == "not_applicable" and area not in present and not selected:
            continue
        if (row["status"] != "passed" or not selected
                or not required_pages.get(area, set()) <= set(selected)):
            raise ValueError(f"{area} lacks a passing observation on its applicable pages")
        for number in selected:
            # The v2 verifier already checked the source-based dispositions for any issues.
            if any(dispositions[number].get(check) not in {"pass", "issue"} for check in relevant_checks):
                raise ValueError(f"{area} lacks a matching visual pass on page {number}")
    return layout


def _font_label(name: str) -> str:
    return re.sub(r"[^\w]", "", re.sub(r"^[A-Z]{6}\+", "", name)).casefold()


def _font_area(role: str) -> str | None:
    for prefix, area in (
        ("equation", "formula"), ("formula", "formula"), ("table", "table"),
        ("figure", "figure_caption"), ("toc", "toc"), ("contents", "toc"), ("cover", "cover"),
    ):
        if role == prefix or role.startswith(prefix + "_"):
            return area
    return None


def _normalized_label(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("−", "-").strip()


def _source_paragraphs(docx: Path):
    from docx import Document
    from docx_semantics import iter_document_nodes

    return [node.paragraph for node in iter_document_nodes(Document(docx))]


def _source_formula_numbers(paragraphs: list) -> tuple[Counter, dict[str, tuple[str, ...]]]:
    from docx_semantics import is_display_equation

    numbers = Counter()
    glyph_slots = {}
    for paragraph in paragraphs:
        node = paragraph._p
        numbered_style = any(
            style.get(f"{W}val", "").lower() == "tjufeequationnumber"
            for style in node.iter(f"{W}rStyle")
        )
        legacy = any(item.get("ProgID", "").casefold().startswith(("equation.", "mathtype")) for item in node.iter())
        if not numbered_style and not legacy and not is_display_equation(paragraph):
            continue
        text = "".join(run_text.text or "" for run_text in node.iter(f"{W}t")).strip()
        characters = [
            (letter, _glyph_slot(raw)) for raw in text
            for letter in unicodedata.normalize("NFKC", raw).replace("−", "-")
        ]
        if number := FORMULA_NUMBER.search("".join(letter for letter, _ in characters)):
            label = number.group()
            slots = tuple(slot for _, slot in characters[number.start():number.end()])
            if label in glyph_slots and glyph_slots[label] != slots:
                raise ValueError("source formula number has ambiguous glyph slots")
            glyph_slots[label] = slots
            numbers[label] += 1
        elif (numbered_style or legacy) and text.strip():
            raise ValueError("a styled or legacy formula number could not be resolved")
    return numbers, glyph_slots


def _pdf_formula_numbers(
    lines: list[list[dict]], source_slots: dict[str, tuple[str, ...]],
) -> dict[str, list[list[dict]]]:
    numbers: dict[str, list[list[dict]]] = {}
    for spans in lines:
        characters = [
            (letter, span_id)
            for span_id, span in enumerate(spans)
            for raw in span["text"]
            for letter in unicodedata.normalize("NFKC", raw).replace("−", "-")
        ]
        text = "".join(letter for letter, _ in characters).rstrip()
        match = FORMULA_NUMBER.search(text)
        if not match or match.group() not in source_slots:
            continue
        prefix = text[:match.start()]
        if prefix.strip() and not re.search(r"\s{2,}$|[=≈≠≤≥∑∫√±×÷]", prefix):
            continue
        pieces = []
        labelled = [
            (letter, slot, span_id)
            for (letter, span_id), slot in zip(characters[match.start():match.end()], source_slots[match.group()])
        ]
        for (slot, span_id), chars in groupby(labelled, key=lambda char: char[1:]):
            pieces.append({
                "slot": slot, "text": "".join(letter for letter, _, _ in chars), "span": spans[span_id],
            })
        numbers.setdefault(match.group(), []).append(pieces)
    return numbers


def _glyphs_in_slot(text: str, slot: str) -> bool:
    if slot == "cjk":
        return any(unicodedata.east_asian_width(char) in {"F", "W"} for char in text)
    return any(
        unicodedata.name(char, "").startswith(("LATIN", "DIGIT"))
        for char in unicodedata.normalize("NFKC", text)
    )


def _glyph_slot(char: str) -> str:
    return "cjk" if _glyphs_in_slot(char, "cjk") else "latin"


def _font_checks(
    pdf: fitz.Document, checks: list, absences: list, spec: dict, layout: dict, docx: Path,
) -> list[dict]:
    import fitz
    from applicability import evaluate_applicability
    from post_generation_format_audit import normalize_value

    if not isinstance(checks, list) or not checks:
        raise ValueError("actual font and size observations are missing")
    if not isinstance(absences, list):
        raise ValueError("font glyph absences must be a list")
    absences_by_page: dict[int, list[dict]] = {}
    for absence in absences:
        number = absence["page"]
        if type(number) is not int or not 1 <= number <= len(pdf):
            raise ValueError("font slot absence has no physical page binding")
        absences_by_page.setdefault(number, []).append(absence)
    requirements = {requirement["id"]: requirement for requirement in spec["requirements"]}
    missing_targets = set()
    for rid, requirement in requirements.items():
        target = requirement.get("properties", {}).get("font", {})
        if not any(target.get(name) is not None for name in ("cjk", "latin", "size_pt")):
            continue
        applicable = evaluate_applicability(requirement.get("applicability"), thesis_profile=spec.get("thesis_profile"))
        area = _font_area(requirement["role"])
        if applicable["result"] == "false" or (area and layout[area]["status"] == "not_applicable"):
            continue
        slots = [slot for slot in ("cjk", "latin") if target.get(slot)]
        missing_targets.update((rid, slot) for slot in (slots or [None]))
    formula_targets = {
        rid for rid, _ in missing_targets if requirements[rid]["role"] in FORMULA_NUMBER_ROLES
    }
    paragraphs = _source_paragraphs(docx) if formula_targets or absences else []
    source_formula_numbers, source_slots = _source_formula_numbers(paragraphs) if formula_targets else (Counter(), {})
    if formula_targets and not source_formula_numbers:
        raise ValueError("source-bound formula number instances are unresolved")
    formula_slots = {
        rid: {slot for slot in ("cjk", "latin") if requirements[rid]["properties"]["font"].get(slot)}
        for rid in formula_targets
    }
    required_formula_pieces = set()
    observed_formula_pieces = set()
    active_formula_slots = set()
    all_visible_formulas = Counter()
    by_page: dict[int, list[dict]] = {}
    for check in checks:
        number = check["page"]
        if (type(number) is not int or not 1 <= number <= len(pdf)
                or any(not _text(check.get(key)) for key in ("text", "font", "requirement"))
                or type(check.get("size_pt")) not in {int, float} or not 0 < check["size_pt"] <= 1000
                or check["status"] != "passed"):
            raise ValueError("font check lacks a passing, page-specific observation")
        requirement = requirements.get(check["requirement_id"])
        if requirement is None:
            raise ValueError("font check has no current source requirement")
        target = requirement.get("properties", {}).get("font", {})
        slot = check.get("font_slot")
        if slot not in {"cjk", "latin"}:
            raise ValueError("font check must identify its source font slot")
        area = _font_area(requirement["role"])
        if area and number not in layout[area]["pages"]:
            raise ValueError("font check is outside the reviewed pages for its source role")
        expected_name = target.get(slot)
        if check["requirement_id"] not in formula_targets and any(target.get(name) for name in ("cjk", "latin")) and not expected_name:
            raise ValueError("font check uses a slot without a source font target")
        if expected_name:
            prop = f"font.{slot}"
            observed = _font_label(normalize_value(prop, check["font"]))
            expected = _font_label(normalize_value(prop, expected_name))
            # Some PDFs identify the PostScript face instead of the family.
            compatible = {expected, expected + "regular"}
            if expected == "timesnewroman":
                compatible.update({"timesnewromanpsmt", "timesnewromanpsboldmt",
                                   "timesnewromanpsitalicmt", "timesnewromanpsbolditalicmt"})
            if observed not in compatible:
                raise ValueError(f"actual PDF font differs from the source requirement on page {number}")
        if target.get("size_pt") is not None and abs(check["size_pt"] - target["size_pt"]) > 0.05:
            raise ValueError(f"actual PDF font size differs from the source requirement on page {number}")
        missing_targets.discard((check["requirement_id"], slot if expected_name else None))
        by_page.setdefault(number, []).append(check)
    inventory = []
    for number, page in enumerate(pdf, 1):
        text = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
        lines = [
            [span for span in line["spans"] if span.get("alpha", 255) > 0]
            for block in text["blocks"] for line in block.get("lines", [])
        ]
        spans = [span for line in lines for span in line if span["text"].strip()]
        formulas = {}
        if formula_targets and number in layout["formula"]["pages"]:
            formulas = _pdf_formula_numbers(lines, source_slots)
            all_visible_formulas.update({label: len(occurrences) for label, occurrences in formulas.items()})
            for rid, slots in formula_slots.items():
                for label, occurrences in formulas.items():
                    if len(occurrences) != 1:
                        raise ValueError(f"rendered formula number is ambiguous on page {number}")
                    for index, piece in enumerate(occurrences[0]):
                        required_formula_pieces.add((rid, number, label, index))
                        if piece["slot"] in slots:
                            active_formula_slots.add((rid, piece["slot"]))
        if not spans:
            if number in by_page or number in absences_by_page:
                raise ValueError(f"font observation has no PDF text on page {number}")
            continue
        if number not in by_page:
            raise ValueError(f"font observations omit text-bearing page {number}")
        embedded = {_font_label(font[3]) for font in page.get_fonts() if font[1] != "n/a" and font[0] > 0}
        for check in by_page[number]:
            rid = check["requirement_id"]

            def matches(span: dict) -> bool:
                return (check["font"] == span["font"] and abs(check["size_pt"] - span["size"]) <= 0.05
                        and _font_label(span["font"]) in embedded)

            if rid in formula_targets:
                label = _normalized_label(check["formula_number"])
                observed_text = _normalized_label(check["text"])
                occurrences = formulas.get(label, [])
                matched_pieces = {
                    (rid, number, label, index)
                    for index, piece in enumerate(occurrences[0] if occurrences else [])
                    if piece["slot"] == check["font_slot"]
                    if piece["text"] in observed_text and matches(piece["span"])
                }
                if not matched_pieces or observed_text not in label:
                    raise ValueError(f"font observation does not cover the actual formula number on page {number}")
                observed_formula_pieces.update(matched_pieces)
            elif not any(check["text"] in span["text"] and matches(span) for span in spans):
                raise ValueError(f"font observation does not match embedded PDF text on page {number}")
        line_text = ["".join(span["text"] for span in line).strip() for line in lines if line]
        for absence in absences_by_page.get(number, []):
            rid, slot, target_text = absence["requirement_id"], absence["font_slot"], absence["text"]
            source_index, rendered_lines = absence["source_paragraph"], absence["rendered_lines"]
            if type(source_index) is not int or not 1 <= source_index <= len(paragraphs):
                raise ValueError("font slot absence has no source paragraph")
            source_text = "".join(node.text or "" for node in paragraphs[source_index - 1]._p.iter(f"{W}t"))
            if (not isinstance(rendered_lines, list) or not rendered_lines or not all(_text(line) for line in rendered_lines)
                    or not any(line_text[index:index + len(rendered_lines)] == rendered_lines
                               for index in range(len(line_text)))
                    or re.sub(r"\s+", "", "".join(rendered_lines)) != re.sub(r"\s+", "", source_text)
                    or target_text != source_text):
                raise ValueError("font slot absence must cover the complete source role paragraph")
            if ((rid, slot) not in missing_targets or not _text(absence.get("observation"))
                    or rid in formula_targets or _glyphs_in_slot(target_text, slot)
                    or not any(check["requirement_id"] == rid and check["text"] in target_text
                               for check in by_page[number])):
                raise ValueError(f"font slot absence lacks matching rendered role text on page {number}")
            missing_targets.discard((rid, slot))
        inventory.append({
            "page": number,
            "fonts": [{"font": name, "size_pt": size} for name, size in sorted({
                (span["font"], round(span["size"], 3)) for span in spans
            })],
        })
    missing_targets = {
        (rid, slot) for rid, slot in missing_targets
        if rid not in formula_targets or slot is None or (rid, slot) in active_formula_slots
    }
    if missing_targets:
        raise ValueError("font observations omit source targets: " + ", ".join(
            sorted(f"{rid}:{slot or 'size_pt'}" for rid, slot in missing_targets)
        ))
    if all_visible_formulas != source_formula_numbers or observed_formula_pieces != required_formula_pieces:
        raise ValueError("font observations do not cover every source-bound visible formula number")
    return inventory


def _native_capture_record(editor: str, files: dict, current: dict, observed_at: datetime) -> str:
    from PIL import Image

    request = _object(_bound_file(files["capture_request"]))
    if (request["protocol"] != CAPTURE_REQUEST or request["editor"] != editor
            or request["docx"] != current or not _text(request["capture_id"])):
        raise ValueError("native capture request does not bind the exact final DOCX and editor")
    created_at = datetime.fromisoformat(request["created_at"])
    if created_at.tzinfo is None or not created_at <= observed_at <= datetime.now(timezone.utc):
        raise ValueError("native observation is outside its capture window")
    snapshots = [files[label] for label in ("native_open_snapshot", "native_export_snapshot")]
    if snapshots[0]["sha256"] == snapshots[1]["sha256"]:
        raise ValueError("native opening and export require distinct observed snapshots")
    for record in snapshots:
        with Image.open(_bound_file(record)) as image:
            if image.format not in {"PNG", "JPEG"}:
                raise ValueError("native snapshots must be PNG or JPEG")
            image.verify()
    return request["capture_id"]


def _mechanical_toc_evidence(final: Path, pdf: Path, layout: dict, docx_record: dict, pdf_record: dict, review: dict | None = None) -> dict:
    """Recompute actual rendered TOC labels from exact bound bytes, not review claims."""
    from native_toc_folio_gate import audit_toc_folios
    result = audit_toc_folios(final, pdf)
    if result.get("docx_sha256") != docx_record["sha256"] or result.get("pdf_sha256") != pdf_record["sha256"]:
        raise ValueError("mechanical TOC evidence artifact hash differs from signed capture")
    if result["status"] == "hold":
        raise ValueError("mechanical TOC folio gate: " + ", ".join(
            str(finding["code"]) for finding in result["findings"]))
    if layout["toc"]["status"] == "passed" and result["status"] != "verified":
        raise ValueError("mechanical TOC folio gate: applicable contents lacks a bound serialized TOC")
    if review is not None:
        declared = {row["page_number"] for row in review["pages"]
                    if row["page_map"]["page_type"] == "contents"}
        origins = {row["source_physical_page"] for row in result["rows"]}
        scope = {region["physical_page"] for binding in result.get("toc_scope_bindings", [])
                 for region in binding["regions"]}
        starts = {binding["start_anchor"]["physical_page"] for binding in result.get("toc_scope_bindings", [])}
        if not (origins | starts) <= declared <= (scope | starts):
            raise ValueError("mechanical TOC folio gate: toc_page_map_scope_mismatch")
        result["page_map_binding"] = {"status": "verified", "declared_contents_pages": sorted(declared),
                                      "source_row_pages": sorted(origins), "source_title_pages": sorted(starts),
                                      "source_scope_pages": sorted(scope)}
    return result


def _audit_source_headers(final: Path, pdf: Path, spec: dict) -> dict:
    from applicability import evaluate_applicability
    from dynamic_styleref_header_gate import audit_styleref_headers

    def requests_dynamic(properties):
        return properties.get("header_content", {}).get("right_field") == "styleref_heading_1"

    required = requests_dynamic(spec.get("roles", {}).get("header", {})) or any(
        r.get("role") == "header" and requests_dynamic(r.get("properties", {}))
        and evaluate_applicability(r.get("applicability"), thesis_profile=spec.get("thesis_profile"))["result"] != "false"
        for r in spec.get("requirements", [])
    )
    return audit_styleref_headers(final, pdf, require_dynamic=required, require_heading1=required)


def _mechanical_styleref_evidence(final: Path, pdf: Path, spec: dict, docx_record: dict,
                                  pdf_record: dict, review: dict) -> dict:
    result = _audit_source_headers(final, pdf, spec)
    if result.get("docx_sha256") != docx_record["sha256"] or result.get("pdf_sha256") != pdf_record["sha256"]:
        raise ValueError("mechanical STYLEREF evidence artifact hash differs from signed capture")
    if result["status"] == "hold":
        raise ValueError("mechanical STYLEREF header gate: " + ", ".join(
            str(finding["code"]) for finding in result["findings"]))
    if result["status"] == "verified":
        if {row["physical_page"] for row in result["pages"]} != {
            row["page_number"] for row in review["pages"]
        }:
            raise ValueError("mechanical STYLEREF header gate: styleref_page_map_mismatch")
    return result


def _click_zones(folio: str) -> list[str]:
    zones = ["title", "folio_center"]
    if len(folio) > 1:
        zones.extend(f"folio_char_{i}" for i in range(1, len(folio) + 1))
    return zones


def _interaction_template(capture_id: str, toc: dict, headers: dict) -> dict:
    """Preallocate only identifiers. No observation can be inferred from the PDF."""
    rows = {}
    for row in toc["rows"]:
        clicks = {zone: dict.fromkeys(("gesture", "target_title", "target_physical_page", "target_footer"))
                  for zone in _click_zones(row["printed_folio"])}
        rows[row["anchor"]] = {"source_physical_page": None, "displayed_title": None,
                               "displayed_folio": None, "clicks": clicks}
    pages = {str(page["physical_page"]): {"opened": None, "reopened": None}
             for page in headers["pages"] if page["status"] == "verified"}
    fields = dict.fromkeys(("TOC", "PAGE")) if rows else {}
    if pages:
        fields["STYLEREF"] = None
    return {"scope": None, "capture_id": capture_id, "saved_docx_sha256": None,
            "reopened_docx_sha256": None, "pdf_sha256": None, "closed_and_reopened": None,
            "fields_after_reopen": fields, "toc": rows, "headers": pages}


def _editor_interaction(observation: dict, capture_id: str, docx_sha: str, pdf_sha: str,
                        toc: dict, headers: dict) -> dict:
    """Check the witness's first direct activations on the reopened, frozen desktop source."""
    template = _interaction_template(capture_id, toc, headers)
    if not template["fields_after_reopen"]:
        return {"status": "not_applicable", "web_verified": False, "live_update_verified": False}

    def require(ok, reason):
        if not ok:
            raise ValueError("editor_interaction_" + reason)

    data = observation.get("editor_interaction")
    require(isinstance(data, dict), "missing")
    require(set(data) == set(template) and data["scope"] == "desktop_full_document", "scope")
    require(data["capture_id"] == capture_id and data["pdf_sha256"] == pdf_sha
            and data["saved_docx_sha256"] == data["reopened_docx_sha256"] == docx_sha, "binding")
    require(data["closed_and_reopened"] is True, "reopen")
    require(data["fields_after_reopen"] == dict.fromkeys(template["fields_after_reopen"], "active"), "fields")
    rows, pages = data["toc"], data["headers"]
    require(isinstance(rows, dict) and rows.keys() == template["toc"].keys(), "toc_coverage")
    require(isinstance(pages, dict) and pages.keys() == template["headers"].keys(), "header_coverage")
    for row in toc["rows"]:
        anchor = row["anchor"]
        record, expected = rows[anchor], template["toc"][anchor]
        require(isinstance(record, dict) and record.keys() == expected.keys()
                and type(record["source_physical_page"]) is int
                and record["source_physical_page"] == row["source_physical_page"]
                and record["displayed_title"] == row["title"]
                and record["displayed_folio"] == row["printed_folio"], f"source_{anchor}")
        clicks = record["clicks"]
        require(isinstance(clicks, dict) and clicks.keys() == expected["clicks"].keys(),
                f"click_coverage_{anchor}")
        for zone, click in clicks.items():
            require(isinstance(click, dict) and click.keys() == expected["clicks"][zone].keys()
                    and click["gesture"] in ("click", "ctrl_click", "cmd_click")
                    and type(click["target_physical_page"]) is int
                    and click["target_physical_page"] == row["target_physical_page"]
                    and click["target_title"] == row["title"]
                    and click["target_footer"] == row["target_footer"], f"click_{anchor}_{zone}")
    for page in headers["pages"]:
        if page["status"] == "verified":
            key = str(page["physical_page"])
            require(pages[key] == dict.fromkeys(("opened", "reopened"), page["expected_header"]),
                    f"header_page_{key}")
    return {"status": "witnessed", "observation": data, "web_verified": False, "live_update_verified": False}


def _verify_capture(editor: str, payload: dict, final: Path, inputs: ReleaseInputs) -> tuple[dict, dict[str, dict]]:
    import fitz
    from visual_page_review import verify_visual_review_report

    observation = payload["observation"]
    if (payload["protocol"] != PROTOCOL or payload["editor"] != editor
            or observation["source"] != CAPTURE_SOURCE or not _text(observation["observer"])):
        raise ValueError("native editor provenance is missing or unsupported")
    if observation["status"] != "passed":
        raise ValueError(f"native observation has no passing conclusion ({observation['status']})")
    observed_at = datetime.fromisoformat(observation["observed_at"])
    if observed_at.tzinfo is None:
        raise ValueError("native observation must have a timezone")
    system = observation["platform"]["system"]
    if system not in {"Darwin", "Windows"} or not _version(observation["platform"]["version"]):
        raise ValueError("native platform or platform version is unknown")
    differences = observation["accepted_differences"]
    if not isinstance(differences, list) or not all(_text(item) for item in differences):
        raise ValueError("accepted differences need an explicit explanation")
    files = payload["files"]
    if set(files) != {"docx", "pdf", "render_report", "visual_review", "capture_request",
                      "native_open_snapshot", "native_export_snapshot"}:
        raise ValueError("the capture must bind its source, export, native snapshots, and review")
    current = file_record(final)
    if (files["docx"] != current
            or observation["docx_sha256_before_open"] != current["sha256"]
            or observation["docx_sha256_after_export"] != current["sha256"]):
        raise ValueError("native capture final DOCX SHA-256 mismatch")
    capture_id = _native_capture_record(editor, files, current, observed_at)
    pdf = _bound_file(files["pdf"])
    render = _bound_file(files["render_report"])
    review_path = _bound_file(files["visual_review"])
    if paths_alias(Path(record["path"]) for record in files.values()):
        raise ValueError("native capture evidence files must be distinct")
    if editor == "word" and (
        inputs.word_render is None or render != inputs.word_render.resolve()
        or inputs.word_review is None or review_path != inputs.word_review.resolve()
    ):
        raise ValueError("receipt must identify the same Word render and visual review used by the existing gates")
    if inputs.format_spec is None or inputs.source_clauses is None:
        raise ValueError("source clauses and format spec are required for native visual review")
    review_dependencies = _review_dependencies(review_path)
    render_evidence = _object(render)
    renderer = render_evidence["renderer"]
    if (renderer["name"] != EDITOR_NAMES[editor] or not _version(renderer["version"])
            or renderer["version"] != observation["editor_version"]):
        raise ValueError("observed editor and version differ from the render report")
    if editor == "word":
        vm = is_vm_report(render_evidence)
        if vm != (system == "Windows"):
            raise ValueError("Word exporter and observed operating system disagree")
        word_key = load_word_export_key(windows_vm=vm)
        if word_key is None or not verify_word_export(render_evidence, word_key):
            raise ValueError("independent Microsoft Word export signature is invalid or missing")
        if vm:
            export = render_evidence["vm_export"]
            captured = datetime.fromisoformat(render_evidence["created_at"])
            requested = datetime.fromisoformat(_object(_bound_file(files["capture_request"]))["created_at"])
            if (export["capture_id"] != capture_id
                    or captured.tzinfo is None or not requested <= captured <= observed_at
                    or render_evidence["source_docx"] != current
                    or any(render_evidence["rendered_pdf"][k] != v for k, v in files["pdf"].items())
                    or export["vm_id"] != observation["platform"].get("vm_id")
                    or export["request_sha256"] != files["capture_request"]["sha256"]
                    or export["system_version"] != observation["platform"]["version"]
                    or export["docx_after"] != current["sha256"]
                    or export["pdf_sha256"] != files["pdf"]["sha256"]):
                raise ValueError("Windows Word export differs from the independently observed capture")
    elif render_evidence.get("operating_system") != system:
        raise ValueError("observed WPS platform differs from the capture descriptor")
    with fitz.open(pdf) as rendered:
        if not rendered.is_pdf or not len(rendered):
            raise ValueError("native PDF is empty or unreadable")
        origin = _pdf_origin(rendered, editor, system)
    visual = verify_visual_review_report(
        review_path, final_docx=final, pdf=pdf, render_report=render,
        format_spec_path=inputs.format_spec, source_clauses_path=inputs.source_clauses,
        required_scope=f"{editor}_delivery",
    )
    if not visual["valid"]:
        raise ValueError("full-page review verification failed: " + ", ".join(visual["blockers"]))
    review = _object(review_path)
    layout = _layout_checks(observation["layout"], review, final)
    toc_evidence = _mechanical_toc_evidence(final, pdf, layout, current, files["pdf"], review)
    header_evidence = _mechanical_styleref_evidence(final, pdf, _object(inputs.format_spec), current, files["pdf"], review)
    with fitz.open(pdf) as rendered:
        inventory = _font_checks(
            rendered, observation["fonts"], observation.get("font_absences", []),
            _object(inputs.format_spec), layout, final,
        )
    interaction = _editor_interaction(observation, capture_id, current["sha256"], files["pdf"]["sha256"],
                                      toc_evidence, header_evidence)
    for record in (*files.values(), *review_dependencies.values()):
        _bound_file(record)
    return {
        "status": "passed", "editor": renderer, "platform": observation["platform"],
        "source": observation["source"], "observer": observation["observer"],
        "observed_at": observation["observed_at"], "files": files, "pdf_origin": origin,
        "capture_id": capture_id,
        "page_count": review["page_count"], "visual_run_id": review["run_id"],
        "review_method": review["review_method"], "font_inventory": inventory,
        "font_checks": observation["fonts"], "layout": layout, "mechanical_toc_folio": toc_evidence, "mechanical_styleref": header_evidence,
        "editor_interaction": interaction,
        "accepted_differences": differences,
    }, review_dependencies


def verify_release(final: Path, inputs: ReleaseInputs) -> dict:
    """Re-read both trusted receipts and both sets of evidence for this final DOCX."""
    blockers = []
    editors = {}
    evidence_files = {}
    if inputs.word_receipt and inputs.wps_receipt and inputs.format_spec and inputs.source_clauses:
        try:
            evidence_files = {
                record["path"]: record for record in map(file_record, (inputs.format_spec, inputs.source_clauses))
            }
        except ERRORS:
            blockers.append("native_review_sources_unavailable")
    for editor, receipt in (("word", inputs.word_receipt), ("wps", inputs.wps_receipt)):
        if receipt is None:
            blockers.append(f"{editor}_native_receipt_missing")
            editors[editor] = {"status": "missing"}
            continue
        try:
            record = file_record(receipt)
            signed_bytes = receipt.read_bytes()
            if hashlib.sha256(signed_bytes).hexdigest() != record["sha256"]:
                raise ValueError("native receipt changed while reading")
            observer = _verified_observer(editor, receipt, signed_bytes)
            payload = strict_json_loads(signed_bytes.decode("utf-8"))
            checked, dependencies = _verify_capture(editor, payload, final, inputs)
            if any(path in evidence_files and evidence_files[path] != seen for path, seen in dependencies.items()):
                raise ValueError("native review used different bytes for shared source evidence")
            evidence_files.update(dependencies)
            _bound_file(record)
            editors[editor] = checked
            editors[editor]["receipt"] = record
            editors[editor]["verification_source"] = observer
        except ERRORS as exc:
            blockers.append(f"{editor}_native_evidence_invalid")
            editors[editor] = {"status": "blocked", "reason": str(exc)}
    if not blockers:
        word, wps = editors["word"], editors["wps"]
        if word["verification_source"]["key_id"] == wps["verification_source"]["key_id"]:
            blockers.append("editor_attestation_keys_not_independent")
        if word["visual_run_id"] == wps["visual_run_id"]:
            blockers.append("editor_visual_run_reused")
        if word["capture_id"] == wps["capture_id"]:
            blockers.append("editor_native_capture_reused")
        native_snapshots = ("native_open_snapshot", "native_export_snapshot")
        if ({word["files"][name]["sha256"] for name in native_snapshots}
                & {wps["files"][name]["sha256"] for name in native_snapshots}):
            blockers.append("editor_native_snapshot_reused")
        for label in ("pdf", "render_report", "visual_review", "receipt"):
            left = word["receipt"] if label == "receipt" else word["files"][label]
            right = wps["receipt"] if label == "receipt" else wps["files"][label]
            if left["sha256"] == right["sha256"] or paths_alias([Path(left["path"]), Path(right["path"])]):
                blockers.append(f"editor_{label}_reused")
        try:
            if file_record(final) != word["files"]["docx"] or word["files"]["docx"] != wps["files"]["docx"]:
                blockers.append("final_docx_changed_during_native_verification")
            for receipt in (word, wps):
                _bound_file(receipt["receipt"])
                _bound_file(receipt["verification_source"]["signature"])
                _bound_file(receipt["verification_source"]["trust_pin"])
                for record in receipt["files"].values():
                    _bound_file(record)
            for record in evidence_files.values():
                _bound_file(record)
        except ERRORS:
            blockers.append("native_evidence_changed_during_verification")
    return {
        "protocol": PROTOCOL, "status": "hold" if blockers else "passed",
        "final_docx_sha256": editors["word"]["files"]["docx"]["sha256"] if not blockers else None,
        "editors": editors, "blockers": blockers,
    }


def _review_route(args) -> dict:
    """Read the source in place. A navigation plan and blank worksheet are never receipts."""
    from docx import Document
    from uno_toc_evidence import _level

    source = file_record(args.docx)
    doc = Document(args.docx)
    headings = [{"paragraph": number, "level": level + 1, "text": paragraph.text}
                for number, paragraph in enumerate(doc.paragraphs, 1)
                if (level := _level(paragraph)) is not None and 0 <= level < 9]
    result = {
        "protocol": "web_review_and_native_worksheet_v1", "docx": source,
        "web_review": {"mode": "original_navigation", "word": ["导航", "标题"], "wps": ["视图", "大纲"],
                       "source_heading_candidates": headings, "title_only_toc": "isolated_review_copy_only"},
        "formal_status": "hold", "web_verified": False, "native_verified": False, "submission_ready": False,
    }
    pair = (args.pdf, args.capture_request, args.render_report, args.format_spec)
    if not any(pair):
        _bound_file(source)
        return result
    if not all(pair):
        raise ValueError("paired worksheet requires --pdf, --capture-request, --render-report and --format-spec")
    pdf, request, report, spec = map(file_record, pair)
    capture, render = _object(args.capture_request), _object(args.render_report)
    editor = capture["editor"]
    if (capture["protocol"] != CAPTURE_REQUEST or not _text(capture["capture_id"])
            or capture["docx"] != source or render["source_docx"] != source
            or render["renderer"]["name"] != EDITOR_NAMES[editor]
            or any(render["rendered_pdf"].get(k) != pdf[k] for k in ("path", "sha256"))):
        raise ValueError("worksheet source, editor or paired PDF differs from capture and render report")
    from native_toc_folio_gate import audit_toc_folios
    from visual_review_protocol import build_page_map, renderer_scope

    if renderer_scope(render, pdf["sha256"])["scope"] != f"{editor}_delivery":
        raise ValueError("unsupported renderer for desktop worksheet")
    toc = audit_toc_folios(args.docx, args.pdf)
    headers = _audit_source_headers(args.docx, args.pdf, _object(args.format_spec))
    if any(r.get("docx_sha256") != source["sha256"] or r.get("pdf_sha256") != pdf["sha256"]
           for r in (toc, headers)):
        raise ValueError("worksheet artifacts changed while reading")
    blocked = (toc["status"] == "hold" or headers["status"] == "hold"
               or ("toc" in _docx_layout(args.docx) and toc["status"] != "verified"))
    facts = [{k: page[k] for k in ("physical_pdf_page", "pdf_page_label",
                                  "visible_folio_text_candidates", "visible_folio_status")}
             for page in build_page_map(args.pdf)]
    result.update(editor=editor, pdf=pdf, capture_request=request, render_report=report, format_spec=spec,
                  page_facts=facts, mechanical_toc_folio=toc, mechanical_styleref=headers,
                  worksheet_status="hold" if blocked else "awaiting_observations")
    if not blocked:
        result["editor_interaction_template"] = _interaction_template(capture["capture_id"], toc, headers)
    for record in (source, pdf, request, report, spec):
        _bound_file(record)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    route = subparsers.add_parser("review-route", help="original web navigation and optional blank desktop worksheet")
    for name in ("pdf", "capture-request", "render-report", "format-spec"):
        route.add_argument(f"--{name}", type=Path)
    capture = subparsers.add_parser("prepare-capture", help="record the pinned DOCX before native inspection")
    wps = subparsers.add_parser("describe-wps-export", help="bind a WPS PDF for page review")
    issue = subparsers.add_parser("draft-observation", help="assemble the unsigned bytes for an independent witness")
    for command in (route, capture, wps, issue):
        command.add_argument("docx", type=Path)
        command.add_argument("--out", type=Path, required=True)
    for command in (wps, issue):
        command.add_argument("pdf", type=Path)
    for command in (capture, issue):
        command.add_argument("--editor", choices=list(EDITOR_NAMES), required=True)
    wps.add_argument("--version", required=True)
    wps.add_argument("--system", choices=["Darwin", "Windows"], required=True)
    for name in ("render-report", "visual-review", "format-spec", "source-clauses", "observation",
                 "capture-request", "native-open-snapshot", "native-export-snapshot"):
        issue.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    inputs = [value for name, value in vars(args).items() if name != "out" and isinstance(value, Path)]
    if paths_alias(inputs + [args.out]) or args.out.exists():
        parser.error("evidence output must be a new path distinct from all inputs")
    try:
        if args.action == "review-route":
            result = _review_route(args)
        elif args.action == "prepare-capture":
            result = {
                "protocol": CAPTURE_REQUEST, "editor": args.editor, "capture_id": str(uuid.uuid4()),
                "created_at": datetime.now(timezone.utc).isoformat(), "docx": file_record(args.docx),
            }
        elif args.action == "describe-wps-export":
            import fitz
            from visual_review_protocol import WPS_RENDER_TYPE

            if not _version(args.version):
                raise ValueError("WPS app version is required")
            with fitz.open(args.pdf) as pdf:
                _pdf_origin(pdf, "wps", args.system)
            result = {
                "evidence_type": WPS_RENDER_TYPE, "renderer": {"name": "WPS Office", "version": args.version},
                "operating_system": args.system, "source_docx": file_record(args.docx),
                "rendered_pdf": file_record(args.pdf),
            }
        else:
            files = {
                name: file_record(path) for name, path in (
                    ("docx", args.docx), ("pdf", args.pdf), ("render_report", args.render_report),
                    ("visual_review", args.visual_review),
                    ("capture_request", args.capture_request), ("native_open_snapshot", args.native_open_snapshot),
                    ("native_export_snapshot", args.native_export_snapshot),
                )
            }
            observation = _object(args.observation)
            payload = {"protocol": PROTOCOL, "editor": args.editor, "observation": observation, "files": files}
            _verify_capture(args.editor, payload, args.docx, ReleaseInputs(
                None, None, args.render_report, args.visual_review, args.format_spec, args.source_clauses,
            ))
            result = payload
        atomic_write_text(args.out, strict_json_dumps(result, indent=2) + "\n")
        if args.action == "review-route" and result.get("worksheet_status") == "hold":
            return 2
    except ERRORS as exc:
        parser.exit(2, f"native evidence HOLD: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
