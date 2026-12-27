"""Optionele bronseparatie: isoleer de gitaarstem met Demucs.

De Demucs-code is MIT-gelicenseerd, maar de pretrained gewichten worden niet
meegeleverd en vallen niet onder Auritabs MIT-licentie. De zesbronvariant
``htdemucs_6s`` is volgens de upstream-documentatie de enige variant met een
losse ``guitar``-stem; de gewichtensituatie is daar onduidelijk en vermoedelijk
niet-commercieel (CC-NC-BY). Daarom is deze stage alleen beschikbaar via de
optionele extra ``separation`` en wordt Demucs pas lui geimporteerd.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from auritab.errors import AuritabError

DEFAULT_SEPARATION_MODEL = "htdemucs_6s"
GUITAR_STEM = "guitar"
_INSTALL_HINT = 'pip install -e ".[separation]"'


@dataclass(slots=True)
class SeparationResult:
    stem_path: Path
    metadata: dict[str, Any]


def _package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _select_device(torch_module: Any, requested: str) -> str:
    if requested != "auto":
        return requested
    cuda = getattr(torch_module, "cuda", None)
    is_available = getattr(cuda, "is_available", None)
    if callable(is_available):
        try:
            return "cuda" if is_available() else "cpu"
        except Exception:  # pragma: no cover - afhankelijk van torch-installatie
            return "cpu"
    return "cpu"


def separate_guitar_stem(
    audio_path: Path,
    workdir: Path,
    *,
    model: str = DEFAULT_SEPARATION_MODEL,
    stem: str = GUITAR_STEM,
    device: str = "auto",
) -> SeparationResult:
    """Isoleer ``stem`` met Demucs en schrijf die als float-WAV naar ``workdir``."""
    audio_path = Path(audio_path)
    workdir = Path(workdir)
    try:
        import torch  # pyright: ignore[reportMissingImports]
        from demucs.api import Separator  # pyright: ignore[reportMissingImports]
    except Exception as exc:
        raise AuritabError(
            "E_MODEL",
            "Bronseparatie vereist de optionele extra 'separation' (Demucs + PyTorch). "
            f"Installeer met: {_INSTALL_HINT}",
        ) from exc

    resolved_device = _select_device(torch, device)
    out_dir = workdir / "separated"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem_path = out_dir / f"{stem}.wav"
    try:
        separator = Separator(model=model, device=resolved_device)
        _origin, separated = separator.separate_audio_file(audio_path)
        if stem not in separated:
            available = ", ".join(sorted(separated)) or "geen"
            raise AuritabError(
                "E_MODEL",
                f"Demucs-model {model!r} levert geen {stem!r}-stem (beschikbaar: {available}).",
            )
        tensor = separated[stem]
        array = np.asarray(tensor.detach().cpu().numpy(), dtype=np.float32)
        if array.ndim == 1:
            array = array[None, :]
        if array.ndim != 2:
            raise AuritabError("E_MODEL", f"Onverwachte vorm van de {stem!r}-stem: {array.shape}.")
        samplerate = int(getattr(separator, "samplerate", 44100))
        sf.write(stem_path, array.T, samplerate, subtype="FLOAT")
    except AuritabError:
        raise
    except Exception as exc:
        raise AuritabError("E_MODEL", f"Bronseparatie met Demucs ({model}) mislukte: {exc}") from exc

    info = sf.info(str(stem_path))
    peak = float(np.max(np.abs(array))) if array.size else 0.0
    rms = float(np.sqrt(np.mean(np.square(array)))) if array.size else 0.0
    metadata: dict[str, Any] = {
        "backend": "demucs",
        "model": model,
        "stem": stem,
        "device": resolved_device,
        "demucs_version": _package_version("demucs"),
        "torch_version": str(getattr(torch, "__version__", "unknown")),
        "stem_path": str(stem_path),
        "stem_sha256": hashlib.sha256(stem_path.read_bytes()).hexdigest(),
        "stem_sample_rate_hz": int(info.samplerate),
        "stem_channels": int(info.channels),
        "stem_duration_s": float(info.frames / info.samplerate) if info.samplerate else 0.0,
        "stem_peak_amplitude": peak,
        "stem_rms": rms,
        "weights_bundled": False,
        "weights_note": (
            "Pretrained Demucs weights are downloaded at runtime and are not part of "
            "Auritab or its MIT license; see upstream documentation for their status."
        ),
    }
    return SeparationResult(stem_path=stem_path, metadata=metadata)
