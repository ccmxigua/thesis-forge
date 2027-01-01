"""Conservative source-first stabilization of independent automatic TOC references.

Never asserts native acceptance. Only a proven same-source full heading range,
complete package inventory, literal main-body ANCHOR/HYPERLINK/PAGEREF/REF,
and one automatic nested TOC (plain or canonical TOC content control) qualify.
The TOC, old bookmarks, all cached text and unrelated package bytes stay intact.
"""
from __future__ import annotations
import argparse, json, os, re, zlib
from copy import copy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.parsers import expat
from zipfile import ZipFile, BadZipFile
from lxml import etree as E
from docx import Document
from post_native_bookmark_candidate import (W,DOC,check_bookmark_write_scope,inspect_structure,
    patch_bookmark_bytes,full_plain_target,structural_heading_target,section_map,anchor_table,
    check_style_defaults,check_visibility,local_anchor,inst,p_tokens,text,direct_p,literal_ref_target)
from word_web_header_candidate import need,parse
from word_reference_inventory import inspect_references,reject_control_range_intersection
from toc_refresh import collect_field_ranges,flatten_fields
from pre_native_toc_anchor_separation import replace_operand
from native_toc_folio_gate import folio
from saved_docx_guard import has_literal_base

AUTO=('_toc','_tftoc','tf_toc_')

def digest(raw):return sha256(raw).hexdigest()
def flagged(n):return n.casefold().startswith(AUTO)
def getpath(n):return n.getroottree().getpath(n)

# Ordinary tables are an explicitly bounded language, not a general OOXML
# parser. Whitelist layout children and attribute keys according to the
# parent role; a Word-namespace unknown property is not inert by assumption.
_TABLE_BORDER_ATTRS='val sz space color themeColor themeTint themeShade frame shadow'
_TABLE_WIDTH_ATTRS='w type'
_TABLE_TOGGLE='val'
_TABLE_LAYOUT_CHILDREN={
 'tblPr':'tblStyle bidiVisual tblW jc tblCellSpacing tblInd tblBorders shd tblLayout tblCellMar tblLook',
 'tblPrEx':'tblW jc tblCellSpacing tblInd tblBorders shd tblLayout tblCellMar tblLook',
 'tblGrid':'gridCol',
 'trPr':'cantSplit tblHeader trHeight gridBefore gridAfter wBefore wAfter jc tblCellSpacing',
 'tcPr':'tcW gridSpan vMerge tcBorders shd noWrap tcMar textDirection vAlign tcFitText',
 'tblBorders':'top left bottom right start end insideH insideV',
 'tcBorders':'top left bottom right start end insideH insideV tl2br tr2bl',
 'tblCellMar':'top left bottom right start end',
 'tcMar':'top left bottom right start end',
 'pPr':'pStyle keepNext keepLines pageBreakBefore widowControl bidi spacing ind tabs jc pBdr shd textAlignment adjustRightInd autoSpaceDE autoSpaceDN kinsoku overflowPunct snapToGrid topLinePunct wordWrap outlineLvl rPr',
 'pBdr':'top left bottom right between bar',
 'tabs':'tab',
 'rPr':'rStyle rFonts b bCs i iCs caps smallCaps strike dstrike color sz szCs spacing kern position vertAlign u highlight lang cs rtl noProof snapToGrid',
}
_TABLE_LAYOUT_ATTRS={
 'tblStyle':'val','pStyle':'val','rStyle':'val','tblW':_TABLE_WIDTH_ATTRS,
 'tblCellSpacing':_TABLE_WIDTH_ATTRS,'tblInd':_TABLE_WIDTH_ATTRS,'wBefore':_TABLE_WIDTH_ATTRS,
 'wAfter':_TABLE_WIDTH_ATTRS,'tcW':_TABLE_WIDTH_ATTRS,'gridCol':'w',
 'tblLayout':'type','tblLook':'val firstRow lastRow firstColumn lastColumn noHBand noVBand',
 'jc':'val','shd':'val color fill themeColor themeTint themeShade themeFill themeFillTint themeFillShade',
 'trHeight':'val hRule','gridBefore':'val','gridAfter':'val','gridSpan':'val','vMerge':'val',
 'textDirection':'val','vAlign':'val','textAlignment':'val','outlineLvl':'val',
 'spacing':'val before beforeLines beforeAutospacing after afterLines afterAutospacing line lineRule',
 'ind':'left leftChars right rightChars start startChars end endChars firstLine firstLineChars hanging hangingChars',
 'tab':'val leader pos','rFonts':'ascii hAnsi eastAsia cs asciiTheme hAnsiTheme eastAsiaTheme cstheme hint',
 'color':'val themeColor themeTint themeShade','sz':'val','szCs':'val','kern':'val','position':'val',
 'vertAlign':'val','u':'val color themeColor themeTint themeShade','highlight':'val','lang':'val eastAsia bidi',
}
_TABLE_LAYOUT_ATTRS.update({k:_TABLE_TOGGLE for k in
 ('bidiVisual','cantSplit','tblHeader','noWrap','tcFitText','keepNext','keepLines','pageBreakBefore',
  'widowControl','bidi','adjustRightInd','autoSpaceDE','autoSpaceDN','kinsoku','overflowPunct',
  'snapToGrid','topLinePunct','wordWrap','b','bCs','i','iCs','caps','smallCaps','strike','dstrike','cs','rtl','noProof')})
