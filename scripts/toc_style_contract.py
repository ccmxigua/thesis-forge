"""Source-bound TOC level styles, independent of disposable field caches.

Only complete supported template-comment declarations grant style writes.
This does not update fields, evaluate instructions, or certify native rendering.
"""
from __future__ import annotations

import copy
import hashlib
import math
import re
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from template_body_contract import parse_body_declaration
from template_role_policy import _source_structure_issues, compact
from toc_refresh import request_toc_refresh

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
LEVEL = re.compile(r'([一二三四五六七八九1-9])级目录(?:项|条目)\s*[:：]')
NUMBERS = {c:i for i,c in enumerate('一二三四五六七八九',1)}
WRITTEN_TOC_COLOR_PROTOCOL = 'source_bound_written_toc_color_v1'


def tokens(value):
    return [s.strip() for s in re.split(r'[，,；;。\n]',value.strip().removesuffix('.')) if s.strip()]


def _number(value):
    n=float(value)
    if not math.isfinite(n) or n<0:
        raise ValueError('invalid TOC paragraph unit')
    return n


def parse_toc_properties(value):
    result={}
    for token in tokens(value):
        m=re.fullmatch(r'(左|右)缩进\s*(\d+(?:\.\d+)?)\s*字符',token)
        multiple=re.fullmatch(r'(\d+(?:\.\d+)?)倍行距',token)
        if m:
            props={'paragraph':{('left' if m[1]=='左' else 'right')+'_indent_chars':_number(m[2])}}
        elif multiple:
            n=_number(multiple[1])
            if not n:raise ValueError('zero TOC line spacing')
            props={'paragraph':{'line_spacing':{'type':'multiple','value':n,'unit':'multiple'}}}
        elif token=='首行无缩进':
            props={'paragraph':{'first_line_indent_chars':0}}
        elif token=='无缩进':
            props={'paragraph':{'first_line_indent_chars':0,'left_indent_chars':0,'right_indent_chars':0}}
        else:
            props=parse_body_declaration(token)
        for category,values in props.items():
            for key,val in values.items():
                previous=result.setdefault(category,{})
                if key in previous and previous[key]!=val:raise ValueError('conflicting TOC property: '+key)
                previous[key]=val
    if not any(result.values()):raise ValueError('empty TOC style declaration')
    return result


def _layout_clause(token):
    patterns=(r'另起一页',r'目录之间空[一二两三四五六七八九十\d]+个半角空格',
              r'目录标题下方空[一二两三四五六七八九十\d]+行空白行',r'目录项显示到[1-9]级',
              r'(?:注意)?(?:保持)?页码右对齐',r'(?:有|使用)前导符',
              r'目录(?:的)?(?:标题|条目|前导符|及|、|和|与)+(?:须|应|需|必须)?整体撑满版心(?:区域)?',
              r'(?:正文|内容|论文)(?:修改|变动)后(?:应|需|注意)?(?:刷新|更新)目录(?:保持一致)?')
    return any(re.fullmatch(p,token)for p in patterns)


def parse_toc_comment(raw):
    labels=list(LEVEL.finditer(raw))
    if not labels:raise ValueError('no explicit TOC level declaration')
    title_context=False;nonstyle=[]
    for token in tokens(raw[:labels[0].start()]):
        if token.startswith('目录标题为'):
            parse_toc_properties('中文字体为'+token.removeprefix('目录标题为'));title_context=True
        elif _layout_clause(token):
            nonstyle.append(token)
        elif title_context:
            parse_toc_properties(token)  # recorded context, not a level permission
        else:
            raise ValueError('unknown TOC source context: '+token)
    rules={}
    for i,label in enumerate(labels):
        level=int(label[1]) if label[1].isdigit()else NUMBERS[label[1]]
        segment=raw[label.end():labels[i+1].start() if i+1<len(labels)else len(raw)]
        statements=[];closed=False
        for token in tokens(segment):
            if _layout_clause(token):
                closed=True;nonstyle.append(token)
            elif closed:
                raise ValueError('unresolved continuation after TOC layout context: '+token)
            else:statements.append(token)
        props=parse_toc_properties('，'.join(statements))
        if level in rules and rules[level]!=props:raise ValueError('conflicting TOC level declarations')
        rules[level]=props
    return rules,nonstyle


