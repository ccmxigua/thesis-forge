"""Synthetic controls for a read-only PDF paragraph-start *diagnostic*.

No fixture is a native print, click, or refresh receipt.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from unittest.mock import patch
import sys
import tempfile
import unittest
from pathlib import Path

import fitz
from docx import Document
from docx.shared import Pt, RGBColor
from docx.oxml.ns import qn
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from native_toc_folio_gate import audit_toc_folios
from test_native_toc_folio_gate import docfile, node


def source(path, *, page_break=True, spacing=24, partial=False, indent=False, duplicate_source=False, grid=False, hidden_default=False, source_color=None, source_size=None, direction=None, compact_duplicate=False, table_bookmark=False, theme_base_color=None, theme_shade=None, theme_remap=False):
    docfile(path, page='3')
    d = Document(path)
    p = next(p for p in d.paragraphs if p.text == 'Afterword')
    if page_break:
        p.paragraph_format.page_break_before = True
    d.styles['Heading 1'].paragraph_format.space_before = Pt(spacing)
    d.styles['Heading 1'].paragraph_format.space_after = Pt(0)
    if indent:
        d.styles['Heading 1'].paragraph_format.left_indent = Pt(8)
    if partial:
        start = p._p.xpath('w:bookmarkStart')[0]
        p._p.remove(start)
        p._p.insert(2, start)  # moved after the sole text run
    if duplicate_source:
        d.add_heading('Afterword',1)
    if compact_duplicate:
        d.add_heading('After word',1)
    if table_bookmark:
        start=p._p.xpath('w:bookmarkStart')[0]
        start.set(qn('w:colFirst'),'0'); start.set(qn('w:colLast'),'0')
    if source_color is not None:
        d.styles['Heading 1'].font.color.rgb=RGBColor.from_string(source_color)
    if source_size is not None:
        d.styles['Heading 1'].font.size=Pt(source_size)
    if direction:
        d.styles['Heading 1'].element.get_or_add_rPr().append(node(direction))
    if theme_base_color is not None:
        part=next(r.target_part for r in d.part.rels.values() if r.reltype.endswith('/theme'))
        theme=etree.fromstring(part.blob)
        accent=theme.xpath('a:themeElements/a:clrScheme/a:accent1/a:srgbClr',namespaces={'a':'http://schemas.openxmlformats.org/drawingml/2006/main'})[0]
        accent.set('val',theme_base_color); part._blob=etree.tostring(theme)
    if theme_shade is not None:
        d.styles['Heading 1'].element.xpath('w:rPr/w:color')[0].set(qn('w:themeShade'),theme_shade)
    if theme_remap:
        d.settings.element.xpath('w:clrSchemeMapping')[0].set(qn('w:accent1'),'accent2')
    if grid:
        d.sections[0]._sectPr.xpath('w:docGrid')[0].set(qn('w:charSpace'),'4096')
    if hidden_default:
        d.styles.element.xpath('w:docDefaults/w:rPrDefault/w:rPr')[0].append(node('vanish'))
    d.save(path)


def print_pdf(path, *, point=(88,72), target_page=2, extra='', duplicate_title=False,
              missing_link=False, duplicate_link=False, external=False, coverage=False,
              footer='3', hidden=False, blank_overlay=False, overpaint=False,
              action=False, fit_dest=False, extra_scope=False, crossline=False, indirect_annots=False, conflicting_action=False, null_y=False, heading_color=(54/255,95/255,145/255), heading_size=14, source_rect_override=None):
    scratch = path.with_name('build.pdf')
    d = fitz.open()
    p = d.new_page(width=612,height=792)
    p.insert_text((90,120),'CONTENTS')
    p.insert_text((90,155),'Afterword ........ 3')
    if extra_scope:
        p.insert_text((90,195),'Unattributed extra 3')
    p.insert_text((300,760),'1')
    p = d.new_page(width=612,height=792)
    p.insert_text((90,120),'Body start')
    if duplicate_title:
        p.insert_text((90,220),'Afterword')
    p.insert_text((300,760),'2')
    p = d.new_page(width=612,height=792)
    p.insert_text((90,105 if crossline else 100),'Afterword',fontsize=heading_size,color=heading_color,render_mode=3 if hidden else 0)
    p.insert_text((90,135),'Ordinary body')
    p.insert_text((300,760),footer)
    if extra:
        p.insert_text((330,83),extra,fontsize=5)
    if crossline:
        p.insert_text((90,83),'Earlier line',fontsize=8)
    if blank_overlay:
        p.draw_rect(fitz.Rect(300,73,310,77),fill=(1,1,1),color=None)
    if overpaint:
        p.draw_rect(fitz.Rect(89,87,170,110),fill=(1,1,1),color=None,overlay=True)
    if not missing_link:
        box = fitz.Rect(88,142,140 if coverage else 250,160)
        d[0].insert_link({'kind':fitz.LINK_GOTO,'from':box,'page':target_page,'to':fitz.Point(*point)})
        if duplicate_link:
            d[0].insert_link({'kind':fitz.LINK_GOTO,'from':box,'page':target_page,'to':fitz.Point(*point)})
        if external:
            d[0].insert_link({'kind':fitz.LINK_URI,'from':box,'uri':'https://example.invalid'})
    d.save(scratch); d.close()
    with fitz.open(scratch) as d:
        for link in d[0].get_links():
            if link['kind']!=fitz.LINK_GOTO or action:
                continue
            x0,y0,x1,y1 = source_rect_override or tuple(link['from'])
            page_ref = d[link['page']].xref
            dest = f'{page_ref} 0 R /Fit' if fit_dest else f'{page_ref} 0 R /XYZ {point[0]} {"null" if null_y else 792-point[1]} 0'
            extra_action=" /A << /S /URI /URI (https://example.invalid) >>" if conflicting_action else ""
            d.update_object(link['xref'],f'<< /Type /Annot /Subtype /Link /Rect [{x0} {792-y1} {x1} {792-y0}] /Border [0 0 0] /Dest [{dest}]{extra_action} >>')
        if indirect_annots:
            typ, value=d.xref_get_key(d[0].xref,'Annots')
            assert typ=='array'
            ref=d.get_new_xref(); d.update_object(ref,value)
            d.xref_set_key(d[0].xref,'Annots',f'{ref} 0 R')
        d.save(path)
    scratch.unlink()


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


class TocParagraphStartTests(unittest.TestCase):
    def run_case(self, source_args=None, pdf_args=None, hash_mismatch=False):
        with tempfile.TemporaryDirectory() as td:
            doc, pdf = Path(td)/'fixture.docx', Path(td)/'fixture.pdf'
            source(doc, **(source_args or {})); print_pdf(pdf, **(pdf_args or {}))
            baseline = audit_toc_folios(doc,pdf)
            spec=importlib.util.find_spec('toc_paragraph_start_diagnostic')
            self.assertIsNotNone(spec,'R41 paragraph-start diagnostic is missing')
            from toc_paragraph_start_diagnostic import diagnose
            report=diagnose(doc,pdf,docx_sha256='0'*64 if hash_mismatch else sha(doc),pdf_sha256=sha(pdf))
            self.assertFalse(report['native_verified']); self.assertFalse(report['submission_ready'])
            self.assertFalse(report['native_observer_authenticated']); self.assertTrue(report['diagnostic_only'])
            return baseline,report

    def test_first_heading_after_explicit_break_bounded_blank_gap(self):
        base,out=self.run_case()
        self.assertEqual(base['status'],'hold',base)
        self.assertEqual([x['code'] for x in base['findings']],['toc_pdf_goto_target_unresolved'])
        self.assertEqual(out['strict_status'],'hold')
        self.assertEqual(out['status'],'paragraph_start_consistent_diagnostic_only',out)
        self.assertEqual(out['rows'][0]['point_kind'],'paragraph_start')
        self.assertEqual(out['rows'][0]['target_physical_page'],3)
        self.assertEqual(out['rows'][0]['point_pt'],[88.0,72.0])
        self.assertEqual(out['rows'][0]['declared_space_before_pt'],24.0)

    def test_indirect_annotation_array_is_same_exact_xyz(self):
        base,out=self.run_case(pdf_args={'indirect_annots':True})
        self.assertEqual(base['status'],'hold')
        self.assertEqual(out['status'],'paragraph_start_consistent_diagnostic_only',out)
        self.assertEqual(out['rows'][0]['point_kind'],'paragraph_start')

    def test_text_box_is_not_paragraph_start(self):
        base,out=self.run_case(pdf_args={'point':(95,95)})
        self.assertEqual(base['status'],'verified',base)
        self.assertEqual(out['status'],'strict_text_box_only',out)
        self.assertEqual(out['rows'][0]['point_kind'],'text_box')

    def test_reject_wrong_page_or_arbitrary_point(self):
        for kwargs in ({'target_page':1},{'point':(88,0)},{'point':(60,72)},
                       {'point':(88,78)},{'point':(88,120)},{'point':(160,72)}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(pdf_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_reject_ambiguous_or_uncovered_annotations(self):
        for kwargs in ({'missing_link':True},{'duplicate_link':True},{'coverage':True},
                       {'external':True},{'action':True},{'fit_dest':True},{'extra_scope':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(pdf_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_reject_intervening_content_or_unobservable_heading(self):
        for kwargs in ({'extra':'Object before heading'},{'duplicate_title':True},
                       {'hidden':True},{'blank_overlay':True},{'overpaint':True},
                       {'crossline':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(pdf_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_reject_unbound_paragraph_geometry_and_folio(self):
        for kwargs in ({'page_break':False},{'spacing':0},{'spacing':100},
                       {'partial':True},{'indent':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(source_args=kwargs)
                self.assertEqual(out['status'],'hold',out)
        _,out=self.run_case(pdf_args={'footer':'4'})
        self.assertEqual(out['status'],'hold',out)

    def test_duplicate_source_and_unsupported_inherited_geometry_hold(self):
        for kwargs in ({'duplicate_source':True},{'grid':True},{'hidden_default':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(source_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_independent_source_style_and_coverage_counterexamples(self):
        for kwargs in ({'source_color':'FFFFFF'},{'source_size':.5},{'direction':'rtl'},
                       {'direction':'cs'},{'compact_duplicate':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(source_args=kwargs)
                self.assertEqual(out['status'],'hold',out)
        for kwargs in ({'heading_color':(0,0,0)},{'heading_size':10},
                       {'source_rect_override':(-500,142,10000,160)},
                       {'source_rect_override':(0,142,612,160)},
                       {'source_rect_override':(88,142,250,185)}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(pdf_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_theme_cache_must_not_mask_changed_theme_or_mapping(self):
        for kwargs in ({'theme_base_color':'FFFFFF'},{'theme_shade':'01'},{'theme_remap':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(source_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_ordinary_body_bookmark_rejects_table_specific_range(self):
        _,out=self.run_case(source_args={'table_bookmark':True})
        self.assertEqual(out['status'],'hold',out)

    def test_conflicting_action_and_viewer_default_are_not_exact_xyz(self):
        for kwargs in ({'conflicting_action':True},{'null_y':True}):
            with self.subTest(kwargs=kwargs):
                _,out=self.run_case(pdf_args=kwargs)
                self.assertEqual(out['status'],'hold',out)

    def test_formal_package_entry_and_cli_do_not_change_inputs(self):
        package=json.loads((ROOT/'skill-package.json').read_text())
        entry='scripts/toc_paragraph_start_diagnostic.py'
        self.assertEqual(package['entrypoints'].get('toc_paragraph_start_diagnostic'),entry)
        for required in (entry,'tests/test_toc_paragraph_start_diagnostic.py','docs/toc-paragraph-start-diagnostic.md'):
            self.assertIn(required,package['include'])
        self.assertIn('docs/toc-paragraph-start-diagnostic.md',(ROOT/'SKILL.md').read_text())
        with tempfile.TemporaryDirectory() as td:
            doc,pdf=Path(td)/'fixture.docx',Path(td)/'fixture.pdf'
            source(doc); print_pdf(pdf); before=(sha(doc),sha(pdf))
            proc=subprocess.run([sys.executable,'-B',str(ROOT/entry),'--docx',str(doc),'--pdf',str(pdf),
                '--docx-sha256',before[0],'--pdf-sha256',before[1]],check=True,capture_output=True,text=True)
            out=json.loads(proc.stdout)
            self.assertEqual(out['status'],'paragraph_start_consistent_diagnostic_only')
            self.assertFalse(out['native_verified']); self.assertFalse(out['submission_ready'])
            self.assertEqual((sha(doc),sha(pdf)),before)

    def test_expected_hash_must_bind_exact_artifact(self):
        _,out=self.run_case(hash_mismatch=True)
        self.assertEqual(out['status'],'hold',out)
        self.assertEqual(out['findings'][0]['code'],'paragraph_start_artifact_hash_mismatch')


class ArtifactPathBoundaryTests(unittest.TestCase):
    def _case(self, td):
        root=Path(td); doc,pdf=root/'fixture.docx',root/'fixture.pdf'
        source(doc); print_pdf(pdf); return doc,pdf,sha(doc),sha(pdf)

    def _diagnose(self, doc, pdf, dh, ph):
        from toc_paragraph_start_diagnostic import diagnose
        out=diagnose(doc,pdf,docx_sha256=dh,pdf_sha256=ph)
        self.assertFalse(out['native_verified']); self.assertFalse(out['submission_ready'])
        self.assertFalse(out['native_observer_authenticated'])
        return out

    def test_canonical_regular_paths_and_relative_names(self):
        with tempfile.TemporaryDirectory() as td:
            doc,pdf,dh,ph=self._case(td)
            direct=self._diagnose(doc.resolve(),pdf.resolve(),dh,ph)
            self.assertEqual(direct['status'],'paragraph_start_consistent_diagnostic_only',direct)
            prior=Path.cwd()
            try:
                os.chdir(doc.resolve().parent)
                relative=self._diagnose(Path(doc.name),Path(pdf.name),dh,ph)
                self.assertEqual(relative['status'],direct['status'],relative)
            finally: os.chdir(prior)

    @unittest.skipUnless(sys.platform=='darwin','actual macOS root aliases required')
    def test_real_macos_default_var_and_tmp_aliases(self):
        for prefix in (None,'/tmp'):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory(dir=prefix) as td:
                doc,pdf,dh,ph=self._case(td)
                # In the actual Mac environment default TemporaryDirectory is
                # /var/folders/...; explicit /tmp is a second supported root alias.
                canonical=self._diagnose(doc.resolve(),pdf.resolve(),dh,ph)
                original=self._diagnose(doc,pdf,dh,ph)
                self.assertEqual(canonical['status'],'paragraph_start_consistent_diagnostic_only',canonical)
                self.assertEqual(original['status'],canonical['status'],original)
                self.assertEqual(original['strict_status'],'hold')
                self.assertEqual(original['docx_sha256'],dh); self.assertEqual(original['pdf_sha256'],ph)
                self.assertEqual((sha(doc),sha(pdf)),(dh,ph))

    def test_reject_arbitrary_symlink_components_and_dotdot(self):
        with tempfile.TemporaryDirectory() as td:
            doc,pdf,dh,ph=self._case(td); root=doc.resolve().parent
            leaf=root/'leaf.docx'; leaf.symlink_to(doc.resolve())
            child=root/'child'; child.mkdir(); alias=root/'alias'; alias.symlink_to(child,target_is_directory=True)
            for path in (leaf,alias/'..'/doc.name,child/'..'/doc.name):
                with self.subTest(path=path.name):
                    out=self._diagnose(path,pdf.resolve(),dh,ph)
                    self.assertEqual(out['status'],'hold',out)
                    self.assertEqual(out['findings'][0]['code'],'paragraph_start_artifact_unresolved')

    def test_same_bytes_file_replacement_during_real_strict_audit_is_hold(self):
        import toc_paragraph_start_diagnostic as diagnostic
        with tempfile.TemporaryDirectory() as td:
            doc,pdf,dh,ph=self._case(td); doc=doc.resolve(); pdf=pdf.resolve()
            original=doc.read_bytes(); old_inode=doc.stat().st_ino; real=diagnostic.audit_toc_folios
            def replace_and_audit(d,p):
                # Real exact bytes, different inode; the strict function itself
                # must receive the pinned original, then custody must fail.
                replacement=doc.with_name('replacement.docx'); replacement.write_bytes(original); os.replace(replacement,doc)
                self.assertNotEqual(doc.stat().st_ino,old_inode)
                report=real(d,p)
                self.assertEqual(report['docx_sha256'],dh); self.assertEqual(report['pdf_sha256'],ph)
                return report
            with patch.object(diagnostic,'audit_toc_folios',side_effect=replace_and_audit):
                out=self._diagnose(doc,pdf,dh,ph)
            self.assertEqual(out['status'],'hold',out)
            self.assertEqual(out['findings'][0]['code'],'paragraph_start_artifact_identity_changed')

    def test_same_bytes_directory_replacement_during_real_strict_audit_is_hold(self):
        import toc_paragraph_start_diagnostic as diagnostic
        with tempfile.TemporaryDirectory() as td:
            outer=Path(td).resolve(); folder=outer/'source'; folder.mkdir(); doc,pdf,dh,ph=self._case(folder)
            real=diagnostic.audit_toc_folios
            def replace_and_audit(d,p):
                old=outer/'old'; folder.rename(old); folder.mkdir()
                shutil.copyfile(old/doc.name,doc); shutil.copyfile(old/pdf.name,pdf)
                report=real(d,p)
                self.assertEqual(report['docx_sha256'],dh); self.assertEqual(report['pdf_sha256'],ph)
                return report
            with patch.object(diagnostic,'audit_toc_folios',side_effect=replace_and_audit):
                out=self._diagnose(doc,pdf,dh,ph)
            self.assertEqual(out['status'],'hold',out)
            self.assertEqual(out['findings'][0]['code'],'paragraph_start_artifact_identity_changed')

    def test_arbitrary_redirect_cannot_change_the_bytes_read_by_strict_audit(self):
        import toc_paragraph_start_diagnostic as diagnostic
        with tempfile.TemporaryDirectory() as td:
            doc,pdf,dh,ph=self._case(td); doc=doc.resolve(); pdf=pdf.resolve(); original=doc.read_bytes()
            real=diagnostic.audit_toc_folios
            def redirect_and_audit(d,p):
                old=doc.with_name('original.docx'); doc.rename(old)
                other=doc.with_name('unrelated.docx'); other.write_bytes(b'not the authorized source')
                doc.symlink_to(other)
                # This is a real strict read. It must still consume the
                # original hash from a pinned descriptor, not the redirect.
                report=real(d,p)
                self.assertEqual(report['docx_sha256'],dh)
                self.assertEqual(report['pdf_sha256'],ph)
                self.assertEqual(old.read_bytes(),original)
                return report
            with patch.object(diagnostic,'audit_toc_folios',side_effect=redirect_and_audit):
                out=self._diagnose(doc,pdf,dh,ph)
            self.assertEqual(out['status'],'hold',out)
            self.assertEqual(out['findings'][0]['code'],'paragraph_start_artifact_identity_changed')
