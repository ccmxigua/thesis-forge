"""Quote only unquoted local HYPERLINK operands in an intact automatic TOC.

This explicit, preflight-only candidate keeps field results and bookmark identities
unchanged. It cannot repair pagination, prove a click, or confer native acceptance.
"""
from __future__ import annotations

import argparse
from copy import copy
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree as ET

from folio_link_control import bookmark_targets
from mapped_text_source import has_binding
from native_toc_cache_diagnostic import digest, saved_rows
from native_toc_folio_gate import W, Unresolved, need, source_rows
from post_native_toc_candidate import DOC, canonical, field_frames, inspect_nested_row
from saved_docx_guard import check_style_defaults, check_visibility, inspect_structure
from word_web_header_candidate import Hold, parse

# Keep this writer narrower than the read-only grammar. No URLs, dynamic targets,
# inline switches, character entities in names, or instructions split over runs.
LOCAL = re.compile(r'([ \t]*HYPERLINK[ \t]+\\l[ \t]+)("?)([A-Za-z_][A-Za-z0-9_]{0,39})\2([ \t]*)',
                   re.ASCII | re.IGNORECASE)


def _row_container(paragraph, body):
    """Only a plain body paragraph or one unlocked, unmapped block may own this row."""
    container = paragraph.getparent()
    if container is body:
        return
    owner = container.getparent()
    need(container.tag == W + "sdtContent" and owner is not None and owner.tag == W + "sdt"
         and owner.getparent() is body and owner.findall(W + "sdtContent") == [container]
         and len(owner.findall(W + "sdtPr")) <= 1 and not has_binding(paragraph)
         and not any(True for _ in owner.iter(W + "lock")), "toc_local_link_control_unsupported")


def _plan(raw, archive):
    inspect_structure(archive, for_write=True)
    xml = archive.read(DOC)
    doc = Document(BytesIO(raw))
    need(canonical(doc._element) == canonical(parse(xml)), "document_parse_structure_changed")
    toc, _ = field_frames(doc)
    rows, _, _ = saved_rows(doc)
    strict, _ = source_rows(doc, package=raw)
    resolve, _ = bookmark_targets(doc)
    body = doc._element.body
    targets = {n.get(W + "name"): n.getparent() for n in body.iter(W + "bookmarkStart")}
    styles = {s.style_id: s for s in doc.styles}
    need(len(styles) == len(doc.styles), "ambiguous_style_ids")
    check_style_defaults(doc.styles.element, styles)
    need(rows and len(rows) == len(toc["children"]) == len(strict), "toc_link_count_unresolved")
    need(len({r["title"] for r in rows}) == len(rows), "toc_link_title_ambiguous")
    changes = []
    for index, (link, row, bound) in enumerate(zip(toc["children"], rows, strict), 1):
        name = row["anchor"]
        need(name == bound["anchor"] and row["cached_folio"] == bound["cached_folio"]
             and row["title"] == row["target"] and resolve(name, row["title"]) == row["target_section"],
             "toc_link_target_unresolved")
        paragraph = inspect_nested_row(link["children"][0], toc, name)[0]
        _row_container(paragraph, body)
        check_visibility(paragraph, styles)
        check_visibility(targets[name], styles)
        nodes = link["instruction_nodes"]
        need(len(nodes) == 1 and not len(nodes[0]), "toc_local_link_split_instruction")
        node = nodes[0]
        old = node.text or ""
        match = LOCAL.fullmatch(old)
        need(match and match[3] == name, "toc_local_link_operand_unsupported")
        if match[2]:
            continue
        # Both the parsed node and a unique literal byte range must agree. A
        # duplicate unrelated code, object or comment must not be substituted.
        before = b">" + old.encode("ascii") + b"</w:instrText>"
        need(xml.count(before) == 1, "toc_local_link_bytes_ambiguous")
        replacement = match[1] + '"' + name + '"' + match[4]
        start = xml.index(before) + 1
        changes.append((start, start + len(old), replacement.encode("ascii"), index))
        node.text = replacement
    edited = bytearray(xml)
    for start, end, payload, _ in reversed(changes):
        edited[start:end] = payload
    need(canonical(parse(bytes(edited))) == canonical(doc._element), "toc_local_link_diff_unresolved")
    return bytes(edited), [change[3] for change in changes], len(rows)


def _generate(raw):
    with ZipFile(BytesIO(raw)) as original:
        changed, indices, count = _plan(raw, original)
        if not indices:
            return None, indices, count
        buf = BytesIO()
        with ZipFile(buf, "w") as out:
            out.comment = original.comment
            for info in original.infolist():
                out.writestr(copy(info), changed if info.filename == DOC else original.read(info))
        data = buf.getvalue()
        with ZipFile(BytesIO(data)) as check:
            need(check.namelist() == original.namelist()
                 and all(check.read(n) == (changed if n == DOC else original.read(n)) for n in check.namelist()),
                 "toc_local_link_package_changed")
            again, pending, verified_count = _plan(data, check)
            need(again == changed and not pending and count == verified_count, "toc_local_link_recheck_failed")
    return data, indices, count


def prepare_candidate(source, destination, *, expected_sha256):
    """Publish only via a new, no-clobber file after a second full structure check."""
    result = dict(protocol="toc_local_link_candidate_v1", status="hold", findings=[],
                  native_verified=False, submission_ready=False, interactive_click_verified=False,
                  printed_folios_verified=False, whole_refresh_verified=False, cached_folios_changed=False,
                  requires_new_native_rendering_and_review=True, next_whole_toc_refresh_may_overwrite=True)
    try:
        src, dst = Path(source), Path(destination)
        need(src.is_file() and not src.is_symlink() and src.suffix.lower() == ".docx", "source_unresolved")
        need(dst.suffix.lower() == ".docx" and dst.parent.is_dir() and not dst.exists()
             and not dst.is_symlink() and dst.resolve() != src.resolve(), "destination_must_be_new")
        raw = src.read_bytes()
        need(digest(raw) == expected_sha256, "source_sha256_mismatch")
        data, indices, count = _generate(raw)
        result.update(source_sha256=expected_sha256, row_count=count)
        if data is None:
            need(src.read_bytes() == raw, "source_changed_during_generation")
            result.update(status="unchanged", changed_rows=[], changed_parts=[])
            return result
        with NamedTemporaryFile(dir=dst.parent, suffix=".docx") as temporary:
            temporary.write(data)
            temporary.flush()
            need(Path(temporary.name).read_bytes() == data, "candidate_write_unresolved")
            need(not src.is_symlink() and src.read_bytes() == raw, "source_changed_during_generation")
            os.link(temporary.name, dst)
        result.update(status="candidate_requires_native_review", changed_rows=indices, changed_parts=[DOC],
                      candidate_sha256=digest(data), candidate_bytes=len(data))
    except (Unresolved, Hold) as exc:
        code = str(exc)
        result["findings"] = [code if re.fullmatch(r"[a-z][a-z0-9_]{0,90}", code)
                              else "toc_local_link_unresolved"]
    except (OSError, TypeError, ValueError, RuntimeError, KeyError, IndexError, AttributeError,
            BadZipFile, PackageNotFoundError, ET.XMLSyntaxError):
        result["findings"] = ["toc_local_link_unresolved"]
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("--source-sha256", required=True)
    args = p.parse_args()
    result = prepare_candidate(args.source, args.candidate, expected_sha256=args.source_sha256)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["status"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
