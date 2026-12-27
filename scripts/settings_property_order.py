"""Plan direct CT_Settings writes without touching unrelated properties.

ECMA-376 Part 4, fifth edition, transitional wml.xsd. This is a positional
check on three singleton settings, not a schema or native refresh verdict.
Works on both ElementTree and lxml nodes.
"""
from __future__ import annotations

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
SL = "{http://schemas.openxmlformats.org/schemaLibrary/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
# mathPr and schemaLibrary are references in distinct namespaces.
_SEQUENCE = """
writeProtection view zoom removePersonalInformation removeDateAndTime doNotDisplayPageBoundaries
displayBackgroundShape printPostScriptOverText printFractionalCharacterWidth printFormsData
embedTrueTypeFonts embedSystemFonts saveSubsetFonts saveFormsData mirrorMargins alignBordersAndEdges
bordersDoNotSurroundHeader bordersDoNotSurroundFooter gutterAtTop hideSpellingErrors
hideGrammaticalErrors activeWritingStyle proofState formsDesign attachedTemplate linkStyles
stylePaneFormatFilter stylePaneSortMethod documentType mailMerge revisionView trackRevisions
doNotTrackMoves doNotTrackFormatting documentProtection autoFormatOverride styleLockTheme
styleLockQFSet defaultTabStop autoHyphenation consecutiveHyphenLimit hyphenationZone doNotHyphenateCaps
showEnvelope summaryLength clickAndTypeStyle defaultTableStyle evenAndOddHeaders bookFoldRevPrinting
bookFoldPrinting bookFoldPrintingSheets drawingGridHorizontalSpacing drawingGridVerticalSpacing
displayHorizontalDrawingGridEvery displayVerticalDrawingGridEvery doNotUseMarginsForDrawingGridOrigin
drawingGridHorizontalOrigin drawingGridVerticalOrigin doNotShadeFormData noPunctuationKerning
characterSpacingControl printTwoOnOne strictFirstAndLastChars noLineBreaksAfter noLineBreaksBefore
savePreviewPicture doNotValidateAgainstSchema saveInvalidXml ignoreMixedContent alwaysShowPlaceholderText
doNotDemarcateInvalidXml saveXmlDataOnly useXSLTWhenSaving saveThroughXslt showXMLTags
alwaysMergeEmptyNamespace updateFields hdrShapeDefaults footnotePr endnotePr compat docVars rsids
mathPr attachedSchema themeFontLang clrSchemeMapping doNotIncludeSubdocsInStats
doNotAutoCompressPictures forceUpgrade captions readModeInkLockDown smartTagType schemaLibrary
shapeDefaults doNotEmbedSmartTags decimalSymbol listSeparator
""".split()
_NAMESPACE = {"mathPr": M, "schemaLibrary": SL}
RANK = {_NAMESPACE.get(key, W) + key: i for i, key in enumerate(_SEQUENCE)}
MANAGED = (W + "evenAndOddHeaders", W + "updateFields", W + "footnotePr")


class StoryActivationError(ValueError):
    """A first- or even-page variant cannot be resolved from the supplied evidence."""


