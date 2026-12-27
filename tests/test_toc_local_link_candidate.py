"""Only generated DOCX/PDFs. No renderer, browser, or release evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
from hashlib import sha256
from io import BytesIO
import json
import subprocess
import sys
import shutil

from docx import Document
from docx.oxml.ns import qn

from tests.test_native_toc_folio_gate import docfile, field, node
from tests.test_folio_link_control import pair
from folio_link_control import compare
from native_toc_cache_diagnostic import observe

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/toc_local_link_candidate.py"
DOC = "word/document.xml"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def members(p):
    with ZipFile(p) as z:
        return {k:z.read(k) for k in z.namelist()}


def change(p, old, new, name=DOC):
    raw = p.read_bytes()
    with ZipFile(BytesIO(raw)) as source, ZipFile(p, "w") as output:
        for k in source.namelist():
            b = source.read(k)
            if k == name:
                assert b.count(old) == 1
                b = b.replace(old, new)
            output.writestr(k, b)


class LocalQuoteTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src, self.out = (Path(folder.name)/p for p in ("input.docx","candidate.docx"))
        docfile(self.src, page="VII", second="25")

    def call(self, src=None, out=None, expected=None):
        import toc_local_link_candidate as c
        src = src or self.src
        before = src.read_bytes()
        r = c.prepare_candidate(src, out or self.out, expected_sha256=expected or digest(src))
        self.assertEqual(before, src.read_bytes())
        self.assertFalse(any(r[k] for k in ("submission_ready", "native_verified", "interactive_click_verified",
                                            "printed_folios_verified", "whole_refresh_verified")))
        self.assertNotIn(str(src), json.dumps(r))
        self.assertNotIn("Afterword", json.dumps(r))
        return r

    def blocked(self, expected=None):
        result = self.call(expected=expected)
        self.assertEqual(result["status"], "hold", result)
        self.assertTrue(result["findings"])
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.src.parent.iterdir()), [self.src])

    def test_diagnostic_distinguishes_local_hyperlink_from_pageref(self):
        with pair(quoted=True) as (a,b):
            report = compare(a,b,origin="print",body_y_pt=(70,700))
            self.assertEqual(report["status"],"diagnostic_only")
            row = report["rows"][0]
            self.assertFalse(row["automatic"]["title_target_quoted"])
            self.assertFalse(row["automatic"]["quoted"])
            self.assertFalse(row["control"]["title_target_quoted"])
            self.assertTrue(row["control"]["quoted"])
            change(a[0],br"HYPERLINK \l a",br'HYPERLINK \l "a"')
            shutil.copyfile(a[0],a[4])
            a[1] = digest(a[0])
            hit = compare(a,b,origin="print",body_y_pt=(70,700))["rows"][0]["automatic"]
            self.assertTrue(hit["title_target_quoted"])
            self.assertFalse(hit["quoted"])
            self.assertIsNone(hit["editor_clicks"])

    def test_candidate_changes_only_operand_quotes_and_pins_source(self):
        before = members(self.src)
        r = self.call()
        self.assertEqual(r["status"], "candidate_requires_native_review",r)
        self.assertEqual(r["changed_rows"], [1,2])
        self.assertEqual(r["source_sha256"], digest(self.src))
        self.assertEqual(r["candidate_sha256"], digest(self.out))
        expected = before[DOC].replace(br'HYPERLINK \l a', br'HYPERLINK \l "a"')
        expected = expected.replace(br'HYPERLINK \l b', br'HYPERLINK \l "b"')
        self.assertEqual(members(self.out), {**before, DOC:expected})
        rows = observe(self.out,digest(self.out))["rows"]
        self.assertEqual([x["cached_folio"] for x in rows], ["VII","25"])
        self.assertEqual([x["pageref"] for x in rows], [r"PAGEREF a \h",r"PAGEREF b \h"])
        self.assertTrue(all(x["title_target_quoted"] for x in rows))
        other = self.src.with_name("next.docx")
        self.assertEqual(self.call(self.out,other)["status"], "unchanged")
        self.assertFalse(other.exists())

    def test_mixed_quoted_rows_and_unrelated_external_text_are_preserved(self):
        d = Document(self.src)
        field(d.add_paragraph(), ' HYPERLINK "https://example.invalid/" ', "External")
        field(d.add_paragraph(), r' HYPERLINK \l b ', "Local")
        d.save(self.src)
        change(self.src, br'HYPERLINK \l b</', br'HYPERLINK \l "b"</')
        old = members(self.src)
        result = self.call()
        self.assertEqual(result["changed_rows"],[1],result)
        self.assertEqual(members(self.out),{**old,DOC:old[DOC].replace(br'HYPERLINK \l a',br'HYPERLINK \l "a"')})

    def test_real_cli_and_packaged_entry(self):
        proc = subprocess.run([sys.executable,"-B",str(SCRIPT),str(self.src),str(self.out),
                               "--source-sha256",digest(self.src)],capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["candidate_sha256"],digest(self.out))
        policy = json.loads((ROOT/"skill-package.json").read_bytes())
        self.assertEqual(policy["entrypoints"]["toc_local_link_candidate"],SCRIPT.relative_to(ROOT).as_posix())
        self.assertIn(policy["entrypoints"]["toc_local_link_candidate"],policy["include"])

    def test_wrong_input_hash(self):
        self.blocked("0"*64)

    def test_unrelated_or_ambiguous_fields_hold_all_rows(self):
        for old,new in [(br'HYPERLINK \l b',br'HYPERLINK \l a'),
                        (br'PAGEREF b \h',br'PAGEREF a \h'),
                        (br'HYPERLINK \l b',br'HYPERLINK "https://example.invalid" \l b'),
                        (br'HYPERLINK \l b',br'HYPERLINK \l b \p'),
                        (br'HYPERLINK \l b',br'HYPERLINK \l b</w:instrText></w:r><w:r><w:instrText> '),
                        (br'PAGEREF b \h',br'PAGEREF b \h \* Unsupported')]:
            with self.subTest(new=new):
                docfile(self.src,second="25")
                change(self.src,old,new)
                self.blocked()

    def test_hold_for_protection_tracking_and_locks(self):
        for key,attrs in [('documentProtection',{'enforcement':'0'}),('documentProtection',{'enforcement':'1'}),
                          ('trackRevisions',{'val':'false'}),('trackRevisions',{}),('writeProtection',{})]:
            with self.subTest(key=key,attrs=attrs):
                docfile(self.src)
                d=Document(self.src)
                d.settings.element.append(node(key,**attrs))
                d.save(self.src)
                self.blocked()
        for key in ('fldLock','dirty'):
            docfile(self.src)
            d=Document(self.src)
            list(d._element.body.iter(qn('w:fldChar')))[2].set(qn('w:'+key),'1')
            d.save(self.src)
            self.blocked()

    def test_ambiguous_bookmark_and_unproved_title_hold(self):
        for tag in ("partial","duplicate","stale","hidden"):
            with self.subTest(tag=tag):
                docfile(self.src)
                d=Document(self.src)
                p=d.paragraphs[-1]
                if tag=="partial":
                    p._p.insert(1,node("r"))
                    p._p[1].append(node("t"))
                    p._p[1][0].text="out"
                elif tag=="duplicate":
                    p._p.insert(1,node("bookmarkStart",id="8",name="A"))
                    p._p.append(node("bookmarkEnd",id="8"))
                elif tag=="hidden":
                    p.runs[0].font.hidden=True
                else:
                    p.runs[0].text="Not in the original TOC"
                d.save(self.src)
                self.blocked()

    def test_hidden_inherited_target_style_holds(self):
        from docx.enum.style import WD_STYLE_TYPE
        d = Document(self.src)
        parent = d.styles.add_style("Invisible Parent", WD_STYLE_TYPE.CHARACTER)
        parent.font.hidden = True
        child = d.styles.add_style("Inherited", WD_STYLE_TYPE.CHARACTER)
        child.base_style = parent
        d.paragraphs[-1].runs[0].style = child
        d.save(self.src)
        self.blocked()

    def test_undeclared_heading_style_holds(self):
        d = Document(self.src)
        d.paragraphs[-1].runs[0]._r.get_or_add_rPr().append(node("rStyle", val="Unknown"))
        d.save(self.src)
        self.blocked()

    def test_locked_or_mapped_block_around_directory_holds(self):
        for key in ("dataBinding", "lock"):
            with self.subTest(key=key):
                docfile(self.src, second="25")
                d = Document(self.src)
                body = d._element.body
                rows = list(body)[1:4]
                wrapper, props, content = node("sdt"), node("sdtPr"), node("sdtContent")
                props.append(node(key, val="sdtContentLocked") if key == "lock" else node(key))
                wrapper.extend((props, content))
                body.insert(1, wrapper)
                content.extend(rows)
                d.save(self.src)
                self.blocked()

    def test_control_binding_outside_the_directory_is_preserved(self):
        d = Document(self.src)
        item = d.add_paragraph("Unrelated content")
        wrapper, props, content = node("sdt"), node("sdtPr"), node("sdtContent")
        props.append(node("lock", val="contentLocked"))
        wrapper.extend((props, content))
        item._p.addprevious(wrapper)
        content.append(item._p)
        d.save(self.src)
        self.assertEqual(self.call()["status"], "candidate_requires_native_review")
        self.assertIn(b'<w:lock w:val="contentLocked"/>', members(self.out)[DOC])

    def test_no_toc_or_loose_ordinary_link_is_never_edited(self):
        d=Document()
        field(d.add_paragraph(),r"HYPERLINK \l a","Never rewrite me")
        d.save(self.src)
        self.blocked()

    def test_no_clobber_no_symlink_and_publication_error(self):
        self.out.write_bytes(b"keep")
        self.assertEqual(self.call()["status"],"hold")
        self.assertEqual(self.out.read_bytes(),b"keep")
        self.out.unlink()
        self.out.symlink_to(self.src)
        self.assertEqual(self.call()["status"],"hold")
        self.assertTrue(self.out.is_symlink())
        self.out.unlink()
        link=self.src.with_name("link.docx")
        link.symlink_to(self.src)
        self.assertEqual(self.call(link)["status"],"hold")
        link.unlink()
        with patch('os.link',side_effect=FileExistsError("competing writer")):
            self.blocked()
