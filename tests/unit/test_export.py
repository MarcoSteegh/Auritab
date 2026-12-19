import io

import mido
from lxml import etree

from auritab.export.midi import TICKS_PER_BEAT, score_to_midi
from auritab.export.musicxml import duration_parts, score_to_musicxml
from auritab.model.score import Event, Measure, Note, Score
from auritab.util.tuning import parse_tuning


def make_score() -> Score:
    return Score(
        tuning=parse_tuning("eadgbe"),
        capo=0,
        tempo=100.0,
        time_signature=(4, 4),
        title="Testnummer",
        source="test.wav",
        measures=[
            Measure(
                index=0,
                beats=[
                    Event(0.0, 1.0, [Note(string=1, fret=1, midi=60, velocity=0.8, confidence=0.9)]),
                    Event(
                        1.0,
                        2.0,
                        [
                            Note(string=0, fret=0, midi=64, velocity=0.7, confidence=0.8),
                            Note(string=2, fret=0, midi=55, velocity=0.6, confidence=0.7),
                        ],
                    ),
                ],
            )
        ],
    )


def text(element):
    return element.text if element is not None else None


# --- MusicXML -------------------------------------------------------------


def test_duration_parts():
    assert duration_parts(16) == [(16, "whole", 0)]
    assert duration_parts(4) == [(4, "quarter", 0)]
    assert duration_parts(5) == [(4, "quarter", 0), (1, "16th", 0)]
    assert duration_parts(7) == [(6, "quarter", 1), (1, "16th", 0)]
    assert duration_parts(9) == [(8, "half", 0), (1, "16th", 0)]
    assert duration_parts(0) == []


def test_musicxml_structure():
    root = etree.fromstring(score_to_musicxml(make_score()))
    assert root.tag == "score-partwise"
    assert text(root.find("work/work-title")) == "Testnummer"
    assert "Auritab" in text(root.find("identification/encoding/software"))

    part = root.find("part")
    assert part.get("id") == "P1"
    measures = part.findall("measure")
    assert len(measures) == 1

    attributes = measures[0].find("attributes")
    assert text(attributes.find("divisions")) == "4"
    assert text(attributes.find("time/beats")) == "4"
    assert text(attributes.find("time/beat-type")) == "4"
    assert text(attributes.find("clef/sign")) == "TAB"
    assert text(attributes.find("clef/line")) == "5"
    assert text(attributes.find("staff-details/staff-lines")) == "6"
    tunings = attributes.findall("staff-details/staff-tuning")
    assert [text(t.find("tuning-step")) + text(t.find("tuning-octave")) for t in tunings] == [
        "E2",
        "A2",
        "D3",
        "G3",
        "B3",
        "E4",
    ]

    direction = measures[0].find("direction")
    assert text(direction.find("direction-type/metronome/per-minute")) == "100"
    assert direction.find("sound").get("tempo") == "100.0"

    notes = measures[0].findall("note")
    # C4, E4 + G3 (akkoord: eerste noot zonder chord-tag, tweede met), en een kwartrust.
    assert len(notes) == 4
    assert notes[1].find("chord") is None
    assert notes[2].find("chord") is not None

    first = notes[0]
    assert text(first.find("pitch/step")) == "C"
    assert text(first.find("pitch/octave")) == "4"
    assert text(first.find("duration")) == "4"
    assert text(first.find("type")) == "quarter"
    assert text(first.find("voice")) == "1"
    assert text(first.find("notations/technical/string")) == "2"
    assert text(first.find("notations/technical/fret")) == "1"

    # Volgorde volgens de MusicXML-DTD: duration, tie*, ..., voice, type, ..., notations.
    tags = [child.tag for child in first]
    assert tags.index("duration") < tags.index("voice") < tags.index("type") < tags.index("notations")

    assert notes[3].find("rest") is not None
    assert text(notes[3].find("duration")) == "4"
    assert text(notes[3].find("type")) == "quarter"

    # Totale duur per maat (zonder chord-noten) klopt.
    total = sum(
        int(text(n.find("duration")))
        for n in notes
        if n.find("chord") is None
    )
    assert total == 16


def test_musicxml_capo_and_tuning_are_noted():
    score = make_score()
    score.capo = 2
    score.tempo = 92.5
    root = etree.fromstring(score_to_musicxml(score))
    words = root.findall(".//direction/direction-type/words")
    assert [w.text for w in words] == ["Capo 2"]
    assert root.find(".//sound").get("tempo") == "92.5"


def test_musicxml_rest_filling_and_empty_measure():
    score = make_score()
    score.measures[0].beats = [Event(0.0, 1.0, [Note(string=1, fret=1, midi=60)])]
    score.measures.append(Measure(index=1, beats=[]))
    root = etree.fromstring(score_to_musicxml(score))
    measures = root.findall("part/measure")
    assert len(measures) == 2

    first_notes = measures[0].findall("note")
    # Kwartnoot + kwartrust + halve rust (of andere geldige opsplitsing).
    assert first_notes[0].find("pitch") is not None
    rests = first_notes[1:]
    assert all(n.find("rest") is not None for n in rests)
    assert sum(int(text(n.find("duration"))) for n in first_notes) == 16

    second_notes = measures[1].findall("note")
    assert second_notes and all(n.find("rest") is not None for n in second_notes)
    assert sum(int(text(n.find("duration"))) for n in second_notes) == 16


