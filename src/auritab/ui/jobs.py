"""Achtergrondtaken voor de lokale Auritab-webwerkbank.

De UI voert transcripties uit als subprocessen van de CLI en leest het bestaande
NDJSON-voortgangscontract. Zo blijft de pijplijn zelf ongewijzigd, kan een taak
geannuleerd worden door het subproces te stoppen en delen de UI en de latere
OxiGuitar-plugin hetzelfde contract.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALLOWED_AUDIO_EXTENSIONS = frozenset(
    {
        ".wav",
        ".mp3",
        ".flac",
        ".m4a",
        ".ogg",
        ".opus",
        ".aiff",
        ".aif",
        ".mp4",
        ".webm",
        ".mkv",
        ".mov",
        ".wma",
    }
)

CommandBuilder = Callable[[str, Path, Path, Path, dict[str, Any]], list[str]]


def validate_audio_filename(filename: str) -> str:
    """Geef een veilige bestandsnaam met toegestane audio-extensie terug."""
    raw = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not raw:
        raise ValueError("Bestandsnaam ontbreekt.")
    suffix = Path(raw).suffix.lower()
    if suffix not in ALLOWED_AUDIO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
        raise ValueError(f"Niet-ondersteund audiobestandstype {suffix or '(geen)'}; gebruik: {allowed}.")
    stem = re.sub(r"[^\w.-]+", "_", Path(raw).stem, flags=re.UNICODE).strip("._")[:80]
    return (stem or "audio") + suffix


def build_transcribe_command(
    _job_id: str,
    input_path: Path,
    out_dir: Path,
    workdir: Path,
    options: dict[str, Any],
) -> list[str]:
    """Bouw het CLI-commando voor één transcriptietaak."""
    command = [
        sys.executable,
        "-m",
        "auritab",
        "transcribe",
        str(input_path),
        "--out-dir",
        str(out_dir),
        "--workdir",
        str(workdir),
        "--format",
        "json,musicxml,midi",
        "--progress",
        "ndjson",
        "--diagnostics",
        f"--tuning={options['tuning']}",
        f"--capo={int(options['capo'])}",
        f"--bpm={options['bpm']}",
        f"--time={options['time']}",
        f"--profile={options['profile']}",
    ]
    if options.get("separate"):
        command.append("--separate")
    return command


EXPERIMENT_KINDS = ("sweep", "ablate")


def validate_experiment_kind(kind: str) -> str:
    """Valideer het experimenttype (sweep of ablate)."""
    if kind not in EXPERIMENT_KINDS:
        raise ValueError(f"Onbekend experiment {kind!r}; kies uit: {', '.join(EXPERIMENT_KINDS)}.")
    return kind


def validate_experiment_reference_filename(filename: str, kind: str) -> str:
    """Valideer de referentie-naam voor een experiment (CSV voor sweep, JSON voor ablate)."""
    expected = ".csv" if kind == "sweep" else ".json"
    raw = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if Path(raw).suffix.lower() != expected:
        raise ValueError(f"Referentie voor {kind} moet een {expected} bestand zijn.")
    return raw


def _experiment_options(kind: str) -> dict[str, Any]:
    if kind == "sweep":
        return {
            "kind": kind,
            "reference_path": None,
            "config": None,
            "no_cache": False,
            "no_interactions": False,
        }
    return {
        "kind": kind,
        "reference_path": None,
        "output_dir": None,
        "bpm": 180.0,
        "passage_start_s": 0.0,
        "passage_end_s": 4.2,
        "model_output_cache": None,
    }


def build_sweep_command(
    _job_id: str,
    input_path: Path,
    out_dir: Path,
    workdir: Path,
    options: dict[str, Any],
) -> list[str]:
    """Bouw het CLI-commando voor een sweep."""
    command = [
        sys.executable,
        "-m",
        "auritab",
        "sweep",
        "--audio",
        str(input_path),
        "--reference",
        str(options["reference_path"]),
        "--output",
        str(out_dir / "sweep.json"),
    ]
    if options.get("config"):
        command.extend(["--config", str(options["config"])])
    if options.get("no_cache"):
        command.append("--no-cache")
    if options.get("no_interactions"):
        command.append("--no-interactions")
    return command


def build_ablate_command(
    _job_id: str,
    input_path: Path,
    out_dir: Path,
    workdir: Path,
    options: dict[str, Any],
) -> list[str]:
    """Bouw het CLI-commando voor een ablate."""
    command = [
        sys.executable,
        "-m",
        "auritab",
        "ablate",
        "--audio",
        str(input_path),
        "--reference",
        str(options["reference_path"]),
        "--output-dir",
        str(out_dir),
    ]
    if options.get("bpm") is not None:
        command.extend([f"--bpm={options['bpm']}"])
    if options.get("passage_start_s") is not None:
        command.extend([f"--passage-start-s={options['passage_start_s']}"])
    if options.get("passage_end_s") is not None:
        command.extend([f"--passage-end-s={options['passage_end_s']}"])
    if options.get("model_output_cache"):
        command.extend(["--model-output-cache", str(options["model_output_cache"])])
    return command


def default_command_builder(
    _job_id: str,
    input_path: Path,
    out_dir: Path,
    workdir: Path,
    options: dict[str, Any],
) -> list[str]:
    """Dispatcher voor de standaard command builder: transcribe, sweep of ablate."""
    kind = options.get("kind")
    if kind == "sweep":
        return build_sweep_command(_job_id, input_path, out_dir, workdir, options)
    if kind == "ablate":
        return build_ablate_command(_job_id, input_path, out_dir, workdir, options)
    return build_transcribe_command(_job_id, input_path, out_dir, workdir, options)


@dataclass
class Job:
    id: str
    source_name: str
    input_path: Path
    out_dir: Path
    workdir: Path
    options: dict[str, Any]
    command: list[str]
    experiment_kind: str | None = None
    status: str = "queued"
    stage: str | None = None
    pct: float = 0.0
    message: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    returncode: int | None = None
    stderr_tail: str = ""
    process: subprocess.Popen[str] | None = field(default=None, repr=False)


class JobManager:
    """Voert transcriptietaken één voor één uit in een achtergrondthread."""

    def __init__(
        self,
        runs_dir: Path,
        *,
        command_builder: CommandBuilder | None = None,
        max_events: int = 100,
    ) -> None:
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.incoming_dir = self.runs_dir / "_incoming"
        self.incoming_dir.mkdir(parents=True, exist_ok=True)
        self._command_builder = command_builder or build_transcribe_command
        self._max_events = max_events
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._closed = False

    def _ensure_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._closed = False
        self._worker = threading.Thread(target=self._worker_loop, name="auritab-ui-jobs", daemon=True)
        self._worker.start()

    def submit_transcribe(self, filename: str, uploaded_path: Path, options: dict[str, Any]) -> Job:
        safe_name = validate_audio_filename(filename)
        uploaded_path = Path(uploaded_path)
        job_id = uuid.uuid4().hex[:12]
        job_dir = self.runs_dir / job_id
        input_dir = job_dir / "input"
        out_dir = job_dir / "out"
        workdir = job_dir / "work"
        for directory in (input_dir, out_dir, workdir):
            directory.mkdir(parents=True, exist_ok=True)
        input_path = input_dir / safe_name
        try:
            shutil.move(str(uploaded_path), input_path)
            command = self._command_builder(job_id, input_path, out_dir, workdir, dict(options))
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        job = Job(
            id=job_id,
            source_name=safe_name,
            input_path=input_path,
            out_dir=out_dir,
            workdir=workdir,
            options=dict(options),
            command=command,
        )
        with self._lock:
            self._jobs[job_id] = job
            self._ensure_worker()
            self._queue.put(job_id)
        return job

    def submit_experiment(
        self,
        kind: str,
        filename: str,
        uploaded_path: Path,
        options: dict[str, Any] | None = None,
    ) -> Job:
        """Start een experimenttaak (sweep of ablate).

        De job wordt aangemaakt met status "queued", maar niet in de worker
        geplaatst: de taak wacht op de referentie (zie ``attach_experiment_reference``).
        """
        kind = validate_experiment_kind(kind)
        safe_name = validate_audio_filename(filename)
        uploaded_path = Path(uploaded_path)
        job_id = uuid.uuid4().hex[:12]
        job_dir = self.runs_dir / job_id
        input_dir = job_dir / "input"
        out_dir = job_dir / "out"
        workdir = job_dir / "work"
        for directory in (input_dir, out_dir, workdir):
            directory.mkdir(parents=True, exist_ok=True)
        input_path = input_dir / safe_name
        try:
            shutil.move(str(uploaded_path), input_path)
            if options is None:
                options = _experiment_options(kind)
            job = Job(
                id=job_id,
                source_name=safe_name,
                input_path=input_path,
                out_dir=out_dir,
                workdir=workdir,
                options=dict(options),
                command=[],
                experiment_kind=kind,
            )
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        with self._lock:
            self._jobs[job_id] = job
        return job

    def attach_experiment_reference(self, job_id: str, reference_path: Path) -> Job | None:
        """Koppel de referentie aan een experimenttaak en start deze."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.experiment_kind is None:
                return None
            if job.status != "queued":
                return None
            job.options["reference_path"] = Path(reference_path)
        command = self._command_builder(
            job.id,
            job.input_path,
            job.out_dir,
            job.workdir,
            dict(job.options),
        )
        with self._lock:
            job.command = command
            self._ensure_worker()
            self._queue.put(job.id)
        return job

    def list_jobs(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda job: job.created_at, reverse=True)

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> Job | None:
        process: subprocess.Popen[str] | None = None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status == "queued":
                job.status = "cancelled"
                job.message = "Geannuleerd."
                job.finished_at = time.time()
            elif job.status == "running":
                job.status = "cancelled"
                job.message = "Annuleren..."
                process = job.process
            else:
                return job
        if process is not None and process.poll() is None:
            with contextlib.suppress(OSError):
                process.terminate()
        return job

    def close(self) -> None:
        with self._lock:
            self._closed = True
            processes = [
                job.process for job in self._jobs.values() if job.status == "running" and job.process
            ]
            for job in self._jobs.values():
                if job.status == "queued":
                    job.status = "cancelled"
                    job.message = "Geannuleerd."
                    job.finished_at = time.time()
                elif job.status == "running":
                    job.status = "cancelled"
                    job.message = "Geannuleerd."
            worker = self._worker
            self._queue.put(None)
        for process in processes:
            if process.poll() is None:
                with contextlib.suppress(OSError):
                    process.terminate()
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)

    def _worker_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None or job.status != "queued":
                    continue
                job.status = "running"
                job.started_at = time.time()
                job.stage = "start"
                job.message = "Starten..."
            if job.experiment_kind is not None:
                self._run_tool_job(job)
            else:
                self._run_job(job)

    def _append_event(self, job: Job, event: dict[str, Any]) -> None:
        job.events.append(event)
        if len(job.events) > self._max_events:
            del job.events[: len(job.events) - self._max_events]

    def _consume_line(self, job: Job, raw_line: str) -> None:
        line = raw_line.strip()
        if not line:
            return
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            with self._lock:
                self._append_event(job, {"type": "log", "message": line[:500]})
            return
        if not isinstance(message, dict):
            return
        message_type = message.get("type")
        with self._lock:
            if message_type == "progress":
                stage = str(message.get("stage") or "")
                message_text = str(message.get("message") or "")
                try:
                    pct = float(message.get("pct", 0.0))
                except (TypeError, ValueError):
                    pct = 0.0
                job.stage = stage
                job.pct = max(0.0, min(1.0, pct))
                job.message = message_text
                self._append_event(
                    job,
                    {"type": "progress", "stage": stage, "pct": job.pct, "message": message_text},
                )
            elif message_type == "result":
                job.result = message
                job.pct = 1.0
                job.stage = "done"
                job.message = "Klaar."
                self._append_event(job, {"type": "result", "message": "Klaar."})
            elif message_type == "error":
                job.error = {
                    "code": str(message.get("code") or "E_UI"),
                    "message": str(message.get("message") or "Onbekende fout."),
                }
                job.message = job.error["message"]
                self._append_event(job, {"type": "error", "message": job.message})

    def _run_job(self, job: Job) -> None:
        stderr_path = job.workdir.parent / "stderr.log"
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        try:
            with stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file:
                process = subprocess.Popen(
                    job.command,
                    stdout=subprocess.PIPE,
                    stderr=stderr_file,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=str(self.runs_dir),
                    env=env,
                )
                with self._lock:
                    job.process = process
                    cancelled_before_start = job.status == "cancelled"
                if cancelled_before_start and process.poll() is None:
                    with contextlib.suppress(OSError):
                        process.terminate()
                assert process.stdout is not None
                for raw_line in process.stdout:
                    self._consume_line(job, raw_line)
                returncode = process.wait()
        except Exception as exc:  # pragma: no cover - afhankelijk van OS/processtart
            with self._lock:
                job.error = {"code": "E_UI", "message": f"Kon transcriptie niet uitvoeren: {exc}"}
                job.status = "failed"
                job.message = job.error["message"]
                job.finished_at = time.time()
                job.process = None
            return
        stderr_tail = ""
        with contextlib.suppress(OSError):
            stderr_tail = stderr_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        with self._lock:
            job.process = None
            job.returncode = returncode
            job.finished_at = time.time()
            job.stderr_tail = stderr_tail
            if job.status == "cancelled":
                job.message = "Geannuleerd."
            elif job.error is not None:
                job.status = "failed"
                job.message = job.error["message"]
            elif job.result is not None and returncode == 0:
                job.status = "completed"
                job.pct = 1.0
                job.stage = "done"
                job.message = "Klaar."
            else:
                job.status = "failed"
                detail = f"Transcriptie mislukte (exitcode {returncode})."
                if stderr_tail.strip():
                    detail += f" {stderr_tail.strip().splitlines()[-1][:300]}"
                job.error = {"code": "E_UI", "message": detail}
                job.message = job.error["message"]

    def _run_tool_job(self, job: Job) -> None:
        """Voer een sweep/ablate-subproces uit (geen NDJSON-contract)."""
        stderr_path = job.workdir.parent / "stderr.log"
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        try:
            with stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file:
                process = subprocess.Popen(
                    job.command,
                    stdout=subprocess.PIPE,
                    stderr=stderr_file,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=str(self.runs_dir),
                    env=env,
                )
                with self._lock:
                    job.process = process
                    cancelled_before_start = job.status == "cancelled"
                if cancelled_before_start and process.poll() is None:
                    with contextlib.suppress(OSError):
                        process.terminate()
                assert process.stdout is not None
                for raw_line in process.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    with self._lock:
                        self._append_event(job, {"type": "log", "message": line[:500]})
                returncode = process.wait()
        except Exception as exc:  # pragma: no cover - afhankelijk van OS/processtart
            with self._lock:
                job.error = {"code": "E_UI", "message": f"Kon experiment niet uitvoeren: {exc}"}
                job.status = "failed"
                job.message = job.error["message"]
                job.finished_at = time.time()
                job.process = None
            return
        stderr_tail = ""
        with contextlib.suppress(OSError):
            stderr_tail = stderr_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        with self._lock:
            job.process = None
            job.returncode = returncode
            job.finished_at = time.time()
            job.stderr_tail = stderr_tail
            if job.status == "cancelled":
                job.message = "Geannuleerd."
            elif returncode == 0:
                job.status = "completed"
                job.pct = 1.0
                job.stage = "done"
                job.message = "Klaar."
                self._append_event(job, {"type": "result", "message": "Klaar."})
            else:
                job.status = "failed"
                detail = f"Experiment mislukte (exitcode {returncode})."
                if stderr_tail.strip():
                    detail += f" {stderr_tail.strip().splitlines()[-1][:300]}"
                job.error = {"code": "E_TOOL", "message": detail}
                job.message = job.error["message"]
                self._append_event(job, {"type": "error", "message": job.message})
