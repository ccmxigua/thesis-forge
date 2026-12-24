"""Strict release identity versus conservative pre-mutation TOC classification."""
from copy import deepcopy
from pathlib import Path
import unittest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from toc_refresh import toc_style_definitions,toc_style_kind,toc_result_paragraphs


def style(doc,name,style_id=None,base=None):
    s=doc.styles.add_style(name,WD_STYLE_TYPE.PARAGRAPH)
    if style_id:s.element.set(qn("w:styleId"),style_id)
    if base is not None:s.base_style=base
    return s


class TocStyleIdentityBoundaries(unittest.TestCase):
    def test_unrelated_duplicate_both_complete_non_toc(self):
        d=Document();a=style(d,"Cover Date","CoverDate",d.styles["Normal"])
        style(d,"CoverDate","CoverDate",d.styles["Body Text"])
        d.add_paragraph("Anonymous date",a)
        defs=toc_style_definitions(d.styles.element)
        self.assertIsNone(toc_style_kind("CoverDate",defs))
        self.assertFalse(toc_result_paragraphs(d))

    def test_equivalent_duplicate_heading_only_cache_classification(self):
        d=Document();style(d,"TOCHeading","TOCHeading")
        d.add_paragraph("CONTENTS","TOCHeading")
        with self.assertRaisesRegex(ValueError,"toc_style_definition_ambiguous"):
            toc_style_definitions(d.styles.element)
        with self.assertWarnsRegex(RuntimeWarning,"toc_cache_equivalent_heading_duplicate"):
            self.assertFalse(toc_result_paragraphs(d))

    def test_related_duplicate_id_name_and_dependency_rejected(self):
        for variant in ("duplicate_row_id","duplicate_name","ancestor","missing","cycle"):
            with self.subTest(variant=variant):
                d=Document()
                a=style(d,"Opaque first","Opaque")
                b=style(d,"Opaque second","Opaque")
                if variant=="duplicate_row_id":
                    a.element.find(qn("w:name")).set(qn("w:val"),"Contents 1")
                    b.element.find(qn("w:name")).set(qn("w:val"),"Contents 1")
                elif variant=="duplicate_name":
                    b.element.set(qn("w:styleId"),"OpaqueTwo")
                    a.element.find(qn("w:name")).set(qn("w:val"),"Contents 1")
                    b.element.find(qn("w:name")).set(qn("w:val"),"Contents 1")
                elif variant=="ancestor":
                    style(d,"Contents 1",base=a)
                elif variant=="missing":
                    b.base_style=d.styles["Normal"]
                    b.element.find(qn("w:basedOn")).set(qn("w:val"),"UnknownParent")
                elif variant=="cycle":
                    a.base_style=b
                for action in (lambda:toc_style_definitions(d.styles.element),
                               lambda:toc_result_paragraphs(d)):
                    with self.assertRaisesRegex(ValueError,"toc_style_(definition_ambiguous|inheritance_cycle|inheritance_missing)"):
                        action()

    def test_distinct_id_duplicate_row_name_preserve_only_unique_complete_cache(self):
        from tests.test_toc_refresh_pipeline import field
        from docx.shared import Pt
        for variant in ("only_complete_cache","two_cache_refs","outside_ref","header_ref","derived",
                        "incomplete_field","mixed_display","same_id","unknown_base"):
            with self.subTest(variant=variant):
                d=Document();d.add_heading("Chapter one",1);d.add_paragraph("Anonymous body")
                a=style(d,"toc 1","toc1",d.styles["Normal"])
                p=d.add_paragraph(style=a);field(p,' TOC \\o "1-1" ',"Chapter one\t1",False)
                for run in p.runs:run.font.size=Pt(14)
                b=style(d,"TOC 1","TOC1")
                if variant=="two_cache_refs":
                    q=d.add_paragraph(style=b);field(q,' TOC \\o "1-1" ',"Other\t2",False)
                elif variant=="outside_ref":d.add_paragraph("Outside",b)
                elif variant=="header_ref":d.sections[0].header.paragraphs[0].style=b
                elif variant=="derived":style(d,"Derived",base=b)
                elif variant=="incomplete_field":
                    last=[n for n in p._p.iter(qn("w:fldChar")) if n.get(qn("w:fldCharType"))=="end"][0]
                    last.getparent().remove(last)
                elif variant=="mixed_display":p.add_run("Outside")
                elif variant=="same_id":b.element.set(qn("w:styleId"),"toc1")
                elif variant=="unknown_base":
                    b.base_style=d.styles["Normal"]
                    b.element.find(qn("w:basedOn")).set(qn("w:val"),"Missing")
                with self.assertRaisesRegex(ValueError,"toc_style_(definition_ambiguous|inheritance_missing)"):
                    toc_style_definitions(d.styles.element)
                if variant=="only_complete_cache":
                    before=d.styles.element.xml
                    with self.assertWarnsRegex(RuntimeWarning,"toc_cache_duplicate_row_name_preserved"):
                        self.assertEqual(toc_result_paragraphs(d),{p._p})
                    self.assertEqual(d.styles.element.xml,before)
                else:
                    with self.assertRaisesRegex(ValueError,"toc_style_(definition_ambiguous|inheritance_missing)"):
                        toc_result_paragraphs(d)

    def test_cli_explicit_written_role_cannot_mutate_preserved_ambiguous_style(self):
        from tests.test_toc_style_application import TocStyleApplicationTests
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with self.assertRaisesRegex(AssertionError,"toc_cache_preserved_style_mutation_forbidden"):
                TocStyleApplicationTests().execute(root,ambiguous=True,toc_size=12)
            self.assertFalse((root/"synthetic-output.docx").exists())

    def test_cli_safe_preservation_keeps_both_exact_style_nodes(self):
        from tests.test_toc_style_application import TocStyleApplicationTests
        from zipfile import ZipFile
        from lxml import etree
        import tempfile,json
        W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        def styles(path):
            with ZipFile(path) as z:r=etree.fromstring(z.read("word/styles.xml"))
            return {n.get(W+"styleId"):etree.tostring(n,method="c14n",exclusive=True)
                    for n in r.findall(W+"style") if n.get(W+"styleId") in {"toc1","TOC1"}}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);d,report,audits=TocStyleApplicationTests().execute(root,ambiguous=True)
            self.assertEqual(styles(root/"synthetic-source.docx"),styles(root/"synthetic-output.docx"))
            self.assertEqual(len(styles(root/"synthetic-source.docx")),2)
            self.assertEqual(json.loads((audits/"toc-style-application.json").read_text())["status"],"unhandled_preserved")
            self.assertFalse(report["submission_ready"])
