"""MIDI-export (type 1, één gitaartrack)."""

from __future__ import annotations

from pathlib import Path

import mido

from auritab.model.score import Score

TICKS_PER_BEAT = 480
PROGRAM_ACOUSTIC_GUITAR = 25


def score_to_midi(score: Score) -> mido.MidiFile:
    midi = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)
    track = mido.MidiTrack()
    midi.tracks.append(track)

    track.append(mido.MetaMessage("track_name", name=score.title, time=0))
    track.append(
        mido.MetaMessage(
            "time_signature",
            numerator=score.time_signature[0],
            denominator=score.time_signature[1],
            time=0,
        )
    )
    track.append(
        mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(score.tempo), time=0)
    )
    track.append(mido.Message("program_change", program=PROGRAM_ACOUSTIC_GUITAR, channel=0, time=0))

    # Doorgebonden noten (tie_start/tie_stop) worden één langere noot.
    flattened: list[list[int]] = []  # [start_tick, end_tick, midi, velocity]
    open_ties: dict[int, list[int]] = {}
    beats_per_measure = score.beats_per_measure
    for measure in score.measures:
        measure_start = measure.index * beats_per_measure
        for beat in sorted(measure.beats, key=lambda b: b.onset):
            start_beat = measure_start + beat.onset
            start_tick = int(round(start_beat * TICKS_PER_BEAT))
            duration_tick = max(1, int(round(beat.duration * TICKS_PER_BEAT)))
            end_tick = start_tick + duration_tick
            for note in beat.notes:
                velocity = max(1, min(127, int(round(note.velocity * 127))))
                if beat.tie_stop and note.midi in open_ties:
                    entry = open_ties[note.midi]
                    entry[1] = end_tick
                    if not beat.tie_start:
                        del open_ties[note.midi]
                    continue
                entry = [start_tick, end_tick, note.midi, velocity]
                flattened.append(entry)
                if beat.tie_start:
                    open_ties[note.midi] = entry

    events: list[tuple[int, int, mido.Message]] = []
    for start_tick, end_tick, midi_note, velocity in flattened:
        events.append(
            (
                start_tick,
                1,
                mido.Message("note_on", note=midi_note, velocity=velocity, channel=0),
            )
        )
        events.append(
            (
                end_tick,
                0,
                mido.Message("note_off", note=midi_note, velocity=0, channel=0),
            )
        )

    # Bij gelijke tick eerst note_off, dan note_on (correcte retrigger).
    events.sort(key=lambda item: (item[0], item[1]))
    last_tick = 0
    for tick, _order, message in events:
        message.time = max(0, tick - last_tick)
        track.append(message)
        last_tick = tick

    track.append(mido.MetaMessage("end_of_track", time=0))
    return midi


def write_midi(score: Score, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    score_to_midi(score).save(str(path))
