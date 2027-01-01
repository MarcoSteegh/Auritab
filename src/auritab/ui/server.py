"""Lokale HTTP-server voor de Auritab-webwerkbank.

Alleen bereikbaar op 127.0.0.1, met sessietoken en Host-controle. De UI heeft
bewust geen editor-endpoints; bewerken gebeurt in OxiTab of via de CLI.
"""

from __future__ import annotations

import contextlib
import html
import importlib.util
import json
import re
import secrets
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from auritab import __version__
from auritab.doctor import run_doctor
from auritab.errors import AuritabError
from auritab.model.score import Score, validate_score
from auritab.ui.diagnostics import (
    EVAL_STAGES,
    MAX_REFERENCE_BYTES,
    EvaluationUnavailable,
    diagnostics_dir,
    diagnostics_summary,
    parse_onset_tolerances,
    run_stage_evaluation,
    validate_reference_filename,
)
from auritab.ui.jobs import (
    ALLOWED_AUDIO_EXTENSIONS,
    CommandBuilder,
    Job,
    JobManager,
    default_command_builder,
    validate_audio_filename,
    validate_experiment_kind,
    validate_experiment_reference_filename,
)
from auritab.ui.preview import is_local_host, preview_payload, render_score_preview_html
from auritab.ui.references import (
    run_reference_import_csv,
    run_reference_pdf,
    run_reference_preview,
    run_reference_validate_manifest,
)
from auritab.util.tuning import parse_tuning

DEFAULT_MAX_UPLOAD_BYTES = 300 * 1024 * 1024
STATIC_DIR = Path(__file__).with_name("static")
_STATIC_FILES = {
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
_JOB_ROUTE = re.compile(r"^/api/jobs/([0-9a-f]{12})$")
_JOB_PREVIEW_ROUTE = re.compile(r"^/api/jobs/([0-9a-f]{12})/preview$")
_JOB_DOWNLOAD_ROUTE = re.compile(r"^/api/jobs/([0-9a-f]{12})/download/(json|musicxml|midi)$")
_JOB_DIAGNOSTICS_ROUTE = re.compile(r"^/api/jobs/([0-9a-f]{12})/diagnostics$")
_JOB_EVAL_ROUTE = re.compile(r"^/api/jobs/([0-9a-f]{12})/eval$")
_FORMATS = {"json", "musicxml", "midi"}
_TIME_ROUTE = re.compile(r"^(\d+)/(\d+)$")
_VALID_DENOMINATORS = (1, 2, 4, 8, 16, 32)
_UI_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; frame-src 'self'; base-uri 'none'; form-action 'none'"
)


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _separation_missing() -> list[str]:
    return [name for name in ("torch", "demucs") if not _module_available(name)]


def _eval_missing() -> list[str]:
    # mir_eval is optioneel (de metrics slaan die sectie over); scipy is nodig voor de matcher.
    if not _module_available("scipy"):
        return ["scipy"]
    return []


def _query_value(query: dict[str, list[str]], name: str, default: str) -> str:
    values = query.get(name)
    if not values:
        return default
    return values[0]


def _parse_int_query(query: dict[str, list[str]], name: str, default: int | None = None) -> int | None:
    values = query.get(name)
    if not values or not values[0].strip():
        return default
    try:
        return int(values[0].strip())
    except ValueError:
        raise ValueError(f"Ongeldig {name}: {values[0]!r}") from None


def _parse_bool_query(query: dict[str, list[str]], name: str, default: bool = False) -> bool:
    values = query.get(name)
    if not values or not values[0].strip():
        return default
    return values[0].strip().lower() in {"1", "true", "yes", "on"}


def _validate_bpm(value: str) -> str:
    text = value.strip()
    if text.lower() in {"auto", "", "none"}:
        return "auto"
    try:
        bpm = float(text)
    except ValueError as exc:
        raise ValueError(f"Ongeldig tempo {value!r}; gebruik 'auto' of een getal.") from exc
    if not 20.0 <= bpm <= 400.0:
        raise ValueError("Tempo moet tussen 20 en 400 BPM liggen.")
    return text


def _validate_time(value: str) -> str:
    text = value.replace(" ", "").strip()
    match = _TIME_ROUTE.match(text)
    if not match:
        raise ValueError(f"Ongeldige maatsoort {value!r}; gebruik bijv. 4/4.")
    numerator, denominator = int(match.group(1)), int(match.group(2))
    if not 1 <= numerator <= 32 or denominator not in _VALID_DENOMINATORS:
        raise ValueError(f"Ongeldige maatsoort {value!r}.")
    return text