def bound_toc_style_rules(template,expected_sha256=None):
    record={'protocol':'source_bound_toc_style_levels_v1','rules':{},'contexts':[],
            'findings':[],'status':'not_required','native_verified':False}
    if template is None:return record
    path=Path(template);data=path.read_bytes();digest=hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest!=expected_sha256:raise ValueError('TOC template hash mismatch')
    record.update(source_path=str(path.resolve()),source_sha256=digest)
    source=Document(path);rels=[r for r in source.part.rels.values()if r.reltype.endswith('/comments')]
    if not rels:return record
    if len(rels)!=1 or rels[0].is_external:
        record['findings'].append({'code':'toc_comment_source_unresolved'});record['status']='unhandled_preserved';return record
    root=etree.fromstring(rels[0].target_part.blob,etree.XMLParser(resolve_entities=False,no_network=True))
    comments={};duplicate=set()
    for c in root:
        cid=c.get(W+'id')
        if cid in comments:duplicate.add(cid)
        comments[cid]=c
    starts={};ends={};refs={}
    for p in source.paragraphs:
        for tag,mapping in [('commentRangeStart',starts),('commentRangeEnd',ends),('commentReference',refs)]:
            for n in p._p.iter(W+tag):
                if next(n.iterancestors(W+'p'),None)is p._p:mapping.setdefault(n.get(W+'id'),[]).append(p)
    def comment_text(c):
        return '\n'.join(''.join(n.text or ''for n in p.iter(W+'t'))for p in c.iter(W+'p'))
    relevant=[cid for cid,c in comments.items()if re.search(r'级目录|(?:TOC|contents).{0,20}level|level\s*[1-9].{0,20}(?:TOC|contents)',comment_text(c),re.I)]
    groups={}
    for cid in relevant:
        ps=starts.get(cid,[])
        if len(ps)!=1:
            record['findings'].append({'code':'toc_comment_anchor_ambiguous','comment_id':cid});continue
        groups[ps[0]._p]=ps[0]
    for node,p in groups.items():
        cids=[cid for cid,ps in starts.items()if any(q._p is node for q in ps)]
        try:
            if compact(p.text)not in {'目录','contents','tableofcontents'}:raise ValueError('source anchor is not a plain TOC title')
            if _source_structure_issues(node)or list(node.iterdescendants(W+'p')):raise ValueError('source title structure unresolved')
            pieces=[]
            for cid in cids:
                if cid in duplicate or cid not in comments or len(starts[cid])!=1 or [q._p for q in ends.get(cid,[])]!=[node]or[q._p for q in refs.get(cid,[])]!=[node]:
                    raise ValueError('comment range/identity unresolved')
                c=comments[cid]
                if _source_structure_issues(c)or any(n.tag in {W+'drawing',W+'object',W+'pict',W+'tbl'}for n in c.iter()):raise ValueError('comment structure unresolved')
                pieces.append(comment_text(c))
            raw='\n'.join(pieces);rules,nonstyle=parse_toc_comment(raw)
            for level,props in rules.items():
                key=str(level)
                if key in record['rules']and record['rules'][key]!=props:raise ValueError('conflicting source TOC rules')
                record['rules'][key]=props
            record['contexts'].append({'comment_ids':cids,'text':raw,'text_sha256':hashlib.sha256(raw.encode()).hexdigest(),
                                       'anchor_locator':node.getroottree().getpath(node),'nonstyle_clauses_not_executed':nonstyle})
        except ValueError as exc:record['findings'].append({'code':'toc_style_source_unresolved','reason':str(exc),'comment_ids':cids})
    if path.read_bytes()!=data:raise ValueError('TOC template changed during read')
    if record['findings']:record['rules']={};record['status']='unhandled_preserved'
    elif record['rules']:record['status']='ready'
    return record


def bound_written_toc_color(doc, format_spec, color):
    """Bind a resolved TOC text color to native levels named by the current field."""
    from toc_materializer import toc_depth_from_instruction

    source = Path(format_spec)
    record = {
        'protocol': WRITTEN_TOC_COLOR_PROTOCOL, 'status': 'unhandled_preserved',
        'source_path': str(source.resolve()), 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'rules': {}, 'contexts': [], 'findings': [], 'native_verified': False,
    }
    preflight = request_toc_refresh(doc, apply=False)
    instructions = [item['instruction'] for item in preflight['refresh_requests'] if item['opcode'] == 'TOC']
    supported = r'\s*TOC\s+(?:(?:\\o\s+"1-[1-9]"|\\[huz])\s*)+'
    if preflight['status'] != 'native_update_required' or not instructions or any(
            not re.fullmatch(supported, instruction, re.I)
            or len(re.findall(r'\\o\b', instruction, re.I)) != 1
            for instruction in instructions):
        record['findings'].append({
            'code': 'written_toc_color_levels_unresolved',
            'reason': 'Durable TOC color requires a complete ordinary TOC field with explicit level depth.',
        })
        return record
    depth = max(toc_depth_from_instruction(instruction) for instruction in instructions)
    record.update(status='ready',
                  contexts=[{'instruction': instruction} for instruction in instructions],
                  rules={str(level): {'font': {'color': color}} for level in range(1, depth+1)})
    return record


def corroborate_written_toc_levels(doc, template_contract, written_properties,
                                   clauses, requirements, source_binding):
    """Keep template level rules only when exact written levels fully corroborate them."""
    from source_table_contract import _bound_clause, _paragraphs
    from toc_materializer import toc_depth_from_instruction
    from requirements_engine import toc_level_subject
    if template_contract.get('status') != 'ready' or source_binding.get('status') != 'verified':
        return None
    spacing = written_properties.get('paragraph', {}).get('line_spacing')
    if not spacing or written_properties != {'paragraph': {'line_spacing': spacing}}:
        return None
    required = request_toc_refresh(doc, apply=False)
    instructions = [r['instruction'] for r in required['refresh_requests'] if r['opcode'] == 'TOC']
    ordinary = r'\s*TOC\s+(?:(?:\\o\s+"1-[1-9]"|\\[huz])\s*)+'
    if (required['status'] != 'native_update_required' or len(instructions) != 1
            or not re.fullmatch(ordinary, instructions[0], re.I)
            or len(re.findall(r'\\o\b', instructions[0], re.I)) != 1):
        return None
    levels = {str(i) for i in range(1, toc_depth_from_instruction(instructions[0])+1)}
    if levels != set(template_contract['rules']):
        return None
    source = Path(requirements).resolve(strict=True)
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    if source_binding.get("source_docx_sha256") != source_sha:
        return None
    texts, paragraphs = _paragraphs(source)
    matches = {}
    for clause in clauses:
        text = str(clause.get('text') or '').strip()
        match = LEVEL.match(text)
        if match is None:
            if toc_level_subject(text):
                return None  # Do not ignore a competing unsupported level clause.
            continue
        level = str(int(match[1]) if match[1].isdigit() else NUMBERS[match[1]])
        span = clause.get('source_span') or {}
        if (level in matches or level not in levels or text != str(span.get('text','')).strip()
                or not _bound_clause(clause, texts, paragraphs)[0]):
            return None
        try:
            got = parse_toc_properties(text[match.end():])
        except ValueError:
            return None
        if (got != template_contract['rules'][level]
                or got.get('paragraph',{}).get('line_spacing') != spacing):
            return None
        matches[level] = {'clause_id':clause['id'], 'evidence_ids':clause['evidence_ids'],
                          'source_span_sha256':span['source_sha256']}
    if set(matches) != levels or source_sha != hashlib.sha256(source.read_bytes()).hexdigest():
        return None
    result=copy.deepcopy(template_contract)
    result['written_corroboration']={'requirements_path':str(source),'requirements_sha256':source_sha,
                                      'native_depth':len(levels), 'levels':matches}
    return result


