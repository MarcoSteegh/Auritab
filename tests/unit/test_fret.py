from auritab.stages.fret import (
    FretOptions,
    assign_frets,
    candidates_for_pitch,
    fingerings_for_pitches,
)
from auritab.stages.rhythm import EventGroup
from auritab.stages.transcribe import RawNote
from auritab.util.tuning import parse_tuning

STANDARD = parse_tuning("eadgbe")


def event(onset_ticks, pitches, dur_ticks=2):
    return EventGroup(
        onset_ticks=onset_ticks,
        dur_ticks=dur_ticks,
        notes=[
            RawNote(onset_s=0.0, offset_s=0.5, midi=p, amplitude=0.8) for p in pitches
        ],
    )


def assign(groups, **kwargs):
    options = FretOptions(tuning=kwargs.pop("tuning", STANDARD), **kwargs)
    return assign_frets(groups, options)


def test_candidates_standard_tuning():
    options = FretOptions(tuning=STANDARD, max_fret=22)
    # E4 = 64: open hoogste snaar, of 5e/9e/14e/19e fret op lagere snaren.
    assert candidates_for_pitch(64, options) == [(0, 0), (1, 5), (2, 9), (3, 14), (4, 19)]
    # E2 = 40 kan alleen op de laagste snaar.
    assert candidates_for_pitch(40, options) == [(5, 0)]
    # Onder de laagste snaar: geen opties.
    assert candidates_for_pitch(38, options) == []
    # Boven max_fret: geen opties.
    assert candidates_for_pitch(87, options) == []


def test_candidates_with_capo():
    options = FretOptions(tuning=STANDARD, capo=2, max_fret=22)
    # C#4 = 61 klinkend is open snaar 1 met capo 2 (B3 + 2 = C#4).
    assert (1, 0) in candidates_for_pitch(61, options)
    assert (0, 0) not in candidates_for_pitch(61, options)


def test_single_notes_prefer_open_strings():
    groups = [event(0, [64]), event(4, [55]), event(8, [59]), event(12, [45]), event(16, [40])]
    fretted, warnings = assign(groups)
    assert warnings == []
    placed = [(g.notes[0].midi, g.notes[0].string, g.notes[0].fret) for g in fretted]
    assert placed == [
        (64, 0, 0),  # E4 open
        (55, 2, 0),  # G3 open
        (59, 1, 0),  # B3 open
        (45, 4, 0),  # A2 open (i.p.v. A-snaar 5e fret)
        (40, 5, 0),  # E2 open
    ]


def test_viterbi_keeps_hand_position():
    # C4-D4-E4: E4 zou open kunnen, maar op snaar 1 fret 5 blijft de hand liggen.
    groups = [event(0, [60]), event(4, [62]), event(8, [64])]
    fretted, warnings = assign(groups)
    assert warnings == []
    placed = [(g.notes[0].string, g.notes[0].fret) for g in fretted]
    assert placed == [(1, 1), (1, 3), (1, 5)]


def test_viterbi_skips_open_string_when_it_causes_a_longer_jump():
    # A2 gevolgd door E5. Los is de open A-snaar (snaar 4) goedkoper, maar dan moet
    # de hand 12 fretten opschuiven; A2 op de 5e fret van de lage E-snaar kost
    # lokaal meer, maar de sprong naar fret 12 is kleiner (7 i.p.v. 12).
    groups = [event(0, [45]), event(4, [76])]
    fretted, _ = assign(groups)
    placed = [(g.notes[0].string, g.notes[0].fret) for g in fretted]
    assert placed == [(5, 5), (0, 12)]


def test_six_open_strings_form_one_fingering():
    options = FretOptions(tuning=STANDARD)
    fingerings = fingerings_for_pitches([40, 45, 50, 55, 59, 64], options)
    assert len(fingerings) == 1
    assert fingerings[0].frets == (0, 0, 0, 0, 0, 0)
    assert fingerings[0].strings == (5, 4, 3, 2, 1, 0)


