"""Request native TOC repagination after formatting; never invent cached pages.

Word/WPS fields contain saved display values, not a layout-independent page map.
Dirty markers request native refresh; they are explicitly not refresh evidence.
"""
from __future__ import annotations

import re
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from settings_property_order import apply_settings, plan_settings

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
BLOCKED = {W+n for n in ('ins','del','moveFrom','moveTo','delText','pPrChange','rPrChange',
                       'sectPrChange','tblPrChange','trPrChange','tcPrChange','tblGridChange','numberingChange')}
BLOCKED |= {MC+n for n in ('AlternateContent','Choice','Fallback')}
SUPPORTED_TOC_CHILD_FIELDS = frozenset({'HYPERLINK', 'PAGEREF'})


def collect_field_ranges(doc):
    """Collect complete complex field ranges across paragraphs before mutation.

    Arbitrary PAGEREFs outside a dynamic TOC are left alone. Malformed, locked
    or conditional TOCs are retained and reported without a partial update.
    """
    stack = []
    roots = []
    malformed = []
    for node in doc._element.body.iter():
        if node.tag == W+'fldSimple':
            if re.match(r'\s*TOC\b', node.get(W+'instr', ''), re.I):
                malformed.append('simple_toc_field_not_supported')
            if stack:
                stack[-1]['simple_fields'].append(node)
        if node.tag == W+'fldChar':
            kind = node.get(W+'fldCharType')
            if kind == 'begin':
                paragraph = next(node.iterancestors(W+'p'), None)
                frame = {'begin':node, 'end':None, 'separator':None, 'instruction':[], 'instruction_nodes':[], 'separate':False,
                         'children':[], 'simple_fields':[], 'parent':stack[-1] if stack else None,
                         'parent_result':stack[-1]['separate'] if stack else None,
                         'unsafe':paragraph is not None and any(n.tag in BLOCKED for n in paragraph.iter()),
                         'cached_text':[]}
                stack.append(frame)
            elif kind == 'separate':
                if not stack or stack[-1]['separate']:
                    malformed.append('unexpected_field_separator')
                else:
                    stack[-1]['separate'] = True
                    stack[-1]['separator'] = node
            elif kind == 'end':
                if not stack:
                    malformed.append('unmatched_field_end')
                else:
                    frame = stack.pop()
                    frame['end'] = node
                    if not frame['separate'] or not ''.join(frame['instruction']).strip():
                        malformed.append('incomplete_field')
                    frame['opcode'] = re.split(r'\s+', ''.join(frame['instruction']).strip())[0].upper() if frame['instruction'] else ''
                    if stack:
                        stack[-1]['children'].append(frame)
                    else:
                        roots.append(frame)
        elif node.tag == W+'instrText':
            if not stack:
                malformed.append('orphan_field_instruction')
            elif not stack[-1]['separate']:
                stack[-1]['instruction'].append(node.text or '')
                stack[-1]['instruction_nodes'].append(node)
        elif node.tag == W+'t' and stack and stack[-1]['separate']:
            stack[-1]['cached_text'].append(node.text or '')
        if stack and (node.tag in BLOCKED or any(a.tag in BLOCKED for a in node.iterancestors())):
            for frame in stack:
                frame['unsafe'] = True
    if stack:
        malformed.append('unterminated_field')

    return roots, malformed


def flatten_fields(frames):
    for frame in frames:
        yield frame
        yield from flatten_fields(frame['children'])


def toc_cache_state(toc):
    """Classify the field envelope, without trusting its cache or pagination."""
    if toc.get("separator") is None or toc.get("end") is None:
        return "unresolved"
    descendants = list(flatten_fields([toc]))[1:]
    page_refs = [f for f in descendants if f["opcode"] == "PAGEREF"]
    if page_refs and all(f.get("parent_result") and f.get("separator") is not None
                         and any(t.strip() for t in f["cached_text"]) for f in page_refs):
        return "entry_cache_present"
    if descendants or toc.get("simple_fields") or any(t.strip() for t in toc["cached_text"]):
        return "unresolved"
    if toc.get("unsafe"):
        return "unresolved"
    return "empty"

