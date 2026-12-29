"""Independent structural diagnostics must never act as interactive or PDF receipts."""
from hashlib import sha256
import json
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from docx import Document
from docx.oxml.ns import qn
from tests.test_native_toc_folio_gate import docfile, node

ROOT = Path(__file__).resolve().parents[1]


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def pair(a, b):
    from native_toc_cache_diagnostic import compare
    return compare(a, b, before_sha=sha(a), after_sha=sha(b))


class SavedTocPairTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.saved = [Path(tmp.name) / name for name in ("control.docx", "after.docx")]

    def test_cache_changes_are_distinct_from_actual_printer_labels(self):
        docfile(self.src, page="VII", second="25")
        docfile(self.saved, page="1", second="3")
        initial = [sha(p) for p in (self.src, self.saved)]
        data = pair(self.src, self.saved)
        self.assertEqual(data["status"], "diagnostic_only", data)
        self.assertTrue(data["comparison"]["numbering_equal"])
        self.assertEqual(data["comparison"]["operation_shape"], "toc_present_in_both")
        self.assertEqual([(d["before"], d["after"]) for d in data["comparison"]["cache_changes"]],
                         [("VII", "1"), ("25", "3")])
        for key in ("native_verified", "submission_ready", "interactive_click_verified",
                    "whole_refresh_verified", "printed_folios_verified"):
            self.assertFalse(data[key])
        for tag in ("before", "after"):
            row = data[tag]["rows"][0]
            self.assertEqual(row["field_path"], ["TOC","HYPERLINK","PAGEREF"])
            self.assertEqual(row["target_section"], 1)
            self.assertIsNone(row["physical_page"])
            self.assertIsNone(row["printed_footer"])
            self.assertEqual(data[tag]["sections"][0]["stories"]["footer"]["default"]["fields"][0]["cache"], "I")
        self.assertEqual(initial, [sha(p) for p in (self.src, self.saved)])

    def test_no_toc_control_can_be_observed_without_granting_formal_scope(self):
        d = Document()
        d.add_paragraph("CONTENTS")
        d.add_paragraph("")
        d.add_heading("Afterword", 1)
        d.save(self.src)
        docfile(self.saved)
        result = pair(self.src, self.saved)
        self.assertEqual(result["status"], "diagnostic_only", result)
        self.assertEqual(result["before"]["toc_count"], 0)
        self.assertEqual(result["after"]["toc_count"], 1)
        self.assertEqual(result["comparison"]["operation_shape"], "toc_added")
        self.assertEqual(result["comparison"]["cache_changes"], [])
        self.assertEqual(result["after"]["rows"][0]["cached_folio"], "12")

    def test_duplicate_toc_styles_are_reported_without_changing_the_gate(self):
        from native_toc_folio_gate import source_rows
        docfile(self.src)
        docfile(self.saved)
        d = Document(self.saved)
        for sid, label in (("original", "TOC 1"), ("second", "toc 1")):
            style = node("style", type="paragraph", styleId=sid)
            style.append(node("name", val=label))
            d.styles.element.append(style)
        d.save(self.saved)
        with self.assertRaisesRegex(ValueError, "toc_style_definition_ambiguous"):
            source_rows(Document(self.saved))
        result = pair(self.src, self.saved)
        after = result["after"]
        self.assertEqual(after["strict_source_issue"], "toc_style_definition_ambiguous")
        self.assertEqual(after["duplicate_toc_styles"]["toc1"], {"original": 0, "second": 0})
        self.assertEqual(after["rows"][0]["cached_folio"], "12")
        with self.assertRaisesRegex(ValueError, "toc_style_definition_ambiguous"):
            source_rows(Document(self.saved))

    def title_pair(self):
        from native_toc_cache_diagnostic import compare
        return compare(self.src, self.saved, before_sha=sha(self.src), after_sha=sha(self.saved),
                       title_context=True)

    def test_literal_titles_and_duplicate_styles_are_independent_observations(self):
        from native_toc_folio_gate import source_rows
        d = Document()
        d.add_paragraph("CONTENTS")
        d.add_paragraph()
        d.save(self.src)
        docfile(self.saved)
        d = Document(self.saved)
        paragraphs = list(d.paragraphs)
        control, content = node("sdt"), node("sdtContent")
        control.append(content)
        paragraphs[1]._p.addprevious(control)
        title = node("p")
        title.append(node("bookmarkStart", name="titleMark", id="70"))
        for value in ("Table of ", "Contents"):
            run, text = node("r"), node("t")
            text.text = value
            run.append(text)
            title.append(run)
        title.append(node("bookmarkEnd", id="70"))
        content.append(title)
        for p in paragraphs[1:3]:
            content.append(p._p)
        for sid, label in (("26", "toc 1"), ("165", "TOC 1")):
            style = node("style", type="paragraph", styleId=sid)
            style.append(node("name", val=label))
            d.styles.element.append(style)
        paragraphs[2]._p.get_or_add_pPr().insert(0, node("pStyle", val="26"))
        d.save(self.saved)
        before = sha(self.src), sha(self.saved)
        result = self.title_pair()
        self.assertEqual(result["status"], "diagnostic_only", result)
        self.assertEqual(result["after"]["duplicate_toc_styles"]["toc1"], {"26": 1, "165": 0})
        self.assertEqual(result["after"]["strict_source_issue"], "toc_style_definition_ambiguous")
        self.assertEqual(result["comparison"]["literal_title_counts"], {"before": 1, "after": 2})
        self.assertEqual(result["before"]["literal_directory_titles"][0]["position"], "no_toc")
        titles = result["after"]["literal_directory_titles"]
        self.assertEqual([(r["text"], r["position"], r["container"], r["shares_toc_control"])
                          for r in titles], [("CONTENTS", "before", "body", False),
                                             ("Table of Contents", "before", "content_control", True)])
        self.assertEqual([t["section"] for t in titles], [1, 1])
        self.assertEqual(len({t["source_xpath"] for t in titles}), 2)
        plain = pair(self.src, self.saved)
        del result["comparison"]["literal_title_counts"]
        for key in ("before", "after"):
            del result[key]["literal_directory_titles"]
        self.assertEqual(result, plain)
        self.assertEqual(before, (sha(self.src), sha(self.saved)))
        self.assertFalse(result["native_verified"] or result["submission_ready"]
                         or result["interactive_click_verified"])
        with self.assertRaisesRegex(ValueError, "toc_style_definition_ambiguous"):
            source_rows(Document(self.saved))

    def test_literal_title_inventory_skips_field_caches_table_cells_and_mixed_markup(self):
        from tests.test_native_toc_folio_gate import field
        d = Document()
        d.add_paragraph("目录")
        d.add_table(rows=1, cols=1).cell(0, 0).text = "Contents"
        field(d.add_paragraph(), ' IF 1 = 1 "ok" "no" ')
        d.add_paragraph("Table of contents")
        d.add_paragraph().add_run()._r.append(node("fldChar", fldCharType="end"))
        d.add_paragraph("Contents").add_run().add_break()
        p = d.add_paragraph()._p
        simple = node("fldSimple", instr=" REF title ")
        run, text = node("r"), node("t")
        text.text = "Contents"
        run.append(text)
        simple.append(run)
        p.append(simple)
        d.save(self.src)
        docfile(self.saved)
        result = self.title_pair()
        self.assertEqual(result["status"], "diagnostic_only", result)
        self.assertEqual([v["text"] for v in result["before"]["literal_directory_titles"]], ["目录"])
        self.assertEqual(result["comparison"]["literal_title_counts"], {"before": 1, "after": 1})

    def test_literal_titles_do_not_bind_a_different_content_control_or_infer_a_command(self):
        docfile(self.src)
        d = Document(self.src)
        p = d.paragraphs[0]._p
        control, content = node("sdt"), node("sdtContent")
        control.append(content)
        p.addprevious(control)
        content.append(p)
        d.add_paragraph("目錄")
        d.save(self.saved)
        result = self.title_pair()
        self.assertEqual(result["status"], "diagnostic_only", result)
        rows = result["after"]["literal_directory_titles"]
        self.assertEqual([(r["container"], r["position"], r["shares_toc_control"]) for r in rows],
                         [("content_control", "before", False), ("body", "after", False)])
        self.assertFalse(result["whole_refresh_verified"])
        self.assertEqual(result["after"]["strict_source_issue"], "toc_scope_unbound_directory_title")
        self.assertEqual(result["comparison"]["cache_changes"], [])

    def test_literal_titles_are_reported_by_cli_with_hash_binding(self):
        docfile(self.src)
        docfile(self.saved)
        d = Document(self.saved)
        d.paragraphs[0].insert_paragraph_before("目录")
        d.save(self.saved)
        cli = ROOT / "scripts/native_toc_cache_diagnostic.py"
        command = [sys.executable, str(cli), str(self.src), str(self.saved), "--title-context",
                   "--before-sha256", sha(self.src), "--after-sha256", sha(self.saved)]
        good = subprocess.run(command, capture_output=True)
        self.assertEqual(good.returncode, 0, good.stderr)
        report = json.loads(good.stdout)
        self.assertEqual(report["comparison"]["literal_title_counts"], {"before": 1, "after": 2})
        self.assertEqual(report["after"]["strict_source_issue"], "toc_scope_unbound_directory_title")
        bad = subprocess.run([*command[:-1], "0"*64], capture_output=True)
        self.assertEqual(bad.returncode, 2)
        self.assertNotIn("after", json.loads(bad.stdout))
        self.assertFalse(json.loads(bad.stdout)["submission_ready"])

    def test_orphan_anchor_malformed_field_and_hash_mismatch_hold(self):
        from native_toc_cache_diagnostic import compare
        docfile(self.src)
        docfile(self.saved, bad_anchor=True)
        self.assertEqual(pair(self.src, self.saved)["status"], "hold")
        self.assertEqual(compare(self.src, self.saved, before_sha="a"*64,
                                 after_sha=sha(self.saved))["status"], "hold")
        docfile(self.saved)
        doc = Document(self.saved)
        doc.paragraphs[-1].add_run()._r.append(node("fldChar", fldCharType="end"))
        doc.save(self.saved)
        self.assertEqual(pair(self.src, self.saved)["status"], "hold")

    def test_same_text_and_order_do_not_establish_target_identity(self):
        docfile(self.src, page="VII")
        docfile(self.saved, page="2")
        doc = Document(self.saved)
        body = doc._element.body
        for n in body.xpath(".//w:instrText"):
            n.text = re.sub(r"\ba\b", "b", n.text)
        body.xpath(".//w:bookmarkStart")[0].set(qn("w:name"), "b")
        doc.save(self.saved)
        result = pair(self.src, self.saved)
        self.assertEqual(result["status"], "diagnostic_only", result)
        self.assertEqual(result["comparison"]["cache_changes"], [])
        self.assertEqual(result["comparison"]["unmatched_before"], ["a"])
        self.assertEqual(result["comparison"]["unmatched_after"], ["b"])

    def test_cli_records_settings_separately_and_never_implies_refresh(self):
        docfile(self.src)
        docfile(self.saved)
        d = Document(self.saved)
        mode = d.settings.element.xpath(".//w:compatSetting[@w:name='compatibilityMode']")[0]
        mode.set(qn("w:val"), "15")
        d.save(self.saved)
        cmd = [sys.executable, str(ROOT / "scripts/native_toc_cache_diagnostic.py"),
               str(self.src), str(self.saved), "--before-sha256", sha(self.src),
               "--after-sha256", sha(self.saved)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result["after"]["settings"]["compatibility_mode"], "15")
        self.assertNotEqual(result["before"]["settings"]["sha256"], result["after"]["settings"]["sha256"])
        self.assertFalse(result["whole_refresh_verified"])

    def test_automatically_reassigned_target_names_never_fake_a_folio_change(self):
        docfile(self.src, page="25", second="26")
        source = Document(self.src)
        for n in source._element.body.xpath(".//w:instrText"):
            n.text = re.sub(r"\ba\b", "_Toc11", n.text)
            n.text = re.sub(r"\bb\b", "_Toc12", n.text)
        for i, marker in enumerate(source._element.body.xpath(".//w:bookmarkStart"), 11):
            marker.set(qn("w:name"), "_Toc" + str(i))
        source.save(self.src)
        for n in source._element.body.xpath(".//w:instrText"):
            n.text = n.text.replace("_Toc11", "_TMP").replace("_Toc12", "_Toc11").replace("_TMP", "_Toc12")
        for i, marker in enumerate(source._element.body.xpath(".//w:bookmarkStart")):
            marker.set(qn("w:name"), "_Toc" + str(12-i))
        source.save(self.saved)
        result = pair(self.src, self.saved)
        self.assertEqual(result["status"], "diagnostic_only")
        self.assertFalse(result["comparison"]["cache_changes"])
        self.assertEqual(set(result["comparison"]["unmatched_before"]), {"_Toc11", "_Toc12"})
        self.assertEqual(set(result["comparison"]["unmatched_after"]), {"_Toc11", "_Toc12"})

    def test_ambiguous_package_bindings_and_invalid_xml_remain_unresolved(self):
        from zipfile import ZipFile
        from lxml import etree as ET
        from copy import deepcopy
        docfile(self.src)
        for case in ("duplicate-rel", "duplicate-setting", "malformed-id", "alias", "case-alias",
                     "no-body", "invalid-level"):
            with self.subTest(case=case):
                with ZipFile(self.src) as original, ZipFile(self.saved, "w") as target:
                    for name in original.namelist():
                        raw = original.read(name)
                        if case == "duplicate-rel" and name == "word/_rels/document.xml.rels":
                            root = ET.fromstring(raw)
                            root.append(deepcopy(root[-1]))
                            raw = ET.tostring(root)
                        if case == "duplicate-setting" and name == "word/settings.xml":
                            root = ET.fromstring(raw)
                            root.append(node("updateFields", val="true"))
                            root.append(node("updateFields", val="false"))
                            raw = ET.tostring(root)
                        if name == "word/document.xml":
                            root = ET.fromstring(raw)
                            body = root.find(qn("w:body"))
                            first = body[0]
                            if case == "malformed-id":
                                for k in ("bookmarkStart", "bookmarkEnd"):
                                    next(body.iter(qn("w:" + k))).set(qn("w:id"), "bad-id")
                            if case in ("alias", "case-alias"):
                                token, name2 = ("01", "Other") if case == "alias" else ("12", "A")
                                first.append(node("bookmarkStart", name=name2, id=token))
                                first.append(node("bookmarkEnd", id=token))
                            if case == "no-body":
                                root.remove(body)
                            if case == "invalid-level":
                                head = next(body.iter(qn("w:bookmarkStart"))).getparent()
                                head.find(qn("w:pPr")).append(node("outlineLvl"))
                            raw = ET.tostring(root)
                        target.writestr(name, raw)
                result = pair(self.src, self.saved)
                self.assertEqual(result["status"], "hold")
                self.assertFalse(result["native_verified"])

    def test_standalone_simple_field_and_write_protection_are_separate_from_toc(self):
        docfile(self.src)
        d = Document(self.src)
        free = node("fldSimple", instr=" PAGEREF a \\h ")
        run = node("r")
        number = node("t")
        number.text = "12"
        run.append(number)
        free.append(run)
        d.add_paragraph()._p.append(free)
        d.settings.element.append(node("writeProtection"))
        d.save(self.saved)
        after = pair(self.src, self.saved)["after"]
        self.assertEqual(len(after["rows"]), 1)
        self.assertTrue(after["settings"]["protection_markup"])
        self.assertEqual(after["standalone_fields"][0]["cache"], "12")

    def test_same_section_identical_headings_are_never_paired_by_auto_bookmark_alone(self):
        docfile(self.src, page="25", second="26", same_page=True)
        d = Document(self.src)
        for node in d._element.body.xpath(".//w:t"):
            if node.text == "Other chapter":
                node.text = "Afterword"
        for instr in d._element.body.xpath(".//w:instrText"):
            instr.text = re.sub(r"\b[ab]\b", lambda m: "_Toc11" if m[0] == "a" else "_Toc12", instr.text)
        for i, mark in enumerate(d._element.body.xpath(".//w:bookmarkStart"), 11):
            mark.set(qn("w:name"), "_Toc" + str(i))
        d.save(self.src)
        for instr in d._element.body.xpath(".//w:instrText"):
            instr.text = instr.text.replace("_Toc11", "_TMP").replace("_Toc12", "_Toc11").replace("_TMP", "_Toc12")
        for i, mark in enumerate(d._element.body.xpath(".//w:bookmarkStart")):
            mark.set(qn("w:name"), "_Toc" + str(12-i))
        d.save(self.saved)
        report = pair(self.src, self.saved)
        self.assertEqual(report["status"], "diagnostic_only", report)
        self.assertFalse(report["comparison"]["cache_changes"])
        self.assertEqual(len(report["comparison"]["unmatched_after"]), 2)
        self.assertEqual(len(report["comparison"]["unmatched_before"]), 2)

    def test_nested_conditional_fields_are_not_standalone_link_controls(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src)
        for outer in ("simple", "complex"):
            for inner in ("simple", "complex"):
                with self.subTest(outer=outer, inner=inner):
                    d = Document(self.src)
                    p = d.add_paragraph()
                    if outer == "complex":
                        field(p, " IF 1 = 1 ")
                    if inner == "simple":
                        simple = node("fldSimple", instr=" PAGEREF a \\h ")
                        run = node("r")
                        number = node("t")
                        number.text = "12"
                        run.append(number)
                        simple.append(run)
                        p._p.append(simple)
                    else:
                        field(p, " PAGEREF a \\h ", "12")
                    if outer == "complex":
                        p.add_run()._r.append(node("fldChar", fldCharType="end"))
                    else:
                        parent = node("fldSimple", instr=" IF 1 = 1 ")
                        for item in list(p._p):
                            parent.append(item)
                        p._p.append(parent)
                    d.save(self.saved)
                    report = pair(self.src, self.saved)
                    self.assertEqual(report["status"], "diagnostic_only", report)
                    self.assertFalse(report["after"]["standalone_fields"])

    def test_explicit_story_hash_identifies_the_raw_saved_member(self):
        from zipfile import ZipFile
        docfile(self.src)
        with ZipFile(self.src) as src, ZipFile(self.saved, "w") as new:
            for name in src.namelist():
                data = src.read(name)
                if name.startswith("word/footer"):
                    data = data.split(b"?>", 1)[-1].lstrip()
                new.writestr(name, data)
        report = pair(self.src, self.saved)
        self.assertEqual(report["status"], "diagnostic_only", report)
        for side in ("before", "after"):
            story = report[side]["sections"][0]["stories"]["footer"]["default"]
            self.assertEqual(story["sha256"], report[side]["xml_parts"][story["part"]])

    def test_conflicting_old_and_new_anchors_remain_unresolved(self):
        docfile(self.src, page="25", second="26")
        d = Document(self.src)
        for i, heading in enumerate((p for p in d.paragraphs if p.text in ("Afterword", "Other chapter")), 21):
            heading._p.insert(2, node("bookmarkStart", name="Stable"+str(i), id=str(i)))
            heading._p.insert(len(heading._p)-1, node("bookmarkEnd", id=str(i)))
        d.save(self.src)
        for el in d._element.body.xpath(".//w:instrText"):
            el.text = re.sub(r"\b[ab]\b", lambda m: "b" if m[0] == "a" else "a", el.text)
        for el in d._element.body.xpath(".//w:bookmarkStart"):
            name = el.get(qn("w:name"))
            if name in ("a", "b"):
                el.set(qn("w:name"), "b" if name == "a" else "a")
        d.save(self.saved)
        result = pair(self.src, self.saved)
        self.assertEqual(result["status"], "hold")
        self.assertIn("ambiguous_saved_target", result["findings"])


class StandaloneTargetPairTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.after = [Path(tmp.name) / name for name in ("before.docx", "after.docx")]

    def report(self, **overrides):
        from native_toc_cache_diagnostic import compare_standalone_targets
        opts = dict(before_sha=sha(self.src), after_sha=sha(self.after), **overrides)
        result = compare_standalone_targets(self.src, self.after, **opts)
        for key in ("native_verified", "submission_ready", "interactive_click_verified",
                    "whole_refresh_verified", "printed_folios_verified"):
            self.assertFalse(result[key])
        return result

    def test_native_refresh_can_remove_auto_anchor_but_keep_standalone_references(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src, page="25")
        d = Document(self.src)
        original = list(d._element.body.xpath(".//w:instrText"))
        marks = list(d._element.body.xpath(".//w:bookmarkStart"))
        for i in original:
            i.text = re.sub(r"\ba\b", "_TocOld", i.text)
        marks[0].set(qn("w:name"), "_TocOld")
        field(d.add_paragraph(), ' HYPERLINK \\l "_TocOld" \\h ', "title control")
        field(d.add_paragraph(), ' PAGEREF _TocOld ', "99")
        d.save(self.src)
        for i in original:
            i.text = i.text.replace("_TocOld", "_TocNew")
        marks[0].set(qn("w:name"), "_TocNew")
        d.save(self.after)
        identities = [sha(self.src), sha(self.after)]
        r = self.report()
        self.assertEqual(r["status"], "diagnostic_only", r)
        self.assertEqual(len(r["before"]["references"]), 2)  # no nested TOC children
        self.assertEqual([x["target_status"] for x in r["before"]["references"]], ["bound", "bound"])
        self.assertEqual([x["target_status"] for x in r["after"]["references"]], ["missing", "missing"])
        self.assertEqual(r["comparison"]["formerly_bound_now_missing"], [{"anchor":"_TocOld", "before_bound_count":2, "after_missing_count":2}])
        self.assertEqual([x["cache"] for x in r["after"]["references"]], ["title control", "99"])
        self.assertEqual([sha(self.src), sha(self.after)], identities)

    def test_exact_local_targets_simple_and_complex_no_casefold_guess_no_external_leakage(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src)
        d = Document(self.src)
        for code, cache in [(r' PAGEREF a \h ', '77'), (' PAGEREF a ', '88'),
                            (' PAGEREF A ', '91'), (r' PAGEREF a \p ', '92'),
                            (r' HYPERLINK "https://example.invalid/private" \l a ', '93')]:
            field(d.add_paragraph(), code, cache)
        simple = node("fldSimple", instr=' PAGEREF "a" ')
        rr, tt = node("r"), node("t"); tt.text = "14"; rr.append(tt);simple.append(rr)
        d.add_paragraph()._p.append(simple)
        d.save(self.src);d.save(self.after)
        r = self.report()
        self.assertEqual(r["status"], "diagnostic_only", r)
        rows = r["after"]["references"]
        self.assertEqual([x["target_status"] for x in rows],
                         ["bound", "bound", "case_alias_unresolved", "unsupported_instruction", "unsupported_instruction", "bound"])
        self.assertEqual([rows[i]["hyperlink_switch"] for i in (0,1,5)], [True,False,False])
        self.assertEqual([rows[i]["cache"] for i in (0,1,5)], ["77","88","14"])
        self.assertEqual(rows[0]["target_text_sha256"], rows[1]["target_text_sha256"])
        self.assertNotIn("example.invalid", json.dumps(r))
        self.assertNotIn("target_status", json.dumps(pair(self.src,self.after)))

    def test_unsupported_fields_do_not_emit_arbitrary_cached_external_values(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src); d = Document(self.src)
        field(d.add_paragraph(), r' HYPERLINK "https://example.invalid/private" \l a ',
              "https://example.invalid/private-visible")
        d.save(self.src);d.save(self.after)
        r=self.report()
        self.assertEqual(r["status"],"diagnostic_only",r)
        self.assertEqual(r["after"]["references"][0]["target_status"],"unsupported_instruction")
        self.assertIsNone(r["after"]["references"][0]["cache"])
        self.assertNotIn("example.invalid",json.dumps(r))

    def test_outside_main_body_and_nested_paragraph_remain_unsupported_not_missing(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src);d=Document(self.src)
        hp=d.sections[0].header.paragraphs[0]
        hp._p.append(node("bookmarkStart",name="HeaderAnchor",id="78"))
        hp.add_run("Header");hp._p.append(node("bookmarkEnd",id="78"))
        tp=d.add_table(rows=1,cols=1).cell(0,0).paragraphs[0]
        tp._p.append(node("bookmarkStart",name="TableAnchor",id="79"))
        tp.add_run("Table");tp._p.append(node("bookmarkEnd",id="79"))
        field(d.add_paragraph(),' PAGEREF HeaderAnchor ','77')
        field(d.add_paragraph(),' PAGEREF TableAnchor ','88')
        field(d.add_paragraph(),' PAGEREF aMissing ','99')
        d.save(self.src);d.save(self.after)
        r=self.report()
        self.assertEqual(r["status"],"diagnostic_only",r)
        self.assertEqual([x["target_status"] for x in r["after"]["references"]],
                         ["target_outside_main_body","target_paragraph_scope_unsupported","missing"])

    def test_standalone_mode_does_not_require_supported_toc_row_shape(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src)
        d = Document(self.src)
        p = next(p for p in d.paragraphs if p._p.xpath('.//w:instrText[contains(text(),"PAGEREF")]'))
        runs = list(p._p);tab=next(i for i,x in enumerate(runs)if x.xpath('./w:tab'))
        ends=[i for i,x in enumerate(runs)if x.xpath('./w:fldChar[@w:fldCharType="end"]')]
        marker=runs[ends[1]];p._p.remove(marker);p._p.insert(tab,marker)
        field(d.add_paragraph(), ' PAGEREF a ', '99')
        d.save(self.src);d.save(self.after)
        self.assertEqual(pair(self.src,self.after)["status"],"hold")
        result=self.report()
        self.assertEqual(result["status"],"diagnostic_only",result)
        self.assertEqual(len(result["before"]["references"]),1)
        self.assertEqual(result["before"]["references"][0]["target_status"],"bound")

    def test_cli_and_duplicate_target_are_not_promoted(self):
        from tests.test_native_toc_folio_gate import field
        docfile(self.src);d=Document(self.src)
        field(d.add_paragraph(), ' PAGEREF a ', '99');d.save(self.src)
        d.save(self.after)
        p=ROOT/'scripts/native_toc_cache_diagnostic.py'
        args=[sys.executable,'-B',str(p),str(self.src),str(self.after),'--before-sha256',sha(self.src),'--after-sha256',sha(self.after),'--standalone-targets-only']
        run=subprocess.run(args,capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)["after"]["references"][0]["target_status"],"bound")
        last=d.paragraphs[-1]._p;last.append(node("bookmarkStart",name="a",id="99"));last.append(node("bookmarkEnd",id="99"));d.save(self.after)
        out=self.report()
        self.assertEqual(out["status"],"hold")
        self.assertTrue(out["findings"])


