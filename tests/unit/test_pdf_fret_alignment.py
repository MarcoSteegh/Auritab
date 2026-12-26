"""Zelfstandige synthetische regressietests voor verticale fretuitlijning.

Deze tests gebruiken eigen geometrie en zelfgekozen notenreeksen; ze bevatten
geen pilotdata of verwachte pilotmelodie.
"""

import csv
import json

import pytest
from reportlab.pdfgen import canvas as pdf_canvas

from auritab.reference.pdf import extract_six_line_tab_draft, inspect_pdf, write_pdf_summary

pytest.importorskip("PIL.Image")

PAGE = (420, 520)
TOP = 160
SPACING = 12
LINES = [TOP - index * SPACING for index in range(6)]


def _system(top=TOP, spacing=SPACING, x1=30.0, x2=270.0):
    return {
        "line_count": 6,
        "x1": x1,
        "x2": x2,
        "y_positions": [top - index * spacing for index in range(6)],
        "string_spacing_pt": spacing,
    }


def _draw_system(canvas, *, top=TOP, spacing=SPACING, x1=30, x2=270):
    for index in range(6):
        y = top - index * spacing
        canvas.line(x1, y, x2, y)


def _draw_note(canvas, x, string, text, *, font="Helvetica", size=10, factor=0.34, top=TOP, spacing=SPACING):
    canvas.setFont(font, size)
    canvas.drawString(x, top - string * spacing - size * factor, text)


def _run(tmp_path, name, draw, **kwargs):
    path = tmp_path / name
    canvas = pdf_canvas.Canvas(str(path), pagesize=PAGE)
    draw(canvas)
    canvas.save()
    report = inspect_pdf(path)
    draft, extraction = extract_six_line_tab_draft(report, **kwargs)
    return report, draft, extraction


def _pairs(draft):
    return [
        (note["string"], note["fret"])
        for part in draft["parts"]
        for event in part["events"]
        for note in event["notes"]
    ]


def _events(draft):
    return [event for part in draft["parts"] for event in part["events"]]


def _hand_report(items, systems):
    return {
        "source_pdf": "synthetic-tab.pdf",
        "pages": [
            {
                "page": 1,
                "tab_systems": [],
                "six_line_candidates": systems,
                "numeric_text_objects": items,
                "text_objects": items,
            }
        ],
    }


def _item(text, x, y, *, font="unknown", size=10, effective=None, object_id=None):
    return {
        "text": text,
        "x": x,
        "y": y,
        "width": len(text) * size * 0.5,
        "font": font,
        "font_size": size,
        "effective_font_size": effective if effective is not None else size,
        "object_id": object_id or f"obj-{x}",
    }


def test_baseline_below_line_within_thirty_to_thirty_seven_percent_of_font(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 1, 2, 3, 4, 5)):
            _draw_note(canvas, 60 + index * 30, string, str(index + 2), factor=0.34)

    _, draft, extraction = _run(tmp_path, "baseline.pdf", draw)

    assert _pairs(draft) == [(0, 2), (1, 3), (2, 4), (3, 5), (4, 6), (5, 7)]
    assert extraction["system_diagnostics"][0]["alignment_method"] == "calibrated_median"
    assert extraction["system_diagnostics"][0]["alignment_confidence"] == "high"


