"""Read-only saved STYLEREF cache observations. Never native visual or release evidence."""
from pathlib import Path
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile,BadZipFile
from types import SimpleNamespace
import argparse,json
from lxml import etree
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from dynamic_styleref_header_gate import (
    active_header_scan, source_plain_text, section_map, need, W, Unresolved,
    flag, flag_proxy, required_heading1_binding, source_style_chain,
    section_header_contracts, source_bindings,
)
from mapped_text_source import MappedTextSource, has_binding
from toc_refresh import collect_field_ranges, flatten_fields, BLOCKED

# Match complete known error results, not arbitrary text containing a keyword.
ERRORS={'错误！未定义样式。','错误!未定义样式。','Error! No text of specified style in document.','Error! Style not defined.'}
def cache_text(root,field):
    found=root.xpath(field['field_locator'],namespaces={'w':W[1:-1]})
    need(len(found)==1,'cached_field_locator_unresolved');node=found[0]
    if node.tag==W+'fldSimple':return ''.join(n.text or '' for n in node.iter(W+'t'))
    roots,malformed=collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=root)))
    frames=[f for f in flatten_fields(roots) if f['begin'] is node and f['opcode']=='STYLEREF']
    need(not malformed and len(frames)==1 and frames[0]['separator'] is not None,'cached_field_result_unresolved')
    return ''.join(frames[0]['cached_text'])

def _plain_leading_blank(p, chain, styles, selected):
    """For cache lookup only. Never advance over content or a section marker."""
    if (p.tag != W+'p' or selected.intersection(chain) or has_binding(p)
            or any(c.tag not in (W+'pPr', W+'r') for c in p)
            or any(c.tag not in (W+'rPr', W+'t') for r in p.findall(W+'r') for c in r)
            or any(n.tag in BLOCKED or n.tag == W+'sectPr' for n in p.iter())):
        return False
    layers = [p] + [styles[key].element for key in chain]
    for layer in layers:
        if (layer.find(W+'pPr/'+W+'numPr') is not None
                or flag(layer.find(W+'pPr/'+W+'pageBreakBefore'))
                or any(n.tag in {W+'vanish', W+'webHidden', W+'specVanish'} for n in layer.iter())):
            return False
    return True


def _source_inventory(doc, parts, scan, mapping, raw):
    """Locate each empty source without converting a candidate into a page anchor."""
    selected = {v['field']['style_id'] for row in scan for v in row['variants'].values()
                if v and v['field']}
    issue = required_issue = None
    if selected:
        try:
            contracts = section_header_contracts(doc, parts, scan)
            source_bindings(doc, contracts, package=raw)
        except Unresolved as exc:
            issue = str(exc)
        try:
            required = required_heading1_binding(doc, selected)
            need(selected == {required['style_id']}, 'styleref_required_style_mismatch')
        except Unresolved as exc:
            required_issue = str(exc)
    result = {
        'strict_source_status': ('hold' if issue else 'source_bound') if selected else 'no_dynamic_header',
        'strict_source_issue': issue, 'required_heading1_issue': required_issue,
        'empty_sources': [], 'sections': [], 'native_verified': False,
    }
    styles = {s.style_id: s for s in doc.styles}
    need(len(styles) == len(doc.styles), 'styleref_style_identifier_unresolved')
    defaults = [s.style_id for s in styles.values() if s.type == 1 and flag_proxy(s.element, 'default')]
    need(len(defaults) <= 1, 'styleref_default_style_ambiguous')
    by_section = [[] for _ in scan]
    for child in doc._element.body:
        if child in mapping:
            by_section[mapping[child]].append(child)
    candidates = []
    for i, (section, row, children) in enumerate(zip(doc.sections, scan, by_section, strict=True)):
        sect = section._sectPr
        cursor = None
        looking = True
        skipped = 0
        for position, p in enumerate(children):
            if p.tag != W+'p':
                looking = False
                continue
            refs = p.findall(W+'pPr/'+W+'pStyle')
            need(len(p.findall(W+'pPr')) <= 1 and len(refs) <= 1, 'styleref_source_style_ambiguous')
            sid = refs[0].get(W+'val') if refs else (defaults[0] if defaults else None)
            chain = source_style_chain(styles, sid)
            if any((t.text or '').strip() for t in p.iter(W+'t')):
                if looking:
                    cursor = p
                looking = False
                continue
            for scope, applies in (('section_anchor', position == 0), ('selected_style', selected.intersection(chain))):
                if applies:
                    result['empty_sources'].append({
                        'section': i+1, 'scope': scope, 'style_id': sid,
                        'source_xpath': p.getroottree().getpath(p),
                        'ends_section': p.find(W+'pPr/'+W+'sectPr') is not None,
                    })
            if looking and _plain_leading_blank(p, chain, styles, selected):
                skipped += 1
            else:
                looking = False
        candidates.append(cursor)
        result['sections'].append({
            'section': i+1, 'end_kind': 'body_sectPr' if sect.getparent() is doc._element.body else 'paragraph_sectPr',
            'end_xpath': sect.getroottree().getpath(sect), 'header_slots': row['slots'],
            'first_text_xpath': cursor.getroottree().getpath(cursor) if cursor is not None else None,
            'plain_leading_blanks': skipped, 'first_rendered_page': None,
        })
    return result, candidates


