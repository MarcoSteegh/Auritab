"""Stap 1: notendetectie met Basic Pitch (ONNX Runtime waar mogelijk)."""

from __future__ import annotations

import contextlib
import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from auritab.errors import AuritabError

# TensorFlow is stil houden vóór basic_pitch het importeert.
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")


@dataclass(slots=True)
class RawNote:
    """Een gedetecteerde noot, nog zonder snaar/fret."""

    onset_s: float
    offset_s: float
    midi: int
    amplitude: float
    bend_cents: tuple[float, ...] = ()

    @property
    def duration_s(self) -> float:
        return max(0.0, self.offset_s - self.onset_s)


def _model_path() -> Path | str:
    """Kies het ONNX-model als onnxruntime beschikbaar is (sneller op CPU)."""
    import basic_pitch

    base = Path(basic_pitch.ICASSP_2022_MODEL_PATH)
    onnx = Path(str(base) + ".onnx")
    try:
        import onnxruntime  # noqa: F401

        if onnx.exists():
            return onnx
    except Exception:  # pragma: no cover - valt terug op het standaardmodel
        pass
    return base


def transcribe_notes(
    wav_path: Path,
    onset_threshold: float = 0.5,
    frame_threshold: float = 0.3,
    minimum_note_length_ms: float = 127.7,
) -> list[RawNote]:
    """Detecteert noten in een mono WAV-bestand."""
    try:
        from basic_pitch.inference import predict
    except Exception as exc:  # pragma: no cover - afhankelijk van omgeving
        raise AuritabError(
            "E_MODEL", f"Basic Pitch kon niet geladen worden: {exc}"
        ) from exc

    try:
        # Basic Pitch print "Predicting MIDI for ..." naar stdout; dat mag de
        # NDJSON-stream van de CLI/sidecar niet vervuilen.
        with contextlib.redirect_stdout(io.StringIO()):
            _model_output, _midi, note_events = predict(
                str(wav_path),
                model_or_model_path=_model_path(),
                onset_threshold=onset_threshold,
                frame_threshold=frame_threshold,
                minimum_note_length=minimum_note_length_ms,
            )
    except Exception as exc:
        raise AuritabError("E_MODEL", f"Transcriptie mislukte: {exc}") from exc

    notes: list[RawNote] = []
    for event in note_events:
        note = _normalise_event(event)
        if note is not None:
            notes.append(note)

    notes.sort(key=lambda n: (n.onset_s, n.midi))
    return notes


def _normalise_event(event: Any) -> RawNote | None:
    """Basic Pitch geeft (start, end, pitch, amplitude, bend) of varianten daarvan."""
    if not isinstance(event, (tuple, list)) or len(event) < 4:
        return None
    start, end, pitch, amplitude = event[0], event[1], event[2], event[3]
    bend = event[4] if len(event) > 4 and event[4] is not None else ()
    try:
        bend_cents = tuple(float(x) for x in bend)
    except (TypeError, ValueError):
        bend_cents = ()
    try:
        return RawNote(
            onset_s=float(start),
            offset_s=float(end),
            midi=int(round(float(pitch))),
            amplitude=float(amplitude),
            bend_cents=bend_cents,
        )
    except (TypeError, ValueError):
        return None
