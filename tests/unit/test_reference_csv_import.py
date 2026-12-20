"""Tests voor de referentie-CSV-fixture en de importer."""

import json
from pathlib import Path

import pytest

from auritab.reference.csv_import import import_tab_csv, save_reference
from auritab.reference.models import ReferenceScore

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
    csv_file.write_text(
        "# commentaar\n# nog een regel\nstring,fret\n0,12\n", encoding="utf-8"
    )

    score = import_tab_csv(csv_file)

    event = score.parts[0].events[0]
    assert score.parts[0].id == "unknown"
    assert event.sequence_index == 0
    assert event.measure_index is None
    assert event.onset_s is None
    assert event.notes[0].midi_pitch == 76


def test_midi_pitch_column_is_validated_against_tuning(tmp_path):
    csv_file = tmp_path / "conflict.csv"
    csv_file.write_text("midi_pitch,string,fret\n62,0,12\n", encoding="utf-8")

    with pytest.raises(ValueError, match="MIDI pitch conflicts"):
        import_tab_csv(csv_file)


def test_rows_with_same_sequence_form_one_chord(tmp_path):
    csv_file = tmp_path / "chord.csv"
    csv_file.write_text(
        "part,sequence_index,onset_s,string,fret\n"
        "lead,5,1.0,3,12\n"
        "lead,5,1.0,1,10\n",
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
