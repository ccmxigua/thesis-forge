"""Synthetic-only tests for later chapter edits in already section-local files."""
from pathlib import Path
from zipfile import ZipFile
import hashlib,json,sys,tempfile,unittest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree as E
from tests.test_word_web_header_candidate import make_source,status
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main';N={'w':W};Q=lambda n:f'{{{W}}}{n}'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def edit_fixture(root,*,odd=False,even_dynamic=False,complex_header=False,rename=True,extra_title=False,shared=False):
    a,b,c=root/'before.docx',root/'section-local.docx',root/'saved-edit.docx'
    make_source(a,odd_even=odd,even_dynamic=even_dynamic,complex_header=complex_header)
    r=status(a,b);assert r['status']=='candidate_requires_native_review',r
    d=Document(b)
    headings=[p for p in d.paragraphs if p.text=='Second heading']
    assert len(headings)==1
    if rename:headings[0].runs[0].text='Second heading revised'
    if extra_title:d.add_heading('Additional title inside section',1)
    if shared:
        sec3,sec4=list(d.sections)[-2:]
        h3=sec3._sectPr.xpath('./w:headerReference[@w:type="default"]')[0]
        h4=sec4._sectPr.xpath('./w:headerReference[@w:type="default"]')[0]
        h4.set(qn('r:id'),h3.get(qn('r:id')))
    d.save(c);return c
def run(src,dst,expected=(4,),body=3,source_sha=None,**kwargs):
    from word_web_section_header_cache_refresh import prepare_cache_candidate
    return prepare_cache_candidate(src,dst,expected_source_sha256=source_sha or sha(src),
                                   body_start_section=body,expected_stale_sections=list(expected),**kwargs)
class SectionHeaderCacheRefreshTests(unittest.TestCase):
    def case(self,**kw):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);r=Path(td.name)
        return edit_fixture(r,**kw),r/'candidate.docx'
    def test_only_exact_stale_existing_header_part_changed(self):
        s,d=self.case();old=s.read_bytes()
        r=run(s,d);self.assertEqual(r['status'],'candidate_requires_native_review',r)
        self.assertFalse(r['native_live_update_pass']);self.assertFalse(r['native_verified']);self.assertFalse(r['submission_ready'])
        self.assertEqual(r['changed_sections'],[4]);self.assertEqual(s.read_bytes(),old)
        before,after=Document(s),Document(d)
        self.assertEqual(len(before.sections),len(after.sections))
        self.assertEqual(after.sections[-1].header.paragraphs[0]._p.xpath('.//w:t/text()'),['Second heading revised'])
        old_part=str(before.sections[-1].header.part.partname).lstrip('/')
        with ZipFile(s) as a,ZipFile(d) as b:
            self.assertEqual([n for n in a.namelist() if a.read(n)!=b.read(n)],[old_part])
            self.assertIsNone(b.testzip())
        self.assertEqual(after.sections[-1].header.paragraphs[0]._p.xpath('.//w:fldSimple/@w:instr'),[' STYLEREF 1 '])
    def test_complex_field_stays_unlocked_and_instructions_identical(self):
        s,d=self.case(complex_header=True);r=run(s,d)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        f=Document(d).sections[-1].header.paragraphs[0]._p
        self.assertEqual(f.xpath('.//w:fldChar/@w:fldCharType'),['begin','separate','end'])
        self.assertEqual(f.xpath('.//w:instrText/text()'),[' STYLEREF 1 '])
        self.assertEqual(f.xpath('.//w:t/text()'),['Second heading revised'])
    def test_static_even_unchanged_and_equivalent_dynamic_even_updates(self):
        for dynamic in (False,True):
            with self.subTest(dynamic=dynamic):
                s,d=self.case(odd=True,even_dynamic=dynamic);r=run(s,d)
                self.assertEqual(r['status'],'candidate_requires_native_review',r)
                a,b=Document(s),Document(d)
                self.assertTrue(b.settings.odd_and_even_pages_header_footer)
                old_even=str(a.sections[-1].even_page_header.part.partname).lstrip('/')
                with ZipFile(s) as x,ZipFile(d) as y:
                    if dynamic:self.assertNotEqual(x.read(old_even),y.read(old_even))
                    else:self.assertEqual(x.read(old_even),y.read(old_even))
    def test_shared_heading_or_additional_heading_same_section_holds(self):
        for kw in ({'shared':True},{'extra_title':True}):
            with self.subTest(kw=kw):
                s,d=self.case(**kw);r=run(s,d)
                self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())
    def test_wrong_hash_body_scope_stale_scope_or_no_change_hold(self):
        for kw in ({'expected':(3,)},{'body':2},{'source_sha':'0'*64}):
            with self.subTest(kw=kw):
                s,d=self.case();r=run(s,d,**kw)
                self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())
        s,d=self.case(rename=False);r=run(s,d)
        self.assertEqual(r['status'],'hold');self.assertFalse(d.exists())
    def test_bound_school_section_plan_stays_valid(self):
        s,d=self.case()
        spec={"page":{"page_number":{"body_format":"decimal","front_matter_format":"roman_upper",
              "body_start_selector":{"strategy":"section_index","section_index":3},
              "front_matter_start_selector":{"strategy":"section_index","section_index":2}}}}
        f=s.parent/'accepted-spec.json';f.write_text(json.dumps(spec))
        r=run(s,d,format_spec=f,expected_format_spec_sha256=sha(f))
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        self.assertEqual(r['school_section_plan_status'],'verified_same_format_spec')
        a=s.with_name('wrong-binding.docx');r=run(s,a,format_spec=f,expected_format_spec_sha256='0'*64)
        self.assertEqual(r['status'],'hold');self.assertFalse(a.exists())
    def test_never_overwrite(self):
        s,d=self.case();d.write_bytes(b'KEEP')
        self.assertEqual(run(s,d)['status'],'hold');self.assertEqual(d.read_bytes(),b'KEEP')

if __name__=='__main__':unittest.main()
