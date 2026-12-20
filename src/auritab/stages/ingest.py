"""Stap 0: audio inladen, decoderen en stilte trimmen."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from auritab.errors import AuritabError
from auritab.util.audio import decode_audio, load_mono, trim_silence, write_wav

# Stilte rond de audio voor het model: zonder context aan de randen maakt Basic
# Pitch spooknoten vlak na een noot die direct op de trimrand begint.
EDGE_PAD_S = 0.3


@dataclass(slots=True)
class IngestResult:
    wav_path: Path
    duration_s: float
    sample_rate: int
    trimmed_start_s: float
    trimmed_end_s: float
    edge_padding_s: float = EDGE_PAD_S
    decoded_duration_s: float = 0.0
    audio_metadata: dict = field(default_factory=dict)
    warnings: list[dict] = field(default_factory=list)


def ingest(
    audio_path: Path,
    workdir: Path,
    sample_rate: int = 22050,
    max_duration_s: float = 600.0,
) -> IngestResult:
    audio_path = Path(audio_path)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    decoded = workdir / "input_full.wav"
    decode_audio(audio_path, decoded, sample_rate=sample_rate)

    samples, sr = load_mono(decoded)
    decoded_info = sf.info(str(decoded))
    decoded_duration_s = len(samples) / sr
    trimmed, start_s, end_s = trim_silence(samples, sr)
    warnings: list[dict] = []

    max_samples = int(max_duration_s * sr)
    if trimmed.size > max_samples:
        trimmed = trimmed[:max_samples]
        warnings.append(
            {
                "kind": "truncated",
                "message": f"Opname ingekort tot {max_duration_s:.0f} s.",
            }
        )

    duration = trimmed.size / sr
    if duration < 0.25:
        raise AuritabError("E_TOO_SHORT", "De opname is te kort om te transcriberen.")

    pad = np.zeros(round(EDGE_PAD_S * sr), dtype=np.float32)
    padded = np.concatenate([pad, trimmed, pad])

    out = workdir / "input.wav"
    write_wav(out, padded, sr)

    return IngestResult(
        wav_path=out,
        duration_s=duration,
        sample_rate=sr,
        trimmed_start_s=start_s,
        trimmed_end_s=end_s,
        edge_padding_s=EDGE_PAD_S,
        decoded_duration_s=decoded_duration_s,
        audio_metadata={
            "decoded_sample_rate_hz": int(sr),
            "decoded_channels": int(decoded_info.channels),
            "decoded_frames": int(decoded_info.frames),
            "decoded_duration_s": decoded_duration_s,
            "trimmed_start_s": start_s,
            "trimmed_end_s": end_s,
            "trimmed_duration_s": duration,
            "edge_padding_s": EDGE_PAD_S,
            "model_audio_duration_s": duration + 2 * EDGE_PAD_S,
            "sample_subtype": decoded_info.subtype,
        },
        warnings=warnings,
    )