def _check_written_corroboration(contract):
    proof=contract.get('written_corroboration')
    if proof and hashlib.sha256(Path(proof['requirements_path']).read_bytes()).hexdigest()!=proof['requirements_sha256']:
        raise ValueError('written TOC source changed')


def _style_level(style):
    levels={int(m[1])for value in (style.style_id,style.name)if(m:=re.fullmatch(r'(?:toc|目录)\s*([1-9])',value,re.I))}
    if len(levels)>1:raise ValueError('conflicting native TOC style identity')
    return next(iter(levels),None)


def _chain(style):
    ids=[]
    while style is not None:
        if style.style_id in ids:raise ValueError('cyclic TOC style inheritance')
        ids.append(style.style_id)
        parent=style.base_style
        if style.element.find(W+'basedOn')is not None and parent is None:raise ValueError('broken TOC style inheritance')
        style=parent
    return ids


def style_digest(node):
    return hashlib.sha256(etree.tostring(node,method='c14n',exclusive=True)).hexdigest()


def _on_off(value,*,default,label):
    """Decode the supported Word boolean spellings without guessing unknowns."""
    if value is None:return default
    if value in {'1','true','on'}:return True
    if value in {'0','false','off'}:return False
    raise ValueError('unresolved '+label+' boolean: '+repr(value))


def _check_style_lock(node):
    locks=node.findall(W+'locked')
    if len(locks)>1:raise ValueError('duplicate style lock declarations')
    if locks and _on_off(locks[0].get(W+'val'),default=True,label='style lock'):
        raise ValueError('locked style definition: '+str(node.get(W+'styleId')))


def _check_formatting_protection(doc):
    # Reading doc.settings would create a new settings part when none exists.
    # A refusal must not create parts or relationships as a side effect.
    rels=[r for r in doc.part.rels.values()if r.reltype.endswith('/settings')]
    if not rels:return
    if len(rels)!=1 or rels[0].is_external:
        raise ValueError('unresolved document settings relationship')
    part=rels[0].target_part;settings=getattr(part,'element',None)
    if settings is None:settings=etree.fromstring(part.blob,etree.XMLParser(resolve_entities=False,no_network=True))
    if settings.tag!=W+'settings':raise ValueError('unresolved document settings root')
    direct=settings.findall(W+'documentProtection')
    all_nodes=list(settings.iter(W+'documentProtection'))
    if len(direct)>1 or len(all_nodes)!=len(direct):
        raise ValueError('unresolved document formatting protection structure')
    if not direct:return
    protection=direct[0]
    # Omitted documentProtection attributes do not activate restrictions.
    # An existing locked style element, in contrast, has implicit true Val.
    enforcement=_on_off(protection.get(W+'enforcement'),default=False,label='document enforcement')
    formatting=_on_off(protection.get(W+'formatting'),default=False,label='document formatting protection')
    if enforcement and formatting:
        raise ValueError('enforced document formatting protection')


def toc_style_identity(style):
    """Resolve a known TOC level independently of document-local style IDs.

    A matching custom name is not a native style. A numeric/renamed style ID
    can identify an existing built-in through its native name and flag. The
    ID alone cannot authorize turning an unrelated custom style into a TOC.
    """
    if style.type != WD_STYLE_TYPE.PARAGRAPH:
        raise ValueError('TOC identity is not a paragraph style')
    level = _style_level(style)
    names = style.element.findall(W+'name')
    named = re.fullmatch(r'(?:toc|目录)\s*([1-9])', names[0].get(W+'val', ''), re.I) if len(names)==1 else None
    if level is None or named is None or int(named[1]) != level:
        raise ValueError('TOC native name/level unresolved: '+str(style.style_id))
    custom = _on_off(style.element.get(W+'customStyle'), default=False, label='custom style identity')
    return {'level':level, 'style_id':style.style_id, 'name':names[0].get(W+'val'),
            'builtin':not custom, 'custom_style':custom}


