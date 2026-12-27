import numpy as np

from auritab.stages.transcribe import RawNote, _recover_from_onsets


def _activations(onset_peaks, note_peaks, n_frames=60, n_pitches=88):
    onset = np.zeros((n_frames, n_pitches), dtype=np.float32)
    note = np.zeros((n_frames, n_pitches), dtype=np.float32)
    for frame, midi, value in onset_peaks:
        onset[frame, midi - 21] = value
    for frame, midi, value in note_peaks:
        note[frame, midi - 21] = value
    return {"onset": onset, "note": note}


def test_onset_recovery_keeps_strong_onset_note_missing_from_decoder():
    activations = _activations(
        onset_peaks=[(10, 71, 0.9)],
        note_peaks=[(10, 71, 0.18)],
    )

    recovered = _recover_from_onsets(activations, [], min_onset_activation=0.55)

    assert len(recovered) == 1
    note = recovered[0]
    assert note.midi == 71
    assert 0.0 < note.onset_s < 1.0
    assert note.detection_source == "basic_pitch_onset_recovery"


def test_onset_recovery_prefers_strongest_note_activation_in_cluster():
    activations = _activations(
        onset_peaks=[(10, 81, 0.9), (10, 71, 0.85)],
        note_peaks=[(10, 81, 0.12), (10, 71, 0.60)],
    )

    recovered = _recover_from_onsets(activations, [], min_onset_activation=0.55)

    assert [note.midi for note in recovered] == [71]


def test_onset_recovery_skips_already_decoded_notes():
    activations = _activations(
        onset_peaks=[(10, 71, 0.9)],
        note_peaks=[(10, 71, 0.6)],
    )
    existing = [RawNote(0.12, 0.4, 71, 0.6)]

    recovered = _recover_from_onsets(activations, existing, min_onset_activation=0.55)

    assert recovered == []


def test_recovered_note_below_clean_amplitude_threshold_is_dropped_by_clean():
    from auritab.stages.clean import clean_notes

    activations = _activations(
        onset_peaks=[(10, 71, 0.9)],
        note_peaks=[(10, 71, 0.07)],
    )
    recovered = _recover_from_onsets(activations, [], min_onset_activation=0.55)
    assert [note.midi for note in recovered] == [71]

    cleaned, _ = clean_notes(recovered, min_amplitude=0.10, min_duration_s=0.0)
    assert cleaned == []
