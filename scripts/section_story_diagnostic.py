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
