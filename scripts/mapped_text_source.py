"""Verify a mapped title against its own Custom XML part, without writing it.

Support inline plain text and an explicit, unambiguous absolute element path.
Never execute document-supplied XPath or search for a matching string in
another store. The diagnostic returns digests only for mapped values.
"""
from __future__ import annotations

from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from lxml import etree


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"
DS = "{http://schemas.openxmlformats.org/officeDocument/2006/customXml}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
CUSTOM = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml"
PROPS_TYPE = "application/vnd.openxmlformats-officedocument.customXmlProperties+xml"
BINDINGS = frozenset({W + "dataBinding", W15 + "dataBinding"})
STORE = "mapped_text_store_unresolved"
PATH = "mapped_text_path_unresolved"
SHAPE = "mapped_text_shape_unresolved"
ID = re.compile(r"\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")
NAME = r"[A-Za-z_][A-Za-z0-9_.-]*"
STEP = re.compile(rf"(?:({NAME}):)?({NAME})(?:\[([1-9][0-9]{{0,8}})\])?")
PREFIX = re.compile(r"xmlns:(" + NAME + r")\s*=\s*(['\"])([^{}'\"\s<>]+)\2")


class MappingIssue(ValueError):
    """A fixed reason code without Custom XML contents."""


def require(ok, issue):
    if not ok:
        raise MappingIssue(issue)


def binding_nodes(node):
    """Include block owners whose properties precede the measured paragraph."""
    for parent in node.iterancestors(W + "sdt"):
        for props in parent.findall(W + "sdtPr"):
            yield from props.iter(*BINDINGS)
    yield from node.iter(*BINDINGS)


def has_binding(node):
    return next(binding_nodes(node), None) is not None


def _xml(blob):
    parser = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True)
    root = etree.fromstring(blob, parser)
    require(not root.getroottree().docinfo.doctype, STORE)
    return root


def _store_id(value):
    require(value and ID.fullmatch(value), STORE)
    return value.upper()


def _selected(root, link):
    declaration = link.get(W + "prefixMappings", "").strip()
    prefix = uri = None
    if declaration:
        decl = PREFIX.fullmatch(declaration)
        require(decl and decl[1].lower() not in {"xml", "xmlns"}, PATH)
        prefix, uri = decl[1], decl[3]
    path = link.get(W + "xpath", "")
    require(path.startswith("/") and len(path) <= 2048, PATH)
    steps = path[1:].split("/")
    require(1 <= len(steps) <= 32, PATH)
    current = None
    for token in steps:
        m = STEP.fullmatch(token)
        require(m and m[1] == prefix, PATH)
        tag = ("{" + uri + "}" if uri else "") + m[2]
        if current is None:
            require(root.tag == tag and m[3] in (None, "1"), PATH)
            current = root
        else:
            # Position is among siblings with this expanded name.
            options = current.findall(tag)
            if m[3] is None:
                require(len(options) == 1, PATH)
                current = options[0]
            else:
                index = int(m[3]) - 1
                require(index < len(options), PATH)
                current = options[index]
    require(len(current) == 0 and current.text is not None, SHAPE)
    return current.text


def _plain_display(link):
    props = link.getparent()
    require(link.tag == W + "dataBinding" and props is not None and props.tag == W + "sdtPr", SHAPE)
    allowed_link = {W + k for k in ("xpath", "prefixMappings", "storeItemID")}
    require(set(link.attrib) <= allowed_link and len(link) == 0 and not (link.text or "").strip(), SHAPE)
    ctrl = props.getparent()
    require(ctrl is not None and ctrl.tag == W + "sdt" and len(ctrl.findall(W + "sdtPr")) == 1, SHAPE)
    allowed = {W + k for k in ("alias", "tag", "id", "text", "dataBinding", "placeholder")}
    require(all(n.tag in allowed for n in props) and len(props.findall(W + "text")) == 1
            and len(list(props.iter(*BINDINGS))) == 1, SHAPE)
    contents = ctrl.findall(W + "sdtContent")
    require(len(contents) == 1 and all(n.tag in (W + "sdtPr", W + "sdtContent", W + "sdtEndPr")
                                      for n in ctrl), SHAPE)
    runs = contents[0]
    require(len(runs) and all(r.tag == W + "r" for r in runs), SHAPE)
    texts = []
    for run in runs:
        require(all(n.tag in (W + "rPr", W + "t") for n in run), SHAPE)
        for t in run.findall(W + "t"):
            require(len(t) == 0, SHAPE)
            texts.append(t.text or "")
    require(texts and texts == [t.text or "" for t in ctrl.iter(W + "t")], SHAPE)
    return "".join(texts)