_TABLE_MARGINS={'tblCellMar','tcMar'}
_TABLE_BORDERS={'tblBorders','tcBorders','pBdr'}
_TABLE_STRUCT_META={'p':{'rsidR','rsidRDefault','rsidP','rsidRPr','rsidDel'},'r':{'rsidR','rsidRPr','rsidDel'},'tr':{'rsidR','rsidRPr','rsidTr','rsidDel'},'tbl':set(),'tc':set()}
_TABLE_W14='{http://schemas.microsoft.com/office/word/2010/wordml}'
_TABLE_XMLSPACE='{http://www.w3.org/XML/1998/namespace}space'
_TABLE_HEADING_STYLE=re.compile(r'(?i)(heading|contents|(?:^|[^a-z])toc(?:[^a-z]|$)|标题|標題|目录|目錄|見出し)')

def _table_heading_style(v):
    if _TABLE_HEADING_STYLE.search(v):return True
    for item in re.split(r'[,;]',v):
        compact=re.sub(r'[\s_\-]+','',item.casefold())
        if re.search(r'heading|contents|标题|標題|目录|目錄|見出し',compact) or re.fullmatch(r'toc[0-9]*(?:title|heading)?',compact):
            return True
    return False



def _table_attr(node,attrs):
    need(set(node.attrib)<={W+k for k in attrs.split()},'persistent_table_property_attributes_unresolved')


def _table_number(node,name,*,positive=False,absent=None):
    value=node.get(W+name) if node is not None else None
    if value is None and absent is not None:return absent
    need(value is not None and re.fullmatch(r'0|[1-9][0-9]{0,9}',value)
         and (not positive or value!='0'),'persistent_table_grid_value_unresolved')
    return int(value)


def _table_raw(node):
    # CT_P/CT_R .text is synthesized by python-docx; run these checks only
    # on plain lxml nodes taken from the original XML.
    for x in node.iter():
        need(isinstance(x.tag,str) and (x.tag==W+'t' or not (x.text or '').strip())
             and not (x.tail or '').strip(),'persistent_table_raw_text_unresolved')


_TABLE_BOOL_VALUES={'0','1','true','false','on','off'}
_TABLE_BOOLEAN_TAGS={'bidiVisual','cantSplit','tblHeader','noWrap','tcFitText','keepNext','keepLines','pageBreakBefore',
 'widowControl','bidi','adjustRightInd','autoSpaceDE','autoSpaceDN','kinsoku','overflowPunct','snapToGrid',
 'topLinePunct','wordWrap','b','bCs','i','iCs','caps','smallCaps','strike','dstrike','cs','rtl','noProof'}
_TABLE_THEME_COLORS={'dark1','light1','dark2','light2','accent1','accent2','accent3','accent4','accent5','accent6',
 'hyperlink','followedHyperlink','none','background1','text1','background2','text2'}
_TABLE_FONT_THEMES={'majorAscii','majorHAnsi','majorEastAsia','majorBidi','minorAscii','minorHAnsi','minorEastAsia','minorBidi'}
_TABLE_BORDER_VALUES={'nil','none','single','thick','double','dotted','dashed','dotDash','dotDotDash','triple',
 'thinThickSmallGap','thickThinSmallGap','thinThickThinSmallGap','thinThickMediumGap','thickThinMediumGap',
 'thinThickThinMediumGap','thinThickLargeGap','thickThinLargeGap','thinThickThinLargeGap','wave','doubleWave',
 'dashSmallGap','dashDotStroked','threeDEmboss','threeDEngrave','outset','inset'}
_TABLE_SHADING_VALUES={'nil','clear','solid','horzStripe','vertStripe','reverseDiagStripe','diagStripe',
 'horzCross','diagCross','thinHorzStripe','thinVertStripe','thinReverseDiagStripe','thinDiagStripe','thinHorzCross','thinDiagCross',
 'pct5','pct10','pct12','pct15','pct20','pct25','pct30','pct35','pct37','pct40','pct45','pct50','pct55','pct60',
 'pct62','pct65','pct70','pct75','pct80','pct85','pct87','pct90','pct95'}
_TABLE_UNDERLINE_VALUES={'single','words','double','thick','dotted','dottedHeavy','dash','dashedHeavy','dashLong',
 'dashLongHeavy','dotDash','dashDotHeavy','dotDotDash','dashDotDotHeavy','wave','wavyHeavy','wavyDouble','none'}
_TABLE_HIGHLIGHT_VALUES={'black','blue','cyan','green','magenta','red','yellow','white','darkBlue','darkCyan',
 'darkGreen','darkMagenta','darkRed','darkYellow','darkGray','lightGray','none'}


def _table_text_value(v):
    return bool(v and len(v)<=255 and not re.search(r'[\x00-\x1f\x7f]',v))


def _table_style_id(v):
    return _table_text_value(v) and not any(c.isspace() for c in v)


def _table_int(v,signed=False,minimum=0,maximum=2147483647):
    return bool(re.fullmatch(r'-?(?:0|[1-9][0-9]{0,9})' if signed else r'0|[1-9][0-9]{0,9}',v)
                and minimum<=int(v)<=maximum)


