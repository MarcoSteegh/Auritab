"""Diagnostiek-samenvatting en evaluatie voor de lokale webwerkbank.

Deze module leest de bestaande diagnostics-map van een transcriptietaak
(``<workdir>/diagnostics``) en vat die compact samen voor de viewer. Evaluatie
hergebruikt de bestaande evaluatiemetrics (timing/pitch tegen een referentie-CSV)
en is alleen beschikbaar als de optionele extra ``evaluation`` (scipy) aanwezig is.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

DIAGNOSTICS_DIRNAME = "diagnostics"
EVAL_STAGES = ("raw_notes", "cleaned_notes", "quantized_notes", "assigned_notes")
DEFAULT_ONSET_TOLERANCES_MS = (10.0, 25.0, 50.0)
MAX_ONSET_TOLERANCES = 6
MAX_ONSET_TOLERANCE_MS = 500.0
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_REFERENCE_BYTES = 5 * 1024 * 1024
MAX_REJECTED_ROWS = 200
MAX_HISTORY_ENTRIES = 2000
_ARTIFACT_NAMES = (
    "run_metadata.json",
    "audio_metadata.json",
    "stage_summary.json",
    "raw_notes.json",
    "cleaned_notes.json",
    "clustered_notes.json",
    "quantized_notes.json",
    "assigned_notes.json",
    "event_history.jsonl",
    "rejected_notes.csv",
    "model_activations.npz",
)


class EvaluationUnavailable(RuntimeError):
    """De optionele evaluatie-extra (scipy) is niet geïnstalleerd."""


def diagnostics_dir(workdir: Path) -> Path:
    return Path(workdir) / DIAGNOSTICS_DIRNAME


def _load_optional_json(path: Path, warnings: list[str]) -> Any:
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            raise ValueError("bestand is te groot voor de viewer")
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        warnings.append(f"{path.name} kon niet gelezen worden: {exc}")
        return None


def _load_rejected_notes(path: Path, warnings: list[str]) -> dict[str, Any]:
    empty: dict[str, Any] = {"rows": [], "total": 0, "truncated": False}
    if not path.is_file():
        return empty
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fieldnames = [str(name) for name in (reader.fieldnames or []) if name is not None]
            rows: list[dict[str, Any]] = []
            total = 0
            for row in reader:
                total += 1
                if len(rows) < MAX_REJECTED_ROWS:
                    rows.append({name: row.get(name) for name in fieldnames})
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        warnings.append(f"rejected_notes.csv kon niet gelezen worden: {exc}")
        return empty
    return {"rows": rows, "total": total, "truncated": total > len(rows)}


def _compact_ids(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    ids = [str(item) for item in value[:12]]
    if len(value) > 12:
        ids.append("...")
    return ids


def _compact_parameters(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    compact: dict[str, Any] = {}
    for key, item in list(value.items())[:8]:
        name = str(key)
        if item is None or isinstance(item, (bool, int, float)):
            compact[name] = item
        elif isinstance(item, str):
            compact[name] = item if len(item) <= 80 else item[:77] + "..."
        elif (
            isinstance(item, list)
            and len(item) <= 6
            and all(entry is None or isinstance(entry, (bool, int, float, str)) for entry in item)
        ):
            compact[name] = [
                entry if not isinstance(entry, str) or len(entry) <= 80 else entry[:77] + "..."
                for entry in item
            ]
        else:
            compact[name] = "..."
    return compact


def _load_history(path: Path, warnings: list[str]) -> dict[str, Any]:
    summary: dict[str, Any] = {"total": 0, "entries": [], "truncated": False, "counts": []}
    if not path.is_file():
        return summary
    counts: Counter[tuple[str, str, str]] = Counter()
    entries: list[dict[str, Any]] = []
    total = 0
    truncated = False
    try:
        with path.open(encoding="utf-8") as stream:
            for raw_line in stream:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                total += 1
                stage = str(entry.get("stage_name") or "")
                action = str(entry.get("action") or "")
                raw_reason = entry.get("reason")
                reason = str(raw_reason) if raw_reason not in (None, "") else ""
                counts[(stage, action, reason)] += 1
                if len(entries) < MAX_HISTORY_ENTRIES:
                    entries.append(
                        {
                            "stage_name": stage,
                            "action": action,
                            "reason": reason or None,
                            "input_candidate_ids": _compact_ids(entry.get("input_candidate_ids")),
                            "output_candidate_ids": _compact_ids(entry.get("output_candidate_ids")),
                            "parameters": _compact_parameters(entry.get("parameters")),
                        }
                    )
                else:
                    truncated = True
    except (OSError, UnicodeDecodeError) as exc:
        warnings.append(f"event_history.jsonl kon niet gelezen worden: {exc}")
        return summary
    summary["total"] = total
    summary["entries"] = entries
    summary["truncated"] = truncated
    summary["counts"] = [
        {"stage_name": stage, "action": action, "reason": reason or None, "count": count}
        for (stage, action, reason), count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return summary


def diagnostics_summary(diag_dir: Path) -> dict[str, Any]:
    """Lees de diagnostics-map en geef een compacte, JSON-seriale samenvatting terug."""
    root = Path(diag_dir)
    if not root.is_dir():
        raise FileNotFoundError("diagnostics-map ontbreekt")
    warnings: list[str] = []
    artifacts = []
    for name in _ARTIFACT_NAMES:
        path = root / name
        if path.is_file():
            artifacts.append({"name": name, "size_bytes": path.stat().st_size})
    return {
        "run_metadata": _load_optional_json(root / "run_metadata.json", warnings),
        "audio_metadata": _load_optional_json(root / "audio_metadata.json", warnings),
        "stage_summary": _load_optional_json(root / "stage_summary.json", warnings),
        "rejected_notes": _load_rejected_notes(root / "rejected_notes.csv", warnings),
        "history": _load_history(root / "event_history.jsonl", warnings),
        "available_stages": [stage for stage in EVAL_STAGES if (root / f"{stage}.json").is_file()],
        "artifacts": artifacts,
        "warnings": warnings,
    }


def parse_onset_tolerances(raw: str | Sequence[str] | None) -> tuple[float, ...]:
    """Parse komma-/spatiegescheiden toleranties in ms, begrensd en gededupliceerd."""
    if raw is None:
        return DEFAULT_ONSET_TOLERANCES_MS
    if isinstance(raw, str):
        parts = [part for part in re.split(r"[,;\s]+", raw.strip()) if part]
    else:
        parts = [part.strip() for value in raw for part in str(value).split(",") if part.strip()]
    if not parts:
        return DEFAULT_ONSET_TOLERANCES_MS
    if len(parts) > MAX_ONSET_TOLERANCES:
        raise ValueError(f"Gebruik maximaal {MAX_ONSET_TOLERANCES} toleranties.")
    values: list[float] = []
    for part in parts:
        try:
            value = float(part)
        except ValueError as exc:
            raise ValueError(f"Ongeldige tolerantie {part!r}; gebruik getallen in ms.") from exc
        if not 0.0 < value <= MAX_ONSET_TOLERANCE_MS:
            raise ValueError(f"Toleranties moeten tussen 0 en {MAX_ONSET_TOLERANCE_MS:g} ms liggen.")
        if value not in values:
            values.append(value)
    return tuple(values)


def validate_reference_filename(filename: str) -> str:
    raw = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not raw:
        raise ValueError("Bestandsnaam ontbreekt.")
    if Path(raw).suffix.lower() != ".csv":
        raise ValueError("Referentie moet een CSV-bestand zijn (.csv).")
    stem = re.sub(r"[^\w.-]+", "_", Path(raw).stem, flags=re.UNICODE).strip("._")[:80]
    return (stem or "reference") + ".csv"


def run_stage_evaluation(
    diag_dir: Path,
    stage: str,
    reference_path: Path,
    tolerances: Sequence[float],
) -> dict[str, Any]:
    """Evalueer de voorspelling van één diagnostics-stage tegen een referentie-CSV."""
    if stage not in EVAL_STAGES:
        raise ValueError(f"Onbekende stage {stage!r}; kies uit: {', '.join(EVAL_STAGES)}.")
    predicted_path = Path(diag_dir) / f"{stage}.json"
    if not predicted_path.is_file():
        raise FileNotFoundError(f"Diagnostiekbestand voor stage {stage!r} ontbreekt.")
    try:
        from auritab.evaluation.metrics import evaluate_notes, load_predictions, load_reference_csv
    except ImportError as exc:
        raise EvaluationUnavailable("Evaluatie vereist de optionele extra 'evaluation' (scipy).") from exc
    try:
        reference = load_reference_csv(Path(reference_path))
    except ValueError as exc:
        raise ValueError(f"Referentie-CSV ongeldig: {exc}") from exc
    if not reference:
        raise ValueError("Referentie-CSV bevat geen noten.")
    try:
        predicted = load_predictions(predicted_path)
    except ValueError as exc:
        raise RuntimeError(f"Voorspelling kon niet gelezen worden: {exc}") from exc
    return evaluate_notes(reference, predicted, tuple(float(value) for value in tolerances))