def _relationships(package, name):
    root = _xml(package.read(name))
    require(root.tag == REL + "Relationships", STORE)
    ids = set()
    for rel in root:
        key = rel.get("Id")
        require(rel.tag == REL + "Relationship" and key and key not in ids, STORE)
        ids.add(key)
    return root


def _target(rel, relative):
    require(rel.get("TargetMode", "Internal") == "Internal", STORE)
    value = rel.get("Target", "")
    # Accept only direct items under the standard customXml directory.
    for prefix in ("/customXml/", relative):
        if value.startswith(prefix):
            name = value[len(prefix):]
            require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.xml", name), STORE)
            return name
    raise MappingIssue(STORE)


def _part_types(package):
    root = _xml(package.read("[Content_Types].xml"))
    require(root.tag == CT + "Types", STORE)
    types = {}
    for node in root:
        if node.tag == CT + "Override":
            key = node.get("PartName", "").casefold()
        elif node.tag == CT + "Default":
            key = node.get("Extension", "").casefold()
            require("/" not in key, STORE)
        else:
            raise MappingIssue(STORE)
        require(key and key not in types and node.get("ContentType"), STORE)
        types[key] = node.get("ContentType")
    return types


def _index(package):
    # Resolve IDs before any object model can collapse duplicate keys.
    names = package.namelist()
    require(len(names) == len({n.casefold() for n in names}), STORE)
    types = _part_types(package)
    items = {}
    for rel in _relationships(package, "word/_rels/document.xml.rels"):
        if rel.get("Type") != CUSTOM:
            continue
        name = _target(rel, "../customXml/")
        part = "customXml/" + name
        require(types.get("/" + part.casefold(), types.get("xml")) == "application/xml", STORE)
        rels = _relationships(package, "customXml/_rels/" + name + ".rels")
        props = [r for r in rels if r.get("Type") == CUSTOM + "Props"]
        require(len(props) == 1, STORE)
        prop = "customXml/" + _target(props[0], "")
        require(types.get("/" + prop.casefold(), types.get("xml")) == PROPS_TYPE, STORE)
        meta = _xml(package.read(prop))
        require(meta.tag == DS + "datastoreItem", STORE)
        key = _store_id(meta.get(DS + "itemID"))
        require(key not in items and part in names, STORE)
        items[key] = part
    return items


class MappedTextSource:
    """Resolve only controls supplying observed text. Require the original package."""

    def __init__(self, package):
        self.package = package
        self._items = None
        self._parsed = {}

    def _resolve(self, link, package):
        display = _plain_display(link)
        key = _store_id(link.get(W + "storeItemID"))
        if self._items is None:
            self._items = _index(package)
        require(key in self._items, STORE)
        if key not in self._parsed:
            data = package.read(self._items[key])
            self._parsed[key] = (_xml(data), sha256(data).hexdigest())
        root, digest = self._parsed[key]
        stored = _selected(root, link)
        require(display == stored, "mapped_text_value_mismatch")
        return {
            "item_sha256": digest,
            "binding_sha256": sha256(etree.tostring(link, with_tail=False)).hexdigest(),
            "value_sha256": sha256(stored.encode("utf-8")).hexdigest(),
        }

    def verify(self, node):
        links = list(binding_nodes(node))
        if not links:
            return []
        try:
            require(isinstance(self.package, (bytes, ZipFile)), STORE)
            opened = (ZipFile(BytesIO(self.package)) if isinstance(self.package, bytes)
                      else nullcontext(self.package))
            with opened as package:
                return [self._resolve(link, package) for link in links]
        except MappingIssue:
            raise
        except (etree.Error, ValueError, TypeError, LookupError, AttributeError, OSError, BadZipFile):
            # XML parser errors can include literal document contents.
            raise MappingIssue(STORE) from None