def _table_lexical(node,tag,parent):
    """Every permitted attribute has an explicit lexical/value policy.

    This is a deliberately small supported subset, not XML schema inference.
    Values outside the subset HOLD, including otherwise known attributes.
    """
    enum=lambda choices:lambda v:v in choices
    boolean=enum(_TABLE_BOOL_VALUES)
    uint=lambda v:_table_int(v)
    positive=lambda v:_table_int(v,minimum=1)
    sint=lambda v:_table_int(v,True,-2147483648)
    hex2=lambda v:bool(re.fullmatch(r'[0-9A-Fa-f]{2}',v))
    color=lambda v:v=='auto' or bool(re.fullmatch(r'[0-9A-Fa-f]{6}',v))
    theme=enum(_TABLE_THEME_COLORS)
    required=set();rules={}
    def add(names,predicate):
        rules.update({k:predicate for k in names.split()})
    if parent in _TABLE_MARGINS or tag in ('tblW','tblCellSpacing','tblInd','wBefore','wAfter','tcW'):
        add('w',sint if tag=='tblInd' else uint);add('type',enum({'auto','nil','dxa','pct'}));required={'w','type'}
        if node.get(W+'type') in ('auto','nil'):
            need(node.get(W+'w')=='0','persistent_table_width_unresolved')
    elif parent in _TABLE_BORDERS:
        add('val',enum(_TABLE_BORDER_VALUES));add('sz',lambda v:_table_int(v,maximum=96));add('space',lambda v:_table_int(v,maximum=31))
        add('color',color);add('themeColor',theme);add('themeTint themeShade',hex2);add('frame shadow',boolean);required={'val'}
        if node.get(W+'val') not in ('nil','none'):
            required.add('sz');need(_table_int(node.get(W+'sz',''),minimum=2,maximum=96),'persistent_table_border_size_unresolved')
    elif tag in _TABLE_BOOLEAN_TAGS:add('val',boolean)
    elif tag in ('pStyle','rStyle','tblStyle'):add('val',_table_style_id);required={'val'}
    elif tag=='tblGrid':pass
    elif tag=='gridCol':add('w',positive);required={'w'}
    elif tag=='gridSpan':add('val',positive);required={'val'}
    elif tag in ('gridBefore','gridAfter'):add('val',uint);required={'val'}
    elif tag=='vMerge':add('val',enum({'restart','continue'}))
    elif tag=='tblLayout':add('type',enum({'fixed','autofit'}));required={'type'}
    elif tag=='tblLook':
        add('val',lambda v:bool(re.fullmatch(r'[0-9A-Fa-f]{4}',v)))
        add('firstRow lastRow firstColumn lastColumn noHBand noVBand',boolean)
    elif tag=='jc':
        choices={'left','right','center','start','end'}
        if parent=='pPr':choices|={'both','distribute','mediumKashida','numTab','highKashida','lowKashida','thaiDistribute'}
        add('val',enum(choices));required={'val'}
    elif tag=='shd':
        add('val',enum(_TABLE_SHADING_VALUES));add('color fill',color)
        add('themeColor themeFill',theme);add('themeTint themeShade themeFillTint themeFillShade',hex2);required={'val'}
    elif tag=='trHeight':
        add('val',uint);add('hRule',enum({'auto','atLeast','exact'}));required={'val'}
        if node.get(W+'hRule')=='exact':need(positive(node.get(W+'val','')),'persistent_table_row_height_unresolved')
    elif tag=='textDirection':add('val',enum({'lrTb','tbRl','btLr','lrTbV','tbRlV','tbLrV'}));required={'val'}
    elif tag=='vAlign':add('val',enum({'top','center','bottom','both'}));required={'val'}
    elif tag=='textAlignment':add('val',enum({'auto','top','center','baseline','bottom'}));required={'val'}
    elif tag=='outlineLvl':add('val',enum({'9'}));required={'val'}
    elif tag=='spacing':
        if parent=='rPr':add('val',sint);required={'val'}
        else:
            add('before beforeLines after afterLines',uint);add('line',positive)
            add('beforeAutospacing afterAutospacing',boolean);add('lineRule',enum({'auto','exact','atLeast'}))
    elif tag=='ind':
        add('left leftChars right rightChars start startChars end endChars',sint)
        add('firstLine firstLineChars hanging hangingChars',uint)
        need(not (any(node.get(W+k) is not None for k in ('firstLine','firstLineChars'))
                  and any(node.get(W+k) is not None for k in ('hanging','hangingChars'))),
             'persistent_table_indent_unresolved')
    elif tag=='tab':
        need(parent=='tabs','persistent_table_layout_tab_unresolved')
        add('val',enum({'left','center','right','decimal','bar','clear','num','start','end'}))
        add('pos',sint);add('leader',enum({'none','dot','hyphen','underscore','heavy','middleDot'}));required={'val','pos'}
    elif tag=='rFonts':
        add('ascii hAnsi eastAsia cs',_table_text_value)
        add('asciiTheme hAnsiTheme eastAsiaTheme cstheme',enum(_TABLE_FONT_THEMES))
        add('hint',enum({'default','eastAsia','cs'}))
    elif tag=='color':
        add('val',color);add('themeColor',theme);add('themeTint themeShade',hex2);required={'val'}
    elif tag in ('sz','szCs'):
        add('val',lambda v:_table_int(v,minimum=1,maximum=1638));required={'val'}
    elif tag=='kern':add('val',uint);required={'val'}
    elif tag=='position':add('val',sint);required={'val'}
    elif tag=='vertAlign':add('val',enum({'baseline','superscript','subscript'}));required={'val'}
    elif tag=='u':
        add('val',enum(_TABLE_UNDERLINE_VALUES));add('color',color);add('themeColor',theme);add('themeTint themeShade',hex2);required={'val'}
    elif tag=='highlight':add('val',enum(_TABLE_HIGHLIGHT_VALUES));required={'val'}
    elif tag=='lang':
        add('val eastAsia bidi',lambda v:bool(re.fullmatch(r'[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*',v)))
    else:
        need(tag in _TABLE_LAYOUT_CHILDREN,'persistent_table_property_value_policy_missing')
    values={k[len(W):]:v for k,v in node.attrib.items()}
    need(required<=set(values)<=set(rules)
         and all(rules[k](v) for k,v in values.items()),'persistent_table_property_value_unresolved')


