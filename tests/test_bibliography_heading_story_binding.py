from pathlib import Path
import sys

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analyze_template_styles import analyze


def test_running_header_is_not_evidence_for_body_bibliography_heading(tmp_path):
    document = Document()
    for index in range(9):
        document.add_paragraph(f"第{index + 1}章  示例", style="Heading 1")
    document.sections[0].header.paragraphs[0].text = "参考文献"
    document.add_paragraph("参考文献", style="Heading 1")
    document.add_paragraph("[1] Example entry")
    source = tmp_path / "template.docx"
    document.save(source)
    result = analyze(source)
    assert result['mappings']['bibliography_heading']['style_name'] == 'Heading 1'
    assert result['mappings']['bibliography_heading']['sample_texts'] == ['参考文献']
    assert not any(q["role"] == "bibliography_heading" for q in result["questions"])
