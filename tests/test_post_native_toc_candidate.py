"""Anonymous synthetic PDF/DOCX validation; no genuine native receipt."""
import hashlib,json,sys,tempfile,unittest
from pathlib import Path
from zipfile import ZipFile
from lxml import etree as E
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from tests.test_native_toc_folio_gate import docfile,pdffile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main';Q=lambda n:f'{{{W}}}{n}';N={'w':W}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def receipt(src,pdf,path,rows=None,**extra):
    if rows is None:rows=[{"anchor":"a","heading":"Afterword","old_folio":"12","physical_page":8,"printed_footer":"8"}]
    data={"protocol":"post_native_toc_page_map_binding_v1","source_docx_sha256":sha(src),"pdf_sha256":sha(pdf),
          "evidence_class":"synthetic_fixture","app":"synthetic_fixture","object_ref":"anonymous-regression-fixture",
          "action":"entire_table","saved_reopened":False,"independently_observed":False,
          "reviewer_id":"synthetic-map-fixture","producer_id":"synthetic-doc-fixture","rows":rows}
    data.update(extra);path.write_text(json.dumps(data));return data
def run(src,pdf,obs,dst,*,mode="split_hyperlinks",synthetic=True,**kw):
    from post_native_toc_candidate import prepare_candidate
    return prepare_candidate(src,pdf,obs,dst,expected_source_sha256=kw.get("source_sha",sha(src)),
        expected_pdf_sha256=kw.get("pdf_sha",sha(pdf)),expected_receipt_sha256=kw.get("obs_sha",sha(obs)),
        mode=mode,synthetic_fixture=synthetic)
def doc_xml(p):
    with ZipFile(p) as z:return E.fromstring(z.read('word/document.xml'))

