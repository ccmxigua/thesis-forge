"""Source-bound CLI and serialized cover and font precedence checks, all synthetic."""
from copy import deepcopy
from io import BytesIO
import json
import subprocess

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from tests.test_reconstructed_property_authority import digest, review_args
from apply_format_spec import (
    _apply_editable_run_font, apply_cover, audit_cover, compile_cover_contract, set_font,
)


def example():
    fields = [("title_zh", "主标题"), ("title_en", "Title"),
              ("program_name", "学科："), ("completion_date", "提交日期")]
    cover = {"institution": "Institute", "fields": [
        {"id": key, "order": i, "label": name, "display_policy": "required",
         "value_from": "thesis_profile.cover_metadata." + key}
        for i, (key, name) in enumerate(fields, 1)]}
    profile = {"schema_version": "1.0", "degree_level": "master", "writing_language": "zh",
               "cover_metadata": {
                   "trust": {"source": "source_document", "confirmed": True},
                   "student_id": "NEUTRAL", "author_name": "Anonymous", "supervisor_name": "Anonymous",
                   "title_zh": "独立样本", "title_en": "Separate control",
                   "program_name": "学科：示例方向", "completion_date": "2026-06"}}
    roles = {
        "thesis_title_zh": {"font": {"size_pt": 19, "cjk": "SyntheticEast", "bold": True},
                            "paragraph": {"alignment": "left"}},
        "thesis_title_en": {"font": {"size_pt": 13, "latin": "SyntheticWest", "bold": False},
                            "paragraph": {"alignment": "right"}},
        "cover_field_label": {"font": {"size_pt": 13, "cjk": "LabelEast"}},
        "cover_field_value": {"font": {"size_pt": 11, "cjk": "ValueEast", "latin": "ValueWest"}},
    }
    return cover, profile, roles


def exercise(root, doc, roles, mapping, overrides=None):
    args, src, spec, out, audit = review_args(root, doc, roles, mapping, spec_overrides=overrides)
    before = digest(src), digest(spec)
    cp = subprocess.run(args, capture_output=True, text=True, timeout=120)
    assert (digest(src), digest(spec)) == before
    assert cp.returncode == 0, (cp.stderr + cp.stdout)[-1400:]
    report = json.loads((audit / "validation-report.json").read_text())
    visible = json.loads((audit / "visible-instance-format.json").read_text())
    assert report["submission_ready"] is False
    assert visible["serialized_docx_sha256"] == digest(out)
    return Document(out), visible


def fonts(obj):
    return {name.split("}")[-1]: value for name, value in
            obj._element.find(qn("w:rPr")).find(qn("w:rFonts")).attrib.items()}


def paragraph(doc, text):
    actual = [p for p in doc.paragraphs if p.text.strip() == text]
    assert len(actual) == 1
    return actual[0]


def test_formal_roles_reach_generated_runs_and_receipts(tmp_path):
    cover, profile, roles = example()
    doc = Document()
    body = doc.add_paragraph("Unrelated text")
    body.runs[0].font.size = Pt(17)
    mapping = {key: "Neutral " + key for key in roles}
    for name in mapping.values():
        doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH).base_style = doc.styles["Normal"]
    check, visible = exercise(tmp_path, doc, roles, mapping, {"cover": cover, "thesis_profile": profile})
    zh = paragraph(check, "独立样本")
    en = paragraph(check, "Separate control")
    assert (zh.runs[0].font.size.pt, zh.alignment) == (19, WD_ALIGN_PARAGRAPH.LEFT)
    assert (en.runs[0].font.size.pt, en.alignment) == (13, WD_ALIGN_PARAGRAPH.RIGHT)
    assert zh.runs[0].bold is True and en.runs[0].bold is False
    assert fonts(zh.runs[0])["eastAsia"] == "SyntheticEast"
    assert fonts(en.runs[0])["ascii"] == "SyntheticWest"
    assert paragraph(check, "Unrelated text").runs[0].font.size.pt == 17
    for label, value in [("学科：", "学科：示例方向"), ("提交日期：", "2026-06")]:
        p = paragraph(check, label + value)
        first, second = p.runs[:2]
        assert (first.text, first.font.size.pt, fonts(first)["eastAsia"]) == (label, 13, "LabelEast")
        assert (second.text, second.font.size.pt, fonts(second)["ascii"]) == (value, 11, "ValueWest")
        assert fonts(second)["eastAsia"] == "ValueEast"
        assert p.paragraph_format.page_break_before is False
    for role, details in roles.items():
        records = visible["instance_evidence"][role]
        assert len(records) == (2 if role.startswith("cover_") else 1)
        assert visible["actual_by_role"][role]["font"]["size_pt"] == details["font"]["size_pt"]
        assert visible["role_observability"][role]["font.size_pt"]["observed"] is True
    by_role = visible["instance_evidence"]
    assert [r["font_text_span"] for r in by_role["cover_field_label"]] == [[0, 3], [0, 5]]
    assert [r["font_text_span"] for r in by_role["cover_field_value"]] == [[3, 10], [5, 12]]