def _table_layout(node,parent=None):
    need(isinstance(node.tag,str) and node.tag.startswith(W),'persistent_table_layout_unresolved')
    tag=node.tag[len(W):]
    if parent in _TABLE_MARGINS:attrs=_TABLE_WIDTH_ATTRS
    elif parent in _TABLE_BORDERS:attrs=_TABLE_BORDER_ATTRS
    else:attrs=_TABLE_LAYOUT_ATTRS.get(tag,'')
    known=tag in _TABLE_LAYOUT_CHILDREN or tag in _TABLE_LAYOUT_ATTRS or parent in _TABLE_MARGINS|_TABLE_BORDERS
    need(known,'persistent_table_layout_unresolved')
    if tag=='spacing':
        attrs='val' if parent=='rPr' else 'before beforeLines beforeAutospacing after afterLines afterAutospacing line lineRule'
    _table_attr(node,attrs)
    _table_lexical(node,tag,parent)
    allowed=set(_TABLE_LAYOUT_CHILDREN.get(tag,'').split());seen=set()
    for child in node:
        need(isinstance(child.tag,str) and child.tag.startswith(W) and child.tag[len(W):] in allowed,
             'persistent_table_property_parent_unresolved')
        childtag=child.tag[len(W):]
        need(childtag not in seen or tag in ('tblGrid','tabs'),'persistent_table_properties_ambiguous')
        seen.add(childtag);_table_layout(child,tag)
    if tag=='tblGrid':need(bool(seen),'persistent_table_empty_grid')


def _table_struct_meta(node):
    tag=node.tag[len(W):];allowed={W+k for k in _TABLE_STRUCT_META[tag]}
    if tag in ('p','tr'):allowed|={_TABLE_W14+'paraId',_TABLE_W14+'textId'}
    need(set(node.attrib)<=allowed and all(re.fullmatch(r'[0-9a-fA-F]{8}',v) for v in node.attrib.values()),
         'persistent_table_structural_attributes_unresolved')


def _table_style_environment(styles_root,styles):
    # Explicit default paragraph/character/table chains can affect even a
    # cell without a style selector. Reject hidden/heading/conditional
    # inherited properties on every chain actually used, not just direct runs.
    rawstyles=E.fromstring(E.tostring(styles_root))
    default={}
    for kind in ('paragraph','character','table'):
        ids=[]
        for st in rawstyles.findall(W+'style'):
            if st.get(W+'type')!=kind:continue
            flag=st.get(W+'default','0')
            need(flag in ('0','1','true','false','on','off'),'persistent_table_default_style_unresolved')
            if flag in ('1','true','on'):ids.append(st.get(W+'styleId'))
        need(len(ids)==1 and bool(ids[0]),'persistent_table_default_style_missing_or_ambiguous')
        default[kind]=ids[0]
    cached=set()
    def chain(sid,kind,seen=frozenset()):
        if sid is None:return
        key=(sid,kind)
        need(sid in styles and sid not in seen,'persistent_table_style_unbound_or_cycle')
        if key in cached:return
        st=E.fromstring(E.tostring(styles[sid].element));_table_raw(st)
        _table_attr(st,'type styleId default customStyle')
        need(all(st.get(W+k,'0') in ('0','1','true','false','on','off') for k in ('default','customStyle')),
             'persistent_table_style_metadata_unresolved')
        need(st.get(W+'type')==kind and not _table_heading_style(sid),
             'persistent_table_heading_or_style_type_unresolved')
        names=st.findall(W+'name')
        need(len(names)==1 and bool(names[0].get(W+'val'))
             and not _table_heading_style(names[0].get(W+'val')),
             'persistent_table_heading_or_style_name_unresolved')
        allowed={'name','aliases','basedOn','next','uiPriority','semiHidden','unhideWhenUsed','qFormat','hidden','rsid','pPr','rPr','tblPr','trPr','tcPr'}
        metadata={'name':'val','aliases':'val','basedOn':'val','next':'val','uiPriority':'val',
                  'semiHidden':'val','unhideWhenUsed':'val','qFormat':'val','hidden':'val','rsid':'val'}
        props=set();parent=None
        for n in st:
            need(isinstance(n.tag,str) and n.tag.startswith(W) and n.tag[len(W):] in allowed,
                 'persistent_table_style_conditional_or_unknown')
            tag=n.tag[len(W):];need(tag not in props,'persistent_table_style_property_ambiguous');props.add(tag)
            if tag in metadata:
                _table_attr(n,metadata[tag]);need(not len(n),'persistent_table_style_metadata_unresolved')
                value=n.get(W+'val')
                if tag in ('name','aliases'):need(value is not None and _table_text_value(value),'persistent_table_style_metadata_unresolved')
                elif tag in ('basedOn','next'):
                    need(value is not None and _table_style_id(value),'persistent_table_style_metadata_unresolved')
                    if tag=='next':
                        need(kind=='paragraph' and value in styles and styles[value].element.get(W+'type')=='paragraph'
                             and not _table_heading_style(value),'persistent_table_style_next_unresolved')
                elif tag=='uiPriority':need(value is not None and _table_int(value),'persistent_table_style_metadata_unresolved')
                elif tag=='rsid':need(value is not None and re.fullmatch(r'[0-9A-Fa-f]{8}',value),'persistent_table_style_metadata_unresolved')
                else:need(value is None or value in _TABLE_BOOL_VALUES,'persistent_table_style_metadata_unresolved')
                if tag=='basedOn':parent=value
                if tag=='aliases':need(not _table_heading_style(value),'persistent_table_heading_or_style_name_unresolved')
            else:
                _table_layout(n)
                need(not list(n.iter(W+'gridSpan',W+'vMerge',W+'gridBefore',W+'gridAfter')),
                     'persistent_table_inherited_grid_or_merge_unresolved')
                need(not list(n.iter(W+'pStyle',W+'rStyle',W+'tblStyle')),
                     'persistent_table_nested_style_selection_unresolved')
        chain(parent,kind,seen|{sid});cached.add(key)
    for dd in rawstyles.findall(W+'docDefaults'):
        _table_raw(dd);_table_attr(dd,'')
        seen=set()
        for root in dd:
            _table_attr(root,'');need(root.tag not in seen,'persistent_table_document_defaults_unresolved');seen.add(root.tag)
            need(root.tag in (W+'pPrDefault',W+'rPrDefault') and len(root)<=1,
                 'persistent_table_document_defaults_unresolved')
            for prop in root:
                need(prop.tag==(W+'pPr' if root.tag==W+'pPrDefault' else W+'rPr'),
                     'persistent_table_document_defaults_unresolved')
                _table_layout(prop)
                need(not list(prop.iter(W+'pStyle',W+'rStyle',W+'tblStyle')),
                     'persistent_table_nested_style_selection_unresolved')
    for kind,sid in default.items():chain(sid,kind)
    def selected(node,kind):
        name={'paragraph':'pStyle','character':'rStyle','table':'tblStyle'}[kind]
        selector=node.find(W+name) if node is not None else None
        sid=selector.get(W+'val') if selector is not None else default.get(kind)
        if selector is not None:need(bool(sid),'persistent_table_style_unresolved')
        chain(sid,kind)
    return selected


