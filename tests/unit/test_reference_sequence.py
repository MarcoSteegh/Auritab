"""Tests voor de globale sequence-alignment (pitch, polyfonie, fingering, serialisatie)."""

import json
from types import SimpleNamespace

import pytest

from auritab.reference.sequence import SequenceToken, align_sequences, format_alignment


def ev(*pitches):
    return {"notes": [{"midi_pitch": pitch} for pitch in pitches]}


def note(pitch, string=None, fret=None):
    return {"midi_pitch": pitch, "string": string, "fret": fret}


def test_perfect_pitch_match():
    report = align_sequences([ev(60), ev(64)], [ev(60), ev(64)])

    assert report["edit_distance"] == 0
    assert report["exact_matches"] == 2
    assert report["normalized_edit_similarity"] == 1.0
    assert [s["result"] for s in report["alignment"]] == ["OK", "OK"]
    assert [s["operation"] for s in report["alignment"]] == ["match", "match"]


def test_insertion_and_deletion_are_counted_as_events():
    deletion = align_sequences([ev(60), ev(64)], [ev(60)])
    insertion = align_sequences([ev(60)], [ev(60), ev(64)])

    assert deletion["deletions"] == 1
    assert deletion["insertions"] == 0
    assert deletion["edit_distance"] == 1
    assert insertion["insertions"] == 1
    assert insertion["deletions"] == 0


def test_octave_and_semitone_errors_are_diagnosed():
    octave = align_sequences([ev(60)], [ev(72)])
    semitone = align_sequences([ev(60)], [ev(61)])

    assert octave["alignment"][0]["result"] == "OCT"
    assert octave["octave_errors"] == 1
    assert semitone["alignment"][0]["result"] == "SE"
    assert semitone["semitone_errors"] == 1
    assert octave["edit_distance"] == semitone["edit_distance"] == 1


def test_polyphonic_chord_is_exact_when_all_pitches_match():
    chord = [note(60, 3, 0), note(64, 2, 1)]
    report = align_sequences([{"notes": chord}], [{"notes": chord}])

    assert report["exact_matches"] == 2
    assert report["reference_note_count"] == 2
    assert report["alignment"][0]["reference_pitches"] == [60, 64]


def test_simultaneous_notes_in_different_order_match():
    reference = [{"notes": [note(64, 2, 1), note(60, 3, 0)]}]
    predicted = [{"notes": [note(60, 3, 0), note(64, 2, 1)]}]

    report = align_sequences(reference, predicted)

    assert report["edit_distance"] == 0
    assert report["exact_matches"] == 2


def test_repeated_pitches_are_not_collapsed():
    report = align_sequences([ev(60), ev(60), ev(64)], [ev(60), ev(60), ev(64)])

    assert report["exact_matches"] == 3
    assert report["longest_correct_run"] == 3


def test_partial_annotations_compare_on_pitch_and_report_fingering_gap():
    reference = [{"notes": [note(60, 3, 0)]}]
    partial = [{"notes": [note(60)]}]

    pitch_report = align_sequences(reference, partial)
    fingering_report = align_sequences(reference, partial, pitch_only=False)

    assert pitch_report["alignment"][0]["result"] == "OK"
    assert pitch_report["exact_matches"] == 1
    assert fingering_report["alignment"][0]["result"] == "FING"
    assert fingering_report["exact_string_matches"] == 0


def test_partial_chord_gets_no_exact_credit():
    """Bekende limiet: 2 van 3 noten correct telt nog niet als gedeeltelijke match."""
    report = align_sequences(
        [{"notes": [note(60), note(64), note(67)]}],
        [{"notes": [note(60), note(64)]}],
    )

    assert report["exact_matches"] == 0
    assert report["alignment"][0]["result"] == "SUB"
    assert report["edit_distance"] == 1


def test_pitch_error_histogram_classifies_signed_deltas():
    report = align_sequences(
        [ev(60)] * 6,
        [ev(61), ev(58), ev(62), ev(67), ev(72), ev(73)],
    )
    histogram = report["pitch_error_histogram"]

    assert histogram["semitone_1"] == 1  # +1
    assert histogram["semitone_2"] == 2  # -2 en +2
    assert histogram["seventh_7"] == 1  # +7
    assert histogram["octave_multiple_12"] == 1  # +12
    assert histogram["other"] == 1  # +13
    assert report["pitch_error_signed_deltas"] == {
        "1": 1,
        "-2": 1,
        "2": 1,
        "7": 1,
        "12": 1,
        "13": 1,
    }


def test_pitch_error_histogram_counts_exact_notes():
    report = align_sequences([ev(60, 64)], [ev(60, 64)])

    assert report["pitch_error_histogram"]["exact"] == 2
    assert report["pitch_error_signed_deltas"] == {}


def test_polyphonic_substitutions_are_classified_separately():
    report = align_sequences(
        [{"notes": [note(60), note(64)]}],
        [{"notes": [note(60), note(67)]}],
    )

    assert report["pitch_error_histogram"]["polyphonic_substitution"] == 1
    assert report["pitch_error_signed_deltas"] == {}


