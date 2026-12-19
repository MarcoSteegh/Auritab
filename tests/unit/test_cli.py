import json

import pytest
from lxml import etree

from auritab.cli import EXIT_CODES, _parse_bpm, _parse_formats, _parse_time_signature, build_parser, main
from auritab.errors import AuritabError
from auritab.model.score import Event, Measure, Note, Score
from auritab.util.tuning import parse_tuning


def ndjson_lines(output: str) -> list[dict]:
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def test_parser_defaults():
    args = build_parser().parse_args(["transcribe", "solo.wav"])
    assert args.input == "solo.wav"
    assert args.tuning == "eadgbe"
    assert args.capo == 0
    assert args.bpm == "auto"
    assert args.time == "4/4"
    assert args.format == "json,musicxml,midi"
    assert args.progress is None
    assert args.separate is False


def test_parse_bpm():
    assert _parse_bpm("auto") is None
    assert _parse_bpm("None") is None
    assert _parse_bpm("128") == 128.0
    assert _parse_bpm(" 92.5 ") == 92.5
    for bad in ("snel", "0", "19", "401", "nan"):
        with pytest.raises(AuritabError) as info:
            _parse_bpm(bad)
        assert info.value.code == "E_ARG"


def test_parse_time_signature():
    assert _parse_time_signature("4/4") == (4, 4)
    assert _parse_time_signature(" 3 / 4 ") == (3, 4)
    assert _parse_time_signature("6/8") == (6, 8)
    for bad in ("4", "4/5", "0/4", "33/4", "x/y"):
        with pytest.raises(AuritabError) as info:
            _parse_time_signature(bad)
        assert info.value.code == "E_TIME"


def test_parse_formats():
    assert _parse_formats("json,musicxml,midi") == ["json", "musicxml", "midi"]
    assert _parse_formats(" MIDI ") == ["midi"]
    for bad in ("", "pdf", "json,wav"):
        with pytest.raises(AuritabError) as info:
            _parse_formats(bad)
        assert info.value.code == "E_ARG"


def test_exit_codes_match_contract():
    assert EXIT_CODES["E_INPUT"] == 2
    assert EXIT_CODES["E_TUNING"] == 2
    assert EXIT_CODES["E_FFMPEG"] == 3
    assert EXIT_CODES["E_MODEL"] == 3
    assert EXIT_CODES["E_NOT_IMPLEMENTED"] == 4


def test_ndjson_error_for_missing_input(tmp_path, capsys):
    rc = main(
        [
            "transcribe",
            str(tmp_path / "bestaat-niet.wav"),
            "--out-dir",
            str(tmp_path),
            "--progress",
            "ndjson",
        ]
    )
    assert rc == 2
    messages = ndjson_lines(capsys.readouterr().out)
    assert messages[-1]["type"] == "error"
    assert messages[-1]["code"] == "E_INPUT"


def test_ndjson_error_for_invalid_tuning(tmp_path, capsys):
    audio = tmp_path / "leeg.wav"
    audio.write_bytes(b"")
    rc = main(
        [
            "transcribe",
            str(audio),
            "--tuning",
            "onbekend",
            "--progress",
            "ndjson",
        ]
    )
    assert rc == 2
    messages = ndjson_lines(capsys.readouterr().out)
    assert messages[-1] == {
        "type": "error",
        "code": "E_TUNING",
        "message": messages[-1]["message"],
    }


def test_separate_is_not_implemented_yet(tmp_path, capsys):
    audio = tmp_path / "leeg.wav"
    audio.write_bytes(b"")
    rc = main(["transcribe", str(audio), "--separate", "--progress", "ndjson"])
    assert rc == 4
    messages = ndjson_lines(capsys.readouterr().out)
    assert messages[-1]["code"] == "E_NOT_IMPLEMENTED"


def test_invalid_capo_gives_arg_error(tmp_path, capsys):
    audio = tmp_path / "leeg.wav"
    audio.write_bytes(b"")
    rc = main(["transcribe", str(audio), "--capo", "30", "--progress", "ndjson"])
    assert rc == 2
    assert ndjson_lines(capsys.readouterr().out)[-1]["code"] == "E_ARG"


def test_error_without_ndjson_goes_to_stderr(tmp_path, capsys):
    rc = main(["transcribe", str(tmp_path / "weg.wav")])
    assert rc == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error[E_INPUT]" in captured.err


def make_score() -> Score:
    return Score(
        tuning=parse_tuning("eadgbe"),
        tempo=120.0,
        time_signature=(4, 4),
        title="Exporttest",
        source="bron.wav",
        measures=[
            Measure(
                index=0,
                beats=[Event(0.0, 1.0, [Note(string=0, fret=0, midi=64)], tie_start=True)],
            ),
            Measure(
                index=1,
                beats=[Event(0.0, 0.5, [Note(string=0, fret=0, midi=64)], tie_stop=True)],
            ),
        ],
    )


def test_export_command_musicxml_and_midi(tmp_path, capsys):
    score_path = tmp_path / "score.atab.json"
    make_score().save(score_path)

    xml_path = tmp_path / "out" / "score.musicxml"
    rc = main(["export", str(score_path), "--format", "musicxml", "--out", str(xml_path)])
    assert rc == 0
    assert "Geschreven" in capsys.readouterr().out
    root = etree.fromstring(xml_path.read_bytes())
    assert root.tag == "score-partwise"
    assert len(root.findall("part/measure")) == 2

    midi_path = tmp_path / "out" / "score.mid"
    rc = main(["export", str(score_path), "--format", "midi", "--out", str(midi_path)])
    assert rc == 0
    assert midi_path.exists() and midi_path.stat().st_size > 0
    assert midi_path.read_bytes()[:4] == b"MThd"


def test_export_command_rejects_invalid_score(tmp_path, capsys):
    bad = tmp_path / "stuk.atab.json"
    bad.write_text("{", encoding="utf-8")
    rc = main(["export", str(bad), "--format", "midi", "--out", str(tmp_path / "x.mid")])
    assert rc == 1
    assert "error[E_SCORE]" in capsys.readouterr().err

    rc = main(["export", str(tmp_path / "weg.json"), "--format", "midi", "--out", str(tmp_path / "x.mid")])
    assert rc == 2
    assert "error[E_INPUT]" in capsys.readouterr().err


def test_doctor_command(capsys):
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert "[OK  ] python" in out
    assert "[OK  ] ffmpeg" in out
    assert rc == 0
    assert "Omgeving in orde" in out
