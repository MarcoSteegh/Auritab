import http.client
import json
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest

from auritab import cli as cli_module
from auritab.cli import build_parser, main
from auritab.doctor import Check
from auritab.ui import server as server_module
from auritab.ui.jobs import (
    Job,
    JobManager,
    build_ablate_command,
    build_sweep_command,
    build_transcribe_command,
    validate_audio_filename,
    validate_experiment_kind,
    validate_experiment_reference_filename,
)
from auritab.ui.server import UiServer, _parse_transcribe_options, public_job

FAKE_JOB_SCRIPT = r"""
import json
import sys
import time
from pathlib import Path

input_path = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
workdir = Path(sys.argv[3])
mode = sys.argv[4]
out_dir.mkdir(parents=True, exist_ok=True)
workdir.mkdir(parents=True, exist_ok=True)


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False), flush=True)


emit({"type": "progress", "stage": "ingest", "pct": 0.1, "message": "Audio inlezen"})
if mode == "fail":
    emit({"type": "progress", "stage": "transcribe", "pct": 0.3, "message": "Model"})
    emit({"type": "error", "code": "E_MODEL", "message": "Model faalde <test>"})
    sys.exit(3)
if mode == "crash":
    print("Traceback: boom", file=sys.stderr, flush=True)
    sys.exit(2)
if mode == "sleep":
    emit({"type": "progress", "stage": "transcribe", "pct": 0.2, "message": "bezig"})
    for _ in range(600):
        time.sleep(0.1)
    sys.exit(0)

emit({"type": "progress", "stage": "transcribe", "pct": 0.6, "message": "Noten transcriberen"})
stem = input_path.stem
score = {
    "schema": "auritab.score/1",
    "meta": {
        "title": "UI Test",
        "source": str(input_path),
        "generator": "fake-test",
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
                        {"string": 0, "fret": 0, "midi": 64, "velocity": 0.8, "confidence": 0.9},
                        {"string": 5, "fret": 0, "midi": 40, "velocity": 0.7, "confidence": 0.8},
                    ],
                },
                {
                    "onset": 1.0,
                    "duration": 1.0,
                    "notes": [
                        {"string": 1, "fret": 1, "midi": 60, "velocity": 0.8, "confidence": 0.9}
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
                        {"string": 2, "fret": 3, "midi": 58, "velocity": 0.8, "confidence": 0.9}
                    ],
                }
            ],
        },
    ],
}
json_path = out_dir / f"{stem}.atab.json"
xml_path = out_dir / f"{stem}.musicxml"
midi_path = out_dir / f"{stem}.mid"
json_path.write_text(json.dumps(score), encoding="utf-8")
xml_path.write_text("<score-partwise/>", encoding="utf-8")
midi_path.write_bytes(b"MThd\x00\x00\x00\x06\x00\x01\x00\x01\x01\xe0")
diag = workdir / "diagnostics"
diag.mkdir(parents=True, exist_ok=True)


def _diag_event(candidate_id, onset_s, offset_s, midi_pitch):
    return {
        "candidate_id": candidate_id,
        "processed_onset_s": onset_s,
        "processed_offset_s": offset_s,
        "source_onset_s": onset_s,
        "source_offset_s": offset_s,
        "midi_pitch": midi_pitch,
        "model_amplitude": 0.5,
        "pitch_bend_cents": [0.0],
        "detection_source": "basic_pitch",
        "processing_stage": "detector",
        "parent_candidate_ids": [],
        "raw_onset_s": None,
        "raw_offset_s": None,
        "model_frame_onset_s": onset_s,
        "model_frame_offset_s": offset_s,
        "string": None,
        "fret": None,
    }


diag_events = [
    _diag_event("bp-0001", 0.0, 0.5, 64),
    _diag_event("bp-0002", 0.5, 1.0, 60),
    _diag_event("bp-0003", 1.0, 1.5, 55),
]
(diag / "raw_notes.json").write_text(json.dumps(diag_events), encoding="utf-8")
(diag / "cleaned_notes.json").write_text(json.dumps(diag_events), encoding="utf-8")
(diag / "quantized_notes.json").write_text(
    json.dumps(
        [
            {
                "onset_ticks": 0,
                "duration_ticks": 5,
                "onset_s": 0.0,
                "candidate_ids": ["bp-0001"],
                "events": [diag_events[0]],
            }
        ]
    ),
    encoding="utf-8",
)
(diag / "assigned_notes.json").write_text(
    json.dumps(
        [
            {
                "onset_ticks": 0,
                "duration_ticks": 5,
                "midi_pitch": 64,
                "string": None,
                "fret": None,
                "candidate_id": "bp-0001",
                "source_onset_s": 0.0,
                "source_offset_s": 0.5,
            }
        ]
    ),
    encoding="utf-8",
)
(diag / "run_metadata.json").write_text(
    json.dumps(
        {
            "schema": "auritab.diagnostics/1",
            "tempo_bpm": 120.0,
            "tempo_estimated": False,
            "parameters": {"tuning": "E2,A2,D3,G3,B3,E4", "profile": "default"},
        }
    ),
    encoding="utf-8",
)
(diag / "audio_metadata.json").write_text(
    json.dumps(
        {
            "decoded_sample_rate_hz": 22050,
            "decoded_channels": 1,
            "decoded_duration_s": 1.5,
        }
    ),
    encoding="utf-8",
)
(diag / "stage_summary.json").write_text(
    json.dumps(
        {
            "candidate_counts": {
                "raw": 3,
                "cleaned": 3,
                "clustered": 1,
                "quantized_groups": 1,
                "assigned_notes": 1,
            },
            "rejection_counts": {"outside_fretboard": 1},
        }
    ),
    encoding="utf-8",
)
with (diag / "event_history.jsonl").open("w", encoding="utf-8") as stream:
    stream.write(
        json.dumps(
            {
                "stage_name": "detector",
                "input_candidate_ids": [],
                "output_candidate_ids": ["bp-0001"],
                "action": "KEEP",
                "reason": None,
                "parameters": {"detection_source": "basic_pitch"},
            }
        )
        + "\n"
    )
    stream.write(
        json.dumps(
            {
                "stage_name": "fret",
                "input_candidate_ids": ["bp-x"],
                "output_candidate_ids": [],
                "action": "UNPLAYABLE",
                "reason": "outside_fretboard",
                "parameters": {},
            }
        )
        + "\n"
    )
(diag / "rejected_notes.csv").write_text(
    "candidate_id,stage_name,reason,midi_pitch,source_onset_s,source_offset_s\n"
    "bp-x,fret,outside_fretboard,99,2.0,2.5\n",
    encoding="utf-8",
)
emit({"type": "progress", "stage": "done", "pct": 1.0, "message": "Klaar"})
emit(
    {
        "type": "result",
        "schema": "auritab.score/1",
        "title": "UI Test",
        "notes": 4,
        "events": 3,
        "measures": 2,
        "tempo": 120.0,
        "tempo_estimated": False,
        "time_signature": [4, 4],
        "warnings": 1,
        "warning_messages": ["Let op <mix>"],
        "files": {"json": str(json_path), "musicxml": str(xml_path), "midi": str(midi_path)},
        "diagnostics": str(workdir / "diagnostics"),
    }
)
"""