def apply_toc_style_rules(doc,contract,*,scope_resolver,set_font,set_paragraph):
    report={'status':'not_required','source_contract':contract,'changes':[],'preserved_dependencies':[],
            'findings':[],'native_verified':False}
    if contract['status']!='ready':
        report['status']=contract['status'];report['findings']=copy.deepcopy(contract['findings']);return report
    try:
        if hashlib.sha256(Path(contract['source_path']).read_bytes()).hexdigest()!=contract['source_sha256']:raise ValueError('TOC source hash changed')
        _check_written_corroboration(contract)
        _check_formatting_protection(doc)
        preflight=request_toc_refresh(doc,apply=False)
        if preflight['status']!='native_update_required':raise ValueError('TOC field boundary is absent or unhandled')
        cache,incomplete=scope_resolver(doc,{'TOC'})
        if incomplete or not cache:raise ValueError('incomplete dynamic TOC scope')
        if not any(r.reltype.endswith('/styles')and not r.is_external for r in doc.part.rels.values()):
            raise ValueError('source has no bound styles part')
        by_level={}
        for st in doc.styles:
            if st.type==WD_STYLE_TYPE.PARAGRAPH:
                level=_style_level(st)
                if level:by_level.setdefault(str(level),[]).append(st)
        default=doc.styles.default(WD_STYLE_TYPE.PARAGRAPH)
        if default is None:raise ValueError('no sound default paragraph style')
        _chain(default)
        all_styles=list(doc.styles);styles_by_id={s.style_id:s for s in all_styles}
        if len(styles_by_id)!=len(all_styles)or not all(styles_by_id):
            raise ValueError('duplicate or missing TOC style reference identity')
        users=[];character_refs=set()
        for part in doc.part.package.parts:
            if not str(part.partname).startswith('/word/')or not str(part.partname).endswith('.xml')or str(part.partname)=='/word/styles.xml':continue
            root=getattr(part,'element',None)
            if root is None:root=etree.fromstring(part.blob,etree.XMLParser(resolve_entities=False,no_network=True))
            for p in root.iter(W+'p'):
                ref=p.find(W+'pPr/'+W+'pStyle');sid=ref.get(W+'val')if ref is not None else default.style_id
                users.append((p,sid))
            character_refs.update(n.get(W+'val')for n in root.iter(W+'rStyle'))
        plans=[];identities={}
        for level,props in contract['rules'].items():
            found=by_level.get(level,[])
            if len(found)>1:raise ValueError('ambiguous built-in/custom TOC level '+level)
            if found:
                st=found[0];_chain(st)
                identity=toc_style_identity(st)
                identities[level]={**identity,'binding':'existing_builtin'if identity['builtin']else'promoted_cache_exclusive_custom'}
                if identity['custom_style']and not any(sid==st.style_id and p in cache for p,sid in users):
                    raise ValueError('custom TOC name lacks an actual bound cache use: '+st.style_id)
                _check_style_lock(st.element)
                if st.element.get(W+'default')in {'1','true','on'}or _source_structure_issues(st.element)or st.element.find(W+'link')is not None:raise ValueError('protected/linked TOC style '+level)
                for p,sid in users:
                    chain=_chain(styles_by_id.get(sid,default))
                    if sid==st.style_id and p not in cache:
                        raise ValueError('TOC style has shared use: '+st.style_id)
                if st.style_id in character_refs:raise ValueError('TOC paragraph style used as character style')
                original=st.element;clone=copy.deepcopy(original)
            else:
                sid='TOC'+level
                if any(s.style_id==sid for s in doc.styles):raise ValueError('TOC style ID collision')
                if sid in character_refs or any(ref==sid and p not in cache for p,ref in users):raise ValueError('missing TOC style has non-TOC references')
                original=None;clone=OxmlElement('w:style');clone.set(W+'type','paragraph');clone.set(W+'styleId',sid)
                n=OxmlElement('w:name');n.set(W+'val','toc '+level);clone.append(n)
                n=OxmlElement('w:basedOn');n.set(W+'val',default.style_id);clone.append(n)
                identities[level]={'level':int(level),'style_id':sid,'name':'toc '+level,
                                   'builtin':False,'custom_style':None,'binding':'created_builtin'}
            # Native rebuilds select the built-in identity, not a same-name
            # custom twin. Existing targets reached this point only after
            # shared-use/protection/dependency checks. Keep their local IDs
            # and all paragraph references; never bind to a WPS numeric ID.
            clone.set(W+'customStyle','0')
            clone.find(W+'name').set(W+'val','toc '+level)
            staged=type(default)(clone)
            para=copy.deepcopy(props.get('paragraph',{}));font=props.get('font',{})
            size=font.get('size_pt')
            if size is not None and(not math.isfinite(float(size))or float(size)<=0):raise ValueError('invalid TOC font size')
            if not size and any(para.get(k)for k in ('first_line_indent_chars','space_before_lines','space_after_lines')):
                raise ValueError('relative TOC style unit lacks explicit font size')
            for side in ('left','right'):
                value=para.pop(side+'_indent_chars',None)
                if value is not None:
                    if value and not size:raise ValueError('TOC character indent lacks explicit font size')
                    para[side+'_indent_pt']=value*(size or 1)
            if font:
                set_font(staged,font)
                # Concrete template faces must replace same-slot themes, not
                # coexist with them: OOXML theme tokens otherwise win. Keep
                # every unspecified script slot and its theme unchanged.
                from font_declarations import set_explicit_faces
                set_explicit_faces(staged.element.get_or_add_rPr().get_or_add_rFonts(),
                                   cjk=font.get('cjk'), latin=font.get('latin'))
            if para:set_paragraph(staged,para)
            for side in ('left','right'):
                value=props.get('paragraph',{}).get(side+'_indent_chars')
                if value is not None:staged.element.get_or_add_pPr().get_or_add_ind().set(W+side+'Chars',str(round(value*100)))
            if size is not None:
                n=clone.get_or_add_rPr().find(W+'szCs')
                if n is None:n=OxmlElement('w:szCs');clone.get_or_add_rPr().append(n)
                n.set(W+'val',str(round(float(size)*2)))
            identities[level]['target']=toc_style_identity(staged)
            plans.append((level,original,clone))
        # Updating a native style must not change other styles inheriting it,
        # even if those styles happen to be unused in this document. Preserve
        # the complete old parent definition behind a private identity and
        # rebase direct dependants onto it; their descendants retain the same
        # chain. No effective-font/property guessing is needed.
        auxiliary=[];rebased={};occupied=set(styles_by_id);parent_snapshots={}
        for level,original,clone in plans:
            if original is None:continue
            sid=original.get(W+'styleId')
            children=[s for s in doc.styles if s.element.find(W+'basedOn')is not None
                      and s.element.find(W+'basedOn').get(W+'val')==sid]
            if not children:continue
            if any(s.type!=WD_STYLE_TYPE.PARAGRAPH or _source_structure_issues(s.element)for s in children):
                raise ValueError('unresolved dependent TOC style structure: '+sid)
            for child in children:_check_style_lock(child.element)
            snapshot=copy.deepcopy(original);stem='TFTOCBASE_'+style_digest(original)[:24];private=stem;index=0
            while private in occupied:
                index+=1;private=stem+'_'+str(index)
            occupied.add(private);snapshot.set(W+'styleId',private);parent_snapshots[sid]=private
            snapshot.find(W+'name').set(W+'val','Preserved TOC inheritance '+private)
            for alias in list(snapshot.findall(W+'aliases')):snapshot.remove(alias)
            auxiliary.append(snapshot)
            for child in children:
                cid=child.style_id
                selected=next((c for _,o,c in plans if o is child.element),None)
                replacement=selected if selected is not None else rebased.setdefault(cid,copy.deepcopy(child.element))
                replacement.find(W+'basedOn').set(W+'val',private)
        # A preserved parent can itself inherit another selected TOC level.
        # Its snapshot must use the old chain too, rather than the updated one.
        for snapshot in auxiliary:
            parent=snapshot.find(W+'basedOn')
            if parent is not None and parent.get(W+'val')in parent_snapshots:
                parent.set(W+'val',parent_snapshots[parent.get(W+'val')])
        dependency_records=[{'style_id':n.get(W+'styleId'),'kind':'original_parent_snapshot',
                             'style_xml_sha256':style_digest(n)}for n in auxiliary]
        dependency_records += [{'style_id':cid,'kind':'preserved_inheritance',
                                'style_xml_sha256':style_digest(n)}for cid,n in rebased.items()]
        # Validate receipts before the first mutation too. Unknown identity
        # levels or uncanonicalizable source XML must not leave a partial
        # style write behind while returning unhandled_preserved.
        change_records=[{'level':int(level),'style_id':clone.get(W+'styleId'),'created':original is None,
                         'style_xml_sha256':style_digest(clone),'properties':contract['rules'][level],
                         'native_identity':identities[level]['target'],
                         'identity_binding':identities[level]}
                        for level,original,clone in plans]
        if hashlib.sha256(Path(contract['source_path']).read_bytes()).hexdigest()!=contract['source_sha256']:raise ValueError('TOC source changed before style commit')
        _check_written_corroboration(contract)
        for snapshot in auxiliary:doc.styles.element.append(snapshot)
        for cid,node in rebased.items():
            original=styles_by_id[cid].element;original.getparent().replace(original,node)
        for level,original,clone in plans:
            if original is None:doc.styles.element.append(clone)
            else:original.getparent().replace(original,clone)
        report['changes']=change_records
        report['preserved_dependencies']=dependency_records
        report['status']='style_definitions_applied'
    except (ValueError,TypeError,KeyError,OverflowError,OSError,AttributeError,etree.C14NError)as exc:
        report['status']='unhandled_preserved';report['findings'].append({'code':'toc_style_application_unresolved','reason':str(exc)})
    return report


