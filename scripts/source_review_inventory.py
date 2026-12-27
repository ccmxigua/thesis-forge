"""Draft source-review artifact inventory; no acceptance or changes to existing sessions."""
from __future__ import annotations
import hashlib
from semantic_contract import strict_json_loads
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as E
from urllib.parse import urlsplit,unquote
import posixpath
RELP='{http://schemas.openxmlformats.org/package/2006/relationships}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
A='{http://schemas.openxmlformats.org/drawingml/2006/main}'
MAX_SIZE=32*1024*1024
MAX_TOTAL=128*1024*1024

def _sha(b): return hashlib.sha256(b).hexdigest()
def _read(p):
    if not p.is_file() or p.is_symlink(): raise ValueError('missing or unsafe file')
    with p.open('rb') as f: b=f.read(MAX_SIZE+1)
    if len(b)>MAX_SIZE: raise ValueError('file exceeds source review bound')
    return b
def _member(z,name):
    if z.namelist().count(name)!=1 or z.getinfo(name).file_size>MAX_SIZE:
        raise ValueError('package part ambiguous or oversized')
    return z.read(name)

def used_body_images(original_docx_bytes):
    """Office DrawingML body pictures only; external/unsupported contexts fail closed."""
    from io import BytesIO
    with ZipFile(BytesIO(original_docx_bytes)) as z:
        part='word/document.xml'
        tree=E.fromstring(_member(z,part))
        docrel='word/_rels/document.xml.rels'
        blips=list(tree.iter(A+'blip'))
        if any(n.tag.endswith('}imagedata') or n.tag.endswith('}svgBlip') for n in tree.iter()):
            raise ValueError('VML/SVG or alternate image carrier is unsupported')
        if not blips:return set()
        rels={}
        for row in E.fromstring(_member(z,docrel)).findall(RELP+'Relationship'):
            rid=row.attrib['Id']
            if rid in rels:raise ValueError('duplicate relationship id')
            rels[rid]=row.attrib
        seen=set(); total=0
        for img in blips:
            if img.get(R+'link'):raise ValueError('external or linked image, no source coverage')
            row=rels.get(img.get(R+'embed'),{})
            target=row.get('Target','')
            if (row.get('Type','').split('/')[-1]!='image' or row.get('TargetMode') not in (None,'Internal')
                or not target or urlsplit(target).scheme or '\\' in target or '?' in target or '#' in target):
                raise ValueError('unbound image relationship')
            target=unquote(target)
            path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'word/'+target)
            if not path.startswith('word/media/'):raise ValueError('source image outside media scope')
            if path not in seen:
                total+=z.getinfo(path).file_size
                if total>MAX_TOTAL:raise ValueError('package media exceeds inventory bound')
                seen.add(path)
        return {_sha(_member(z,p)) for p in seen}

def inventory(*,source_root, conversion_manifest, expected_manifest_sha256, source_tex_sha256,
              intermediate_sha256, approved_media, approved_audits, intermediate_path):
    """Return exact scoped snapshots. Media/audit lists must be separately approved and pinned."""
    root=source_root.resolve(); raw=_read(conversion_manifest)
    if _sha(raw)!=expected_manifest_sha256:raise ValueError('conversion manifest changed')
    m=strict_json_loads(raw.decode("utf-8")); artifact=m['artifact'];docx=_read(intermediate_path)
    if (m['pipeline']!='thesis-forge' or m['schema_version']!='1.0'
        or Path(artifact['path'])!=intermediate_path.resolve() or artifact['sha256']!=intermediate_sha256
        or _sha(docx)!=intermediate_sha256 or m['sources']['tex']['sha256']!=source_tex_sha256):
        raise ValueError('conversion/source binding changed')
    d=m['source_dependencies']
    if d['schema_version']!='1.0' or d['entrypoint']!='scripts/preprocess_tex.py':
        raise ValueError('unsupported source graph')
    consumed=used_body_images(docx)
    payload=[]; rows=[]; seen=set();total=0
    def append(row,kind):
        nonlocal total
        p=Path(row['path']); p=root/p if not p.is_absolute() else p
        rel=p.relative_to(root)
        if any(x in ('..','.','') for x in rel.parts) or p.resolve()!=p:
            raise ValueError('source evidence must be inside approved root without indirection')
        name='sources/inputs/'+rel.as_posix()
        if name in seen:raise ValueError('duplicated review artifact')
        seen.add(name); data=_read(p); digest=_sha(data);total+=len(data)
        if total>MAX_TOTAL or digest!=row['sha256']:raise ValueError('source evidence bytes changed or too large')
        payload.append((name,data));rows.append({'path':name,'sha256':digest,'kind':kind})
        return digest
    graph=d['files']
    if (not graph or len(graph)>1024 or graph[0]['path']!=m['sources']['tex']['path']
        or graph[0]['sha256']!=source_tex_sha256):
        raise ValueError('root TeX is not the conversion graph root')
    for row in graph:append(row,'file')
    keys = ['bibliography', 'csl']
    if 'article_number_projection' in m:
        from article_number_projection import verify_conversion
        verify_conversion(m, expected_docx=intermediate_path, approved_root=root)
        keys.extend(['input_config', 'metadata'])
    for key in keys:
        if m['sources'].get(key):append(m['sources'][key],'file')
    media=set()
    for row in approved_media: media.add(append(row,'image'))
    if media!=consumed:
        raise ValueError('approved source images differ from actually embedded body media')
    for row in approved_audits:append(row,'file')
    return rows,payload

