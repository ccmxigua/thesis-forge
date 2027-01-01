"""Synthetic structural cases. No visual, native or approval claims."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.enum.style import WD_STYLE_TYPE
from tests.test_native_toc_folio_gate import docfile, field, node

CLI = Path(__file__).resolve().parents[1] / "scripts/native_toc_cache_diagnostic.py"
NAME = "Section_二"
LEAK = "unexpected-private-information"


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def run_cli(a, b, flags=("--standalone-targets-only", "--include-local-markup")):
    observed = [digest(a), digest(b)]
    r = subprocess.run([sys.executable, str(CLI), str(a), str(b), "--before-sha256",
                        observed[0], "--after-sha256", observed[1], *flags],
                       text=True, capture_output=True, timeout=30)
    assert observed == [digest(a), digest(b)]
    assert r.returncode in (0, 2) and LEAK not in r.stdout and LEAK not in r.stderr, r.stderr
    return r


def reference(p, name=NAME, label="jump", history="1"):
    a = node("hyperlink", anchor=name, history=history)
    for token in [label[:1], label[1:]]:
        r = node("r")
        t = node("t")
        t.text = token
        r.append(t)
        a.append(r)
    p._p.append(a)
    return a


def fixture(path, variant, *, mode="markup", toc_markup=True):
    docfile(path, markup=toc_markup)
    d = Document(path)
    # This ordinary table is outside the directory and body references.
    d.add_table(rows=1, cols=1).cell(0, 0).text = "ordinary table"
    h = d.add_heading("", level=2)
    h._p.append(node("bookmarkStart", name=NAME, id="51"))
    h.add_run("Section")
    h.add_run(" revised" if variant == "rename" else " Two")
    h._p.append(node("bookmarkEnd", id="51"))
    if variant == "partial":
        h.add_run(" beyond")
    if variant == "control_target":
        for r in h.runs:
            r.text = "\u202e\u0301"
    if variant == "duplicate_target_marker":
        h.runs[0]._r.insert(0, node("lastRenderedPageBreak"))
        h.runs[0]._r.insert(0, node("lastRenderedPageBreak"))
    if variant == "hidden_target":
        h.runs[0].font.hidden = True
    if variant == "case":
        h._p.find(qn("w:bookmarkStart")).set(qn("w:name"), NAME.lower())
    if variant == "duplicate":
        h._p.insert(1, node("bookmarkStart", name=NAME.upper(), id="53"))
        h._p.append(node("bookmarkEnd", id="53"))
    p = d.add_paragraph("Read ")
    if variant == "table":
        p = d.tables[0].cell(0, 0).paragraphs[0]
    if mode == "complex":
        field(p, ' HYPERLINK \\l "' + NAME + '" ', "jump")
    elif mode == "simple":
        s = node("fldSimple", instr=' HYPERLINK \\l "' + NAME + '" ')
        r = node("r")
        t = node("t")
        t.text = "jump"
        r.append(t)
        s.append(r)
        p._p.append(s)
    elif variant != "removed":
        n = reference(p, "Unknown" if variant == "retarget" else NAME,
                      "changed" if variant == "reword" else "jump")
        if variant == "control_cache":
            for r in n:
                r[-1].text = "\u200b\u2060"
        if variant == "property_marker":
            n[0].insert(0, node("rPr"))
            n[0][0].append(node("lastRenderedPageBreak"))
        if variant in {"space_marker", "marker", "duplicate_marker", "orphan_marker"}:
            mark = node("lastRenderedPageBreak")
            n[0].insert(0, mark)
            if variant == "space_marker":
                mark.text = " "
            if variant == "duplicate_marker":
                n[0].insert(0, node("lastRenderedPageBreak"))
            if variant == "orphan_marker":
                n[0].remove(n[0][-1])
        if variant == "external":
            n.set(qn("r:id"), "rId7")
            n[0][-1].text = LEAK
        if variant == "uri":
            n.set(qn("w:anchor"), "https://invalid.invalid/" + LEAK)
            n[0][-1].text = LEAK
        if variant == "nested":
            n.append(node("fldSimple", instr=" PAGE "))
        if variant == "history":
            n.set(qn("w:history"), "invalid")
        if variant == "hidden":
            n[0].insert(0, node("rPr"))
            n[0][0].append(node("vanish"))
        if variant == "hidden_style":
            s = d.styles.add_style("Invisible synthetic", WD_STYLE_TYPE.CHARACTER)
            s.font.hidden = True
            n[0].insert(0, node("rPr"))
            n[0][0].append(node("rStyle", val=s.style_id))
        if variant == "conditional":
            p._p.remove(n)
            field(p, ' IF 1 = 1 "A" "B" ')
            p._p.append(n)
            p.add_run()._r.append(node("fldChar", fldCharType="end"))
        if variant == "revision":
            wrapper = node("ins")
            p._p.append(wrapper)
            wrapper.append(n)
        if variant == "extra":
            reference(p)
        if variant == "plain_external":
            q = d.add_paragraph()
            ext = reference(q, label=LEAK)
            del ext.attrib[qn("w:anchor")]
            ext.set(qn("r:id"), "rId7")
        if variant == "simple_parent":
            wrapper = node("fldSimple", instr=" PAGE ")
            p._p.append(wrapper)
            wrapper.append(n)
    field(d.add_paragraph(), " PAGEREF " + NAME + " \\h ", "12")
    d.save(path)
    return path


@pytest.fixture
def pair(tmp_path):
    return fixture(tmp_path/"first.docx", "", mode="complex", toc_markup=False), tmp_path/"saved.docx"


def test_default_is_field_only_and_opt_in_follows_the_saved_link(pair):
    a,b = pair
    fixture(b, "")
    v1 = json.loads(run_cli(a,b,("--standalone-targets-only",)).stdout)
    assert v1["protocol"].endswith("_v1")
    assert [len(v1[s]["references"]) for s in ("before","after")] == [2,1]
    q = run_cli(a,b)
    assert q.returncode == 0, q.stderr + q.stdout
    d = json.loads(q.stdout)
    assert d["protocol"].endswith("_v2") and d["status"] == "diagnostic_only"
    assert [r["field_kind"] for r in d["after"]["references"]] == ["markup","complex"]
    assert d["after"]["references"][0]["hyperlink_switch"] is None
    assert [r["anchor"] for r in d["after"]["references"]] == [NAME,NAME]
    assert d["after"]["references"][0]["target_range_text_sha256"] == sha256(b"Section Two").hexdigest()
    assert d["after"]["references"][0]["target_covers_paragraph_text"] is True
    assert d["comparison"]["different_bound_groups"] == []
    assert len(d["comparison"]["representation_changes"]) == 1
    for k in ("native_verified","submission_ready","interactive_click_verified",
              "whole_refresh_verified","printed_folios_verified"):
        assert d[k] is False


@pytest.mark.parametrize("variant",["partial","rename","removed","reword","extra","retarget","case"])
def test_changed_counts_or_literal_bindings_do_not_inherit_results(pair,variant):
    a,b = pair
    fixture(b,variant)
    q = run_cli(a,b)
    d = json.loads(q.stdout)
    assert q.returncode == 0 and d["comparison"]["different_bound_groups"]
    assert not d["comparison"]["representation_changes"]
    if variant == "partial":
        assert d["after"]["references"][0]["target_covers_paragraph_text"] is False
    if variant in ("case", "retarget"):
        assert d["after"]["references"][0]["target_status"] == ("missing" if variant=="retarget" else "case_alias_unresolved")


@pytest.mark.parametrize("variant",["uri","external","nested","history","hidden","hidden_style",
                                    "control_cache", "control_target", "duplicate_target_marker",
                                    "space_marker", "duplicate_marker", "orphan_marker", "property_marker",
                                    "hidden_target","revision","conditional","simple_parent","table","duplicate"])
def test_ambiguous_or_ineligible_markup_holds_without_raw_values(pair,variant):
    a,b = pair
    fixture(b,variant)
    q = run_cli(a,b)
    d = json.loads(q.stdout)
    assert q.returncode == 2 and d["status"] == "hold" and d["findings"]
    assert "after" not in d and "before" not in d


def test_literal_saved_marker_retains_bound_target(pair):
    a, b = pair
    fixture(b, "marker")
    q = run_cli(a, b)
    d = json.loads(q.stdout)
    assert q.returncode == 0 and d["comparison"]["different_bound_groups"] == []
    assert d["interactive_click_verified"] is False


def test_simple_local_representation_and_unrelated_external_link(pair):
    a,b = pair
    fixture(a, "", mode="simple")
    fixture(b, "plain_external")
    q = run_cli(a,b)
    d = json.loads(q.stdout)
    assert q.returncode == 0 and len(d["after"]["references"]) == 2
    assert d["comparison"]["different_bound_groups"] == []
    assert d["comparison"]["representation_changes"][0]["before_kinds"] == {"simple":1}


def test_requires_independent_revisions_and_explicit_opt_in(pair):
    a,b = pair
    fixture(b, "")
    q = run_cli(a,a)
    assert q.returncode==2 and json.loads(q.stdout)["status"]=="hold"
    for flags in [("--include-local-markup",),("--standalone-targets-only","--include-local-markup","--refresh-signals")]:
        q=run_cli(a,b,flags)
        assert q.returncode==2 and not q.stdout


def change_page_field(path, variant):
    d = Document(path)
    p = d.paragraphs[-1]
    code = p._p.find(".//" + qn("w:instrText"))
    sep = p.runs[2]._r
    content = p.runs[3]._r
    if variant == "lost_switch":
        code.text = code.text.replace("\\h", "")
    elif variant == "split":
        rest = node("instrText")
        rest.text, code.text = code.text[3:], code.text[:3]
        next_run = node("r")
        next_run.append(rest)
        sep.addprevious(next_run)
        content[-1].text = "1"
        t = node("t")
        t.text = "2"
        content.append(t)
    elif variant == "dirty":
        p.runs[0]._r[0].set(qn("w:dirty"),"true")
    elif variant == "locked":
        p.runs[-1]._r[0].set(qn("w:fldLock"),"1")
    elif variant == "other_attribute":
        content[0].set(qn("w:val"),"invalid")
    elif variant == "cross_paragraph":
        end = p.runs[-1]._r
        q = d.add_paragraph()
        q._p.append(content)
        q._p.append(end)
    elif variant == "inline_control":
        content.append(node("tab"))
    elif variant == "foreign":
        code.text = ' PAGEREF "' + LEAK + '" \\p '
    elif variant == "invalid_code_order":
        code.getparent().addnext(content)
        p.runs[-1]._r.addprevious(d.add_paragraph("12").runs[0]._r)
    elif variant == "simple_external":
        p.clear()
        f=node("fldSimple", instr=" PAGEREF " + NAME + " \\h ")
        f.set(qn("r:id"),"rId7")
        f.append(d.add_paragraph("12").runs[0]._r)
        p._p.append(f)
    elif variant == "inside_external":
        holder = node("hyperlink")
        holder.set(qn("r:id"),"rId7")
        for r in list(p._p):
            holder.append(r)
        p._p.append(holder)
    elif variant == "nested_non_toc":
        q = d.add_paragraph()
        field(q, ' IF 1 = 1 "A" "B" ')
        for r in list(p._p):
            q._p.append(r)
        q.add_run()._r.append(node("fldChar", fldCharType="end"))
    else:
        raise ValueError(variant)
    d.save(path)


@pytest.mark.parametrize("variant",["dirty","locked","other_attribute","cross_paragraph",
                                    "inline_control","foreign","invalid_code_order","simple_external",
                                    "inside_external","nested_non_toc"])
def test_dynamic_or_ambiguous_local_fields_hold(pair,variant):
    a,b=pair
    fixture(b, "")
    change_page_field(b,variant)
    q=run_cli(a,b)
    assert q.returncode == 2 and json.loads(q.stdout)["status"]=="hold"


def test_pageref_h_switch_change_is_reported_and_runs_can_split(pair):
    a,b=pair
    fixture(b, "")
    change_page_field(b,"lost_switch")
    q = run_cli(a,b)
    d = json.loads(q.stdout)
    assert q.returncode == 0
    diff = d["comparison"]["different_bound_groups"]
    assert len(diff) == 2 and {r["pageref_h"] for r in diff} == {False,True}
    assert all(r["opcode"] == "PAGEREF" for r in diff)
    fixture(b, "")
    change_page_field(b,"split")
    q = run_cli(a,b)
    assert q.returncode == 0 and json.loads(q.stdout)["comparison"]["different_bound_groups"] == []


@pytest.mark.parametrize("case",["wrong_before","wrong_after","symlink","hardlink"])
def test_separate_regular_files_and_both_pins_are_required(pair,case):
    a,b=pair
    if case=="symlink":
        b.symlink_to(a)
    elif case=="hardlink":
        import os
        os.link(a,b)
    else:
        fixture(b, "")
    pins = [digest(a),digest(b)]
    if case.startswith("wrong_"):
        pins[int(case=="wrong_after")]="f"*64
    q=subprocess.run([sys.executable, str(CLI), str(a), str(b),"--before-sha256",pins[0],
                      "--after-sha256",pins[1],"--standalone-targets-only","--include-local-markup"],
                     capture_output=True, text=True, timeout=30)
    assert q.returncode == 2 and json.loads(q.stdout)["status"]=="hold"


def test_markup_cache_is_hashed_without_disclosing_the_text(pair):
    a,b=pair
    fixture(b, "")
    d=Document(b)
    link = d.paragraphs[-2]._p.find(qn("w:hyperlink"))
    link[0][-1].text = LEAK
    d.save(b)
    q = run_cli(a,b)
    assert q.returncode==0 and json.loads(q.stdout)["after"]["references"][0]["cache"] is None


def target_edit(path,mode):
    d=Document(path)
    h=d.paragraphs[-3]
    begin=h._p.find(qn("w:bookmarkStart"))
    end=h._p.find(qn("w:bookmarkEnd"))
    if mode=="duplicate_text":
        d.add_paragraph(h.text)
    elif mode=="collapsed":
        begin.addnext(end)
    elif mode=="break":
        h.runs[0]._r.insert(0,node("lastRenderedPageBreak"))
    elif mode=="other_character":
        h.runs[0]._r.append(node("tab"))
    elif mode=="unknown_style":
        props=h.runs[0]._r.get_or_add_rPr()
        props.append(node("rStyle",val="MissingCharacter"))
    elif mode=="insert_object":
        h.runs[0]._r.append(node("object"))
    elif mode=="wrapper":
        wrapper=node("smartTag")
        p=d.paragraphs[-2]._p
        p.append(wrapper)
        wrapper.append(p.find(qn("w:hyperlink")))
    elif mode=="offset_1" or mode=="offset_2":
        runs=h.runs
        runs[0].text="Unit"
        runs[1].text="Unit"
        if mode=="offset_1":
            runs[0]._r.addnext(end)
        else:
            runs[0]._r.addnext(begin)
    else:
        raise ValueError(mode)
    d.save(path)


@pytest.mark.parametrize("variant",["duplicate_text","collapsed","unknown_style","other_character",
                                    "insert_object","wrapper"])
def test_ambiguous_or_non_text_target_and_nonliteral_parent_hold(pair,variant):
    a,b=pair
    fixture(b,"")
    target_edit(b,variant)
    q=run_cli(a,b)
    assert q.returncode==2 and json.loads(q.stdout)["status"]=="hold"


def test_moving_to_same_word_in_same_paragraph_still_changes_the_binding(pair):
    a,b=pair
    fixture(b,"")
    target_edit(a,"offset_1")
    target_edit(b,"offset_2")
    q=run_cli(a,b)
    j=json.loads(q.stdout)
    assert q.returncode==0
    assert {r["target_range_offset"] for r in j["comparison"]["different_bound_groups"]}=={0,4}
    assert not j["comparison"]["representation_changes"]


def test_rendered_page_break_and_nested_pageref_in_toc_are_not_body_changes(pair):
    a,b=pair
    fixture(b,"")
    target_edit(b,"break")
    d=Document(b)
    # A complete TOC can wrap a page field in local hyperlink markup.
    toc_link=d.paragraphs[2]._p.find(qn("w:hyperlink"))
    toc_link.remove(toc_link[-1])
    q=d.add_paragraph()
    field(q,' PAGEREF a \\h ',"12")
    for r in list(q._p):
        toc_link.append(r)
    d.save(b)
    result=run_cli(a,b)
    j=json.loads(result.stdout)
    assert result.returncode==0
    assert len(j["after"]["references"])==2
    assert not j["comparison"]["different_bound_groups"]
    assert len(j["comparison"]["representation_changes"])==1


def test_malformed_saved_copy_cannot_be_trusted(pair):
    a,b=pair
    b.write_bytes(b"not an OOXML document")
    q=run_cli(a,b)
    assert q.returncode==2 and json.loads(q.stdout)["status"]=="hold"
