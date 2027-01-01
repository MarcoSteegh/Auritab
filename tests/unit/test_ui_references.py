"""HTTP-tests voor de referentietools (inspect-pdf, import-csv, validate-manifest, preview)."""

import http.client
import io
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from auritab.ui.server import UiServer

REFERENCE_CSV = Path(__file__).resolve().parents[2] / "tests" / "reference" / "auritab_ref_template.csv"

VALID_MANIFEST = {
    "clips": [
        {
            "id": "clip-1",
            "source_type": "isolated",
            "split": "development",
            "parts_present": ["lead"],
            "reference_type": "manual",
            "annotation_status": "verified",
        }
    ]
}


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
def _running_server(tmp_path: Path) -> Iterator[UiServer]:
    server = UiServer(tmp_path / "runs", port=0)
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


def _post_reference(
    server: UiServer,
    target: str,
    *,
    body: bytes | None = None,
    query: str = "",
) -> tuple[int, Any]:
    target = target + (("?" + query) if query else "")
    status, _headers, payload = _request_json(
        server.server_port,
        "POST",
        target,
        token=server.token,
        headers=_host(server),
        body=body,
    )
    return status, payload


def _minimal_pdf() -> bytes:
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_reference_pdf_endpoint_writes_outputs(tmp_path):
    pdf_bytes = _minimal_pdf()
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/pdf", body=pdf_bytes)
        assert status == 200
        assert payload["output_dir"]
        assert "_reference" in payload["output_dir"]
        assert "input.pdf" in payload["files"]
        assert "pdf_report.json" in payload["files"]
        output_dir = Path(payload["output_dir"])
        assert (output_dir / "input.pdf").is_file()
        assert (output_dir / "pdf_report.json").is_file()


def test_reference_pdf_endpoint_extract_tab(tmp_path):
    pdf_bytes = _minimal_pdf()
    query = urlencode({"extract_tab": "1", "tuning": "eadgbe", "capo": "0", "max_fret": "22"})
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/pdf", body=pdf_bytes, query=query)
        assert status == 200
        assert "reference_draft.json" in payload["files"]
        assert "reference_draft.csv" in payload["files"]


def test_reference_pdf_endpoint_rejects_invalid_tuning(tmp_path):
    pdf_bytes = _minimal_pdf()
    query = urlencode({"tuning": "xyz"})
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/pdf", body=pdf_bytes, query=query)
        assert status == 400
        assert "error" in payload


def test_reference_import_csv_endpoint(tmp_path):
    csv_bytes = REFERENCE_CSV.read_bytes()
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/import-csv", body=csv_bytes)
        assert status == 200
        assert payload["event_count"] > 0
        assert payload["status"] == "unverified"
        output = Path(payload["output"])
        assert output.is_file()
        data = json.loads(output.read_text(encoding="utf-8"))
        assert data["schema"] == "auritab.reference/1"


def test_reference_import_csv_endpoint_rejects_invalid_csv(tmp_path):
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(
            server,
            "/api/references/import-csv",
            body=b"part,sequence_index\nlead,0\n",
        )
        assert status == 400
        assert "error" in payload


def test_reference_validate_manifest_endpoint_valid(tmp_path):
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(
            server,
            "/api/references/validate-manifest",
            body=json.dumps(VALID_MANIFEST).encode("utf-8"),
        )
        assert status == 200
        assert payload["valid"] is True
        assert payload["errors"] == []
        assert payload["summary"]["clip_count"] == 1


def test_reference_validate_manifest_endpoint_invalid(tmp_path):
    manifest = {"clips": [{"id": "clip-1", "source_type": "bogus"}]}
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(
            server,
            "/api/references/validate-manifest",
            body=json.dumps(manifest).encode("utf-8"),
        )
        assert status == 200
        assert payload["valid"] is False
        assert payload["errors"]


def test_reference_validate_manifest_endpoint_rejects_non_json(tmp_path):
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/validate-manifest", body=b"not json")
        assert status == 400
        assert "error" in payload


def test_reference_preview_endpoint(tmp_path):
    csv_bytes = REFERENCE_CSV.read_bytes()
    with _running_server(tmp_path) as server:
        status, import_payload = _post_reference(server, "/api/references/import-csv", body=csv_bytes)
        assert status == 200
        reference = Path(import_payload["output"]).read_bytes()
        status, payload = _post_reference(server, "/api/references/preview", body=reference)
        assert status == 200
        assert isinstance(payload["text"], str)
        assert payload["text"].strip() != ""


def test_reference_preview_endpoint_rejects_invalid_json(tmp_path):
    with _running_server(tmp_path) as server:
        status, payload = _post_reference(server, "/api/references/preview", body=b"not json")
        assert status == 400
        assert "error" in payload


def test_reference_pdf_endpoint_rejects_oversized_body(tmp_path):
    with _running_server(tmp_path) as server:
        status, _headers, payload = _request_json(
            server.server_port,
            "POST",
            "/api/references/pdf",
            token=server.token,
            headers={**_host(server), "Content-Length": str(6 * 1024 * 1024)},
            body=None,
        )
        assert status == 413
        assert "error" in payload


def test_reference_endpoints_require_token(tmp_path):
    with _running_server(tmp_path) as server:
        status, _headers, payload = _request_json(
            server.server_port,
            "POST",
            "/api/references/validate-manifest",
            headers=_host(server),
            body=b"{}",
        )
        assert status == 403
        assert "error" in payload