def prove_ordinary_table(table,select_style):
    """Prove an inert table as a separate validated layout block."""
    table=E.fromstring(E.tostring(table));_table_raw(table)
    _table_struct_meta(table)
    def shape(node,prefix,allowed,required):
        children=list(node);seen=set();started=False
        for n in children:
            if n.tag in prefix and not started:
                need(n.tag not in seen,'persistent_table_properties_ambiguous')
                seen.add(n.tag);_table_layout(n)
            else:
                started=True;need(n.tag in allowed,'persistent_table_structure_unresolved')
        need(required<=seen and started,'persistent_table_structure_unresolved')
        return [n for n in children if n.tag in allowed]
    def run_properties(node):
        _table_struct_meta(node)
        props=node.findall(W+'rPr')
        need(len(props)<=1 and (not props or node[0] is props[0]),'persistent_table_run_properties_unresolved')
        if props:_table_layout(props[0])
        select_style(props[0] if props else None,'character')
        for child in node:
            if child.tag==W+'rPr':continue
            if child.tag==W+'lastRenderedPageBreak':
                # Cached pagination only. Prove a single empty marker followed
                # by exactly one literal. The usual text checks still apply.
                need(not child.attrib and not len(child) and child.text is None
                     and len(node)==len(props)+2 and node[len(props)] is child
                     and node[-1].tag==W+'t' and has_literal_base(node[-1].text),
                     'persistent_table_rendered_break_unresolved')
                continue
            need(child.tag in {W+'t',W+'tab',W+'br'} and not len(child),'persistent_table_reference_scope_unresolved')
            if child.tag==W+'t':
                need(set(child.attrib)<={_TABLE_XMLSPACE} and child.get(_TABLE_XMLSPACE,'default') in ('default','preserve'),
                     'persistent_table_text_attribute_unresolved')
            elif child.tag==W+'tab':need(not child.attrib,'persistent_table_text_tab_unresolved')
            else:
                _table_attr(child,'type clear')
                typ=child.get(W+'type','textWrapping');clear=child.get(W+'clear')
                need(typ in ('textWrapping','page','column') and (clear is None or
                     (typ=='textWrapping' and clear in ('none','left','right','all'))),
                     'persistent_table_text_break_unresolved')
    def paragraph(node):
        _table_struct_meta(node)
        props=node.findall(W+'pPr')
        need(len(props)<=1 and (not props or node[0] is props[0]),'persistent_table_paragraph_properties_unresolved')
        if props:_table_layout(props[0])
        select_style(props[0] if props else None,'paragraph')
        if props:
            selector=props[0].find(W+'rPr')
            select_style(selector,'character')
        for child in node:
            need(child.tag in (W+'pPr',W+'r'),'persistent_table_reference_scope_unresolved')
            if child.tag==W+'r':run_properties(child)
    rows=shape(table,{W+'tblPr',W+'tblGrid'},{W+'tr'},{W+'tblPr',W+'tblGrid'})
    need([n.tag for n in table[:2]]==[W+'tblPr',W+'tblGrid'],'persistent_table_property_order_unresolved')
    select_style(table.find(W+'tblPr'),'table')
    grid=table.find(W+'tblGrid');cols=len(grid)
    need(cols>0 and sum(_table_number(col,'w',positive=True) for col in grid)<=31680,
         'persistent_table_grid_width_unresolved')
    previous=set()
    for row in rows:
        _table_struct_meta(row)
        cells=shape(row,{W+'tblPrEx',W+'trPr'},{W+'tc'},set())
        props=[n.tag for n in row if n.tag!=W+'tc']
        need(props==[k for k in (W+'tblPrEx',W+'trPr') if k in props],
             'persistent_table_property_order_unresolved')
        rp=row.find(W+'trPr')
        before=_table_number(rp.find(W+'gridBefore') if rp is not None else None,'val',absent=0)
        after=_table_number(rp.find(W+'gridAfter') if rp is not None else None,'val',absent=0)
        position=before;merge=set()
        for cell in cells:
            _table_struct_meta(cell)
            content=shape(cell,{W+'tcPr'},{W+'p',W+'tbl'},set())
            cp=cell.find(W+'tcPr');span=_table_number(cp.find(W+'gridSpan') if cp is not None else None,'val',positive=True,absent=1)
            stop=position+span;need(stop<=cols,'persistent_table_row_grid_unresolved')
            vm=cp.find(W+'vMerge') if cp is not None else None
            if vm is not None:
                key=(position,stop)
                if vm.get(W+'val','continue')=='continue':
                    need(key in previous and not any(x.tag==W+'tbl' for x in content)
                         and not any((x.text or '').strip() for x in cell.iter(W+'t'))
                         and not any(x.getparent().tag==W+'r' for x in cell.iter(W+'tab',W+'br')),
                         'persistent_table_vertical_merge_unresolved')
                merge.add(key)
            position=stop
            need(content[-1].tag==W+'p','persistent_table_cell_terminal_paragraph_unresolved')
            for node in content:
                if node.tag==W+'tbl':prove_ordinary_table(node,select_style)
                else:paragraph(node)
        need(position+after==cols,'persistent_table_row_grid_unresolved')
        previous=merge


