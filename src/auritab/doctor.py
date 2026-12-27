"""Omgevingscontrole voor `auritab doctor`."""

from __future__ import annotations

import importlib.util
import platform
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from auritab.util.audio import ffmpeg_path

_REQUIRED_MODULES = (
    "numpy",
    "scipy",
    "librosa",
    "soundfile",
    "mido",
    "lxml",
    "jsonschema",
    "basic_pitch",
    "imageio_ffmpeg",
)
_OPTIONAL_MODULES = ("onnxruntime", "tensorflow", "torch", "demucs")


@dataclass(slots=True)
class Check:
    name: str
    ok: bool
    detail: str
    critical: bool = True


def run_doctor() -> tuple[bool, list[Check]]:
    checks: list[Check] = []

    version = platform.python_version()
    # Basic Pitch 0.4 + TensorFlow 2.14: alleen wheels voor Python 3.11.
    py_ok = sys.version_info[:2] == (3, 11)
    checks.append(
        Check(
            "python",
            py_ok,
            f"{version} ({sys.executable})" + ("" if py_ok else " - gebruik Python 3.11 (bijv. via uv)"),
        )
    )

    for module in _REQUIRED_MODULES:
        present = importlib.util.find_spec(module) is not None
        checks.append(Check(module, present, "aanwezig" if present else "ontbreekt"))

    for module in _OPTIONAL_MODULES:
        present = importlib.util.find_spec(module) is not None
        checks.append(
            Check(module, True, "aanwezig" if present else "niet geinstalleerd (optioneel)", critical=False)
        )

    try:
        exe = ffmpeg_path()
        proc = subprocess.run([exe, "-version"], capture_output=True, text=True)
        first = (proc.stdout or proc.stderr or "").splitlines()[0] if (proc.stdout or proc.stderr) else ""
        checks.append(Check("ffmpeg", proc.returncode == 0, first or exe))
    except Exception as exc:
        checks.append(Check("ffmpeg", False, str(exc)))

    try:
        import basic_pitch

        base = Path(basic_pitch.ICASSP_2022_MODEL_PATH)
        onnx = Path(str(base) + ".onnx")
        exists = onnx.exists() or base.exists()
        kind = "ONNX" if onnx.exists() else "TensorFlow"
        checks.append(Check("model", exists, f"Basic Pitch ({kind}): {onnx if onnx.exists() else base}"))
    except Exception as exc:
        checks.append(Check("model", False, f"niet te laden: {exc}"))

    try:
        with tempfile.TemporaryDirectory(prefix="auritab-doctor-") as tmp:
            probe = Path(tmp) / "probe.txt"
            probe.write_text("ok", encoding="utf-8")
        checks.append(Check("schrijfrechten", True, "tijdelijke map is schrijfbaar"))
    except Exception as exc:  # pragma: no cover
        checks.append(Check("schrijfrechten", False, str(exc)))

    ok = all(c.ok for c in checks if c.critical)
    return ok, checks