def _parse_transcribe_options(query: dict[str, list[str]]) -> dict[str, Any]:
    tuning = _query_value(query, "tuning", "eadgbe").strip() or "eadgbe"
    try:
        parse_tuning(tuning)
    except AuritabError as exc:
        raise ValueError(exc.message) from exc
    capo_text = _query_value(query, "capo", "0").strip() or "0"
    try:
        capo = int(capo_text)
    except ValueError as exc:
        raise ValueError(f"Ongeldige capo {capo_text!r}.") from exc
    if not 0 <= capo <= 24:
        raise ValueError("Capo moet tussen 0 en 24 liggen.")
    profile = _query_value(query, "profile", "default").strip() or "default"
    if profile not in {"default", "gypsy_jazz"}:
        raise ValueError("Profiel moet default of gypsy_jazz zijn.")
    return {
        "tuning": tuning,
        "capo": capo,
        "bpm": _validate_bpm(_query_value(query, "bpm", "auto")),
        "time": _validate_time(_query_value(query, "time", "4/4")),
        "profile": profile,
        "separate": _query_value(query, "separate", "0").strip().lower() in {"1", "true", "yes", "on"},
    }


def public_job(job: Job) -> dict[str, Any]:
    result: dict[str, Any] | None = None
    if job.result is not None:
        raw = job.result
        files = raw.get("files")
        file_keys = files if isinstance(files, dict) else {}
        result = {
            "title": raw.get("title"),
            "notes": raw.get("notes"),
            "events": raw.get("events"),
            "measures": raw.get("measures"),
            "tempo": raw.get("tempo"),
            "tempo_estimated": raw.get("tempo_estimated"),
            "time_signature": raw.get("time_signature"),
            "warnings": raw.get("warnings"),
            "warning_messages": list(raw.get("warning_messages") or []),
            "files": [key for key in ("json", "musicxml", "midi") if key in file_keys],
            "has_diagnostics": bool(raw.get("diagnostics")),
        }
    return {
        "id": job.id,
        "source_name": job.source_name,
        "status": job.status,
        "stage": job.stage,
        "pct": job.pct,
        "message": job.message,
        "events": job.events[-25:],
        "result": result,
        "error": job.error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


class UiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        runs_dir: Path,
        *,
        port: int = 0,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        command_builder: CommandBuilder | None = None,
    ) -> None:
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.max_upload_bytes = int(max_upload_bytes)
        self.token = secrets.token_urlsafe(24)
        self.manager = JobManager(
            self.runs_dir,
            command_builder=command_builder or default_command_builder,
        )
        template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.index_bytes = template.replace("__AURITAB_TOKEN__", html.escape(self.token, quote=True)).encode(
            "utf-8"
        )
        super().__init__(("127.0.0.1", port), UiHandler)

    def shutdown_jobs(self) -> None:
        self.manager.close()


