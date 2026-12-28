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