def test_text_position_already_on_the_string_line(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((5, 3, 1)):
            _draw_note(canvas, 70 + index * 40, string, str(7 + index), factor=0.0)

    _, draft, _ = _run(tmp_path, "on-line.pdf", draw)

    assert _pairs(draft) == [(5, 7), (3, 8), (1, 9)]


def test_different_font_sizes_and_scaling(tmp_path):
    def draw(canvas):
        _draw_system(canvas, top=TOP, spacing=SPACING)
        for index, string in enumerate((0, 2, 4)):
            _draw_note(canvas, 60 + index * 35, string, str(3 + index), font="Helvetica", size=8, factor=0.34)
        canvas.saveState()
        canvas.scale(1.5, 1.5)
        _draw_system(canvas, top=240, spacing=18, x1=20, x2=180)
        for index, string in enumerate((1, 3, 5)):
            _draw_note(
                canvas,
                40 + index * 40,
                string,
                str(11 + index),
                font="Helvetica-Bold",
                size=14,
                factor=0.34,
                top=240,
                spacing=18,
            )
        canvas.restoreState()

    report, draft, extraction = _run(tmp_path, "scaled-fonts.pdf", draw)

    assert len(report["pages"][0]["six_line_candidates"]) == 2
    assert _pairs(draft) == [(1, 11), (3, 12), (5, 13), (0, 3), (2, 4), (4, 5)]
    assert len(extraction["system_diagnostics"]) == 2


def test_only_four_of_six_strings_have_notes(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 1, 3, 5)):
            _draw_note(canvas, 60 + index * 40, string, str(4 + index))

    _, draft, extraction = _run(tmp_path, "four-strings.pdf", draw)

    assert _pairs(draft) == [(0, 4), (1, 5), (3, 6), (5, 7)]
    assert extraction["system_diagnostics"][0]["notes_per_string"] == {"0": 1, "1": 1, "3": 1, "5": 1}


