"""Integratietests: echte Basic Pitch-inferentie op gesynthetiseerde gitaren.

Deze tests zijn gemarkeerd met `integration` (trager: eerste modelrun duurt enkele seconden).
"""

from __future__ import annotations

import json

import mido
import pytest
from lxml import etree

from auritab.cli import main
from auritab.errors import AuritabError
from auritab.model.score import Score, validate_score
from auritab.pipeline import TranscribeOptions, transcribe
from auritab.stages.rhythm import estimate_tempo
from auritab.util.tuning import parse_tuning
from tests.synth import write_fixture

pytestmark = pytest.mark.integration

# E3 - G3 - A3 - B3 - A3 - G3 - E3, kwartnoten op 100 BPM (7 noten = 2 maten 4/4).
MELODY = [(52, 0, 1), (55, 1, 1), (57, 2, 1), (59, 3, 1), (57, 4, 1), (55, 5, 1), (52, 6, 1)]
STANDARD = parse_tuning("eadgbe")


def score_notes(score: Score) -> list[tuple[float, float, int, int, int]]:
    """(maat-absolute onset in kwartnoten, duur, midi, snaar, fret)."""
    result = []
    bpm = score.beats_per_measure
    for measure in score.measures:
        for beat in measure.beats:
            for note in beat.notes:
                result.append(
                    (measure.index * bpm + beat.onset, beat.duration, note.midi, note.string, note.fret)
                )
    return result


def test_monophonic_melody_end_to_end(tmp_path):
    wav = tmp_path / "melodie.wav"
    write_fixture(wav, MELODY, bpm=100.0, lead_silence_s=0.4)

    progress: list[tuple[str, float, str]] = []
    result = transcribe(
        wav,
        TranscribeOptions(
            tuning=STANDARD,
            bpm=100.0,
            workdir=tmp_path / "wd",
            title="Melodie",
        ),
        progress=lambda stage, pct, message: progress.append((stage, pct, message)),
    )
    score = result.score
    validate_score(score)

    assert [stage for stage, _p, _m in progress] == [
        "ingest",
        "transcribe",
        "clean",
        "rhythm",
        "fret",
        "assemble",
        "done",
    ]
    assert progress[-1][1] == 1.0

    notes = score_notes(score)
    assert len(notes) == 7
    assert [n[2] for n in notes] == [52, 55, 57, 59, 57, 55, 52]
    # Kwartnoten op de tellen; 7 noten vullen 2 maten (4 + 3).
    assert [n[0] for n in notes] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    assert all(n[1] == 1.0 for n in notes[:6])
    # De laatste noot heeft geen volgende onset: die klinkt door (1,0..1,5 kwartnoot).
    assert 1.0 <= notes[6][1] <= 1.5
    assert len(score.measures) == 2
    assert result.events == 7
    assert result.warnings == []
    assert score.title == "Melodie"
    assert score.source == "melodie.wav"

    # Snaar/fret moet consistent zijn met de gekozen stemming.
    for _onset, _dur, midi, string, fret in notes:
        assert midi == score.tuning.high_first()[string] + fret
        assert 0 <= fret <= 22

    # De A3 (57) ligt dicht bij de open G-snaar: snaar 2, fret 2.
    a3 = [n for n in notes if n[2] == 57]
    assert all((n[3], n[4]) == (2, 2) for n in a3)
    # De G3 (55) wordt als open snaar gespeeld.
    g3 = [n for n in notes if n[2] == 55]
    assert all((n[3], n[4]) == (2, 0) for n in g3)


def test_tempo_estimation_on_fixture(tmp_path):
    wav = tmp_path / "tempo.wav"
    write_fixture(wav, MELODY, bpm=100.0, lead_silence_s=0.4)
    tempo = estimate_tempo(wav, [])
    assert 94.0 <= tempo <= 106.0


