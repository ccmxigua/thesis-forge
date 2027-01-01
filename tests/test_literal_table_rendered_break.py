"""Literal table pagination markers. Synthetic data, no claims of native layout."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import json
import subprocess
import sys

from lxml import etree as E
import pytest
from tests.test_pre_native_persistent_heading_refs import (
    DOC, W, el, modify, ordinary_table, source, stabilize,
)


def fixture(source, case):
    def insert(root):
        table = ordinary_table('Neutral synthetic label')
        para = table.find(W+'tr/'+W+'tc/'+W+'p')
        run = para.find(W+'r')
        lit = run.find(W+'t')
        prop = el('rPr')
        prop.append(el('b', val='0'))
        if case != 'unformatted':
            run.insert(0, prop)
        marker = el('lastRenderedPageBreak')
        run.insert(run.index(lit), marker)
        if case == 'four_markers':
            for other in table.iter(W+'r'):
                if other is not run and other.find(W+'t') is not None:
                    other.insert(0, el('lastRenderedPageBreak'))
            p = el('p')
            r = el('r')
            r.append(el('lastRenderedPageBreak'))
            t = el('t')
            t.text = 'Another visible literal'
            r.append(t)
            p.append(r)
            table.find(W+'tr/'+W+'tc').append(p)
        elif case == 'attribute':
            marker.set(W+'val', '1')
        elif case == 'foreign_attribute':
            marker.set('{urn:example}flag', '1')
        elif case == 'nested':
            marker.append(el('t'))
        elif case == 'raw':
            marker.text = 'hidden payload'
        elif case == 'space':
            marker.text = ' '
        elif case == 'tail':
            marker.tail = 'payload'
        elif case == 'repeated':
            run.insert(1, el('lastRenderedPageBreak'))
        elif case == 'isolated':
            run.remove(lit)
        elif case == 'controls':
            lit.text = '\u00ad\u200b\u2060\u202e\ufeff'
        elif case == 'combining':
            lit.text = ' \u0301\ufe0f\u034f '
        elif case == 'fillers':
            lit.text = '\u115f\u1160\u3164\uffa0\u2800'
        elif case == 'mixed':
            lit.text = 'e\u0301 한글 甲 \U00020000 \U0001f469\u200d\U0001f4bb'
        elif case == 'blank':
            lit.text = '   '
        elif case == 'misplaced':
            run.append(marker)
        elif case == 'after_tab':
            run.insert(1, el('tab'))
        elif case == 'extra_break':
            run.append(el('br', type='page'))
        elif case == 'prefix_text':
            t = el('t')
            t.text = 'Prefix'
            run.insert(1, t)
        elif case == 'hidden':
            prop.append(el('vanish'))
        elif case == 'text_attribute':
            lit.set(W+'fake', '1')
        elif case == 'bad_props':
            run.append(prop)
        elif case == 'foreign_element':
            marker.tag = '{urn:example}lastRenderedPageBreak'
        elif case == 'field':
            run.append(el('fldChar', fldCharType='begin'))
        elif case == 'sibling_field':
            r = el('r')
            r.append(el('instrText'))
            para.append(r)
        elif case == 'bookmark':
            para.append(el('bookmarkStart', id='999', name='Extra'))
        elif case == 'markup':
            link = el('hyperlink', anchor='_Toc1902')
            link.append(run)
            para.append(link)
        elif case == 'paragraph_level':
            para.insert(0, marker)
        elif case not in ('formatted', 'unformatted'):
            raise AssertionError(case)
        root.find(W+'body').insert(0, table)
    return modify(source, source.parent/'literal.docx', insert)


def invoke(src, dest, sha):
    script = Path(__file__).resolve().parents[1]/'scripts'/'pre_native_persistent_heading_refs.py'
    mode = ['--inventory-only'] if dest is None else ['--destination', str(dest)]
    run = subprocess.run([sys.executable, '-B', str(script), str(src),
                          '--source-sha256', sha, *mode],
                         capture_output=True, text=True, timeout=45)
    assert run.returncode in (0, 2), run.stderr
    result = json.loads(run.stdout)
    assert (run.returncode == 2) == (result['status'] == 'hold')
    assert all(result[x] is False for x in (
        'native_verified', 'native_refresh_pass', 'submission_ready',
        'native_observer_authenticated'))
    return result


@pytest.mark.parametrize('case', ['formatted', 'unformatted', 'four_markers', 'mixed'])
def test_source_first_cli_marker_preserved(source, case):
    q = fixture(source, case)
    raw = q.read_bytes()
    digest = sha256(raw).hexdigest()
    out = q.parent/'candidate.docx'
    r = invoke(q, None, digest)
    assert r['status'] == 'automatic_consumers_found', r['findings']
    assert r['ordinary_table_count'] == 1 and r['reference_count'] == 6
    assert not out.exists()
    r = invoke(q, out, digest)
    assert r['status'] == 'candidate_requires_native_review', r
    assert r['ordinary_table_xml_unchanged'] and r['exact_inverse_xml']
    assert raw == q.read_bytes()
    with ZipFile(q) as before, ZipFile(out) as after:
        assert before.namelist() == after.namelist() and after.testzip() is None
        assert [n for n in before.namelist() if before.read(n) != after.read(n)] == [DOC]
        left, right = (z.read(DOC) for z in (before, after))
        assert left.count(b'<w:lastRenderedPageBreak') == (4 if case == 'four_markers' else 1)
        def table(b):
            return b[b.index(b'<w:tbl>'):b.index(b'</w:tbl>')+8]
        assert table(left) == table(right)
        assert [n.text for n in E.fromstring(left).iter(W+'t')] == [
            n.text for n in E.fromstring(right).iter(W+'t')]
    assert invoke(out, None, sha256(out.read_bytes()).hexdigest())['status'] == (
        'not_applicable_no_automatic_consumers')


@pytest.mark.parametrize('case', [
    'attribute', 'foreign_attribute', 'nested', 'raw', 'space', 'tail',
    'controls', 'combining', 'fillers',
    'repeated', 'isolated', 'blank', 'misplaced', 'after_tab', 'extra_break',
    'prefix_text', 'hidden', 'text_attribute', 'bad_props', 'foreign_element',
    'field', 'sibling_field', 'bookmark', 'markup', 'paragraph_level',
])
def test_ambiguous_marker_never_reaches_output(source, case):
    q = fixture(source, case)
    raw = q.read_bytes()
    out = q.parent/'forbidden.docx'
    r = stabilize(q, out, sha256(raw).hexdigest())
    assert r['status'] == 'hold' and r['findings'], r
    assert not r['native_verified'] and not r['submission_ready']
    assert not out.exists() and q.read_bytes() == raw