def _fake_command_builder(tmp_path: Path, mode: str) -> Callable[..., list[str]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "fake_job.py"
    script.write_text(FAKE_JOB_SCRIPT, encoding="utf-8")

    def builder(
        _job_id: str,
        input_path: Path,
        out_dir: Path,
        workdir: Path,
        _options: dict[str, Any],
    ) -> list[str]:
        return [sys.executable, str(script), str(input_path), str(out_dir), str(workdir), mode]

    return builder


def _wait_until(predicate: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("voorwaarde niet binnen de timeout bereikt")


def _http_request(
    port: int,
    method: str,
    target: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, target, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        out_headers = {name.lower(): value for name, value in resp.getheaders()}
        return resp.status, out_headers, data
    finally:
        conn.close()


def _request_json(
    port: int,
    method: str,
    target: str,
    *,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], Any]:
    merged = dict(headers or {})
    if token is not None:
        merged["X-Auritab-Token"] = token
    status, out_headers, data = _http_request(port, method, target, headers=merged, body=body)
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = data
    return status, out_headers, payload


@contextmanager
def _running_server(
    tmp_path: Path,
    mode: str = "success",
    *,
    max_upload_bytes: int = 1024 * 1024,
) -> Iterator[UiServer]:
    server = UiServer(
        tmp_path / "runs",
        port=0,
        max_upload_bytes=max_upload_bytes,
        command_builder=_fake_command_builder(tmp_path, mode),
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.shutdown_jobs()
        server.server_close()
        thread.join(timeout=5)


def _host(server: UiServer) -> dict[str, str]:
    return {"Host": f"127.0.0.1:{server.server_port}"}


def _submit_job(
    server: UiServer,
    token: str,
    *,
    filename: str = "solo.mp3",
    body: bytes = b"RIFF-fake-audio",
    extra_query: dict[str, str] | None = None,
) -> tuple[int, Any]:
    query = {
        "filename": filename,
        "tuning": "eadgbe",
        "capo": "0",
        "bpm": "auto",
        "time": "4/4",
        "profile": "default",
        "separate": "0",
    }
    if extra_query:
        query.update(extra_query)
    status, _headers, payload = _request_json(
        server.server_port,
        "POST",
        "/api/transcribe?" + urlencode(query),
        token=token,
        body=body,
    )
    return status, payload


def _poll_done(server: UiServer, token: str, job_id: str) -> dict[str, Any]:
    state: dict[str, Any] = {}

    def finished() -> bool:
        _status, _headers, payload = _request_json(
            server.server_port, "GET", f"/api/jobs/{job_id}", token=token
        )
        if isinstance(payload, dict):
            state.update(payload)
            return payload.get("status") not in {"queued", "running"}
        return False

    _wait_until(finished)
    return state


def test_ui_parser_accepts_ui_options():
    args = build_parser().parse_args(["ui", "--port", "8765", "--no-open", "--runs-dir", "mijn-runs"])
    assert args.port == 8765
    assert args.no_open is True
    assert args.runs_dir == "mijn-runs"

    defaults = build_parser().parse_args(["ui"])
    assert defaults.port == 0
    assert defaults.no_open is False
    assert defaults.runs_dir is None


def test_validate_audio_filename_sanitizes_and_rejects():
    assert validate_audio_filename("C:\\tmp\\Mijn Solo (1).MP3") == "Mijn_Solo_1.mp3"
    assert validate_audio_filename("../../evil.wav") == "evil.wav"
    assert validate_audio_filename("demo.wav") == "demo.wav"
    for bad in ["", "   ", "notities.txt", "audio", "song.wav.exe"]:
        with pytest.raises(ValueError):
            validate_audio_filename(bad)


def test_build_transcribe_command_defaults_and_separate(tmp_path):
    input_path = tmp_path / "solo.mp3"
    out_dir = tmp_path / "out"
    workdir = tmp_path / "work"
    options = {
        "tuning": "eadgbe",
        "capo": 2,
        "bpm": "auto",
        "time": "4/4",
        "profile": "gypsy_jazz",
        "separate": False,
    }
    command = build_transcribe_command("job-id", input_path, out_dir, workdir, options)
    assert command[:4] == [sys.executable, "-m", "auritab", "transcribe"]
    assert command[4] == str(input_path)
    assert "--out-dir" in command and str(out_dir) in command
    assert "--workdir" in command and str(workdir) in command
    assert "--progress" in command and "ndjson" in command
    assert "--diagnostics" in command
    assert "--tuning=eadgbe" in command
    assert "--capo=2" in command
    assert "--bpm=auto" in command
    assert "--time=4/4" in command
    assert "--profile=gypsy_jazz" in command
    assert "--separate" not in command

    separated = build_transcribe_command(
        "job-id",
        input_path,
        out_dir,
        workdir,
        {**options, "separate": True},
    )
    assert separated[-1] == "--separate"


def test_parse_transcribe_options_valid_and_invalid():
    defaults = _parse_transcribe_options(parse_qs(""))
    assert defaults == {
        "tuning": "eadgbe",
        "capo": 0,
        "bpm": "auto",
        "time": "4/4",
        "profile": "default",
        "separate": False,
    }

    parsed = _parse_transcribe_options(
        parse_qs("tuning=dropd&capo=2&bpm=128.5&time=3/4&profile=gypsy_jazz&separate=on")
    )
    assert parsed == {
        "tuning": "dropd",
        "capo": 2,
        "bpm": "128.5",
        "time": "3/4",
        "profile": "gypsy_jazz",
        "separate": True,
    }

    spaced = _parse_transcribe_options(parse_qs("tuning=E2,A2,D3,G3,B3,E4&time=6 / 8&bpm=None"))
    assert spaced["tuning"] == "E2,A2,D3,G3,B3,E4"
    assert spaced["bpm"] == "auto"
    assert spaced["time"] == "6/8"

    invalid_queries = [
        "tuning=onbekend",
        "capo=25",
        "capo=abc",
        "bpm=10",
        "bpm=sneller",
        "time=4/5",
        "time=4-4",
        "profile=metal",
    ]
    for query in invalid_queries:
        with pytest.raises(ValueError):
            _parse_transcribe_options(parse_qs(query))


def _make_manager(tmp_path: Path, mode: str) -> JobManager:
    return JobManager(tmp_path / "runs", command_builder=_fake_command_builder(tmp_path, mode))


def _submit_direct(
    manager: JobManager,
    tmp_path: Path,
    *,
    filename: str = "solo.mp3",
    content: bytes = b"audio-bytes",
) -> Job:
    upload = tmp_path / f"upload-{time.time_ns()}.bin"
    upload.write_bytes(content)
    options = {
        "tuning": "eadgbe",
        "capo": 0,
        "bpm": "auto",
        "time": "4/4",
        "profile": "default",
        "separate": False,
    }
    return manager.submit_transcribe(filename, upload, options)


def test_job_manager_runs_job_and_parses_ndjson(tmp_path):
    manager = _make_manager(tmp_path, "success")
    try:
        job = _submit_direct(manager, tmp_path, filename="Mijn Solo.mp3", content=b"abc123")
        _wait_until(lambda: manager.get_job(job.id) is not None and job.status == "completed")
        assert job.status == "completed"
        assert job.pct == 1.0
        assert job.stage == "done"
        assert job.message == "Klaar."
        assert job.returncode == 0
        assert job.error is None
        assert job.result is not None
        assert job.result["type"] == "result"
        assert job.result["title"] == "UI Test"
        assert job.result["notes"] == 4
        assert job.result["warning_messages"] == ["Let op <mix>"]
        assert job.source_name == "Mijn_Solo.mp3"
        assert job.input_path.read_bytes() == b"abc123"
        assert (job.workdir.parent / "stderr.log").exists()
        progress_events = [event for event in job.events if event["type"] == "progress"]
        assert [event["stage"] for event in progress_events] == ["ingest", "transcribe", "done"]
        assert progress_events[-1]["pct"] == 1.0

        summary = public_job(job)
        assert summary["result"]["notes"] == 4
        assert summary["result"]["events"] == 3
        assert summary["result"]["measures"] == 2
        assert summary["result"]["tempo"] == 120.0
        assert summary["result"]["tempo_estimated"] is False
        assert summary["result"]["time_signature"] == [4, 4]
        assert summary["result"]["warnings"] == 1
        assert summary["result"]["warning_messages"] == ["Let op <mix>"]
        assert summary["result"]["files"] == ["json", "musicxml", "midi"]
        assert summary["result"]["has_diagnostics"] is True
        assert "stderr_tail" not in summary
        assert "command" not in summary
    finally:
        manager.close()


def test_job_manager_reports_cli_error_and_crash(tmp_path):
    failing = _make_manager(tmp_path / "fail", "fail")
    try:
        job = _submit_direct(failing, tmp_path, filename="solo.mp3")
        _wait_until(lambda: job.status == "failed")
        assert job.error == {"code": "E_MODEL", "message": "Model faalde <test>"}
        assert job.returncode == 3
        assert job.result is None
        summary = public_job(job)
        assert summary["result"] is None
        assert summary["error"]["code"] == "E_MODEL"
    finally:
        failing.close()

    crashing = _make_manager(tmp_path / "crash", "crash")
    try:
        job = _submit_direct(crashing, tmp_path, filename="solo.wav")
        _wait_until(lambda: job.status == "failed")
        assert job.error is not None
        assert job.error["code"] == "E_UI"
        assert "exitcode 2" in job.error["message"]
        assert "Traceback: boom" in job.error["message"]
        assert job.returncode == 2
    finally:
        crashing.close()


def test_job_manager_cancels_running_and_queued_jobs(tmp_path):
    manager = _make_manager(tmp_path, "sleep")
    try:
        running = _submit_direct(manager, tmp_path, filename="eerste.wav")
        _wait_until(lambda: running.status == "running" and running.process is not None)
        queued = _submit_direct(manager, tmp_path, filename="tweede.wav")
        assert queued.status == "queued"

        cancelled_queued = manager.cancel_job(queued.id)
        assert cancelled_queued is not None
        assert cancelled_queued.status == "cancelled"
        assert cancelled_queued.finished_at is not None

        cancelled_running = manager.cancel_job(running.id)
        assert cancelled_running is not None
        assert cancelled_running.status == "cancelled"
        _wait_until(lambda: running.finished_at is not None)
        assert running.status == "cancelled"
        assert running.message == "Geannuleerd."
        assert running.error is None
        assert running.returncode is not None
    finally:
        manager.close()


def test_job_manager_missing_job_and_plain_output(tmp_path):
    manager = _make_manager(tmp_path, "success")
    try:
        assert manager.cancel_job("000000000000") is None
        job = _submit_direct(manager, tmp_path, filename="solo.mp3")
        manager._consume_line(job, "plain text regel")
        log_events = [event for event in job.events if event["type"] == "log"]
        assert log_events[-1]["message"] == "plain text regel"
        _wait_until(lambda: job.status == "completed")
    finally:
        manager.close()


def test_ui_server_readonly_index_status_and_access_control(tmp_path, monkeypatch):
    checks = [
        Check("python", True, "3.11"),
        Check("torch", True, "niet geinstalleerd (optioneel)", critical=False),
    ]
    monkeypatch.setattr(server_module, "run_doctor", lambda: (False, checks))

    with _running_server(tmp_path) as server:
        port = server.server_port
        assert server.server_address[0] == "127.0.0.1"
        assert port > 0

        status, headers, body = _http_request(port, "GET", "/")
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        assert headers["cache-control"] == "no-store"
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "frame-src 'self'" in headers["content-security-policy"]
        page = body.decode("utf-8")
        assert "Auritab - Lokale werkbank" in page
        assert "__AURITAB_TOKEN__" not in page
        assert f'content="{server.token}"' in page
        assert "OxiTab" in page

        status, headers, body = _http_request(port, "GET", "/static/app.js")
        assert status == 200
        assert headers["content-type"].startswith("text/javascript")
        assert "default-src 'none'" in headers["content-security-policy"]
        assert b"/api/transcribe" in body
        status, headers, _body = _http_request(port, "GET", "/static/style.css")
        assert status == 200
        assert headers["content-type"].startswith("text/css")
        status, _headers, _body = _http_request(port, "GET", "/favicon.ico")
        assert status == 204
        for target in [
            "/static/index.html",
            "/static/../cli.py",
            "/edit",
            "/api/edit",
            "/api/jobs/000000000000/unknown",
        ]:
            status, _headers, _body = _http_request(port, "GET", target, headers=_host(server))
            assert status in {403, 404}

        status, _headers, _body = _http_request(port, "GET", "/", headers={"Host": "evil.example"})
        assert status == 403
        status, _headers, _body = _http_request(
            port,
            "GET",
            "/api/status",
            headers={"Host": "evil.example", "X-Auritab-Token": server.token},
        )
        assert status == 403

        status, _headers, _body = _http_request(port, "GET", "/api/status", headers=_host(server))
        assert status == 403
        status, _headers, _body = _http_request(
            port,
            "GET",
            "/api/status",
            headers={**_host(server), "X-Auritab-Token": "fout"},
        )
        assert status == 403

        status, _headers, payload = _request_json(port, "GET", "/api/status", token=server.token)
        assert status == 200
        assert payload["name"] == "auritab"
        assert payload["editor_enabled"] is False
        assert payload["capabilities"]["transcribe"] is True
        assert payload["capabilities"]["preview"] is True
        assert payload["capabilities"]["doctor"] is True
        assert payload["capabilities"]["diagnostics"] is True
        assert isinstance(payload["capabilities"]["eval"], bool)
        assert set(payload["capabilities"]["eval_missing_dependencies"]) <= {"scipy"}
        assert isinstance(payload["capabilities"]["separation"], bool)
        assert isinstance(payload["capabilities"]["separation_missing_dependencies"], list)
        assert set(payload["capabilities"]["separation_missing_dependencies"]) <= {"torch", "demucs"}
        assert payload["max_upload_bytes"] == 1024 * 1024
        assert payload["max_eval_upload_bytes"] == 5 * 1024 * 1024
        assert ".wav" in payload["allowed_extensions"]
        assert ".mp3" in payload["allowed_extensions"]

        status, _headers, payload = _request_json(port, "GET", f"/api/status?token={server.token}")
        assert status == 200
        assert payload["editor_enabled"] is False

        status, _headers, payload = _request_json(port, "GET", "/api/doctor", token=server.token)
        assert status == 200
        assert payload["ok"] is False
        assert payload["checks"] == [
            {"name": "python", "ok": True, "critical": True, "detail": "3.11"},
            {
                "name": "torch",
                "ok": True,
                "critical": False,
                "detail": "niet geinstalleerd (optioneel)",
            },
        ]

        status, _headers, payload = _request_json(port, "GET", "/api/jobs", token=server.token)
        assert status == 200
        assert payload == {"jobs": []}

        for method in ["PUT", "PATCH", "OPTIONS", "HEAD"]:
            status, _headers, _body = _http_request(port, method, "/api/jobs")
            assert status == 405
        for path in ["/api/edit", "/api/save", "/api/jobs/score"]:
            status, _headers, _payload = _request_json(port, "POST", path, token=server.token, body=b"{}")
            assert status == 404
        status, _headers, _body = _http_request(
            port,
            "DELETE",
            "/api/jobs/000000000000",
            headers={**_host(server), "X-Auritab-Token": server.token},
        )
        assert status == 404


def test_ui_server_transcribe_preview_downloads_and_cancel_completed(tmp_path):
    with _running_server(tmp_path) as server:
        port = server.server_port
        token = server.token

        status, job = _submit_job(
            server,
            token,
            filename="../../My Solo (live).MP3",
            body=b"RIFF-fake-audio-bytes",
            extra_query={
                "tuning": "dropd",
                "capo": "2",
                "bpm": "128",
                "time": "3/4",
                "profile": "gypsy_jazz",
                "separate": "0",
            },
        )
        assert status == 202
        job_id = job["id"]
        assert len(job_id) == 12
        assert job["source_name"] == "My_Solo_live.mp3"
        assert job["status"] in {"queued", "running", "completed"}
        assert job["result"] is None

        status, _headers, _payload = _request_json(port, "GET", f"/api/jobs/{job_id}", token="fout")
        assert status == 403

        done = _poll_done(server, token, job_id)
        assert done["status"] == "completed"
        assert done["pct"] == 1.0
        assert done["stage"] == "done"
        assert done["error"] is None
        assert done["result"]["title"] == "UI Test"
        assert done["result"]["notes"] == 4
        assert done["result"]["events"] == 3
        assert done["result"]["measures"] == 2
        assert done["result"]["tempo"] == 120.0
        assert done["result"]["tempo_estimated"] is False
        assert done["result"]["time_signature"] == [4, 4]
        assert done["result"]["warnings"] == 1
        assert done["result"]["warning_messages"] == ["Let op <mix>"]
        assert done["result"]["files"] == ["json", "musicxml", "midi"]
        assert done["result"]["has_diagnostics"] is True
        stages = [event["stage"] for event in done["events"] if event["type"] == "progress"]
        assert stages == ["ingest", "transcribe", "done"]

        status, _headers, listing = _request_json(port, "GET", "/api/jobs", token=token)
        assert status == 200
        assert [item["id"] for item in listing["jobs"]] == [job_id]

        run_dir = server.runs_dir / job_id
        assert (run_dir / "input" / "My_Solo_live.mp3").read_bytes() == b"RIFF-fake-audio-bytes"
        assert (run_dir / "stderr.log").exists()

        status, headers, body = _http_request(
            port, "GET", f"/api/jobs/{job_id}/preview", headers={**_host(server), "X-Auritab-Token": token}
        )
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        preview_html = body.decode("utf-8")
        assert "Auritab score preview" in preview_html
        assert "UI Test" in preview_html
        assert "alleen-lezen" in preview_html.lower()
        assert '<script src="http' not in preview_html.lower()

        status, _headers, _body = _http_request(
            port, "GET", f"/api/jobs/{job_id}/preview", headers=_host(server)
        )
        assert status == 403
        status, _headers, body = _http_request(
            port, "GET", f"/api/jobs/{job_id}/preview?token={token}", headers=_host(server)
        )
        assert status == 200
        assert "Auritab score preview" in body.decode("utf-8")

        kind_to_name = {
            "json": "My_Solo_live.atab.json",
            "musicxml": "My_Solo_live.musicxml",
            "midi": "My_Solo_live.mid",
        }
        kind_to_type = {
            "json": "application/json",
            "musicxml": "application/vnd.recordare.musicxml+xml",
            "midi": "audio/midi",
        }
        for kind, expected_name in kind_to_name.items():
            status, headers, body = _http_request(
                port,
                "GET",
                f"/api/jobs/{job_id}/download/{kind}",
                headers={**_host(server), "X-Auritab-Token": token},
            )
            assert status == 200
            assert headers["content-type"].startswith(kind_to_type[kind])
            assert headers["content-disposition"] == f'attachment; filename="{expected_name}"'
            assert body == (run_dir / "out" / expected_name).read_bytes()

        for target in [
            f"/api/jobs/{job_id}/download/pdf",
            "/api/jobs/000000000000/preview",
            "/api/jobs/000000000000/download/json",
        ]:
            status, _headers, _payload = _request_json(port, "GET", target, token=token)
            assert status == 404

        status, _headers, payload = _request_json(port, "DELETE", f"/api/jobs/{job_id}", token=token)
        assert status == 409
        assert "afgerond" in payload["error"]

        # Query-token fallback werkt ook voor POST.
        status, _headers, payload = _request_json(
            port,
            "POST",
            "/api/transcribe?" + urlencode({"filename": "tweede.wav", "token": token}),
            body=b"tweede-audio",
        )
        assert status == 202
        assert payload["source_name"] == "tweede.wav"
        _poll_done(server, token, payload["id"])


def test_ui_server_reports_failure_and_rejects_invalid_uploads(tmp_path):
    with _running_server(tmp_path, "fail", max_upload_bytes=16) as server:
        port = server.server_port
        token = server.token
        incoming = server.manager.incoming_dir

        status, payload = _submit_job(server, token="fout", body=b"abc")
        assert status == 403
        assert list(incoming.iterdir()) == []

        status, payload = _submit_job(server, token, filename="notities.txt")
        assert status == 400
        assert "Niet-ondersteund" in payload["error"]
        status, payload = _submit_job(server, token, filename="")
        assert status == 400
        status, payload = _submit_job(server, token, extra_query={"tuning": "onbekend"})
        assert status == 400
        assert "stemming" in payload["error"].lower()
        status, payload = _submit_job(server, token, extra_query={"capo": "25"})
        assert status == 400
        status, payload = _submit_job(server, token, extra_query={"bpm": "500"})
        assert status == 400
        status, payload = _submit_job(server, token, extra_query={"time": "4/5"})
        assert status == 400
        assert list(incoming.iterdir()) == []

        status, payload = _submit_job(server, token, body=b"")
        assert status == 400
        assert "Leeg" in payload["error"]

        # 413 en 411 via een rauwe socket: bij 413 sturen we bewust geen body mee,
        # zodat de server de grote upload niet hoeft te lezen voordat hij afwijst.
        def raw_post(extra_headers: str) -> bytes:
            request = (
                "POST /api/transcribe?filename=solo.wav HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"X-Auritab-Token: {token}\r\n"
                f"{extra_headers}"
                "Connection: close\r\n"
                "\r\n"
            )
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(request.encode("ascii"))
                chunks: list[bytes] = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            return b"".join(chunks)

        raw_response = raw_post("Content-Length: 17\r\n")
        assert b" 413 " in raw_response
        assert b"uploadlimiet" in raw_response
        assert list(incoming.iterdir()) == []

        raw_response = raw_post("")
        assert b" 411 " in raw_response
        assert b"Content-Length ontbreekt" in raw_response

        status, job = _submit_job(server, token, body=b"abcdefghij")
        assert status == 202
        done = _poll_done(server, token, job["id"])
        assert done["status"] == "failed"
        assert done["result"] is None
        assert done["error"] == {"code": "E_MODEL", "message": "Model faalde <test>"}
        assert done["message"] == "Model faalde <test>"

        status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job['id']}/preview", token=token)
        assert status == 409
        status, _headers, payload = _request_json(
            port, "GET", f"/api/jobs/{job['id']}/download/json", token=token
        )
        assert status == 409


def test_ui_server_cancel_running_job_over_http(tmp_path):
    with _running_server(tmp_path, "sleep") as server:
        port = server.server_port
        token = server.token
        status, job = _submit_job(server, token, filename="lang.wav")
        assert status == 202
        job_id = job["id"]

        state: dict[str, Any] = {}

        def is_running() -> bool:
            _status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}", token=token)
            state.update(payload)
            return payload["status"] == "running" and payload["stage"] == "transcribe"

        _wait_until(is_running)
        assert state["pct"] == 0.2

        status, _headers, payload = _request_json(port, "DELETE", f"/api/jobs/{job_id}", token=token)
        assert status == 200
        assert payload["status"] == "cancelled"

        def finished() -> bool:
            _status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}", token=token)
            state.update(payload)
            return payload["finished_at"] is not None

        _wait_until(finished)
        assert state["status"] == "cancelled"
        assert state["message"] == "Geannuleerd."
        assert state["error"] is None
        assert state["result"] is None

        status, _headers, payload = _request_json(port, "DELETE", f"/api/jobs/{job_id}", token=token)
        assert status == 409
        status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}/preview", token=token)
        assert status == 409


