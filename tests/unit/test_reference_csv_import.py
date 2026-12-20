"""Tests voor de referentie-CSV-fixture en de importer."""

import json
from pathlib import Path

import pytest

from auritab.reference.csv_import import import_tab_csv, save_reference
from auritab.reference.models import ReferencePart, ReferenceScore

TEMPLATE = Path(__file__).resolve().parents[1] / "reference" / "auritab_ref_template.csv"


def test_template_produces_five_events_in_one_part():
    score = import_tab_csv(TEMPLATE)

    assert len(score.parts) == 1
    part = score.parts[0]
    assert (part.id, part.role) == ("lead", "lead")
    assert [event.sequence_index for event in part.events] == [0, 1, 2, 3, 4]
    assert [event.measure_index for event in part.events] == [0, 0, 1, 1, 2]
    assert [note.midi_pitch for event in part.events for note in event.notes] == [62, 69, 74, 74, 50]


def test_timing_from_csv_is_stored_on_events():
    score = import_tab_csv(TEMPLATE)

    events = score.parts[0].events
    assert [event.onset_s for event in events] == [0.0, 0.75, 1.5, 2.25, 3.25]
    assert [event.offset_s for event in events] == [0.75, 1.25, 2.25, 2.75, 3.5]
    assert [event.annotation_confidence for event in events] == pytest.approx([0.67, 0.63, 0.72, 0.63, 0.38])


def test_comment_lines_are_skipped(tmp_path):
    csv_file = tmp_path / "minimal.csv"
    csv_file.write_text("# commentaar\n# nog een regel\nstring,fret\n0,12\n", encoding="utf-8")

    score = import_tab_csv(csv_file)

    event = score.parts[0].events[0]
    assert score.parts[0].id == "unknown"
    assert event.sequence_index == 0
    assert event.measure_index is None
    assert event.onset_s is None
    assert event.notes[0].midi_pitch == 76


def test_midi_is_derived_with_capo(tmp_path):
    csv_file = tmp_path / "capo.csv"
    csv_file.write_text("string,fret\n0,0\n", encoding="utf-8")

    without_capo = import_tab_csv(csv_file)
    with_capo = import_tab_csv(csv_file, capo=2)

    assert without_capo.parts[0].events[0].notes[0].midi_pitch == 64
    assert with_capo.parts[0].events[0].notes[0].midi_pitch == 66
    assert with_capo.capo == 2


def test_midi_is_derived_with_alternate_tuning(tmp_path):
    csv_file = tmp_path / "dadgad.csv"
    csv_file.write_text("string,fret\n0,0\n5,0\n", encoding="utf-8")

    score = import_tab_csv(csv_file, tuning="dadgad")

    high_first = [note.midi_pitch for event in score.parts[0].events for note in event.notes]
    assert high_first == [62, 38]
    assert score.tuning == ["D2", "A2", "D3", "G3", "A3", "D4"]


def test_annotation_type_uses_the_documented_vocabulary(tmp_path):
    csv_file = tmp_path / "minimal.csv"
    csv_file.write_text("string,fret\n0,0\n", encoding="utf-8")

    score = import_tab_csv(csv_file)

    assert score.annotation_type == "imported"
    assert score.validation_status == "unverified"


def test_invalid_part_role_is_rejected_by_the_model():
    with pytest.raises(ValueError, match="Invalid part role"):
        ReferencePart("lead", "melody", [])


def test_invalid_annotation_type_and_status_are_rejected(tmp_path):
    score = import_tab_csv(_write_minimal_csv(tmp_path))
    data = score.to_dict()

    data["annotation_type"] = "guessed"
    with pytest.raises(ValueError, match="Invalid annotation_type"):
        ReferenceScore.from_dict(data)

    data["annotation_type"] = "manual"
    data["validation_status"] = "maybe"
    with pytest.raises(ValueError, match="Invalid validation_status"):
        ReferenceScore.from_dict(data)


