"""Shared boundaries for saved TOCs and editable header candidates."""
from __future__ import annotations

from types import SimpleNamespace
import re

from native_toc_folio_gate import footer_identity
from toc_refresh import collect_field_ranges, flatten_fields
from word_web_header_candidate import N, Q, field_flag, need, parse, style_chain, val

REVISION_NAMES = ("ins", "del", "moveFrom", "moveTo", "moveFromRangeStart", "moveToRangeStart",
                  "delText", "sectPrChange", "pPrChange", "rPrChange", "tblPrChange", "trPrChange",
                  "tcPrChange", "tblGridChange", "numberingChange", "trackRevisions",
                  "cellIns", "cellDel", "cellMerge", "tblPrExChange", "delInstrText",
                  "moveFromRangeEnd", "moveToRangeEnd",
                  *(f"customXml{kind}Range{end}" for kind in ("Ins", "Del", "MoveFrom", "MoveTo")
                    for end in ("Start", "End")))
RESTRICTED_NAMES = ("documentProtection", "writeProtection", "permStart", "permEnd")
BOUNDARY_TAGS = {Q(name): name for name in (*REVISION_NAMES, *RESTRICTED_NAMES)}
for _marker in ("conflictIns", "conflictDel", "customXmlConflictInsRangeStart",
                "customXmlConflictInsRangeEnd", "customXmlConflictDelRangeStart", "customXmlConflictDelRangeEnd"):
    BOUNDARY_TAGS["{http://schemas.microsoft.com/office/word/2010/wordml}" + _marker] = _marker


def inspect_structure(z, *, for_write=False, proposed=()):
    """Check ambiguous XML before python-docx resolves duplicate keys implicitly."""
    names = z.namelist()
    need(len(names) == len(set(names)) and sum(i.file_size for i in z.infolist()) <= 512*1024*1024
         and z.testzip() is None, "source_package_unresolved")
    need(not any(n.lower().startswith("_xmlsignatures/") or n.lower().endswith("vbaproject.bin")
                 for n in names), "signed_or_macro_package_unsupported")
    body = parse(z.read("word/document.xml"))
    need(body.tag == Q("document") and len(body.findall(Q("body"))) == 1, "body_missing")
    settings = parse(z.read("word/settings.xml"))
    need(settings.tag == Q("settings") and len(settings.findall(Q("updateFields"))) <= 1,
         "ambiguous_document_settings")
    val(settings.find(Q("updateFields")))
    occupied, existing, restrictions = set(), set(), set()
    for name in names:
        if name.endswith(".rels"):
            refs = parse(z.read(name))
            keys = [r.get("Id") for r in refs]
            need(all(keys) and len(keys) == len(set(keys)), "duplicate_relationship_id")
        if not (name.startswith("word/") and name.endswith(".xml")):
            continue
        story = parse(z.read(name))
        restrictions.update(BOUNDARY_TAGS[item.tag] for item in story.iter(*BOUNDARY_TAGS))
        for level in story.iter(Q("outlineLvl")):
            need(re.fullmatch("[0-9]", level.get(Q("val"), "")), "invalid_outline_level")
        open_ids = set()
        for mark in story.iter(Q("bookmarkStart"), Q("bookmarkEnd")):
            token = mark.get(Q("id"), "")
            need(re.fullmatch(r"(?:0|[1-9][0-9]{0,9})", token) and int(token) < 2**31,
                 "existing_bookmark_id_unresolved")
            index = int(token)
            if mark.tag == Q("bookmarkStart"):
                label = mark.get(Q("name"), "").casefold()
                need(label and label not in existing and index not in occupied, "duplicate_existing_bookmark")
                existing.add(label)
                occupied.add(index)
                open_ids.add(index)
            else:
                need(index in open_ids, "unpaired_existing_bookmark")
                open_ids.remove(index)
        need(not open_ids, "unpaired_existing_bookmark")
        if proposed:
            targets = story.xpath(".//w:hyperlink/@w:anchor|.//w:fldSimple/@w:instr", namespaces=N)
            if any(True for _ in story.iter(Q("instrText"), Q("fldChar"))):
                roots, errors = collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=story)))
                need(not errors, "unresolved_preexisting_fields")
                # One instruction may span runs. Independent adjacent fields must stay separate.
                targets.extend("".join(field["instruction"]) for field in flatten_fields(roots))
            for value in targets:
                need(not proposed.intersection(re.findall(r"[a-z][a-z0-9_]*", value.casefold())),
                     "preexisting_unresolved_reference")
    if for_write:
        need("documentProtection" not in restrictions, "document_protection_unresolved")
        need(not restrictions, "protection_or_revision_scope_unresolved")
    if proposed:
        need(not proposed.intersection(existing), "bookmark_name_in_use")
    return occupied, sorted(restrictions)


