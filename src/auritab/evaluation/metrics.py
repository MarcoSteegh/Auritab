"One-to-one transcription metrics using absolute-second event times."

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, overload

import numpy as np
from scipy.optimize import linear_sum_assignment


@dataclass(slots=True)
class NoteEvent:
    onset_s: float
    offset_s: float | None
    midi_pitch: int
    string: int | None = None
    fret: int | None = None
    technique: str | None = None
    candidate_id: str | None = None
    raw_onset_s: float | None = None


@overload
def _number(value: Any, name: str, optional: Literal[False] = False) -> float: ...


@overload
def _number(value: Any, name: str, optional: Literal[True]) -> float | None: ...


def _number(value: Any, name: str, optional: bool = False) -> float | None:
    if value is None or value == "":
        if optional:
            return None
        raise ValueError(f"Missing required {name}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def load_reference_csv(path: Path) -> list[NoteEvent]:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"onset_s", "midi_pitch"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Reference CSV requires columns: {', '.join(sorted(required))}")
        events = []
        for row in reader:
            events.append(
                NoteEvent(
                    onset_s=float(_number(row["onset_s"], "onset_s")),
                    offset_s=_number(row.get("offset_s"), "offset_s", optional=True),
                    midi_pitch=int(float(_number(row["midi_pitch"], "midi_pitch"))),
                    string=int(row["string"]) if row.get("string") not in (None, "") else None,
                    fret=int(row["fret"]) if row.get("fret") not in (None, "") else None,
                    technique=row.get("technique") or None,
                )
            )
    return events


def _event_from_mapping(row: dict[str, Any], index: int = 0) -> NoteEvent:
    onset = row.get("source_onset_s", row.get("onset_s"))
    offset = row.get("source_offset_s", row.get("offset_s"))
    pitch = row.get("midi_pitch", row.get("midi", row.get("pitch")))
    return NoteEvent(
        onset_s=float(_number(onset, "onset_s")),
        offset_s=_number(offset, "offset_s", optional=True),
        midi_pitch=int(float(_number(pitch, "midi_pitch"))),
        string=int(row["string"]) if row.get("string") not in (None, "") else None,
        fret=int(row["fret"]) if row.get("fret") not in (None, "") else None,
        technique=row.get("technique") or None,
        candidate_id=str(row.get("candidate_id", index)),
        raw_onset_s=float(_number(row.get("raw_onset_s", onset), "raw_onset_s")),
    )


def load_predictions(path: Path) -> list[NoteEvent]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return [_event_from_mapping(row, i) for i, row in enumerate(csv.DictReader(stream))]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        rows = data.get("events", data.get("notes", data.get("raw_notes", [])))
    elif isinstance(data, list):
        rows = data
    else:
        raise ValueError("Predictions JSON must be an object or list")
    flattened: list[dict[str, Any]] = []

    def collect(row: Any) -> None:
        if isinstance(row, dict) and isinstance(row.get("events"), list):
            for event in row["events"]:
                collect(event)
            return
        if isinstance(row, dict) and isinstance(row.get("notes"), list):
            # Akkoord-event: flatten naar losse noten en deel de event-timing.
            shared = {key: value for key, value in row.items() if key != "notes"}
            for note in row["notes"]:
                if isinstance(note, dict):
                    collect({**shared, **{k: v for k, v in note.items() if v is not None}})
                else:
                    collect({**shared, "midi_pitch": note})
            return
        if isinstance(row, dict) and any(key in row for key in ("midi_pitch", "midi", "pitch")):
            flattened.append(row)
            return
        raise ValueError(f"Unsupported prediction event: {row!r}")

    for row in rows:
        collect(row)
    return [_event_from_mapping(row, i) for i, row in enumerate(flattened)]


