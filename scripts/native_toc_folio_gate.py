"""Read-only DOCX/PDF TOC folio comparison; never a native/editor receipt.

Supported subset: complete complex TOC fields, unique internal bookmark
targets in body paragraphs, single-line linked PDF rows, exact visible
Arabic/Roman folios. Other representations hold, not infer.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile
import re
import math
from unicodedata import normalize

import fitz
from docx import Document
from docx.text.paragraph import Paragraph
from docx.opc.exceptions import PackageNotFoundError
from lxml import etree

from mapped_text_source import BINDINGS, MappedTextSource, MappingIssue, has_binding
from native_toc_refresh_audit import HYPERLINK, PAGEREF, ancestor
from toc_refresh import W, BLOCKED, collect_field_ranges, flatten_fields, toc_style_definitions, toc_style_kind
from uno_toc_evidence import _inside, _text_matches, _level, render_key


class Unresolved(ValueError):
    pass


def need(condition, code):
    if not condition:
        raise Unresolved(code)


def verify_mapped_text(source, node):
    """Preserve the common hold reason in all callers, including cache repair."""
    try:
        return source.verify(node)
    except MappingIssue as exc:
        raise Unresolved(str(exc)) from None


def compact(text):
    # Never normalize folio case or Roman/Arabic equivalence.
    return render_key(normalize("NFC", text))


def folio(text):
    return bool(re.fullmatch(r"[0-9]+|(?=[IVXLCDM]+$)M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})|(?=[ivxlcdm]+$)m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})", text))


def text_of(node):
    return "".join(item.text or "" for item in node.iter(W+"t"))


def anchor_from(pattern, frame):
    match = pattern.fullmatch("".join(frame["instruction"]).strip())
    need(match is not None, "toc_child_field_unresolved")
    return next(x for x in match.groups() if x is not None)


R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def section_map(doc):
    """Bind body nodes to their actual section-ending sectPr, not page offsets."""
    body=doc._element.body
    by_node={}
    index=0
    expected=list(section._sectPr for section in doc.sections)
    observed=[]
    for child in body:
        if child.tag==W+"sectPr":
            observed.append(child)
            continue
        by_node.update((node,index) for node in child.iter())
        end=child.find(W+"pPr/"+W+"sectPr") if child.tag==W+"p" else None
        if end is not None:
            observed.append(end);index+=1
    need(observed==expected and index+1==len(expected)
         and len(body)>0 and body[-1].tag==W+"sectPr" and len(body.findall(W+"sectPr"))==1
         and list(body.iter(W+"sectPr"))==observed,"toc_section_boundary_unresolved")
    return by_node


def flag(node):
    if node is None:return False
    value=node.get(W+"val","true").casefold()
    need(value in {"true","1","on","false","0","off"},"toc_footer_variant_flag_unresolved")
    return value in {"true","1","on"}


def require_section_size(sect, width, height):
    """Never reinterpret the saved dimensions to reconcile a conflicting orientation."""
    sizes = list(sect.iter(W + "pgSz"))
    code = "print_section_size_unresolved"
    need(len(sizes) == 1 and sizes == sect.findall(W + "pgSz"), code)
    size = sizes[0]
    need(not len(size) and not (size.text or "").strip()
         and all(key == W + etree.QName(key).localname
                 for key in size.attrib if etree.QName(key).localname in {"w", "h", "orient"}), code)
    orientation = size.get(W + "orient")
    # Without an explicit orientation the ordered extents still describe
    # custom stock. Do not inject an orientation or sort the two edges.
    need(orientation is None or (orientation == "portrait" and width <= height)
         or (orientation == "landscape" and width >= height), code)


def section_contracts(doc):
    """Read section geometry/active references without creating footer parts."""
    inherited={}
    result=[]
    prior_format="decimal"
    even=flag(doc.settings.element.find(W+"evenAndOddHeaders"))
    for index,section in enumerate(doc.sections):
        sect=section._sectPr
        typ=sect.find(W+"type")
        start_type=typ.get(W+"val") if typ is not None else "nextPage"
        need(all(len(sect.findall(W+tag))<=1 for tag in ("type","pgNumType","pgMar","pgSz","titlePg")),
             "toc_section_property_ambiguous")
        refs=sect.findall(W+"footerReference")
        local={}
        for ref in refs:
            variant=ref.get(W+"type")
            need(variant in {"default","first","even"} and variant not in local,"toc_footer_reference_ambiguous")
            rel=doc.part.rels[ref.get(R+"id")]
            need(not rel.is_external and rel.reltype.endswith("/footer"),"toc_footer_reference_invalid")
            local[variant]=str(rel.target_part.partname).lstrip("/")
        inherited.update(local)
        pg=sect.find(W+"pgNumType")
        if pg is not None: prior_format=pg.get(W+"fmt","decimal")
        dims=[section.page_width,section.page_height,section.top_margin,section.bottom_margin]
        need(all(val is not None and val.pt>0 for val in dims),"toc_section_geometry_unresolved")
        width,height,top,bottom=(val.pt for val in dims)
        require_section_size(sect, width, height)
        footer=section.footer_distance.pt if section.footer_distance is not None else None
        # Section geometry is used as an exact page contract. Continuous breaks
        # can leave a previous section's footer active on the same page.
        need(index==0 or start_type in {"nextPage","oddPage","evenPage"},"toc_continuous_section_unresolved")
        active=["default"]+(["even"] if even else [])+(["first"] if flag(sect.find(W+"titlePg")) else [])
        result.append({"section_index":index,"page_size_pt":[width,height],
                       "top_margin_pt":top,"bottom_margin_pt":bottom,"footer_distance_pt":footer,
                       "number_format":prior_format,"start_type":start_type,
                       "declared_number_start":pg.get(W+"start") if pg is not None else None,
                       "active_footer_parts":{variant:inherited.get(variant) for variant in active}})
    return result


def require_unlocked(field, opcode):
    """A matching saved result is insufficient when the native field is locked."""
    value=field.get(W+"fldLock","false").casefold()
    need(value in {"true","false","on","off","1","0"}, "toc_lock_flag_unresolved")
    need(value in {"false","off","0"}, "toc_locked_"+opcode.lower())


def footer_identity(root):
    """One PAGE field, no other visible footer content, source part attribution."""
    need(not has_binding(root), "mapped_field_result_unresolved")
    simple=list(root.iter(W+"fldSimple"))
    roots,malformed=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=root)))
    frames=list(flatten_fields(roots))
    need(not malformed and len(simple)+len(frames)==1,"toc_footer_PAGE_field_unresolved")
    if simple:
        field=simple[0];code=field.get(W+"instr","");allowed=set(field.iter())
    else:
        frame=frames[0];field=frame["begin"];code="".join(frame["instruction"])
        nodes=list(root.iter());allowed=set(nodes[nodes.index(field):nodes.index(frame["end"])+1])
    need(not any((n.text or "").strip() for n in root.iter(W+"t") if n not in allowed)
         and not any(n.tag in BLOCKED or n.tag in (W+"drawing",W+"pict",W+"object",W+"sym") for n in root.iter()),
         "toc_footer_other_content_unresolved")
    need(not any(flag(node) for node in root.iter() if node.tag in {W+"vanish",W+"webHidden",W+"specVanish"}),
         "toc_footer_PAGE_hidden_source")
    require_unlocked(field,"PAGE")
    tokens=code.split()
    need(tokens and tokens[0].upper()=="PAGE" and (len(tokens)==1 or
         (len(tokens)==3 and tokens[1]=="\\*" and
          (tokens[2].casefold()=="arabic" or tokens[2] in {"roman","ROMAN"}))),
         "toc_footer_PAGE_instruction_unsupported")
    normalized="PAGE" if len(tokens)==1 else "PAGE \\* "+("ARABIC" if tokens[2].casefold()=="arabic" else tokens[2])
    return {"instruction":normalized,"field_locator":field.getroottree().getpath(field)}


def target_footer_contract(contract, parts):
    need(contract["footer_distance_pt"] is not None and 0<contract["footer_distance_pt"]<contract["bottom_margin_pt"],
         "toc_footer_body_region_overlap")
    identities={}
    for variant,part in contract["active_footer_parts"].items():
        need(part and part in parts,"toc_footer_active_variant_unresolved")
        identities[variant]={"part":part,**footer_identity(parts[part])}
    need(len({identity["instruction"] for identity in identities.values()})==1,
         "toc_footer_variants_not_equivalent")
    instruction=next(iter(identities.values()))["instruction"]
    fmt={"PAGE \\* ARABIC":"decimal","PAGE \\* ROMAN":"upperRoman","PAGE \\* roman":"lowerRoman"}.get(instruction,contract["number_format"])
    need(fmt in {"decimal","upperRoman","lowerRoman"},"toc_footer_number_format_unsupported")
    return {"section_index":contract["section_index"],"number_format":fmt,
            "footer_variants":identities,"variant_selection":"all_possible_active_variants_equivalent_PAGE",
            "body_bottom_margin_pt":contract["bottom_margin_pt"],
            "footer_distance_pt":contract["footer_distance_pt"]}


def scan_toc_stories(package):
    """Do not treat an unsupported other-story TOC as absence."""
    story_tags={W+x for x in ("hdr","ftr","footnotes","endnotes","comments","glossaryDocument","document")}
    for name in package.namelist():
        if not name.startswith("word/") or not name.endswith(".xml") or name=="word/document.xml":
            continue
        root=etree.fromstring(package.read(name),etree.XMLParser(resolve_entities=False,no_network=True))
        if root.tag not in story_tags: continue
        roots,malformed=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=root)))
        frames=list(flatten_fields(roots))
        raw="".join(node.text or "" for node in root.iter(W+"instrText"))
        need(not any(frame["opcode"]=="TOC" for frame in frames)
             and not any(re.match(r"\s*TOC\b",node.get(W+"instr",""),re.I) for node in root.iter(W+"fldSimple"))
             and not (malformed and re.search(r"(?:^|\s)TOC\b",raw,re.I)),
             "toc_other_story_unresolved")


def page_geometry_matches(page,contract):
    width,height=contract["page_size_pt"]
    return page.rotation==0 and abs(page.rect.width-width)<=1 and abs(page.rect.height-height)<=1


def require_print_frames(pdf, raw, *, contracts=None, code="print_pdf_geometry_unresolved"):
    """Check physical sheet coordinates before interpreting rendered text or links."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    from pypdf.generic import ArrayObject, FloatObject, NumberObject

    def box(value):
        need(isinstance(value, ArrayObject) and len(value) == 4, code)
        numbers = [v.get_object() for v in value]
        need(all(isinstance(v, (NumberObject, FloatObject)) for v in numbers), code)
        return tuple(map(float, numbers))

    try:
        # A renderer may supply default Letter stock when MediaBox is
        # missing. Read inherited page attributes from the same bytes.
        reader = PdfReader(BytesIO(raw), strict=True)
        need(not reader.is_encrypted and len(reader.pages) == len(pdf) > 0 and not pdf.is_repaired, code)
        for page, entry in zip(pdf, reader.pages, strict=True):
            media = box(entry["/MediaBox"])
            crop = box(entry["/CropBox"]) if "/CropBox" in entry else media
            unit = entry["/UserUnit"] if "/UserUnit" in entry else 1
            rotate = entry["/Rotate"] if "/Rotate" in entry else 0
            need(media == crop and media[:2] == (0, 0) and media[2] > 0 and media[3] > 0
                 and isinstance(unit, (int, float)) and unit == 1
                 and isinstance(rotate, int) and rotate % 360 == 0, code)
            rect = page.rect
            need(page.rotation == 0 and not rect.is_empty and rect == page.mediabox == page.cropbox
                 and all(abs(a - b) < 0.001 for a, b in zip(rect, media, strict=True)), code)
            # A page without a known source size must not silently drop
            # out of the uniqueness search for a printed heading.
            if contracts is not None:
                need(any(page_geometry_matches(page, c) for c in contracts), code)
        need(not pdf.is_repaired, code)
    except (PyPdfError, OSError, ValueError, TypeError, KeyError, IndexError,
            AttributeError, ArithmeticError, RuntimeError):
        raise Unresolved(code) from None