def check_cache_write_scope(archive):
    """For post-TOC and section STYLEREF only. REF keeps its stricter write guard."""
    _, markers = inspect_structure(archive)
    # Word may explicitly record disabled tracking on save. Only these paths
    # previously accepted that exact state. Never enable, strip or modify a setting.
    need(not markers or markers == ["trackRevisions"], "cache_protected_or_revised")
    if markers:
        flags = []
        for name in archive.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                part = parse(archive.read(name))
                flags.extend((name, flag.getparent() is part, flag)
                             for flag in part.iter(Q("trackRevisions")))
        need(len(flags) == 1, "cache_revision_tracking_ambiguous")
        name, direct, flag = flags[0]
        need(name == "word/settings.xml" and direct and not len(flag)
             and not (flag.text or "").strip() and set(flag.attrib) == {Q("val")}
             and flag.get(Q("val")) in ("0","off","false"), "cache_revision_tracking_ambiguous")


def check_visibility(root, styles):
    """Decline explicit and inherited hidden text in any participating run."""
    flags = {Q(k) for k in ("vanish", "webHidden", "specVanish")}
    def hidden(node):
        return any(n.tag in flags and val(n) for n in node.iter())
    need(not hidden(root), "hidden_story_text")
    for n in root.iter(Q("rStyle"), Q("pStyle")):
        sid = n.get(Q("val"))
        need(sid and sid in styles and all(not hidden(st.element) for st in style_chain(sid, styles)),
             "hidden_or_unbound_story_style")


def check_style_defaults(root, styles):
    """Implicit character style and document defaults also affect visible text."""
    defaults = root.findall(Q("docDefaults"))
    need(len(defaults) <= 1, "duplicate_document_defaults")
    if defaults:
        check_visibility(defaults[0], styles)
    for kind in ("paragraph", "character"):
        choices = []
        for style in root.findall(Q("style")):
            if style.get(Q("type")) != kind:
                continue
            value = style.get(Q("default"), "0").lower()
            need(value in {"true","on","1","false","off","0"}, "ambiguous_default_style")
            if value in {"true","on","1"}:
                choices.append(style.get(Q("styleId")))
        need(len(choices) <= 1, "default_style_ambiguous")
        for sid in choices:
            need(sid and sid in styles, "unbound_default_style")
            for style in style_chain(sid, styles):
                check_visibility(style.element, styles)


def check_title_runs(runs):
    """Do not infer text by dropping breaks, symbols, or other non-w:t content."""
    need(runs and all(run.tag == Q("r") and [item.tag for item in run] in
                      ([Q("t")], [Q("rPr"), Q("t")]) and len(run[-1]) == 0 for run in runs),
         "heading_run_scope_unsupported")


def check_footer(raw, styles):
    footer = parse(raw)
    need(footer.tag == Q("ftr"), "wrong_footer_story")
    identity = footer_identity(footer)
    need(identity["instruction"] in {"PAGE", "PAGE \\* ARABIC"}, "body_page_field_not_decimal")
    for marker in footer.iter(Q("fldSimple"), Q("fldChar")):
        need(not field_flag(marker, "fldLock") and not field_flag(marker, "dirty"),
             "page_field_locked_or_dirty")
    check_visibility(footer, styles)
