"""Synthetic-only regression for a guarded, non-release Word Web candidate."""
import hashlib, json, sys, tempfile, unittest
from pathlib import Path
from zipfile import ZipFile
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree as E

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main';Q=lambda n:f'{{{W}}}{n}';N={'w':W}
def field(p,instr,cache,locked=False):
    f=OxmlElement('w:fldSimple'); f.set(qn('w:instr'),instr)
    if locked:f.set(qn('w:fldLock'),'1')
    r=OxmlElement('w:r');t=OxmlElement('w:t');t.text=cache;r.append(t);f.append(r);p._p.append(f)
def complex_field(p,instr,cache):
    for kind,text in [('begin',None),('instrText',instr),('separate',None),('t',cache),('end',None)]:
        r=OxmlElement('w:r')
        if kind in ('begin','separate','end'):
            q=OxmlElement('w:fldChar');q.set(qn('w:fldCharType'),kind)
        else:q=OxmlElement('w:'+kind);q.text=text
        r.append(q);p._p.append(r)
def numbering(s,fmt,start):
    x=OxmlElement('w:pgNumType');x.set(qn('w:fmt'),fmt);x.set(qn('w:start'),str(start));s._sectPr.find(Q("cols")).addprevious(x)
def make_source(path,*,odd_even=False,even_dynamic=False,even_missing=False,first=False,locked=False,
                chapter_break=True,duplicate=False,section_start=WD_SECTION.NEW_PAGE,custom=False,
                derived=False,front_chapter=False,section_extra=False,global_note_restart=False,
                preceding_break=False,footer_missing=False,complex_header=False,mixed_cache=False,style_break=False,
                even_different_mode=False,other_body_section=False):
    d=Document(); d.settings.odd_and_even_pages_header_footer=odd_even
    style=d.styles['Heading 1']
    if custom:style=d.styles.add_style('Anonymous chapters',WD_STYLE_TYPE.PARAGRAPH)
    if derived:
        other=d.styles.add_style('Derived chapter',WD_STYLE_TYPE.PARAGRAPH);other.base_style=style
    if style_break:style.paragraph_format.page_break_before=True
    code=' STYLEREF "Anonymous chapters" \\* MERGEFORMAT ' if custom else ' STYLEREF 1 '
    d.add_paragraph('Cover test')
    s=d.add_section(WD_SECTION.NEW_PAGE)
    d.add_paragraph('Front matter',style=style if front_chapter else None)
    numbering(s,'upperRoman',1);s.footer.is_linked_to_previous=False
    field(s.footer.paragraphs[0],' PAGE \\* ROMAN ','I')
    if odd_even:
        s.even_page_footer.is_linked_to_previous=False;field(s.even_page_footer.paragraphs[0],' PAGE \\* ROMAN ','I')
    s=d.add_section(section_start);old=s._sectPr.find(Q('pgNumType'))
    if old is not None:s._sectPr.remove(old)
    numbering(s,'decimal',1)
    s.header.is_linked_to_previous=False
    if complex_header:complex_field(s.header.paragraphs[0],code,'Second heading')
    else:field(s.header.paragraphs[0],code,'Second heading',locked=locked)
    if mixed_cache:
        f=s.header.paragraphs[0]._p.xpath('.//w:fldSimple')[0]
        r=OxmlElement('w:r');pr=OxmlElement('w:rPr');pr.append(OxmlElement('w:b'));r.append(pr)
        t=OxmlElement('w:t');t.text='Different format';r.append(t);f.append(r)
    s.footer.is_linked_to_previous=False
    if not footer_missing:field(s.footer.paragraphs[0],' PAGE \\* ARABIC ','1')
    if odd_even:
        if not even_missing:
            s.even_page_header.is_linked_to_previous=False
            p=s.even_page_header.paragraphs[0]
            if even_dynamic:field(p,code+' \\l ' if even_different_mode else code,'Second heading')
            else:p.add_run('Preserved institutional header')
        s.even_page_footer.is_linked_to_previous=False
        field(s.even_page_footer.paragraphs[0],' PAGE \\* ARABIC ','1')
    if first:s.different_first_page_header_footer=True
    if section_extra:s._sectPr.append(OxmlElement('w:lineNumType'))
    if global_note_restart:
        pr=OxmlElement('w:footnotePr');nr=OxmlElement('w:numRestart');nr.set(qn('w:val'),'eachSect');pr.append(nr)
        d.settings.element.append(pr)
    d.add_paragraph('First heading',style=style)
    p=d.add_paragraph('First content and test note')
    if preceding_break:p.add_run().add_break(WD_BREAK.PAGE)
    p=d.add_paragraph('First heading' if duplicate else 'Second heading',style=other if derived else style)
    p.paragraph_format.page_break_before=chapter_break
    d.add_paragraph('Second content')
    if other_body_section:d.add_section(WD_SECTION.NEW_PAGE);d.add_paragraph('Unresolved extension')
    d.save(path)