def existing_settings(doc):
    """Look up the optional settings part without invoking python-docx's create-on-read accessor."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    links = [rel for rel in doc.part.rels.values() if rel.reltype == RT.SETTINGS]
    if not links:
        return None
    if (len(links) != 1 or links[0].is_external
            or str(links[0].target_part.partname) != "/word/settings.xml"
            or not hasattr(links[0].target_part, "element")):
        raise StoryActivationError("settings_relationship_unresolved")
    return links[0].target_part.element


def _read_on_off(item, error):
    """Direct CT_OnOff. A missing item is disabled. An omitted value is enabled."""
    if item is None:
        return False
    value = item.get(W + "val", "true")
    if (len(item) or set(item.attrib) - {W + "val"} or (item.text or "").strip()
            or value not in ("0", "1", "true", "false", "on", "off")):
        raise StoryActivationError(error)
    return value in ("1", "true", "on")


def even_pages_active(settings):
    """Read the document-wide setting without creating the optional settings part."""
    if settings is None:
        return False
    try:
        item = _direct_item(settings, W + "evenAndOddHeaders")
    except ValueError as exc:
        raise StoryActivationError(str(exc)) from exc
    return _read_on_off(item, "settings_switch_unresolved")


def first_page_active(section):
    """Read only the current section. A choice, revision or duplicate needs review."""
    if section.tag != W + "sectPr":
        raise StoryActivationError("section_switch_scope_unresolved")
    tag = W + "titlePg"
    items = section.findall(tag)
    if len(items) > 1 or list(section.iter(tag)) != items:
        raise StoryActivationError("section_switch_ambiguous")
    return _read_on_off(items[0] if items else None, "section_switch_unresolved")


def story_override(page, key):
    """An omitted instruction inherits the source. A present instruction must be Boolean."""
    if key not in page:
        return None
    if type(page[key]) is not bool:
        raise StoryActivationError("story_activation_not_boolean")
    return page[key]


def active_story_variants(doc, section, page):
    """Merge explicit instructions with the two independently validated source switches."""
    first = first_page_active(section._sectPr)
    even = even_pages_active(existing_settings(doc))
    requested_first = story_override(page, "different_first_page")
    requested_even = story_override(page, "different_odd_even")
    return {
        "default": True,
        "first": first if requested_first is None else requested_first,
        "even": even if requested_even is None else requested_even,
    }


def check_settings_protection(root):
    if root is not None and any(n.tag in (W + "writeProtection", W + "documentProtection")
                                for n in root.iter()):
        raise ValueError("settings_protected")


def _direct_item(root, tag):
    if root.tag != W + "settings" or tag not in MANAGED:
        raise ValueError("settings_scope_unresolved")
    items = root.findall(tag)
    if len(items) > 1:
        raise ValueError("settings_property_duplicate")
    if list(root.iter(tag)) != items:
        raise ValueError("settings_property_nested")
    return items[0] if items else None


def _direct(root, tag):
    item = _direct_item(root, tag)
    if tag != W + "footnotePr":
        _read_on_off(item, "settings_switch_unresolved")
    return item


def settings_order_issues(root):
    """Report only direct order conflicts involving a managed flag or footnote declaration."""
    for tag in MANAGED:
        try:
            item = _direct(root, tag)
        except ValueError as error:
            yield {"code": str(error), "property": tag[len(W):]}
            continue
        if item is None:
            continue
        index = list(root).index(item)
        for position, sibling in enumerate(root):
            other = RANK.get(sibling.tag)
            if other is not None and (other - RANK[tag]) * (position - index) < 0:
                yield {"code": "settings_property_order", "property": tag[len(W):],
                       "index": index, "conflict": _SEQUENCE[other], "conflict_index": position}
                break


def plan_settings(root, changes):
    """Return an ordered child list. Each key authorizes one node (or removal).

    Only managed nodes move. Preserve all other objects, sibling order and
    extension boundaries. Plan the entire set before modifying any node.
    """
    previous = {tag: _direct(root, tag) for tag in changes}
    if all(node is None and previous[tag] is None for tag, node in changes.items()):
        return list(root)
    check_settings_protection(root)
    fixed = []
    positions = {}
    for child in root:
        if child.tag in changes:
            positions[child.tag] = len(fixed)
        else:
            if child.tag == MC + "AlternateContent" and any(n.tag in RANK for n in child.iter()):
                raise ValueError("settings_conditional_order_unresolved")
            fixed.append(child)

    # Slots are gaps in the unchanged sibling list, including both ends.
    entries = []
    last = 0
    for tag in sorted(changes, key=RANK.get):
        node = changes[tag]
        if node is None:
            continue
        if node.tag != tag or (previous[tag] is not None and previous[tag] is not node):
            raise ValueError("settings_replacement_unresolved")
        start, end = last, len(fixed)
        old = positions.get(tag)
        for index, sibling in enumerate(fixed):
            rank = RANK.get(sibling.tag)
            if rank is None:
                if old is None or not isinstance(sibling.tag, str):
                    continue
                # An existing setting cannot cross a foreign extension.
                before = index < old
            else:
                before = rank < RANK[tag]
            if before:
                start = max(start, index + 1)
            else:
                end = min(end, index)
        if start > end:
            raise ValueError("settings_property_order_unresolved")
        last = start if old is None else min(end, max(start, old))
        entries.append((last, node))
    for index, node in reversed(entries):
        fixed.insert(index, node)
    return fixed


def apply_settings(root, planned):
    if list(root) != planned:
        root[:] = planned


def order_existing_parity(root):
    """Keep an explicit off spelling intact when a section plan retains its state."""
    if root is not None:
        tag = W + "evenAndOddHeaders"
        apply_settings(root, plan_settings(root, {tag: root.find(tag)}))


def plan_header_parity(root, enabled):
    """Prepare only an explicitly requested python-docx parity setting."""
    from docx.oxml import OxmlElement

    if type(enabled) is not bool:
        raise ValueError("settings_parity_not_boolean")
    tag = W + "evenAndOddHeaders"
    item = root.find(tag) if enabled else None
    if enabled and item is None:
        item = OxmlElement("w:evenAndOddHeaders")
    return plan_settings(root, {tag: item}), item


def apply_header_parity(root, prepared):
    ordered, item = prepared
    apply_settings(root, ordered)
    if item is not None and item.get(W + "val") in {"0", "false", "off"}:
        item.set(W + "val", "true")


def set_header_parity(root, enabled):
    apply_header_parity(root, plan_header_parity(root, enabled))


def normalize_existing_settings(root):
    """Compatibility copy only. Never create settings or change switch values."""
    issues = list(settings_order_issues(root))
    if not issues:
        return False
    for issue in issues:
        if issue["code"] != "settings_property_order":
            raise ValueError(issue["code"])
    present = {tag: root.find(tag) for tag in MANAGED if root.find(tag) is not None}
    changes = plan_settings(root, present)
    apply_settings(root, changes)
    return True