def _saved_text_guard(doc, styles):
    """Bind the character styles of both ends of each saved TOC link.

    Paragraph properties alone cannot establish that the linked text is
    visible. Unsupported display modes and ambiguous references stay pending.
    """
    def one(layer, name):
        found = layer.findall(W+name) if layer is not None else []
        if len(found) > 1:
            raise ValueError('duplicate saved text property')
        return found[0] if found else None

    def check_properties(props):
        if one(props, 'rPrChange') is not None:
            raise ValueError('tracked saved text formatting')
        for name in ('vanish', 'specVanish', 'webHidden'):
            flag = one(props, name)
            if flag is not None and _on_off(flag.get(W+'val'), default=True, label=name):
                raise ValueError('unresolved saved text visibility')

    defaults = one(one(doc.styles.element, 'docDefaults'), 'rPrDefault')
    check_properties(one(defaults, 'rPr'))
    implicit = [sid for sid, s in styles.items() if s.type == WD_STYLE_TYPE.CHARACTER
                and _on_off(s.element.get(W+'default'), default=False, label='default character style')]
    checked = set()

    def check_chain(identifier, kind):
        if (identifier, kind) in checked:
            return
        if not identifier or identifier not in styles:
            raise ValueError('missing saved text style')
        for key in _chain(styles[identifier]):
            style = styles[key]
            if style.type != kind:
                raise ValueError('mismatched saved text style')
            parent = one(style.element, 'basedOn')
            if parent is not None and not parent.get(W+'val'):
                raise ValueError('broken saved text inheritance')
            check_properties(one(style.element, 'rPr'))
        checked.add((identifier, kind))

    def guard(p):
        check_chain(p.style.style_id, WD_STYLE_TYPE.PARAGRAPH)
        for run in p._p.iter(W+'r'):
            if not any(t.text for t in run.findall(W+'t')):
                continue
            direct = one(run, 'rPr')
            check_properties(direct)
            ref = one(direct, 'rStyle')
            if ref is not None:
                check_chain(ref.get(W+'val'), WD_STYLE_TYPE.CHARACTER)
            elif len(implicit) == 1:
                check_chain(implicit[0], WD_STYLE_TYPE.CHARACTER)
            elif implicit:
                raise ValueError('ambiguous default character style')
    return guard


