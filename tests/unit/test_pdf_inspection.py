from pathlib import Path

import pytest
from reportlab.pdfgen import canvas as pdf_canvas

from auritab.reference.pdf import inspect_pdf, write_extraction_previews, write_inspection


def _vector_pdf(path: Path, *, line_count: int = 6) -> None:
    canvas = pdf_canvas.Canvas(str(path), pagesize=(240, 180))
    for y in range(120, 120 - line_count * 12, -12):
        canvas.line(40, y, 200, y)
    canvas.drawString(78, 120, "5")
    canvas.drawString(118, 108, "12")
    canvas.save()


def test_inspection_detects_six_line_tab_text_and_vector_geometry(tmp_path):
    pdf_path = tmp_path / "synthetic-tab.pdf"
    _vector_pdf(pdf_path)

    report = inspect_pdf(pdf_path)
    page = report["pages"][0]

    assert page["classification"] == "text/vector"
    assert page["horizontal_lines"] == 6
    assert page["vector_object_count"] > 0
    assert page["six_line_candidates"][0]["line_count"] == 6
    assert [int(item["text"].strip()) for item in page["numeric_text_objects"]] == [5, 12]

    write_inspection(report, tmp_path / "inspection")
    assert (tmp_path / "inspection" / "pdf_report.json").is_file()
    assert (tmp_path / "inspection" / "pdf_text_objects.csv").is_file()
    assert (tmp_path / "inspection" / "pdf_lines.csv").is_file()


def test_inspection_distinguishes_five_line_standard_notation(tmp_path):
    pdf_path = tmp_path / "synthetic-staff.pdf"
    _vector_pdf(pdf_path, line_count=5)

    page = inspect_pdf(pdf_path)["pages"][0]

    assert page["six_line_candidates"] == []
    assert page["tab_systems"][0]["kind"] == "five-line-standard-notation"


def test_inspection_can_limit_work_to_one_page(tmp_path):
    pdf_path = tmp_path / "two-pages.pdf"
    canvas = pdf_canvas.Canvas(str(pdf_path), pagesize=(240, 180))
    canvas.drawString(30, 150, "First")
    canvas.showPage()
    canvas.drawString(30, 150, "Second")
    canvas.save()

    report = inspect_pdf(pdf_path, page_number=2)

    assert report["page_count"] == 2
    assert report["inspected_page_count"] == 1
    assert report["pages"][0]["page"] == 2
    assert "Second" in "".join(item["text"] for item in report["pages"][0]["text_objects"])


def test_inspection_rejects_invalid_page_selection(tmp_path):
    pdf_path = tmp_path / "one-page.pdf"
    _vector_pdf(pdf_path)

    with pytest.raises(ValueError, match="Page must be"):
        inspect_pdf(pdf_path, page_number=2)


def test_layout_previews_are_generated_for_inspection_and_extraction(tmp_path):
    pdf_path = tmp_path / "synthetic-tab.pdf"
    _vector_pdf(pdf_path)
    report = inspect_pdf(pdf_path)
    out = tmp_path / "output"
    write_inspection(report, out)
    write_extraction_previews(report, out)

    image = pytest.importorskip("PIL.Image")
    assert image.open(out / "pdf_layout_preview.png").size[0] > 0
    assert image.open(out / "annotated_pdf_preview.png").size[0] > 0
