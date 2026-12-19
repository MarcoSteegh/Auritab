"""Gesynthetiseerde gitaarachtige testfixtures (geen rechtenvrije opnames nodig)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import soundfile as sf

# MIDI-nummers van de losse snaren in standaardstemming (laag -> hoog).
OPEN_STRINGS = (40, 45, 50, 55, 59, 64)


def midi_to_hz(midi: int | float) -> float:
    return 440.0 * 2.0 ** ((float(midi) - 69.0) / 12.0)


def pluck(
    midi: int | float,
    duration_s: float,
    sample_rate: int = 22050,
    decay: float = 0.997,
    softness: int = 6,
    seed: int = 1,
) -> np.ndarray:
    """Karplus-Strong gesnaarde toon: klinkt als een cleane elektrische gitaar.

    De excitatie wordt `softness` keer laagdoorlaat gefilterd (geschaald met de
    sample rate, zodat de afsnijfrequentie in Hz gelijk blijft): een harde
    ruisaanslag laat Basic Pitch spooknoten in de boventonen horen.
    """
    freq = midi_to_hz(midi)
    period = max(2, int(round(sample_rate / freq)))
    passes = max(1, int(round(softness * sample_rate / 22050)))
    rng = np.random.default_rng(seed + int(midi))
    buf = rng.uniform(-1.0, 1.0, period)
    for _ in range(passes):
        buf = np.convolve(buf, [0.5, 0.5], mode="same")

    n_out = max(1, int(round(duration_s * sample_rate)))
    out = np.empty(n_out, dtype=np.float64)
    idx = 0
    for i in range(n_out):
        v = buf[idx]
        nxt = buf[(idx + 1) % period]
        out[i] = v
        buf[idx] = decay * 0.5 * (v + nxt)
        idx = (idx + 1) % period

    peak = float(np.max(np.abs(out))) or 1.0
    # Korte fade-out tegen klikken aan het einde.
    fade = min(n_out, int(0.01 * sample_rate))
    if fade > 1:
        out[-fade:] *= np.linspace(1.0, 0.0, fade)
    return (0.8 * out / peak).astype(np.float32)


def render_sequence(
    notes: list[tuple[int, float, float]],
    bpm: float = 100.0,
    beats_per_note: float = 1.0,
    sample_rate: int = 22050,
    lead_silence_s: float = 0.0,
    tail_silence_s: float = 0.2,
) -> tuple[np.ndarray, list[tuple[float, int]]]:
    """Rendert [(midi, start_beat, duur_beats), ...] tot mono float32.

    Geeft (audio, [(onset_s, midi), ...]) terug; tijden zijn inclusief lead-silence.
    """
    beat_s = 60.0 / bpm
    total_beats = max((start + length for _m, start, length in notes), default=1.0)
    total_s = total_beats * beat_s + tail_silence_s + 0.2
    audio = np.zeros(int(round((lead_silence_s + total_s) * sample_rate)), dtype=np.float32)
    truth: list[tuple[float, int]] = []
    for midi, start_beat, length_beats in notes:
        start_s = lead_silence_s + start_beat * beat_s
        dur_s = max(0.05, length_beats * beat_s * 1.1)
        tone = pluck(midi, dur_s, sample_rate=sample_rate, seed=1)
        start = int(round(start_s * sample_rate))
        end = min(audio.size, start + tone.size)
        audio[start:end] += tone[: end - start]
        truth.append((start_s, int(midi)))
    # Alleen schalen als oversturing op de PCM-16-fixture dreigt.
    peak = float(np.max(np.abs(audio))) or 1.0
    if peak > 0.99:
        audio *= 0.99 / peak
    return audio, truth


def write_fixture(
    path: Path,
    notes: list[tuple[int, float, float]],
    bpm: float = 100.0,
    sample_rate: int = 22050,
    lead_silence_s: float = 0.0,
) -> list[tuple[float, int]]:
    """Schrijft een WAV-fixture (22,05 kHz = model-sample rate) en geeft de ground truth terug."""
    audio, truth = render_sequence(
        notes,
        bpm=bpm,
        sample_rate=sample_rate,
        lead_silence_s=lead_silence_s,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), audio, sample_rate, subtype="PCM_16")
    return truth