def test_legacy_title_defaults_and_idempotent_regeneration():
    cover, profile, roles = example()
    doc = Document()
    doc.styles["Normal"].paragraph_format.page_break_before = True
    body = doc.add_paragraph("Separate control", style="Title")
    original = body._p.xml
    source = deepcopy((cover, profile, roles))
    apply_cover(doc, cover, profile)
    assert [p.runs[0].font.size.pt for p in doc.paragraphs[1:3]] == [22, 16]
    for _ in range(2):
        targets = []
        apply_cover(doc, cover, profile, role_specs=roles, generated_targets=targets)
        assert len(targets) == 6 and len(doc.paragraphs) == 6
        assert not audit_cover(doc, cover, profile)
        assert len(doc.element.xpath('.//w:br[@w:type="page"]')) == 1
        assert all(p.paragraph_format.page_break_before is False for p in doc.paragraphs[1:5])
        assert body._p.xml == original
    stream = BytesIO()
    doc.save(stream)
    check = Document(stream)
    assert not audit_cover(check, cover, profile)
    assert [p.runs[0].font.size.pt for p in check.paragraphs[1:3]] == [19, 13]
    assert (cover, profile, roles) == source


def test_only_requested_role_gets_font_and_untrusted_value_stays_pending():
    cover, profile, roles = example()
    profile["cover_metadata"]["trust"]["confirmed"] = False
    cover["fields"][0]["label_display_policy"] = "always"
    cover["fields"][2]["display_policy"] = "optional"
    cover["fields"][2]["label_display_policy"] = "always"
    d = Document()
    d.add_paragraph("Keep the body")
    targets = []
    details = apply_cover(d, cover, profile, role_specs={"cover_field_value": roles["cover_field_value"]},
                          generated_targets=targets)
    assert details["trusted_fields_written"] == 0 and details["label_only_fields_written"] == 1
    assert not targets and "示例方向" not in d.element.xml
    assert paragraph(d, "学科：").runs[0].font.size is None
    p = paragraph(d, "提交日期：——")
    assert p.runs[0].font.size is None and p.runs[1].font.size.pt == 11
    assert not audit_cover(d, cover, profile)


@pytest.mark.parametrize("where", ["contract", "cover"])
def test_protected_assembly_rejected_before_touching_existing_doc(where):
    cover, profile, roles = example()
    doc = Document()
    apply_cover(doc, cover, profile)
    original = doc.element.xml, doc.styles.element.xml
    contract = compile_cover_contract(cover, profile)
    (cover if where == "cover" else contract)["layout_id"] = "official_template_regions"
    with pytest.raises(ValueError, match="verified official"):
        apply_cover(doc, cover, profile, contract, role_specs=roles)
    assert (doc.element.xml, doc.styles.element.xml) == original


THEMES = {"asciiTheme": "majorAscii", "hAnsiTheme": "majorHAnsi",
          "eastAsiaTheme": "minorEastAsia", "cstheme": "minorBidi"}
INITIAL = {**THEMES, "ascii": "Old", "hAnsi": "Old", "eastAsia": "原字",
           "cs": "Other", "hint": "eastAsia"}


def themed(item):
    slot = item._element.get_or_add_rPr().get_or_add_rFonts()
    for name, value in INITIAL.items():
        slot.set(qn("w:" + name), value)


@pytest.mark.parametrize("spec", [{"cjk": "仿宋"}, {"latin": "New Face"}, {"size_pt": 14},
                                  {"latin": "Other Latin", "cjk": "新字"}])
