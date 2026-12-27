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

ONSET_ASSIST_SELECTIONS = frozenset({"highest_note_activation", "highest_onset"})
ONSET_ASSIST_SELECTIONS_TEXT = "highest_note_activation of highest_onset"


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


def _recover_from_onsets(
    model_output: dict[str, Any],
    notes: list[RawNote],
    *,
    min_onset_activation: float = 0.55,
    onset_window_s: float = 0.08,
    min_note_activation: float = 0.05,
    max_candidates_per_onset: int = 1,
    selection: str = "highest_note_activation",
) -> list[RawNote]:
    """Recover short/weak notes that Basic Pitch's decoder dropped.

    Basic Pitch only emits a note when the frame activation stays above
    ``frame_threshold`` for ``minimum_note_length``. Fast gypsy-jazz melody
    notes often have a strong onset peak but a frame activation that never
    reaches that threshold, so the decoder silently drops them. This pass
    looks for strong onset peaks that are not already covered by a decoded
    note and reinstates one short event per onset.

    Known limitations: the pitch window is MIDI 55-76 (G3-E5), the onset
    grouping window is 80 ms, and recovered amplitudes are note activations,
    so recoveries below ``min_amplitude`` in the clean stage are still dropped.
    """
    onset = model_output.get("onset")
    note_act = model_output.get("note")
    if onset is None or note_act is None:
        return []
    from basic_pitch.constants import ANNOTATIONS_FPS

    midi_offset = 21
    n_pitches = onset.shape[1]
    peaks: list[tuple[float, int, float, float]] = []
    for column in range(max(0, 55 - midi_offset), min(n_pitches, 77 - midi_offset)):
        column_values = onset[:, column]
        for frame in range(2, len(column_values) - 2):
            value = float(column_values[frame])
            if (
                value >= min_onset_activation
                and value >= float(column_values[frame - 1])
                and value >= float(column_values[frame + 1])
            ):
                peaks.append(
                    (
                        frame / ANNOTATIONS_FPS,
                        column + midi_offset,
                        value,
                        float(note_act[frame, column]),
                    )
                )
    peaks.sort(key=lambda item: (item[0], item[1]))

    groups: list[list[tuple[float, int, float, float]]] = []
    for peak in peaks:
        if not groups or peak[0] - groups[-1][0][0] > onset_window_s:
            groups.append([peak])
        else:
            groups[-1].append(peak)

    covered = [(note.onset_s, note.midi) for note in notes]
    recovered: list[RawNote] = []
    for group in groups:
        candidates = [
            peak
            for peak in group
            if peak[3] >= min_note_activation
            and not any(abs(peak[0] - onset_s) <= 0.08 and pitch == peak[1] for onset_s, pitch in covered)
        ]
        if not candidates:
            continue
        if selection == "highest_note_activation":
            # A melody note is normally the candidate with the strongest frame
            # activation in the cluster; this separates it from quieter
            # overtones that share the onset.
            candidates.sort(key=lambda item: (item[3], item[2]), reverse=True)
        else:
            candidates.sort(key=lambda item: (item[2], item[3]), reverse=True)
        for time_s, midi, _onset_value, note_value in candidates[:max_candidates_per_onset]:
            recovered.append(
                RawNote(
                    onset_s=time_s,
                    offset_s=time_s + 0.12,
                    midi=int(midi),
                    amplitude=float(note_value),
                    detection_source="basic_pitch_onset_recovery",
                )
            )
            covered.append((time_s, int(midi)))
    return recovered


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
    onset_assist: bool = False,
    onset_assist_threshold: float = 0.55,
    onset_assist_selection: str = "highest_note_activation",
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

    if onset_assist:
        recovered = _recover_from_onsets(
            model_output,
            notes,
            min_onset_activation=onset_assist_threshold,
            selection=onset_assist_selection,
        )
        for note in recovered:
            note.candidate_id = f"bp-{len(notes):06d}"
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
