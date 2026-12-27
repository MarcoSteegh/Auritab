import http.client
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]

from auritab import cli as cli_module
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
    assert args.profile == "default"


def test_parser_accepts_collapse_cluster_and_onset_assist_options():
    args = build_parser().parse_args(
        [
            "transcribe",
            "solo.wav",
            "--lead-selection",
            "collapse_cluster",
            "--onset-assist",
            "--onset-assist-selection",
            "highest_onset",
        ]
    )
    assert args.lead_selection == "collapse_cluster"
    assert args.onset_assist is True
    assert args.onset_assist_selection == "highest_onset"


def make_edit_score() -> Score:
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


def test_score_view_shows_supported_fields(tmp_path, capsys):
    score = make_edit_score()
    path = tmp_path / "in.atab.json"
    score.save(path)

    exit_code = main(["score", "view", str(path)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Indexering: maat/event/noot zijn 1-based" in out
    assert "Maat 1 (index 1/1):" in out
    assert "event 1: onset=0 duration=1 tie_start=false tie_stop=false noten=1" in out
    assert "noot 1: string=1 fret=1 midi=60 velocity=0.8 confidence=0.9" in out
    assert "event 2: onset=1 duration=2" in out
    assert "noot 2: string=2 fret=0 midi=55" in out


def test_score_edit_saves_new_file_and_keeps_original(tmp_path, capsys):
    score = make_edit_score()
    input_path = tmp_path / "in.atab.json"
    score.save(input_path)
    original_bytes = input_path.read_bytes()
    output_path = tmp_path / "out.atab.json"

    exit_code = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(output_path),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
        ]
    )

    assert exit_code == 0
    assert input_path.read_bytes() == original_bytes
    out = capsys.readouterr().out
    assert "Origineel ongewijzigd gelaten." in out
    changed = Score.load(output_path)
    note = changed.measures[0].beats[0].notes[0]
    assert note.fret == 3
    # string 1 = B-snaar (B3=59) in standaardstemming; capo 0 => 59+3
    assert note.midi == 62
    assert changed.measures[0].beats[1].notes[0].fret == 0


def test_score_edit_rejects_inconsistent_midi_without_writing(tmp_path, capsys):
    score = make_edit_score()
    input_path = tmp_path / "in.atab.json"
    score.save(input_path)
    original_bytes = input_path.read_bytes()
    output_path = tmp_path / "out.atab.json"

    exit_code = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(output_path),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
            "--set",
            "midi=99",
        ]
    )

    assert exit_code == EXIT_CODES["E_ARG"]
    err = capsys.readouterr().err
    assert "Inconsistente noot" in err
    assert "verwacht midi 62" in err
    assert not output_path.exists()
    assert input_path.read_bytes() == original_bytes


def test_score_edit_rejects_same_path_and_existing_output(tmp_path, capsys):
    score = make_edit_score()
    input_path = tmp_path / "in.atab.json"
    score.save(input_path)
    original_bytes = input_path.read_bytes()

    same_exit = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(input_path),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
        ]
    )
    assert same_exit == EXIT_CODES["E_ARG"]
    same_err = capsys.readouterr().err
    assert "Uitvoerpad mag niet hetzelfde zijn" in same_err
    assert input_path.read_bytes() == original_bytes

    existing_out = tmp_path / "out.atab.json"
    existing_out.write_text("bestaand", encoding="utf-8")
    exists_exit = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(existing_out),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
        ]
    )
    assert exists_exit == EXIT_CODES["E_ARG"]
    exists_err = capsys.readouterr().err
    assert "Uitvoerbestand bestaat al" in exists_err
    assert existing_out.read_text(encoding="utf-8") == "bestaand"
    assert input_path.read_bytes() == original_bytes