def test_theme_conflicts_cleared_only_for_requested_slots(spec):
    d = Document()
    p = d.add_heading("Heading 标题", 1)
    expected = INITIAL.copy()
    if "latin" in spec:
        for key in ("ascii", "hAnsi", "cs"):
            expected[key] = spec["latin"]
            del expected["cstheme" if key == "cs" else key + "Theme"]
    if "cjk" in spec:
        expected["eastAsia"] = spec["cjk"]
        del expected["eastAsiaTheme"]
    for obj, fn in ((p.style, set_font), (p.runs[0], _apply_editable_run_font)):
        themed(obj)
        fn(obj, spec)
        after = obj._element.xml
        fn(obj, spec)
        assert obj._element.xml == after and fonts(obj) == expected


def test_theme_replaced_on_active_header_only(tmp_path):
    doc = Document()
    doc.add_heading("Section heading", 1)
    p = doc.sections[0].header.paragraphs[0]
    inactive = doc.sections[0].first_page_header.paragraphs[0]
    themed(inactive.add_run("Inactive title"))
    themed(p.style)
    for kind in ("begin", "instruction", "separate", "result", "end"):
        run = p.add_run()
        themed(run)
        if kind == "result":
            run.text = "Heading 标题"
        elif kind == "instruction":
            node = OxmlElement("w:instrText")
            node.text = " STYLEREF 1 "
            run._r.append(node)
        else:
            node = OxmlElement("w:fldChar")
            node.set(qn("w:fldCharType"), kind)
            run._r.append(node)
    roles = {"header": {"font": {"size_pt": 10.5, "cjk": "黑体", "latin": "Times New Roman"}}}
    got, vis = exercise(tmp_path, doc, roles, {"header": "Header"})
    current = got.sections[0].header.paragraphs[0]
    assert fonts(current.style) == INITIAL
    assert fonts(got.sections[0].first_page_header.paragraphs[0].runs[0]) == INITIAL
    for run in current.runs:
        assert not (set(fonts(run)) & THEMES.keys())
        assert run.font.size.pt == 10.5 and fonts(run)["hint"] == "eastAsia"
    assert [n.text for n in current._p.iter(qn("w:instrText"))] == [" STYLEREF 1 "]
    assert len(list(current._p.iter(qn("w:fldChar")))) == 3
    assert vis["actual_by_role"]["header"]["font"]["latin"] == "Times New Roman"


@pytest.mark.parametrize("custom_mapping", [True, False])
@pytest.mark.parametrize("replace_metadata", [True, False])
def test_formal_regeneration_retires_only_removed_cover_nodes(tmp_path, custom_mapping, replace_metadata):
    cover, profile, roles = example()
    original = deepcopy(profile)
    d = Document()
    d.add_paragraph("Preserved body")
    mapping = {}
    if custom_mapping:
        mapping = {key: "Neutral " + key for key in roles}
        for name in mapping.values():
            d.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH).base_style = d.styles["Normal"]
    if replace_metadata:
        original["cover_metadata"].update(title_zh="原封面标题", title_en="Previous title",
                                           program_name="Previous subject")
    apply_cover(d, cover, original, mappings={k: {"style_name": v} for k, v in mapping.items()})
    document, visible = exercise(tmp_path, d, roles, mapping, {"cover": cover, "thesis_profile": profile})
    for label in ("独立样本", "Separate control", "学科：学科：示例方向", "提交日期：2026-06", "Preserved body"):
        paragraph(document, label)
    assert not any(p.text.strip() in {"原封面标题", "Previous title", "学科：Previous subject"}
                   for p in document.paragraphs)
    for role in roles:
        evidence = visible["instance_evidence"][role]
        assert len(evidence) == (2 if role.startswith("cover_") else 1)
        assert all(not r.get("reason") for r in evidence)
        assert visible["role_observability"][role]["font.size_pt"]["observed"] is True
    receipt = json.loads((tmp_path / "audits/execution-receipt-audit.json").read_text())
    retired = [item for item in receipt["receipts"] if item.get("superseded")]
    assert receipt["valid"] and retired
    assert all(r["node_id"] is None and r["superseded_by"] == "cover_compiler" for r in retired)


def test_generated_style_name_reuse_outside_cover_is_not_ownership():
    d = Document()
    cover, profile, _ = example()
    apply_cover(d, cover, profile)
    source = d.add_paragraph("独立样本", style="Thesis Cover Title ZH")
    original = source._p.xml
    retired = set()
    apply_cover(d, cover, profile, mappings={"thesis_title_zh": {"style_name": "Title"}},
                retired_targets=retired)
    assert len(retired) == 5 and source._p not in retired
    assert all(node.getparent() is None for node in retired)
    assert source._p.xml == original and d.paragraphs[-1]._p == source._p
    assert [p.style.name for p in d.paragraphs if p.text == "独立样本"] == ["Title", "Thesis Cover Title ZH"]


