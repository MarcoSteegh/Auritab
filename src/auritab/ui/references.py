"""Referentietools voor de lokale webwerkbank: inspect-pdf, import-csv, validate-manifest en preview.

Deze functies hergebruiken de bestaande CLI-commandoo's (``auritab.cli``) in-process en
schrijven hun outputs onder een unieke map in de runs-dir (of retourneren de resultaten
binnen een dict voor de tool die geen files schrijft).
"""

from __future__ import annotations

import json
import uuid
from argparse import Namespace
from pathlib import Path
from typing import Any

from auritab.cli import _cmd_reference_import_csv, _cmd_reference_inspect_pdf
from auritab.reference.csv_import import ReferenceScore
from auritab.reference.manifest import summarize_manifest, validate_manifest
from auritab.reference.preview import render_ascii


def new_tool_dir(runs_dir: Path) -> Path:
    """Maak een unieke map aan onder de runs-dir."""
    base = Path(runs_dir) / "_reference"
    base.mkdir(parents=True, exist_ok=True)
    directory = base / uuid.uuid4().hex[:12]
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def run_reference_pdf(
    body: bytes,
    *,
    page: int | None,
    extract_tab: bool,
    tuning: str,
    capo: int,
    max_fret: int,
    runs_dir: Path,
) -> dict[str, Any]:
    """Inspecteer een PDF en schrijf de rapportbestanden naar een map."""
    out_dir = new_tool_dir(runs_dir)
    input_path = out_dir / "input.pdf"
    input_path.write_bytes(body)
    args = Namespace(
        pdf=str(input_path),
        page=page,
        out_dir=str(out_dir),
        extract_tab=extract_tab,
        tuning=tuning,
        capo=capo,
        max_fret=max_fret,
    )
    try:
        _cmd_reference_inspect_pdf(args)
    except Exception as exc:
        raise ValueError(f"PDF-inspectie mislukt: {exc}") from exc
    files = sorted(path.name for path in out_dir.iterdir() if path.is_file())
    return {"output_dir": str(out_dir), "files": files}


def run_reference_import_csv(
    body: bytes,
    *,
    tuning: str,
    capo: int,
    title: str,
    fingering_type: str,
    mark_verified: bool,
    runs_dir: Path,
) -> dict[str, Any]:
    """Importeer een string/fret-CSV en bewaard de gegenereerde referentie-JSON."""
    out_dir = new_tool_dir(runs_dir)
    input_path = out_dir / "input.csv"
    input_path.write_bytes(body)
    output_path = out_dir / "reference.json"
    args = Namespace(
        csv=str(input_path),
        output=str(output_path),
        title=title,
        source_audio=None,
        source_pdf=None,
        tuning=tuning,
        capo=capo,
        fingering_type=fingering_type,
        mark_verified=mark_verified,
    )
    try:
        _cmd_reference_import_csv(args)
    except Exception as exc:
        raise ValueError(f"CSV-import mislukt: {exc}") from exc
    if not output_path.is_file():
        raise ValueError("Referentie werd niet geschreven.")
    data = json.loads(output_path.read_text(encoding="utf-8"))
    score = ReferenceScore.from_dict(data)
    event_count = sum(len(part.events) for part in score.parts)
    return {
        "output": str(output_path),
        "event_count": event_count,
        "status": data.get("validation_status"),
    }


def run_reference_validate_manifest(body: bytes) -> dict[str, Any]:
    """Valideer een manifest en geef fouten en/of samenvatting terug."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Manifest is geen geldige JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Manifest moet een JSON-object zijn.")
    errors = validate_manifest(data)
    if errors:
        return {"valid": False, "errors": errors}
    summary = summarize_manifest(data)
    return {"valid": True, "errors": [], "summary": summary}


def run_reference_preview(body: bytes, *, part: str | None, events_per_line: int) -> dict[str, Any]:
    """Render een leesbare ASCII-preview van een referentie-JSON."""
    try:
        data = json.loads(body.decode("utf-8"))
        score = ReferenceScore.from_dict(data)
    except Exception as exc:
        raise ValueError(f"Referentie is geen geldig referentie-JSON: {exc}") from exc
    text = render_ascii(score, part=part, events_per_line=events_per_line)
    return {"text": text}
