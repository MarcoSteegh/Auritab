"""Synthetische regressietests voor PDF-geometrie en TAB-extractie."""

import json

import pytest
from reportlab.pdfgen import canvas as pdf_canvas

from auritab.reference.pdf import extract_six_line_tab_draft, inspect_pdf, write_pdf_summary

pytest.importorskip("PIL.Image")

PAGE = (240, 300)


def make_pdf(tmp_path, name, draw):
    path = tmp_path / name
    canvas = pdf_canvas.Canvas(str(path), pagesize=PAGE)
    draw(canvas)
    canvas.save()
    return path


def six_lines(canvas, top=120, spacing=12, x1=40, x2=200):
    for index in range(6):
        y = top - index * spacing
        canvas.line(x1, y, x2, y)


def run(tmp_path, name, draw, **kwargs):
    report = inspect_pdf(make_pdf(tmp_path, name, draw))
    draft, extraction = extract_six_line_tab_draft(report, **kwargs)
    return report, draft, extraction


def notes(draft):
    return [note for part in draft["parts"] for event in part["events"] for note in event["notes"]]


def test_fret_12_as_a_single_text_object(tmp_path):
    _, draft, _ = run(
        tmp_path,
        "single-12.pdf",
        lambda canvas: (six_lines(canvas), canvas.drawString(78, 120, "12")),
    )

    assert [note["fret"] for note in notes(draft)] == [12]