def test_score_edit_rejects_invalid_index_and_value(tmp_path, capsys):
    score = make_edit_score()
    input_path = tmp_path / "in.atab.json"
    score.save(input_path)
    original_bytes = input_path.read_bytes()

    bad_index = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(tmp_path / "out1.atab.json"),
            "--measure",
            "9",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
        ]
    )
    assert bad_index == EXIT_CODES["E_ARG"]
    assert "Maat 9 niet gevonden" in capsys.readouterr().err

    bad_value = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(tmp_path / "out2.atab.json"),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=99",
        ]
    )
    assert bad_value == EXIT_CODES["E_ARG"]
    assert "Fret moet tussen 0 en 24 liggen" in capsys.readouterr().err
    assert not (tmp_path / "out1.atab.json").exists()
    assert not (tmp_path / "out2.atab.json").exists()
    assert input_path.read_bytes() == original_bytes


def test_edited_score_can_be_exported_to_musicxml(tmp_path, capsys):
    score = make_edit_score()
    input_path = tmp_path / "in.atab.json"
    score.save(input_path)
    edited_path = tmp_path / "edited.atab.json"

    exit_code = main(
        [
            "score",
            "edit",
            str(input_path),
            "--out",
            str(edited_path),
            "--measure",
            "1",
            "--event",
            "1",
            "--note",
            "1",
            "--set",
            "fret=3",
        ]
    )
    assert exit_code == 0
    capsys.readouterr()

    xml_path = tmp_path / "edited.musicxml"
    export_code = main(["export", str(edited_path), "--format", "musicxml", "--out", str(xml_path)])
    assert export_code == 0
    capsys.readouterr()
    root = etree.parse(str(xml_path)).getroot()
    first_note = root.find(".//note")
    assert first_note is not None
    assert first_note.findtext("notations/technical/fret") == "3"
    assert first_note.findtext("pitch/step") == "D"
    assert first_note.findtext("pitch/octave") == "4"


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


def test_separate_without_optional_extra_reports_missing_dependency(tmp_path, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "demucs", None)
    monkeypatch.setitem(sys.modules, "demucs.api", None)
    audio = tmp_path / "leeg.wav"
    audio.write_bytes(b"")
    rc = main(["transcribe", str(audio), "--separate", "--progress", "ndjson"])
    assert rc == 3
    messages = ndjson_lines(capsys.readouterr().out)
    assert messages[-1]["type"] == "error"
    assert messages[-1]["code"] == "E_MODEL"
    assert "separation" in messages[-1]["message"]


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


def _score_payload() -> dict:
    return {
        "schema": "auritab.score/1",
        "meta": {
            "title": "Preview <Test>",
            "source": "synthetic://preview",
            "generator": "test",
            "created": "2026-01-01T00:00:00Z",
        },
        "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
        "tuning_name": "standard_e",
        "capo": 0,
        "tempo": 120.0,
        "time_signature": [4, 4],
        "measures": [
            {
                "index": 0,
                "beats": [
                    {
                        "onset": 0.0,
                        "duration": 1.0,
                        "notes": [
                            {
                                "string": 0,
                                "fret": 0,
                                "midi": 64,
                                "velocity": 0.8,
                                "confidence": 0.9,
                            },
                            {
                                "string": 5,
                                "fret": 0,
                                "midi": 40,
                                "velocity": 0.7,
                                "confidence": 0.8,
                            },
                        ],
                    },
                    {
                        "onset": 1.0,
                        "duration": 1.0,
                        "notes": [
                            {
                                "string": 1,
                                "fret": 1,
                                "midi": 60,
                                "velocity": 0.8,
                                "confidence": 0.9,
                            }
                        ],
                    },
                ],
            },
            {
                "index": 1,
                "beats": [
                    {
                        "onset": 0.0,
                        "duration": 2.0,
                        "notes": [
                            {
                                "string": 2,
                                "fret": 3,
                                "midi": 58,
                                "velocity": 0.8,
                                "confidence": 0.9,
                            }
                        ],
                    }
                ],
            },
        ],
    }