DIRECTORY_TITLES={"contents","tableofcontents","目录","目錄","listoffigures","listoftables",
                  "listofillustrations","图目录","圖目錄","表目录","表目錄","图表目录","圖表目錄"}


def directory_title(p,definitions):
    style=p.find(W+"pPr/"+W+"pStyle")
    return (compact(text_of(p)).casefold() in DIRECTORY_TITLES or
            (style is not None and toc_style_kind(style.get(W+"val"),definitions)=="heading"))


def toc_boundary_scopes(doc,tocs,seq,sections,definitions,*,mapped=None):
    """Require explicit adjacent source title and structural terminating anchor."""
    body=doc._element.body
    mapped = mapped or MappedTextSource(None)
    paragraphs=list(body.iter(W+"p"))
    intervals=[(seq[toc["begin"]],seq[toc["end"]]) for toc in tocs
               if toc["end"] is not None]
    visible=[]
    for p in paragraphs:
        nodes=[n for n in p.iter(W+"t") if (n.text or "").strip()]
        if not nodes:continue
        # A source row or any text crossing a field cannot become a boundary.
        if any(low<=seq[n]<=high for low,high in intervals for n in nodes):continue
        visible.append(p)
    counts=Counter(compact(text_of(p)) for p in visible)
    def heading_kind(p):
        if directory_title(p,definitions):return "directory_title"
        level=_level(Paragraph(p,doc._body))
        return "structural_heading" if level is not None and 0<=level<=8 else None
    def anchor(p,kind):
        need(p is not None and kind and counts[compact(text_of(p))]==1
             and ancestor(p,"tc") is None and ancestor(p,"txbxContent") is None
             and not any(n.tag in BLOCKED or n.tag in {W+x for x in ("fldChar","fldSimple","drawing","pict","object","br","tab","sym","numPr","vanish")}
                         for n in p.iter()),"toc_scope_boundary_source_unresolved")
        result = {"source_xpath":p.getroottree().getpath(p),"title":text_of(p).strip(),
                  "kind":kind,"section_index":sections[p]}
        checks = verify_mapped_text(mapped, p)
        if checks:
            result["mapped_text"] = checks
        return result
    contracts_by_begin={}
    for i,toc in enumerate(tocs):
        need(toc["end"] is not None,"toc_scope_boundary_source_unresolved")
        low,high=seq[toc["begin"]],seq[toc["end"]]
        prior=[p for p in visible if max(seq[n] for n in p.iter())<low]
        after=[p for p in visible if seq[p]>high]
        need(prior and after,"toc_scope_boundary_source_unresolved")
        start,end=prior[-1],after[0]
        # Do not jump across another source object with no ordinary text.
        start_last=max(seq[n] for n in start.iter())
        need(not any((start_last<pos<low or high<pos<seq[end]) and
                     node.tag in {W+x for x in ("drawing","pict","object","altChunk","sym","tbl","fldSimple","fldChar")}
                     for node,pos in seq.items()),"toc_scope_intervening_source_content_unresolved")
        need(heading_kind(start)=="directory_title","toc_scope_title_source_unresolved")
        end_kind=heading_kind(end)
        need(end_kind in {"directory_title","structural_heading"},"toc_scope_termination_source_unresolved")
        scope={"scope_id":f"TOC_SCOPE_{i+1}","source_field_xpath":toc["begin"].getroottree().getpath(toc["begin"]),
               "source_section_index":sections[toc["begin"]],"start_anchor":anchor(start,"directory_title"),
               "end_anchor":anchor(end,end_kind)}
        need(scope["start_anchor"]["section_index"]==scope["source_section_index"],
             "toc_scope_title_section_unresolved")
        contracts_by_begin[id(toc)]=scope
    bound_titles={scope["start_anchor"]["source_xpath"] for scope in contracts_by_begin.values()}
    need(all(not directory_title(p,definitions) or p.getroottree().getpath(p) in bound_titles for p in visible),
         "toc_scope_unbound_directory_title")
    return contracts_by_begin