def prove(raw):
    with ZipFile(BytesIO(raw)) as z:
        mode=check_bookmark_write_scope(z);occupied,_=inspect_structure(z);xml=z.read(DOC)
    d=Document(BytesIO(raw));body=d._element.body
    original=parse(xml)
    need(original.prefix=='w' and original.nsmap.get('w')==W[1:-1],'persistent_prefix_unresolved')
    # Recognize only the gallery-defined automatic TOC content-control shape.
    # Unwrap exclusively in-memory for reference inventory, never in the output.
    controls=body.findall(W+'sdt');control_paras=[]
    if controls:
        need(len(controls)==1,'persistent_toc_control_ambiguous');s=controls[0]
        need([x.tag for x in s]==[W+'sdtPr',W+'sdtContent'] and not s.attrib,'persistent_toc_control_unresolved')
        props,content=s
        need([x.tag for x in props]==[W+'id',W+'docPartObj'] and not props.attrib and not content.attrib,
             'persistent_toc_control_metadata_unresolved')
        sid,obj=props
        need(set(sid.attrib)=={W+'val'} and re.fullmatch(r'-?[0-9]+',sid.get(W+'val','')) and not len(sid)
             and not obj.attrib and [x.tag for x in obj]==[W+'docPartGallery',W+'docPartUnique']
             and dict(obj[0].attrib)=={W+'val':'Table of Contents'} and not obj[1].attrib
             and all(not len(x) for x in obj),'persistent_toc_control_metadata_unresolved')
        control_paras=list(content);need(len(control_paras)>=2 and all(p.tag==W+'p' for p in control_paras),
             'persistent_toc_control_content_unresolved')
        need(not list(s.iter(W+'bookmarkStart',W+'bookmarkEnd',W+'hyperlink',W+'fldSimple',W+'sectPr')),
             'persistent_toc_control_extra_content')
        i=body.index(s)
        for p in control_paras:body.insert(i,p);i+=1
        body.remove(s)
    need(all(x.tag in (W+'p',W+'tbl',W+'sectPr') for x in body) and body[-1].tag==W+'sectPr'
         and len(body.findall(W+'sectPr'))==1 and not list(body.iter(W+'sdt')),'persistent_body_scope_unsupported')
    styles={s.style_id:s for s in d.styles};ids=[x.get(W+'styleId') for x in d.styles.element.findall(W+'style')]
    need(all(ids) and len(ids)==len(set(ids)),'persistent_style_ids_unresolved');check_style_defaults(d.styles.element,styles)
    tables=body.findall(W+'tbl')
    if tables:
        select_style=_table_style_environment(d.styles.element,styles)
        for table in tables:prove_ordinary_table(table,select_style)
    fields,issues=collect_field_ranges(d);need(not issues,'persistent_field_graph_unresolved')
    if tables:
        order={n:i for i,n in enumerate(body.iter())}
        spans=[(order[f['begin']],order[f['end']]) for f in flatten_fields(fields)]
        need(not any(lo<order[table]<hi for table in tables for lo,hi in spans),
             'persistent_table_cross_field_scope_unresolved')
    toc=[f for f in fields if f['opcode']=='TOC'];need(len(toc)==1,'persistent_toc_count_unresolved');t=toc[0]
    need(not t['unsafe'] and not t['simple_fields'] and re.fullmatch(r'TOC\s+\\o\s+"[1-9]-[1-9]"(?:\s+\\[huz])+',inst(t).strip(),re.I),
         'persistent_toc_field_unresolved')
    begin,end=direct_p(t['begin'],body),direct_p(t['end'],body)
    scope=list(body)[body.index(begin):body.index(end)+1];need(scope and all(p.tag==W+'p' for p in scope),'persistent_toc_scope_unresolved')
    if control_paras:
        need(scope==control_paras[1:] and all(x[0]=='t' for x in p_tokens(control_paras[0])) and text(control_paras[0]).strip(),
             'persistent_toc_control_scope_unresolved')
    need(not any(list(p.iter(W+'bookmarkStart',W+'bookmarkEnd',W+'sectPr')) for p in scope),
         'persistent_toc_scope_unresolved')
    starts,ends=anchor_table(body);order={n:i for i,n in enumerate(body.iter())}
    side=dict(body=body,starts=starts,ends=ends,order=order,toc_paragraphs=set(scope+control_paras),
              lineage_positions={p:i for i,p in enumerate(body) if p.tag==W+'p'},mapping=section_map(d),styles=styles)
    for p in scope:check_visibility(p,styles)
    def frame(f):return [('fldChar','begin'),('instrText',inst(f)),('fldChar','separate')]
    stop=[('fldChar','end')];expected=frame(t);targets={}
    for h in t['children']:
        need(h['opcode']=='HYPERLINK' and len(h['children'])==1 and not h['unsafe'] and not h['simple_fields'],'persistent_toc_row_unresolved')
        p=h['children'][0];need(p['opcode']=='PAGEREF' and not p['children'] and not p['unsafe'] and not p['simple_fields'],'persistent_toc_row_unresolved')
        a,sw=local_anchor(h,'HYPERLINK');b,sw2=local_anchor(p,'PAGEREF')
        need(a==b and not sw and sw2 and a not in targets and folio(''.join(p['cached_text'])),'persistent_toc_pair_unresolved')
        target=full_plain_target(side,a,unique_text=True)
        need(structural_heading_target(target,styles) and digest(''.join(h['cached_text']).encode())==target['paragraph_text_sha256'],'persistent_target_heading_unresolved')
        need(all(t['node'] is not target['node'] for t in targets.values()),'persistent_target_duplicate_range')
        need(not targets or target['lineage_position'] > next(reversed(targets.values()))['lineage_position'],
             'persistent_toc_target_order_unresolved')
        targets[a]=target
        expected+=frame(h)+[('t',''.join(h['cached_text'])),('tab',())]+frame(p)+[('t',''.join(p['cached_text']))]+stop+stop
    expected+=stop
    need(targets and [tok for p in scope for tok in p_tokens(p)]==expected,'persistent_toc_cache_not_exact')
    inv=inspect_references(d,toc_anchor_preflight=True)
    need(inv['valid'] and not inv['findings'],'persistent_reference_inventory_unresolved')
    names={b['name'] for b in inv['bookmarks']};need(len(names)==len(inv['bookmarks'])==len({n.casefold() for n in names}),'persistent_bookmark_alias')
    known={n.casefold() for n in names};known.update(r['target'].casefold() for r in inv['references'] if r.get('target'))
    rawstarts={n.get(W+'name'):n for n in original.iter(W+'bookmarkStart')}
    elements_by_tag={tag:list(body.iter(tag)) for tag in (W+'hyperlink',W+'instrText')}
    maps=[];edits=[];old_to_new={};seen_refs=set()
    for r in inv['references']:
        name=r.get('target');
        if name is None:continue
        need(name in names,'persistent_reference_unbound_or_alias')
        if r['in_toc_result']:
            need(name in targets and r['kind'] in ('HYPERLINK','PAGEREF'),'persistent_toc_inventory_unresolved');continue
        if not flagged(name):continue
        need(name in targets and r['part']=='/word/document.xml' and r['kind'] in ('ANCHOR','HYPERLINK','PAGEREF','REF')
             and not r.get('display_selection_unresolved'),'persistent_automatic_consumer_unsupported')
        target=targets[name];reject_control_range_intersection(target['node'])
        if name not in old_to_new:
            # The original marker identity, not the title string alone, fixes the mapping.
            new='TFStable_'+digest((name+'\0'+target['paragraph_text_sha256']+'\0'+str(target['section'])+'\0'+str(target['lineage_position'])).encode())[:24]
            need(new.casefold() not in known and new.encode() not in xml,'persistent_new_name_collision');known.add(new.casefold());old_to_new[name]=new
            orig=rawstarts[name].getparent();maps.append(dict(old_anchor=new,new_toc_anchor=name,after_paragraph_xpath=getpath(orig),paragraph_text_sha256=target['paragraph_text_sha256']))
        new=old_to_new[name]
        matches=body.getroottree().xpath(r['node'],namespaces={'w':W[1:-1]});need(len(matches)==1,'persistent_consumer_locator_unresolved');node=matches[0]
        p=direct_p(node,body);need(p not in scope and p not in control_paras,'persistent_consumer_inside_toc');check_visibility(p,styles);reject_control_range_intersection(p)
        if r['kind']=='ANCHOR':
            need(node.tag==W+'hyperlink' and node.get(W+'anchor')==name and set(node.attrib)<={W+'anchor',W+'history'} and all(x.tag==W+'r' for x in node),'persistent_markup_consumer_unresolved')
            tag=W+'hyperlink';old=name;updated=new
        else:
            hits=[f for f in fields if f['begin'] is node];need(len(hits)==1,'persistent_consumer_field_unresolved');f=hits[0]
            need(not f['unsafe'] and not f['children'] and not f['simple_fields'] and len(f['instruction_nodes'])==1 and direct_p(f['end'],body) is p,'persistent_consumer_field_unresolved')
            old=inst(f);need(old==r['instruction'],'persistent_consumer_instruction_unresolved')
            if r['kind']=='REF':
                need(literal_ref_target(old)==name,'persistent_consumer_instruction_unresolved')
                updated=re.sub(r'(?i)(\bREF\s+"?)'+re.escape(name)+r'(?="?\s|"?$)',lambda m:m.group(1)+new,old,count=1)
            else:updated=replace_operand(old,r['kind'],name,new)
            need(updated!=old,'persistent_consumer_operand_unresolved');node=f['instruction_nodes'][0];tag=W+'instrText'
        index=elements_by_tag[tag].index(node);need((tag,index) not in seen_refs,'persistent_consumer_duplicate');seen_refs.add((tag,index))
        edits.append((tag,index,old,updated,r['kind'],name,new))
    return dict(mode=mode,occupied=occupied,xml=xml,maps=maps,edits=edits,inv=inv,control=bool(controls),targets=targets,tables=[E.tostring(x) for x in tables])


