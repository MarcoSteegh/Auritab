"""Tests voor het laden van sequence-predicties zonder timing-eisen."""

import json

import pytest

from auritab.cli import main
from auritab.reference.sequence import align_sequences, load_sequence_predictions


def ev(*pitches):
    return {"notes": [{"midi_pitch": pitch} for pitch in pitches]}


def test_json_chord_events_need_no_onset(tmp_path):
    path = tmp_path / "predictions.json"
    path.write_text(
        json.dumps(
            [
                {"notes": [{"midi_pitch": 60}, {"midi_pitch": 64}], "candidate_ids": ["c1"]},
                {"midi_pitch": 67},
                72,
            ]
        ),
        encoding="utf-8",
    )

    events = load_sequence_predictions(path)
    report = align_sequences([ev(60, 64), ev(67), ev(72)], events)

    assert len(events) == 3
    assert report["edit_distance"] == 0
    assert report["exact_matches"] == 4
    assert report["alignment"][0]["candidate_ids"] == ["c1"]


def test_json_events_container_is_flattened(tmp_path):
    path = tmp_path / "nested.json"
    path.write_text(json.dumps({"events": [ev(60), ev(64)]}), encoding="utf-8")

    assert load_sequence_predictions(path) == [ev(60), ev(64)]


def test_json_unknown_object_key_is_used_as_event_list(tmp_path):
    path = tmp_path / "raw_notes.json"
    path.write_text(json.dumps({"raw_notes": [ev(60)]}), encoding="utf-8")

    assert load_sequence_predictions(path) == [ev(60)]


def test_csv_rows_with_sequence_index_form_chords(tmp_path):
    path = tmp_path / "predictions.csv"
    path.write_text("# commentaar\nsequence_index,midi_pitch\n0,62\n1,69\n1,74\n", encoding="utf-8")

    events = load_sequence_predictions(path)

    assert len(events) == 2
    assert [len(event["notes"]) for event in events] == [1, 2]
    report = align_sequences([ev(62), ev(69, 74)], events)
    assert report["edit_distance"] == 0


def test_csv_without_index_uses_one_event_per_row(tmp_path):
    path = tmp_path / "flat.csv"
    path.write_text("midi_pitch\n60\n64\n", encoding="utf-8")

    events = load_sequence_predictions(path)

    assert events == [{"notes": [{"midi_pitch": "60"}]}, {"notes": [{"midi_pitch": "64"}]}]


def test_invalid_event_reports_its_index(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps([ev(60), {"foo": "bar"}]), encoding="utf-8")

    with pytest.raises(ValueError, match="Sequence prediction 1: Cannot determine pitch"):
        load_sequence_predictions(path)


def test_sequence_cli_accepts_chord_predictions_without_timing(tmp_path, capsys):
    reference_csv = tmp_path / "reference.csv"
    reference_csv.write_text(
        "part,sequence_index,string,fret\nlead,0,3,12\nlead,1,1,10\nlead,1,0,10\n",
        encoding="utf-8",
    )
    reference_json = tmp_path / "reference.json"
    assert main(["reference", "import-csv", str(reference_csv), "--output", str(reference_json)]) == 0

    predictions = tmp_path / "predictions.json"
    predictions.write_text(
        json.dumps([{"notes": [{"midi_pitch": 62}]}, {"notes": [{"midi_pitch": 69}, {"midi_pitch": 74}]}]),
        encoding="utf-8",
    )
    output = tmp_path / "report.json"

    assert (
        main(
            [
                "eval",
                "--mode",
                "sequence",
                "--reference",
                str(reference_json),
                "--predicted",
                str(predictions),
                "--output",
                str(output),
                "--sequence-stage",
                "selected_lead",
            ]
        )
        == 0
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["edit_distance"] == 0
    assert report["exact_matches"] == 3
    assert report["evaluation_mode"] == "sequence_not_timing"
    assert report["candidate_stage"] == "selected_lead"
    stdout = capsys.readouterr().out
    assert "Sequence evaluation" in stdout
    assert "Global sequence alignment is not absolute timing accuracy." in stdout
