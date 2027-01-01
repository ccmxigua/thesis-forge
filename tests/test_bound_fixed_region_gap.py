"""Synthetic fixed-region gaps: no actual school, native render or campaign."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from docx import Document
from docx.oxml import OxmlElement
from docx.shared import Pt
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import scoped_template_profile as scope
W=scope.W

def sha(data):
    return hashlib.sha256(data if isinstance(data,bytes) else data.encode()).hexdigest()

class FixedRegionGapTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def fixture(self, label='Terminal metadata', blocked=None):
        d=Document()
        d.add_paragraph('Synthetic fixed-region title')
        table=d.add_table(rows=2,cols=2)
        for i, row in enumerate(table.rows):
            for j,cell in enumerate(row.cells): cell.text=f'field-{i}-{j}'
        first=d.add_paragraph()
        for p in (first,d.add_paragraph()):
            p.paragraph_format.line_spacing=1.25
        second=d.paragraphs[-1]
        if blocked=='bookmark':
            a=OxmlElement('w:bookmarkStart');a.set(W+'id','1');a.set(W+'name','keep')
            b=OxmlElement('w:bookmarkEnd');b.set(W+'id','1')
            second._p.extend((a,b))
        if blocked=='break':second.paragraph_format.page_break_before=True
        if blocked=='spaces':second.add_run(' ')
        anchor=d.add_paragraph(label)
        anchor.runs[0].font.size=Pt(14)
        other=d.add_paragraph('Unrelated body')
        other.paragraph_format.line_spacing=1.5
        return d,table,[first,second],anchor,other

    def execute(self,d,table,blanks,anchor,role='appendix_body',modify=None,extra=None):
        source=self.root/'source.docx'; out=self.root/'candidate.docx'; report=self.root/'report.json'; profile=self.root/'profile.json'
        d.save(source); old=source.read_bytes()
        action={'side':'before','boundary_sha256':scope._digest(table._tbl),
                'expected_paragraph_sha256':[scope._digest(p._p) for p in blanks],
                'line_height_pt':12,'disable_snap_to_grid':True}
        if modify:modify(action)
        rule={'id':'explicit-fixed-gap','role':role,'selector':{'text_sha256':sha(anchor.text)},
             'evidence':['Synthetic caller-reviewed same-page fixed-region requirement; permitted whitespace gap only'],
             'fixed_region_gap':action}
        if extra:rule.update(extra)
        profile.write_text(json.dumps({'schema_version':'1.0','profile_id':'synthetic-gap','input_sha256':sha(old),'authority':'caller_declared','rules':[rule]}))
        r=scope.apply_profile(source,profile,out,report)
        self.assertEqual(source.read_bytes(),old)
        self.assertFalse(r['native_verified']);self.assertFalse(r['submission_ready'])
        return Document(out),r

    def test_explicit_gap_before_metadata_normalizes_existing_only(self):
        d,t,blanks,a,other=self.fixture()
        t_hash=scope._digest(t._tbl);a_hash=scope._digest(a._p);other_hash=scope._digest(other._p)
        result,r=self.execute(d,t,blanks,a)
        self.assertEqual(r['rules'][0]['status'],'applied')
        self.assertEqual([p.text for p in result.paragraphs],[p.text for p in d.paragraphs])
        self.assertEqual(scope._digest(result.tables[0]._tbl),t_hash)
        self.assertEqual(scope._digest(result.paragraphs[-2]._p),a_hash)
        self.assertEqual(scope._digest(result.paragraphs[-1]._p),other_hash)
        for p in result.paragraphs[1:3]:
            self.assertEqual(p.paragraph_format.line_spacing.pt,12)
            self.assertEqual(p._p.pPr.find(W+'snapToGrid').get(W+'val'),'0')
        self.assertEqual(len(r['rules'][0]['normalized_gap']),2)

    def test_renamed_cover_date_keeps_font_glyph_and_table(self):
        d,t,blanks,a,_=self.fixture('二○二七年六月')
        result,r=self.execute(d,t,blanks,a,'cover_date',extra={'chinese_year_zero':'○','font':{'cjk':'宋体','size_pt':14}})
        self.assertEqual(r['rules'][0]['status'],'applied')
        self.assertEqual(result.paragraphs[-2].text,'二○二七年六月')
        self.assertEqual(result.paragraphs[-2].runs[0].font.size.pt,14)
        self.assertEqual(scope._digest(result.tables[0]._tbl),scope._digest(t._tbl))
        self.assertEqual(result.paragraphs[1].paragraph_format.line_spacing.pt,12)

    def test_wrong_gap_fingerprint_or_boundary_preserves_all(self):
        for change in (lambda a:a['expected_paragraph_sha256'].__setitem__(0,'0'*64),
                       lambda a:a.__setitem__('boundary_sha256','0'*64),
                       lambda a:a['expected_paragraph_sha256'].pop()):
            with self.subTest(change=change):
                d,t,blanks,a,_=self.fixture()
                out,r=self.execute(d,t,blanks,a,modify=change)
                self.assertEqual(r['rules'][0]['status'],'unhandled_preserved')
                self.assertEqual(scope._digest(out._element.body),scope._digest(d._element.body))

    def test_explicit_anchor_page_break_is_not_elastic_gap(self):
        d,t,blanks,a,_=self.fixture()
        br=OxmlElement('w:br');br.set(W+'type','page');a.runs[0]._r.insert(0,br)
        out,r=self.execute(d,t,blanks,a)
        self.assertEqual(r['rules'][0]['status'],'unhandled_preserved')
        self.assertEqual(scope._digest(out._element.body),scope._digest(d._element.body))

    def test_inherited_default_break_does_not_pass_as_ordinary_gap(self):
        d,t,blanks,a,_=self.fixture()
        styles=d.styles.element
        defaults=styles.find(W+'docDefaults')
        pd=defaults.find(W+'pPrDefault')
        pp=pd.find(W+'pPr')
        if pp is None:
            pp=OxmlElement('w:pPr');pd.append(pp)
        br=OxmlElement('w:pageBreakBefore');pp.insert(0,br)
        out,r=self.execute(d,t,blanks,a)
        self.assertEqual(r['rules'][0]['status'],'unhandled_preserved')
        self.assertEqual(scope._digest(out._element.body),scope._digest(d._element.body))

    def test_blank_numbered_paragraph_and_border_are_visible_layout(self):
        for mode in ('list','border'):
            with self.subTest(mode=mode):
                d,t,blanks,a,_=self.fixture()
                if mode=='list':
                    blanks[0].style='List Number'
                else:
                    b=OxmlElement('w:pBdr')
                    edge=OxmlElement('w:bottom');edge.set(W+'val','single')
                    b.append(edge);blanks[0]._p.get_or_add_pPr().append(b)
                out,r=self.execute(d,t,blanks,a)
                self.assertEqual(r['rules'][0]['status'],'unhandled_preserved')
                self.assertEqual(scope._digest(out._element.body),scope._digest(d._element.body))

    def test_structural_empty_looking_paragraphs_never_compress(self):
        for blocked in ('bookmark','break','spaces'):
            with self.subTest(blocked=blocked):
                d,t,blanks,a,_=self.fixture(blocked=blocked)
                out,r=self.execute(d,t,blanks,a)
                self.assertEqual(r['rules'][0]['status'],'unhandled_preserved')
                self.assertEqual(scope._digest(out._element.body),scope._digest(d._element.body))

if __name__=='__main__':unittest.main()