def edit_operands(xml,edits):
    wanted={(tag[1:],index):(old,new) for tag,index,old,new,*_ in edits};counts={};active={};spans=[]
    parser=expat.ParserCreate(namespace_separator='}');depth=0
    def start(tag,attrs):
        nonlocal depth
        depth+=1;i=counts.get(tag,0);counts[tag]=i+1
        if (tag,i) not in wanted:return
        lo=parser.CurrentByteIndex;old,new=wanted[tag,i]
        if tag==W[1:]+'hyperlink':
            hi=xml.index(b'>',lo);raw=xml[lo:hi];needle=b'w:anchor="'+old.encode()+b'"';need(raw.count(needle)==1,'persistent_markup_byte_scope_unresolved');at=lo+raw.index(needle)+len(b'w:anchor="');spans.append((at,at+len(old.encode()),old.encode(),new.encode()))
        else:active[depth]=(old,new)
    def end(tag):
        nonlocal depth
        if depth in active:
            old,new=active.pop(depth);hi=parser.CurrentByteIndex;ob=old.encode();lo=hi-len(ob)
            need(xml[lo-1:hi]==b'>'+ob and xml[hi:hi+14]==b'</w:instrText>','persistent_field_byte_scope_unresolved');spans.append((lo,hi,ob,new.encode()))
        depth-=1
    parser.StartElementHandler=start;parser.EndElementHandler=end;parser.Parse(xml,True)
    need(not active and len(spans)==len(edits),'persistent_operand_count_mismatch')
    result=bytearray(xml)
    for lo,hi,old,new in sorted(spans,reverse=True):need(result[lo:hi]==old,'persistent_operand_source_mismatch');result[lo:hi]=new
    # Inverse displacements accommodate repeated exact instructions safely.
    inverse=[];offset=0
    for lo,hi,old,new in sorted(spans):inverse.append((lo+offset,old,new));offset+=len(new)-len(old)
    undo=bytearray(result)
    for lo,old,new in reversed(inverse):need(undo[lo:lo+len(new)]==new,'persistent_operand_inverse_mismatch');undo[lo:lo+len(new)]=old
    need(bytes(undo)==xml,'persistent_operand_inverse_mismatch');return bytes(result)