def test_fingering_only_difference_is_not_a_pitch_error():
    report = align_sequences(
        [{"notes": [note(60, 3, 0)]}],
        [{"notes": [note(60, 2, 5)]}],
        pitch_only=False,
    )

    assert report["pitch_error_histogram"]["fingering_only"] == 1
    assert report["pitch_error_signed_deltas"] == {}


def test_legacy_octave_and_semitone_errors_are_preserved():
    report = align_sequences([ev(60), ev(60)], [ev(72), ev(61)])

    assert report["octave_errors"] == 1
    assert report["semitone_errors"] == 1
    assert report["pitch_error_histogram"]["octave_multiple_12"] == 1
    assert report["pitch_error_histogram"]["semitone_1"] == 1


def test_fingering_comparison_when_pitch_only_is_disabled():
    ref = [{"notes": [note(60, 3, 0)]}]
    different = [{"notes": [note(60, 2, 5)]}]
    same = [{"notes": [note(60, 3, 0)]}]

    wrong = align_sequences(ref, different, pitch_only=False)
    right = align_sequences(ref, same, pitch_only=False)

    assert wrong["alignment"][0]["result"] == "FING"
    assert wrong["exact_matches"] == 0
    assert right["exact_string_matches"] == 1
    assert right["exact_fret_matches"] == 1
    assert right["exact_joint_matches"] == 1
    assert right["exact_matches"] == 1


def test_fingering_metrics_are_none_in_pitch_only_mode():
    report = align_sequences([ev(60)], [ev(60)], pitch_only=True)

    assert report["exact_string_matches"] is None
    assert report["exact_fret_matches"] is None
    assert report["exact_joint_matches"] is None


def test_empty_inputs():
    both_empty = align_sequences([], [])
    only_prediction = align_sequences([], [ev(60)])

    assert both_empty["edit_distance"] == 0
    assert both_empty["normalized_edit_similarity"] == 1.0
    assert both_empty["alignment"] == []
    assert format_alignment(both_empty) == "REF: \nPRD: \nRES: "
    assert only_prediction["insertions"] == 1
    assert only_prediction["normalized_edit_similarity"] == 0.0


def test_longest_correct_run_is_broken_by_a_substitution():
    report = align_sequences([ev(60), ev(64), ev(67)], [ev(60), ev(64), ev(72)])

    assert report["exact_matches"] == 2
    assert report["longest_correct_run"] == 2


def test_optional_string_and_fret_do_not_break_sorting():
    """Gelijk pitch met None én int in snaar/fret mag niet crashen."""
    event = {
        "notes": [
            note(60, 0, 3),
            note(60, None, None),
        ]
    }

    token = SequenceToken.from_event(event)

    assert token.pitches == (60, 60)
    assert token.notes == ((60, None, None), (60, 0, 3))


def test_object_notes_with_optional_fingering_do_not_break_sorting():
    notes = [
        SimpleNamespace(midi_pitch=60, string=None, fret=None),
        SimpleNamespace(midi_pitch=60, string=0, fret=0),
    ]

    token = SequenceToken.from_event(SimpleNamespace(notes=notes, id="e1"))

    assert token.pitches == (60, 60)


def test_missing_pitch_raises_clear_value_error():
    with pytest.raises(ValueError, match="Cannot determine pitch"):
        SequenceToken.from_event({"notes": [{"string": 0}]})
    with pytest.raises(ValueError, match="Cannot determine pitch"):
        SequenceToken.from_event({"string": 0})


def test_uninterpretable_event_raises_clear_value_error():
    with pytest.raises(ValueError, match="Cannot interpret event as a pitch"):
        SequenceToken.from_event(object())


def test_scalar_pitch_events_are_accepted():
    report = align_sequences([60], ["60"])

    assert report["exact_matches"] == 1


def test_candidate_ids_come_from_predictions():
    prediction = {"notes": [note(60)], "candidate_ids": ["cand-1"]}

    report = align_sequences([ev(60)], [prediction])

    assert report["alignment"][0]["candidate_ids"] == ["cand-1"]


def test_single_object_event_is_supported():
    ref = SimpleNamespace(midi_pitch=60, string=3, fret=2, candidate_id="r1")
    pred = SimpleNamespace(midi_pitch=60, string=3, fret=2, candidate_id="p1")

    report = align_sequences([ref], [pred], pitch_only=False)

    assert report["edit_distance"] == 0
    assert report["alignment"][0]["candidate_ids"] == ["p1"]


def test_report_is_json_serializable_including_tokens():
    report = align_sequences([ev(60)], [ev(60)], pitch_only=False, weighted=True)

    roundtripped = json.loads(json.dumps(report))

    step = roundtripped["alignment"][0]
    assert step["reference_token"]["notes"] == [[60, None, None]]
    assert step["prediction_token"]["notes"] == [[60, None, None]]
    assert roundtripped["music_weighted_alignment"]["weighted_distance"] == 0.0