def _exact_end_control_style_properties(ppr, styled_node, doc, section_index):
    """The sole optional tab is inert on a proven empty outer TOC end.

    Word Web can preserve the row's right-dot tab in the empty terminating
    paragraph. Accept this exact format only at the section's right body
    boundary. Unknown margins, mirrored/RTL geometry, columns and arbitrary
    paragraph properties do not become a relaxation of the visible-row gate.
    """
    if list(ppr) == [styled_node]:
        return True
    if (ppr.attrib or len(ppr) != 2 or ppr[0] is not styled_node or
            ppr[1].tag != W+"tabs" or ppr[1].attrib or
            (ppr.text or "").strip() or set(styled_node.attrib) != {W+"val"} or
            len(styled_node) or (styled_node.text or "").strip()):
        return False
    tabs = ppr[1]
    if len(tabs) != 1 or tabs[0].tag != W+"tab" or (tabs.text or "").strip():
        return False
    tab = tabs[0]
    if (len(tab) or (tab.text or "").strip() or
            any((node.tail or "").strip() for node in (ppr, styled_node, tabs, tab)) or
            set(tab.attrib) != {W+"val", W+"leader", W+"pos"} or
            tab.get(W+"val") != "right" or tab.get(W+"leader") != "dot"):
        return False
    sect = doc.sections[section_index]._sectPr
    if (any(sect.find(W+key) is not None for key in ("rtlGutter", "bidi")) or
            any(doc.settings.element.find(W+key) is not None
                for key in ("mirrorMargins", "gutterAtTop", "bookFoldPrinting",
                            "bookFoldRevPrinting", "bookFoldPrintingSheets", "twoPagesOnOne"))):
        return False
    cols=sect.findall(W+"cols")
    if (len(cols)>1 or (cols and (len(cols[0]) or (cols[0].text or "").strip() or
            not set(cols[0].attrib) <= {W+"num", W+"space"} or
            cols[0].get(W+"num","1")!="1" or
            not re.fullmatch(r"[0-9]{1,10}",cols[0].get(W+"space","0"))))):
        return False
    sizes,margins=sect.findall(W+"pgSz"),sect.findall(W+"pgMar")
    if (len(sizes)!=1 or len(margins)!=1 or len(margins[0]) or
            (margins[0].text or "").strip() or margins[0].get(W+"gutter","0")!="0"):
        return False
    # Reject look-alike foreign attributes before deriving the exact twips.
    if any(key != W+etree.QName(key).localname for node in (sizes[0],margins[0])
           for key in node.attrib if etree.QName(key).localname in {"w","left","right","gutter"}):
        return False
    values=(sizes[0].get(W+"w",""),margins[0].get(W+"left",""),
            margins[0].get(W+"right",""),tab.get(W+"pos",""))
    if not all(re.fullmatch(r"[0-9]{1,10}",v) and int(v)<2**31 for v in values):
        return False
    width,left,right,pos=map(int,values)
    return 0 < pos == width-left-right