REFERENCE_CSV = b"onset_s,offset_s,midi_pitch\n0.0,0.5,64\n0.5,1.0,60\n1.0,1.5,55\n"


def test_ui_job_diagnostics_endpoint(tmp_path):
    with _running_server(tmp_path) as server:
        port = server.server_port
        token = server.token
        status, job = _submit_job(server, token, filename="solo.mp3", body=b"RIFF-fake-audio-bytes")
        assert status == 202
        job_id = job["id"]
        done = _poll_done(server, token, job_id)
        assert done["status"] == "completed"
        assert done["result"]["has_diagnostics"] is True

        status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}/diagnostics", token=token)
        assert status == 200
        assert payload["run_metadata"]["schema"] == "auritab.diagnostics/1"
        assert payload["stage_summary"]["candidate_counts"]["raw"] == 3
        assert payload["rejected_notes"]["total"] == 1
        assert payload["rejected_notes"]["rows"][0]["candidate_id"] == "bp-x"
        assert payload["history"]["total"] == 2
        assert payload["available_stages"] == [
            "raw_notes",
            "cleaned_notes",
            "quantized_notes",
            "assigned_notes",
        ]
        assert any(item["name"] == "rejected_notes.csv" for item in payload["artifacts"])

        status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}/diagnostics")
        assert status == 403

        status, _headers, payload = _request_json(
            port, "GET", "/api/jobs/000000000000/diagnostics", token=token
        )
        assert status == 404


