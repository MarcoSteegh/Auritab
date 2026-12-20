"""Stap 1: notendetectie met Basic Pitch (ONNX Runtime waar mogelijk)."""

from __future__ import annotations

import contextlib
import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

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
    candidate_id: str = ""
    source_onset_s: float | None = None
    source_offset_s: float | None = None
    raw_onset_s: float | None = None
    raw_offset_s: float | None = None
    detection_source: str = "basic_pitch"
    processing_stage: str = "detector"
    parent_candidate_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.raw_onset_s is None:
            self.raw_onset_s = float(self.onset_s)
        if self.raw_offset_s is None:
            self.raw_offset_s = float(self.offset_s)
        if self.source_onset_s is None:
            self.source_onset_s = float(self.onset_s)
        if self.source_offset_s is None:
            self.source_offset_s = float(self.offset_s)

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
    *,
    source_time_offset_s: float = 0.0,
    model_output_path: Path | None = None,
    model_output_cache_path: Path | None = None,
    cache_allowed: bool = True,
) -> list[RawNote]:
    """Detecteert noten in een mono WAV-bestand."""
    try:
        from basic_pitch.inference import predict
    except Exception as exc:  # pragma: no cover - afhankelijk van omgeving
        raise AuritabError("E_MODEL", f"Basic Pitch kon niet geladen worden: {exc}") from exc

    try:
        model_output = None
        if cache_allowed and model_output_cache_path is not None and model_output_cache_path.exists():
            with np.load(model_output_cache_path, allow_pickle=False) as cached:
                model_output = {key: cached[key] for key in cached.files}
        if model_output is None:
            # Basic Pitch print "Predicting MIDI for ..." naar stdout.
            with contextlib.redirect_stdout(io.StringIO()):
                model_output, _midi, note_events = predict(
                    str(wav_path),
                    model_or_model_path=_model_path(),
                    onset_threshold=onset_threshold,
                    frame_threshold=frame_threshold,
                    minimum_note_length=minimum_note_length_ms,
                )
            if model_output_cache_path is not None:
                model_output_cache_path.parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(model_output_cache_path, **model_output)
        else:
            from basic_pitch.constants import AUDIO_SAMPLE_RATE, FFT_HOP
            from basic_pitch.note_creation import model_output_to_notes

            minimum_frames = int(np.round(minimum_note_length_ms / 1000 * (AUDIO_SAMPLE_RATE / FFT_HOP)))
            with contextlib.redirect_stdout(io.StringIO()):
                _midi, note_events = model_output_to_notes(
                    model_output,
                    onset_thresh=onset_threshold,
                    frame_thresh=frame_threshold,
                    min_note_len=minimum_frames,
                )
        if model_output_path is not None:
            model_output_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(model_output_path, **model_output)
    except Exception as exc:
        raise AuritabError("E_MODEL", f"Transcriptie mislukte: {exc}") from exc

    notes: list[RawNote] = []
    for index, event in enumerate(note_events):
        note = _normalise_event(event)
        if note is not None:
            note.candidate_id = f"bp-{index:06d}"
            note.raw_onset_s = float(note.onset_s)
            note.raw_offset_s = float(note.offset_s)
            note.source_onset_s = note.onset_s + source_time_offset_s
            note.source_offset_s = note.offset_s + source_time_offset_s
            notes.append(note)

    notes.sort(key=lambda n: (n.onset_s, n.midi, n.candidate_id))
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
            midi=round(float(pitch)),
            amplitude=float(amplitude),
            bend_cents=bend_cents,
        )
    except (TypeError, ValueError):
        return None