def toc_style_label_kind(label):
    """Conservative shared TOC style labels; title styles are not entry rows."""
    compact = re.sub(r"[\s_\-]+", "", str(label or "").casefold())
    for base in ("toc", "contents", "目录", "目錄"):
        if compact.startswith(base):
            suffix=compact[len(base):]
            return "heading" if suffix in {"heading","title","标题","標題"} else "row"
    return None


def _merge_toc_kinds(*kinds):
    return "row" if "row" in kinds else "heading" if "heading" in kinds else None


def _toc_style_outcomes(style_id, definitions, *, complete=False, chain=()):
    """All possible role classifications, never one chosen duplicate definition."""
    if not style_id:
        return {None}
    if style_id in chain:
        raise ValueError("toc_style_inheritance_cycle")
    direct = toc_style_label_kind(style_id)
    if style_id not in definitions:
        if complete:
            raise ValueError("toc_style_inheritance_missing")
        # A direct explicit style label still identifies a cached TOC role.
        # No absent definition is inferred as an authoritative style identity.
        return {direct}
    result = set()
    for name, base in definitions[style_id]:
        for inherited in _toc_style_outcomes(base, definitions, complete=complete, chain=chain+(style_id,)):
            result.add(_merge_toc_kinds(direct, toc_style_label_kind(name), inherited))
    return result


def _unique_complete_cache_row_reference(doc, ids):
    """One actual style reference in a provably complete cached TOC, all XML parts.

    This is a pre-mutation preservation exception, not a row-style identity.
    Any non-body reference, style dependency, implicit default, other visible
    content in the paragraph or unsupported field structure disqualifies it.
    """
    from lxml import etree
    if doc is None:
        return False
    try:
        body = doc._element.body
        related = {W+name for name in ("pStyle","rStyle","tblStyle","basedOn","next","link","styleLink","numStyleLink")}
        body_refs = [n for n in body.iter(W+"pStyle") if n.get(W+"val") in ids]
        if len(body_refs)!=1:
            return False
        ref=body_refs[0]
        ppr=ref.getparent()
        paragraph=ppr.getparent() if ppr is not None else None
        if ppr is None or ppr.tag!=W+"pPr" or paragraph is None or paragraph.tag!=W+"p" or paragraph.getparent() is not body:
            return False
        total=0
        for part in doc.part.package.parts:
            if not ("xml" in part.content_type or str(part.partname).endswith((".xml",".vml"))):
                continue
            root=etree.fromstring(part.blob,etree.XMLParser(resolve_entities=False,no_network=True))
            for node in root.iter():
                if node.tag==W+"style" and node.get(W+"styleId") in ids and node.get(W+"default","0").casefold() not in {"0","false","off"}:
                    return False
                if node.tag in related and node.get(W+"val") in ids:
                    if part.partname!=doc.part.partname or node.tag!=W+"pStyle":
                        return False
                    total+=1
        if total!=1:
            return False
        roots,malformed=collect_field_ranges(doc)
        if malformed:
            return False
        blocked=BLOCKED | {W+name for name in ("drawing","pict","object","sym","br","cr","fldSimple","txbxContent","vanish","webHidden","specVanish")}
        if any(n.tag in blocked for n in paragraph.iter()):
            return False
        order={node:index for index,node in enumerate(body.iter())}
        display=[n for n in paragraph.iter() if n.tag==W+"tab" or (n.tag==W+"t" and (n.text or "").strip())]
        if not display:
            return False
        matches=[]
        for frame in roots:
            if frame["opcode"]!="TOC" or frame["separator"] is None or frame["end"] is None or frame["unsafe"] or frame["simple_fields"]:
                continue
            if any(f["unsafe"] or f["simple_fields"] or f["opcode"] not in SUPPORTED_TOC_CHILD_FIELDS
                   or not f["parent_result"] for f in flatten_fields(frame["children"])):
                continue
            low,high=order[frame["separator"]],order[frame["end"]]
            if all(low<order[n]<high for n in display):
                matches.append(frame)
        return len(matches)==1
    except (AttributeError,KeyError,TypeError,ValueError,etree.XMLSyntaxError):
        return False