def test_auto_tempo_pipeline(tmp_path):
    wav = tmp_path / "auto.wav"
    write_fixture(wav, MELODY, bpm=100.0)
    result = transcribe(wav, TranscribeOptions(tuning=STANDARD))
    assert result.tempo_estimated is True
    assert 94.0 <= result.tempo <= 106.0
    notes = score_notes(result.score)
    assert [n[2] for n in notes] == [52, 55, 57, 59, 57, 55, 52]
    # Met een licht afwijkend geschat tempo mogen de rusten iets verspringen,
    # maar de noten moeten netjes op een raster staan.
    assert all(abs(n[0] - round(n[0])) < 1e-6 for n in notes)


def test_no_notes_error_on_silence(tmp_path):
    import numpy as np
    import soundfile as sf

    wav = tmp_path / "stilte.wav"
    sf.write(str(wav), np.zeros(44100, dtype=np.float32), 44100)
    with pytest.raises(AuritabError) as info:
        transcribe(wav, TranscribeOptions(tuning=STANDARD, bpm=100.0))
    assert info.value.code == "E_NO_AUDIO"


def test_short_audio_error(tmp_path):
    import numpy as np
    import soundfile as sf

    wav = tmp_path / "kort.wav"
    sf.write(str(wav), np.full(1000, 0.1, dtype=np.float32), 44100)
    with pytest.raises(AuritabError) as info:
        transcribe(wav, TranscribeOptions(tuning=STANDARD, bpm=100.0))
    assert info.value.code == "E_TOO_SHORT"


def test_cli_transcribe_ndjson_end_to_end(tmp_path, capsys):
    wav = tmp_path / "climelodie.wav"
    write_fixture(wav, MELODY, bpm=100.0)
    out_dir = tmp_path / "out"

    rc = main(
        [
            "transcribe",
            str(wav),
            "--out-dir",
            str(out_dir),
            "--bpm",
            "100",
            "--title",
            "CLI Melodie",
            "--progress",
            "ndjson",
        ]
    )
    assert rc == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert all("type" in line for line in lines)
    progress = [line for line in lines if line["type"] == "progress"]
    assert [line["stage"] for line in progress] == [
        "ingest",
        "transcribe",
        "clean",
        "rhythm",
        "fret",
        "assemble",
        "done",
    ]
    assert [line["pct"] for line in progress] == sorted(line["pct"] for line in progress)

    result = lines[-1]
    assert result["type"] == "result"
    assert result["schema"] == "auritab.score/1"
    assert result["title"] == "CLI Melodie"
    assert result["notes"] == 7
    assert result["events"] == 7
    assert result["tempo"] == 100.0
    assert result["tempo_estimated"] is False

    records = result["files"]
    score_path, xml_path, midi_path = (
        out_dir / name
        for name in (
            "climelodie.atab.json",
            "climelodie.musicxml",
            "climelodie.mid",
        )
    )
    assert records["json"] == str(score_path)
    assert score_path.exists() and xml_path.exists() and midi_path.exists()

    score = Score.load(score_path)
    assert score.n_notes == 7
    assert [n[2] for n in score_notes(score)] == [52, 55, 57, 59, 57, 55, 52]

    root = etree.fromstring(xml_path.read_bytes())
    xml_notes = root.findall(".//note[pitch]")
    # Een doorgebonden noot (bijv. 5 zestienden = kwart + zestiende) levert twee
    # MusicXML-note-elementen op; de tweede is een tie-stop.
    continuations = [n for n in xml_notes if any(t.get("type") == "stop" for t in n.findall("tie"))]
    assert len(xml_notes) - len(continuations) == 7
    assert all(n.find("notations/technical/fret") is not None for n in xml_notes)

    midi = mido.MidiFile(str(midi_path))
    note_ons = [m.note for m in midi.tracks[0] if m.type == "note_on"]
    assert sorted(note_ons) == sorted([52, 55, 57, 59, 57, 55, 52])
