import pytest

from auritab.errors import AuritabError
from auritab.model.score import Note
from auritab.stages.rhythm import (
    FrettedGroup,
    build_measures,
    group_and_quantize,
    ticks_per_measure,
)
from auritab.stages.transcribe import RawNote


def raw(onset, offset, midi, amplitude=0.8):
    return RawNote(onset_s=onset, offset_s=offset, midi=midi, amplitude=amplitude)


def test_quantizes_to_grid_anchored_on_first_note():
    # 100 BPM, 16e = 0.15 s; eerste noot op 0.4 s.
    notes = [
        raw(0.40, 0.95, 52),
        raw(1.00, 1.55, 55),
        raw(1.60, 2.15, 57),
        raw(2.20, 2.75, 59),
    ]
    groups = group_and_quantize(notes, bpm=100.0, chord_tolerance_s=0.04)
    assert [g.onset_ticks for g in groups] == [0, 4, 8, 12]
    assert [g.dur_ticks for g in groups] == [4, 4, 4, 4]
    assert [[n.midi for n in g.notes] for g in groups] == [[52], [55], [57], [59]]


def test_quantization_snaps_slightly_off_grid_notes():
    notes = [
        raw(0.00, 0.30, 60),
        raw(0.32, 0.62, 62),  # 0.32 s i.p.v. 0.30 s
        raw(0.61, 0.91, 64),  # 0.61 s i.p.v. 0.60 s
    ]
    groups = group_and_quantize(notes, bpm=100.0)
    assert [g.onset_ticks for g in groups] == [0, 2, 4]


def test_simultaneous_notes_form_chord_and_are_clipped_at_next_onset():
    notes = [
        raw(0.00, 1.20, 40),
        raw(0.01, 1.20, 45),  # akkoordnoot binnen tolerantie
        raw(0.50, 0.90, 52),
        raw(0.02, 0.30, 50),  # ook deel van het akkoord, korter
    ]
    groups = group_and_quantize(notes, bpm=120.0, chord_tolerance_s=0.04)
    # 120 BPM: 16e = 0.125 s; 0.5 s -> tick 4 (0.5 s), akkoordduur geknipt op 4.
    assert len(groups) == 2
    chord, single = groups
    assert chord.onset_ticks == 0
    assert sorted(n.midi for n in chord.notes) == [40, 45, 50]
    assert chord.dur_ticks == 4
    assert single.onset_ticks == 4
    assert [n.midi for n in single.notes] == [52]
    # 0.90 s - 0.51 s = 0.39 s -> 3.12 zestienden -> 3 ticks.
    assert single.dur_ticks == 3


def test_minimum_duration_is_one_tick():
    groups = group_and_quantize([raw(0.0, 0.0, 60), raw(0.3, 0.3, 62)], bpm=120.0)
    assert all(g.dur_ticks >= 1 for g in groups)


def test_empty_or_invalid_input():
    with pytest.raises(AuritabError) as info:
        group_and_quantize([], bpm=120.0)
    assert info.value.code == "E_NO_NOTES"

    with pytest.raises(AuritabError) as info:
        group_and_quantize([raw(0.0, 0.3, 60)], bpm=0)
    assert info.value.code == "E_RHYTHM"


@pytest.mark.parametrize(
    ("signature", "expected"),
    [((4, 4), 16), ((3, 4), 12), ((6, 8), 12), ((2, 2), 16), ((5, 4), 20), ((7, 8), 14)],
)
def test_ticks_per_measure(signature, expected):
    assert ticks_per_measure(signature) == expected


def fret_group(onset_ticks, dur_ticks):
    return FrettedGroup(
        onset_ticks=onset_ticks,
        dur_ticks=dur_ticks,
        notes=[Note(string=1, fret=1, midi=60)],
    )


def test_build_measures_splits_at_barline_with_ties():
    groups = [fret_group(0, 4), fret_group(15, 4)]  # tweede noot steekt over de maatgrens
    measures = build_measures(groups, tempo=100.0, time_signature=(4, 4))
    assert len(measures) == 2

    first = measures[0].beats
    assert [(b.onset, b.duration) for b in first] == [(0.0, 1.0), (3.75, 0.25)]
    assert first[0].tie_start is False and first[0].tie_stop is False
    assert first[1].tie_start is True and first[1].tie_stop is False

    second = measures[1].beats
    assert [(b.onset, b.duration) for b in second] == [(0.0, 0.75)]
    assert second[0].tie_stop is True and second[0].tie_start is False
    assert [n.midi for n in second[0].notes] == [60]


def test_build_measures_empty_groups_gives_one_empty_measure():
    measures = build_measures([], tempo=120.0, time_signature=(4, 4))
    assert len(measures) == 1
    assert measures[0].beats == []


def test_build_measures_three_four():
    measures = build_measures([fret_group(0, 12), fret_group(12, 2)], 120.0, (3, 4))
    assert len(measures) == 2
    assert measures[0].beats[0].duration == 3.0
    assert measures[1].beats[0].onset == 0.0
    assert measures[1].beats[0].duration == 0.5


def test_build_measures_rejects_bad_signature():
    with pytest.raises(AuritabError):
        build_measures([fret_group(0, 4)], 120.0, (0, 4))