class PostNativeTocCandidateTests(unittest.TestCase):
    def fixture(self,docargs=None,pdfargs=None,*,rows=None,receiptargs=None):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);r=Path(td.name)
        s,p,o,d=r/'source.docx',r/'synthetic.pdf',r/'synthetic-page-map.json',r/'candidate.docx'
        docfile(s,**(docargs or {}));pdffile(p,**(pdfargs or {}));receipt(s,p,o,rows,**(receiptargs or {}))
        return s,p,o,d

    def test_split_title_number_explicit_links_keep_dynamic_pageref_and_toc(self):
        s,p,o,d=self.fixture();raw=s.read_bytes()
        r=run(s,p,o,d)
        self.assertEqual(r["status"],"candidate_requires_native_review",r)
        self.assertFalse(r["native_refresh_pass"]);self.assertFalse(r["native_verified"]);self.assertFalse(r["submission_ready"])
        self.assertFalse(r["native_observer_authenticated"]);self.assertEqual(r["evidence_class"],"synthetic_fixture")
        self.assertEqual(s.read_bytes(),raw)
        x=doc_xml(d)
        self.assertEqual(x.xpath('.//w:hyperlink/@w:anchor',namespaces=N),['a','a'])
        self.assertEqual(x.xpath('.//w:hyperlink[1]//w:t/text()',namespaces=N),['Afterword'])
        self.assertEqual(x.xpath('.//w:hyperlink[2]//w:t/text()',namespaces=N),['8'])
        codes=x.xpath('.//w:instrText/text()',namespaces=N)
        self.assertEqual(codes,[' TOC \\o "1-3" \\h ',' PAGEREF a \\h '])
        self.assertFalse(x.xpath('.//w:fldChar/@w:fldLock|.//w:fldSimple/@w:fldLock',namespaces=N))
        with ZipFile(s) as a,ZipFile(d) as b:
            self.assertEqual([n for n in a.namelist() if a.read(n)!=b.read(n)],['word/document.xml'])
            self.assertEqual(set(a.namelist()),set(b.namelist()));self.assertIsNone(b.testzip())

    def test_cache_only_preserves_entire_nested_field_shape(self):
        s,p,o,d=self.fixture();r=run(s,p,o,d,mode='cache_only')
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        a,b=doc_xml(s),doc_xml(d)
        caches=b.xpath('.//w:t[text()="8"]',namespaces=N);self.assertEqual(len(caches),1)
        caches[0].text='12'
        self.assertEqual(E.tostring(a,method='c14n'),E.tostring(b,method='c14n'))

    def test_two_separate_headings_same_page_map_not_offset(self):
        rows=[{"anchor":"a","heading":"Afterword","old_folio":"12","physical_page":8,"printed_footer":"8"},
              {"anchor":"b","heading":"Other chapter","old_folio":"13","physical_page":8,"printed_footer":"8"}]
        s,p,o,d=self.fixture({"second":"13","same_page":True},{"second":"13","same_page":True},rows=rows)
        r=run(s,p,o,d)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        x=doc_xml(d);self.assertEqual(x.xpath('.//w:hyperlink/@w:anchor',namespaces=N),['a','a','b','b'])
        self.assertEqual(x.xpath('.//w:hyperlink[position()=2]//w:t/text()',namespaces=N),['8','8'])

    def test_independent_map_incomplete_duplicate_wrong_folio_or_page_holds(self):
        maps=[[],[{"anchor":"a","heading":"Afterword","old_folio":"12","physical_page":8,"printed_footer":"9"}],
              [{"anchor":"a","heading":"Afterword","old_folio":"12","physical_page":7,"printed_footer":"8"}],
              [{"anchor":"a","heading":"wrong","old_folio":"12","physical_page":8,"printed_footer":"8"}],
              [{"anchor":"a","heading":"Afterword","old_folio":"11","physical_page":8,"printed_footer":"8"}]]
        for m in maps:
            with self.subTest(m=m):
                s,p,o,d=self.fixture(rows=m);r=run(s,p,o,d)
                self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())

    def test_pdf_ambiguity_and_stale_cache_display_hold(self):
        for kw in [{"duplicate_title":True},{"duplicate_footer":True},{"hidden_footer":True},
                   {"displayed":"11"},{"target_title":"Wrong heading"},{"footer":"VIII"}]:
            with self.subTest(kw=kw):
                s,p,o,d=self.fixture(pdfargs=kw);r=run(s,p,o,d)
                self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())

    def test_missing_actual_links_is_diagnostic_not_source_mapping_proof(self):
        s,p,o,d=self.fixture(pdfargs={"missing_link":True})
        r=run(s,p,o,d)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        self.assertFalse(r["native_refresh_pass"]);self.assertFalse(r["submission_ready"])

    def test_source_bookmark_ambiguity_or_wrong_refs_hold(self):
        s,p,o,d=self.fixture(docargs={'bad_anchor':True})
        r=run(s,p,o,d);self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())
        s,p,o,d=self.fixture()
        doc=Document(s);q=doc.add_paragraph('Distinct body')
        bm=OxmlElement('w:bookmarkStart');bm.set(qn('w:name'),'a');bm.set(qn('w:id'),'99');q._p.append(bm)
        end=OxmlElement('w:bookmarkEnd');end.set(qn('w:id'),'99');q._p.append(end);doc.save(s);receipt(s,p,o)
        r=run(s,p,o,d);self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())

    def test_synthetic_proof_cannot_enter_native_route_and_hashes_required(self):
        for kwargs in [{"synthetic":False},{"source_sha":"0"*64},{"pdf_sha":"0"*64},{"obs_sha":"0"*64}]:
            with self.subTest(kwargs=kwargs):
                s,p,o,d=self.fixture();r=run(s,p,o,d,**kwargs)
                self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())
        # Typed "native" assertion without independent named/session/export evidence holds.
        s,p,o,d=self.fixture(receiptargs={"evidence_class":"native_pdf","app":"word_web",
            "saved_reopened":True,"independently_observed":False,"reviewer_id":"same","producer_id":"same"})
        r=run(s,p,o,d,synthetic=False);self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())

    def test_same_cache_no_change_holds_and_never_overwrites(self):
        s,p,o,d=self.fixture(docargs={"page":"8"},pdfargs={"displayed":"8"},
            rows=[{"anchor":"a","heading":"Afterword","old_folio":"8","physical_page":8,"printed_footer":"8"}])
        r=run(s,p,o,d);self.assertEqual(r['status'],'hold',r);self.assertFalse(d.exists())
        s,p,o,d=self.fixture();d.write_bytes(b'KEEP')
        r=run(s,p,o,d);self.assertEqual(r['status'],'hold');self.assertEqual(d.read_bytes(),b'KEEP')

if __name__=='__main__':unittest.main()