def stabilize(source,destination,expected_sha256):
    result=dict(protocol='pre_native_persistent_heading_refs_v1',status='hold',native_verified=False,native_refresh_pass=False,submission_ready=False,native_observer_authenticated=False,findings=[])
    temporary=None
    try:
        source=Path(source);need(source.is_file() and not source.is_symlink(),'persistent_source_unresolved');raw=source.read_bytes();need(digest(raw)==expected_sha256,'persistent_source_sha_mismatch')
        before=prove(raw);maps=before['maps'];edits=before['edits'];result.update(source_sha256=expected_sha256,reference_count=len(edits),mapping=maps,toc_content_control=before['control'],ordinary_table_count=len(before['tables']))
        if not maps:result['status']='not_applicable_no_automatic_consumers';return result
        if destination is None:result['status']='automatic_consumers_found';return result
        destination=Path(destination);need(destination.parent.is_dir() and not destination.parent.is_symlink() and not destination.exists() and not destination.is_symlink(),'persistent_destination_collision')
        marked,added=patch_bookmark_bytes(before['xml'],maps,before['occupied']);edited=edit_operands(marked,edits)
        with NamedTemporaryFile(dir=destination.parent,suffix='.docx',delete=False) as t:temporary=Path(t.name)
        with ZipFile(BytesIO(raw)) as z,ZipFile(temporary,'w') as out:
            out.comment=z.comment
            for i in z.infolist():out.writestr(copy(i),edited if i.filename==DOC else z.read(i.filename))
        candidate=temporary.read_bytes();after=prove(candidate)
        need(not after['maps'] and after['mode']==before['mode'],'persistent_postcondition_failed')
        need(after['tables']==before['tables'],'persistent_table_postcondition_changed')
        oldrefs=before['inv']['references'];newrefs=after['inv']['references'];relation={m['new_toc_anchor']:m['old_anchor'] for m in maps}
        need(len(oldrefs)==len(newrefs),'persistent_reference_inventory_changed')
        for r,s in zip(oldrefs,newrefs):
            target=r['target'];expected=relation.get(target,target) if not r['in_toc_result'] else target
            need((r['part'],r['kind'],r['in_toc_result'],expected)==(s['part'],s['kind'],s['in_toc_result'],s['target']),'persistent_reference_binding_changed')
        with ZipFile(BytesIO(raw)) as z,ZipFile(temporary) as out:
            need(out.testzip() is None and z.namelist()==out.namelist() and z.comment==out.comment and all(z.read(n)==out.read(n) for n in z.namelist() if n!=DOC),'persistent_other_package_member_changed')
        need(source.read_bytes()==raw and temporary.read_bytes()==candidate,'persistent_source_changed');os.link(temporary,destination)
        result.update(status='candidate_requires_native_review',candidate_sha256=digest(candidate),candidate_bytes=len(candidate),candidate_crc32=f'{zlib.crc32(candidate):08x}',bookmark_pairs_added=added,changed_package_members=[DOC],exact_inverse_xml=True,ordinary_table_xml_unchanged=True)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError,RuntimeError,BadZipFile,E.XMLSyntaxError,E.XPathError,expat.ExpatError) as exc:
        token=str(exc);result['findings']=[token if re.fullmatch(r'[a-z][a-z0-9_]{0,100}',token) else 'persistent_scope_unresolved']
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('--source-sha256',required=True);g=p.add_mutually_exclusive_group(required=True);g.add_argument('--inventory-only',action='store_true');g.add_argument('--destination',type=Path);a=p.parse_args();r=stabilize(a.source,a.destination,a.source_sha256);print(json.dumps(r,indent=2,ensure_ascii=False));return 2 if r['status']=='hold' else 0
if __name__=='__main__':raise SystemExit(main())
