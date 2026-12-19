"""Kanoniek scoremodel (auritab.score/1) met JSON-serialisatie."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from auritab import SCHEMA_ID, __version__
from auritab.errors import AuritabError
from auritab.util.tuning import Tuning, midi_to_name, parse_note

_EPS = 1e-6


@dataclass(slots=True)
class Note:
    """Eén noot op een snaar/fret."""

    string: int  # 0 = hoogste snaar (bovenste tablijn) ... n-1 = laagste
    fret: int
    midi: int
    velocity: float = 0.8
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "string": self.string,
            "fret": self.fret,
            "midi": self.midi,
            "velocity": round(float(self.velocity), 4),
            "confidence": round(float(self.confidence), 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Note":
        return cls(
            string=int(data["string"]),
            fret=int(data["fret"]),
            midi=int(data["midi"]),
            velocity=float(data.get("velocity", 0.8)),
            confidence=float(data.get("confidence", 1.0)),
        )


@dataclass(slots=True)
class Event:
    """Een noot of akkoord op één onset, in kwartnoten vanaf de maatstart."""

    onset: float
    duration: float
    notes: list[Note] = field(default_factory=list)
    # Doorgebonden over een maatgrens (of een niet-puntdeelbare duur).
    tie_start: bool = False
    tie_stop: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "onset": round(float(self.onset), 6),
            "duration": round(float(self.duration), 6),
            "notes": [n.to_dict() for n in self.notes],
        }
        if self.tie_start:
            data["tie_start"] = True
        if self.tie_stop:
            data["tie_stop"] = True
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(
            onset=float(data["onset"]),
            duration=float(data["duration"]),
            notes=[Note.from_dict(n) for n in data["notes"]],
            tie_start=bool(data.get("tie_start", False)),
            tie_stop=bool(data.get("tie_stop", False)),
        )


@dataclass(slots=True)
class Measure:
    index: int
    beats: list[Event] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"index": self.index, "beats": [b.to_dict() for b in self.beats]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Measure":
        return cls(
            index=int(data["index"]),
            beats=[Event.from_dict(b) for b in data["beats"]],
        )


@dataclass(slots=True)
class Score:
    tuning: Tuning
    capo: int = 0
    tempo: float = 120.0
    time_signature: tuple[int, int] = (4, 4)
    title: str = "Untitled"
    source: str = ""
    measures: list[Measure] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    # --- afgeleiden -----------------------------------------------------

    @property
    def beats_per_measure(self) -> float:
        num, den = self.time_signature
        return num * 4.0 / den

    @property
    def n_notes(self) -> int:
        return sum(len(b.notes) for m in self.measures for b in m.beats)

    # --- serialisatie ---------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_ID,
            "meta": {
                "title": self.title,
                "source": self.source,
                "generator": f"auritab {__version__}",
                "created": self.created,
            },
            "tuning": self.tuning.note_names(),
            "tuning_name": self.tuning.name,
            "capo": self.capo,
            "tempo": round(float(self.tempo), 3),
            "time_signature": [int(self.time_signature[0]), int(self.time_signature[1])],
            "measures": [m.to_dict() for m in self.measures],
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Score":
        if data.get("schema") != SCHEMA_ID:
            raise AuritabError(
                "E_SCORE",
                f"Onbekend schema {data.get('schema')!r}; verwacht {SCHEMA_ID!r}.",
            )
        meta = data.get("meta", {})
        tuning_midi = tuple(parse_note(name) for name in data["tuning"])
        return cls(
            tuning=Tuning(data.get("tuning_name", "Custom"), tuning_midi),
            capo=int(data.get("capo", 0)),
            tempo=float(data["tempo"]),
            time_signature=(int(data["time_signature"][0]), int(data["time_signature"][1])),
            title=str(meta.get("title", "Untitled")),
            source=str(meta.get("source", "")),
            measures=[Measure.from_dict(m) for m in data["measures"]],
            warnings=list(data.get("warnings", [])),
            created=str(meta.get("created", "")),
        )

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "Score":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AuritabError("E_SCORE", f"Ongeldige JSON: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def load(cls, path: Path) -> "Score":
        path = Path(path)
        if not path.exists():
            raise AuritabError("E_INPUT", f"Scorebestand bestaat niet: {path}")
        return cls.from_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json() + "\n", encoding="utf-8")


def validate_score(score: Score) -> None:
    """Controleert invarianten; gooit AuritabError met code E_SCORE."""
    if not score.measures:
        raise AuritabError("E_SCORE", "De score bevat geen maten.")
    if score.tempo <= 0:
        raise AuritabError("E_SCORE", "Tempo moet groter dan 0 zijn.")
    num, den = score.time_signature
    if num <= 0 or den not in (1, 2, 4, 8, 16, 32):
        raise AuritabError("E_SCORE", f"Ongeldige maatsoort {num}/{den}.")
    if not 0 <= score.capo <= 24:
        raise AuritabError("E_SCORE", "Capo moet tussen 0 en 24 liggen.")

    per_measure = score.beats_per_measure
    n_strings = score.tuning.n_strings
    for measure in score.measures:
        previous_end = 0.0
        for beat in sorted(measure.beats, key=lambda b: b.onset):
            if beat.onset < -_EPS or beat.onset >= per_measure + _EPS:
                raise AuritabError(
                    "E_SCORE",
                    f"Maat {measure.index + 1}: onset {beat.onset} valt buiten de maat.",
                )
            if beat.duration <= 0:
                raise AuritabError(
                    "E_SCORE", f"Maat {measure.index + 1}: nootduur moet positief zijn."
                )
            if beat.onset + beat.duration > per_measure + _EPS:
                raise AuritabError(
                    "E_SCORE",
                    f"Maat {measure.index + 1}: noot loopt voorbij het maateinde.",
                )
            if beat.onset < previous_end - _EPS:
                raise AuritabError(
                    "E_SCORE", f"Maat {measure.index + 1}: overlappende noten."
                )
            previous_end = beat.onset + beat.duration
            if not beat.notes:
                raise AuritabError(
                    "E_SCORE", f"Maat {measure.index + 1}: lege beat zonder noten."
                )
            for note in beat.notes:
                if not 0 <= note.string < n_strings:
                    raise AuritabError(
                        "E_SCORE",
                        f"Snaar {note.string} bestaat niet (0..{n_strings - 1}).",
                    )
                if not 0 <= note.fret <= 24:
                    raise AuritabError("E_SCORE", f"Fret {note.fret} buiten bereik 0..24.")
                if not 0 <= note.midi <= 127:
                    raise AuritabError("E_SCORE", f"MIDI {note.midi} buiten bereik.")
                if not 0.0 <= note.velocity <= 1.0:
                    raise AuritabError("E_SCORE", "Velocity moet tussen 0 en 1 liggen.")
                if not 0.0 <= note.confidence <= 1.0:
                    raise AuritabError("E_SCORE", "Confidence moet tussen 0 en 1 liggen.")


__all__ = [
    "Event",
    "Measure",
    "Note",
    "Score",
    "midi_to_name",
    "validate_score",
]