def complete_toc_title_text(doc, paragraph, visible_text):
    """Check the independently bound title, even if the TOC result is absent."""
    import unicodedata

    if (not any(unicodedata.category(c)[0] in 'LN' for c in visible_text)
            or visible_text != ''.join(t.text or '' for t in paragraph._p.iter(W+'t'))):
        return False
    blocked = {W+k for k in ('ins', 'del', 'moveFrom', 'moveTo', 'fldChar', 'fldSimple',
                              'instrText', 'pPrChange', 'rPrChange', 'txbxContent')}
    if any(n.tag in blocked for n in paragraph._p.iter()):
        return False
    try:
        styles = {s.style_id: s for s in doc.styles}
        if len(styles) != len(doc.styles):
            return False
        _saved_text_guard(doc, styles)(paragraph)
    except (ValueError, KeyError, AttributeError, TypeError):
        return False
    return True


def _saved_outline(p, styles, depth):
    """Resolve a unique supported paragraph outline without defaulting broken refs."""
    refs = p._p.findall(W+'pPr/'+W+'pStyle')
    style = p.style
    if (style is None or len(refs) > 1 or (refs and refs[0].get(W+'val') != style.style_id)):
        raise ValueError('ambiguous saved heading style')
    chain = [styles[sid] for sid in _chain(style)]
    if any(s.type != WD_STYLE_TYPE.PARAGRAPH or len(s.element.findall(W+'basedOn')) > 1
           for s in chain):
        raise ValueError('ambiguous saved heading inheritance')
    layers = [p._p] + [s.element for s in chain]
    level = None
    for layer in layers:
        nodes = layer.findall(W+'pPr/'+W+'outlineLvl')
        if len(layer.findall(W+'pPr')) > 1 or len(nodes) > 1:
            raise ValueError('ambiguous saved outline')
        if nodes:
            raw = nodes[0].get(W+'val', '')
            if not re.fullmatch(r'[0-9]', raw):
                raise ValueError('unsupported saved outline')
            if level is None:
                level = int(raw)
    if level is not None and level < depth:
        opaque = {W+k for k in ('vanish', 'specVanish', 'webHidden', 'fldSimple', 'fldChar',
                                 'ins', 'del', 'moveFrom', 'moveTo', 'pPrChange', 'rPrChange')}
        if any(n.tag in opaque for layer in layers for n in layer.iter()):
            raise ValueError('unresolved saved heading text')
    return level


def bound_saved_toc(doc):
    """Resolve one complete nested TOC for saved-format observations only.

    A field owner is not a visible row. Require an exact link/reference pair,
    its external heading and its native level for every visible paragraph.
    Unsupported caches stay unobserved. No dirty bit proves regeneration.
    """
    from native_toc_cache_diagnostic import saved_rows
    from toc_refresh import collect_field_ranges

    preflight = request_toc_refresh(doc, apply=False, request_document_update=False)
    if (preflight['toc_count'] != 1 or preflight['findings']
            or preflight.get('toc_cache_states') != ['entry_cache_present']):
        return None
    scope, incomplete = bound_complex_toc_scope(doc, {'TOC'})
    roots, malformed = collect_field_ranges(doc)
    tocs = [f for f in roots if f['opcode'] == 'TOC']
    if incomplete or malformed or len(tocs) != 1:
        return None
    toc = tocs[0]
    code = ''.join(toc['instruction']).strip()
    if not re.fullmatch(r'TOC(?:\s+\\(?:o\s+"1-[1-9]"|[hzu]))+', code, re.I):
        return None
    depth = re.search(r'\\o\s+"1-([1-9])"', code, re.I)
    switches = re.findall(r'\\([ohzu])', code.casefold())
    if not depth or 'h' not in switches or len(switches) != len(set(switches)):
        return None
    paragraphs = doc.paragraphs
    interval = [p for p in paragraphs if p._p in scope]
    if (not interval or len(interval) != len(scope)
            or any(a._p.getnext() is not b._p for a, b in zip(interval, interval[1:]))):
        return None
    owner = lambda node: next(node.iterancestors(W+'p'), None)
    if (owner(toc['begin']) is not interval[0]._p or owner(toc['separator']) is not interval[0]._p
            or owner(toc['end']) is not interval[-1]._p):
        return None
    try:
        saved, _, _ = saved_rows(doc)
        if not saved or len(saved) != len(toc['children']):
            return None
        # Allow a pure outer control at either edge, never a silent gap.
        first = int(owner(toc['children'][0]['begin']) is not interval[0]._p)
        entries = interval[first:first+len(saved)]
        if len(entries) != len(saved) or len(interval) - first - len(saved) > 1:
            return None
        order = {node: i for i, node in enumerate(doc._element.body.iter())}
        targets = {b.get(W+'name'): p for p in paragraphs for b in p._p.findall(W+'bookmarkStart')}
        styles = {s.style_id: s for s in doc.styles}
        if len(styles) != len(doc.styles):
            return None
        guard_text = _saved_text_guard(doc, styles)
        # Every nonempty outline source in this supported global range must
        # appear exactly once and in order. A blank section-ending heading
        # has no visible TOC text and remains a separate STYLEREF blocker.
        headings = []
        ranks = {}
        for p in paragraphs:
            if p._p in scope or not any((t.text or '').strip() for t in p._p.iter(W+'t')):
                continue
            level = _saved_outline(p, styles, int(depth[1]))
            if level is not None and level < int(depth[1]):
                guard_text(p)
                headings.append(p._p)
                ranks[p._p] = level
        if headings != [targets[row['anchor']]._p for row in saved]:
            return None
        from toc_refresh import flatten_fields
        code_nodes = {node for f in flatten_fields([toc]) for node in f['instruction_nodes']}
        controls = {toc['begin'], toc['separator'], toc['end']}
        allowed = {W+tag for tag in ('t', 'tab', 'fldChar', 'instrText')}
        for p in interval:
            if (len(p._p.findall(W+'pPr')) > 1
                    or any(n.tag not in (W+'pPr', W+'r') for n in p._p)):
                return None
            content = [c for r in p._p.findall(W+'r') for c in r if c.tag != W+'rPr']
            if any(c.tag not in allowed or len(c) or (c.tag == W+'instrText' and c not in code_nodes)
                   for c in content):
                return None
            if p not in entries and any(c not in controls and c not in toc['instruction_nodes'] for c in content):
                return None
        result = []
        for p, link, row in zip(entries, toc['children'], saved):
            if (owner(link['begin']) is not p._p or not row['title_matches_target']
                    or row['anchor'] not in targets):
                return None
            nodes = [c for r in p._p.findall(W+'r') for c in r if c.tag in (W+'t', W+'tab')]
            ref = link['children'][0]
            tabs = [n for n in nodes if n.tag == W+'tab']
            if len(tabs) != 1 or not order[link['separator']] < order[tabs[0]] < order[ref['begin']]:
                return None
            if not all(order[link['separator']] < order[n] < order[tabs[0]]
                       or order[ref['separator']] < order[n] < order[ref['end']]
                       for n in nodes if n.tag == W+'t'):
                return None
            refs = p._p.findall(W+'pPr/'+W+'pStyle')
            style = styles.get(refs[0].get(W+'val')) if len(refs) == 1 else None
            if style is None:
                return None
            _chain(style)
            guard_text(p)
            identity = toc_style_identity(style)
            level = ranks[targets[row['anchor']]._p]
            if not identity['builtin'] or level is None or level + 1 != identity['level']:
                return None
            result.append({'level': identity['level'], 'anchor': row['anchor'],
                           'text': ''.join(n.text or '' for n in nodes if n.tag == W+'t')})
        if {r['level'] for r in result} != set(range(1, int(depth[1])+1)):
            return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return {'interval': interval, 'entries': entries, 'results': result, 'controls': controls}


