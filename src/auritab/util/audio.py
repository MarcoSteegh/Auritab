"""Audio-hulpfuncties: decoderen met ffmpeg, inladen, stilte trimmen."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from auritab.errors import AuritabError

AUDIO_SUFFIXES = {
    ".wav",
    ".mp3",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".aiff",
    ".aif",
    ".mp4",
    ".webm",
}


def ffmpeg_path() -> str:
    """Pad naar ffmpeg: systeem-PATH, anders de binary van imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - afhankelijk van omgeving
        raise AuritabError(
            "E_FFMPEG",
            "ffmpeg niet gevonden. Installeer ffmpeg of het pakket imageio-ffmpeg.",
        ) from exc


def decode_audio(src: Path, dst: Path, sample_rate: int = 22050) -> None:
    """Decodeert elk ondersteund audiobestand naar mono WAV op sample_rate."""
    src = Path(src)
    if not src.exists():
        raise AuritabError("E_INPUT", f"Bestand bestaat niet: {src}")
    if src.suffix.lower() not in AUDIO_SUFFIXES:
        raise AuritabError(
            "E_INPUT",
            f"Niet-ondersteund bestandstype {src.suffix!r}. "
            f"Ondersteund: {', '.join(sorted(AUDIO_SUFFIXES))}",
        )

    cmd = [
        ffmpeg_path(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "wav",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not dst.exists():
        detail = (proc.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else "onbekende fout"
        raise AuritabError("E_DECODE", f"Kon audio niet decoderen: {tail}")


def load_mono(path: Path) -> tuple[np.ndarray, int]:
    """Laadt een audiobestand als mono float32 en sample rate."""
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    if data.shape[1] > 1:
        data = data.mean(axis=1)
    else:
        data = data[:, 0]
    return np.ascontiguousarray(data), int(sr)


def write_wav(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), samples, sample_rate, subtype="PCM_16")


def trim_silence(
    samples: np.ndarray,
    sample_rate: int,
    threshold_db: float = -50.0,
    frame_ms: float = 20.0,
) -> tuple[np.ndarray, float, float]:
    """Trimt stilte aan begin en eind. Geeft (audio, start_s, eind_s) terug.

    De drempel is relatief aan de luidste 20 ms-frame, zodat zachte opnames niet
    volledig als stilte gelden.
    """
    if samples.size == 0:
        raise AuritabError("E_NO_AUDIO", "Het audiobestand is leeg.")

    frame = max(1, int(sample_rate * frame_ms / 1000))
    n_frames = int(np.ceil(samples.size / frame))
    padded = np.zeros(n_frames * frame, dtype=np.float32)
    padded[: samples.size] = samples
    frames = padded.reshape(n_frames, frame)
    rms = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1) + 1e-12)
    db = 20.0 * np.log10(rms + 1e-12)

    peak_db = float(np.max(db))
    if peak_db < -70.0:
        raise AuritabError("E_NO_AUDIO", "De opname bevat geen hoorbaar signaal.")
    active = np.flatnonzero(db >= peak_db + threshold_db)
    if active.size == 0:
        raise AuritabError("E_NO_AUDIO", "De opname bevat geen hoorbaar signaal.")

    pad_frames = max(1, int(round(0.05 * sample_rate / frame)))
    start_frame = max(0, int(active[0]) - pad_frames)
    end_frame = min(n_frames, int(active[-1]) + 1 + pad_frames)

    start = start_frame * frame
    end = min(samples.size, end_frame * frame)
    trimmed = samples[start:end]
    if trimmed.size == 0:
        raise AuritabError("E_NO_AUDIO", "De opname bevat geen hoorbaar signaal.")
    return np.ascontiguousarray(trimmed), start / sample_rate, end / sample_rate
