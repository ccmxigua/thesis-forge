"""Exercise color rules through the same formatter used by the thesis pipeline."""
from pathlib import Path
import subprocess
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor
from lxml import etree

from tests.toc_pipeline_fixture import digest, review_args

ROOT = Path(__file__).resolve().parents[1]
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'


def _element(parent, name, **attributes):
    child = OxmlElement(name)
    for key, value in attributes.items():
        child.set(qn(key.replace('_', ':', 1)), value)
    parent.append(child)
    return child


def _color(run, rgb, **theme):
    run.font.color.rgb = RGBColor.from_string(rgb)
    node = run._r.rPr.find(W + 'color')
    for key, value in theme.items():
        node.set(W + key, value)
    return run


def _field_open(paragraph, instruction):
    _element(paragraph.add_run()._r, 'w:fldChar', w_fldCharType='begin')
    instr = _element(paragraph.add_run()._r, 'w:instrText')
    instr.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
    instr.text = instruction
    _element(paragraph.add_run()._r, 'w:fldChar', w_fldCharType='separate')


def _field_close(paragraph):
    _element(paragraph.add_run()._r, 'w:fldChar', w_fldCharType='end')


def _link(paragraph, text, anchor):
    link = _element(paragraph._p, 'w:hyperlink', w_anchor=anchor)
    run = _element(link, 'w:r')
    _element(_element(run, 'w:rPr'), 'w:rStyle', w_val='Hyperlink')
    _element(run, 'w:t').text = text


def synthetic_document(root, *, include_equation=False):
    doc = Document()
    doc.styles['Normal'].font.color.rgb = RGBColor.from_string('783181')
    doc.styles['Heading 1'].font.color.rgb = RGBColor.from_string('A52233')
    doc.styles.add_style('Hyperlink', WD_STYLE_TYPE.CHARACTER).font.color.rgb = RGBColor.from_string('0563C1')
    for name in ('TOC 1', 'Bibliography', 'Equation Block', 'Allowed Accent'):
        doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    doc.styles['TOC 1'].font.color.rgb = RGBColor.from_string('256031')
    doc.styles['Allowed Accent'].font.color.rgb = RGBColor.from_string('298148')

    toc = doc.add_paragraph(style='TOC 1')
    _field_open(toc, ' TOC \\o "1-1" \\h ')
    _link(toc, 'TOC_CACHE_BLUE', 'SyntheticChapter')
    toc.add_run('\t1')
    _field_close(toc)
    heading = doc.add_heading('第一章 SYNTH_HEADING', 1)
    start = _element(heading._p, 'w:bookmarkStart', w_id='1', w_name='SyntheticChapter')
    heading.runs[0]._r.addprevious(start)
    _element(heading._p, 'w:bookmarkEnd', w_id='1')

    direct = _color(doc.add_paragraph().add_run('DIRECT_RED'), 'BC2438')
    direct.italic = True
    _color(doc.add_paragraph().add_run('THEME_TINT'), '000000', themeColor='accent2', themeTint='87')
    doc.add_paragraph('INHERITED_PURPLE')
    _link(doc.add_paragraph(), 'BODY_LINK_BLUE', 'SyntheticChapter')
    p = doc.add_paragraph()
    _field_open(p, ' REF SyntheticChapter \\h \\* CHARFORMAT ')
    _color(p.add_run('DYNAMIC_REF'), '275F91')
    _field_close(p)
    p = doc.add_paragraph('BODY_BEFORE_REVISION ')
    insertion = _element(p._p, 'w:ins', w_id='3', w_author='Synthetic')
    insertion.append(_color(p.add_run('TRACKED_COLOR'), 'E36617')._r)
    doc.add_comment(direct, text='UNCHANGED_COMMENT', author='Synthetic')
    for node in doc.part._comments_part.element.iter(W + 'r'):
        if node.find(W + 't') is not None:
            _element(_element(node, 'w:rPr'), 'w:color', w_val='933355')

    from PIL import Image, ImageDraw
    from docx.shared import Inches
    chart = root / 'synthetic-chart.png'
    picture = Image.new('RGB', (72, 33), 'white')
    ImageDraw.Draw(picture).rectangle((4, 4, 41, 29), fill='#146CD6')
    picture.save(chart)
    doc.add_picture(str(chart), width=Inches(1))
    p = doc.add_paragraph('图1.1 SYNTH_FIGURE_CAPTION', 'Caption')
    _color(p.runs[0], '983266')
    p = doc.add_paragraph('表1.1 SYNTH_TABLE_CAPTION', 'Caption')
    _color(p.runs[0], '943255')
    cell = doc.add_table(rows=1, cols=1).cell(0, 0)
    _color(cell.paragraphs[0].add_run('SYNTH_TABLE_CELL'), 'AA6622')
    doc.add_paragraph('ALLOWED_GREEN', 'Allowed Accent')

    if include_equation:
        equation = doc.add_paragraph(style='Equation Block')
        math = _element(equation._p, 'm:oMath')
        _element(_element(math, 'm:r'), 'm:t').text = 'x=1'
        _color(equation.add_run('\t(9.1)'), '983236')

    doc.add_paragraph('参考文献', 'Heading 1')
    _color(doc.add_paragraph('[1] SYNTH_BIBLIOGRAPHY', 'Bibliography').runs[0], '214191')
    _color(doc.sections[0].header.paragraphs[0].add_run('SYNTH_HEADER'), '723631')
    _color(doc.sections[0].footer.paragraphs[0].add_run('SYNTH_FOOTER'), '894622')
    return doc