def source_rows(doc, *, package=None):
    body = doc._element.body
    roots, malformed = collect_field_ranges(doc)
    frames = list(flatten_fields(roots))
    tocs = [f for f in frames if f["opcode"] == "TOC"]
    definitions=toc_style_definitions(doc.styles.element)
    styled_nodes = [node for node in body.iter(W+"pStyle")
                    if toc_style_kind(node.get(W+"val"),definitions)=="row"]
    galleries=[node for node in body.iter(W+"docPartGallery")
               if node.get(W+"val","").casefold() in {"table of contents","目录","目錄"}]
    if not tocs:
        need(not malformed and not styled_nodes and not galleries and
             not any(directory_title(p,definitions) for p in body.iter(W+"p")), "toc_scope_unresolved")
        return [], None
    need(not malformed, "toc_field_structure_unresolved")
    sections=section_map(doc)
    contracts=section_contracts(doc)
    mapped = MappedTextSource(package)
    for gallery in galleries:
        owner=ancestor(gallery,"sdt")
        need(owner is not None and sum(ancestor(toc["begin"],"sdt") is owner for toc in tocs)==1,
             "toc_gallery_field_unresolved")
    seq = {node: index for index, node in enumerate(body.iter())}
    intervals=[(seq[toc["separator"]],seq[toc["end"]]) for toc in tocs
               if toc["separator"] is not None and toc["end"] is not None]
    def display_nodes(paragraph):
        return [node for node in paragraph.iter(W+"t") if (node.text or "").strip()]
    def uniquely_bound_display(paragraph, interval=None):
        if paragraph is None:return False
        nodes=display_nodes(paragraph)
        possible=[(low,high) for low,high in intervals
                  if nodes and all(low<seq[node]<high for node in nodes)]
        return len(possible)==1 and (interval is None or possible[0]==interval)
    # Word Web can normalize a complete TOC to unstyled result paragraphs
    # and move its outer end into one otherwise empty, TOC-styled paragraph.
    # This is an exact field-control identity, not an inferred visible row.
    end_control_tocs=set()
    for styled_node in styled_nodes:
        paragraph=ancestor(styled_node,"p")
        if uniquely_bound_display(paragraph):
            continue
        matching=[toc for toc in tocs if toc["end"] is not None and
                  ancestor(toc["end"],"p") is paragraph]
        need(paragraph is not None and paragraph.getparent() is body and len(matching)==1,
             "toc_styled_row_outside_field")
        toc=matching[0];end=toc["end"];run=end.getparent();ppr=styled_node.getparent()
        need(toc["parent"] is None and toc["separator"] is not None and
             not toc["unsafe"] and not toc["simple_fields"] and
             list(paragraph)==[ppr,run] and ppr.tag==W+"pPr" and
             _exact_end_control_style_properties(ppr,styled_node,doc,sections[toc["end"]]) and
             run.tag==W+"r" and list(run)==[end] and
             dict(end.attrib)=={W+"fldCharType":"end"} and not len(end) and
             not (end.text or "").strip() and id(toc) not in end_control_tocs,
             "toc_styled_row_outside_field")
        end_control_tocs.add(id(toc))
    starts, ends = list(body.iter(W+"bookmarkStart")), list(body.iter(W+"bookmarkEnd"))
    row_scope_ids=[]
    rows = []
    for toc in tocs:
        require_unlocked(toc["begin"],"TOC")
        # A saved \n switch can coexist with old matching PAGEREF results.
        # Never let a review-only or level-suppressed TOC inherit those folios.
        need(not re.search(r'\\n(?=[\s"\\0-9]|$)', "".join(toc["instruction"]), re.I),
             "toc_folios_suppressed")
        initial_count = len(rows)
        consumed_frames = set()
        need(toc["parent"] is None and ancestor(toc["begin"],"txbxContent") is None
             and toc["separator"] is not None and toc["end"] is not None
             and not toc["unsafe"] and not toc["simple_fields"]
             and sections[toc["begin"]]==sections[toc["end"]], "toc_scope_unresolved")
        low, high = seq[toc["separator"]], seq[toc["end"]]
        # The field can begin inside a block whose binding precedes it.
        # A mapped field result is outside the plain title subset.
        begin = seq[toc["begin"]]
        need(not has_binding(toc["begin"]) and not has_binding(toc["end"])
             and not any(n.tag in BINDINGS and begin < pos < high for n, pos in seq.items()),
             "mapped_field_result_unresolved")
        scoped = [node for node, pos in seq.items() if low < pos < high]
        need(not any(n.tag in BLOCKED or n.tag in (W+"drawing",W+"pict",W+"object",W+"sym")
                     for n in scoped), "toc_row_markup_unresolved")
        row_paras = list(dict.fromkeys(ancestor(n, "p") for n in scoped if n.tag in (W+"t",W+"tab")))
        for p in row_paras:
            need(p is not None, "toc_row_outside_paragraph")
            nodes = [n for n in p.iter() if low < seq[n] < high]
            numtext = "".join(n.text or "" if n.tag == W+"t" else "\t"
                              for n in nodes if n.tag in (W+"t",W+"tab"))
            if not numtext.strip():
                continue
            need(uniquely_bound_display(p,(low,high)),"toc_row_crosses_field_boundary")
            nested = [f for f in frames if f is not toc and low < seq[f["begin"]] < seq[f["end"]] < high
                      and ancestor(f["begin"],"p") is p]
            need(all(f["opcode"] in ("HYPERLINK","PAGEREF") and ancestor(f["end"],"p") is p
                     and f["parent_result"] and not f["unsafe"] and not f["simple_fields"] for f in nested), "toc_child_field_unresolved")
            consumed_frames.update(id(f) for f in nested)
            links = {n.get(W+"anchor") for n in nodes if n.tag == W+"hyperlink"}
            links.update(anchor_from(HYPERLINK,f) for f in nested if f["opcode"]=="HYPERLINK")
            page_refs = [f for f in nested if f["opcode"]=="PAGEREF"]
            for ref in page_refs:
                require_unlocked(ref["begin"],"PAGEREF")
            if id(toc) in end_control_tocs:
                # With the exceptional outer end marker, no loose styled or
                # manual row, alternative markup, or mixed field is accepted.
                hyperlink_frames=[f for f in nested if f["opcode"]=="HYPERLINK"]
                need(p.getparent() is body and p.find(W+"pPr/"+W+"pStyle") is None and
                     len(hyperlink_frames)==len(page_refs)==1 and len(nested)==2 and
                     all(n.tag in (W+"pPr",W+"r") for n in p) and
                     all(n.getparent().tag==W+"r" and n.getparent().getparent() is p
                         for n in nodes if n.tag==W+"t") and
                     not any(n.tag==W+"hyperlink" for n in nodes),
                     "toc_end_control_row_not_exact")
                h=hyperlink_frames[0];ref=page_refs[0]
                need(h["parent"] is toc and ref["parent"] is h and
                     h["separator"] is not None and ref["separator"] is not None and
                     all(seq[h["separator"]]<seq[n]<seq[h["end"]] for n in nodes
                         if n.tag in (W+"t",W+"tab") and n.getparent().tag==W+"r" and
                         (n.tag==W+"tab" or (n.text or "").strip())) and
                     sum(n.tag==W+"tab" and n.getparent().tag==W+"r" for n in nodes)==1 and
                     not any(n.tag in (W+"br",W+"sym",W+"ptab") for n in nodes),
                     "toc_end_control_row_not_exact")
            refs = {anchor_from(PAGEREF,f) for f in page_refs}
            need(len(links)==1 and None not in links and (not refs or refs==links)
                 and len(page_refs)<=1, "toc_link_anchor_unresolved")
            anchor = next(iter(links))
            if page_refs:
                cached = "".join(page_refs[0]["cached_text"]).strip()
                need(folio(cached) and numtext.rstrip().endswith(cached),
                     "toc_cached_folio_unresolved")
                title = numtext.rstrip()[:-len(cached)].strip()
            else:
                pair = numtext.rsplit("\t", 1)
                need(len(pair)==2 and folio(pair[1].strip()),"toc_cached_folio_unresolved")
                title, cached = pair[0].strip(), pair[1].strip()
            matches = [n for n in starts if n.get(W+"name")==anchor]
            need(len(matches)==1, "toc_bookmark_target_unresolved")
            start=matches[0]; target=ancestor(start,"p"); bid=start.get(W+"id")
            bound_end=[n for n in ends if n.get(W+"id")==bid]
            need(bid and target is not None and target.getparent() is body
                 and not any(a < seq[start] < b for a,b in intervals)
                 and len([n for n in starts if n.get(W+"id")==bid])==1
                 and len(bound_end)==1 and ancestor(bound_end[0],"p") is target
                 and seq[start] < seq[bound_end[0]]
                 and not any(n.tag in BLOCKED or n.tag in (W+"fldSimple",W+"fldChar",W+"drawing",W+"pict") for n in target.iter())
                 and compact(title)==compact(text_of(target)) and compact(title),
                 "toc_bookmark_target_unresolved")
            checks = verify_mapped_text(mapped, target)
            if id(toc) in end_control_tocs:
                level=_level(Paragraph(target,doc._body))
                need(level is not None and 0<=level<=8,"toc_end_control_target_not_heading")
            row_scope_ids.append(id(toc))
            rows.append({"anchor":anchor, "title":text_of(target), "cached_folio":cached,
                         "source_row":p.getroottree().getpath(p),
                         "target_paragraph":target.getroottree().getpath(target),
                         "source_section_index":sections[p],"target_section_index":sections[target]})
            if checks:
                rows[-1]["target_mapped_text"] = checks
        need(len(rows)>initial_count, "toc_rows_missing")
        if id(toc) in end_control_tocs:
            visible_rows=[p for p in row_paras if display_nodes(p)]
            terminator=ancestor(toc["end"],"p")
            need(visible_rows and visible_rows[-1].getnext() is terminator and
                 all(a.getnext() is b for a,b in zip(visible_rows,visible_rows[1:])),
                 "toc_end_control_not_adjacent")
        need(consumed_frames == {id(f) for f in flatten_fields([toc]) if f is not toc},
             "toc_child_field_unattributed")
    need(rows and len({r["anchor"] for r in rows})==len(rows)
         and len({compact(r["title"]) for r in rows})==len(rows), "toc_rows_ambiguous")
    scopes=toc_boundary_scopes(doc,tocs,seq,sections,definitions,mapped=mapped)
    for row,scope_id in zip(rows,row_scope_ids): row["toc_scope"]=scopes[scope_id]
    return rows, contracts


