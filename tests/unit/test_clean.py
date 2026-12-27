from auritab.stages.clean import clean_notes
from auritab.stages.transcribe import RawNote


def note(onset, offset, midi, amplitude=0.8):
    return RawNote(onset_s=onset, offset_s=offset, midi=midi, amplitude=amplitude)


def test_filters_weak_short_and_out_of_range():
    notes = [
        note(0.0, 0.5, 60, 0.8),
        note(0.0, 0.5, 62, 0.05),  # te zacht
        note(0.0, 0.02, 64, 0.8),  # te kort
        note(0.0, 0.5, 20, 0.9),  # onder gitaarbereik
        note(0.0, 0.5, 109, 0.9),  # boven gitaarbereik
    ]
    cleaned, warnings = clean_notes(notes)
    assert [n.midi for n in cleaned] == [60]
    assert warnings and warnings[0]["kind"] == "filtered"


def test_suppresses_quieter_octave_harmonic():
    notes = [
        note(0.0, 1.0, 52, 0.8),
        note(0.0, 0.4, 64, 0.3),  # octaaf, zachter
        note(0.0, 0.4, 71, 0.2),  # kwint+octaaf (19), zachter
    ]
    cleaned, _ = clean_notes(notes)
    assert [n.midi for n in cleaned] == [52]


def test_keeps_real_octave_chord_when_louder_or_separate():
    notes = [
        note(0.0, 1.0, 52, 0.5),
        note(0.0, 1.0, 64, 0.7),  # luider dan de grondtoon -> echte noot
        note(0.0, 1.0, 59, 0.6),  # geen harmonische interval
    ]
    cleaned, _ = clean_notes(notes)
    assert sorted(n.midi for n in cleaned) == [52, 59, 64]


def test_later_octave_is_not_suppressed():
    notes = [
        note(0.0, 0.5, 52, 0.9),
        note(0.6, 1.0, 64, 0.3),  # ruim na de grondtoon: nieuwe noot
    ]
    cleaned, _ = clean_notes(notes)
    assert sorted(n.midi for n in cleaned) == [52, 64]


def test_dedupes_same_pitch_within_merge_window():
    notes = [
        note(0.100, 0.400, 60, 0.6),
        note(0.110, 0.300, 60, 0.9),  # luider, zelfde noot
        note(0.115, 0.500, 60, 0.5),
    ]
    cleaned, _ = clean_notes(notes)
    assert len(cleaned) == 1
    merged = cleaned[0]
    assert merged.midi == 60
    assert merged.amplitude == 0.9
    assert merged.onset_s == 0.110
    assert merged.offset_s == 0.500


def test_keeps_retriggered_same_pitch_outside_merge_window():
    notes = [
        note(0.0, 0.4, 60, 0.8),
        note(0.5, 0.9, 60, 0.8),
    ]
    cleaned, _ = clean_notes(notes)
    assert len(cleaned) == 2


def test_keeps_simultaneous_chord_notes():
    notes = [note(0.0, 0.6, midi, 0.8) for midi in (40, 45, 50, 55, 59, 64)]
    cleaned, _ = clean_notes(notes)
    assert sorted(n.midi for n in cleaned) == [40, 45, 50, 55, 59, 64]


def test_upper_cluster_selects_one_lead_candidate_per_onset():
    notes = [
        note(0.100, 0.500, 40, 0.9),
        note(0.105, 0.500, 64, 0.4),
        note(0.110, 0.500, 71, 0.7),
        note(0.300, 0.700, 55, 0.8),
        note(0.305, 0.700, 66, 0.5),
    ]
    cleaned, _ = clean_notes(notes, lead_selection="upper_cluster", lead_window_s=0.035)
    assert [n.midi for n in cleaned] == [71, 66]


def test_strong_upper_prefers_clear_lead_amplitude_over_exact_highest():
    notes = [
        note(0.100, 0.500, 40, 0.95),
        note(0.105, 0.500, 71, 0.58),
        note(0.110, 0.500, 76, 0.12),
    ]
    cleaned, _ = clean_notes(notes, lead_selection="strong_upper", lead_window_s=0.035)
    assert [n.midi for n in cleaned] == [71]


def test_context_lead_prefers_nearby_pitch_continuity():
    notes = [
        note(0.100, 0.500, 64, 0.9),
        note(0.200, 0.600, 64, 0.65),
        note(0.205, 0.600, 76, 0.75),
        note(0.300, 0.700, 63, 0.45),
    ]
    cleaned, _ = clean_notes(notes, lead_selection="context_lead", lead_window_s=0.035)
    assert [n.midi for n in cleaned] == [64, 64, 63]


def test_collapse_cluster_prefers_upper_melody_then_bass():
    notes = [
        note(0.100, 0.500, 40, 0.95),
        note(0.105, 0.500, 59, 0.45),
        note(0.110, 0.500, 71, 0.58),
        note(0.300, 0.700, 60, 0.85),
        note(0.305, 0.700, 67, 0.60),
    ]
    cleaned, _ = clean_notes(notes, lead_selection="collapse_cluster", lead_window_s=0.035)
    assert [n.midi for n in cleaned] == [71, 60]


def test_lead_selection_logs_dropped_candidates_with_reason():
    from auritab.diagnostics import HistoryEntry

    notes = [
        note(0.100, 0.500, 40, 0.95),
        note(0.105, 0.500, 59, 0.45),
        note(0.110, 0.500, 71, 0.58),
    ]
    history: list[HistoryEntry] = []
    cleaned, warnings = clean_notes(
        notes, lead_selection="collapse_cluster", lead_window_s=0.035, history=history
    )
    assert [n.midi for n in cleaned] == [71]
    rejected = [h for h in history if h.action == "REJECT" and h.reason == "lead_selection"]
    assert sorted(h.original_event_values["midi_pitch"] for h in rejected) == [40, 59]
    assert any("filters of leadselectie" in w["message"] for w in warnings)