def _one_to_one_match(
    references: list[NoteEvent],
    predictions: list[NoteEvent],
    tolerance_s: float,
    pitch_required: bool,
    offset_tolerance_s: float | None = None,
) -> list[tuple[int, int]]:
    if not references:
        return []
    if not predictions:
        return []
    costs = np.full((len(references), len(predictions)), 1e6, dtype=float)
    for ri, reference in enumerate(references):
        for pi, prediction in enumerate(predictions):
            onset_error = abs(reference.onset_s - prediction.onset_s)
            offset_ok = (
                offset_tolerance_s is None
                or reference.offset_s is None
                or prediction.offset_s is None
                or abs(float(reference.offset_s) - float(prediction.offset_s)) <= offset_tolerance_s
            )
            if (
                onset_error <= tolerance_s
                and offset_ok
                and (not pitch_required or reference.midi_pitch == prediction.midi_pitch)
            ):
                costs[ri, pi] = onset_error + pi * 1e-12 + ri * 1e-15
    rows, cols = linear_sum_assignment(costs)
    return [(int(r), int(c)) for r, c in zip(rows, cols, strict=True) if costs[r, c] < 1e5]


def match_notes_one_to_one(
    references: list[NoteEvent],
    predictions: list[NoteEvent],
    tolerance_s: float,
    *,
    pitch_required: bool = True,
    offset_tolerance_s: float | None = None,
) -> list[tuple[int, int]]:
    """Publieke wrapper rond de bestaande één-op-één matcher voor hergebruik."""
    return _one_to_one_match(
        references,
        predictions,
        tolerance_s,
        pitch_required=pitch_required,
        offset_tolerance_s=offset_tolerance_s,
    )


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def _percentiles(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"p50": None, "p90": None, "p95": None}
    return {
        name: float(np.percentile(values, percentile))
        for name, percentile in (("p50", 50), ("p90", 90), ("p95", 95))
    }