def toc_style_definitions(root, *, cache_classification_only=False, cache_document=None, preserved_row_groups=None):
    """Index all declared identities; fail closed on relevant duplicates.

    Default is the strict release classifier. Unrelated duplicate IDs/names
    may be tolerated only when every full inheritance branch is unambiguously
    non-TOC and no known TOC style depends on them. The sole pre-mutation
    cache exception is duplicate definitions all independently provable as
    directory *headings* with no row dependency, or distinct same-name row
    IDs with only one actual reference wholly in a complete TOC result and
    no other XML references/dependencies. Neither is a release-style identity
    proof; each emits an explicit diagnostic.
    """
    from collections import defaultdict
    import warnings
    rows = defaultdict(list)
    names = defaultdict(set)
    if root is None:
        return {}
    for style in root.findall(W+"style"):
        if style.get(W+"type")!="paragraph":
            continue
        sid=style.get(W+"styleId")
        if not sid:
            raise ValueError("toc_style_definition_ambiguous")
        name_nodes=style.findall(W+"name")
        base_nodes=style.findall(W+"basedOn")
        if len(name_nodes)>1 or len(base_nodes)>1:
            raise ValueError("toc_style_definition_ambiguous")
        name=name_nodes[0].get(W+"val","") if name_nodes else ""
        base=base_nodes[0].get(W+"val") if base_nodes else None
        rows[sid].append((name,base))
        if name:
            names[re.sub(r"[\s_\-]+","",name.casefold())].add(sid)

    def ancestors(sid):
        found=set()
        pending=[sid]
        while pending:
            item=pending.pop()
            if item in found:
                continue
            found.add(item)
            pending.extend(base for _,base in rows.get(item,[]) if base)
        return found

    toc_dependencies=set()
    row_dependencies=set()
    for sid,variants in rows.items():
        explicit={toc_style_label_kind(sid),*(toc_style_label_kind(name) for name,_ in variants)}
        if explicit - {None}:
            toc_dependencies.update(ancestors(sid))
        if "row" in explicit:
            row_dependencies.update(ancestors(sid))

    groups=[("id",sid,{sid}) for sid,variants in rows.items() if len(variants)>1]
    groups += [("name",name,ids) for name,ids in names.items() if len(ids)>1]
    for identity_type,label,ids in groups:
        # All complete branches must agree, including inherited semantics.
        outcomes=set().union(*(_toc_style_outcomes(sid,rows,complete=True) for sid in ids))
        if outcomes=={None} and not ids.intersection(toc_dependencies):
            continue
        if cache_classification_only and outcomes=={"heading"} and not ids.intersection(row_dependencies):
            warnings.warn(f"toc_cache_equivalent_heading_duplicate: {identity_type}={label}; style identity remains ambiguous",
                          RuntimeWarning,stacklevel=2)
            continue
        if (cache_classification_only and identity_type=="name" and outcomes=={"row"}
                and all(len(rows[sid])==1 for sid in ids)
                and _unique_complete_cache_row_reference(cache_document,ids)):
            warnings.warn(f"toc_cache_duplicate_row_name_preserved: name={label}; style identity remains ambiguous",
                          RuntimeWarning,stacklevel=2)
            if preserved_row_groups is not None:
                preserved_row_groups.append(frozenset(ids))
            continue
        raise ValueError("toc_style_definition_ambiguous")
    return dict(rows)


def cache_preserved_row_style_snapshot(doc):
    """Canonical exact XML identity for the narrow duplicate-row preserve case."""
    groups=[]
    toc_style_definitions(doc.styles.element,cache_classification_only=True,cache_document=doc,
                          preserved_row_groups=groups)
    ids=set().union(*groups) if groups else set()
    from lxml import etree
    return {sid:[etree.tostring(n,method="c14n",exclusive=True)
                 for n in doc.styles.element.findall(W+"style")
                 if n.get(W+"styleId")==sid] for sid in ids}