def saved_toc_binding(doc, paragraphs, application=None):
    """An apparent cache match cannot discharge an unresolved level contract."""
    toc = bound_saved_toc(doc)
    sources = {p._p for p in paragraphs}
    reason = None
    if (not toc or toc['interval'][0]._p not in sources
            or not sources.issubset({p._p for p in toc['interval']})):
        reason = 'saved_range_or_source_unresolved'
    elif application is not None:
        status = application.get('status')
        contract = application.get('source_contract', {})
        other = application.get('template_level_contract', {})
        if other.get('status', 'not_required') not in ('not_required', 'ready'):
            reason = 'template_level_contract_unresolved'
        elif status == 'style_definitions_applied' and contract.get('status') == 'ready':
            changes = application.get('changes', [])
            levels = {str(c['level']): c['style_id'] for c in changes}
            if (not levels or len(levels) != len(changes)
                    or set(levels) != set(contract.get('rules', {}))
                    or any(levels.get(str(row['level'])) != p.style.style_id
                           for row, p in zip(toc['results'], toc['entries']))):
                reason = 'level_application_mismatch'
        elif status != 'not_required' or contract.get('status') != 'not_required':
            reason = 'level_application_unresolved'
    if application is not None:
        application['saved_result_binding'] = {
            'status': 'hold' if reason else 'bound', 'reason': reason,
            'entry_count': 0 if reason else len(toc['entries']), 'native_verified': False,
        }
    return None if reason else toc


def saved_result_declarations(doc, report):
    """Inventory direct cache declarations separately from style definition checks.

    Inspect text-bearing runs in the exact result scope. No inference about
    inherited character styles, visibility, rebuilt rows or installed faces.
    """
    from font_declarations import cjk_character, declared_slot, font_comparison_key
    result = {"status": "not_evaluated", "levels": [], "unmapped_paragraphs": 0,
              "native_rebuild_verified": False, "writes_cache": False}
    if report["status"] != "style_definitions_applied":
        return result
    scope, incomplete = bound_complex_toc_scope(doc, {"TOC"})
    if incomplete or not scope:
        result["status"] = "scope_unresolved"
        return result
    by_id = {}
    for change in report["changes"]:
        item = {"level": change["level"], "paragraphs": 0, "text_runs": 0,
                "direct_size_conflicts": 0, "direct_face_slot_conflicts": 0,
                "direct_spacing_conflicts": 0, "unresolved_declarations": 0}
        result["levels"].append(item)
        by_id[change["style_id"]] = (change["properties"], item)

    for p in scope:
        runs = [(r, "".join(t.text or "" for t in r.findall(W+"t"))) for r in p.iter(W+"r")]
        runs = [(r, text) for r, text in runs if text.strip()]
        if not runs:
            continue
        names = p.findall(W+"pPr/"+W+"pStyle")
        key = names[0].get(W+"val") if len(names) == 1 else None
        if key not in by_id:
            result["unmapped_paragraphs"] += 1
            continue
        props, row = by_id[key]
        row["paragraphs"] += 1
        expected = props.get("font", {})
        spacing = props.get("paragraph", {}).get("line_spacing", {})
        if spacing.get("type") == "multiple":
            nodes = p.findall(W+"pPr/"+W+"spacing")
            if len(nodes) > 1:
                row["unresolved_declarations"] += 1
            elif nodes:
                line = nodes[0].get(W+"line")
                rule = nodes[0].get(W+"lineRule")
                if rule in {"exact", "atLeast"}:
                    row["direct_spacing_conflicts"] += 1
                elif rule not in {None, "auto"} or (line is not None and not re.fullmatch(r"[0-9]{1,9}", line)):
                    row["unresolved_declarations"] += 1
                elif line is not None and int(line) != round(float(spacing["value"])*240):
                    row["direct_spacing_conflicts"] += 1
        for r, text in runs:
            row["text_runs"] += 1
            sizes = r.findall(W+"rPr/"+W+"sz")
            fonts = r.findall(W+"rPr/"+W+"rFonts")
            if len(r.findall(W+"rPr")) > 1 or len(sizes) > 1 or len(fonts) > 1:
                row["unresolved_declarations"] += 1
                continue
            if sizes and expected.get("size_pt") is not None:
                value = sizes[0].get(W+"val", "")
                if not re.fullmatch(r"[0-9]{1,9}", value):
                    row["unresolved_declarations"] += 1
                elif int(value) != round(float(expected["size_pt"])*2):
                    row["direct_size_conflicts"] += 1
            if fonts:
                for slot, face, relevant in (
                    ("eastAsia", expected.get("cjk"), any(map(cjk_character, text))),
                    ("ascii", expected.get("latin"), any(c.isascii() and c.isalnum() for c in text)),
                ):
                    if relevant and face:
                        present, direct = declared_slot(fonts[0], slot)
                        if present and not direct:
                            row["unresolved_declarations"] += 1
                        elif direct and font_comparison_key(direct) != font_comparison_key(face):
                            row["direct_face_slot_conflicts"] += 1
    review = result["unmapped_paragraphs"] or any(
        not level["text_runs"] or any(level[k] for k in (
            "direct_size_conflicts", "direct_face_slot_conflicts",
            "direct_spacing_conflicts", "unresolved_declarations"))
        for level in result["levels"])
    result["status"] = "review" if review else "declarations_observed"
    return result


