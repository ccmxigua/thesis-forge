"""Exact cache span checks include a Word-style BOM and old text outside the field."""
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.sax.saxutils import escape
from zipfile import ZipFile

from docx import Document

from tests.test_section_header_write_scope import make_inputs, parts
from word_web_header_candidate import W, cache, parse, Q
from word_web_section_header_cache_refresh import refresh_existing_cache
from bookmark_ref_header_cache import changed_cache

BOM = b'\xef\xbb\xbf'
DECL = b'<?xml version="1.0" encoding="utf-8" standalone="yes"?>'
CANDIDATES = ("split", "refresh", "ref")


def header(operation, values, *, simple=False, prefix="q", pre=b"", attr=""):
    operand = " REF StableHeading4 " if operation == "ref" else " STYLEREF 1 "
    runs = "".join(f"<q:r><q:t{attr}>{s}</q:t></q:r>" for s in values)
    if simple:
        field = f"<q:fldSimple q:instr='{operand}'>{runs}</q:fldSimple>"
    else:
        def ctrl(which):
            return f"<q:r><q:fldChar q:fldCharType='{which}' /></q:r>"
        field = (ctrl("begin") + "<q:r><q:instrText xml:space='preserve'>" + operand +
                 "</q:instrText></q:r>" + ctrl("separate") + runs + ctrl("end"))
    xml = f'<q:hdr xmlns:q="{W}"><q:p>{field}</q:p></q:hdr>'
    return BOM + DECL + pre + xml.replace("q:", prefix + ":").replace("xmlns:q=", "xmlns:" + prefix + "=").encode()


def apply(operation, raw, title, styles):
    if operation == "ref":
        return changed_cache(raw, title)
    if operation == "refresh":
        return refresh_existing_cache(raw, title, styles)[0]
    return cache(raw, title, styles)


