"""Edit only the selected Word header cache text in the original XML byte stream."""
from xml.parsers import expat
from xml.sax.saxutils import escape
import re

from word_web_header_candidate import Q, W, need, parse, same

SPACE = "{http://www.w3.org/XML/1998/namespace}space"
# The document already passed XML parsing. Attribute values may contain >.
START = re.compile(r"""<([^\s/>]+)(?:[^<>'"]|"[^"]*"|'[^']*')*>""")
SPACE_DEFAULT = re.compile(r"""(\sxml:space\s*=\s*)(['"])default\2""")


def _element_fragment(source, before, after):
    """Return the original start tag and replacement text. The end tag stays outside."""
    match = START.match(source)
    need(match is not None, "header_cache_start_unresolved")
    tag, payload = match[0], source[match.end():]
    need("<" not in payload, "header_cache_markup_unsupported")
    text = after.text or ""
    if before.attrib != after.attrib:
        need(after.get(SPACE) == "preserve" and (text.startswith(" ") or text.endswith(" ")), "header_cache_space_unresolved")
        need(dict(after.attrib) == {**before.attrib, SPACE: "preserve"}, "header_cache_attribute_change")
        if before.get(SPACE) is None:
            at = match.end(1)
            tag = tag[:at] + ' xml:space="preserve"' + tag[at:]
        else:
            need(before.get(SPACE) == "default", "header_cache_space_unresolved")
            tag, count = SPACE_DEFAULT.subn(r"\1\2preserve\2", tag)
            need(count == 1, "header_cache_space_unresolved")
    value = escape(text, {"\r": "&#13;"})
    if tag.endswith("/>"):
        need(not payload, "header_cache_end_unresolved")
        return tag[:-2] + ">" + value + "</" + match[1] + ">"
    return tag + value


def replace_header_cache(raw, edited, result_nodes):
    """Use namespace-aware byte offsets to avoid matching duplicate labels or comments."""
    original = parse(raw)
    before = list(original.iter(Q("t")))
    after = list(edited.iter(Q("t")))
    selected = set(result_nodes)
    need(selected and len(selected) == len(result_nodes) and selected <= set(after)
         and len(before) == len(after), "header_cache_binding_unresolved")
    targets = {}
    for index, (a, b) in enumerate(zip(before, after)):
        if b not in selected:
            continue
        need(not len(a) and not len(b), "header_cache_markup_unsupported")
        if (a.text or "") != (b.text or "") or a.attrib != b.attrib:
            targets[index] = (a, b)
    if not targets:
        need(same(original, edited), "header_cache_scope_unresolved")
        return raw

    encoding = original.getroottree().docinfo.encoding.lower().replace("-", "")
    if encoding in ("utf16", "utf16le", "utf16be"):
        codec = "utf-16-le" if raw.startswith((b"\xff\xfe", b"<\x00")) else "utf-16-be"
    else:
        need(encoding in ("utf8", "usascii", "ascii"), "header_cache_encoding_unsupported")
        codec = "utf-8" if encoding == "utf8" else "ascii"

    reader = expat.ParserCreate(namespace_separator="}")
    text_tag = W + "}t"
    patches = []
    ordinal, current = 0, None

    def start(tag, attrs):
        nonlocal ordinal, current
        if tag == text_tag:
            need(current is None, "header_cache_text_nested")
            current = ordinal, reader.CurrentByteIndex
            ordinal += 1

    def end(tag):
        nonlocal current
        if tag != text_tag:
            return
        index, lo = current
        hi = reader.CurrentByteIndex
        if index in targets:
            segment = raw[lo:hi].decode(codec)
            replacement = _element_fragment(segment, *targets[index])
            patches.append((lo, hi, replacement.encode(codec, errors="xmlcharrefreplace")))
        current = None

    reader.StartElementHandler = start
    reader.EndElementHandler = end
    try:
        reader.Parse(raw, True)
    except (expat.ExpatError, UnicodeError, LookupError):
        raise ValueError("header_cache_offsets_unresolved") from None
    need(ordinal == len(after) and len(patches) == len(targets), "header_cache_offsets_unresolved")
    offset, pieces = 0, []
    for lo, hi, fragment in patches:
        need(offset <= lo < hi <= len(raw), "header_cache_offsets_unresolved")
        pieces.extend((raw[offset:lo], fragment))
        offset = hi
    pieces.append(raw[offset:])
    result = b"".join(pieces)
    need(same(parse(result), edited), "header_cache_scope_unresolved")
    return result