def test_musicxml_ties_between_measures_and_inside_note():
    score = make_score()
    # Noot van 5 zestienden (1,25 kwartnoot) binnen de maat: quarter + 16th met tie.
    score.measures[0].beats = [Event(0.0, 1.25, [Note(string=1, fret=1, midi=60)])]
    # Doorgebonden noot over de maatgrens.
    score.measures[0].beats.append(
        Event(3.75, 0.25, [Note(string=0, fret=0, midi=64)], tie_start=True)
    )
    score.measures.append(
        Measure(
            index=1,
            beats=[Event(0.0, 0.75, [Note(string=0, fret=0, midi=64)], tie_stop=True)],
        )
    )

    root = etree.fromstring(score_to_musicxml(score))
    measures = root.findall("part/measure")

    split_notes = [n for n in measures[0].findall("note") if n.find("pitch") is not None][:2]
    assert [(text(n.find("duration")), text(n.find("type"))) for n in split_notes] == [
        ("4", "quarter"),
        ("1", "16th"),
    ]
    assert [t.get("type") for t in split_notes[0].findall("tie")] == ["start"]
    assert [t.get("type") for t in split_notes[1].findall("tie")] == ["stop"]
    assert [t.get("type") for t in split_notes[0].findall("notations/tied")] == ["start"]
    assert [t.get("type") for t in split_notes[1].findall("notations/tied")] == ["stop"]

    last_m0 = measures[0].findall("note")[-1]
    assert [t.get("type") for t in last_m0.findall("tie")] == ["start"]
    first_m1 = measures[1].findall("note")[0]
    assert [t.get("type") for t in first_m1.findall("tie")] == ["stop"]
    assert text(first_m1.find("duration")) == "3"
    assert text(first_m1.find("type")) == "eighth"
    assert first_m1.find("dot") is not None


# --- MIDI -----------------------------------------------------------------


def load_midi(midi: mido.MidiFile) -> mido.MidiFile:
    buffer = io.BytesIO()
    midi.save(file=buffer)
    buffer.seek(0)
    return mido.MidiFile(file=buffer)


def absolute_messages(midi: mido.MidiFile) -> list[tuple[int, mido.Message]]:
    result = []
    tick = 0
    for message in mido.merge_tracks(midi.tracks):
        tick += message.time
        if not message.is_meta:
            result.append((tick, message))
    return result


def test_midi_structure_and_notes():
    loaded = load_midi(score_to_midi(make_score()))
    assert loaded.ticks_per_beat == TICKS_PER_BEAT
    assert len(loaded.tracks) == 1

    metas = [m for m in loaded.tracks[0] if m.is_meta]
    names = [m.type for m in metas]
    assert "track_name" in names and "time_signature" in names and "set_tempo" in names
    tempo = next(m for m in metas if m.type == "set_tempo")
    assert tempo.tempo == mido.bpm2tempo(100.0)
    signature = next(m for m in metas if m.type == "time_signature")
    assert (signature.numerator, signature.denominator) == (4, 4)

    messages = absolute_messages(loaded)
    program = next(m for _t, m in messages if m.type == "program_change")
    assert program.program == 25
    assert program.channel == 0

    note_pairs = {}
    for tick, message in messages:
        if message.type == "note_on":
            assert message.note not in note_pairs
            note_pairs[message.note] = [tick, None, message.velocity]
        elif message.type == "note_off":
            note_pairs[message.note][1] = tick

    assert set(note_pairs) == {60, 64, 55}
    assert note_pairs[60][:2] == [0, TICKS_PER_BEAT]
    assert note_pairs[64][:2] == [TICKS_PER_BEAT, 3 * TICKS_PER_BEAT]
    assert note_pairs[55][:2] == [TICKS_PER_BEAT, 3 * TICKS_PER_BEAT]
    assert note_pairs[60][2] == round(0.8 * 127)


def test_midi_merges_tied_notes_over_measure_boundary():
    score = make_score()
    score.measures[0].beats = [
        Event(3.75, 0.25, [Note(string=1, fret=1, midi=60, velocity=0.8)], tie_start=True)
    ]
    score.measures.append(
        Measure(
            index=1,
            beats=[Event(0.0, 0.75, [Note(string=1, fret=1, midi=60, velocity=0.8)], tie_stop=True)],
        )
    )
    loaded = load_midi(score_to_midi(score))
    messages = absolute_messages(loaded)
    note_ons = [(t, m.note) for t, m in messages if m.type == "note_on"]
    note_offs = [(t, m.note) for t, m in messages if m.type == "note_off"]
    start = int(round(3.75 * TICKS_PER_BEAT))
    end = start + TICKS_PER_BEAT  # 0.25 + 0.75 kwartnoot
    assert note_ons == [(start, 60)]
    assert note_offs == [(end, 60)]


def test_midi_retrigger_same_pitch_at_same_tick_orders_off_before_on():
    score = make_score()
    score.measures[0].beats = [
        Event(0.0, 0.5, [Note(string=1, fret=1, midi=60, velocity=0.8)]),
        Event(0.5, 0.5, [Note(string=1, fret=1, midi=60, velocity=0.8)]),
    ]
    loaded = load_midi(score_to_midi(score))
    messages = absolute_messages(loaded)
    half = int(round(0.5 * TICKS_PER_BEAT))
    at_half = [m.type for t, m in messages if t == half]
    assert at_half == ["note_off", "note_on"]