def audit_toc_style_rules(doc,report):
    def verify(item):
        nodes=[s.element for s in doc.styles if s.style_id==item['style_id']]
        actual=style_digest(nodes[0])if len(nodes)==1 else None
        ok=actual==item['style_xml_sha256']
        identity=None;identity_issue=None
        if 'level'in item:
            try:
                styles=[s for s in doc.styles if s.style_id==item['style_id']]
                if len(styles)!=1:raise ValueError('TOC identity absent or ambiguous')
                identity=toc_style_identity(styles[0])
                if not identity['builtin']or identity['level']!=item['level']:
                    raise ValueError('serialized TOC target is not the required built-in level')
                peers=[s for s in doc.styles if s.type==WD_STYLE_TYPE.PARAGRAPH and _style_level(s)==item['level']]
                if len(peers)!=1:raise ValueError('serialized built-in/custom TOC collision')
            except (ValueError,TypeError,AttributeError)as exc:
                identity_issue=str(exc);ok=False
        return {'style_id':item['style_id'],'serialized_definition_matches':ok,
                'expected_style_xml_sha256':item['style_xml_sha256'],'actual_style_xml_sha256':actual,
                'native_identity':identity,'native_identity_issue':identity_issue}
    records=[verify(item)for item in report['changes']]
    dependencies=[verify(item)for item in report.get('preserved_dependencies',[])]
    return {'status':report['status'],'definitions':records,'preserved_dependencies':dependencies,
            'valid':all(r['serialized_definition_matches']for r in records+dependencies),
            'saved_result_declarations':saved_result_declarations(doc,report),
            'native_rebuild_verified':False,'findings':report['findings']}


def _paragraph_tab_stop(p, node):
    """Recognise tab stop definitions only in a single direct paragraph property."""
    if node.tag != W+'tab' or len(node) or node.text:
        return False
    ppr = p.findall(W+'pPr')
    tabs = ppr[0].findall(W+'tabs') if len(ppr) == 1 else []
    return (len(tabs) == 1 and node.getparent() is tabs[0]
            and node.get(W+'val') in {
                'left', 'right', 'center', 'decimal', 'bar', 'clear', 'num', 'start', 'end',
            }
            and node.get(W+'leader', 'none') in {
                'none', 'dot', 'hyphen', 'underscore', 'heavy', 'middleDot',
            }
            and bool(re.fullmatch(r'[+-]?[0-9]+', node.get(W+'pos', ''))))


def bound_complex_toc_scope(doc, opcodes):
    """Only actual field intervals grant writes; TOC-like style names do not."""
    from toc_refresh import collect_field_ranges, flatten_fields
    frames, malformed = collect_field_ranges(doc)
    order = {node: i for i, node in enumerate(doc._element.body.iter())}
    scope = set()
    intervals = []
    for frame in flatten_fields(frames):
        if frame['opcode'] not in opcodes:
            continue
        start, end = frame.get('separator'), frame.get('end')
        if start is None or end is None or frame['unsafe']:
            malformed.append('unresolved_toc_scope')
            continue
        intervals.append((order[start], order[end]))
        for node, i in order.items():
            if order[start] <= i <= order[end]:
                p = node if node.tag == W+'p' else next(node.iterancestors(W+'p'), None)
                if p is not None:
                    scope.add(p)
    # Layout controls and non-text glyphs are visible content too. A field
    # sharing its paragraph with any such node cannot authorize paragraph
    # style changes; controls within the result interval remain eligible.
    visible_tags = {qn(tag) for tag in (
        'w:t', 'w:drawing', 'w:pict', 'w:object', 'w:tab', 'w:br',
        'w:cr', 'w:ptab', 'w:sym', 'w:noBreakHyphen', 'w:softHyphen',
        'w:footnoteReference', 'w:endnoteReference', 'm:oMath', 'm:oMathPara',
    )}
    for p in scope:
        for node in p.iter():
            if node.tag in visible_tags:
                if node.tag == W+'tab' and node.getparent().tag != W+'r':
                    if not _paragraph_tab_stop(p, node):
                        malformed.append('invalid_toc_paragraph_tab_stop')
                    continue
                if node.tag == W+'t' and not (node.text or '').strip():
                    continue
                if not any(start <= order.get(node, -1) <= end for start, end in intervals):
                    malformed.append('mixed_toc_and_non_toc_paragraph')
    return scope, bool(malformed)