def assert_cache_preserved_row_styles(doc, snapshot):
    """Refuse to commit a draft that rewrote any preserved ambiguous identity."""
    if not snapshot:
        return
    from lxml import etree
    for sid,expected in snapshot.items():
        actual=[etree.tostring(n,method="c14n",exclusive=True)
                for n in doc.styles.element.findall(W+"style")
                if n.get(W+"styleId")==sid]
        if actual!=expected:
            raise ValueError("toc_cache_preserved_style_mutation_forbidden")


def toc_style_kind(style_id, definitions):
    """Return a uniquely determined classification, never a duplicate identity."""
    outcomes=_toc_style_outcomes(style_id,definitions)
    if len(outcomes)!=1:
        raise ValueError("toc_style_definition_ambiguous")
    kind=next(iter(outcomes))
    if kind and style_id in definitions:
        # A TOC-classified declared style must have a complete ancestry.
        need_complete=_toc_style_outcomes(style_id,definitions,complete=True)
        if need_complete!={kind}:
            raise ValueError("toc_style_definition_ambiguous")
    return kind


def toc_result_paragraphs(doc):
    """Identify cached TOC paragraphs before role assignment or text mutation.

    Complex fields span paragraphs and may split their instruction across runs.
    Reuse the field parser; simple fields and explicit TOC styles also protect
    saved results even when a producer has omitted the complex-field wrapper.
    This is cache identification, not a claim that cached page numbers are valid.
    """
    from docx_semantics import all_body_paragraphs
    paragraphs = list(all_body_paragraphs(doc))
    protected = set()
    order = {node: index for index, node in enumerate(doc._element.body.iter())}
    frames, _ = collect_field_ranges(doc)
    intervals = [(order[f['separator']], order[f['end']])
                 for f in flatten_fields(frames)
                 if f['opcode'] == 'TOC' and f['separator'] is not None and f['end'] is not None]
    definitions=toc_style_definitions(doc.styles.element,cache_classification_only=True,cache_document=doc)
    for paragraph in paragraphs:
        nodes = list(paragraph._p.iter())
        pstyle=paragraph._p.find(W+"pPr/"+W+"pStyle")
        if any(start < order[node] < end for start, end in intervals for node in nodes):
            protected.add(paragraph._p)
        if any(node.tag == W+'fldSimple' and re.match(r'\s*TOC\b', node.get(W+'instr', ''), re.I)
               for node in nodes):
            protected.add(paragraph._p)
        if pstyle is not None and toc_style_kind(pstyle.get(W+"val"),definitions)=="row":
            protected.add(paragraph._p)
    return protected