def rect_words(page, rect):
    return [w for w in page.get_text("words") if _inside(rect,((w[0]+w[2])/2,(w[1]+w[3])/2),0)]


def observable_text_region(page, rect):
    """Reject explicitly non-rendering text in evidence geometry.

    Raster/occlusion and visual appearance still require independent review.
    """
    region=fitz.Rect(rect)
    spans=[s for s in page.get_texttrace() if fitz.Rect(s["bbox"]).intersects(region)]
    need(spans and all(s.get("type") in (0,1) and s.get("opacity",0)>0
                       for s in spans), "toc_pdf_text_not_observable")


def _trace_chars(span):
    for index,char in enumerate(span.get("chars",())):
        try:
            text=chr(char[0]);rect=fitz.Rect(char[3]);x=char[2][0]
        except (ValueError,TypeError,IndexError):
            raise Unresolved("toc_pdf_ink_character_unresolved")
        if not text.isspace() and not rect.is_empty:
            yield (index,text,rect,x)


def _raster_fragment_ink(page,box,color):
    pix=page.get_pixmap(matrix=fitz.Matrix(3,3),clip=box,colorspace=fitz.csRGB,alpha=False)
    need(pix.width>=3 and pix.height>=3,"toc_pdf_ink_raster_unresolved")
    rgb=pix.samples
    def distance(a,b):return max(abs(x-y) for x,y in zip(a,b))
    def pixel(x,y):return tuple(rgb[(y*pix.width+x)*3:(y*pix.width+x)*3+3])
    corners=[pixel(x,y) for x,y in ((0,0),(pix.width-1,0),(0,pix.height-1),(pix.width-1,pix.height-1))]
    backgrounds=[sample for sample in corners if sum(distance(sample,other)<=24 for other in corners)>=3
                 and distance(sample,color)>=72]
    need(backgrounds,"toc_pdf_ink_background_unresolved")
    background=backgrounds[0]
    pixels=[tuple(rgb[i:i+3]) for i in range(0,len(rgb),3)]
    ink=sum(distance(value,color)<=45 and distance(value,background)>=60 for value in pixels)
    surrounding=sum(distance(value,background)<=32 for value in pixels)
    need(ink>=2 and surrounding>=2,"toc_pdf_visible_ink_unresolved")