def test_only_one_string_has_notes(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index in range(4):
            _draw_note(canvas, 60 + index * 35, 2, str(index + 1))

    _, draft, _ = _run(tmp_path, "one-string.pdf", draw)

    assert _pairs(draft) == [(2, 1), (2, 2), (2, 3), (2, 4)]


def test_strongly_varying_note_counts_per_string(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        x = 55
        for _ in range(6):
            _draw_note(canvas, x, 1, "3")
            x += 22
        for _ in range(2):
            _draw_note(canvas, x, 4, "5")
            x += 22
        _draw_note(canvas, x, 0, "7")

    _, draft, _ = _run(tmp_path, "uneven.pdf", draw)

    assert [string for string, _ in _pairs(draft)] == [1] * 6 + [4] * 2 + [0]
    assert len(_events(draft)) == 9


def test_system_with_only_double_digit_frets(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, (string, fret) in enumerate(((0, 10), (2, 12), (4, 15), (5, 22))):
            _draw_note(canvas, 60 + index * 45, string, str(fret))

    _, draft, extraction = _run(tmp_path, "double-digits.pdf", draw, max_fret=24)

    assert _pairs(draft) == [(0, 10), (2, 12), (4, 15), (5, 22)]
    assert extraction["system_diagnostics"][0]["accepted_fret_tokens"] == 4


def test_open_strings_are_preserved(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 2, 5)):
            _draw_note(canvas, 70 + index * 40, string, "0")

    _, draft, _ = _run(tmp_path, "open-strings.pdf", draw)

    assert _pairs(draft) == [(0, 0), (2, 0), (5, 0)]


def test_fully_unused_tab_system_is_reported(tmp_path):
    def draw(canvas):
        _draw_system(canvas, top=TOP)
        _draw_system(canvas, top=TOP - 140)
        for index, string in enumerate((0, 2, 4)):
            _draw_note(canvas, 70 + index * 40, string, str(index + 4))

    _, draft, extraction = _run(tmp_path, "empty-system.pdf", draw)

    assert _pairs(draft) == [(0, 4), (2, 5), (4, 6)]
    stats = extraction["system_diagnostics"]
    assert stats[0]["plausible_fret_candidates"] == 3
    assert stats[1]["plausible_fret_candidates"] == 0
    assert any("treated as empty" in warning for warning in extraction["warnings"])


def test_measure_numbers_and_fingerings_above_the_staff_are_rejected(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for y, text in ((TOP + 24, "2"), (TOP + 18, "3")):
            canvas.setFont("Helvetica", 10)
            canvas.drawString(90, y, text)
        for index in range(5):
            canvas.line(30, 250 - index * 8, 270, 250 - index * 8)
        canvas.drawString(120, 268, "4")
        _draw_note(canvas, 70, 1, "9")

    _, draft, extraction = _run(tmp_path, "annotations.pdf", draw)

    assert _pairs(draft) == [(1, 9)]
    assert [item["reason"] for item in extraction["rejected_candidates"]].count("too_far_from_string") == 3


def test_small_numbers_just_outside_the_tab_system_are_not_accepted(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(70, TOP + SPACING * 0.8, "1")
        canvas.drawString(120, LINES[-1] - SPACING * 0.8, "2")
        _draw_note(canvas, 180, 2, "5")

    _, draft, extraction = _run(tmp_path, "near-boundary.pdf", draw)

    assert _pairs(draft) == [(2, 5)]
    assert len(extraction["rejected_candidates"]) == 2


def test_font_names_and_subset_prefixes_are_not_required(tmp_path):
    items = [
        _item("5", 60, LINES[0] - 3.4, font="/ABCDEF+Arial-BoldMT", object_id="a"),
        _item("7", 110, LINES[2] - 3.4, font="MusicFretDigits", object_id="b"),
        _item("9", 160, LINES[4] - 3.4, font="/123456+OpusChords", object_id="c"),
    ]
    draft, extraction = extract_six_line_tab_draft(_hand_report(items, [_system()]))

    assert _pairs(draft) == [(0, 5), (2, 7), (4, 9)]
    assert {item["object_id"] for item in extraction["candidate_annotations"]} == {"a", "b", "c"}


def test_repeated_identical_notes_on_one_string_are_separate_events(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for x in (60, 100, 140, 180):
            _draw_note(canvas, x, 3, "12")

    _, draft, _ = _run(tmp_path, "repeated.pdf", draw)

    assert _pairs(draft) == [(3, 12)] * 4
    assert len(_events(draft)) == 4


def test_true_vertical_chord_is_one_event(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for string, fret in ((0, 5), (2, 7), (4, 9)):
            _draw_note(canvas, 120, string, str(fret))

    _, draft, _ = _run(tmp_path, "chord.pdf", draw)

    assert len(_events(draft)) == 1
    assert _pairs(draft) == [(0, 5), (2, 7), (4, 9)]


def test_two_horizontal_notes_are_two_events(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        _draw_note(canvas, 70, 0, "3")
        _draw_note(canvas, 190, 0, "8")

    _, draft, _ = _run(tmp_path, "sequential.pdf", draw)

    assert len(_events(draft)) == 2
    assert _pairs(draft) == [(0, 3), (0, 8)]


def test_digit_between_two_corrected_string_positions_is_ambiguous(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 2, 4)):
            _draw_note(canvas, 60 + index * 35, string, "5", size=12, factor=1 / 3)
        # Rauwe y ligt 4 pt onder snaar 1 en gecorrigeerd 4 pt boven snaar 0.
        canvas.setFont("Helvetica", 12)
        canvas.drawString(165, LINES[1] + 4, "8")

    _, draft, extraction = _run(tmp_path, "between-lines.pdf", draw)

    assert (1, 8) not in _pairs(draft)
    statuses = [item["status"] for item in extraction["candidate_annotations"]]
    assert statuses.count("ambiguous") == 1
    assert any("two plausible string assignments" in warning for warning in extraction["warnings"])


def test_insufficient_evidence_uses_conservative_fallback(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        _draw_note(canvas, 100, 2, "6", factor=0.34)

    _, draft, extraction = _run(tmp_path, "single-note.pdf", draw)

    assert _pairs(draft) == [(2, 6)]
    stats = extraction["system_diagnostics"][0]
    assert stats["alignment_method"] == "font_metric_fallback"
    assert stats["alignment_confidence"] == "low"


def test_outliers_do_not_disturb_the_median_calibration(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 1, 2, 3, 4, 5)):
            _draw_note(canvas, 55 + index * 25, string, str(index + 2))
        # Eén annotatie op de lijn is een outlier in dezelfde fontgroep.
        _draw_note(canvas, 230, 0, "9", factor=0.0)

    _, draft, extraction = _run(tmp_path, "outliers.pdf", draw)

    assert len(_pairs(draft)) == 7
    offsets = extraction["system_diagnostics"][0]["baseline_offsets_pt"]
    assert any(abs(offset - 3.4) < 0.2 for offset in offsets)


def test_multiple_systems_with_different_geometric_scale(tmp_path):
    def draw(canvas):
        _draw_system(canvas, top=TOP, spacing=SPACING)
        for index, string in enumerate((0, 2, 4)):
            _draw_note(canvas, 60 + index * 40, string, str(index + 3), size=8, factor=0.34)
        _draw_system(canvas, top=300, spacing=20)
        for index, string in enumerate((1, 3, 5)):
            _draw_note(
                canvas, 60 + index * 40, string, str(index + 11), size=15, factor=0.34, top=300, spacing=20
            )

    report, draft, extraction = _run(tmp_path, "two-scales.pdf", draw)

    assert len(report["pages"][0]["six_line_candidates"]) == 2
    assert _pairs(draft) == [(1, 11), (3, 12), (5, 13), (0, 3), (2, 4), (4, 5)]
    assert len({tuple(stats["baseline_offsets_pt"]) for stats in extraction["system_diagnostics"]}) == 2


def test_short_masks_next_to_long_string_lines_are_ignored(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for y in LINES:
            canvas.line(20, y, 28, y)
            canvas.line(272, y, 280, y)
        for index, string in enumerate((0, 3, 5)):
            _draw_note(canvas, 70 + index * 45, string, str(index + 6))

    report, draft, _ = _run(tmp_path, "short-masks.pdf", draw)

    assert len(report["pages"][0]["six_line_candidates"]) == 1
    assert _pairs(draft) == [(0, 6), (3, 7), (5, 8)]


def test_full_one_string_shift_is_not_accepted_as_reliable_calibration(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index in range(6):
            # Alle baselines liggen exact één snaarafstand onder de laagste snaar.
            canvas.setFont("Helvetica", 10)
            canvas.drawString(60 + index * 35, LINES[-1] - SPACING, str(index + 2))

    _, draft, extraction = _run(tmp_path, "full-shift.pdf", draw)

    assert draft["parts"] == []
    stats = extraction["system_diagnostics"][0]
    assert stats["accepted_fret_tokens"] == 0
    assert stats["alignment_method"] == "none"
    assert stats["baseline_offsets_pt"] == []


def test_debug_csv_and_summary_expose_provenance_and_alignment(tmp_path):
    def draw(canvas):
        _draw_system(canvas)
        for index, string in enumerate((0, 2, 4)):
            _draw_note(canvas, 60 + index * 45, string, str(index + 4))

    report, draft, extraction = _run(tmp_path, "diagnostics.pdf", draw)
    out = tmp_path / "diagnostics"
    path = write_pdf_summary(report, out, extraction=extraction)
    summary = json.loads(path.read_text(encoding="utf-8"))
    with (out / "fret_assignment_debug.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))

    page = summary["pages"][0]
    assert "systems" in page
    assert len(page["systems"]) == 1
    assert page["systems"][0]["alignment_confidence"] in {"low", "medium", "high"}
    assert len(rows) == 3
    assert rows[0]["object_id"].startswith("t1-")
    assert rows[0]["original_text"].strip() == "4"
    assert float(rows[0]["corrected_y"]) == pytest.approx(LINES[0], abs=0.5)
    assert rows[0]["decision"] == "accepted"
    assert rows[0]["event_index"] == "0"
    assert len(_events(draft)) == 3