def _write_score(path: Path, payload: dict | None = None) -> Path:
    payload = payload or _score_payload()
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _start_preview_server(score: Score, path: Path):
    # helper for local read-only preview tests
    payload = cli_module._preview_payload(score, path)
    server = cli_module._ScorePreviewServer(payload)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _http_request(port: int, method: str, target: str, headers: dict[str, str] | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    conn.request(method, target, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read()
    headers_out = dict(resp.getheaders())
    conn.close()
    return resp.status, headers_out, body


def test_score_preview_payload_is_readonly_and_uses_1based_indexes(tmp_path):
    score_path = _write_score(tmp_path / "preview.atab.json")
    before = score_path.read_bytes()
    score = Score.load(score_path)
    payload = cli_module._preview_payload(score, score_path)

    assert payload["schema"] == "auritab.score-preview/1"
    assert payload["n_measures"] == 2
    assert payload["measures"][0]["index"] == 1
    assert payload["measures"][0]["events"][0]["event_index"] == 1
    assert payload["measures"][0]["events"][0]["notes"][0]["note_index"] == 1
    assert payload["measures"][0]["events"][0]["notes"][0]["string"] == 0
    assert payload["tuning_high_to_low"][0] == "E4"
    assert score_path.read_bytes() == before

    html_text = cli_module._render_score_preview_html(payload)
    assert "alleen-lezen" in html_text.lower()
    assert "1-based" in html_text
    assert "string 0" in html_text
    assert "kwartnoten" in html_text
    assert "bends" in html_text.lower()
    assert "impliciete partij" in html_text.lower()
    assert "één" in html_text
    assert "<script src=" not in html_text.lower()
    assert "http://" not in html_text.lower()
    assert "https://" not in html_text.lower()
    assert "Preview <Test>" not in html_text
    assert "Preview \\u003cTest>" in html_text
    assert "__DATA__" not in html_text


def test_score_preview_server_binds_loopback_and_serves_readonly(tmp_path):
    score_path = _write_score(tmp_path / "preview.atab.json")
    score = Score.load(score_path)
    server, _thread = _start_preview_server(score, score_path)
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert server.server_address[1] > 0

        host = {"Host": f"127.0.0.1:{server.server_port}"}
        status, _headers, body = _http_request(server.server_port, "GET", "/", host)
        assert status == 200
        text = body.decode("utf-8")
        assert "Auritab score preview" in text
        assert "kwartnoten" in text

        status, _h, body = _http_request(server.server_port, "GET", "/api/score", host)
        assert status == 200
        data = json.loads(body.decode("utf-8"))
        assert data["measures"][1]["index"] == 2
        assert data["measures"][1]["events"][0]["event_index"] == 1

        status, _h, _b = _http_request(server.server_port, "GET", "/api/score", {"Host": "evil.example"})
        assert status == 403
    finally:
        server.shutdown()
        server.server_close()


def test_score_preview_server_rejects_mutation_and_unknown_routes(tmp_path):
    score_path = _write_score(tmp_path / "preview.atab.json")
    score = Score.load(score_path)
    server, _thread = _start_preview_server(score, score_path)
    try:
        host = {"Host": f"127.0.0.1:{server.server_port}"}
        for method in ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"]:
            status, _h, _b = _http_request(server.server_port, method, "/", host)
            assert status == 405
        for target in ["/edit", "/save", "/api/save", "/../../x", "/%2e%2e/etc/passwd"]:
            status, _h, _b = _http_request(server.server_port, "GET", target, host)
            assert status == 404
        # geen query-parameters/padselectie: exacte route-only
        status, _h, _b = _http_request(server.server_port, "GET", "/api/score?path=C:/Windows/win.ini", host)
        assert status == 404
        status, _h, _b = _http_request(server.server_port, "GET", "/?file=C:/Windows/win.ini", host)
        assert status == 404
        status, _h, _b = _http_request(server.server_port, "GET", "/favicon.ico", host)
        assert status == 204
    finally:
        server.shutdown()
        server.server_close()


def test_score_preview_cli_rejects_invalid_score_before_server(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.atab.json"
    bad.write_text("{", encoding="utf-8")

    called = {"serve": False}

    def boom(self):
        called["serve"] = True
        raise AssertionError("server must not start for invalid score")

    monkeypatch.setattr(cli_module._ScorePreviewServer, "serve_forever", boom)
    rc = main(["score", "preview", str(bad), "--no-open"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "E_SCORE" in err
    assert called["serve"] is False


def test_score_preview_cli_starts_server_for_valid_score_without_open(tmp_path, monkeypatch, capsys):
    score_path = _write_score(tmp_path / "preview.atab.json")
    before = score_path.read_bytes()
    observed: dict[str, Any] = {}

    def fake_serve(self):
        observed["host"] = self.server_address[0]
        observed["port"] = self.server_address[1]
        observed["page"] = self.page_bytes
        observed["payload"] = self.payload_bytes
        raise KeyboardInterrupt()

    opened: list[str] = []
    monkeypatch.setattr(cli_module._ScorePreviewServer, "serve_forever", fake_serve)
    monkeypatch.setattr(cli_module.webbrowser, "open", lambda url: opened.append(url) or True)

    rc = main(["score", "preview", str(score_path), "--no-open"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Score preview: http://127.0.0.1:" in out
    assert "Alleen-lezen preview" in out
    assert observed["host"] == "127.0.0.1"
    assert isinstance(observed["port"], int) and observed["port"] > 0
    assert b"Auritab score preview" in observed["page"]
    payload = json.loads(observed["payload"].decode("utf-8"))
    assert payload["measures"][0]["index"] == 1
    assert opened == []
    assert score_path.read_bytes() == before


def _tab_score_payload() -> dict:
    """Synthetische 4-snarige score met akkoord en dichte onsets op dezelfde snaar."""
    return {
        "schema": "auritab.score/1",
        "meta": {
            "title": "Preview TAB <4 snaren>",
            "source": "synthetic://tab-preview",
            "generator": "test",
            "created": "2026-01-01T00:00:00Z",
        },
        "tuning": ["B2", "E3", "A3", "D4"],
        "tuning_name": "Custom",
        "capo": 0,
        "tempo": 96.0,
        "time_signature": [3, 4],
        "measures": [
            {
                "index": 0,
                "beats": [
                    {
                        "onset": 0.0,
                        "duration": 0.04,
                        "notes": [
                            {"string": 0, "fret": 2, "midi": 64, "velocity": 0.8, "confidence": 0.7},
                            {"string": 3, "fret": 0, "midi": 47, "velocity": 0.7, "confidence": 0.6},
                        ],
                    },
                    {
                        "onset": 0.05,
                        "duration": 0.04,
                        "notes": [
                            {"string": 0, "fret": 5, "midi": 67, "velocity": 0.75, "confidence": 0.65},
                        ],
                    },
                    {
                        "onset": 2.0,
                        "duration": 1.0,
                        "notes": [
                            {"string": 0, "fret": 0, "midi": 62, "velocity": 0.8, "confidence": 0.9},
                            {"string": 1, "fret": 2, "midi": 58, "velocity": 0.78, "confidence": 0.85},
                            {"string": 2, "fret": 4, "midi": 57, "velocity": 0.76, "confidence": 0.8},
                            {"string": 3, "fret": 5, "midi": 52, "velocity": 0.74, "confidence": 0.75},
                        ],
                    },
                ],
            },
            {
                "index": 1,
                "beats": [
                    {
                        "onset": 1.0,
                        "duration": 1.0,
                        "notes": [
                            {"string": 2, "fret": 7, "midi": 60, "velocity": 0.8, "confidence": 0.88},
                        ],
                    }
                ],
            },
        ],
    }


def test_score_preview_tab_derives_strings_tuning_and_pitches(tmp_path):
    score_path = _write_score(tmp_path / "tab.atab.json", _tab_score_payload())
    score = Score.load(score_path)
    payload = cli_module._preview_payload(score, score_path)

    assert payload["n_strings"] == 4
    assert payload["tuning_low_to_high"] == ["B2", "E3", "A3", "D4"]
    assert payload["tuning_high_to_low"] == ["D4", "A3", "E3", "B2"]
    assert payload["beats_per_measure"] == 3.0
    assert payload["time_signature"] == [3, 4]
    first_event = payload["measures"][0]["events"][0]
    assert [(n["string"], n["fret"], n["pitch_name"]) for n in first_event["notes"]] == [
        (0, 2, "E4"),
        (3, 0, "B2"),
    ]
    assert payload["measures"][0]["events"][2]["onset"] == 2.0
    assert payload["measures"][0]["events"][2]["notes"][0]["note_index"] == 1
    assert payload["measures"][0]["events"][2]["notes"][3]["note_index"] == 4
    assert payload["measures"][1]["index"] == 2

    html_text = cli_module._render_score_preview_html(payload)
    assert "Alleen bekijken" in html_text
    assert "Content-Security-Policy" in html_text
    assert "<table" not in html_text.lower()
    assert "disabled>" not in html_text.lower()
    assert "Technische details" in html_text
    assert "geen gekalibreerde zekerheid" in html_text
    # Visuele TAB wordt uit de geladen score afgeleid, niet voor 6 snaren hardcoded.
    assert "DATA.n_strings" in html_text
    assert "DATA.tuning_high_to_low.forEach" in html_text
    assert 'id="measureStack"' in html_text
    assert "renderSystem(" in html_text
    assert "renderLabels(" in html_text
    assert "note-btn" in html_text
    assert "onset-line" in html_text
    assert "shift-link" in html_text
    assert "Preview TAB \\u003c4 snaren>" in html_text
    assert "Preview TAB <4 snaren>" not in html_text
    assert "http://" not in html_text.lower()
    assert "https://" not in html_text.lower()

    server, _thread = _start_preview_server(score, score_path)
    try:
        status, _h, body = _http_request(
            server.server_port, "GET", "/", {"Host": f"127.0.0.1:{server.server_port}"}
        )
        assert status == 200
        assert "Preview TAB \\u003c4 snaren>" in body.decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()


def test_score_preview_tab_keeps_all_notes_visible_without_changing_onsets(tmp_path):
    payload_dict = _tab_score_payload()
    score_path = _write_score(tmp_path / "dense.atab.json", payload_dict)
    score = Score.load(score_path)
    payload = cli_module._preview_payload(score, score_path)
    events = payload["measures"][0]["events"]

    assert [e["onset"] for e in events] == [0.0, 0.05, 2.0]
    assert [len(e["notes"]) for e in events] == [2, 1, 4]
    assert sum(len(e["notes"]) for e in payload["measures"][0]["events"]) == 7
    assert [(n["string"], n["fret"]) for n in events[0]["notes"]] == [(0, 2), (3, 0)]
    assert [(n["string"], n["fret"]) for n in events[2]["notes"]] == [(0, 0), (1, 2), (2, 4), (3, 5)]

    html_text = cli_module._render_score_preview_html(payload)
    # Elke noot krijgt een eigen klikbaar element; uitwijken gebeurt alleen naar rechts
    # met een zichtbare verbindingslijn naar de exacte onset-lijn en een data-onset-attribuut.
    assert "items.push({" in html_text
    assert "data-onset" in html_text
    assert "rowItems[i].x = Math.max(rowItems[i].x, rowItems[i - 1].x + NOTE_MIN_GAP);" in html_text
    assert "it.x - it.exactX > 2" in html_text
    assert "it.x -=" not in html_text
    assert "availableWidth()" in html_text


def _large_score_payload(n_measures: int = 40) -> dict:
    """Synthetische score met veel maten, akkoorden en dichte onsets."""
    measures = []
    for idx in range(n_measures):
        beats = [
            {
                "onset": 0.0,
                "duration": 0.04,
                "notes": [
                    {"string": 0, "fret": idx % 5, "midi": 64 + idx % 5, "velocity": 0.8, "confidence": 0.9},
                    {"string": 5, "fret": 0, "midi": 40, "velocity": 0.7, "confidence": 0.8},
                ],
            },
            {
                "onset": 0.05,
                "duration": 0.5,
                "notes": [
                    {
                        "string": 0,
                        "fret": (idx + 3) % 8,
                        "midi": 64 + (idx + 3) % 8,
                        "velocity": 0.75,
                        "confidence": 0.85,
                    },
                ],
            },
            {
                "onset": 2.0,
                "duration": 1.0,
                "notes": [
                    {"string": 2, "fret": 0, "midi": 55, "velocity": 0.72, "confidence": 0.8},
                    {"string": 3, "fret": 2, "midi": 52, "velocity": 0.7, "confidence": 0.78},
                ],
            },
        ]
        measures.append({"index": idx, "beats": beats})
    return {
        "schema": "auritab.score/1",
        "meta": {
            "title": "Preview 40 maten",
            "source": "synthetic://large-preview",
            "generator": "test",
            "created": "2026-01-01T00:00:00Z",
        },
        "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
        "tuning_name": "standard_e",
        "capo": 0,
        "tempo": 120.0,
        "time_signature": [4, 4],
        "measures": measures,
    }


def test_score_preview_measure_range_options_with_40_measure_score(tmp_path):
    from auritab.model.score import validate_score

    score_path = _write_score(tmp_path / "large.atab.json", _large_score_payload(40))
    score = Score.load(score_path)
    validate_score(score)
    payload = cli_module._preview_payload(score, score_path)

    assert payload["n_measures"] == 40
    assert payload["measures"][0]["index"] == 1
    assert payload["measures"][39]["index"] == 40
    assert [m["event_count"] for m in payload["measures"]] == [3] * 40
    assert payload["measures"][39]["events"][0]["notes"][0]["note_index"] == 1
    assert payload["measures"][39]["events"][0]["notes"][1]["note_index"] == 2

    html_text = cli_module._render_score_preview_html(payload)
    for value in ("8", "16", "24", "32", "40", "0"):
        assert f'<option value="{value}">' in html_text
    assert "Alle maten" in html_text
    assert "Zichtbare maten" in html_text
    assert "Maatafstand" in html_text
    assert 'id="rangeSelect"' in html_text
    assert 'id="spacingRange"' in html_text
    assert 'id="rangeInfo"' in html_text
    assert "range: 8" in html_text
    assert "measure-end-line" in html_text
    assert "measure-stack" in html_text
    assert "geen audio-synchronisatie en geen" in html_text
    assert "volledige ritmenotatie" in html_text
    assert "scrollIntoView" not in html_text
    assert "window.scrollTo" not in html_text
    assert html_text.count("scrollTop =") == 2

    server, _thread = _start_preview_server(score, score_path)
    try:
        host = {"Host": f"127.0.0.1:{server.server_port}"}
        status, _h, body = _http_request(server.server_port, "GET", "/", host)
        assert status == 200
        assert "Preview 40 maten" in body.decode("utf-8")
        status, _h, body = _http_request(server.server_port, "GET", "/api/score", host)
        assert status == 200
        assert json.loads(body.decode("utf-8"))["n_measures"] == 40
        for method in ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"]:
            status, _h, _b = _http_request(server.server_port, method, "/", host)
            assert status == 405
        status, _h, _b = _http_request(server.server_port, "GET", "/api/save", host)
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()


def test_score_preview_range_adapts_to_short_score_and_keeps_selection_stable(tmp_path):
    short_path = _write_score(tmp_path / "short.atab.json", _score_payload())
    score = Score.load(short_path)
    payload = cli_module._preview_payload(score, short_path)
    html_text = cli_module._render_score_preview_html(payload)

    assert payload["n_measures"] == 2
    # Bij een korte score passen alle gekozen waarden (8..40 en "Alle maten") zich aan.
    assert "Math.min(state.range, DATA.measures.length)" in html_text
    assert "state.range === 0" in html_text
    assert "visibleCount()" in html_text
    assert "clampWindow(true)" in html_text
    assert "visibleIndexes()" in html_text
    # Alle maatnummers blijven selecteerbaar; selectie past het venster aan en
    # herstelt de scrollpositie, maar scrollt niet automatisch naar de selectie.
    assert "DATA.measures.forEach((_m, idx)" in html_text
    assert 'btn.setAttribute("aria-current", idx === state.measure' in html_text
    assert "data-measure-pick" in html_text
    assert "selectNote(measureIndex, it.eventIdx, it.noteIdx)" in html_text
    assert "state.windowStart !== before" in html_text
    assert "frame.scrollTop = scrollTop" in html_text


def test_score_preview_four_measures_per_system_layout_with_40_measure_score(tmp_path):
    """Vier opeenvolgende maten per TAB-systeem, met doorlopende snaarlijnen."""
    score_path = _write_score(tmp_path / "systems40.atab.json", _large_score_payload(40))
    score = Score.load(score_path)
    payload = cli_module._preview_payload(score, score_path)
    html_text = cli_module._render_score_preview_html(payload)

    assert payload["n_measures"] == 40
    assert "MEASURES_PER_SYSTEM = 4;" in html_text
    assert "indexes.slice(start, start + MEASURES_PER_SYSTEM)" in html_text
    assert "start += MEASURES_PER_SYSTEM" in html_text
    assert 'system.setAttribute("data-system"' in html_text
    assert 'system.setAttribute("data-measures"' in html_text
    assert 'slotHead.style.left = left + "px";' in html_text
    assert 'region.style.left = left + "px";' in html_text
    assert 'endLine.style.left = (left + measureWidth) + "px";' in html_text
    assert 'lanes.style.width = systemWidth + "px";' in html_text
    assert "Doorlopende snaarlijnen over de vier maten" in html_text
    assert "systemMeasureWidth(indexes)" in html_text
    assert "measure-region" in html_text
    assert "measure-slot" in html_text
    assert "system-lanes" in html_text
    assert "measure-end-line" in html_text
    # Geen reeks volledige-breedte maatregels of vier losse panelen.
    assert "measure-block" not in html_text
    assert "Elke maat heeft een eigen TAB-regel" not in html_text
    assert "Vier opeenvolgende maten staan op" in html_text
    # Zichtbaarheid, selectie en uitleg blijven behouden.
    assert "data-onset" in html_text
    assert "data-measure-pick" in html_text
    assert "selectNote(measureIndex, it.eventIdx, it.noteIdx)" in html_text
    assert "state.windowStart !== before" in html_text
    assert "frame.scrollTop = scrollTop" in html_text
    assert "geen audio-synchronisatie en geen" in html_text
    assert "volledige ritmenotatie" in html_text
    for value in ("8", "16", "24", "32", "40", "0"):
        assert f'<option value="{value}">' in html_text
    assert "prevBlock" in html_text and "nextBlock" in html_text
    assert "scrollIntoView" not in html_text
    assert "window.scrollTo" not in html_text


def test_score_preview_partial_last_system_stays_left_aligned(tmp_path):
    """Een laatste onvolledige rij (bijv. 2 van 4 maten) begint links in het systeem."""
    score_path = _write_score(tmp_path / "partial.atab.json", _large_score_payload(6))
    score = Score.load(score_path)
    payload = cli_module._preview_payload(score, score_path)
    html_text = cli_module._render_score_preview_html(payload)

    assert payload["n_measures"] == 6
    assert "const left = slot * measureWidth;" in html_text
    assert "for (let start = 0; start < indexes.length; start += MEASURES_PER_SYSTEM)" in html_text
    assert "Math.min(state.range, DATA.measures.length)" in html_text
