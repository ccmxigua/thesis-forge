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
from dynamic_styleref_header_gate import active_header_scan,source_plain_text,section_map,need,W,Unresolved
from mapped_text_source import MappedTextSource
from toc_refresh import collect_field_ranges,flatten_fields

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
        doc=Document(BytesIO(raw));scan=active_header_scan(doc,parts);mapping=section_map(doc);body=doc._element.body
        mapped = MappedTextSource(raw)
        for row in scan:
            i=row['section_index'];section=doc.sections[i]._sectPr
            start=section.find(W+'type');first=next((p for p in body if p.tag==W+'p' and mapping.get(p)==i and any((t.text or '').strip() for t in p.iter(W+'t'))),None)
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