def session_source_inventory(work,config,manifest):
    """Validate explicit, separate source-evidence contract against the actual conversion."""
    contract_record=config['source_evidence']
    if set(contract_record)!={'path','sha256','conversion_sha256'}:raise ValueError('invalid source-evidence binding')
    contract_path=Path(contract_record['path'])
    data=_read(contract_path)
    if _sha(data)!=contract_record['sha256']:raise ValueError('source-evidence selection changed')
    contract=strict_json_loads(data.decode('utf-8'))
    if set(contract)!={'schema','figures','audits'} or contract['schema']!='thesis-source-evidence-input/v1':
        raise ValueError('invalid source-evidence selection')
    for k in ('figures','audits'):
        group=contract[k]
        if not isinstance(group,list) or len(group)>1024:
            raise ValueError('invalid, excessive source-evidence selection')
        for row in group:
            if not isinstance(row,dict) or set(row)!={'path','sha256'} or not isinstance(row['path'],str):
                raise ValueError('invalid selected input')
    conversion=manifest['conversion_manifest'];artifact=manifest['intermediate_docx']
    if conversion['sha256']!=contract_record['conversion_sha256']:
        raise ValueError('pinned conversion manifest record changed')
    d=work.resolve()/'source-conversion'
    if Path(conversion['path'])!=d/'conversion-manifest.json' or Path(artifact['path'])!=d/'source.docx':
        raise ValueError('conversion must be bound to this run')
    source=manifest['inputs']['source']
    if source['path']!=config['input'] or source['sha256']!=_sha(_read(Path(config['input']))):
        raise ValueError('root source changed')
    return inventory(source_root=Path(config['input']).parent,
                     conversion_manifest=Path(conversion['path']),expected_manifest_sha256=conversion['sha256'],
                     source_tex_sha256=source['sha256'],intermediate_sha256=artifact['sha256'],
                     approved_media=contract['figures'],approved_audits=contract['audits'],
                     intermediate_path=Path(artifact['path']))

def require_contract_for_external_tex_assets(ctx):
    """Do not let the legacy three-file issuer hide known consumed assets."""
    config,manifest=ctx['config'],ctx['manifest']
    if Path(config['input']).suffix.lower()!='.tex' or 'source_evidence' in config:
        return
    conversion=manifest.get('conversion_manifest')
    intermediate=manifest.get('intermediate_docx')
    if not conversion or not intermediate:
        raise ValueError('TeX source-format review lacks its conversion manifest')
    raw=_read(Path(conversion['path']))
    if _sha(raw)!=conversion['sha256']:raise ValueError('TeX conversion manifest changed')
    m=strict_json_loads(raw.decode("utf-8"))
    tex=m.get('sources',{}).get('tex') or {}
    graph=m.get('source_dependencies',{}).get('files') or []
    if len(graph)!=1 or graph[0].get('path')!=tex.get('path'):
        raise ValueError('TeX includes require an explicit frozen source-evidence contract')
    if m.get('sources',{}).get('bibliography') or m.get('sources',{}).get('csl'):
        raise ValueError('bibliography dependencies require a frozen source-evidence contract')
    docx=_read(Path(intermediate['path']))
    if _sha(docx)!=intermediate['sha256']:raise ValueError('intermediate conversion changed')
    if used_body_images(docx):
        raise ValueError('TeX embedded images require an explicit frozen source-evidence contract')
