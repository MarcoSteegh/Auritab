"""MusicXML-export met een tab-staff (string/fret) voor gitaar."""

from __future__ import annotations

from pathlib import Path

from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]

from auritab import __version__
from auritab.model.score import Event, Note, Score
from auritab.util.tuning import midi_to_name

DIVISIONS = 4  # ticks per kwartnoot (zestiende als kleinste waarde)

# (ticks, noottype, aantal punten), greedy van groot naar klein.
_DURATION_VALUES: tuple[tuple[int, str, int], ...] = (
    (16, "whole", 0),
    (12, "half", 1),
    (8, "half", 0),
    (6, "quarter", 1),
    (4, "quarter", 0),
    (3, "eighth", 1),
    (2, "eighth", 0),
    (1, "16th", 0),
)

_DOCTYPE = (
    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
    '"http://www.musicxml.org/dtds/partwise.dtd">'
)


def duration_parts(ticks: int) -> list[tuple[int, str, int]]:
    """Splitst een duur in genoteerde waarden (met punt) voor eventuele tie's."""
    if ticks <= 0:
        return []
    parts: list[tuple[int, str, int]] = []
    remaining = int(ticks)
    while remaining > 0:
        for value, type_, dots in _DURATION_VALUES:
            if value <= remaining:
                parts.append((value, type_, dots))
                remaining -= value
                break
        else:  # pragma: no cover - onbereikbaar
            break
    return parts


def _pitch_parts(midi: int) -> tuple[str, int, int]:
    name = midi_to_name(midi)
    letter = name[0]
    accidental = name[1:-1]
    octave = int(name[-1])
    alter = 1 if accidental == "#" else (-1 if accidental == "b" else 0)
    return letter, alter, octave


def _sub(parent: etree._Element, tag: str, text: str | int | None = None, **attrib: str) -> etree._Element:
    element = etree.SubElement(parent, tag, attrib)
    if text is not None:
        element.text = str(text)
    return element


def _add_pitch(note_el: etree._Element, midi: int) -> None:
    step, alter, octave = _pitch_parts(midi)
    pitch = _sub(note_el, "pitch")
    _sub(pitch, "step", step)
    if alter:
        _sub(pitch, "alter", alter)
    _sub(pitch, "octave", octave)


def _add_note(
    parent: etree._Element,
    note: Note,
    ticks: int,
    type_: str,
    dots: int,
    chord: bool,
    tie_start: bool,
    tie_stop: bool,
) -> None:
    note_el = _sub(parent, "note")
    if chord:
        _sub(note_el, "chord")
    _add_pitch(note_el, note.midi)
    _sub(note_el, "duration", ticks)
    # MusicXML-volgorde: duration, tie*, instrument*, ..., voice, type, dot*.
    if tie_stop:
        _sub(note_el, "tie", type="stop")
    if tie_start:
        _sub(note_el, "tie", type="start")
    _sub(note_el, "voice", 1)
    _sub(note_el, "type", type_)
    for _ in range(dots):
        _sub(note_el, "dot")

    notations = _sub(note_el, "notations")
    if tie_stop:
        _sub(notations, "tied", type="stop")
    if tie_start:
        _sub(notations, "tied", type="start")
    technical = _sub(notations, "technical")
    _sub(technical, "string", note.string + 1)  # MusicXML: 1 = hoogste snaar
    _sub(technical, "fret", note.fret)


def _add_rest(parent: etree._Element, ticks: int, type_: str, dots: int) -> None:
    note_el = _sub(parent, "note")
    _sub(note_el, "rest")
    _sub(note_el, "duration", ticks)
    _sub(note_el, "voice", 1)
    _sub(note_el, "type", type_)
    for _ in range(dots):
        _sub(note_el, "dot")


def _add_attributes(measure: etree._Element, score: Score) -> None:
    attributes = _sub(measure, "attributes")
    _sub(attributes, "divisions", DIVISIONS)
    key = _sub(attributes, "key")
    _sub(key, "fifths", 0)
    time = _sub(attributes, "time")
    _sub(time, "beats", score.time_signature[0])
    _sub(time, "beat-type", score.time_signature[1])
    clef = _sub(attributes, "clef")
    _sub(clef, "sign", "TAB")
    _sub(clef, "line", 5)

    details = _sub(attributes, "staff-details")
    _sub(details, "staff-lines", score.tuning.n_strings)
    # MusicXML telt staff-tuning van onder (1) naar boven (n).
    for line, midi in enumerate(score.tuning.midi, start=1):
        tuning = _sub(details, "staff-tuning", line=str(line))
        step, alter, octave = _pitch_parts(midi + score.capo)
        _sub(tuning, "tuning-step", step)
        if alter:
            _sub(tuning, "tuning-alter", alter)
        _sub(tuning, "tuning-octave", octave)


