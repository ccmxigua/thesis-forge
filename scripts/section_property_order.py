"""Order direct, transitional WordprocessingML section properties.

ECMA-376, Part 4 (5th edition), wml.xsd, CT_SectPr. This handles the
specified child sequence only. It does not replace schema validation or
decide which properties, section boundaries or page numbers to author.
"""
from __future__ import annotations

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
ALTERNATE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
REFERENCES = {W + "headerReference", W + "footerReference"}
PROPERTIES = (
    "footnotePr", "endnotePr", "type", "pgSz", "pgMar", "paperSrc", "pgBorders",
    "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote", "titlePg",
    "textDirection", "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange",
)
# The six references form one repeated choice. Never sort them by name or rId.
RANK = {**dict.fromkeys(REFERENCES, 0), **{W + key: i for i, key in enumerate(PROPERTIES, 1)}}


def inspect_section_order(section):
    """Return a proposed child list and a read-only finding. None means no safe permutation."""
    children = list(section)
    if any(el.tag == ALTERNATE and any(n.tag in RANK for n in el.iter()) for el in children):
        return None, {"code": "section_property_order_unresolved", "property": "AlternateContent"}
    indices = [i for i, child in enumerate(children) if child.tag in RANK]
    ordered = sorted(indices, key=lambda i: RANK[children[i].tag])
    seen = set()
    references = 0
    for index in indices:
        child = children[index]
        key = child.tag[len(W):]
        if child.tag in REFERENCES:
            references += 1
            variant = child.get(W + "type")
            if (key, variant) in seen:
                return None, {"code": "section_reference_duplicate", "property": key, "variant": variant}
            seen.add((key, variant))
        elif key in seen:
            return None, {"code": "section_property_duplicate", "property": key}
        else:
            seen.add(key)
    if references > 6:
        return None, {"code": "section_reference_count", "count": references}
    if indices == ordered:
        return children, None
    detail = {"actual": [children[i].tag[len(W):] for i in indices],
              "expected": [children[i].tag[len(W):] for i in ordered]}
    # Fix neither branch of AlternateContent by guessing. Keep unknown elements
    # fixed and refuse moves across them, including a same-name foreign tag.
    barriers = {i for i, c in enumerate(children) if isinstance(c.tag, str) and c.tag not in RANK}
    proposed = children.copy()
    for dst, src in zip(indices, ordered):
        if any(min(src, dst) < i < max(src, dst) for i in barriers):
            return None, {"code": "section_property_order_unresolved", **detail}
        proposed[dst] = children[src]
    return proposed, {"code": "section_property_order", **detail}


def checked_section_order(section):
    ordered, issue = inspect_section_order(section)
    if ordered is None:
        raise ValueError(issue["code"])
    return ordered


def normalize_sections(sections):
    """Check every section before changing one. Move the same nodes, never rebuild a section."""
    updates = []
    for section in sections:
        ordered = checked_section_order(section)
        if list(section) != ordered:
            updates.append((section, ordered))
    for section, ordered in updates:
        section[:] = ordered
    return len(updates)


def insert_section_property(section, node):
    """Insert a new property before its first later sibling in the schema sequence."""
    rank = RANK[node.tag]
    for i, child in enumerate(section):
        if child.tag in RANK and RANK[child.tag] > rank:
            section.insert(i, node)
            return
    section.append(node)