def visible_ink_word(page, rectangle, expected_text):
    """Check every contributing trace fragment and its subsequent paint order.

    Adjacent split runs may overlap nominal advance boxes slightly; no
    non-text overpaint, substantial character overlap, missing character
    trace or uncertain fragment contrast is accepted.
    """
    box=fitz.Rect(rectangle)
    observable_text_region(page,list(box))
    trace=page.get_texttrace()
    fragments=[]
    for span in trace:
        if not fitz.Rect(span["bbox"]).intersects(box):continue
        chars=[c for c in _trace_chars(span) if box.contains(fitz.Point((c[2].x0+c[2].x1)/2,(c[2].y0+c[2].y1)/2))]
        if not chars:continue
        value=span.get("color");seq=span.get("seqno")
        need(span.get("opacity",0)>=.99 and type(seq) is int and isinstance(value,tuple)
             and len(value) in {1,3} and all(0<=v<=1 for v in value),"toc_pdf_ink_color_unresolved")
        if len(value)==1:value=value*3
        fragments.append((seq,chars,tuple(round(v*255) for v in value)))
    need(fragments,"toc_pdf_ink_character_unresolved")
    bound=[(seq,*char) for seq,chars,_ in fragments for char in chars]
    ordered=sorted(bound,key=lambda c:c[4])
    need(normalize("NFC","".join(c[2] for c in ordered))==normalize("NFC",expected_text),
         "toc_pdf_ink_character_unresolved")
    bound_keys={(seq,index) for seq,index,*_ in bound}
    by_seq=defaultdict(list)
    for span in trace:
        if type(span.get("seqno")) is int:
            by_seq[span["seqno"]].extend(_trace_chars(span))
    paints=page.get_bboxlog()
    for seq,chars,color in fragments:
        for index,text,char_rect,x in chars:
            for paint_index,(kind,bbox) in enumerate(paints):
                if paint_index<=seq or kind=="ignore-text" or not fitz.Rect(bbox).intersects(char_rect):
                    continue
                if kind in {"fill-text","stroke-text"}:
                    need(paint_index in by_seq,"toc_pdf_ink_paint_order_unresolved")
                    for later_index,_,later_rect,later_x in by_seq[paint_index]:
                        overlap=char_rect & later_rect
                        if overlap.is_empty:continue
                        # Nominal glyph advance boxes can touch in adjacent
                        # split text spans (e.g. "After" + "word").
                        adjacent=(paint_index,later_index) in bound_keys and later_x>x and (
                            overlap.width<=.75 and overlap.width<=.25*min(char_rect.width,later_rect.width))
                        need(adjacent,"toc_pdf_ink_overpaint_unresolved")
                else:raise Unresolved("toc_pdf_ink_overpaint_unresolved")
        fragment_box=fitz.Rect(max(box.x0,min(c[2].x0 for c in chars)),box.y0,
                               min(box.x1,max(c[2].x1 for c in chars)),box.y1)
        _raster_fragment_ink(page,fragment_box,color)


def visible_ink_region(page, rectangle):
    box=fitz.Rect(rectangle)
    words=[w for w in page.get_text("words") if box.contains(fitz.Rect(*w[:4]))]
    need(words,"toc_pdf_ink_region_unresolved")
    for word in words: visible_ink_word(page,word[:4],word[4])


def body_word_bands(page,contract):
    top,bottom=contract["top_margin_pt"],contract["bottom_margin_pt"]
    words=[w for w in page.get_text("words") if w[1]>=top and w[3]<=page.rect.height-bottom]
    bands=[]
    for word in sorted(words,key=lambda w:((w[1]+w[3])/2,w[0])):
        center=(word[1]+word[3])/2
        if bands and abs(center-bands[-1][0])<=2:bands[-1][1].append(word)
        else:bands.append((center,[word]))
    for _,band in bands:
        band.sort(key=lambda w:w[0])
        rect=[min(w[0] for w in band),min(w[1] for w in band),max(w[2] for w in band),max(w[3] for w in band)]
        yield band,rect


def exact_scope_text_matches(page, title):
    """Keep exact block matches and add intact, distinct shared-block lines.

    Some native PDFs group a heading and its following body text in a
    single extraction block. Only a COMPLETE horizontal line whose trimmed
    NFC text is the exact source string can supplement the existing block
    matcher. Never match a substring of a row, choose one duplicate, or
    infer visibility from extraction; callers still check ink and geometry.
    """
    matches = _text_matches(page, title)
    expected = normalize("NFC", title.strip())
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        lines = [(line, "".join(span["text"] for span in line["spans"]))
                 for line in block.get("lines", [])]
        lines = [(line, text) for line, text in lines if text.strip()]
        # A one-line block is already considered in the original path.
        if len(lines) < 2:
            continue
        for i, (line, text) in enumerate(lines):
            if normalize("NFC", text.strip()) != expected:
                continue
            raw = line["bbox"]
            need(tuple(line["dir"]) == (1, 0) and not line["wmode"] and
                 len(raw) == 4 and all(math.isfinite(v) for v in raw),
                 "toc_scope_anchor_line_unresolved")
            rect = fitz.Rect(raw)
            need(not rect.is_empty and not any(rect.intersects(fitz.Rect(other["bbox"]))
                 for j, (other, _) in enumerate(lines) if j != i),
                 "toc_scope_anchor_line_unresolved")
            # A multi-line block with other nonblank text cannot be an
            # exact complete block match of this exact line; keep every
            # occurrence (including hidden/duplicate ones) for uniqueness.
            matches.append({"rect": list(rect), "text": text})
    return matches


def unique_scope_anchor(document,anchor,contracts):
    expected=contracts[anchor["section_index"]]
    matches=[]
    for page_index,page in enumerate(document):
        compatible=[c for c in contracts if page_geometry_matches(page,c)]
        for item in exact_scope_text_matches(page,anchor["title"]):
            rect=item["rect"]
            if any(rect[1]>=c["top_margin_pt"] and rect[3]<=page.rect.height-c["bottom_margin_pt"] for c in compatible):
                matches.append((page_index,rect))
    need(len(matches)==1,"toc_scope_boundary_pdf_unresolved")
    page_index,rect=matches[0];page=document[page_index]
    need(page_geometry_matches(page,expected) and rect[1]>=expected["top_margin_pt"]
         and rect[3]<=page.rect.height-expected["bottom_margin_pt"],"toc_scope_boundary_geometry_unresolved")
    visible_ink_region(page,rect)
    return {**anchor,"physical_page":page_index+1,"rect":rect}


