"""Tests voor candidate pitch coverage en timing-based candidate recall."""

from auritab.reference.evaluation import evaluate_reference_part
from auritab.reference.models import ReferenceEvent, ReferenceNote, ReferencePart


def part(*chords, onset=None):
    events = []
    for index, chord in enumerate(chords):
        notes = [ReferenceNote(midi_pitch=pitch) for pitch in chord]
        events.append(
            ReferenceEvent(
                f"e{index}",
                index,
                None,
                notes,
                onset_s=None if onset is None else onset[index],
            )
        )
    return ReferencePart("lead", "lead", events)


def pred(*chords, onset=None):
    events = []
    for index, chord in enumerate(chords):
        event = {"notes": [{"midi_pitch": pitch} for pitch in chord]}
        if onset is not None:
            event["onset_s"] = onset[index]
        events.append(event)
    return events


def coverage(**kwargs):
    return evaluate_reference_part(**kwargs)["candidate_coverage"]


def test_required_example():
    """De opdrachtcase: exacte events 0, maar alle referentienoten gedekt."""
    result = evaluate_reference_part(
        part([69], [72], [76], [79]),
        pred([45, 60, 64, 69], [45, 60, 64, 72], [45, 60, 64, 76], [45, 60, 64, 79]),
    )
    candidate = result["candidate_coverage"]

    assert candidate["exact_event_coverage"] == 0.0
    assert candidate["candidate_pitch_coverage"] == 1.0
    assert candidate["matched_reference_note_count"] == 4
    assert candidate["extra_candidate_note_count"] == 12
    assert candidate["missing_reference_note_count"] == 0


def test_partial_chord_is_counted_as_partial():
    candidate = coverage(part=part([60, 64, 67]), predicted=pred([60, 64]))

    assert candidate["matched_reference_note_count"] == 2
    assert candidate["missing_reference_note_count"] == 1
    assert candidate["partial_chord_matches"] == 1
    assert candidate["complete_chord_matches"] == 0
    assert candidate["candidate_pitch_coverage"] == 2 / 3


def test_complete_chord_with_extra_candidate_note():
    candidate = coverage(part=part([60, 64]), predicted=pred([60, 64, 67]))

    assert candidate["matched_reference_note_count"] == 2
    assert candidate["extra_candidate_note_count"] == 1
    assert candidate["complete_chord_matches"] == 1
    assert candidate["partial_chord_matches"] == 0
    assert candidate["candidate_pitch_coverage"] == 1.0


def test_repeated_pitches_are_matched_per_occurrence():
    candidate = coverage(part=part([60], [60]), predicted=pred([60], [60]))

    assert candidate["matched_reference_note_count"] == 2


def test_duplicate_pitches_within_a_chord_use_multiset_semantics():
    candidate = coverage(part=part([60, 60, 64]), predicted=pred([60, 64, 64]))

    assert candidate["matched_reference_note_count"] == 2
    assert candidate["missing_reference_note_count"] == 1
    assert candidate["extra_candidate_note_count"] == 1


def test_a_predicted_note_is_never_reused_for_two_reference_notes():
    candidate = coverage(part=part([60, 60]), predicted=pred([60]))

    assert candidate["matched_reference_note_count"] == 1
    assert candidate["missing_reference_note_count"] == 1


def test_wrong_order_reduces_coverage():
    candidate = coverage(part=part([60], [64]), predicted=pred([64], [60]))

    assert candidate["matched_reference_note_count"] == 1
    assert candidate["missing_reference_note_count"] == 1
    assert candidate["extra_candidate_note_count"] == 1
    assert candidate["candidate_pitch_coverage"] == 0.5


def test_missing_predictions():
    candidate = coverage(part=part([60, 64]), predicted=[])

    assert candidate["matched_reference_note_count"] == 0
    assert candidate["missing_reference_note_count"] == 2
    assert candidate["extra_candidate_note_count"] == 0
    assert candidate["candidate_pitch_coverage"] == 0.0


def test_empty_reference_and_predictions():
    candidate = coverage(part=part(), predicted=[])

    assert candidate["candidate_pitch_coverage"] == 1.0
    assert candidate["exact_event_coverage"] == 1.0


def test_multiple_simultaneous_reference_notes_across_events():
    candidate = coverage(part=part([60, 64], [67]), predicted=pred([60], [64, 67]))

    assert candidate["matched_reference_note_count"] == 2
    assert candidate["missing_reference_note_count"] == 1
    assert candidate["candidate_pitch_coverage"] == 2 / 3


def test_exact_event_coverage_matches_legacy_event_coverage():
    candidate = coverage(part=part([60], [64]), predicted=pred([60], [65]))

    assert candidate["exact_event_coverage"] == candidate["event_coverage"] == 0.5
    # note_coverage blijft de bestaande exacte notendekking.
    assert candidate["note_coverage"] == 0.5


def test_sequence_coverage_is_marked_as_diagnostic_approximation():
    candidate = coverage(part=part([60]), predicted=pred([60]))

    assert candidate["method"] == "sequence_only_multiset_intersection"
    assert "diagnostic approximation" in candidate["diagnostic_note"]


def test_timing_recall_is_unavailable_without_timestamps():
    result = evaluate_reference_part(part([60]), pred([60]))

    assert result["timing_based_candidate_recall"]["available"] is False
    assert "onset_s" in result["timing_based_candidate_recall"]["reason"]


def test_timing_recall_is_computed_with_compatible_timeline():
    result = evaluate_reference_part(
        part([60], [64], onset=[0.0, 1.0]),
        pred([60], [65], onset=[0.01, 1.02]),
    )
    timing = result["timing_based_candidate_recall"]

    assert timing["available"] is True
    assert timing["matched_notes"] == 1
    assert timing["reference_notes"] == 2
    assert timing["recall"] == 0.5
    assert timing["tolerance_s"] == 0.05


def test_selected_melody_metrics_are_not_reported_without_voice_assignment():
    result = evaluate_reference_part(part([60]), pred([60]))
    selected = result["selected_melody_accuracy"]

    assert selected["available"] is False
    assert "Voice assignment" in selected["reason"]