def evaluate_notes(
    references: list[NoteEvent],
    predictions: list[NoteEvent],
    onset_tolerances_ms: tuple[float, ...] = (10.0, 25.0, 50.0),
    *,
    audio_duration_s: float | None = None,
    use_mir_eval: bool = True,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "reference_note_count": len(references),
        "predicted_note_count": len(predictions),
        "time_unit": "seconds",
        "pitch_unit": "MIDI",
        "metrics_by_onset_tolerance_ms": {},
        "offset_metrics": {},
        "diagnostic_onset_matching": {},
    }
    duration = (
        audio_duration_s
        if audio_duration_s is not None
        else max([e.offset_s or e.onset_s for e in references + predictions] + [0.0])
    )
    for tolerance_ms in onset_tolerances_ms:
        tolerance_s = tolerance_ms / 1000.0
        onset_pairs = _one_to_one_match(references, predictions, tolerance_s, pitch_required=False)
        pitch_pairs = _one_to_one_match(references, predictions, tolerance_s, pitch_required=True)
        errors = [abs(references[r].onset_s - predictions[p].onset_s) for r, p in onset_pairs]
        raw_errors: list[float] = []
        for r, p in onset_pairs:
            ref_raw = references[r].raw_onset_s
            pred_raw = predictions[p].raw_onset_s
            if ref_raw is not None and pred_raw is not None:
                raw_errors.append(abs(ref_raw - pred_raw))
        pitch = _prf(
            len(pitch_pairs), len(predictions) - len(pitch_pairs), len(references) - len(pitch_pairs)
        )
        section: dict[str, Any] = {
            "onset_only": _prf(
                len(onset_pairs), len(predictions) - len(onset_pairs), len(references) - len(onset_pairs)
            ),
            "onset_plus_pitch": pitch,
            "matched_onset_error_s": {
                "median": float(np.median(errors)) if errors else None,
                "percentiles": _percentiles(errors),
            },
            "raw_onset_error_s": {
                "median": float(np.median(raw_errors)) if raw_errors else None,
                "percentiles": _percentiles(raw_errors),
            },
            "additional_notes_per_minute": (pitch["false_positives"] / duration * 60.0)
            if duration > 0
            else None,
            "missed_note_percentage": (100.0 * pitch["false_negatives"] / len(references))
            if references
            else 0.0,
        }
        if use_mir_eval and references and predictions:
            try:
                if any(event.offset_s is None for event in references + predictions):
                    raise ValueError("mir_eval overlap requires labeled offsets")
                from mir_eval import transcription

                ref_with_offsets = [n for n in references if n.offset_s is not None]
                pred_with_offsets = [n for n in predictions if n.offset_s is not None]
                ref_intervals = np.array([[n.onset_s, n.offset_s] for n in ref_with_offsets])
                ref_pitches = np.array([n.midi_pitch for n in ref_with_offsets], dtype=float)
                pred_intervals = np.array([[n.onset_s, n.offset_s] for n in pred_with_offsets])
                pred_pitches = np.array([n.midi_pitch for n in pred_with_offsets], dtype=float)
                if len(ref_intervals) and len(pred_intervals):
                    from mir_eval.util import midi_to_hz

                    ref_hz = midi_to_hz(ref_pitches)
                    pred_hz = midi_to_hz(pred_pitches)
                    section["mir_eval_transcription"] = dict(
                        zip(
                            ("precision", "recall", "f1"),
                            transcription.precision_recall_f1_overlap(
                                ref_intervals,
                                ref_hz,
                                pred_intervals,
                                pred_hz,
                                onset_tolerance=tolerance_s,
                            ),
                            strict=True,
                        )
                    )
            except ImportError:
                section["mir_eval_transcription"] = None
            except ValueError:
                section["mir_eval_transcription"] = None
        tolerance_key = str(float(tolerance_ms))
        report["metrics_by_onset_tolerance_ms"][tolerance_key] = section
        diagnostic_matches = _one_to_one_match(references, predictions, tolerance_s, pitch_required=False)
        octave = semitone = 0
        for ri, pi in diagnostic_matches:
            difference = predictions[pi].midi_pitch - references[ri].midi_pitch
            if abs(difference) >= 12 and difference % 12 == 0:
                octave += 1
            elif difference != 0:
                semitone += 1
        report["diagnostic_onset_matching"][tolerance_key] = {
            "onset_matched_count": len(diagnostic_matches),
            "octave_errors": octave,
            "semitone_errors": semitone,
        }

        offset_references = [(i, e) for i, e in enumerate(references) if e.offset_s is not None]
        offset_predictions = [(i, e) for i, e in enumerate(predictions) if e.offset_s is not None]
        if offset_references and offset_predictions:
            ref_subset = [e for _, e in offset_references]
            pred_subset = [e for _, e in offset_predictions]
            offset_pairs = _one_to_one_match(
                ref_subset, pred_subset, tolerance_s, pitch_required=True, offset_tolerance_s=tolerance_s
            )
            offset_ok = offset_pairs
            report["offset_metrics"][tolerance_key] = {
                **_prf(len(offset_ok), len(pred_subset) - len(offset_ok), len(ref_subset) - len(offset_ok)),
                "offset_tolerance_ms": tolerance_ms,
            }
        else:
            report["offset_metrics"][tolerance_key] = None
        report.setdefault("string_accuracy", None)
        report.setdefault("fret_accuracy", None)
        report.setdefault("joint_string_fret_accuracy", None)
        if (
            pitch_pairs
            and all(n.string is not None for n in references)
            and all(n.string is not None for n in predictions)
        ):
            string_correct = sum(references[r].string == predictions[p].string for r, p in pitch_pairs)
            report["string_accuracy"] = string_correct / len(pitch_pairs)
        if (
            pitch_pairs
            and all(n.fret is not None for n in references)
            and all(n.fret is not None for n in predictions)
        ):
            fret_correct = sum(references[r].fret == predictions[p].fret for r, p in pitch_pairs)
            report["fret_accuracy"] = fret_correct / len(pitch_pairs)
            if all(n.string is not None for n in references) and all(
                n.string is not None for n in predictions
            ):
                joint_correct = sum(
                    references[r].fret == predictions[p].fret
                    and references[r].string == predictions[p].string
                    for r, p in pitch_pairs
                )
                report["joint_string_fret_accuracy"] = joint_correct / len(pitch_pairs)
    report["duplicate_events"] = max(
        0, len(predictions) - len({(round(n.onset_s, 6), n.midi_pitch) for n in predictions})
    )
    return report


def write_report(report: dict[str, Any], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".csv":
        rows = []
        for tolerance, metrics in report["metrics_by_onset_tolerance_ms"].items():
            for kind in ("onset_only", "onset_plus_pitch"):
                rows.append({"onset_tolerance_ms": tolerance, "metric": kind, **metrics[kind]})
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=rows[0].keys() if rows else ["onset_tolerance_ms", "metric"]
            )
            writer.writeheader()
            writer.writerows(rows)
    else:
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