def bind_pdf_scopes(document,rows,contracts):
    scope_map={}
    previous_end=None
    for row in rows:
        source=row["toc_scope"];sid=source["scope_id"]
        if sid in scope_map:continue
        start=unique_scope_anchor(document,source["start_anchor"],contracts)
        end=unique_scope_anchor(document,source["end_anchor"],contracts)
        first,last=start["physical_page"]-1,end["physical_page"]-1
        if previous_end is not None:
            need(previous_end<=(first,start["rect"][1]),"toc_scope_source_pdf_order_mismatch")
        previous_end=(last,end["rect"][1])
        need((first,start["rect"][3])<(last,end["rect"][1]),"toc_scope_boundary_order_unresolved")
        contract=contracts[source["source_section_index"]]
        cross=end["section_index"]!=source["source_section_index"]
        if cross:
            need(last>first and end["section_index"]==source["source_section_index"]+1,
                 "toc_scope_section_boundary_unresolved")
            ec=contracts[end["section_index"]]
            earlier=[w for w in document[last].get_text("words")
                     if w[1]>=ec["top_margin_pt"] and w[3]<=document[last].rect.height-ec["bottom_margin_pt"]
                     and w[1]<end["rect"][1]-1]
            need(not earlier,"toc_scope_end_not_section_body_start")
        regions=[]
        for page_index in range(first,last+(0 if cross else 1)):
            page=document[page_index]
            need(page_geometry_matches(page,contract),"toc_scope_page_geometry_unresolved")
            low=start["rect"][3] if page_index==first else contract["top_margin_pt"]
            high=end["rect"][1] if page_index==last else page.rect.height-contract["bottom_margin_pt"]
            need(low<=high,"toc_scope_page_region_unresolved")
            regions.append({"physical_page":page_index+1,"top":low,"bottom":high})
        need(regions,"toc_scope_page_region_unresolved")
        scope_map[sid]={**source,"start_anchor":start,"end_anchor":end,"regions":regions}
    # Two source fields cannot silently share overlapping PDF interior regions.
    occupied=defaultdict(list)
    for sid,scope in scope_map.items():
        for region in scope["regions"]:
            for old in occupied[region["physical_page"]]:
                need(min(old["bottom"],region["bottom"])<=max(old["top"],region["top"]),
                     "toc_scope_regions_overlap")
            occupied[region["physical_page"]].append(region)
    return scope_map


def rect_scope_relation(rect,region):
    return ("outside" if rect[3]<=region["top"] or rect[1]>=region["bottom"] else
            "inside" if rect[1]>=region["top"] and rect[3]<=region["bottom"] else "crosses")


def scope_coverage(document,scopes,used_by_scope,used_links,contracts):
    findings=[]
    for sid,scope in scopes.items():
        contract=contracts[scope["source_section_index"]]
        used=used_by_scope[sid]
        for region in scope["regions"]:
            origin=region["physical_page"]-1;page=document[origin]
            for word in page.get_text("words"):
                rect=list(word[:4])
                if rect_scope_relation(rect,region)!="outside" and (
                    word[1]<contract["top_margin_pt"] or word[3]>page.rect.height-contract["bottom_margin_pt"]):
                    findings.append({"code":"toc_scope_body_band_text_crossing","scope_id":sid,
                                     "source_physical_page":origin+1,"source_rect":rect,"printed_text":word[4]})
            for band,rect in body_word_bands(page,contract):
                relation=rect_scope_relation(rect,region)
                if relation=="outside" or (origin,tuple(rect)) in used:continue
                text=" ".join(w[4] for w in band)
                findings.append({"code":"toc_scope_boundary_text_crossing" if relation=="crosses" else "toc_scope_unattributed_body_row",
                                 "scope_id":sid,"source_physical_page":origin+1,"source_rect":rect,"printed_text":text})
            for index,link in enumerate(page.get_links()):
                rect=list(link["from"]);relation=rect_scope_relation(rect,region)
                if relation=="outside":continue
                if relation!="inside" or (origin,index) not in used_links:
                    findings.append({"code":"toc_scope_unattributed_or_crossing_link",
                                     "scope_id":sid,"source_physical_page":origin+1,"annotation_rect":rect})
    return findings


def printed_rows(document, title, contract,regions=None):
    """Group same-baseline PDF words; no multiline/ambiguous row guesses."""
    top,bottom=contract["top_margin_pt"],contract["bottom_margin_pt"]
    candidates=[]
    expected=compact(title)
    pattern=re.compile(re.escape(expected)+r"(?:\.{2,}|…+)?([0-9]+|[IVXLCDM]+|[ivxlcdm]+)$")
    for index,page in enumerate(document):
        if not page_geometry_matches(page,contract): continue
        region=next((r for r in regions if r["physical_page"]==index+1),None) if regions is not None else None
        if regions is not None and region is None:continue
        for band,rect in body_word_bands(page,contract):
            if region is not None and rect_scope_relation(rect,region)!="inside":continue
            match=pattern.fullmatch(compact("".join(w[4] for w in band)))
            if match and folio(match[1]):
                candidates.append((index,rect,band,match[1]))
    return candidates


