"""A serialized style definition and a disposable saved field result can differ."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt

from tests.test_native_toc_folio_gate import field
from tests import test_reconstructed_property_authority as authority
from toc_style_contract import saved_result_declarations


class SavedDeclarationsTests(unittest.TestCase):
    def test_public_cli_reports_direct_cache_drift_independently(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            doc = Document()
            doc.add_paragraph("Ordinary synthetic prose.")
            style = doc.styles.add_style("toc 1", WD_STYLE_TYPE.PARAGRAPH)
            style.base_style = doc.styles["Normal"]
            p = doc.add_paragraph(style=style)
            field(p, ' TOC \\o "1-1" ', "合成条目 31")
            p.paragraph_format.line_spacing = Pt(22)
            value = p.runs[3]
            value.font.size = Pt(11)
            value.font.name = "StaleFace"
            fonts = value._r.get_or_add_rPr().get_or_add_rFonts()
            fonts.set(qn("w:eastAsiaTheme"), "minorEastAsia")
            old = p.runs[1]
            old.font.size = Pt(9)
            template = Document()
            anchor = template.add_paragraph("目录")
            template.add_comment(anchor.runs, author="Synthetic", text=(
                "一级目录项：中文字体为宋体，西文字体为Times New Roman，四号，1.5倍行距。"))
            path = root / "neutral.docx"
            template.save(path)
            pin = sha256(path.read_bytes()).hexdigest()
            result, report, folder = authority.PropertyAuthorityTests().execute(
                root, doc, {"body_text": {"font": {"size_pt": 12}}}, {"body_text": "Normal"}, path)
            assert sha256(path.read_bytes()).hexdigest() == pin
            audit = json.loads((folder / "toc-style-application.json").read_text())["serialized_audit"]
            assert audit["valid"] and not audit["native_rebuild_verified"]
            assert not report["submission_ready"]
            observed = audit["saved_result_declarations"]
            assert observed["status"] == "review"
            row, = observed["levels"]
            assert row["direct_size_conflicts"] == row["text_runs"] == 1
            assert row["direct_face_slot_conflicts"] == row["direct_spacing_conflicts"] == 1
            assert row["unresolved_declarations"] == 1
            assert "合成条目" not in json.dumps(observed, ensure_ascii=False)
            current, = [p for p in result.paragraphs if p.text == "合成条目 31"]
            assert current.style.font.size.pt == 14
            assert current.runs[3].font.size.pt == 11 and current.runs[1].font.size.pt == 9
            assert not observed["writes_cache"] and not observed["native_rebuild_verified"]

    def test_unknown_binding_and_unscoped_cache_remain_open(self):
        d = Document()
        p = d.add_paragraph()
        field(p, ' TOC \\o "1-1" ', "Non-authoritative entry")
        report = {"status": "style_definitions_applied", "changes": [
            {"style_id": "TOC1", "level": 1, "properties": {"font": {"size_pt": 13}}}]}
        first = saved_result_declarations(d, report)
        assert first["unmapped_paragraphs"] == 1 and first["status"] == "review"
        p.add_run("Outside the field")
        assert saved_result_declarations(d, report)["status"] == "scope_unresolved"
        report["status"] = "unhandled_preserved"
        assert saved_result_declarations(d, report)["status"] == "not_evaluated"
