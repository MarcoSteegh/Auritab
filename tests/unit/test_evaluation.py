import json

import pytest

from auritab.evaluation.metrics import (
    NoteEvent,
    evaluate_notes,
    load_predictions,
    load_reference_csv,
)


def note(onset, pitch=60, offset=None, string=None, fret=None):
    return NoteEvent(onset, offset, pitch, string, fret)


def test_one_prediction_cannot_match_two_references():
    report = evaluate_notes([note(1.0), note(1.005)], [note(1.0)], (10,), use_mir_eval=False)
    metrics = report["metrics_by_onset_tolerance_ms"]["10.0"]["onset_plus_pitch"]
    assert metrics["true_positives"] == 1
    assert metrics["false_negatives"] == 1


def test_two_predictions_cannot_both_match_one_reference():
    report = evaluate_notes([note(1.0)], [note(1.0), note(1.001)], (10,), use_mir_eval=False)
    metrics = report["metrics_by_onset_tolerance_ms"]["10.0"]["onset_plus_pitch"]
    assert metrics["true_positives"] == 1
    assert metrics["false_positives"] == 1


def test_empty_and_missing_predictions_are_supported(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("[]", encoding="utf-8")
    assert load_predictions(empty) == []
    report = evaluate_notes([note(0.0)], [], (25,), use_mir_eval=False)
    assert report["metrics_by_onset_tolerance_ms"]["25.0"]["onset_plus_pitch"]["false_negatives"] == 1
    report_empty = evaluate_notes([], [], (25,), use_mir_eval=False)
    assert report_empty["reference_note_count"] == 0


def test_optional_labels_and_missing_offset(tmp_path):
    reference = tmp_path / "reference.csv"
    reference.write_text(
        "onset_s,offset_s,midi_pitch,string,fret,technique\n0.1,,64,,,\n",
        encoding="utf-8",
    )
    labels = load_reference_csv(reference)
    assert labels[0].offset_s is None
    report = evaluate_notes(labels, [note(0.1, 64)], (10,), use_mir_eval=False)
    assert report["offset_metrics"]["10.0"] is None
    assert report["metrics_by_onset_tolerance_ms"]["10.0"]["onset_plus_pitch"]["f1"] == 1.0


def test_octave_and_semitone_errors_are_diagnosed_separately():
    report = evaluate_notes(
        [note(0.0, 60), note(1.0, 64)], [note(0.0, 72), note(1.0, 65)], (25,), use_mir_eval=False
    )
    diag = report["diagnostic_onset_matching"]["25.0"]
    assert diag["octave_errors"] == 1
    assert diag["semitone_errors"] == 1


def test_alternate_string_fingering_not_a_pitch_error():
    report = evaluate_notes([note(0.0, 64, 0.1, 0, 0)], [note(0.0, 64, 0.1, 1, 5)], (25,), use_mir_eval=False)
    metrics = report["metrics_by_onset_tolerance_ms"]["25.0"]["onset_plus_pitch"]
    assert metrics["f1"] == 1.0
    assert report["joint_string_fret_accuracy"] == 0.0


def test_offset_metric_requires_offset_within_tolerance():
    reference = [note(1.0, 60, 1.2)]
    predictions = [note(1.0, 60, 1.5)]
    report = evaluate_notes(reference, predictions, (10,), use_mir_eval=False)
    offset = report["offset_metrics"]["10.0"]
    assert offset["true_positives"] == 0
    assert offset["false_positives"] == 1
    assert offset["false_negatives"] == 1


def test_diagnostics_prediction_json_shape(tmp_path):
    path = tmp_path / "raw_notes.json"
    path.write_text(
        json.dumps([{"source_onset_s": 0.3, "source_offset_s": 0.4, "midi_pitch": 62, "candidate_id": "x"}]),
        encoding="utf-8",
    )
    events = load_predictions(path)
    assert events[0].onset_s == 0.3
    assert events[0].midi_pitch == 62


def test_load_predictions_flattens_chord_events(tmp_path):
    path = tmp_path / "chords.json"
    path.write_text(
        json.dumps(
            [
                {
                    "onset_s": 0.5,
                    "offset_s": 1.0,
                    "notes": [{"midi_pitch": 60}, {"midi_pitch": 64}],
                }
            ]
        ),
        encoding="utf-8",
    )

    events = load_predictions(path)

    assert [event.midi_pitch for event in events] == [60, 64]
    assert [event.onset_s for event in events] == [0.5, 0.5]
    assert [event.offset_s for event in events] == [1.0, 1.0]


def test_load_predictions_rejects_unknown_event_shape(tmp_path):
    path = tmp_path / "unknown.json"
    path.write_text(json.dumps([{"foo": "bar"}]), encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported prediction event"):
        load_predictions(path)