def request_toc_refresh(doc, *, apply=True, request_document_update=True):
    """Request refresh only after the shared full-story field preflight."""
    roots, malformed = collect_field_ranges(doc)
    tocs = [f for f in flatten_fields(roots) if f['opcode'] == 'TOC']
    report = {'protocol':'native_toc_refresh_request_v1', 'toc_count':len(tocs),
              'status':'not_applicable', 'field_results_recomputed':False,
              'native_page_numbers_verified':False, 'cached_pages_trusted':False,
              'refresh_flags_written':False,
              'refresh_requests':[], 'findings':[]}
    if malformed:
        report.update(status='unhandled_preserved')
        report['findings'] = [{'code':'toc_refresh_structure_unresolved', 'reasons':sorted(set(malformed))}]
        return report
    selected = []
    for toc in tocs:
        frames = list(flatten_fields([toc]))
        for child in frames[1:]:
            # The supported cache representation contains only internal
            # link/page-reference field types, at any nesting depth. A known
            # outer TOC never authorizes evaluation of arbitrary child code.
            if child['opcode'] not in SUPPORTED_TOC_CHILD_FIELDS:
                report['findings'].append({'code':'toc_refresh_unsupported_child_field',
                    'opcode':child['opcode'],
                    'locator':child['begin'].getroottree().getpath(child['begin'])})
            if not child['parent_result']:
                report['findings'].append({'code':'toc_refresh_child_instruction_scope_unhandled',
                    'opcode':child['opcode'],
                    'locator':child['begin'].getroottree().getpath(child['begin'])})
        ancestors = []
        parent = toc['parent']
        while parent is not None:
            ancestors.append(parent)
            parent = parent['parent']
        boundary = frames + ancestors
        if ancestors:
            report['findings'].append({'code':'toc_refresh_enclosing_field_scope_unhandled'})
        if any(f['unsafe'] for f in boundary):
            report['findings'].append({'code':'toc_refresh_display_scope_unresolved'})
        locks = [f['begin'].get(W+'fldLock', '').casefold() for f in boundary]
        if any(v in ('1','true','on') for v in locks):
            report['findings'].append({'code':'toc_refresh_locked_field'})
        if any(v not in ('','0','false','off','1','true','on') for v in locks):
            report['findings'].append({'code':'toc_refresh_lock_state_unresolved'})
        if any(f['simple_fields'] for f in frames) or next(toc['begin'].iterancestors(W+'fldSimple'), None) is not None:
            # Simple cached subfields and enclosing simple fields are not
            # proven refresh boundaries. Preserve them even when unlocked.
            report['findings'].append({'code':'toc_refresh_simple_field_scope_unhandled'})
        selected.extend(f for f in frames if f['opcode'] in ('TOC','PAGEREF'))
    if report['findings']:
        report['status'] = 'unhandled_preserved'
        return report
    # Validate the requested global write before marking even the first field dirty.
    if selected and apply and request_document_update:
        settings = doc.settings.element
        setting = settings.find(W+'updateFields')
        if setting is None:
            setting = OxmlElement('w:updateFields')
        try:
            ordered = plan_settings(settings, {setting.tag: setting})
        except ValueError as exc:
            report['status'] = 'unhandled_preserved'
            report['findings'].append({'code': str(exc)})
            return report
        apply_settings(settings, ordered)
        setting.set(qn('w:val'), 'true')
    for frame in selected:
        if apply:
            frame['begin'].set(qn('w:dirty'), 'true')
        report['refresh_requests'].append({
            'opcode':frame['opcode'], 'instruction':''.join(frame['instruction']),
            'locator':frame['begin'].getroottree().getpath(frame['begin']),
            'previous_cached_text':''.join(frame['cached_text']),
            'status':'requires_native_update_and_verification'})
    if selected:
        if apply:
            report['refresh_flags_written'] = True
        report['document_wide_update_requested'] = bool(apply and request_document_update)
        report['status'] = 'native_update_required'
        cache_states = [toc_cache_state(toc) for toc in tocs]
        report['toc_cache_states'] = cache_states
        report['page_numbers_only_eligible'] = bool(cache_states) and all(
            state == 'entry_cache_present' for state in cache_states)
        if 'empty' in cache_states:
            report['findings'].append({'code': 'toc_bootstrap_required_before_page_only'})
        report['native_refresh_pair_audit'] = {
            'entrypoint': 'scripts/native_toc_refresh_audit.py',
            'before_after_same_object_required': True,
            'page_only_not_entire_table': True,
        }
        if 'empty' in cache_states:
            report['required_action'] = (
                'An empty TOC needs source-bound entries before any page numbers only operation. '
                'Do not fabricate page labels or count an empty cache as updated. '
            )
        else:
            report['required_action'] = ''
        report['required_action'] += (
            'Choose an explicit native TOC action: page numbers only when entries have not changed; '
            'entire table when heading text, outline levels, or scope changed. Save/reopen, compare '
            'both exact downloads with the paired audit, then verify each actual destination/footer. '
            'Do not auto-delete a nearby title or use page-only evidence as an entire-table pass.'
        )
    return report