# A stable copy, the edited body with a stale cache, and the command result.
# Regenerate every automatic bookmark to exercise the independent signal view.
class SavedRefreshSignalTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.control, self.edited, self.updated = [self.folder / (n + '.docx')
                                                  for n in ('control', 'edited', 'updated')]
        docfile(self.control, page='8', second='10')
        d = Document(self.control)
        for i, p in enumerate(d.paragraphs):
            p._p.set(qn('w14:paraId'), f'{100+i:08X}')
        marked = d._element.body.xpath('.//w:bookmarkStart')
        target = marked[-1].getparent()
        target.find(qn('w:r')+'/'+qn('w:t')).text = 'Other Chapter'
        page_break = d.add_page_break()._p
        target.addprevious(page_break)
        d.save(self.updated)
        for p in d._element.body.findall(qn('w:p')):
            runs = list(p.findall(qn('w:r')))
            if not any('HYPERLINK' in (x.text or '') for x in p.iter(qn('w:instrText'))):
                continue
            anchor = next(x.text.split()[-1] for x in p.iter(qn('w:instrText')) if 'HYPERLINK' in x.text)
            link = node('hyperlink', anchor=anchor, history='1')
            runs[0].addprevious(link)
            for r in runs[3:10]:
                link.append(r)
            for r in runs[:3] + [runs[10]]:
                p.remove(r)
        d.save(self.edited)
        d = Document(self.updated)
        for mark in d._element.body.iter(qn('w:bookmarkStart')):
            name = mark.get(qn('w:name'))
            mark.set(qn('w:name'), '_TocNew'+name)
            for inst in d._element.body.iter(qn('w:instrText')):
                inst.text = re.sub(r'(?<=\s)'+name+r'(?=\s|$)', '_TocNew'+name, inst.text)
        for p in d._element.body.findall(qn('w:p')):
            if any('HYPERLINK' in (x.text or '') for x in p.iter(qn('w:instrText'))):
                title, page = p.findall('.//' + qn('w:t'))
                title.text = title.text.replace('Other chapter','Other Chapter')
                page.text = {'8':'2', '10':'5'}[page.text]
        d.save(self.updated)

    def signals(self, **kwargs):
        from native_toc_cache_diagnostic import compare
        return compare(self.edited, self.updated, before_sha=sha(self.edited),
                       after_sha=sha(self.updated), refresh_signals=True, **kwargs)

    def test_word_markup_to_rekeyed_nested_toc_with_explicit_break_and_rename(self):
        before = [sha(p) for p in (self.control,self.edited,self.updated)]
        result = self.signals(signal_control=self.control, signal_control_sha=sha(self.control),
                              title_context=True, target_boundaries=True, section_stories=True)
        self.assertEqual(result['status'],'diagnostic_only', result['findings'])
        self.assertEqual(result['before']['strict_source_issue'],'toc_bookmark_target_unresolved')
        self.assertIsNone(result['after']['strict_source_issue'])
        self.assertEqual(result['before']['rows'][0]['field_path'],['TOC','w:hyperlink','PAGEREF'])
        self.assertIsNone(result['before']['rows'][0]['hyperlink'])
        self.assertIsNone(result['before']['rows'][0]['title_target_quoted'])
        self.assertEqual(result['comparison']['unmatched_before'], ['a','b'])
        self.assertEqual(result['comparison']['cache_changes'], [])
        report = result['comparison']['refresh_signals']
        self.assertEqual(report['page_break_counts'], {'control':0,'before':1,'after':1})
        self.assertEqual(report['same_length_renames'], 1)
        self.assertEqual(report['changed_saved_titles'], 1)
        self.assertEqual(report['changed_saved_folios'], 2)
        self.assertEqual(report['unresolved_before'], [])
        self.assertEqual([r['before_folio'] for r in report['rows']], ['8','10'])
        self.assertEqual([r['after_folio'] for r in report['rows']], ['2','5'])
        self.assertEqual(report['rows'][1]['title_now_matches_target'], True)
        self.assertIsNone(report['command'])
        self.assertFalse(report['same_object_verified'])
        self.assertFalse(result['native_verified'] or result['printed_folios_verified']
                         or result['whole_refresh_verified'] or result['submission_ready'])
        self.assertEqual(before, [sha(p) for p in (self.control,self.edited,self.updated)])

    def _directory_with_return_range(self, detached_end):
        '''An optional insertion-point range *outside* the entire field.'''
        d = Document(self.updated)
        title, start, first, last = [p._p for p in d.paragraphs[:4]]
        sdt, properties, item, content = map(node, ('sdt','sdtPr','docPartObj','sdtContent'))
        properties.append(node('id', val='880'))
        item.append(node('docPartGallery', val='Table of Contents'))
        item.append(node('docPartUnique'))
        properties.append(item)
        sdt.extend([properties, content])
        title.addprevious(sdt)
        title.insert(0, node('bookmarkStart', id='88', name='_GoBack'))
        first[:0] = list(start)
        start.getparent().remove(start)
        content.extend([title, first, last])
        if detached_end:
            end = node('p')
            end.append(last[-1])
            content.append(end)
        content[-1].append(node('bookmarkEnd', id='88'))
        return d, content

    def _implicit_gallery(self):
        """Reproduce the observed saved field, with no explicit outline range."""
        doc, content = self._directory_with_return_range(True)
        content.remove(content[0])
        content[-1].remove(content[-1][-1])
        command = next(content.iter(qn('w:instrText')))
        command.text = r'TOC \o \z \u \h'
        return doc, content

    def test_default_gallery_preserves_unknown_range_and_direct_paragraph_break(self):
        doc, content = self._implicit_gallery()
        target = list(doc._element.body.iter(qn('w:bookmarkStart')))[-1].getparent()
        doc.save(self.edited)
        target[0].append(node("pageBreakBefore", val="1"))
        doc.save(self.updated)
        pins = [sha(p) for p in (self.edited, self.updated)]
        result = self.signals(section_stories=True, target_boundaries=True, title_context=True)
        self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
        self.assertEqual([sha(p) for p in (self.edited, self.updated)], pins)
        for side in ('before', 'after'):
            data = result[side]
            self.assertEqual(data['toc_instructions'], [r'TOC \o \z \u \h'])
            self.assertIsNone(data['signal_context']['explicit_heading_range'])
            self.assertIsNone(data['signal_context']['targets']['_TocNewa']['direct_page_break_before'])
            self.assertFalse(any(t['physical_page'] or t['printed_footer'] for t in data['rows']))
        comp = result['comparison']['refresh_signals']
        self.assertEqual(comp['page_break_counts'], {'before': 1, 'after': 1})
        self.assertEqual(comp['rows'][1]['direct_page_break_before'], {'before': None, 'after': True})
        self.assertEqual(comp['changed_saved_folios'], 0)
        self.assertEqual(comp['changed_saved_titles'], 0)
        self.assertIsNone(comp['command'])
        self.assertIsNone(comp['suggested_offset'])
        for obj in (result, comp):
            self.assertFalse(obj['native_verified'] or obj['submission_ready'] or obj['whole_refresh_verified']
                             or obj['interactive_click_verified'] or obj['printed_folios_verified'])
        self.assertEqual([sha(p) for p in (self.edited, self.updated)], pins)

    def test_explicit_range_and_direct_break_are_separate_from_inheritance_and_literal_breaks(self):
        doc = Document(self.updated)
        targets = list(doc._element.body.iter(qn('w:bookmarkStart')))
        doc.styles['Heading 1'].paragraph_format.page_break_before = True
        targets[1].getparent()[0].append(node('pageBreakBefore', val='off'))
        doc.save(self.updated)
        result = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
        self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
        for side in ('before', 'after', 'control'):
            self.assertEqual(result[side]['signal_context']['explicit_heading_range'], [1, 3])
        rows = result['comparison']['refresh_signals']['rows']
        self.assertEqual(rows[0]['direct_page_break_before'], dict(before=None, after=None, control=None))
        self.assertEqual(rows[1]['direct_page_break_before'], dict(before=None, after=False, control=None))
        self.assertEqual(rows[1]['preceding_body_page_breaks'], dict(before=1, after=1, control=0))

    def test_implicit_gallery_rejects_ambiguous_structure_and_unrecognized_instructions(self):
        seed = self.updated.read_bytes()
        for case in ('bare', 'leading', 'trailing', 'extra_property', 'extra_end_properties',
                     'broken_gallery', 'different_gallery', 'repeat_id', 'aliased_id', 'bound', 'alternate',
                     'no_hyperlink', 'extra_flag', 'malformed_range', 'incomplete_range',
                     'unquoted_range', 'suspicious_whitespace', 'no_outline', 'outer_link',
                     'merged_end', 'start_row', 'missing_id', 'locked', 'attribute'):
            with self.subTest(case=case):
                self.updated.write_bytes(seed)
                doc, content = self._implicit_gallery()
                sdt = content.getparent()
                props = sdt[0]
                field = next(content.iter(qn('w:instrText')))
                commands = {
                    'alternate': r'TOC \o \h \z \u',
                    'no_hyperlink': r'TOC \o \z \u',
                    'extra_flag': r'TOC \o \z \u \h \h',
                    'malformed_range': r'TOC \o "" \z \u \h',
                    'incomplete_range': r'TOC \o "1-" \z \u \h',
                    'unquoted_range': r'TOC \o 1-9 \z \u \h',
                    'suspicious_whitespace': 'TOC\u00A0' + r'\o \z \u \h',
                    'no_outline': r'TOC \z \u \h',
                }
                if case in commands:
                    field.text = commands[case]
                elif case == 'bare':
                    for p in list(content):
                        sdt.addprevious(p)
                    sdt.getparent().remove(sdt)
                elif case == 'leading':
                    content.insert(0, node('p'))
                elif case == 'trailing':
                    content.append(node('p'))
                elif case == 'extra_property':
                    props.append(node('tag', val='unexpected'))
                elif case == 'extra_end_properties':
                    sdt.insert(1, node('sdtEndPr'))
                elif case == 'broken_gallery':
                    props[1].remove(props[1][1])
                elif case == 'different_gallery':
                    props[1][0].set(qn('w:val'), 'Other')
                elif case in ('repeat_id', 'aliased_id'):
                    other, properties = node('sdt'), node('sdtPr')
                    properties.append(node('id', val='880' if case == 'repeat_id' else '+0880'))
                    other.extend([properties, node('sdtContent')])
                    sdt.addnext(other)
                elif case == 'bound':
                    props.append(node('dataBinding'))
                elif case == 'outer_link':
                    field.text += r' \b selector'
                elif case == 'merged_end':
                    content[-2].append(content[-1][-1])
                    content.remove(content[-1])
                elif case == 'start_row':
                    p = node('p')
                    p.extend(list(content[0][:3]))
                    content.insert(0, p)
                elif case == 'missing_id':
                    props.remove(props[0])
                elif case == 'locked':
                    props.append(node('lock', val='contentLocked'))
                elif case == 'attribute':
                    content.set('{urn:not-word}id','7')
                else:
                    self.fail(case)
                doc.save(self.updated)
                pin = sha(self.updated)
                result = self.signals()
                self.assertEqual(result['status'], 'hold', case)
                self.assertNotIn('comparison', result)
                self.assertEqual(sha(self.updated), pin)

    def test_direct_page_break_before_rejects_ambiguity_without_counting_or_editing(self):
        seed = self.updated.read_bytes()
        for case in ('duplicate', 'unsupported_value', 'foreign_attr', 'child', 'nested',
                     'lookalike', 'in_run', 'outside_ppr', 'non_canonical_case', 'empty_value'):
            with self.subTest(case=case):
                self.updated.write_bytes(seed)
                doc = Document(self.updated)
                p = next(doc._element.body.iter(qn('w:bookmarkStart'))).getparent()
                flag = node('pageBreakBefore')
                p[0].append(flag)
                if case == 'duplicate':
                    p[0].append(node('pageBreakBefore', val='off'))
                elif case == 'unsupported_value':
                    flag.set(qn('w:val'), '2')
                elif case == 'foreign_attr':
                    flag.set('{urn:other}val', 'false')
                elif case == 'child':
                    flag.append(node('other'))
                elif case == 'nested':
                    inner = node('pPr')
                    inner.append(flag)
                    p[0].append(inner)
                elif case == 'lookalike':
                    flag.tag = '{urn:other}pageBreakBefore'
                elif case == 'in_run':
                    props = node('rPr')
                    props.append(flag)
                    p.find(qn('w:r')).insert(0, props)
                elif case == 'outside_ppr':
                    p.append(flag)
                elif case == 'non_canonical_case':
                    flag.set(qn('w:val'), 'True')
                elif case == 'empty_value':
                    flag.set(qn('w:val'), '')
                else:
                    self.fail(case)
                doc.save(self.updated)
                pin = sha(self.updated)
                result = self.signals()
                self.assertEqual(result['status'], 'hold', case)
                self.assertNotIn('comparison', result)
                self.assertEqual(sha(self.updated), pin)

    def test_direct_break_boolean_variants_preserve_literal_break_count(self):
        seed = self.updated.read_bytes()
        for raw in (None, 'on', '1', 'true', '0', 'false', 'off'):
            with self.subTest(raw=raw):
                self.updated.write_bytes(seed)
                doc = Document(self.updated)
                target = next(doc._element.body.iter(qn('w:bookmarkStart'))).getparent()
                flag = node('pageBreakBefore')
                if raw is not None:
                    flag.set(qn('w:val'), raw)
                target[0].append(flag)
                doc.save(self.updated)
                result = self.signals()
                self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
                comp = result['comparison']['refresh_signals']
                self.assertEqual(comp['page_break_counts'], {'before':1, 'after':1})
                self.assertEqual(comp['rows'][0]['direct_page_break_before'],
                                 {'before':None, 'after':raw in (None, 'on', '1', 'true')})
                self.assertIsNone(comp['rows'][0]['physical_page'])
                self.assertIsNone(comp['rows'][0]['printed_footer'])

    def test_gallery_level_filter_does_not_count_excluded_target_as_unchanged(self):
        doc, content = self._implicit_gallery()
        doc.save(self.edited)
        next(content.iter(qn('w:instrText'))).text = r'TOC \o "1-1" \z \u \h'
        content.remove(content[1])
        doc.save(self.updated)
        result = self.signals()
        self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
        self.assertIsNone(result['before']['signal_context']['explicit_heading_range'])
        self.assertEqual(result['after']['signal_context']['explicit_heading_range'], [1,1])
        comp = result['comparison']['refresh_signals']
        self.assertEqual(comp['correspondence_status'], 'hold')
        self.assertEqual(comp['unresolved_before'], ['_TocNewb'])
        self.assertEqual(len(comp['rows']), 1)
        self.assertIsNone(comp['changed_saved_titles'])
        self.assertIsNone(comp['changed_saved_folios'])
        self.assertFalse(result['native_verified'] or result['submission_ready'])

    def test_outer_return_range_in_directory_control_is_read_only(self):
        from io import BytesIO
        from native_toc_cache_diagnostic import saved_rows
        raw = self.updated.read_bytes()
        for detached in (False, True):
            with self.subTest(detached_end=detached):
                self.updated.write_bytes(raw)
                d, content = self._directory_with_return_range(detached)
                d.save(self.updated)
                original = self.updated.read_bytes()
                before = saved_rows(Document(BytesIO(original)))
                report = self.signals(title_context=True, section_stories=True)
                self.assertEqual(report['status'], 'diagnostic_only', report['findings'])
                detail = report['comparison']['refresh_signals']
                self.assertEqual((detail['changed_saved_titles'], detail['changed_saved_folios']), (1, 2))
                self.assertIsNone(detail['command'])
                self.assertFalse(report['native_verified'] or report['submission_ready'])
                self.assertEqual(self.updated.read_bytes(), original)
                self.assertEqual(before, saved_rows(Document(self.updated)))
                self.assertEqual(report['after']['rows'], before[0])

    def test_directory_return_range_rejects_ambiguous_ownership_or_content(self):
        from tests.test_native_toc_folio_gate import field
        raw = self.updated.read_bytes()
        for case in ('case', 'suffix', 'user', 'moved_start', 'early_end', 'other_id', 'extra_attr',
                     'foreign_attr', 'child', 'control', 'wrong_gallery', 'no_gallery', 'postscript',
                     'title_tab', 'title_hidden', 'empty_title', 'extra_mark', 'duplicate', 'lock',
                     'simple_ref', 'split_ref', 'link_ref', 'footer_ref', 'foreign_text', 'nontoc',
                     'untagged', 'extra_end_run', 'other_range', 'start_in_prior', 'marked_title_end',
                     'duplicate_control_id','attributes_on_kind','renamed_gallery','duplicate_gallery'):
            with self.subTest(case=case):
                self.updated.write_bytes(raw)
                d, c = self._directory_with_return_range(True)
                start, end = c[0][0], c[-1][-1]
                prop = c.getparent()[0]
                if case in ('case','suffix','user'):
                    start.set(qn('w:name'), {'case':'_GOBACK','suffix':'_GoBack2','user':'contentsRange'}[case])
                elif case == 'moved_start':
                    c[1].insert(0, start)
                elif case == 'early_end':
                    c[-1].insert(0, end)
                elif case == 'other_id':
                    end.set(qn('w:id'), '89')
                elif case == 'extra_attr':
                    start.set(qn('w:colFirst'), '1')
                elif case == 'foreign_attr':
                    end.set(qn('r:id'), 'rId7')
                elif case == 'child':
                    end.append(node('t'))
                elif case == 'control':
                    prop.append(node('dataBinding', xpath='/a'))
                elif case == 'wrong_gallery':
                    prop[-1][0].set(qn('w:val'), 'Bibliography')
                elif case == 'no_gallery':
                    prop.remove(prop[-1])
                elif case == 'postscript':
                    c.append(node('p'))
                elif case == 'title_tab':
                    r = node('r')
                    r.append(node('tab'))
                    c[0].append(r)
                elif case == 'title_hidden':
                    p = node('rPr')
                    p.append(node('vanish'))
                    c[0][-1].insert(0, p)
                elif case == 'empty_title':
                    c[0][-1][-1].text = ''
                elif case == 'extra_mark':
                    c[0].extend([node('bookmarkStart', id='97', name='point'), node('bookmarkEnd', id='97')])
                elif case == 'duplicate':
                    c[-1].append(node('bookmarkEnd', id='88'))
                elif case == 'lock':
                    prop.append(node('lock', val='sdtLocked'))
                elif case == 'simple_ref':
                    d.add_paragraph()._p.append(node('fldSimple', instr='REF _GOBack'))
                elif case == 'split_ref':
                    p = d.add_paragraph()
                    field(p, 'REF _Go', 'text')
                    r, t = node('r'), node('instrText')
                    t.text = 'Back'
                    r.append(t)
                    p._p.insert(2, r)
                elif case == 'link_ref':
                    d.add_paragraph()._p.append(node('hyperlink', anchor='_GoBack'))
                elif case == 'footer_ref':
                    field(d.sections[0].footer.add_paragraph(), 'REF _GoBack', 'text')
                elif case == 'foreign_text':
                    end.tail = 'HIDDEN'
                elif case == 'nontoc':
                    prop.append(node('text'))
                elif case == 'untagged':
                    sdt = c.getparent()
                    for p in list(c):
                        sdt.addprevious(p)
                    sdt.getparent().remove(sdt)
                elif case == 'extra_end_run':
                    end.addprevious(node('r'))
                elif case == 'other_range':
                    c[0].insert(0, node('bookmarkStart', name='Alias', id='90'))
                    c[-1].append(node('bookmarkEnd', id='90'))
                elif case == 'start_in_prior':
                    prior = node('p')
                    c.getparent().addprevious(prior)
                    prior.append(start)
                elif case == 'marked_title_end':
                    c[0].append(start)
                elif case == 'duplicate_control_id':
                    other, other_prop = node('sdt'), node('sdtPr')
                    other_prop.append(node('id', val='880'))
                    other.extend([other_prop, node('sdtContent')])
                    c.getparent().addnext(other)
                elif case == 'attributes_on_kind':
                    prop[-1].set(qn('w:val'), 'other')
                elif case == 'renamed_gallery':
                    prop[-1][0].set(qn('w:val'), 'Table of Contents ')
                elif case == 'duplicate_gallery':
                    prop[-1].append(node('docPartGallery', val='Table of Contents'))
                else:
                    self.fail(case)
                d.save(self.updated)
                initial = sha(self.updated)
                r = self.signals()
                self.assertEqual(r['status'], 'hold', case)
                self.assertNotIn('comparison', r)
                self.assertEqual(sha(self.updated), initial)

    def _chapter_headers(self, path, caches):
        from tests.test_native_toc_folio_gate import field
        d = Document(path)
        divider, = [p for p in d.paragraphs if p.text == 'Body start']
        divider.clear()
        divider.style = 'Normal'
        divider._p.get_or_add_pPr().append(node('sectPr'))
        # The break belongs within chapter A, before the next section starts.
        for p in d.paragraphs:
            if p._p.find('.//'+qn('w:br')) is not None:
                prior = p._p.getprevious()
                prior.addprevious(p._p)
        for chapter, cache in zip(list(d.sections)[1:], caches, strict=True):
            chapter.header.is_linked_to_previous = False
            field(chapter.header.paragraphs[0], ' STYLEREF 1 ', cache)
        # The base TOC fixture appends pgNumType after docGrid for its own purpose.
        # Build well-ordered chapter sections before testing individual mutations.
        from section_property_order import normalize_sections
        normalize_sections([s._sectPr for s in d.sections])
        return d

    def _with_heading_point(self, path, position='between_runs', *, caches=None):
        """A saved editor return point nested within a full heading target."""
        d = self._chapter_headers(path, caches or ['Other Chapter'] * 2)
        target, = [p for p in d.paragraphs if p.text == 'Other Chapter']
        p = target._p
        start = p.find(qn('w:bookmarkStart'))
        end = p.find(qn('w:bookmarkEnd'))
        target.runs[0].text = 'Other '
        tail = target.add_run('Chapter')._r
        end.addprevious(tail)
        point, finish = node('bookmarkStart', id='82', name='_GoBack'), node('bookmarkEnd', id='82')
        slot = {'between_runs':tail, 'before_text':p.find(qn('w:r')), 'after_text':end}[position]
        slot.addprevious(point)
        point.addnext(finish)
        return d, p, start, end, point, finish

    def test_heading_return_point_preserves_strict_comparison_and_nested_chapter_evidence(self):
        from io import BytesIO
        from zipfile import ZipFile
        from saved_docx_guard import check_cache_write_scope
        from native_toc_cache_diagnostic import saved_rows
        for path, position in ((self.edited, 'between_runs'), (self.updated, 'before_text')):
            doc, *_ = self._with_heading_point(path, position)
            doc.settings.element.append(node('documentProtection', enforcement='0'))
            doc.save(path)
        copies = [p.read_bytes() for p in (self.edited, self.updated)]
        with self.assertRaisesRegex(ValueError, 'unsupported_or_empty_toc_result'):
            saved_rows(Document(BytesIO(copies[0])))
        original = [saved_rows(Document(BytesIO(b)), refresh_signals=True)[0] for b in copies]
        result = self.signals(section_stories=True, title_context=True, target_boundaries=True)
        self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
        for i, (side, anchor, position) in enumerate((
                ('before', 'b', 'between_runs'), ('after', '_TocNewb', 'before_text'))):
            item = result[side]
            self.assertEqual(original[i], item['rows'])
            self.assertEqual(item['rows'][1]['target_bookmarks'], [anchor])
            self.assertEqual(item['signal_context']['targets'][anchor]['editor_return_point'], position)
            self.assertNotIn('editor_return_point', item['signal_context']['targets'][item['rows'][0]['anchor']])
            self.assertNotIn('_GoBack', json.dumps(item))
            detail = item['saved_chapter_headers']
            self.assertEqual(detail['status'], 'diagnostic_only', detail)
            self.assertEqual(detail['common_heading_section'], 3)
            self.assertEqual(detail['cross_section_matches'], [2])
            self.assertFalse(detail['native_live_update_verified'] or detail['printed_header_verified'])
            with ZipFile(BytesIO(copies[i])) as z, self.assertRaisesRegex(ValueError, 'cache_protected_or_revised'):
                check_cache_write_scope(z)
        self.assertEqual(result['comparison']['refresh_signals']['changed_saved_folios'], 2)
        self.assertIsNone(result['comparison']['refresh_signals']['command'])
        self.assertFalse(any(result[k] for k in ('native_verified','whole_refresh_verified',
                                                'submission_ready','printed_folios_verified',
                                                'interactive_click_verified')))
        self.assertEqual(copies, [p.read_bytes() for p in (self.edited, self.updated)])

    def test_trailing_return_point_and_distinct_or_unknown_chapter_values(self):
        d, *_ = self._with_heading_point(self.updated, 'after_text', caches=['Afterword','Other Chapter'])
        d.save(self.updated)
        result = self.signals(section_stories=True)
        self.assertEqual(result['status'], 'diagnostic_only', result['findings'])
        target = result['after']['signal_context']['targets']['_TocNewb']
        self.assertEqual(target['editor_return_point'], 'after_text')
        detail = result['after']['saved_chapter_headers']
        self.assertIsNone(detail['common_heading_section'])
        self.assertEqual(detail['cross_section_matches'], [])
        for s in list(d.sections)[1:]:
            s.header.paragraphs[0]._p.find('.//'+qn('w:t')).text = 'Former chapter'
        d.save(self.updated)
        detail = self.signals(section_stories=True)['after']['saved_chapter_headers']
        self.assertEqual(detail['status'], 'diagnostic_only')
        self.assertIsNone(detail['common_heading_section'])
        self.assertEqual([r['cache_match'] for r in detail['rows']], ['no_exact_heading'] * 2)

    def test_reject_ambiguous_or_referenced_heading_return_point(self):
        from tests.test_native_toc_folio_gate import field
        pristine = self.updated.read_bytes()
        for case in ('range', 'outside_start', 'outside_end', 'split_target', 'tail', 'extra_attr',
                     'foreign_end', 'content', 'case', 'suffix', 'other', 'second', 'active_target',
                     'split_ref', 'footer_ref', 'hyperlink', 'doc_location', 'simple', 'partial_alias',
                     'shadow', 'extra_run', 'id_conflict', 'inside_run', 'missing_end'):
            with self.subTest(case=case):
                self.updated.write_bytes(pristine)
                d, p, start, end, point, finish = self._with_heading_point(self.updated)
                if case == 'range':
                    end.addprevious(finish)
                elif case == 'outside_start':
                    start.addprevious(point)
                    start.addprevious(finish)
                elif case == 'outside_end':
                    end.addnext(finish)
                    end.addnext(point)
                elif case == 'split_target':
                    point.addprevious(end)
                elif case == 'tail':
                    point.tail = 'unbound text'
                elif case == 'extra_attr':
                    point.set(qn('w:colFirst'),'0')
                elif case == 'foreign_end':
                    finish.set('{urn:other}id','82')
                elif case == 'content':
                    point.append(node('t'))
                elif case in ('case','suffix','other'):
                    point.set(qn('w:name'), {'case':'_GOBACK','suffix':'_GoBack1','other':'Alias'}[case])
                elif case == 'second':
                    q = d.sections[0].footer.paragraphs[0]._p
                    q.extend([node('bookmarkStart', name='_GoBack', id='93'), node('bookmarkEnd', id='93')])
                elif case == 'active_target':
                    start.set(qn('w:name'),'_GoBack')
                    point.set(qn('w:name'),'_TocNewb')
                elif case == 'split_ref':
                    q = d.add_paragraph()
                    field(q,' REF _Go','value')
                    t = next(q._p.iter(qn('w:instrText')))
                    r = node('r')
                    code = node('instrText')
                    code.text = 'Back '
                    r.append(code)
                    t.getparent().addnext(r)
                elif case == 'footer_ref':
                    field(d.sections[0].footer.add_paragraph(), ' REF _GoBack ', 'old')
                elif case in ('hyperlink', 'doc_location'):
                    attr = 'anchor' if case == 'hyperlink' else 'docLocation'
                    d.add_paragraph()._p.append(node('hyperlink', **{attr:'_GoBack'}))
                elif case == 'simple':
                    d.add_paragraph()._p.append(node('fldSimple', instr=' REF _goBack '))
                elif case == 'partial_alias':
                    point.addprevious(node('bookmarkStart', name='Alias', id='81'))
                    end.addprevious(node('bookmarkEnd', id='81'))
                elif case == 'shadow':
                    point.addprevious(node('bookmarkStart', name='_GoBack2', id='81'))
                    finish.addnext(node('bookmarkEnd', id='81'))
                elif case == 'extra_run':
                    point.addnext(node('r'))
                elif case == 'id_conflict':
                    finish.set(qn('w:id'),start.get(qn('w:id')))
                elif case == 'inside_run':
                    run = p.find(qn('w:r'))
                    run.extend([point, finish])
                elif case == 'missing_end':
                    p.remove(finish)
                else:
                    self.fail(case)
                d.save(self.updated)
                initial = sha(self.updated)
                result = self.signals(section_stories=True)
                self.assertEqual(result['status'], 'hold', case)
                self.assertNotIn('comparison', result)
                self.assertNotIn('after', result)
                self.assertEqual(sha(self.updated), initial)

    def test_section_cache_observations_never_attest_live_headers_or_grant_writes(self):
        from saved_docx_guard import check_cache_write_scope
        from zipfile import ZipFile
        names = ['Afterword', 'Other Chapter']
        self._chapter_headers(self.edited, [names[1], names[1]]).save(self.edited)
        d = self._chapter_headers(self.updated, [names[0], names[0]])
        d.settings.element.append(node('documentProtection', enforcement='0'))
        d.save(self.updated)
        hashes = [sha(p) for p in (self.edited, self.updated)]
        r = self.signals(section_stories=True)
        self.assertEqual(r['status'], 'diagnostic_only', r['findings'])
        for side, scope, sections in [('before',['different_section','same_section'],[3,3]),
                                      ('after',['same_section','different_section'],[2,2])]:
            observed = r[side]['saved_chapter_headers']
            self.assertEqual(observed['status'], 'diagnostic_only', observed)
            self.assertEqual([x['cache_match'] for x in observed['rows']], scope)
            self.assertEqual([x['matching_heading_section'] for x in observed['rows']], sections)
            self.assertEqual([x['section'] for x in observed['rows']], [2,3])
            self.assertFalse(observed['native_live_update_verified'] or observed['printed_header_verified'])
            self.assertEqual(len({x['header_part'] for x in observed['rows']}),2)
        self.assertNotIn('saved_chapter_headers', self.signals()['after'])
        self.assertFalse(r['native_verified'] or r['submission_ready'])
        with ZipFile(self.updated) as z, self.assertRaisesRegex(ValueError, 'cache_protected_or_revised'):
            check_cache_write_scope(z)
        self.assertEqual([sha(p) for p in (self.edited, self.updated)], hashes)
        d.sections[-1].header.paragraphs[0]._p.find('.//'+qn('w:t')).text = 'Other chapter'
        d.save(self.updated)
        stale = self.signals(section_stories=True)['after']['saved_chapter_headers']['rows'][1]
        self.assertEqual(stale['cache_match'], 'no_exact_heading')
        self.assertIsNone(stale['matching_heading_section'])

    def test_section_cache_uncertainty_does_not_create_partial_chapter_matches(self):
        names = ['Afterword', 'Other Chapter']
        self._chapter_headers(self.edited, names).save(self.edited)
        raw = self.updated.read_bytes()
        for case in ('shared','inherited','odd_even','special_first','locked','dirty','hidden',
                     'extra','extra_title','late_start','other_style','mixed_mode','empty',
                     'multiple','extra_heading_style','continuous','page_break_before','property_order',
                     'bad_style_id','missing_style_id','shadow_title'):
            with self.subTest(case=case):
                self.updated.write_bytes(raw)
                d = self._chapter_headers(self.updated, names)
                a,b = list(d.sections)[1:]
                last = b.header.paragraphs[0]._p
                target, = [p for p in d.paragraphs if p.text == names[1]]
                if case == 'shared':
                    b._sectPr.find(qn('w:headerReference')).set(qn('r:id'),
                                    a._sectPr.find(qn('w:headerReference')).get(qn('r:id')))
                elif case == 'inherited':
                    b.header.is_linked_to_previous = True
                elif case == 'odd_even':
                    d.settings.odd_and_even_pages_header_footer = True
                elif case == 'special_first':
                    b.different_first_page_header_footer = True
                elif case in ('locked','dirty'):
                    last.find('.//'+qn('w:fldChar')).set(qn('w:fldLock' if case=='locked' else 'w:dirty'), '1')
                elif case == 'hidden':
                    last[-2].get_or_add_rPr().append(node('vanish'))
                elif case == 'extra':
                    b.header.paragraphs[0].add_run('extra')
                elif case == 'extra_title':
                    d.add_heading('Third chapter',1)
                elif case == 'late_start':
                    target.insert_paragraph_before('Chapter preface')
                elif case in ('other_style', 'mixed_mode'):
                    last.find('.//'+qn('w:instrText')).text = (' STYLEREF 2 ' if case=='other_style'
                                                                else ' STYLEREF 1 \\l ')
                elif case == 'empty':
                    last.find('.//'+qn('w:t')).text = ''
                elif case == 'multiple':
                    b.header.add_paragraph('extra')
                elif case == 'extra_heading_style':
                    derived = d.styles.add_style('Special Heading', 1)
                    derived.base_style = d.styles['Heading 1']
                    d.add_paragraph('extra',style=derived)
                elif case == 'continuous':
                    b._sectPr.insert(1,node('type',val='continuous'))
                elif case == 'page_break_before':
                    target.paragraph_format.page_break_before = True
                elif case == 'property_order':
                    b._sectPr.append(b._sectPr.find(qn('w:pgNumType')))
                elif case in ('bad_style_id', 'missing_style_id'):
                    pr = d.add_paragraph('extra')._p.get_or_add_pPr()
                    pr.append(node('pStyle', val='unavailable') if case=='bad_style_id' else node('pStyle'))
                elif case == 'shadow_title':
                    d.add_paragraph(names[1])
                else:
                    self.fail(case)
                d.save(self.updated)
                r = self.signals(section_stories=True)
                if r['status'] == 'hold':
                    self.assertNotIn('comparison',r)
                else:
                    nested = r['after']['saved_chapter_headers']
                    self.assertEqual(nested['status'],'hold',case)
                    self.assertEqual(nested['rows'],[])
                    self.assertTrue(nested['findings'])
                    self.assertEqual(r['before']['saved_chapter_headers']['status'],'diagnostic_only')

    def test_changed_control_style_id_is_reported_without_rebinding(self):
        d = Document(self.control)
        old = d.styles['Heading 1'].element
        old.set(qn('w:styleId'), 'FreshStyle')
        for p in d._element.body.iter(qn('w:pStyle')):
            if p.get(qn('w:val')) == 'Heading1':
                p.set(qn('w:val'), 'FreshStyle')
        d.save(self.control)
        r = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
        self.assertEqual(r['status'],'diagnostic_only',r['findings'])
        s = r['comparison']['refresh_signals']
        self.assertEqual(s['control_status'],'hold')
        self.assertIsNone(s['same_length_renames'])
        self.assertEqual(s['control_style_id_conflicts'],
                         [{'anchor': k, 'control_style':'FreshStyle', 'before_style':'Heading1'}
                          for k in ('a','b')])

    def test_no_default_writer_or_gate_expansion(self):
        from native_toc_cache_diagnostic import saved_rows
        from native_toc_folio_gate import source_rows
        from toc_local_link_candidate import prepare_candidate
        self.assertEqual(pair(self.edited,self.updated)['status'],'hold')
        with self.assertRaises(ValueError):
            saved_rows(Document(self.edited))
        with self.assertRaisesRegex(ValueError,'toc_bookmark_target_unresolved'):
            source_rows(Document(self.edited),package=self.edited.read_bytes())
        new = self.folder/'should-not-exist.docx'
        self.assertEqual(prepare_candidate(self.edited,new,expected_sha256=sha(self.edited))['status'],'hold')
        self.assertFalse(new.exists())


    def test_incomplete_control_and_wrong_or_substituted_reopen_copy_hold(self):
        import os
        from unittest.mock import patch
        from toc_paragraph_start_diagnostic import _confirm_snapshot
        copy = self.folder/'reopened.docx'
        copy.write_bytes(self.updated.read_bytes())
        pair_sha = sha(self.control)
        for bad in [
            dict(signal_control=self.control), dict(signal_control_sha=pair_sha),
            dict(signal_control=self.control, signal_control_sha='0'*64),
            dict(signal_control=self.edited, signal_control_sha=sha(self.edited)),
            dict(signal_reopened=self.updated), dict(signal_reopened=self.control),
        ]:
            with self.subTest(bad=bad):
                r = self.signals(**bad)
                self.assertEqual(r['status'],'hold')
                self.assertNotIn('comparison',r)
        alias = self.folder/'alias.docx'
        os.link(self.updated, alias)
        self.assertEqual(self.signals(signal_reopened=alias)['status'], 'hold')
        alias.unlink()
        alias.symlink_to(copy)
        self.assertEqual(self.signals(signal_reopened=alias)['status'], 'hold')
        success = self.signals(signal_reopened=copy)
        s = success['comparison']['refresh_signals']
        self.assertEqual(s['reopened_copy_sha256'],sha(self.updated))
        self.assertIs(s['reopen_action_verified'],False)

        def verify(item):
            if item.original == copy.absolute():
                substitute = self.folder/'substitute.docx'
                substitute.write_bytes(copy.read_bytes())
                os.replace(substitute, copy)
            _confirm_snapshot(item)
        with patch('toc_paragraph_start_diagnostic._confirm_snapshot',side_effect=verify):
            failure = self.signals(signal_reopened=copy)
            self.assertEqual(failure['status'],'hold')
            self.assertNotIn('comparison',failure)

    def test_external_inconsistent_split_and_hidden_links_hold_without_partial_results(self):
        from copy import deepcopy
        raw = self.edited.read_bytes()
        from io import BytesIO
        for case in ('external','location','foreign','wrong','case','missing','extra','nested','mixed',
                     'unlinked','prefix','suffix','two_tabs','missing_tab','hidden','locked','split',
                     'dirty','unknown','simple','partial','trailing','uri','extra_in_result'):
            with self.subTest(case=case):
                d = Document(BytesIO(raw))
                first, second = list(d._element.body.iter(qn('w:hyperlink')))
                p = first.getparent()
                if case == 'external':
                    first.set(qn('r:id'),'rId9')
                elif case == 'location':
                    first.set(qn('w:docLocation'),'a')
                elif case == 'foreign':
                    first.set('{urn:other}anchor','a')
                elif case == 'wrong':
                    first.set(qn('w:anchor'),'b')
                elif case == 'case':
                    first.set(qn('w:anchor'),'A')
                elif case == 'missing':
                    del first.attrib[qn('w:anchor')]
                elif case == 'extra':
                    first.addnext(deepcopy(first))
                elif case == 'nested':
                    first.append(deepcopy(second))
                elif case == 'mixed':
                    from tests.test_native_toc_folio_gate import field
                    p2 = d.paragraphs[3]
                    p2._p.remove(second)
                    end = p2._p[-1]
                    field(p2,' HYPERLINK \\l b ')
                    p2.add_run('Other chapter\t')
                    field(p2,' PAGEREF b \\h ', '10')
                    p2.add_run()._r.append(node('fldChar',fldCharType='end'))
                    p2._p.append(end)
                elif case == 'unlinked':
                    for run in list(first):
                        first.addprevious(run)
                    p.remove(first)
                elif case in ('prefix','suffix'):
                    (first.addprevious if case == 'prefix' else first.addnext)(deepcopy(first[0]))
                elif case == 'two_tabs':
                    first[1].addnext(deepcopy(first[1]))
                elif case == 'missing_tab':
                    first.remove(first[1])
                elif case == 'hidden':
                    rpr = node('rPr');rpr.append(node('vanish'));first[0].insert(0,rpr)
                elif case in ('dirty','locked'):
                    first[-1][0].set(qn('w:dirty' if case == 'dirty' else 'w:fldLock'),'1')
                elif case == 'split':
                    second.insert(0,first[-1])
                elif case == 'unknown':
                    first.append(node('proofErr',type='spellStart'))
                elif case == 'simple':
                    first.append(node('fldSimple',instr=' PAGE '))
                elif case == 'partial':
                    mark = next(d._element.body.iter(qn('w:bookmarkStart')))
                    mark.getparent().find(qn('w:r')).addnext(mark)
                elif case == 'trailing':
                    first.append(deepcopy(first[0]))
                elif case == 'uri':
                    first.set(qn('w:anchor'),'https://example.invalid/secret')
                elif case == 'extra_in_result':
                    first[-1].addprevious(deepcopy(first[3]))
                d.save(self.edited)
                result = self.signals()
                self.assertEqual(result['status'],'hold',case)
                self.assertNotIn('comparison',result)
                self.assertNotIn('secret',json.dumps(result))

    def test_ambiguous_stale_or_reused_id_never_matches_by_text_or_ordinal(self):
        from io import BytesIO
        raw = self.updated.read_bytes()
        for case in ('duplicate','missing','foreign','swapped','zero','high','lower_alias',
                     'leading_space','different_style','body_renamed','conflicting_bookmark'):
            with self.subTest(case=case):
                d = Document(BytesIO(raw))
                pid = qn('w14:paraId')
                a,b = list(d._element.body.iter(qn('w:bookmarkStart')))
                p,q = a.getparent(),b.getparent()
                if case in ('duplicate','lower_alias'):
                    d.paragraphs[0]._p.set(pid,p.get(pid).lower() if case == 'lower_alias' else p.get(pid))
                elif case == 'foreign':
                    p.set('{urn:other}paraId',p.get(pid))
                elif case == 'swapped':
                    p_id=p.get(pid);p.set(pid,q.get(pid));q.set(pid,p_id)
                elif case == 'missing':
                    del p.attrib[pid]
                elif case in ('zero','high','leading_space'):
                    p.set(pid,{'zero':'00000000','high':'80000000','leading_space':' '+p.get(pid)}[case])
                elif case == 'different_style':
                    p[0].find(qn('w:pStyle')).set(qn('w:val'),'Heading2')
                elif case == 'body_renamed':
                    next(p.iter(qn('w:t'))).text = 'AfterWord'
                elif case == 'conflicting_bookmark':
                    b.addprevious(node('bookmarkStart',id='81',name='a'))
                    q.append(node('bookmarkEnd',id='81'))
                d.save(self.updated)
                result = self.signals()
                report = result['comparison']['refresh_signals']
                self.assertIn('a',report['unresolved_before'])
                self.assertNotIn('a',{item['before_anchor'] for item in report['rows']})
                self.assertFalse(report['native_verified'])

    def test_cli_bindings_independent_of_saved_phase_and_mode(self):
        cli = ROOT/'scripts/native_toc_cache_diagnostic.py'
        copy = self.folder/'reopened.docx'
        copy.write_bytes(self.updated.read_bytes())
        command=[sys.executable,'-B',str(cli),str(self.edited),str(self.updated),
                 '--before-sha256',sha(self.edited),'--after-sha256',sha(self.updated),
                 '--refresh-signals','--signal-control',str(self.control),
                 '--signal-control-sha256',sha(self.control),'--signal-reopened',str(copy)]
        run = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(run.returncode,0,run.stderr+run.stdout[:200])
        report=json.loads(run.stdout)['comparison']['refresh_signals']
        self.assertEqual(report['changed_saved_folios'],2)
        self.assertFalse(report['reopen_action_verified'])
        copy.write_bytes(self.edited.read_bytes())
        run = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(run.returncode,2)
        self.assertIn('refresh_signal_reopened_sha256_mismatch',json.loads(run.stdout)['findings'])
        assert subprocess.run(command+['--standalone-targets-only'],capture_output=True).returncode == 2

    def test_title_and_number_changes_are_separate_from_the_command(self):
        from io import BytesIO
        original = self.updated.read_bytes()
        for title_delta, number_delta in ((True,True), (False,True), (True,False), (False,False)):
            with self.subTest(title_delta=title_delta,number_delta=number_delta):
                doc = Document(BytesIO(original))
                if not title_delta:
                    doc.paragraphs[3]._p.find('.//'+qn('w:t')).text = 'Other chapter'
                if not number_delta:
                    for row, number in zip(doc.paragraphs[2:4], ('8','10')):
                        row._p.findall('.//'+qn('w:t'))[-1].text = number
                doc.save(self.updated)
                result = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
                report = result['comparison']['refresh_signals']
                self.assertEqual(report['correspondence_status'],'diagnostic_only')
                self.assertEqual(report['control_status'],'diagnostic_only')
                self.assertEqual(report['changed_saved_titles'], int(title_delta))
                self.assertEqual(report['changed_saved_folios'], 2 * int(number_delta))
                self.assertEqual(report['same_length_renames'],1)
                self.assertEqual(report['rows'][1]['wrong_before_now_matches'], title_delta)
                self.assertEqual(report['rows'][1]['preceding_body_page_breaks'],
                                 {'control':0,'before':1,'after':1})
                self.assertEqual(report['rows'][0]['preceding_body_page_breaks'],
                                 {'control':0,'before':0,'after':0})
                self.assertIsNone(report['command'])
                self.assertIsNone(report['suggested_offset'])
                self.assertFalse(report['whole_refresh_verified'] or report['page_only_verified'])
                self.assertTrue(all(r['physical_page'] is r['printed_footer'] is None
                                    for r in report['rows']))

    def test_reordered_rows_require_paragraph_identity_and_never_match_by_ordinal(self):
        doc = Document(self.updated)
        a,b = [p._p for p in doc.paragraphs[2:4]]
        a.append(b[-1])  # Move only the outer end. The complete link fields move with their rows.
        a.addprevious(b)
        doc.save(self.updated)
        out = self.signals()
        report = out['comparison']['refresh_signals']
        self.assertEqual([r['anchor'] for r in out['after']['rows']], ['_TocNewb','_TocNewa'])
        self.assertEqual([(r['before_anchor'],r['after_anchor'],r['after_folio']) for r in report['rows']],
                         [('a','_TocNewa','2'),('b','_TocNewb','5')])
        self.assertIsNone(report['same_length_renames'])
        self.assertEqual(report['control_status'],'not_supplied')
        self.assertEqual(out["comparison"]["cache_changes"],[])

    def test_unknown_control_or_contradictory_control_never_yields_zero_renames(self):
        from io import BytesIO
        original = self.control.read_bytes()
        unmodified = self.edited.read_bytes()
        for case in ('changed_title','changed_cached_number','moved_alias','malformed','conflicting',
                     'repeated','foreign','missing_row'):
            with self.subTest(case=case):
                self.edited.write_bytes(unmodified)
                doc = Document(BytesIO(original))
                p,q = [n.getparent() for n in doc._element.body.iter(qn('w:bookmarkStart'))]
                if case == 'changed_title':
                    next(q.iter(qn('w:t'))).text = 'Already edited'
                elif case == 'changed_cached_number':
                    doc.paragraphs[3]._p.findall('.//'+qn('w:t'))[-1].text = '11'
                elif case == 'moved_alias':
                    p.insert(1,node('bookmarkStart',name='untouched',id='80'))
                    p.append(node('bookmarkEnd',id='80'))
                    left = Document(self.edited)
                    target = list(left._element.body.iter(qn('w:bookmarkStart')))[1].getparent()
                    target.insert(1,node('bookmarkStart',name='untouched',id='80'))
                    target.append(node('bookmarkEnd',id='80'))
                    left.save(self.edited)
                elif case == 'malformed':
                    q.set(qn('w14:paraId'),'00000000')
                elif case == 'conflicting':
                    q.set(qn('w14:paraId'),'00001001')
                elif case == 'repeated':
                    for t in (p,q):
                        t.set(qn('w14:paraId'),'00001002')
                elif case == 'foreign':
                    q.set('{urn:unknown}paraId','00001002')
                elif case == 'missing_row':
                    a,b = [p._p for p in doc.paragraphs[2:4]]
                    a.append(b[-1])
                    b.getparent().remove(b)
                doc.save(self.control)
                out = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
                report = out['comparison']['refresh_signals']
                self.assertEqual(report['control_status'],'hold',case)
                self.assertIsNone(report['same_length_renames'])
                self.assertTrue(report['unbound_before_to_control'])
                self.assertEqual(report['changed_saved_folios'],2)
                self.assertFalse(report['native_verified'])

    def test_unmatched_rows_never_count_as_unchanged_or_disclose_unrelated_names(self):
        for p in (self.edited,self.updated):
            doc = Document(p)
            first = doc.paragraphs[0]._p
            first.insert(0,node('bookmarkStart',name='unrelated_hidden_internal',id='80'))
            first.append(node('bookmarkEnd',id='80'))
            if p == self.updated:
                target = next(doc._element.body.iter(qn('w:bookmarkStart')))
                self.assertIs(target.getparent(),first)
                other = list(doc._element.body.iter(qn('w:bookmarkStart')))[-1]
                del other.getparent().attrib[qn('w14:paraId')]
            doc.save(p)
        out = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
        report = out['comparison']['refresh_signals']
        self.assertEqual(report['correspondence_status'],'hold')
        self.assertEqual(report['control_status'],'hold')
        self.assertEqual(report['unresolved_before'],['b'])
        self.assertEqual(report['unresolved_after'],['_TocNewb'])
        self.assertEqual(len(report['rows']),1)
        self.assertIsNone(report['changed_saved_folios'])
        self.assertIsNone(report['changed_saved_titles'])
        self.assertIsNone(report['same_length_renames'])
        self.assertNotIn('unrelated_hidden_internal',json.dumps(out))
        self.assertNotIn('_bookmark_keys',json.dumps(out))

    def test_nonliteral_folio_and_ambiguous_field_payloads_are_rejected(self):
        from io import BytesIO
        raw = self.edited.read_bytes()
        for case in ('alias_start','alias_end','column','blank_text','bad_order','bad_flag','missing_link_flag',
                     'bad_space','tab_value','stray_instruction','trailing_space','bad_break','bad_style_kind',
                     'unknown_alias','bookmark_alias_start','blank_mark','hidden_break'):
            with self.subTest(case=case):
                d = Document(BytesIO(raw))
                first = next(d._element.body.iter(qn('w:hyperlink')))
                mark = next(d._element.body.iter(qn('w:bookmarkStart')))
                end = next(d._element.body.iter(qn('w:bookmarkEnd')))
                field = next(d._element.body.iter(qn('w:instrText')))
                br = next(d._element.body.iter(qn('w:br')))
                if case == 'alias_start':
                    mark.set('{urn:other}name','shadow')
                elif case == 'alias_end':
                    end.set('{urn:other}id','80')
                elif case == 'column':
                    mark.set(qn('w:colFirst'),'0')
                elif case == 'blank_text':
                    first[0][0].text = '  '
                elif case == 'bad_order':
                    field.text = r'TOC \o "3-1" \h'
                elif case == 'bad_flag':
                    field.text = r'TOC \o "1-3" \h \h'
                elif case == 'missing_link_flag':
                    field.text = r'TOC \o "1-3" \z \u'
                elif case == 'bad_space':
                    first[0][0].set('{http://www.w3.org/XML/1998/namespace}space','bad')
                elif case == 'tab_value':
                    first[1][0].set(qn('w:val'),'right')
                elif case == 'stray_instruction':
                    next(first.iter(qn('w:instrText'))).set('{urn:alias}instr','raw')
                elif case == 'trailing_space':
                    list(first.iter(qn('w:t')))[-1].text = '8 '
                elif case == 'bad_break':
                    br.set('{urn:alias}type','page')
                elif case == 'bad_style_kind':
                    mark.getparent()[0][0].set(qn('w:val'),'DefaultParagraphFont')
                elif case in ('unknown_alias','bookmark_alias_start','blank_mark'):
                    name={'unknown_alias':'a url', 'bookmark_alias_start':'_GoBack01',
                          'blank_mark':'extra'}[case]
                    alias = node('bookmarkStart',name=name,id='80')
                    mark.addprevious(alias)
                    end.addnext(node('bookmarkEnd',id='80'))
                    if case == 'blank_mark':
                        alias.text = 'bad'
                elif case == 'hidden_break':
                    props = node('rPr')
                    props.append(node('vanish'))
                    br.addprevious(props)
                d.save(self.edited)
                result = self.signals()
                self.assertEqual(result['status'],'hold',case)
                self.assertNotIn('before',result)
                self.assertNotIn('comparison',result)

    def test_pagination_hint_is_not_an_explicit_page_break(self):
        d = Document(self.updated)
        br = next(d._element.body.iter(qn('w:br')))
        br.getparent().replace(br,node('lastRenderedPageBreak'))
        d.save(self.updated)
        result = self.signals(signal_control=self.control, signal_control_sha=sha(self.control))
        report = result['comparison']['refresh_signals']
        self.assertEqual(report['page_break_counts'],{'control':0,'before':1,'after':0})
        self.assertEqual(report['rows'][1]['preceding_body_page_breaks'],{'control':0,'before':1,'after':0})
        self.assertFalse(report['printed_folios_verified'])

    def test_failed_preflight_does_not_turn_into_native_mode_on_bad_document(self):
        from unittest.mock import patch
        for exception in (AttributeError, IndexError, OverflowError, TypeError, RuntimeError):
            with self.subTest(exception=exception):
                with patch('toc_refresh_signals.signal_context',side_effect=exception('not an anonymous path')):
                    result = self.signals()
                self.assertEqual(result['status'],'hold')
                self.assertNotIn('before',result)
                self.assertEqual(result['findings'],['refresh_signal_scope_unresolved'])


    def test_foreign_character_data_and_ambiguous_properties_are_rejected(self):
        from io import BytesIO
        from lxml import etree as E
        from zipfile import ZipFile
        raw = self.edited.read_bytes()
        w = qn('w:t')[:-1]
        cases = ('run_text', 'run_tail', 'token_tail', 'link_text', 'link_tail',
                 'row_text', 'heading_text', 'heading_tail', 'heading_shadow',
                 'break_alias', 'break_type', 'break_tail', 'shadow_paragraph_style',
                 'missing_base', 'two_bases', 'cross_type', 'duplicate_rstyle',
                 'stray_outline', 'misplaced_style', 'hidden_default_parent')
        for case in cases:
            with self.subTest(case=case):
                with ZipFile(BytesIO(raw)) as src, ZipFile(self.edited, 'w') as dst:
                    for entry in src.infolist():
                        data = src.read(entry)
                        if entry.filename == 'word/document.xml':
                            doc = E.fromstring(data)
                            link = next(doc.iter(w+'hyperlink'))
                            p, r = link.getparent(), link[0]
                            h = next(doc.iter(w+'bookmarkStart')).getparent()
                            br = next(doc.iter(w+'br'))
                            if case in ('run_text', 'link_text', 'row_text', 'heading_text'):
                                {'run_text':r, 'link_text':link, 'row_text':p,
                                 'heading_text':h}[case].text = 'unbound'
                            elif case in ('run_tail', 'link_tail', 'token_tail', 'heading_tail', 'break_tail'):
                                {'run_tail':r, 'link_tail':link, 'token_tail':r[-1],
                                 'heading_tail':h.find(w+'r'), 'break_tail':br}[case].tail = 'unbound'
                            elif case == 'heading_shadow':
                                h[0][0].set('{urn:other}val','Normal')
                            elif case == 'break_alias':
                                br.attrib.clear()
                                br.set('{urn:other}type','page')
                            elif case == 'break_type':
                                br.set(w+'type','unknown')
                            elif case == 'shadow_paragraph_style':
                                h[0].append(node('pStyle',val='Normal'))
                            elif case == 'duplicate_rstyle':
                                props = node('rPr')
                                r.insert(0,props)
                                for _ in range(2):
                                    props.append(node('rStyle',val='DefaultParagraphFont'))
                            elif case == 'stray_outline':
                                h[0].append(node('outlineLvl',val='0'))
                                h[0][-1].set('{urn:other}val','9')
                            elif case == 'misplaced_style':
                                props = node('rPr')
                                r.insert(0,props)
                                props.append(node('pStyle',val='Normal'))
                            data = E.tostring(doc)
                        elif entry.filename == 'word/styles.xml':
                            doc = E.fromstring(data)
                            ident = 'DefaultParagraphFont' if case == 'hidden_default_parent' else 'Heading1'
                            style = next(n for n in doc.iter(w+'style') if n.get(w+'styleId') == ident)
                            if case in ('missing_base','cross_type'):
                                style.find(w+'basedOn').set(w+'val',
                                    'Unavailable' if case == 'missing_base' else 'DefaultParagraphFont')
                            elif case in ('two_bases','hidden_default_parent'):
                                style.append(node('basedOn',val='Unavailable'))
                            data = E.tostring(doc)
                        dst.writestr(entry,data)
                result = self.signals()
                self.assertEqual(result['status'],'hold',case)
                self.assertNotIn('comparison',result)
                self.assertNotIn('before',result)

    def test_one_unbound_content_control_can_be_observed_but_placeholder_cannot(self):
        from io import BytesIO
        raw = self.edited.read_bytes()
        for case in ('ordinary','placeholder','duplicate','end_before','field_in_properties',
                     'mapped','locked','hyperlink_in_properties','revised','repeated_content'):
            with self.subTest(case=case):
                d = Document(BytesIO(raw))
                sdt, props, content = node('sdt'), node('sdtPr'), node('sdtContent')
                sdt.extend([props,content])
                rows = [p._p for p in d.paragraphs[1:4]]
                rows[0].addprevious(sdt)
                for p in rows:
                    content.append(p)
                if case == 'placeholder':
                    props.append(node('showingPlcHdr'))
                elif case == 'duplicate':
                    props.addnext(node('sdtPr'))
                elif case == 'end_before':
                    props.addprevious(node('sdtEndPr'))
                elif case == 'field_in_properties':
                    props.append(node('fldSimple',instr=' PAGE '))
                elif case == 'mapped':
                    props.append(node('dataBinding',storeItemID='unknown'))
                elif case == 'locked':
                    props.append(node('lock',val='contentLocked'))
                elif case == 'hyperlink_in_properties':
                    props.append(node('hyperlink',anchor='b'))
                elif case == 'revised':
                    props.append(node('ins'))
                elif case == 'repeated_content':
                    suffix = node('sdtContent')
                    suffix.append(node('p'))
                    content.addnext(suffix)
                d.save(self.edited)
                result = self.signals()
                if case == 'ordinary':
                    self.assertEqual(result['status'],'diagnostic_only',result['findings'])
                    self.assertEqual(result['comparison']['refresh_signals']['changed_saved_titles'],1)
                else:
                    self.assertEqual(result['status'],'hold',case)
                    self.assertNotIn('comparison',result)