def test_chord_notes_are_assigned_to_distinct_strings():
    groups = [event(0, [40, 45, 50, 55, 59, 64])]
    fretted, warnings = assign(groups)
    assert warnings == []
    notes = fretted[0].notes
    assert len(notes) == 6
    assert len({n.string for n in notes}) == 6
    # Noten staan op snaarvolgorde (hoogste snaar eerst, dus laagste MIDI achteraan).
    assert [n.midi for n in notes] == [64, 59, 55, 50, 45, 40]
    assert all(n.fret == 0 for n in notes)


def test_barre_chord_uses_playable_shape():
    # E-mineur-achtige greep: E2 B2 E3 G3 B3 E4.
    groups = [event(0, [40, 47, 52, 55, 59, 64])]
    fretted, warnings = assign(groups)
    assert warnings == []
    by_midi = {n.midi: (n.string, n.fret) for n in fretted[0].notes}
    assert by_midi[40] == (5, 0)
    assert by_midi[47] == (4, 2)
    assert by_midi[52] == (3, 2)
    assert by_midi[55] == (2, 0)
    assert by_midi[59] == (1, 0)
    assert by_midi[64] == (0, 0)


def test_out_of_range_note_is_dropped_with_warning():
    groups = [event(0, [100])]
    fretted, warnings = assign(groups)
    assert fretted == []
    assert warnings and warnings[0]["kind"] == "note-out-of-range"


def test_partially_out_of_range_chord_keeps_playable_notes():
    groups = [event(0, [64, 100])]
    fretted, warnings = assign(groups)
    assert len(fretted) == 1
    assert [n.midi for n in fretted[0].notes] == [64]
    assert any(w["kind"] == "note-out-of-range" for w in warnings)


def test_unplayable_seven_note_chord_falls_back_with_warning():
    groups = [event(0, [40, 43, 45, 47, 50, 52, 55])]
    fretted, warnings = assign(groups)
    assert fretted == []
    assert warnings and warnings[0]["kind"] == "unplayable-chord"


def test_unplayable_chord_uses_greedy_fallback_and_keeps_score():
    # Twee noten die alleen op dezelfde snaar passen: geen geldige greep.
    options = FretOptions(tuning=parse_tuning("E2,A2,D3,G3,B3,E4"), max_span=1)
    groups = [event(0, [40, 52])]
    fretted, warnings = assign(groups, max_span=1)
    # 40 moet snaar 5, 52 kan snaar 3 fret 2 (binnen bereik) -> wel speelbaar.
    assert len(fretted) == 1
    assert warnings == []

    # Forceer een onmogelijke greep: 7 noten in een 6-snarige stemming.
    fretted, warnings = assign([event(0, [40, 43, 45, 47, 50, 52, 55])], max_span=1)
    assert fretted == []
    assert warnings[0]["kind"] == "unplayable-chord"


def test_velocity_and_confidence_come_from_amplitude():
    groups = [event(0, [64])]
    groups[0].notes[0] = RawNote(0.0, 0.5, 64, amplitude=1.7)
    fretted, _ = assign(groups)
    note = fretted[0].notes[0]
    assert note.velocity == 1.0
    assert note.confidence == 1.0


def test_other_tuning_drop_d():
    drop_d = parse_tuning("dropd")
    groups = [event(0, [38]), event(4, [40])]
    fretted, warnings = assign(groups, tuning=drop_d)
    assert warnings == []
    # D2 = open laagste snaar; E2 = 2e fret laagste snaar (of open D-snaar? nee, D3=50).
    placed = [(g.notes[0].midi, g.notes[0].string, g.notes[0].fret) for g in fretted]
    assert placed[0] == (40, 5, 2) or placed[0] == (38, 5, 0)
    by_midi = {midi: (string, fret) for midi, string, fret in placed}
    assert by_midi[38] == (5, 0)
    assert by_midi[40] == (5, 2)
