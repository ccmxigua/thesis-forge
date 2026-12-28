"""Anonymous exact-inactive classifier and non-bypass regression tests."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from copy import copy
from zipfile import ZipFile
from docx import Document
from lxml import etree as E
import pytest

from post_native_bookmark_candidate import check_bookmark_write_scope
from saved_docx_guard import inspect_structure

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
SEC='word/settings.xml';DOC='word/document.xml';PROP='docProps/app.xml'

def fixture(tmp_path, case):
    source=tmp_path/'generated-original.docx'
    d=Document();d.add_paragraph('Anonymous synthetic guard fixture');d.save(source)
    target=tmp_path/f'{case}.docx'
    with ZipFile(source) as a,ZipFile(target,'w') as b:
        for info in a.infolist():
            payload=a.read(info.filename)
            if info.filename==SEC and case in ('off','on','missing','unknown','off_edit','off_formatting','off_hash','off_child','off_text','off_duplicate','off_nested','off_additional_write','off_revision','off_and_perm','off_and_lock','off_docsecurity','off_wrong_namespace','off_unknown_attr'):
                root=E.fromstring(payload)
                attrs={W+'enforcement':{'on':'1','unknown':'invalid'}.get(case,'0')}
                if case=='missing':attrs={}
                if case=='off_edit':attrs[W+'edit']='readOnly'
                if case=='off_formatting':attrs[W+'formatting']='1'
                if case=='off_hash':attrs[W+'hash']='SYNTHETIC-NOT-A-CREDENTIAL'
                if case=='off_unknown_attr':attrs['{urn:synthetic-unknown}flag']='0'
                marker=E.Element(W+'documentProtection',attrs)
                if case=='off_wrong_namespace':marker.tag='{urn:synthetic-unknown}documentProtection'
                if case=='off_child':E.SubElement(marker,W+'foo')
                if case=='off_text':marker.text='synthetic'
                if case=='off_nested':E.SubElement(root,W+'unknown').append(marker)
                else:root.append(marker)
                if case=='off_duplicate':root.append(copy(marker))
                if case=='off_additional_write':E.SubElement(root,W+'writeProtection')
                if case=='off_revision':E.SubElement(root,W+'trackRevisions').set(W+'val','0')
                payload=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
            if info.filename==DOC and case in ('off_and_perm','off_and_lock'):
                root=E.fromstring(payload);p=root.find('.//'+W+'p')
                if case=='off_and_perm':
                    E.SubElement(p,W+'permStart').set(W+'id','12');E.SubElement(p,W+'permEnd').set(W+'id','12')
                else:E.SubElement(p,W+'lock').set(W+'val','sdtLocked')
                payload=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
            if info.filename=='word/styles.xml' and case=='latent_locked':
                root=E.fromstring(payload);node=root.find(W+'latentStyles');assert node is not None;node.set(W+'defLockedState','1')
                payload=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
            if info.filename==PROP and case=='off_docsecurity':
                root=E.fromstring(payload);n=root.xpath('//*[local-name()="DocSecurity"]');assert len(n)==1;n[0].text='4'
                payload=E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
            b.writestr(copy(info),payload)
    return target

@pytest.mark.parametrize('case',['absent','off'])
def test_bookmark_guard_explicit_legal_inactive_only(tmp_path,case):
    p=fixture(tmp_path,case);old=p.read_bytes()
    with ZipFile(p) as z:
        mode=check_bookmark_write_scope(z)
        assert mode == ('explicit_inactive_preserved' if case=='off' else 'marker_free')
        if case=='off':
            with pytest.raises(ValueError,match='document_protection_unresolved'):inspect_structure(z,for_write=True)
    assert p.read_bytes()==old

@pytest.mark.parametrize('case',['on','missing','unknown','off_edit','off_formatting','off_hash','off_child','off_text','off_duplicate','off_nested','off_additional_write','off_revision','off_and_perm','off_and_lock','off_docsecurity','off_wrong_namespace','off_unknown_attr','latent_locked'])
def test_bookmark_guard_does_not_weaken_old_protection(tmp_path,case):
    p=fixture(tmp_path,case);old=p.read_bytes()
    with ZipFile(p) as z:
        with pytest.raises(ValueError):check_bookmark_write_scope(z)
    assert p.read_bytes()==old