def test_fret_12_as_separate_glyphs_is_ambiguous(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(78, 120, "1")
        canvas.drawString(82, 120, "2")

    _, draft, extraction = run(tmp_path, "split-12.pdf", draw)

    assert draft["parts"] == []
    assert [item["status"] for item in extraction["candidate_annotations"]] == [
        "ambiguous",
        "ambiguous",
    ]
    assert any("ambiguous string candidates" in warning for warning in extraction["warnings"])


def test_two_consecutive_frets_one_and_two_are_sequential(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(70, 120, "1")
        canvas.drawString(100, 120, "2")

    _, draft, _ = run(tmp_path, "consecutive.pdf", draw)

    assert [note["fret"] for note in notes(draft)] == [1, 2]


def test_multiple_fret_numbers_in_one_text_object_are_rejected(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(78, 120, "5 7")

    _, draft, extraction = run(tmp_path, "multi-number.pdf", draw)

    assert draft["parts"] == []
    assert {item["reason"] for item in extraction["rejected_candidates"]} == {"not_a_single_fret_number"}


def test_partially_broken_string_lines_are_not_forced_into_a_system(tmp_path):
    def draw(canvas):
        for index in range(6):
            y = 120 - index * 12
            for start in range(40, 200, 35):
                canvas.line(start, y, start + 25, y)

    report, draft, extraction = run(tmp_path, "broken.pdf", draw)

    assert report["pages"][0]["six_line_candidates"] == []
    assert draft["parts"] == []
    assert extraction["supported"] is False
    assert any("No supported six-line TAB layout" in warning for warning in extraction["warnings"])


def test_horizontal_lines_as_thin_rectangles(tmp_path):
    def draw(canvas):
        for index in range(6):
            canvas.rect(40, 120 - index * 12, 160, 1)

    report, draft, _ = run(tmp_path, "rectangles.pdf", draw)

    assert report["pages"][0]["horizontal_lines"] == 6
    assert len(report["pages"][0]["six_line_candidates"]) == 1
    assert draft["parts"] == []


def test_scaled_canvas_coordinates_are_transformed(tmp_path):
    def draw(canvas):
        canvas.saveState()
        canvas.scale(2, 2)
        for index in range(6):
            canvas.line(20, 60 - index * 6, 100, 60 - index * 6)
        canvas.restoreState()

    report = inspect_pdf(make_pdf(tmp_path, "scaled.pdf", draw))
    system = report["pages"][0]["six_line_candidates"][0]

    assert system["string_spacing_pt"] == pytest.approx(12.0)
    assert system["y_positions"][0] == pytest.approx(120.0)


def test_font_sizes_are_reported(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.setFont("Helvetica", 20)
        canvas.drawString(78, 120, "5")

    report = inspect_pdf(make_pdf(tmp_path, "font-size.pdf", draw))

    assert report["pages"][0]["text_objects"][0]["font_size"] == pytest.approx(20.0)


def test_transformed_text_coordinates_match_the_matrix(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.saveState()
        canvas.translate(30, 40)
        canvas.drawString(10, 20, "5")
        canvas.restoreState()

    report = inspect_pdf(make_pdf(tmp_path, "transformed.pdf", draw))
    item = report["pages"][0]["text_objects"][0]

    assert item["x"] == pytest.approx(40.0)
    assert item["y"] == pytest.approx(60.0)
    assert 0 <= item["x"] <= PAGE[0]
    assert 0 <= item["y"] <= PAGE[1]


def test_number_overlapping_a_string_line_is_assigned(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(78, 120, "5")

    _, draft, _ = run(tmp_path, "overlap.pdf", draw)

    assert [(note["string"], note["fret"]) for note in notes(draft)] == [(0, 5)]


def test_measure_number_above_the_system_is_rejected_with_reason(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(78, 140, "2")
        canvas.drawString(78, 120, "5")

    _, draft, extraction = run(tmp_path, "measure-number.pdf", draw)
    rejected = extraction["rejected_candidates"]

    assert [note["fret"] for note in notes(draft)] == [5]
    assert [(item["text"], item["reason"]) for item in rejected] == [("2", "too_far_from_string")]


def test_vertical_double_bar_lines_are_not_strings(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.line(205, 60, 205, 120)
        canvas.line(210, 60, 210, 120)
        canvas.drawString(78, 120, "5")

    report, draft, _ = run(tmp_path, "bars.pdf", draw)

    assert report["pages"][0]["vertical_lines"] == 2
    assert [note["fret"] for note in notes(draft)] == [5]


def test_multiple_tab_systems_on_one_page(tmp_path):
    def draw(canvas):
        for top in (240, 120):
            six_lines(canvas, top=top)
        canvas.drawString(78, 240, "5")
        canvas.drawString(78, 120, "7")

    report, draft, _ = run(tmp_path, "two-systems.pdf", draw)

    assert len(report["pages"][0]["six_line_candidates"]) == 2
    assert [note["fret"] for note in notes(draft)] == [5, 7]


def test_pdf_summary_contains_required_fields_and_rejection_reasons(tmp_path):
    def draw(canvas):
        six_lines(canvas)
        canvas.drawString(78, 120, "5")
        canvas.drawString(118, 108, "12")
        canvas.drawString(158, 96, "22")
        canvas.drawString(78, 140, "2")

    report = inspect_pdf(make_pdf(tmp_path, "summary.pdf", draw))
    draft, extraction = extract_six_line_tab_draft(report, max_fret=22)
    path = write_pdf_summary(report, tmp_path / "summary", extraction=extraction, max_fret=22)
    summary = json.loads(path.read_text(encoding="utf-8"))
    page = summary["pages"][0]

    required = {
        "page_number",
        "page_classification",
        "page_dimensions",
        "font_names",
        "text_objects_count",
        "numeric_tokens_count",
        "horizontal_lines_count",
        "vertical_lines_count",
        "detected_tab_systems",
        "detected_standard_staffs",
        "candidate_fret_tokens",
        "accepted_fret_tokens",
        "ambiguous_fret_tokens",
        "rejected_fret_tokens",
        "extracted_events",
        "extracted_notes",
        "notes_per_string",
        "fret_distribution",
        "double_digit_fret_count",
        "warnings_count",
        "geometry_status",
    }
    assert required <= set(page)
    assert draft["parts"]
    assert page["accepted_fret_tokens"] == 3
    assert page["rejected_fret_tokens"] == 1
    assert page["rejection_reasons"] == {"too_far_from_string": 1}
    assert (
        page["candidate_fret_tokens"]
        == page["accepted_fret_tokens"] + page["ambiguous_fret_tokens"] + page["rejected_fret_tokens"]
    )
    assert page["double_digit_fret_count"] == 2
    assert page["extracted_events"] == 3
    assert page["extracted_notes"] == 3
    assert page["notes_per_string"] == {"0": 1, "1": 1, "2": 1}
    assert page["fret_distribution"] == {"5": 1, "12": 1, "22": 1}
