"""Controlled ablation matrix for transcription profile, onset assist and lead selection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from auritab.evaluation.cache import verify_model_output_cache
from auritab.evaluation.metrics import NoteEvent, evaluate_notes
from auritab.pipeline import TranscribeOptions, transcribe
from auritab.reference.evaluation import evaluate_reference_part
from auritab.reference.models import ReferencePart, ReferenceScore
from auritab.util.tuning import Tuning, parse_tuning


def ablation_matrix() -> list[dict[str, Any]]:
    """Fixed set of runs used to compare the experimental switches."""
    return [
        {"id": "A0", "profile": "default", "onset_assist": False, "lead_selection": "none"},
        {"id": "A1", "profile": "gypsy_jazz", "onset_assist": False, "lead_selection": "none"},
        {"id": "A2", "profile": "gypsy_jazz", "onset_assist": True, "lead_selection": "none"},
        {
            "id": "A3",
            "profile": "gypsy_jazz",
            "onset_assist": True,
            "lead_selection": "collapse_cluster",
        },
        {
            "id": "A4",
            "profile": "gypsy_jazz",
            "onset_assist": True,
            "lead_selection": "upper_cluster",
        },
    ]


def _reference_from_json(path: Path) -> ReferenceScore:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ReferenceScore.from_dict(data)


def _event_onset(event: dict[str, Any]) -> float | None:
    value = event.get("source_onset_s", event.get("onset_s"))
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _in_passage(rows: list[dict[str, Any]], start_s: float, end_s: float) -> list[dict[str, Any]]:
    """Restrict predictions to the same window as the reference passage."""
    selected: list[dict[str, Any]] = []
    for row in rows:
        onset = _event_onset(row)
        if onset is not None and start_s <= onset <= end_s:
            selected.append(row)
    return selected


def _timed_notes(reference: ReferenceScore) -> list[NoteEvent]:
    notes: list[NoteEvent] = []
    for part in reference.parts:
        for event in part.events:
            if event.onset_s is None:
                continue
            for note in event.notes:
                notes.append(
                    NoteEvent(
                        onset_s=float(event.onset_s),
                        offset_s=event.offset_s,
                        midi_pitch=note.midi_pitch,
                        string=note.string,
                        fret=note.fret,
                        technique=note.technique,
                    )
                )
    return notes


def _passage_metrics(
    references: list[NoteEvent],
    predictions: list[NoteEvent],
    *,
    start_s: float,
    end_s: float,
    tolerance_ms: float = 100.0,
) -> dict[str, Any]:
    if not references:
        return {
            "available": False,
            "reason": "Reference has no per-note onset_s timeline; use sequence metrics.",
        }
    refs = [note for note in references if start_s <= note.onset_s <= end_s]
    preds = [note for note in predictions if start_s <= note.onset_s <= end_s]
    report = evaluate_notes(
        refs,
        preds,
        (tolerance_ms,),
        audio_duration_s=end_s - start_s,
        use_mir_eval=False,
    )
    return {
        "available": True,
        "reference_notes": len(refs),
        "predicted_notes": len(preds),
        "tolerance_ms": tolerance_ms,
        "metrics": report["metrics_by_onset_tolerance_ms"][str(float(tolerance_ms))]["onset_plus_pitch"],
    }


def _single_reference_part(reference: ReferenceScore) -> ReferencePart:
    if len(reference.parts) != 1:
        raise ValueError(
            "Ablation sequence evaluation requires a reference with exactly one part; "
            f"got {len(reference.parts)} parts."
        )
    return reference.parts[0]


def _tuning_from_reference(reference: ReferenceScore) -> Tuning:
    # Validate loudly: silently falling back to standard tuning can hide a
    # broken reference and produce misleading metrics.
    return parse_tuning(",".join(reference.tuning))


def _prediction_events(rows: list[dict[str, Any]]) -> list[NoteEvent]:
    return [
        NoteEvent(
            onset_s=float(row.get("source_onset_s", row.get("onset_s", 0.0))),
            offset_s=row.get("source_offset_s", row.get("offset_s")),
            midi_pitch=int(row["midi_pitch"]),
        )
        for row in rows
    ]


def run_ablation(
    audio_path: Path,
    reference_json: Path,
    output_dir: Path,
    *,
    bpm: float = 180.0,
    cache_path: Path | None = None,
    passage_start_s: float = 0.0,
    passage_end_s: float = 4.2,
) -> dict[str, Any]:
    audio_path = Path(audio_path)
    reference_json = Path(reference_json)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    reference = _reference_from_json(reference_json)
    reference_part = _single_reference_part(reference)
    tuning = _tuning_from_reference(reference)
    total_reference_events = sum(len(part.events) for part in reference.parts)
    timed_reference_events = sum(
        1 for part in reference.parts for event in part.events if event.onset_s is not None
    )
    # Timing metrics are only valid when every reference event has an onset;
    # a partially timed reference would silently evaluate a subset.
    timed_reference_available = (
        total_reference_events > 0 and timed_reference_events == total_reference_events
    )
    timed_reference = _timed_notes(reference) if timed_reference_available else []
    digest = hashlib.sha256(audio_path.read_bytes()).hexdigest()
    resolved_cache_path = Path(cache_path).resolve() if cache_path is not None else None
    cache_check: dict[str, Any] = {
        "verified": False,
        "message": "disabled",
        "cache_path": None,
        "cache_sha256": None,
    }
    if resolved_cache_path is not None:
        cache_check = verify_model_output_cache(
            audio_path,
            TranscribeOptions(tuning=tuning, bpm=bpm),
            resolved_cache_path,
            output_dir / "cache_check",
        )
    cache_verified = bool(cache_check["verified"])
    cache_message = str(cache_check["message"])
    results: list[dict[str, Any]] = []
    for run in ablation_matrix():
        run_dir = output_dir / run["id"]
        options = TranscribeOptions(
            tuning=tuning,
            bpm=bpm,
            profile=run["profile"],
            onset_assist=run["onset_assist"],
            lead_selection=run["lead_selection"],
            diagnostics=True,
            model_output_cache_path=resolved_cache_path if cache_verified else None,
            workdir=run_dir / "work",
        )
        result = transcribe(audio_path, options)
        if result.diagnostics_dir is None:
            raise RuntimeError("diagnostics=True should produce a diagnostics directory")
        cleaned_rows = json.loads((result.diagnostics_dir / "cleaned_notes.json").read_text(encoding="utf-8"))
        assigned_rows = json.loads(
            (result.diagnostics_dir / "assigned_notes.json").read_text(encoding="utf-8")
        )
        passage_rows = _in_passage(cleaned_rows, passage_start_s, passage_end_s)
        sequence = evaluate_reference_part(reference_part, passage_rows)
        if timed_reference_available:
            passage = _passage_metrics(
                timed_reference,
                _prediction_events(passage_rows),
                start_s=passage_start_s,
                end_s=passage_end_s,
            )
        else:
            unavailable_reason = (
                "Reference has no per-note onset_s timeline; use sequence metrics."
                if timed_reference_events == 0
                else (
                    f"Reference has onset_s for only {timed_reference_events}/{total_reference_events} "
                    "events; timing metrics require complete coverage."
                )
            )
            passage = {"available": False, "reason": unavailable_reason}
        results.append(
            {
                **run,
                "notes_in_score": result.score.n_notes,
                "cleaned_events": len(cleaned_rows),
                "assigned_events": len(assigned_rows),
                "cleaned_events_in_passage": len(passage_rows),
                "sequence_exact_matches": sequence["exact_matches"],
                "sequence_edit_distance": sequence["edit_distance"],
                "sequence_candidate_coverage": sequence["candidate_coverage"]["candidate_pitch_coverage"],
                "sequence_missing_reference_notes": sequence["candidate_coverage"][
                    "missing_reference_note_count"
                ],
                "sequence_extra_candidate_notes": sequence["candidate_coverage"][
                    "extra_candidate_note_count"
                ],
                "passage": passage,
            }
        )
    report = {
        "schema": "auritab.profile-ablation/1",
        "audio_path": str(audio_path.resolve()),
        "audio_sha256": digest,
        "reference": str(reference_json.resolve()),
        "bpm": bpm,
        "model_output_cache_requested": str(resolved_cache_path) if resolved_cache_path else None,
        "model_output_cache": cache_check["cache_path"],
        "model_output_cache_sha256": cache_check["cache_sha256"],
        "cache_verified": cache_verified,
        "cache_message": cache_message,
        "passage_bounds_s": [passage_start_s, passage_end_s],
        "timed_reference_available": timed_reference_available,
        "reference_event_count": total_reference_events,
        "timed_reference_event_count": timed_reference_events,
        "runs": results,
    }
    (output_dir / "ablation.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


__all__ = ["ablation_matrix", "run_ablation"]