class UiHandler(BaseHTTPRequestHandler):
    server_version = "AuritabUI/1.0"
    sys_version = ""

    def _ui(self) -> UiServer:
        server = self.server
        assert isinstance(server, UiServer)
        return server

    def _send_bytes(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _error(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"error": message})

    def _check_access(self, query: dict[str, list[str]], *, require_token: bool) -> bool:
        server = self._ui()
        if not is_local_host(self.headers.get("Host"), server.server_port):
            self._error(HTTPStatus.FORBIDDEN, "Ongeldige Host-header.")
            return False
        if require_token:
            supplied = self.headers.get("X-Auritab-Token")
            if supplied is None:
                supplied = _query_value(query, "token", "")
            if not supplied or not secrets.compare_digest(supplied, server.token):
                self._error(HTTPStatus.FORBIDDEN, "Ongeldige of ontbrekende sessietoken.")
                return False
        return True

    def _read_body(self, limit: int) -> tuple[bytes | None, HTTPStatus | None, str | None]:
        """Lees de requestbody (binair) met een Content-Length <= limit."""
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return None, HTTPStatus.LENGTH_REQUIRED, "Content-Length ontbreekt."
        try:
            length = int(length_header)
        except ValueError:
            return None, HTTPStatus.BAD_REQUEST, "Ongeldige Content-Length."
        if length <= 0:
            return None, HTTPStatus.BAD_REQUEST, "Leeg bestand."
        if length > limit:
            # De body blijft ongelezen; sluit de verbinding zodat de resterende
            # bytes niet als een volgend request worden gelezen.
            self.close_connection = True
            return None, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Bestand is groter dan de limiet."
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                return None, HTTPStatus.BAD_REQUEST, "Upload is onvolledig ontvangen."
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks), None, None

    def _serve_job_file(self, job: Job, kind: str) -> Path | None:
        if job.result is None:
            return None
        files = job.result.get("files")
        if not isinstance(files, dict):
            return None
        raw_path = files.get(kind)
        if not isinstance(raw_path, str) or not raw_path:
            return None
        path = Path(raw_path).resolve()
        try:
            path.relative_to(job.out_dir.resolve())
        except ValueError:
            return None
        return path if path.is_file() else None

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        server = self._ui()

        if path == "/":
            if not self._check_access(query, require_token=False):
                return
            self._send_bytes(
                HTTPStatus.OK,
                server.index_bytes,
                "text/html; charset=utf-8",
                {"Content-Security-Policy": _UI_CSP},
            )
            return
        if path in _STATIC_FILES:
            if not self._check_access(query, require_token=False):
                return
            filename, content_type = _STATIC_FILES[path]
            body = (STATIC_DIR / filename).read_bytes()
            self._send_bytes(
                HTTPStatus.OK,
                body,
                content_type,
                {"Content-Security-Policy": _UI_CSP},
            )
            return
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        if not path.startswith("/api/"):
            self._error(HTTPStatus.NOT_FOUND, "Niet gevonden.")
            return
        if not self._check_access(query, require_token=True):
            return

        if path == "/api/status":
            missing = _separation_missing()
            eval_missing = _eval_missing()
            self._send_json(
                HTTPStatus.OK,
                {
                    "name": "auritab",
                    "version": __version__,
                    "editor_enabled": False,
                    "capabilities": {
                        "transcribe": True,
                        "preview": True,
                        "doctor": True,
                        "diagnostics": True,
                        "eval": not eval_missing,
                        "eval_missing_dependencies": eval_missing,
                        "separation": not missing,
                        "separation_missing_dependencies": missing,
                    },
                    "max_upload_bytes": server.max_upload_bytes,
                    "max_eval_upload_bytes": MAX_REFERENCE_BYTES,
                    "allowed_extensions": sorted(ALLOWED_AUDIO_EXTENSIONS),
                },
            )
            return

        if path == "/api/doctor":
            ok, checks = run_doctor()
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": ok,
                    "checks": [
                        {
                            "name": check.name,
                            "ok": check.ok,
                            "critical": check.critical,
                            "detail": check.detail,
                        }
                        for check in checks
                    ],
                },
            )
            return

        if path == "/api/jobs":
            self._send_json(
                HTTPStatus.OK,
                {"jobs": [public_job(job) for job in server.manager.list_jobs()]},
            )
            return

        match = _JOB_ROUTE.match(path)
        if match:
            job = server.manager.get_job(match.group(1))
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
                return
            self._send_json(HTTPStatus.OK, public_job(job))
            return

        match = _JOB_DIAGNOSTICS_ROUTE.match(path)
        if match:
            job = server.manager.get_job(match.group(1))
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
                return
            if job.status != "completed":
                self._error(HTTPStatus.CONFLICT, "Deze taak is nog niet klaar.")
                return
            diag_root = diagnostics_dir(job.workdir)
            if not diag_root.is_dir():
                self._error(HTTPStatus.NOT_FOUND, "Geen diagnostics voor deze taak.")
                return
            try:
                summary = diagnostics_summary(diag_root)
            except Exception:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Diagnostics konden niet gelezen worden.")
                return
            self._send_json(HTTPStatus.OK, summary)
            return

        match = _JOB_PREVIEW_ROUTE.match(path)
        if match:
            job = server.manager.get_job(match.group(1))
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
                return
            if job.status != "completed":
                self._error(HTTPStatus.CONFLICT, "Deze taak is nog niet klaar.")
                return
            score_path = self._serve_job_file(job, "json")
            if score_path is None:
                self._error(HTTPStatus.NOT_FOUND, "Scorebestand niet gevonden.")
                return
            try:
                score = Score.load(score_path)
                validate_score(score)
                page = render_score_preview_html(preview_payload(score, score_path))
            except Exception:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Score kon niet gelezen worden.")
                return
            self._send_bytes(HTTPStatus.OK, page.encode("utf-8"), "text/html; charset=utf-8")
            return

        match = _JOB_DOWNLOAD_ROUTE.match(path)
        if match:
            job = server.manager.get_job(match.group(1))
            if job is None:
                self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
                return
            kind = match.group(2)
            if kind not in _FORMATS:
                self._error(HTTPStatus.NOT_FOUND, "Onbekend downloadformaat.")
                return
            if job.status != "completed":
                self._error(HTTPStatus.CONFLICT, "Deze taak is nog niet klaar.")
                return
            path_file = self._serve_job_file(job, kind)
            if path_file is None:
                self._error(HTTPStatus.NOT_FOUND, "Uitvoerbestand niet gevonden.")
                return
            content_types = {
                "json": "application/json; charset=utf-8",
                "musicxml": "application/vnd.recordare.musicxml+xml; charset=utf-8",
                "midi": "audio/midi",
            }
            filename = re.sub(r"[^A-Za-z0-9._-]+", "_", path_file.name) or f"score.{kind}"
            self._send_bytes(
                HTTPStatus.OK,
                path_file.read_bytes(),
                content_types[kind],
                {"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return

        self._error(HTTPStatus.NOT_FOUND, "Niet gevonden.")

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        if not self._check_access(query, require_token=True):
            return
        if path == "/api/transcribe":
            self._handle_transcribe(query)
            return
        if path == "/api/experiments/audio":
            self._handle_experiment_audio(query)
            return
        if path == "/api/experiments/reference":
            self._handle_experiment_reference(query)
            return
        if path == "/api/references/pdf":
            self._handle_reference_pdf(query)
            return
        if path == "/api/references/import-csv":
            self._handle_reference_import_csv(query)
            return
        if path == "/api/references/validate-manifest":
            self._handle_reference_validate_manifest()
            return
        if path == "/api/references/preview":
            self._handle_reference_preview(query)
            return
        match = _JOB_EVAL_ROUTE.match(path)
        if match:
            self._handle_eval(match.group(1), query)
            return
        self._error(HTTPStatus.NOT_FOUND, "Niet gevonden.")

    def _handle_transcribe(self, query: dict[str, list[str]]) -> None:
        server = self._ui()
        filename = _query_value(query, "filename", "")
        try:
            safe_name = validate_audio_filename(filename)
            options = _parse_transcribe_options(query)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length ontbreekt.")
            return
        try:
            length = int(length_header)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Ongeldige Content-Length.")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "Leeg bestand.")
            return
        if length > server.max_upload_bytes:
            self.close_connection = True
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Bestand is groter dan de uploadlimiet.")
            return
        incoming = server.manager.incoming_dir / f"{uuid.uuid4().hex}.upload"
        remaining = length
        try:
            with incoming.open("wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise ValueError("Upload is onvolledig ontvangen.")
                    handle.write(chunk)
                    remaining -= len(chunk)
            job = server.manager.submit_transcribe(safe_name, incoming, options)
        except ValueError as exc:
            incoming.unlink(missing_ok=True)
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            incoming.unlink(missing_ok=True)
            server.manager.incoming_dir.mkdir(parents=True, exist_ok=True)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Kon de transcriptie niet starten.")
            return
        self._send_json(HTTPStatus.ACCEPTED, public_job(job))

    def _handle_experiment_audio(self, query: dict[str, list[str]]) -> None:
        server = self._ui()
        kind = _query_value(query, "kind", "")
        try:
            validate_experiment_kind(kind)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        filename = _query_value(query, "filename", "")
        try:
            validate_audio_filename(filename)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length ontbreekt.")
            return
        try:
            length = int(length_header)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Ongeldige Content-Length.")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "Leeg bestand.")
            return
        if length > server.max_upload_bytes:
            self.close_connection = True
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Bestand is groter dan de uploadlimiet.")
            return
        incoming = server.manager.incoming_dir / f"{uuid.uuid4().hex}.upload"
        remaining = length
        try:
            with incoming.open("wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise ValueError("Upload is onvolledig ontvangen.")
                    handle.write(chunk)
                    remaining -= len(chunk)
            job = server.manager.submit_experiment(kind, filename, incoming, None)
        except ValueError as exc:
            incoming.unlink(missing_ok=True)
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            incoming.unlink(missing_ok=True)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Kon het experiment niet starten.")
            return
        self._send_json(HTTPStatus.ACCEPTED, public_job(job))

    def _handle_experiment_reference(self, query: dict[str, list[str]]) -> None:
        server = self._ui()
        kind = _query_value(query, "kind", "")
        try:
            validate_experiment_kind(kind)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        job_id = _query_value(query, "job", "")
        if not re.fullmatch(r"[0-9a-f]{12}", job_id or ""):
            self._error(HTTPStatus.BAD_REQUEST, "Ongeldige of ontbrekende job-id.")
            return
        filename = _query_value(query, "filename", "")
        try:
            validate_experiment_reference_filename(filename, kind)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        job = server.manager.get_job(job_id)
        if job is None:
            self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
            return
        if job.experiment_kind != kind:
            self._error(HTTPStatus.CONFLICT, f"Deze taak is geen {kind}-experiment.")
            return
        if job.status != "queued":
            self._error(HTTPStatus.CONFLICT, "Deze taak is al gestart.")
            return
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length ontbreekt.")
            return
        try:
            length = int(length_header)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Ongeldige Content-Length.")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "Leeg bestand.")
            return
        if length > MAX_REFERENCE_BYTES:
            self.close_connection = True
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "Referentiebestand is groter dan de limiet (5 MB).",
            )
            return
        chunks: list[bytes] = []
        remaining = length
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    raise ValueError("Upload is onvolledig ontvangen.")
                chunks.append(chunk)
                remaining -= len(chunk)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        reference_path = job.workdir / ("reference.csv" if kind == "sweep" else "reference.json")
        try:
            reference_path.write_bytes(b"".join(chunks))
        except OSError:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Kon de referentie niet opslaan.")
            return
        try:
            job = server.manager.attach_experiment_reference(job_id, reference_path)
        except Exception:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Kon het experiment niet starten.")
            return
        if job is None:
            self._error(HTTPStatus.CONFLICT, "Deze taak is al gestart.")
            return
        self._send_json(HTTPStatus.OK, public_job(job))

    def _handle_reference_pdf(self, query: dict[str, list[str]]) -> None:
        server = self._ui()
        body, err_status, err_msg = self._read_body(MAX_REFERENCE_BYTES)
        if err_status is not None:
            self._error(err_status, err_msg or "")
            return
        if body is None:
            return
        try:
            page = _parse_int_query(query, "page")
            extract_tab = _parse_bool_query(query, "extract_tab", False)
            tuning = (_query_value(query, "tuning", "eadgbe") or "eadgbe").strip() or "eadgbe"
            parse_tuning(tuning)
            capo = _parse_int_query(query, "capo", 0)
            max_fret = _parse_int_query(query, "max_fret", 22)
            if capo is None:
                capo = 0
            if max_fret is None:
                max_fret = 22
            result = run_reference_pdf(
                body,
                page=page,
                extract_tab=extract_tab,
                tuning=tuning,
                capo=capo,
                max_fret=max_fret,
                runs_dir=server.runs_dir,
            )
        except (ValueError, AuritabError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "PDF-inspectie mislukt.")
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_reference_import_csv(self, query: dict[str, list[str]]) -> None:
        server = self._ui()
        body, err_status, err_msg = self._read_body(MAX_REFERENCE_BYTES)
        if err_status is not None:
            self._error(err_status, err_msg or "")
            return
        if body is None:
            return
        try:
            tuning = (_query_value(query, "tuning", "eadgbe") or "eadgbe").strip() or "eadgbe"
            parse_tuning(tuning)
            capo = _parse_int_query(query, "capo", 0)
            title = _query_value(query, "title", "Untitled reference")
            fingering_type = _query_value(query, "fingering-type", "unknown")
            mark_verified = _parse_bool_query(query, "mark_verified", False)
            if capo is None:
                capo = 0
            result = run_reference_import_csv(
                body,
                tuning=tuning,
                capo=capo,
                title=title,
                fingering_type=fingering_type,
                mark_verified=mark_verified,
                runs_dir=server.runs_dir,
            )
        except (ValueError, AuritabError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "CSV-import mislukt.")
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_reference_validate_manifest(self) -> None:
        body, err_status, err_msg = self._read_body(MAX_REFERENCE_BYTES)
        if err_status is not None:
            self._error(err_status, err_msg or "")
            return
        if body is None:
            return
        try:
            result = run_reference_validate_manifest(body)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Manifestvalidatie mislukt.")
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_reference_preview(self, query: dict[str, list[str]]) -> None:
        body, err_status, err_msg = self._read_body(MAX_REFERENCE_BYTES)
        if err_status is not None:
            self._error(err_status, err_msg or "")
            return
        if body is None:
            return
        try:
            part = _query_value(query, "part", "")
            part = part.strip() or None
            events_per_line = _parse_int_query(query, "events_per_line", 8)
            if events_per_line is None:
                events_per_line = 8
            result = run_reference_preview(body, part=part, events_per_line=events_per_line)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Exception:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Preview mislukt.")
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_eval(self, job_id: str, query: dict[str, list[str]]) -> None:
        server = self._ui()
        # Eenmalige upload: sluit de verbinding zodat een vroege afwijzing (zonder de
        # body te lezen) een eventuele keep-alive-verbinding niet uit sync brengt.
        self.close_connection = True
        job = server.manager.get_job(job_id)
        if job is None:
            self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
            return
        if job.status != "completed":
            self._error(HTTPStatus.CONFLICT, "Deze taak is nog niet klaar.")
            return
        diag_root = diagnostics_dir(job.workdir)
        if not diag_root.is_dir():
            self._error(HTTPStatus.NOT_FOUND, "Geen diagnostics voor deze taak.")
            return
        stage = _query_value(query, "stage", "assigned_notes").strip() or "assigned_notes"
        if stage not in EVAL_STAGES:
            self._error(
                HTTPStatus.BAD_REQUEST,
                f"Onbekende stage {stage!r}; kies uit: {', '.join(EVAL_STAGES)}.",
            )
            return
        if not (diag_root / f"{stage}.json").is_file():
            self._error(HTTPStatus.NOT_FOUND, f"Diagnostiekbestand voor stage {stage!r} ontbreekt.")
            return
        eval_missing = _eval_missing()
        if eval_missing:
            self._error(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "Evaluatie is niet beschikbaar: installeer de extra 'evaluation' "
                f"(ontbreekt: {', '.join(eval_missing)}).",
            )
            return
        try:
            reference_name = validate_reference_filename(_query_value(query, "filename", ""))
            tolerances = parse_onset_tolerances(query.get("onset_tolerance_ms"))
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._error(HTTPStatus.LENGTH_REQUIRED, "Content-Length ontbreekt.")
            return
        try:
            length = int(length_header)
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Ongeldige Content-Length.")
            return
        if length <= 0:
            self._error(HTTPStatus.BAD_REQUEST, "Leeg bestand.")
            return
        if length > MAX_REFERENCE_BYTES:
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "Referentiebestand is groter dan de limiet (5 MB).",
            )
            return
        chunks: list[bytes] = []
        remaining = length
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    raise ValueError("Upload is onvolledig ontvangen.")
                chunks.append(chunk)
                remaining -= len(chunk)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        eval_dir = job.workdir / "eval"
        reference_path = eval_dir / "reference.csv"
        try:
            eval_dir.mkdir(parents=True, exist_ok=True)
            reference_path.write_bytes(b"".join(chunks))
        except OSError:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Kon referentiebestand niet opslaan.")
            return
        try:
            report = run_stage_evaluation(diag_root, stage, reference_path, tolerances)
        except ValueError as exc:
            reference_path.unlink(missing_ok=True)
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except EvaluationUnavailable as exc:
            reference_path.unlink(missing_ok=True)
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, str(exc))
            return
        except FileNotFoundError as exc:
            reference_path.unlink(missing_ok=True)
            self._error(HTTPStatus.NOT_FOUND, str(exc))
            return
        except Exception:
            reference_path.unlink(missing_ok=True)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Evaluatie mislukt.")
            return
        with contextlib.suppress(OSError):
            report_path = eval_dir / f"evaluation-{stage}.json"
            report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self._send_json(
            HTTPStatus.OK,
            {
                "stage": stage,
                "reference_filename": reference_name,
                "tolerances_ms": [float(value) for value in tolerances],
                "report": report,
            },
        )

    def do_DELETE(self) -> None:
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        if not self._check_access(query, require_token=True):
            return
        match = _JOB_ROUTE.match(parsed.path)
        if not match:
            self._error(HTTPStatus.NOT_FOUND, "Niet gevonden.")
            return
        server = self._ui()
        job = server.manager.get_job(match.group(1))
        if job is None:
            self._error(HTTPStatus.NOT_FOUND, "Taak niet gevonden.")
            return
        if job.status not in {"queued", "running"}:
            self._error(HTTPStatus.CONFLICT, "Deze taak is al afgerond of geannuleerd.")
            return
        cancelled = server.manager.cancel_job(job.id)
        assert cancelled is not None
        self._send_json(HTTPStatus.OK, public_job(cancelled))

    def _method_not_allowed(self) -> None:
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Methode niet toegestaan.")

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def do_HEAD(self) -> None:
        self._method_not_allowed()

    def log_message(self, format: str, *args: Any) -> None:
        return