def audit_toc_folios(docx: Path, pdf: Path):
    """Return a mechanical finding only; never grants native/submission PASS."""
    out={"protocol":"mechanical_toc_pdf_folio_scope_v2","status":"hold","native_verified":False,
         "submission_ready":False,"rows":[],"findings":[]}
    try:
        raw_docx,raw_pdf=Path(docx).read_bytes(),Path(pdf).read_bytes()
        out["docx_sha256"]=sha256(raw_docx).hexdigest()
        out["pdf_sha256"]=sha256(raw_pdf).hexdigest()
        with ZipFile(BytesIO(raw_docx)) as package:
            need(len(package.namelist())==len(set(package.namelist())), "toc_duplicate_package_member")
            need(sum(info.file_size for info in package.infolist())<=512*1024*1024,"toc_document_package_budget_exceeded")
            scan_toc_stories(package)
            parts={name: etree.fromstring(package.read(name),etree.XMLParser(resolve_entities=False,no_network=True))
                   for name in package.namelist() if name.startswith("word/") and name.endswith(".xml")
                   and name!="word/document.xml"}
            parts={name:root for name,root in parts.items() if root.tag==W+"ftr"}
        doc=Document(BytesIO(raw_docx))
        rows,contracts=source_rows(doc,package=raw_docx)
        if not rows:
            out["status"]="not_applicable_no_serialized_toc"
            return out
        out["section_contracts"]=contracts
        with fitz.open(stream=raw_pdf,filetype="pdf") as document:
            need(len(document)>0,"toc_pdf_empty")
            require_print_frames(document, raw_pdf, contracts=contracts)
            scopes=bind_pdf_scopes(document,rows,contracts)
            out["toc_scope_bindings"]=list(scopes.values())
            used=set()
            used_by_scope=defaultdict(set)
            used_links=set()
            page_sections={}
            for row in rows:
                result=dict(row)
                out["rows"].append(result)
                try:
                    origin_contract=contracts[row["source_section_index"]]
                    target_contract=contracts[row["target_section_index"]]
                    top,bottom=target_contract["top_margin_pt"],target_contract["bottom_margin_pt"]
                    sid=row["toc_scope"]["scope_id"]
                    scope=scopes[sid]
                    candidates=printed_rows(document,row["title"],origin_contract,scope["regions"])
                    need(len(candidates)==1,"toc_printed_row_unresolved")
                    origin,rect,words,printed=candidates[0]
                    result.update(source_physical_page=origin+1,source_rect=rect,printed_folio=printed)
                    visible_ink_region(document[origin],rect)
                    need((origin,tuple(rect)) not in used,"toc_printed_row_ambiguous")
                    used.add((origin,tuple(rect)))
                    used_by_scope[sid].add((origin,tuple(rect)))
                    targets=[]
                    for index,page in enumerate(document):
                        compatible=[c for c in contracts if page_geometry_matches(page,c)]
                        for match in exact_scope_text_matches(page,row["title"]):
                            rect_match=match["rect"]
                            if any(rect_match[1]>=c["top_margin_pt"] and rect_match[3]<=page.rect.height-c["bottom_margin_pt"]
                                   for c in compatible):
                                # Source-bound directory interiors are not body
                                # heading destinations, even if the PDF emitted
                                # the entry title in its own separate text block.
                                relations=[rect_scope_relation(rect_match,region)
                                           for bound_scope in scopes.values() for region in bound_scope["regions"]
                                           if region["physical_page"]==index+1]
                                need("crosses" not in relations,"toc_rendered_target_scope_boundary_unresolved")
                                if "inside" not in relations:targets.append((index,rect_match))
                    need(len(targets)==1,"toc_rendered_target_title_unresolved")
                    page_index,unique_rect=targets[0]
                    need(page_geometry_matches(document[page_index],target_contract)
                         and unique_rect[1]>=top and unique_rect[3]<=document[page_index].rect.height-bottom,
                         "toc_target_section_geometry_mismatch")
                    target, target_rect=targets[0]
                    result.update(target_physical_page=target+1,target_rect=target_rect,
                                  target_viewer_label=document[target].get_label() or None)
                    for page_index,section_index in ((origin,row["source_section_index"]),(target,row["target_section_index"])):
                        need(page_index not in page_sections or page_sections[page_index]==section_index,
                             "toc_pdf_section_mapping_conflict")
                        page_sections[page_index]=section_index
                    visible_ink_region(document[target],target_rect)
                    # The target title is independently located. A bad GoTo cannot decide
                    # whether the printed number agrees with that title's visible footer.
                    try:
                        page=document[origin]
                        # Include each annotation hitting actual source row words; links must
                        # cover all title/folio text (unlinked dot leaders are permitted).
                        links=[]
                        for link_index,link in enumerate(page.get_links()):
                            if any(_inside(list(link["from"]),((w[0]+w[2])/2,(w[1]+w[3])/2),0) for w in words):
                                need((origin,link_index) not in used_links,"toc_pdf_goto_reused_by_rows")
                                used_links.add((origin,link_index))
                                links.append(link)
                        annotations=[]
                        for link in links:
                            local=link["kind"]==fitz.LINK_GOTO
                            page_no=link.get("page",-1) if local else -1
                            point=link.get("to") if local else None
                            valid=isinstance(point,fitz.Point) and all(math.isfinite(v) for v in point)
                            annotations.append({"rect":list(link["from"]),"point":list(point) if valid else None,
                                                "target_physical_page":page_no+1 if 0<=page_no<len(document) else None,
                                                "inside_target_title":page_no==target and valid and _inside(target_rect,point)})
                        result["goto_annotations"]=annotations
                        need(annotations and all(a["inside_target_title"] for a in annotations),
                             "toc_pdf_goto_target_unresolved")
                        relevant=[w for w in words if not re.fullmatch(r"[.…]+",w[4])]
                        need(all(any(_inside(list(link["from"]),((w[0]+w[2])/2,(w[1]+w[3])/2),0) for link in links)
                                 for w in relevant), "toc_pdf_goto_row_coverage_unresolved")
                        result["goto_status"]="verified"
                    except Unresolved as exc:
                        result["goto_status"]="hold"
                        out["findings"].append({"code":str(exc),"anchor":row["anchor"]})
                    try:
                        footer_contract=target_footer_contract(target_contract,parts)
                        result["target_footer_contract"]=footer_contract
                        destination=document[target]
                        foot=[w[4] for w in destination.get_text("words")
                              if w[1]>=destination.rect.height-bottom]
                        need(len(foot)==1 and folio(foot[0]),"toc_target_visible_footer_unresolved")
                        visible_ink_region(destination,(0,destination.rect.height-bottom,destination.rect.width,destination.rect.height))
                        result["target_footer"]=foot[0]
                        fmt=footer_contract["number_format"]
                        need((fmt=="decimal" and foot[0].isdigit()) or
                             (fmt=="upperRoman" and foot[0].isupper()) or
                             (fmt=="lowerRoman" and foot[0].islower()),"toc_footer_visible_format_mismatch")
                        need(printed==row["cached_folio"],"toc_printed_cache_mismatch")
                        need(printed==foot[0],"toc_visible_footer_mismatch")
                        result["folio_status"]="verified"
                    except Unresolved as exc:
                        result["folio_status"]="hold"
                        out["findings"].append({"code":str(exc),"anchor":row["anchor"]})
                    result["status"]="verified" if result["goto_status"]==result["folio_status"]=="verified" else "hold"
                except Unresolved as exc:
                    result["status"]="hold"
                    out["findings"].append({"code":str(exc),"anchor":row["anchor"]})
            if not out["findings"]:
                out["findings"].extend(scope_coverage(document,scopes,used_by_scope,used_links,contracts))
                ordered=[section for _,section in sorted(page_sections.items())]
                if ordered != sorted(ordered):
                    out["findings"].append({"code":"toc_pdf_section_order_mismatch"})
        if not out["findings"]:
            out["status"]="verified"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, BadZipFile, PackageNotFoundError, etree.XMLSyntaxError) as exc:
        out["findings"].append({"code":str(exc) if isinstance(exc,Unresolved) else "toc_artifact_unresolved",
                                "details":str(exc)})
    return out