@pytest.mark.parametrize("damage", [
    "later_break", "missing_break", "body_table", "after_break", "second_marker",
    "foreign_field", "prior_link", "unknown_role", "embedded_section", "outside_marker",
])
def test_uncertain_cover_replacement_is_atomic(damage):
    doc = Document()
    cover, profile, _ = example()
    apply_cover(doc, cover, profile)
    marker, last = doc.paragraphs[0], doc.paragraphs[-1]
    old_break = next(last._p.iter(qn("w:br")))
    if damage in {"later_break", "missing_break", "body_table"}:
        old_break.getparent().remove(old_break)
        if damage == "body_table":
            doc.add_table(rows=1, cols=1).cell(0, 0).text = "Separate table"
        doc.add_paragraph("Protected source title", "Thesis Cover Title ZH")
        if damage != "missing_break":
            doc.add_page_break()
    elif damage == "after_break":
        last.add_run("Protected source continuation")
    elif damage == "second_marker":
        last.insert_paragraph_before(marker.text, marker.style)
    elif damage == "foreign_field":
        last.insert_paragraph_before("Unowned：value", last.style)
    elif damage == "prior_link":
        link = OxmlElement("w:hyperlink")
        link.set(qn("w:anchor"), "private_target")
        link.append(last.add_run("Source reference")._r)
        old_break.getparent().addprevious(link)
    elif damage == "unknown_role":
        last.style = "Normal"
    elif damage == "embedded_section":
        last._p.get_or_add_pPr().append(OxmlElement("w:sectPr"))
    else:
        marker.insert_paragraph_before("Source prefix")
    before = doc._element.xml, doc.styles.element.xml
    retired, targets = set(), []
    with pytest.raises(ValueError):
        apply_cover(doc, cover, profile, retired_targets=retired, generated_targets=targets)
    assert before == (doc._element.xml, doc.styles.element.xml)
    assert not retired and not targets


@pytest.mark.parametrize("existing", [True, False])
def test_damaged_cover_formal_cli_preserves_outputs(tmp_path, existing):
    doc = Document()
    cover, profile, roles = example()
    apply_cover(doc, cover, profile)
    end = next(doc.paragraphs[-1]._p.iter(qn("w:br")))
    end.getparent().remove(end)
    doc.add_paragraph("Retain source title", "Thesis Cover Title ZH")
    doc.add_page_break()
    args, src, spec, out, audit = review_args(
        tmp_path, doc, roles, {}, spec_overrides={"cover": cover, "thesis_profile": profile})
    before = digest(src), digest(spec)
    if existing:
        prior = Document()
        prior.add_paragraph("Unrelated earlier draft")
        prior.save(out)
        old = digest(out)
    result = subprocess.run(args, capture_output=True, text=True, timeout=120)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    assert before == (digest(src), digest(spec))
    assert digest(out) == old if existing else not out.exists()
    report = json.loads((audit / "validation-report.json").read_text())
    assert report == json.loads(result.stdout)
    assert report["failure_type"] == "cover_ownership_unresolved"
    assert report["source_docx_sha256"] == before[0]
    assert report["existing_output_preserved"] is existing
    assert report["output_docx"] is None
    assert not any(report[key] for key in (
        "output_updated", "diagnostic_draft_generated", "valid", "format_ready",
        "review_draft_ready", "submission_ready"))


def test_prior_optional_omissions_and_label_only_rows_are_supported():
    cover, profile, roles = example()
    cover["fields"][2]["display_policy"] = "optional"
    cover["fields"].append({"id": "optional_note", "order": 5, "label": "Reserved",
                            "display_policy": "optional", "label_display_policy": "always"})
    earlier = deepcopy(profile)
    del earlier["cover_metadata"]["program_name"]
    doc = Document()
    body = doc.add_paragraph("Body remains")
    apply_cover(doc, cover, earlier, role_specs=roles)
    paragraph(doc, "Reserved：")
    counts = apply_cover(doc, cover, profile, role_specs=roles)
    assert counts["removed_generated_paragraphs"] == 5
    paragraph(doc, "Reserved：")
    paragraph(doc, "学科：学科：示例方向")
    assert doc.paragraphs[-1]._p == body._p
