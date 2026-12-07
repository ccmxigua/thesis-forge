from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.shared import Twips
from apply_format_spec import apply_page,_paper_size_twips,_receipt_semantic_actuals

class ExplicitPaperSize(TestCase):
    def dims(self,doc):return [(s.page_width.twips,s.page_height.twips) for s in doc.sections]
    def read(self,doc):
        data=BytesIO();doc.save(data);data.seek(0);return Document(data)
    def evidence(self,doc,spec):
        return _receipt_semantic_actuals(doc, {'page':spec}, {}, [
            {'role':'page','properties':{'size':spec['size']}}
        ],{},[],{})[0].get('page',{}).get('size')

    def test_exact_16k_all_serialized_sections_and_stale_code(self):
        p={'size':[184,260],'orientation':'portrait'}
        doc=Document();doc.add_section(WD_SECTION.NEW_PAGE)
        for s in doc.sections:s._sectPr.pgSz.set(qn('w:code'),'1')
        apply_page(doc,p);out=self.read(doc)
        self.assertEqual(self.dims(out),[(10431,14740)]*2)
        self.assertTrue(all(s._sectPr.pgSz.get(qn('w:code')) is None for s in out.sections))
        self.assertEqual(self.evidence(out,p),[184,260])
        out.sections[-1].page_width=Twips(10432)
        self.assertIsNone(self.evidence(self.read(out),p))

    def test_arbitrary_english_and_legacy_sizes(self):
        for value, dims in [([129.5,212.25],(7342,12033)),('a4',(11906,16838))]:
            doc=Document();apply_page(doc,{'size':value})
            self.assertEqual(self.dims(self.read(doc)),[dims])

    def test_orientation_idempotent_even_for_already_landscape(self):
        doc=Document();p={'size':[184,260],'orientation':'landscape'}
        apply_page(doc,p);apply_page(doc,p)
        self.assertEqual(self.dims(self.read(doc)),[(14740,10431)])
        plain={'orientation':'landscape'}
        apply_page(doc,plain);apply_page(doc,plain)
        self.assertEqual(self.dims(self.read(doc)),[(14740,10431)])

    def test_invalid_fails_before_mutation(self):
        doc=Document();original=self.dims(doc)
        for invalid in [[True,260],[184,'260'],[float('nan'),260],[184,999],[],[184],{'width':184}]:
            with self.assertRaisesRegex(ValueError,'millimeters'):apply_page(doc,{'size':invalid})
            self.assertEqual(self.dims(doc),original)

    def test_ambiguous_named_size_does_not_guess(self):
        self.assertIsNone(_paper_size_twips('B5'))
