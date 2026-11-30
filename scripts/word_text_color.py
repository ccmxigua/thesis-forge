"""Scoped fixed-RGB color for editable Word text and field instructions."""
from __future__ import annotations

import re

from docx.oxml.ns import qn


BLACK_TEXT_DECLARATION = (
    r'(?:文字颜色|文本颜色|字体颜色|字色)\s*'
    r'(?:(?:均|一律|统一)\s*)?(?:为|须为|应为|必须为|使用|采用)\s*(?:纯)?黑色'
)
_COLOR = qn('w:color')
_VALUE = qn('w:val')
_THEME = tuple(qn('w:' + name) for name in ('themeColor', 'themeTint', 'themeShade'))
_PROTECTED = {qn('w:' + name) for name in (
    'ins', 'del', 'moveFrom', 'moveTo', 'txbxContent', 'drawing', 'pict',
    'object', 'comment', 'rPrChange',
)} | {qn('m:oMath'), qn('m:oMathPara')}
_TEXT = {qn('w:t'), qn('w:instrText')}
_RGB = re.compile(r'[0-9A-F]{6}', re.I)


def set_fixed_rgb(properties, value: str) -> None:
    color = properties.get_or_add_color()
    color.set(_VALUE, value)
    for attr in _THEME:
        color.attrib.pop(attr, None)


def set_editable_run_rgb(run, value: str) -> None:
    # A Word field with CHARFORMAT uses its instruction run as a source.
    # Control-only runs, revision history and nested objects own no text here.
    if any(child.tag in _TEXT for child in run) and not any(
            parent.tag in _PROTECTED for parent in run.iterancestors()):
        set_fixed_rgb(run.get_or_add_rPr(), value)


def first_fixed_rgb(layers) -> str | None:
    """Read the first declared color. A theme or auto value is unresolved RGB."""
    for properties in layers:
        if properties is None:
            continue
        color = properties.find(_COLOR)
        if color is not None:
            value = color.get(_VALUE, '')
            if any(attr in color.attrib for attr in _THEME) or not _RGB.fullmatch(value):
                return None
            return value.upper()
    return None