def test_ui_job_eval_endpoint(tmp_path):
    pytest.importorskip("auritab.evaluation.metrics")
    with _running_server(tmp_path) as server:
        port = server.server_port
        token = server.token
        status, job = _submit_job(server, token, filename="solo.mp3", body=b"RIFF-fake-audio-bytes")
        assert status == 202
        job_id = job["id"]
        done = _poll_done(server, token, job_id)
        assert done["status"] == "completed"

        query = urlencode(
            {"stage": "assigned_notes", "onset_tolerance_ms": "10", "filename": "reference.csv"}
        )
        status, _headers, payload = _request_json(
            port, "POST", f"/api/jobs/{job_id}/eval?{query}", token=token, body=REFERENCE_CSV
        )
        assert status == 200
        assert payload["stage"] == "assigned_notes"
        assert payload["reference_filename"] == "reference.csv"
        assert payload["tolerances_ms"] == [10.0]
        report = payload["report"]
        assert report["reference_note_count"] == 3
        assert report["predicted_note_count"] == 1
        section = report["metrics_by_onset_tolerance_ms"]["10.0"]
        assert section["onset_only"]["true_positives"] == 1
        assert section["onset_only"]["false_negatives"] == 2
        assert section["onset_plus_pitch"]["true_positives"] == 1

        bad_queries = [
            urlencode({"stage": "unknown", "filename": "reference.csv"}),
            urlencode({"stage": "assigned_notes", "filename": "reference.txt"}),
            urlencode({"stage": "assigned_notes", "filename": "reference.csv", "onset_tolerance_ms": "abc"}),
            urlencode({"stage": "assigned_notes", "filename": "reference.csv", "onset_tolerance_ms": "600"}),
        ]
        for query in bad_queries:
            status, _headers, payload = _request_json(
                port, "POST", f"/api/jobs/{job_id}/eval?{query}", token=token, body=REFERENCE_CSV
            )
            assert status == 400, query
            assert "error" in payload

        status, _headers, payload = _request_json(
            port,
            "POST",
            f"/api/jobs/{job_id}/eval?{urlencode({'stage': 'assigned_notes', 'filename': 'reference.csv'})}",
            token=token,
            body=b"a,b\n1,2\n",
        )
        assert status == 400
        assert "Referentie-CSV" in payload["error"]

        status, _headers, payload = _request_json(
            port,
            "POST",
            f"/api/jobs/{job_id}/eval?{urlencode({'stage': 'assigned_notes', 'filename': 'reference.csv'})}",
            token=token,
            body=b"onset_s,offset_s,midi_pitch\n",
        )
        assert status == 400
        assert "geen noten" in payload["error"]

        # Geen Content-Length zonder body: raw socket verzoek.
        eval_target = f"/api/jobs/{job_id}/eval?" + urlencode(
            {"stage": "assigned_notes", "filename": "reference.csv"}
        )
        request = (
            f"POST {eval_target} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"X-Auritab-Token: {token}\r\n"
            "Connection: close\r\n"
            "\r\n"
        )
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(request.encode("ascii"))
            raw_response = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                raw_response += chunk
        assert b" 411 " in raw_response
        assert b"Content-Length" in raw_response