def run_formatter(root, *, color_rules, include_equation=False, auto_map=False,
                  shared_toc_style=False):
    root.mkdir(parents=True, exist_ok=True)
    doc = synthetic_document(root, include_equation=include_equation)
    if shared_toc_style:
        doc.add_paragraph('OUTSIDE_TOC_KEEP_GREEN', style='TOC 1')
    mappings = {
        'body_text': 'Normal', 'heading_1': 'Heading 1', 'toc': 'TOC 1',
        'figure_caption': 'Caption', 'table_caption': 'Caption', 'table_text': 'Normal',
        'bibliography_entry': 'Bibliography',
        'header': 'Header', 'footer': 'Footer',
    }
    if include_equation:
        mappings['equation'] = 'Equation Block'
    roles = {role: {'font': {'color': '000000'} if color_rules else {'size_pt': 12}} for role in mappings}
    args, source, _, output, audits = review_args(root, doc, roles, mappings)
    if auto_map:
        mapping = args[args.index('--style-map') + 1]
        subprocess.run([args[0], str(ROOT / 'scripts/analyze_template_styles.py'),
                        str(source), '--out', mapping], check=True, capture_output=True)
    # The full emitter reopens the file after writing and emits bound audits.
    before = digest(source)
    result = subprocess.run(args, text=True, capture_output=True, timeout=120)
    assert result.returncode == 0, result.stdout[-5500:] + result.stderr
    assert digest(source) == before
    return source, output, audits


def _members(path):
    with ZipFile(path) as doc:
        return {name: doc.read(name) for name in doc.namelist() if name.startswith('word/')}


def _xml_run(members, text, part='document'):
    root = etree.fromstring(members['word/' + part + '.xml'])
    return next(run for run in root.iter(W + 'r') if ''.join(t.text or '' for t in run.findall(W + 't')) == text)


def test_authorized_text_is_black_and_other_content_is_preserved(tmp_path):
    source, output, _ = run_formatter(tmp_path / 'fixed', color_rules=True, auto_map=True)
    before, after = _members(source), _members(output)
    for text, part in (
        ('DIRECT_RED', 'document'), ('THEME_TINT', 'document'), ('INHERITED_PURPLE', 'document'),
        ('BODY_LINK_BLUE', 'document'), ('DYNAMIC_REF', 'document'), ('第一章 SYNTH_HEADING', 'document'),
        ('TOC_CACHE_BLUE', 'document'), ('图1.1 SYNTH_FIGURE_CAPTION', 'document'),
        ('表1.1 SYNTH_TABLE_CAPTION', 'document'), ('SYNTH_TABLE_CELL', 'document'),
        ('[1] SYNTH_BIBLIOGRAPHY', 'document'), ('SYNTH_HEADER', 'header1'),
        ('SYNTH_FOOTER', 'footer1'),
    ):
        node = _xml_run(after, text, part).find(W + 'rPr/' + W + 'color')
        assert node is not None and dict(node.attrib) == {W + 'val': '000000'}, text
    assert _xml_run(after, 'DIRECT_RED').find(W + 'rPr/' + W + 'i') is not None
    assert _xml_run(after, 'BODY_LINK_BLUE').getparent().get(W + 'anchor') == 'SyntheticChapter'
    assert _xml_run(after, 'TOC_CACHE_BLUE').getparent().get(W + 'anchor') == 'SyntheticChapter'
    styles = etree.fromstring(after['word/styles.xml'])
    level = next(node for node in styles.findall(W + 'style') if node.get(W + 'styleId') == 'TOC1')
    assert level.get(W + 'customStyle') == '0'
    assert dict(level.find(W + 'rPr/' + W + 'color').attrib) == {W + 'val': '000000'}
    assert str(Document(output).styles['Hyperlink'].font.color.rgb) == '0563C1'
    assert _xml_run(after, 'TRACKED_COLOR').find(W + 'rPr/' + W + 'color').get(W + 'val') == 'E36617'
    assert Document(output).styles['Heading 1'].font.color.rgb == RGBColor.from_string('A52233')
    assert _xml_run(after, 'UNCHANGED_COMMENT', 'comments').find(W + 'rPr/' + W + 'color').get(W + 'val') == '933355'
    assert Document(output).styles['Allowed Accent'].font.color.rgb == RGBColor.from_string('298148')
    before_xml, after_xml = (etree.fromstring(m['word/document.xml']) for m in (before, after))
    for tag in (W + 'instrText', W + 'fldChar', W + 'bookmarkStart', W + 'bookmarkEnd'):
        wanted = [(node.text, dict(node.attrib)) for node in before_xml.iter(tag)]
        actual = [(node.text, dict(node.attrib)) for node in after_xml.iter(tag)]
        if tag == W + 'fldChar':
            # TOC dirty flags are a normal formatter output, not field replacement.
            actual = [(text, {k: v for k, v in attrs.items() if k != W + 'dirty'}) for text, attrs in actual]
        assert actual == wanted
    assert {name: data for name, data in after.items() if name.startswith('word/media/')} == {
        name: data for name, data in before.items() if name.startswith('word/media/')
    }


