"Versioned reference data, intentionally independent of audio inference."

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

REFERENCE_SCHEMA = "auritab.reference/1"
SOURCE_TYPES = {"manual", "imported", "automatically_extracted", "automatically_aligned", "manually_verified"}
PART_ROLES = {"lead", "rhythm", "unknown"}


@dataclass(slots=True)
class ReferenceNote:
    midi_pitch: int
    string: int | None = None
    fret: int | None = None
    technique: str | None = None


@dataclass(slots=True)
class ReferenceEvent:
    id: str
    sequence_index: int
    measure_index: int | None
    notes: list[ReferenceNote]
    onset_beats: float | None = None
    duration_beats: float | None = None
    onset_s: float | None = None
    offset_s: float | None = None
    annotation_confidence: float | None = None


@dataclass(slots=True)
class ReferencePart:
    id: str
    role: str
    events: list[ReferenceEvent] = field(default_factory=list)


@dataclass(slots=True)
class ReferenceScore:
    id: str
    title: str
    source_audio: str | None
    source_pdf: str | None
    tuning: list[str]
    capo: int | None
    tempo: float | None
    time_signature: tuple[int, int] | None
    source_type: str
    annotation_type: str
    fingering_type: str
    parts: list[ReferencePart]
    validation_status: str = "unverified"
    schema: str = REFERENCE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["time_signature"] = list(self.time_signature) if self.time_signature else None
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReferenceScore:
        if data.get("schema") != REFERENCE_SCHEMA:
            raise ValueError(f"Unsupported reference schema: {data.get('schema')!r}")
        parts = []
        for part_data in data.get("parts", []):
            events = [
                ReferenceEvent(
                    **{
                        **event,
                        "notes": [ReferenceNote(**note) for note in event.get("notes", [])],
                    }
                )
                for event in part_data.get("events", [])
            ]
            parts.append(ReferencePart(id=part_data["id"], role=part_data["role"], events=events))
        time_signature = data.get("time_signature")
        return cls(
            id=data["id"],
            title=data.get("title", ""),
            source_audio=data.get("source_audio"),
            source_pdf=data.get("source_pdf"),
            tuning=list(data.get("tuning", [])),
            capo=data.get("capo"),
            tempo=data.get("tempo"),
            time_signature=tuple(time_signature) if time_signature else None,
            source_type=data.get("source_type", "imported"),
            annotation_type=data.get("annotation_type", "manual"),
            fingering_type=data.get("fingering_type", "unknown"),
            parts=parts,
            validation_status=data.get("validation_status", "unverified"),
            schema=REFERENCE_SCHEMA,
        )