def _add_directions(measure: etree._Element, score: Score) -> None:
    direction = _sub(measure, "direction", placement="above")
    direction_type = _sub(direction, "direction-type")
    metronome = _sub(direction_type, "metronome")
    _sub(metronome, "beat-unit", "quarter")
    _sub(metronome, "per-minute", str(round(score.tempo)))
    _sub(direction, "sound", tempo=str(score.tempo))

    if score.capo > 0:
        capo_direction = _sub(measure, "direction", placement="above")
        capo_type = _sub(capo_direction, "direction-type")
        _sub(capo_type, "words", f"Capo {score.capo}")


def _add_event(
    measure: etree._Element,
    event: Event,
    cursor: int,
    ticks_per_measure: int,
) -> int:
    onset = round(event.onset * DIVISIONS)
    duration = round(event.duration * DIVISIONS)
    onset = max(0, min(onset, ticks_per_measure))
    duration = max(1, min(duration, ticks_per_measure - onset))

    if onset > cursor:
        for ticks, type_, dots in duration_parts(onset - cursor):
            _add_rest(measure, ticks, type_, dots)
        cursor = onset

    parts = duration_parts(duration)
    for index, (ticks, type_, dots) in enumerate(parts):
        # Ties binnen de noot zelf, plus ties over maatgrenzen heen.
        tie_stop = True if index > 0 else event.tie_stop
        tie_start = True if index < len(parts) - 1 else event.tie_start
        for note_index, note in enumerate(event.notes):
            _add_note(
                measure,
                note,
                ticks,
                type_,
                dots,
                chord=note_index > 0,
                tie_start=tie_start,
                tie_stop=tie_stop,
            )
        cursor += ticks
    return cursor


def score_to_musicxml(score: Score) -> bytes:
    """Serialiseert een Score naar MusicXML 4.0 (partwise, één tab-part)."""
    root = etree.Element("score-partwise", version="4.0")
    work = _sub(root, "work")
    _sub(work, "work-title", score.title)

    identification = _sub(root, "identification")
    encoding = _sub(identification, "encoding")
    _sub(encoding, "software", f"Auritab {__version__}")
    _sub(encoding, "encoding-date", score.created[:10])
    if score.source:
        _sub(encoding, "source", score.source)

    part_list = _sub(root, "part-list")
    score_part = _sub(part_list, "score-part", id="P1")
    _sub(score_part, "part-name", "Guitar")
    instrument = _sub(score_part, "score-instrument", id="P1-I1")
    _sub(instrument, "instrument-name", "Acoustic Guitar")
    midi_instrument = _sub(score_part, "midi-instrument", id="P1-I1")
    _sub(midi_instrument, "midi-channel", 1)
    _sub(midi_instrument, "midi-program", 26)

    part = _sub(root, "part", id="P1")
    ticks_per_measure = round(score.beats_per_measure * DIVISIONS)

    for measure_index, measure_data in enumerate(score.measures):
        measure = _sub(part, "measure", number=str(measure_index + 1))
        if measure_index == 0:
            _add_attributes(measure, score)
            _add_directions(measure, score)

        cursor = 0
        for event in sorted(measure_data.beats, key=lambda b: b.onset):
            cursor = _add_event(measure, event, cursor, ticks_per_measure)
        if cursor < ticks_per_measure:
            for ticks, type_, dots in duration_parts(ticks_per_measure - cursor):
                _add_rest(measure, ticks, type_, dots)
        elif cursor == 0:  # lege maat
            for ticks, type_, dots in duration_parts(ticks_per_measure):
                _add_rest(measure, ticks, type_, dots)

    return etree.tostring(
        root,
        xml_declaration=True,
        encoding="UTF-8",
        doctype=_DOCTYPE,
        pretty_print=True,
    )


def write_musicxml(score: Score, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(score_to_musicxml(score))