def status(src,dst,sha=None,body=3):
    from word_web_header_candidate import prepare_candidate
    return prepare_candidate(src,dst,expected_sha256=sha or hashlib.sha256(src.read_bytes()).hexdigest(),body_start_section=body)

class HeaderCandidateTests(unittest.TestCase):
    def case(self,**kwargs):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        a,b=Path(td.name)/'source.docx',Path(td.name)/'candidate.docx'
        make_source(a,**kwargs);return a,b

    def test_splits_only_existing_explicit_page_boundary_and_continues_numbering(self):
        a,b=self.case(); prior=a.read_bytes()
        result=status(a,b)
        self.assertEqual(result['status'],'candidate_requires_native_review',result)
        self.assertFalse(result['native_verified']);self.assertFalse(result['submission_ready']);self.assertFalse(result['toc_repair'])
        self.assertEqual(prior,a.read_bytes())
        d=Document(b)
        self.assertEqual(len(d.sections),4)
        self.assertEqual([s._sectPr.xpath('./w:pgNumType/@w:start') for s in d.sections], [[],['1'],['1'],[]])
        self.assertEqual([s.header.paragraphs[0]._p.xpath('.//w:fldSimple/w:r/w:t/text()') for s in d.sections[2:]],[['First heading'],['Second heading']])
        self.assertEqual([s.header.paragraphs[0]._p.xpath('.//w:fldSimple/@w:instr') for s in d.sections[2:]],[[' STYLEREF 1 ']]*2)
        with ZipFile(a) as za,ZipFile(b) as zb:
            self.assertIsNone(zb.testzip())
            self.assertEqual([name for name in za.namelist() if za.read(name)!=zb.read(name)],['[Content_Types].xml','word/document.xml','word/_rels/document.xml.rels'])

    def test_custom_styles_and_static_even_header_unchanged(self):
        a,b=self.case(custom=True,odd_even=True)
        r=status(a,b)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        d=Document(b)
        self.assertTrue(d.settings.odd_and_even_pages_header_footer)
        self.assertEqual([s.even_page_header.paragraphs[0].text for s in d.sections[2:]],['Preserved institutional header']*2)
        self.assertEqual(len(set(s.even_page_header.part.partname for s in d.sections[2:])),1)
        self.assertEqual([s.header.paragraphs[0]._p.xpath('.//w:fldSimple/w:r/w:t/text()') for s in d.sections[2:]],[['First heading'],['Second heading']])

    def test_both_dynamic_parities_gain_independent_cache(self):
        a,b=self.case(odd_even=True,even_dynamic=True)
        r=status(a,b)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        d=Document(b)
        self.assertEqual([s.even_page_header.paragraphs[0]._p.xpath('.//w:fldSimple/w:r/w:t/text()') for s in d.sections[2:]],[['First heading'],['Second heading']])
        self.assertEqual(len(set(s.even_page_header.part.partname for s in d.sections[2:])),2)

    def test_bound_school_section_plan_recompiled_and_old_plan_invalid(self):
        from section_model import compile_section_plan,audit_plan_against_docx
        from word_web_header_candidate import prepare_candidate
        a,b=self.case()
        spec={"page":{"page_number":{"body_format":"decimal","front_matter_format":"roman_upper",
              "body_start_selector":{"strategy":"section_index","section_index":3},
              "front_matter_start_selector":{"strategy":"section_index","section_index":2}}}}
        old=compile_section_plan(spec,a);self.assertTrue(old["valid"])
        self.assertEqual(audit_plan_against_docx(old,a),[])
        specpath=a.parent/"synthetic-format-spec.json";specpath.write_text(json.dumps(spec))
        binding=hashlib.sha256(specpath.read_bytes()).hexdigest()
        result=prepare_candidate(a,b,expected_sha256=hashlib.sha256(a.read_bytes()).hexdigest(),
              body_start_section=3,format_spec=specpath,expected_format_spec_sha256=binding)
        self.assertEqual(result["status"],"candidate_requires_native_review",result)
        self.assertEqual(result["school_section_plan_status"],"verified_same_format_spec")
        self.assertEqual(result["format_spec_sha256"],binding)
        self.assertEqual(audit_plan_against_docx(compile_section_plan(spec,b),b),[])
        self.assertIn("section_count_mismatch",[x["code"] for x in audit_plan_against_docx(old,b)])
        c=b.with_name("wrong-spec.docx")
        r=prepare_candidate(a,c,expected_sha256=hashlib.sha256(a.read_bytes()).hexdigest(),
               body_start_section=3,format_spec=specpath,expected_format_spec_sha256='0'*64)
        self.assertEqual(r["status"],"hold");self.assertFalse(c.exists())

    def test_explicit_school_page_break_and_appendix_parity_authority_holds(self):
        from word_web_header_candidate import prepare_candidate
        base={"page":{"page_number":{"body_format":"decimal","front_matter_format":"roman_upper",
              "body_start_selector":{"strategy":"section_index","section_index":3},
              "front_matter_start_selector":{"strategy":"section_index","section_index":2}}}}
        positive_or_ambiguous_authority=[
            {"roles":{"heading_1":{"paragraph":{"page_break_before":True}}}},
            {"roles":{"heading_1":{"paragraph":{"page_break_before":False}}}},
            {"roles":{"appendix_heading_1":{"paragraph":{"page_break_before":True}}}},
            {"requirements":[{"role":"heading_1","properties":{"paragraph":{"page_break_before":True}}}]},
            {"requirements":[{"role":"appendices","properties":{"page_break_each":True}}]},
            {"appendices":{"page_break_each":True}},
            {"appendices":{"start_on_odd_page":True}},
            {"appendices":{"required_page_parity":"odd"}},
            {"requirements":[{"role":"appendices","properties":{"section_start_type":"evenPage"}}]},
        ]
        for extra in positive_or_ambiguous_authority:
            with self.subTest(extra=extra):
                a,b=self.case();raw=a.read_bytes()
                specpath=a.parent/"bound-conflicting-spec.json"
                specpath.write_text(json.dumps({**base,**extra}))
                r=prepare_candidate(a,b,expected_sha256=hashlib.sha256(raw).hexdigest(),
                     body_start_section=3,format_spec=specpath,
                     expected_format_spec_sha256=hashlib.sha256(specpath.read_bytes()).hexdigest())
                self.assertEqual(r["status"],"hold",r)
                self.assertTrue(any("school_page_boundary_authority" in x for x in r["findings"]),r)
                self.assertFalse(b.exists());self.assertEqual(a.read_bytes(),raw)

    def test_complex_unlocked_field_retains_controls_and_format(self):
        a,b=self.case(complex_header=True)
        r=status(a,b)
        self.assertEqual(r['status'],'candidate_requires_native_review',r)
        d=Document(b)
        for s,title in zip(d.sections[2:],['First heading','Second heading']):
            p=s.header.paragraphs[0]._p
            self.assertEqual(p.xpath('.//w:fldChar/@w:fldCharType'),['begin','separate','end'])
            self.assertEqual(p.xpath('.//w:instrText/text()'),[' STYLEREF 1 '])
            self.assertEqual(p.xpath('.//w:t/text()'),[title])

    def test_unsupported_variants_fail_without_output(self):
        for kw in [{'odd_even':True,'even_missing':True},{'first':True},{'locked':True},{'chapter_break':False},
                   {'duplicate':True},{'section_start':WD_SECTION.ODD_PAGE},{'section_start':WD_SECTION.CONTINUOUS},
                   {'derived':True},{'front_chapter':True},{'section_extra':True},{'global_note_restart':True},
                   {'preceding_break':True},{'footer_missing':True},{'mixed_cache':True},{'style_break':True},
                   {'odd_even':True,'even_dynamic':True,'even_different_mode':True},{'other_body_section':True}]:
            with self.subTest(kw=kw):
                a,b=self.case(**kw);r=status(a,b)
                self.assertEqual(r['status'],'hold',r)
                self.assertFalse(b.exists());self.assertTrue(r['findings'])

    def test_wrong_source_binding_or_body_scope_preserve_everything(self):
        for body,sha in [(3,'0'*64),(2,None),(4,None)]:
            a,b=self.case();r=status(a,b,sha,body)
            self.assertEqual(r['status'],'hold',r);self.assertFalse(b.exists())

    def test_never_overwrite_existing_candidate_or_source(self):
        a,b=self.case();b.write_bytes(b'KEEP')
        self.assertEqual(status(a,b)['status'],'hold')
        self.assertEqual(b.read_bytes(),b'KEEP')
        raw=a.read_bytes();self.assertEqual(status(a,a)['status'],'hold');self.assertEqual(a.read_bytes(),raw)