def test_ui_eval_endpoint_requires_completed_job(tmp_path):
    with _running_server(tmp_path, "sleep") as server:
        port = server.server_port
        token = server.token
        status, job = _submit_job(server, token, filename="lang.wav", body=b"abc")
        assert status == 202
        job_id = job["id"]

        def is_running() -> bool:
            job_state = server.manager.get_job(job_id)
            return job_state is not None and job_state.status == "running"

        _wait_until(is_running)
        status, _headers, _payload = _request_json(
            port, "GET", f"/api/jobs/{job_id}/diagnostics", token=token
        )
        assert status == 409
        query = urlencode({"stage": "assigned_notes", "filename": "reference.csv"})
        status, _headers, _payload = _request_json(
            port, "POST", f"/api/jobs/{job_id}/eval?{query}", token=token, body=REFERENCE_CSV
        )
        assert status == 409


def test_ui_cli_starts_server_and_reports_errors(tmp_path, monkeypatch, capsys):
    observed: dict[str, Any] = {}

    class FakeUiServer:
        def __init__(self, runs_dir, *, port=0, max_upload_bytes=0):
            observed["runs_dir"] = runs_dir
            observed["port_arg"] = port
            observed["max_upload_bytes"] = max_upload_bytes
            self.server_port = 43210

        def serve_forever(self):
            observed["served"] = True
            raise KeyboardInterrupt()

        def shutdown_jobs(self):
            observed["jobs_closed"] = True

        def server_close(self):
            observed["closed"] = True

    monkeypatch.setattr("auritab.ui.server.UiServer", FakeUiServer)
    opened: list[str] = []
    monkeypatch.setattr(cli_module.webbrowser, "open", lambda url: opened.append(url) or True)

    rc = main(["ui", "--port", "0", "--no-open", "--runs-dir", str(tmp_path / "runs")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Auritab UI: http://127.0.0.1:43210/" in out
    assert "geen editor" in out
    assert "UI gestopt." in out
    assert observed["runs_dir"] == tmp_path / "runs"
    assert observed["port_arg"] == 0
    assert observed["served"] is True
    assert observed["jobs_closed"] is True
    assert observed["closed"] is True
    assert opened == []

    # Zonder --no-open wordt de browser via een Timer geopend.
    def fake_timer(interval, function):
        observed["timer_interval"] = interval

        class _Timer:
            def start(self_inner):
                observed["timer_started"] = True
                function()

        return _Timer()

    monkeypatch.setattr(cli_module.threading, "Timer", fake_timer)
    rc = main(["ui", "--runs-dir", str(tmp_path / "runs")])
    capsys.readouterr()
    assert rc == 0
    assert observed["timer_started"] is True
    assert observed["timer_interval"] == 0.1
    assert opened == ["http://127.0.0.1:43210/"]

    rc = main(["ui", "--port", "70000"])
    err = capsys.readouterr().err
    assert rc == 2
    assert "E_ARG" in err
    assert "Poort" in err

    class FailingServer:
        def __init__(self, *_args, **_kwargs):
            raise OSError("adres in gebruik")

    monkeypatch.setattr("auritab.ui.server.UiServer", FailingServer)
    rc = main(["ui", "--no-open", "--runs-dir", str(tmp_path / "runs")])
    err = capsys.readouterr().err
    assert rc == 1
    assert "E_UI" in err
    assert "adres in gebruik" in err


def test_validate_experiment_kind_and_reference_filename():
    assert validate_experiment_kind("sweep") == "sweep"
    assert validate_experiment_kind("ablate") == "ablate"
    with pytest.raises(ValueError):
        validate_experiment_kind("nope")
    assert validate_experiment_reference_filename("ref.csv", "sweep") == "ref.csv"
    assert validate_experiment_reference_filename("dir/ref.json", "ablate") == "ref.json"
    with pytest.raises(ValueError):
        validate_experiment_reference_filename("ref.txt", "sweep")
    with pytest.raises(ValueError):
        validate_experiment_reference_filename("ref.json", "sweep")


def test_build_sweep_command_defaults_and_options(tmp_path):
    input_path = tmp_path / "a.wav"
    out_dir = tmp_path / "out"
    workdir = tmp_path / "work"
    reference = tmp_path / "ref.csv"
    options = {"reference_path": reference, "config": None, "no_cache": False, "no_interactions": False}
    command = build_sweep_command("job", input_path, out_dir, workdir, options)
    assert command == [
        sys.executable,
        "-m",
        "auritab",
        "sweep",
        "--audio",
        str(input_path),
        "--reference",
        str(reference),
        "--output",
        str(out_dir / "sweep.json"),
    ]
    options = {
        "reference_path": reference,
        "config": tmp_path / "cfg.json",
        "no_cache": True,
        "no_interactions": True,
    }
    command = build_sweep_command("job", input_path, out_dir, workdir, options)
    assert "--config" in command
    assert str(tmp_path / "cfg.json") in command
    assert "--no-cache" in command
    assert "--no-interactions" in command


def test_build_ablate_command_defaults_and_options(tmp_path):
    input_path = tmp_path / "a.wav"
    out_dir = tmp_path / "out"
    workdir = tmp_path / "work"
    reference = tmp_path / "ref.json"
    options = {
        "reference_path": reference,
        "bpm": 180.0,
        "passage_start_s": 0.0,
        "passage_end_s": 4.2,
        "model_output_cache": None,
    }
    command = build_ablate_command("job", input_path, out_dir, workdir, options)
    assert command == [
        sys.executable,
        "-m",
        "auritab",
        "ablate",
        "--audio",
        str(input_path),
        "--reference",
        str(reference),
        "--output-dir",
        str(out_dir),
        "--bpm=180.0",
        "--passage-start-s=0.0",
        "--passage-end-s=4.2",
    ]
    options = {
        "reference_path": reference,
        "bpm": 200.0,
        "passage_start_s": 1.0,
        "passage_end_s": 2.0,
        "model_output_cache": tmp_path / "cache.npz",
    }
    command = build_ablate_command("job", input_path, out_dir, workdir, options)
    assert "--bpm=200.0" in command
    assert "--passage-start-s=1.0" in command
    assert "--passage-end-s=2.0" in command
    assert "--model-output-cache" in command
    assert str(tmp_path / "cache.npz") in command


def test_ui_experiment_audio_rejects_invalid_kind_and_filename(tmp_path):
    with _running_server(tmp_path) as server:
        port = server.server_port
        token = server.token
        status, _headers, _payload = _request_json(
            port, "POST", "/api/experiments/audio?kind=nope&filename=a.wav", token=token, body=b"x"
        )
        assert status == 400
        status, _headers, _payload = _request_json(
            port, "POST", "/api/experiments/audio?kind=sweep&filename=ref.txt", token=token, body=b"x"
        )
        assert status == 400


def test_ui_experiment_sweep_flow(tmp_path):
    with _running_server(tmp_path) as server:
        port = server.server_port
        token = server.token
        status, _headers, job = _request_json(
            port,
            "POST",
            "/api/experiments/audio?kind=sweep&filename=melodie.wav",
            token=token,
            body=b"RIFF-fake-audio-bytes",
        )
        assert status == 202
        job_id = job["id"]
        assert job["status"] == "queued"
        assert job["source_name"] == "melodie.wav"

        status, _headers, _payload = _request_json(
            port,
            "POST",
            f"/api/experiments/reference?kind=ablate&filename=ref.json&job={job_id}",
            token=token,
            body=b"{}",
        )
        assert status == 409

        status, _headers, _payload = _request_json(
            port,
            "POST",
            f"/api/experiments/reference?kind=sweep&filename=ref.txt&job={job_id}",
            token=token,
            body=b"a,b\n1,2\n",
        )
        assert status == 400

        status, _headers, _payload = _request_json(
            port,
            "POST",
            "/api/experiments/reference?kind=sweep&filename=ref.csv&job=000000000000",
            token=token,
            body=b"onset_s,offset_s,midi_pitch\n",
        )
        assert status == 404

        status, _headers, _payload = _request_json(
            port,
            "POST",
            f"/api/experiments/reference?kind=sweep&filename=ref.csv&job={job_id}",
            token=token,
            body=b"onset_s,offset_s,midi_pitch\n0.0,0.5,64\n",
        )
        assert status == 200

        job_state = server.manager.get_job(job_id)
        assert job_state is not None
        assert (job_state.workdir / "reference.csv").is_file()

        def is_done():
            _status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}", token=token)
            return payload["status"] == "completed"

        _wait_until(is_done)
        status, _headers, payload = _request_json(port, "GET", f"/api/jobs/{job_id}", token=token)
        assert status == 200
        assert payload["status"] == "completed"