def _write_minimal_csv(tmp_path) -> Path:
    csv_file = tmp_path / "one_note.csv"
    csv_file.write_text("string,fret\n0,0\n", encoding="utf-8")
    return csv_file


def test_midi_pitch_column_is_validated_against_tuning(tmp_path):
    csv_file = tmp_path / "conflict.csv"
    csv_file.write_text("midi_pitch,string,fret\n62,0,12\n", encoding="utf-8")

    with pytest.raises(ValueError, match="MIDI pitch conflicts"):
        import_tab_csv(csv_file)


def test_rows_with_same_sequence_form_one_chord(tmp_path):
    csv_file = tmp_path / "chord.csv"
    csv_file.write_text(
        "part,sequence_index,onset_s,string,fret\nlead,5,1.0,3,12\nlead,5,1.0,1,10\n",
        encoding="utf-8",
    )

    score = import_tab_csv(csv_file)
    events = score.parts[0].events

    assert len(events) == 1
    assert events[0].sequence_index == 5
    assert events[0].onset_s == 1.0
    assert [note.midi_pitch for note in events[0].notes] == [62, 69]


def test_conflicting_event_metadata_is_rejected(tmp_path):
    csv_file = tmp_path / "conflict.csv"
    csv_file.write_text(
        "sequence_index,onset_s,string,fret\n0,1.0,3,12\n0,2.0,1,10\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="conflicting onset_s"):
        import_tab_csv(csv_file)


def test_missing_sequence_column_auto_numbers_rows_as_separate_events(tmp_path):
    csv_file = tmp_path / "no_index.csv"
    csv_file.write_text("string,fret\n3,12\n1,10\n2,7\n", encoding="utf-8")

    score = import_tab_csv(csv_file)
    events = score.parts[0].events

    assert [event.sequence_index for event in events] == [0, 1, 2]
    assert [len(event.notes) for event in events] == [1, 1, 1]
    assert [event.notes[0].midi_pitch for event in events] == [62, 69, 62]


def test_auto_numbering_restarts_per_part(tmp_path):
    csv_file = tmp_path / "two_parts.csv"
    csv_file.write_text("part,string,fret\nlead,3,12\nlead,1,10\nrhythm,2,7\n", encoding="utf-8")

    score = import_tab_csv(csv_file)
    by_part = {part.id: [event.sequence_index for event in part.events] for part in score.parts}

    assert by_part == {"lead": [0, 1], "rhythm": [0]}


def test_partially_filled_sequence_column_is_an_error_with_physical_line(tmp_path):
    csv_file = tmp_path / "partial.csv"
    csv_file.write_text("# toelichting\nstring,fret,sequence_index\n3,12,0\n1,10,\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Row 4: 'sequence_index' is leeg"):
        import_tab_csv(csv_file)


def test_non_numeric_sequence_value_reports_the_value(tmp_path):
    csv_file = tmp_path / "bad_index.csv"
    csv_file.write_text("string,fret,sequence_index\n3,12,eerste\n", encoding="utf-8")

    with pytest.raises(ValueError, match="kreeg: 'eerste'"):
        import_tab_csv(csv_file)


def test_missing_required_columns_raise_clear_errors(tmp_path):
    for present, missing in (("fret", "string"), ("string", "fret")):
        csv_file = tmp_path / f"missing_{missing}.csv"
        csv_file.write_text(f"{present}\n3\n", encoding="utf-8")
        with pytest.raises(ValueError, match=f"verplichte kolom '{missing}'"):
            import_tab_csv(csv_file)


def test_save_reference_roundtrips_without_stale_artifacts(tmp_path):
    score = import_tab_csv(TEMPLATE)
    output = tmp_path / "nested" / "reference.json"

    save_reference(score, output)
    restored = ReferenceScore.from_dict(json.loads(output.read_text(encoding="utf-8")))

    assert restored == score
