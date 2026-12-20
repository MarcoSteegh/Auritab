"Serializable, non-destructive event history and run diagnostics."

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(slots=True)
class EventRecord:
    candidate_id: str
    processed_onset_s: float
    processed_offset_s: float
    source_onset_s: float
    source_offset_s: float
    midi_pitch: int
    model_amplitude: float
    pitch_bend_cents: list[float]
    detection_source: str = "basic_pitch"
    processing_stage: str = "detector"
    parent_candidate_ids: list[str] | None = None
    raw_onset_s: float | None = None
    raw_offset_s: float | None = None
    model_frame_onset_s: float | None = None
    model_frame_offset_s: float | None = None
    string: int | None = None
    fret: int | None = None

    @classmethod
    def from_note(cls, note: Any) -> EventRecord:
        return cls(
            candidate_id=note.candidate_id,
            processed_onset_s=float(note.onset_s),
            processed_offset_s=float(note.offset_s),
            model_frame_onset_s=float(note.raw_onset_s if note.raw_onset_s is not None else note.onset_s),
            model_frame_offset_s=float(note.raw_offset_s if note.raw_offset_s is not None else note.offset_s),
            source_onset_s=float(note.source_onset_s),
            source_offset_s=float(note.source_offset_s),
            midi_pitch=int(note.midi),
            model_amplitude=float(note.amplitude),
            pitch_bend_cents=list(note.bend_cents),
            detection_source=note.detection_source,
            processing_stage=note.processing_stage,
            parent_candidate_ids=list(note.parent_candidate_ids),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HistoryEntry:
    stage_name: str
    input_candidate_ids: list[str]
    output_candidate_ids: list[str]
    action: str
    reason: str | None
    parameters: dict[str, Any]
    original_event_values: dict[str, Any] | None
    resulting_event_values: dict[str, Any] | None


def json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, default=json_default) + "\n", encoding="utf-8"
    )


def write_diagnostics(
    workdir: Path,
    *,
    run_metadata: dict[str, Any],
    audio_metadata: dict[str, Any],
    raw_notes: list[Any],
    cleaned_notes: list[Any],
    clustered_notes: list[list[Any]],
    quantized_notes: list[dict[str, Any]],
    assigned_notes: list[dict[str, Any]],
    history: list[HistoryEntry],
    stage_summary: dict[str, Any],
) -> Path:
    root = Path(workdir) / "diagnostics"
    root.mkdir(parents=True, exist_ok=True)
    note_dicts = {
        "raw_notes.json": [EventRecord.from_note(n).to_dict() for n in raw_notes],
        "cleaned_notes.json": [EventRecord.from_note(n).to_dict() for n in cleaned_notes],
        "clustered_notes.json": [
            {
                "cluster_index": i,
                "onset_s": cluster[0].onset_s if cluster else None,
                "candidate_ids": [n.candidate_id for n in cluster],
                "events": [EventRecord.from_note(n).to_dict() for n in cluster],
            }
            for i, cluster in enumerate(clustered_notes)
        ],
        "quantized_notes.json": quantized_notes,
        "assigned_notes.json": assigned_notes,
    }
    write_json(root / "run_metadata.json", run_metadata)
    write_json(root / "audio_metadata.json", audio_metadata)
    for name, value in note_dicts.items():
        write_json(root / name, value)
    with (root / "event_history.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for entry in history:
            stream.write(json.dumps(asdict(entry), ensure_ascii=False, default=json_default) + "\n")

    with (root / "rejected_notes.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "candidate_id",
                "stage_name",
                "reason",
                "midi_pitch",
                "source_onset_s",
                "source_offset_s",
            ],
        )
        writer.writeheader()
        for entry in history:
            if entry.action not in {"REJECT", "UNPLAYABLE"}:
                continue
            original = entry.original_event_values or {}
            for candidate_id in entry.input_candidate_ids:
                writer.writerow(
                    {
                        "candidate_id": candidate_id,
                        "stage_name": entry.stage_name,
                        "reason": entry.reason or "",
                        "midi_pitch": original.get("midi_pitch", ""),
                        "source_onset_s": original.get("source_onset_s", ""),
                        "source_offset_s": original.get("source_offset_s", ""),
                    }
                )
    write_json(root / "stage_summary.json", stage_summary)
    return root


def note_values(note: Any) -> dict[str, Any]:
    return EventRecord.from_note(note).to_dict()