class HeaderCacheBytes(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.styles = Document().styles

    def test_only_bound_text_changes(self):
        for op in CANDIDATES:
            for simple in (False, True):
                for prefix in ("w", "another"):
                    for new in ("Second heading REV", "第十五章 & 结果 <修订>"):
                        with self.subTest(op=op, simple=simple, prefix=prefix, new=new):
                            other = b"<!-- >Second heading< should not change -->\r\n"
                            a = header(op, ["Second heading"], simple=simple, pre=other, prefix=prefix)
                            b = header(op, [escape(new)], simple=simple, pre=other, prefix=prefix)
                            self.assertEqual(apply(op, a, new, self.styles), b)

    def test_new_escaped_text_and_existing_entities(self):
        for op in CANDIDATES:
            with self.subTest(op=op):
                src = header(op, ["Old &amp; value"], attr=" xml:space='preserve'")
                title = "修订 & A < B > C"
                self.assertEqual(apply(op, src, title, self.styles),
                                 src.replace(b'Old &amp; value', escape(title).encode()))

    def test_unchanged_does_not_reencode_part(self):
        a = header("refresh", ["A&#38;B"])
        self.assertEqual(apply("refresh", a, "A&B", self.styles), a)

    def test_duplicate_runs_and_namespace_lookalikes_do_not_shift_the_target(self):
        for simple in (False, True):
            with self.subTest(simple=simple):
                a = header("refresh", ["old", "old"], simple=simple)
                a = a.replace(b'<q:p>', b'<q:p><q:pPr><other:t xmlns:other="urn:test">old</other:t></q:pPr>')
                if simple:
                    want = a.replace(b'>old</q:t></q:r></q:fldSimple>', b'>old REV</q:t></q:r></q:fldSimple>')
                else:
                    want = a.replace(b'>old</q:t></q:r><q:r><q:fldChar', b'>old REV</q:t></q:r><q:r><q:fldChar')
                self.assertNotEqual(a, want)
                self.assertEqual(apply("refresh", a, "oldold REV", self.styles), want)

    def test_insert_at_run_boundary_preserves_significant_space(self):
        for attr in ("", " xml:space='default'", ' xml:space="preserve"'):
            with self.subTest(attr=attr):
                a = header("refresh", ["Alpha", "Beta"], attr=attr)
                b = apply("refresh", a, "Alpha Beta", self.styles)
                runs = list(parse(b).iter(Q("t")))
                self.assertEqual([n.text for n in runs], ["Alpha ", "Beta"])
                self.assertEqual(runs[0].get("{http://www.w3.org/XML/1998/namespace}space"), "preserve")
                self.assertTrue(b.startswith(BOM + DECL))
                self.assertEqual(b[b.index(b'</q:t>'):], a[a.index(b'</q:t>'):])

    def test_mixed_result_payload_holds(self):
        for op in CANDIDATES:
            with self.subTest(op=op):
                a = header(op, ["old<!--internal-->remainder"])
                with self.assertRaises(ValueError):
                    apply(op, a, "new", self.styles)

    def test_utf16_and_ascii_documents(self):
        for codec, signature, encoding in (
            ("utf-16-le", b"\xff\xfe", "UTF-16"),
            ("utf-16-be", b"\xfe\xff", "UTF-16"),
            ("ascii", b"", "US-ASCII"),
        ):
            with self.subTest(codec=codec):
                raw = header("refresh", ["Old"])[len(BOM):].decode().replace('encoding="utf-8"', f'encoding="{encoding}"')
                expected = raw.replace(">Old<", ">章名 &amp; 测试<")
                a = signature + raw.encode(codec)
                b = signature + expected.encode(codec, errors="xmlcharrefreplace")
                self.assertEqual(apply("refresh", a, "章名 & 测试", self.styles), b)

    def test_quoted_greater_than_character_and_empty_first_run(self):
        a = header("refresh", ["Old"], attr=' xml:space="preserve" data="x>y"')
        self.assertEqual(apply("refresh", a, "New", self.styles), a.replace(b">Old<", b">New<"))
        first = header("ref", ["", "old"]).replace(b"<q:t></q:t>", b"<q:t/>")
        b = apply("ref", first, "New", self.styles)
        self.assertEqual(b, first.replace(b"<q:t/>", b"<q:t>New</q:t>").replace(b">old<", b"><"))

    def test_unbound_markup_and_unrelated_edits_stop(self):
        from header_cache_xml import replace_header_cache
        a = header("refresh", ["Old"])
        x = parse(a)
        target = next(x.iter(Q("t")))
        target.text = "New"
        x.set("unexpected", "change")
        with self.assertRaisesRegex(ValueError, "header_cache_scope_unresolved"):
            replace_header_cache(a, x, [target])
        with self.assertRaisesRegex(ValueError, "header_cache_binding_unresolved"):
            replace_header_cache(a, x, [target, target])
        with self.assertRaisesRegex(ValueError, "header_cache_binding_unresolved"):
            replace_header_cache(a, x, [next(parse(a).iter(Q("t")))])
        with self.assertRaisesRegex(ValueError, "header_cache_markup_unsupported"):
            apply("refresh", header("refresh", ["<![CDATA[Old]]>"]), "New", self.styles)

    def test_zip_level_comment_stays_out_of_scope(self):
        for op in CANDIDATES:
            with self.subTest(op=op), TemporaryDirectory() as td:
                root = Path(td)
                src, writer = make_inputs(root, op)
                dst = root / "archive.docx"
                with ZipFile(src, "a") as a:
                    a.comment = b"synthetic annotation"
                before = src.read_bytes()
                record = writer(src, dst)
                self.assertTrue(dst.exists(), record)
                self.assertEqual(src.read_bytes(), before)
                with ZipFile(dst) as z:
                    self.assertEqual(z.comment, b"synthetic annotation")

    def test_real_writer_preserves_non_results_and_rejects_mixed_text(self):
        for op in ("refresh", "ref"):
            with TemporaryDirectory() as td:
                src, writer = make_inputs(Path(td), op)
                part, _ = parts(src)
                for mixed in (False, True):
                    with self.subTest(op=op, mixed=mixed), TemporaryDirectory() as d:
                        work = Path(d)
                        a, b = work/"saved.docx", work/"new.docx"
                        raw = header(op, ["Second heading" + ("<!--unbound-->note" if mixed else "")])
                        with ZipFile(src) as base, ZipFile(a, "x") as z:
                            for member in base.infolist():
                                z.writestr(copy(member), raw if member.filename == part else base.read(member))
                        old = a.read_bytes()
                        result = writer(a, b)
                        self.assertEqual(old, a.read_bytes())
                        self.assertFalse(result["native_verified"] or result["submission_ready"])
                        if mixed:
                            self.assertEqual(result["status"], "hold")
                            self.assertEqual(set(work.iterdir()), {a})
                        else:
                            self.assertEqual(result["status"], "candidate_requires_native_review", result)
                            with ZipFile(a) as original, ZipFile(b) as changed:
                                self.assertEqual(changed.namelist(), original.namelist())
                                self.assertEqual([m for m in original.namelist()
                                                  if original.read(m) != changed.read(m)], [part])
                                self.assertEqual(changed.read(part), raw.replace(
                                    b'>Second heading<', b'>Second heading revised<'))
