"""Tests voor de ASCII-tabpreview (eventvolgorde, geen ritme)."""

import json

import pytest

from auritab.cli import main
from auritab.reference.models import ReferenceEvent, ReferenceNote, ReferencePart, ReferenceScore
from auritab.reference.preview import render_ascii


def note(pitch, string=None, fret=None):
    return ReferenceNote(midi_pitch=pitch, string=string, fret=fret)


def event(notes, measure=None, index=0):
    return ReferenceEvent(f"e{index}", index, measure, notes)


def part(events, part_id="lead", role="lead"):
    return ReferencePart(part_id, role, events)


def score(*parts, status="unverified", tuning=None):
    return ReferenceScore(
        id="test",
        title="preview",
        source_audio=None,
        source_pdf=None,
        tuning=tuning or ["E2", "A2", "D3", "G3", "B3", "E4"],
        capo=0,
        tempo=None,
        time_signature=None,
        source_type="imported",
        annotation_type="imported",
        fingering_type="unknown",
        parts=list(parts),
        validation_status=status,
    )


def tab_lines(text):
    return [line for line in text.splitlines() if not line.startswith("#") and line]


def test_monophonic_open_string_and_double_digit_frets():
    text = render_ascii(
        score(part([event([note(64, 0, 0)]), event([note(71, 1, 12)]), event([note(99, 0, 35)])]))
    )
    lines = tab_lines(text)

    assert lines[0].startswith("E|")
    assert "0" in lines[0]
    assert "12" in lines[1]
    assert "35" in lines[0]


def test_chord_is_rendered_in_one_column():
    text = render_ascii(score(part([event([note(64, 0, 0), note(59, 1, 0), note(55, 2, 0)])])))
    lines = tab_lines(text)

    assert lines[0] == "E|-0-|"
    assert lines[1] == "B|-0-|"
    assert lines[2] == "G|-0-|"
    for line in lines[3:]:
        assert line.endswith("|---|")


def test_measure_boundaries_only_when_known():
    known = render_ascii(
        score(part([event([note(64, 0, 0)], measure=0), event([note(64, 0, 1)], measure=1, index=1)]))
    )
    unknown = render_ascii(score(part([event([note(64, 0, 0)]), event([note(64, 0, 1)], index=1)])))

    assert tab_lines(known)[0] == "E|-0-|-1-|"
    assert tab_lines(unknown)[0] == "E|-0--1-|"


def test_dynamic_cell_width_for_double_digits():
    single = tab_lines(render_ascii(score(part([event([note(64, 0, 5)])]))))[0]
    double = tab_lines(render_ascii(score(part([event([note(76, 0, 12)])]))))[0]

    assert single == "E|-5-|"
    assert double == "E|-12-|"


def test_multiple_systems_with_events_per_line():
    events = [event([note(64, 0, index)], index=index) for index in range(3)]
    text = render_ascii(score(part(events)), events_per_line=1)
    lines = text.splitlines()

    assert len([line for line in lines if line.startswith("B|")]) == 3
    assert "" in lines  # lege regel tussen systemen


def test_unknown_string_and_unknown_fret_are_marked():
    text = render_ascii(score(part([event([note(60, None, 5), note(64, 0, None)])])))
    lines = tab_lines(text)

    assert lines[0] == "E|-?-|"
    assert any(line.startswith("# ?: midi 60 fret 5 (unknown string)") for line in text.splitlines())


def test_unverified_reference_is_marked_but_verified_is_not():
    events = [event([note(64, 0, 0)])]

    unverified = render_ascii(score(part(events)))
    verified = render_ascii(score(part(events), status="verified"))

    assert "(unverified)" in unverified
    assert "(unverified)" not in verified


def test_multiple_parts_are_rendered_separately():
    text = render_ascii(
        score(
            part([event([note(64, 0, 0)])], part_id="lead"),
            part([event([note(43, 5, 0)])], part_id="rhythm", role="rhythm"),
        )
    )

    assert "# lead [lead]" in text
    assert "# rhythm [rhythm]" in text


def test_part_selection_by_id_and_role():
    data = score(
        part([event([note(64, 0, 0)])], part_id="lead"),
        part([event([note(43, 5, 0)])], part_id="rhythm", role="rhythm"),
    )

    assert "# lead" in render_ascii(data, part="lead")
    assert "# rhythm" in render_ascii(data, part="rhythm")
    assert "# lead" not in render_ascii(data, part="rhythm")


def test_unknown_part_raises():
    with pytest.raises(ValueError, match="does not contain part"):
        render_ascii(score(part([event([note(64, 0, 0)])])), part="bass")


def test_invalid_events_per_line_raises():
    with pytest.raises(ValueError, match="at least 1"):
        render_ascii(score(part([event([note(64, 0, 0)])])), events_per_line=0)


def test_preview_header_states_that_it_is_not_rhythmic_tab():
    text = render_ascii(score(part([event([note(64, 0, 0)])])))

    assert "event-order preview, no rhythmic information" in text


def test_preview_cli_writes_output(tmp_path):
    reference = score(part([event([note(64, 0, 0)])]))
    reference_path = tmp_path / "reference.json"
    reference_path.write_text(json.dumps(reference.to_dict()), encoding="utf-8")
    output = tmp_path / "nested" / "preview.txt"

    assert (
        main(
            [
                "reference",
                "preview",
                "--reference",
                str(reference_path),
                "--part",
                "lead",
                "--format",
                "ascii",
                "--output",
                str(output),
                "--events-per-line",
                "4",
            ]
        )
        == 0
    )
    assert output.read_text(encoding="utf-8").startswith("# lead [lead] (unverified)")