class HeadingNumberControlTests(unittest.TestCase):
    """One operand only on the new active chapters of an anonymous control."""
    named = ' STYLEREF "Heading 1" '
    numbered = ' STYLEREF 1 '

    def fixture(self, *, code=None, **opts):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        a,b=Path(td.name)/'source.docx',Path(td.name)/'probe.docx'
        make_source(a,complex_header=True,**opts)
        doc=Document(a)
        node=doc.sections[-1].header._element.xpath('.//w:instrText')[0]
        node.text=self.named if code is None else code
        node.set('{http://www.w3.org/XML/1998/namespace}space','preserve')
        doc.save(a)
        return a,b

    def run_probe(self,a,b,**opts):
        from word_web_header_candidate import prepare_candidate
        return prepare_candidate(a,b,body_start_section=3,
                                 expected_sha256=hashlib.sha256(a.read_bytes()).hexdigest(),
                                 anonymous_heading_one_number=opts.pop('mode',True),**opts)

    def reject(self,a,b,**opts):
        original=a.read_bytes()
        result=self.run_probe(a,b,**opts)
        self.assertEqual(result['status'],'hold',result)
        self.assertTrue(result['findings'])
        self.assertFalse(result['native_verified'] or result['submission_ready'] or b.exists())
        self.assertEqual(a.read_bytes(),original)
        return result['findings']

    def test_delta_bound_to_new_chapter_parts_only(self):
        a,b=self.fixture()
        normal=a.with_name('normal.docx')
        original=a.read_bytes()
        first=status(a,normal)
        self.assertEqual(first['status'],'candidate_requires_native_review',first)
        self.assertNotIn('operand_control',first)
        result=self.run_probe(a,b)
        self.assertEqual(result['status'],'candidate_requires_native_review',result)
        self.assertFalse(result['native_verified'] or result['submission_ready'] or result['toc_repair'])
        self.assertEqual(a.read_bytes(),original)
        control=result['operand_control']
        self.assertEqual(control['before'],self.named)
        self.assertEqual(control['after'],self.numbered)
        self.assertTrue(control['anonymous_only'])
        self.assertEqual(result['school_section_plan_status'],'not_supplied_diagnostic_candidate_only')
        active={str(s.header.part.partname)[1:] for s in Document(b).sections[2:]}
        self.assertEqual(len(active),2)
        self.assertEqual(active,set(result['new_members']))
        self.assertEqual(active,set(control['parts']))
        with ZipFile(normal) as prev, ZipFile(b) as test, ZipFile(a) as source:
            self.assertEqual(prev.namelist(),test.namelist())
            self.assertEqual(test.read('word/header1.xml'),source.read('word/header1.xml'))
            for n in prev.namelist():
                old,new=prev.read(n),test.read(n)
                if n not in active:
                    self.assertEqual(new,old,n)
                    continue
                self.assertEqual(old.count(self.named.encode()),1)
                self.assertEqual(new,old.replace(self.named.encode(),self.numbered.encode()),n)
                self.assertEqual(control['parts'][n],{
                    'before_sha256':hashlib.sha256(old).hexdigest(),
                    'after_sha256':hashlib.sha256(new).hexdigest()})

    def test_refuses_wrong_argument_type_alias_and_school_spec(self):
        a,b=self.fixture()
        for mode in (1,'true',None):
            with self.subTest(mode=mode):self.reject(a,b,mode=mode)
        spec=a.with_suffix('.json');spec.write_bytes(b'{}')
        self.assertIn('anonymous_operand_school_scope',self.reject(a,b,format_spec=spec,
                      expected_format_spec_sha256=hashlib.sha256(spec.read_bytes()).hexdigest()))
        alias=a.with_name('alias.docx');alias.symlink_to(a)
        self.assertIn('anonymous_operand_source_alias',self.reject(alias,b))

    def test_rejects_unknown_instruction_semantics(self):
        for code in (self.numbered,' STYLEREF "Heading 1" \\l ',' STYLEREF "Heading 1" \\* MERGEFORMAT ',
                     ' STYLEREF "Heading 1" \\p '):
            with self.subTest(code=code):self.reject(*self.fixture(code=code))
        self.reject(*self.fixture(code=' STYLEREF "Anonymous chapters" ',custom=True))
        self.reject(*self.fixture(odd_even=True))

    def test_rejects_ambiguous_style_id_alias_or_outline(self):
        for problem in ('custom','outline','duplicate','numeric_id','numeric_alias','name_alias','another_level_zero','auto_style'):
            with self.subTest(problem=problem):
                a,b=self.fixture()
                doc=Document(a);h=doc.styles['Heading 1'].element;other=doc.styles['Heading 2'].element
                if problem=='custom': h.set(Q('customStyle'),'true')
                if problem=='auto_style':h.append(E.Element(Q('autoRedefine')))
                if problem=='outline': h.xpath('./w:pPr/w:outlineLvl')[0].set(Q('val'),'1')
                if problem=='duplicate': h.append(E.Element(Q('name'),{Q('val'):'Other'}))
                if problem=='numeric_id':other.set(Q('styleId'),'1')
                if problem.endswith('_alias'):
                    other.append(E.Element(Q('aliases'),{Q('val'):'X, 1' if problem=='numeric_alias' else 'X, HeaDing 1'}))
                if problem=='another_level_zero':other.xpath('./w:pPr/w:outlineLvl')[0].set(Q('val'),'0')
                doc.save(a)
                self.reject(a,b)

    def test_refuses_split_revision_dirty_protection_and_additional_fields(self):
        for case in ('split','protection_zero','dirty','lock','tracking_zero','body_field','header_comment'):
            with self.subTest(case=case):
                a,b=self.fixture()
                doc=Document(a);hdr=doc.sections[-1].header._element
                if case=='split':
                    node=hdr.xpath('.//w:instrText')[0];node.text=' STYLEREF '
                    r=OxmlElement('w:r');j=OxmlElement('w:instrText');j.text='"Heading 1" ';r.append(j)
                    node.getparent().addnext(r)
                if case=='dirty':hdr.xpath('.//w:fldChar')[0].set(Q('dirty'),'1')
                if case=='lock':hdr.xpath('.//w:fldChar')[0].set(Q('fldLock'),'1')
                if case=='protection_zero':doc.settings.element.append(E.Element(Q('documentProtection'),{Q('enforcement'):'0'}))
                if case=='tracking_zero':doc.settings.element.append(E.Element(Q('trackRevisions'),{Q('val'):'0'}))
                if case=='body_field':field(doc.paragraphs[0],' TOC \\o "1-3" ','Example')
                if case=='header_comment':hdr.xpath('.//w:instrText')[0].append(E.Comment('ambiguous'))
                doc.save(a)
                self.reject(a,b)

    def test_does_not_rebind_automatic_style_updates_or_linked_templates(self):
        for flag in ('updateFields','linkStyles'):
            with self.subTest(setting=flag):
                a,b=self.fixture()
                d=Document(a)
                d.settings.element.append(E.Element(Q(flag),{Q('val'):'true'}))
                d.save(a)
                self.reject(a,b)

    def test_never_clobbers_a_preexisting_numeric_target(self):
        a,b=self.fixture()
        b.write_bytes(b'keep')
        self.assertEqual(self.run_probe(a,b)['status'],'hold')
        self.assertEqual(b.read_bytes(),b'keep')
        self.assertEqual(self.run_probe(a,a)['status'],'hold')

    def test_cli_switch_is_explicit(self):
        import subprocess
        a,b=self.fixture()
        proc=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve().parents[1]/'scripts'/'word_web_header_candidate.py'),
                             str(a),str(b),'--source-sha256',hashlib.sha256(a.read_bytes()).hexdigest(),
                             '--body-start-section','3','--anonymous-heading-one-number'],capture_output=True)
        self.assertEqual(proc.returncode,0,proc.stderr.decode())
        r=json.loads(proc.stdout)
        self.assertEqual(r['candidate_sha256'],hashlib.sha256(b.read_bytes()).hexdigest())
        self.assertTrue(r['operand_control']['anonymous_only'])
        self.assertFalse(r['submission_ready'] or r['native_verified'])

if __name__=='__main__':unittest.main()