def inspect_cached_headers(path):
    path=Path(path);out={'protocol':'saved_styleref_cache_diagnostic_v1','status':'hold','native_verified':False,'submission_ready':False,'native_live_update_pass':False,'observations':[],'findings':[]}
    try:
        raw=path.read_bytes();out['source_sha256']=sha256(raw).hexdigest()
        parts={}
        with ZipFile(BytesIO(raw)) as z:
            need(len(z.namelist())==len(set(z.namelist())) and sum(i.file_size for i in z.infolist())<=512*1024*1024 and z.testzip() is None,'source_package_unresolved')
            for info in z.infolist():
                if info.filename.startswith('word/') and info.filename.endswith('.xml') and info.filename!='word/document.xml':
                    root=etree.fromstring(z.read(info),etree.XMLParser(resolve_entities=False,no_network=True))
                    if root.tag==W+'hdr':parts[info.filename]=root
        doc = Document(BytesIO(raw))
        mapping = section_map(doc)
        scan = active_header_scan(doc, parts, include_slots=True)
        out['source_inventory'], candidates = _source_inventory(doc, parts, scan, mapping, raw)
        mapped = MappedTextSource(raw)
        for row in scan:
            i=row['section_index'];section=doc.sections[i]._sectPr
            start=section.find(W+'type')
            first=candidates[i]
            for variant,item in row['variants'].items():
                if item is None or item['field'] is None:continue
                field=item['field'];cache=cache_text(parts[item['part']],field);title=None
                evidence = {}
                # This is a source first-heading observation, not page mapping
                # or an assertion of STYLEREF engine evaluation semantics.
                if first is not None and (start is None or start.get(W+'val')=='nextPage') and field['selection']=='first':
                    style=first.find(W+'pPr/'+W+'pStyle')
                    if style is not None and style.get(W+'val')==field['style_id']:
                        try:
                            title = source_plain_text(first, mapped=mapped, evidence=evidence)
                        except Unresolved as exc:
                            if str(exc).startswith("mapped_text_"):
                                evidence["mapping"] = {"status": "hold", "issue": str(exc)}
                if cache.strip() in ERRORS:classification='recognized_field_error_cache'
                elif evidence.get("mapping", {}).get("status") == "hold":
                    classification = "cache_observed_mapping_unresolved"
                elif title is None:classification='cache_observed_no_section_start_binding'
                elif cache==title:classification='section_start_heading_cache_matches'
                else:classification='section_start_heading_cache_differs'
                out['observations'].append({'section':i+1,'variant':variant,'part':item['part'],'instruction':field['instruction'],'style_id':field['style_id'],'cached_result':cache,'section_start_heading_candidate':title,'classification':classification,**evidence})
        out['status']='diagnostic_only';return out
    except (ValueError,KeyError,OSError,BadZipFile,PackageNotFoundError,etree.XMLSyntaxError) as exc:
        out['findings'].append(str(exc));return out

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');args=p.parse_args();out=inspect_cached_headers(args.source);print(json.dumps(out,indent=2,ensure_ascii=False));return 0 if out['status']=='diagnostic_only' else 2
if __name__=='__main__':raise SystemExit(main())