def test_missing_color_authority_preserves_original_colors(tmp_path):
    _, output, _ = run_formatter(tmp_path / 'unchanged', color_rules=False)
    members = _members(output)
    assert _xml_run(members, 'DIRECT_RED').find(W + 'rPr/' + W + 'color').get(W + 'val') == 'BC2438'
    assert _xml_run(members, 'THEME_TINT').find(W + 'rPr/' + W + 'color').get(W + 'themeTint') == '87'
    assert _xml_run(members, 'BODY_LINK_BLUE').find(W + 'rPr/' + W + 'rStyle').get(W + 'val') == 'Hyperlink'
    assert str(Document(output).styles['TOC 1'].font.color.rgb) == '256031'


def test_written_color_preserves_toc_style_with_non_toc_consumers(tmp_path):
    import json

    _, output, audits = run_formatter(tmp_path / 'shared', color_rules=True, shared_toc_style=True)
    assert str(Document(output).styles['TOC 1'].font.color.rgb) == '256031'
    assert _xml_run(_members(output), 'OUTSIDE_TOC_KEEP_GREEN').find(W + 'rPr/' + W + 'color') is None
    report = json.loads((audits / 'toc-style-application.json').read_text())
    assert report['status'] == 'unhandled_preserved'
    assert 'shared use' in str(report['findings'])


def test_editable_display_number_and_field_instruction_without_rewriting_math(tmp_path):
    from apply_format_spec import apply_direct_format

    doc = synthetic_document(tmp_path, include_equation=True)
    equation = next(p for p in doc.paragraphs if p.style.name == 'Equation Block')
    math = next(equation._p.iter(M + 'oMath'))
    original_math = etree.tostring(math, method='c14n')
    _field_open(equation, ' SEQ SyntheticEquation \\r 1 \\* CHARFORMAT ')
    _color(equation.add_run('1'), 'A53D11', themeColor='accent1', themeShade='80')
    _field_close(equation)
    apply_direct_format(equation, {'font': {'color': '000000'}}, role='equation')
    assert etree.tostring(math, method='c14n') == original_math
    assert str(equation.runs[0].font.color.rgb) == '000000'
    instr = next(equation._p.iter(W + 'instrText'))
    assert instr.text == ' SEQ SyntheticEquation \\r 1 \\* CHARFORMAT '
    assert instr.getparent().find(W + 'rPr/' + W + 'color').get(W + 'val') == '000000'
    assert len(list(equation._p.iter(W + 'fldChar'))) == 3


def test_only_affirmative_text_color_sources_grant_color():
    from requirements_engine import parse_properties
    from toc_style_contract import parse_toc_properties

    assert parse_properties('正文文字颜色应为纯黑色。')['font']['color'] == '000000'
    assert parse_toc_properties('文字颜色为黑色')['font']['color'] == '000000'
    for text in ('表格线条为黑色', '图表文字颜色可用黑色', '正文文字颜色为黑色或红色',
                 '不要求文字颜色为黑色', '如有彩色附图，标题文字颜色为黑色'):
        assert 'color' not in parse_properties(text).get('font', {}), text
