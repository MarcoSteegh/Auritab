import pytest

from auritab.evaluation.metrics import NoteEvent, evaluate_notes
from auritab.stages.clean import clean_notes
from auritab.stages.rhythm import group_and_quantize
from auritab.stages.transcribe import RawNote


def raw(onset, pitch, offset=None, amplitude=0.8):
    return RawNote(onset, offset if offset is not None else onset + 0.025, pitch, amplitude)


@pytest.mark.parametrize("bpm", [180, 240, 280, 320])
@pytest.mark.parametrize("subdivision", [2, 4, 3, 6])
def test_fast_subdivisions_preserve_event_candidates(bpm, subdivision):
    beat_s = 60.0 / bpm
    events = [raw(index * beat_s / subdivision, 60 + (index % 5)) for index in range(6)]
    cleaned, _ = clean_notes(
        events, min_amplitude=0.0, min_duration_s=0.0, harmonic_filter_mode="disabled", onset_merge_s=0.0
    )
    assert len(cleaned) == len(events)
    assert len({n.candidate_id for n in cleaned}) == len(events)
    groups = group_and_quantize(cleaned, bpm, chord_tolerance_s=0.0)
    assert all(group.notes for group in groups)


def test_repeated_pitch_candidates_remain_distinct_when_dedupe_disabled():
    events = [raw(0.0, 60), raw(0.03, 60)]
    cleaned, _ = clean_notes(
        events, min_amplitude=0, min_duration_s=0, onset_merge_s=0, harmonic_filter_mode="disabled"
    )
    assert len(cleaned) == 2


def test_true_octave_and_overlapping_sustain_are_annotated_not_default_removed():
    events = [raw(0.0, 48, 0.5, 0.9), raw(0.0, 60, 0.4, 0.2)]
    annotate, _ = clean_notes(events, min_amplitude=0, min_duration_s=0, harmonic_filter_mode="annotate_only")
    disabled, _ = clean_notes(events, min_amplitude=0, min_duration_s=0, harmonic_filter_mode="disabled")
    assert len(annotate) == len(disabled) == 2


def test_onset_matching_is_one_to_one_for_grace_like_close_notes():
    refs = [NoteEvent(0.0, None, 60), NoteEvent(0.025, None, 62)]
    preds = [NoteEvent(0.0, None, 60)]
    report = evaluate_notes(refs, preds, (50,), use_mir_eval=False)
    assert report["metrics_by_onset_tolerance_ms"]["50.0"]["onset_plus_pitch"]["true_positives"] == 1
