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
