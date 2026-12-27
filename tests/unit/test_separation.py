import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from auritab.errors import AuritabError
from auritab.pipeline import TranscribeOptions, transcribe
from auritab.stages.separate import SeparationResult, separate_guitar_stem
from auritab.stages.transcribe import RawNote
from auritab.util.tuning import parse_tuning


def _write_tone(path: Path, duration_s: float, sample_rate: int = 22050) -> None:
    samples = np.zeros(round(duration_s * sample_rate), dtype=np.float32)
    samples[int(0.05 * sample_rate) : int((duration_s - 0.05) * sample_rate)] = 0.2
    sf.write(path, samples, sample_rate)


def test_missing_demucs_dependency_raises_install_hint(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setitem(sys.modules, "demucs", None)
    monkeypatch.setitem(sys.modules, "demucs.api", None)
    audio = tmp_path / "mix.wav"
    audio.write_bytes(b"not-read-before-the-import")

    with pytest.raises(AuritabError) as info:
        separate_guitar_stem(audio, tmp_path / "work")
    assert info.value.code == "E_MODEL"
    assert "separation" in info.value.message


def test_separate_guitar_stem_saves_selected_stem_and_metadata(tmp_path, monkeypatch):
    captured: dict[str, object] = {}

    class FakeTensor:
        def __init__(self, array: np.ndarray) -> None:
            self._array = array

        def detach(self) -> "FakeTensor":
            return self

        def cpu(self) -> "FakeTensor":
            return self

        def numpy(self) -> np.ndarray:
            return self._array

    class FakeSeparator:
        samplerate = 44100

        def __init__(self, model: str, device: str) -> None:
            captured["model"] = model
            captured["device"] = device

        def separate_audio_file(self, path: Path):
            captured["path"] = path
            guitar = np.full((2, 4410), 0.25, dtype=np.float32)
            drums = np.zeros((2, 4410), dtype=np.float32)
            return FakeTensor(np.zeros((2, 4410), dtype=np.float32)), {
                "guitar": FakeTensor(guitar),
                "drums": FakeTensor(drums),
            }

    torch_module = types.ModuleType("torch")
    torch_module.__version__ = "0.0-test"  # type: ignore[attr-defined]
    torch_module.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    demucs_module = types.ModuleType("demucs")
    demucs_module.__version__ = "0.0-test"  # type: ignore[attr-defined]
    api_module = types.ModuleType("demucs.api")
    api_module.Separator = FakeSeparator  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch_module)
    monkeypatch.setitem(sys.modules, "demucs", demucs_module)
    monkeypatch.setitem(sys.modules, "demucs.api", api_module)

    audio = tmp_path / "mix.mp3"
    audio.write_bytes(b"dummy")
    result = separate_guitar_stem(audio, tmp_path / "work")

    assert captured == {"model": "htdemucs_6s", "device": "cpu", "path": audio}
    assert result.stem_path == tmp_path / "work" / "separated" / "guitar.wav"
    data, sample_rate = sf.read(result.stem_path)
    assert sample_rate == 44100
    assert data.shape == (4410, 2)
    assert np.allclose(data, 0.25)
    metadata = result.metadata
    assert metadata["backend"] == "demucs"
    assert metadata["model"] == "htdemucs_6s"
    assert metadata["stem"] == "guitar"
    assert metadata["device"] == "cpu"
    assert metadata["stem_channels"] == 2
    assert metadata["stem_sample_rate_hz"] == 44100
    assert metadata["stem_peak_amplitude"] == pytest.approx(0.25)
    assert len(metadata["stem_sha256"]) == 64
    assert metadata["weights_bundled"] is False


def test_separate_stage_errors_when_model_has_no_guitar_stem(tmp_path, monkeypatch):
    class FakeTensor:
        def detach(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return np.zeros((2, 16), dtype=np.float32)

    class FakeSeparator:
        samplerate = 44100

        def __init__(self, model: str, device: str) -> None:
            pass

        def separate_audio_file(self, path: Path):
            return FakeTensor(), {"drums": FakeTensor(), "bass": FakeTensor()}

    torch_module = types.ModuleType("torch")
    torch_module.__version__ = "0.0-test"  # type: ignore[attr-defined]
    demucs_module = types.ModuleType("demucs")
    api_module = types.ModuleType("demucs.api")
    api_module.Separator = FakeSeparator  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch_module)
    monkeypatch.setitem(sys.modules, "demucs", demucs_module)
    monkeypatch.setitem(sys.modules, "demucs.api", api_module)

    with pytest.raises(AuritabError) as info:
        separate_guitar_stem(tmp_path / "mix.wav", tmp_path / "work")
    assert info.value.code == "E_MODEL"
    assert "guitar" in info.value.message


def test_pipeline_separate_uses_stem_and_records_provenance(tmp_path, monkeypatch):
    mix = tmp_path / "mix.wav"
    _write_tone(mix, 0.3)
    stem = tmp_path / "guitar_stem.wav"
    _write_tone(stem, 1.0)

    separation_metadata = {
        "backend": "demucs",
        "model": "htdemucs_6s",
        "stem": "guitar",
        "device": "cpu",
        "stem_peak_amplitude": 0.2,
    }
    monkeypatch.setattr(
        "auritab.pipeline.separate_guitar_stem",
        lambda source, workdir: SeparationResult(stem_path=stem, metadata=separation_metadata),
    )

    def fake_transcribe(path, onset_threshold, frame_threshold, minimum_note_length_ms, **kwargs):
        note = RawNote(0.31, 0.41, 64, 0.8, candidate_id="bp-000001")
        offset = kwargs["source_time_offset_s"]
        note.source_onset_s = note.onset_s + offset
        note.source_offset_s = note.offset_s + offset
        return [note]

    monkeypatch.setattr("auritab.pipeline.transcribe_notes", fake_transcribe)
    result = transcribe(
        mix,
        TranscribeOptions(
            tuning=parse_tuning("eadgbe"),
            bpm=120,
            separate=True,
            diagnostics=True,
            workdir=tmp_path / "work",
        ),
    )
    assert result.score.n_notes == 1
    assert "separate" in result.timings_s
    assert result.diagnostics_dir is not None
    metadata = json.loads((result.diagnostics_dir / "run_metadata.json").read_text(encoding="utf-8"))
    assert metadata["parameters"]["separate"] is True
    assert metadata["separation"] == separation_metadata
    # The ingested audio must be the 1.0 s stem, not the 0.3 s mix.
    audio_metadata = json.loads((result.diagnostics_dir / "audio_metadata.json").read_text(encoding="utf-8"))
    assert audio_metadata["decoded_duration_s"] == pytest.approx(1.0, abs=0.02)


def test_pipeline_separate_warns_on_silent_stem(tmp_path, monkeypatch):
    mix = tmp_path / "mix.wav"
    _write_tone(mix, 0.3)
    stem = tmp_path / "silent_stem.wav"
    _write_tone(stem, 1.0)

    monkeypatch.setattr(
        "auritab.pipeline.separate_guitar_stem",
        lambda source, workdir: SeparationResult(
            stem_path=stem, metadata={"stem_peak_amplitude": 0.0, "model": "htdemucs_6s"}
        ),
    )

    def fake_transcribe(path, onset_threshold, frame_threshold, minimum_note_length_ms, **kwargs):
        return [RawNote(0.31, 0.41, 64, 0.8, candidate_id="bp-000001")]

    monkeypatch.setattr("auritab.pipeline.transcribe_notes", fake_transcribe)
    result = transcribe(
        mix,
        TranscribeOptions(tuning=parse_tuning("eadgbe"), bpm=120, separate=True),
    )
    assert any(warning["kind"] == "separation_silent" for warning in result.warnings)


def test_empty_diagnostics_include_separate_and_separation(tmp_path, monkeypatch):
    from auritab.pipeline import _write_empty_diagnostics

    out = _write_empty_diagnostics(
        tmp_path,
        tmp_path / "mix.wav",
        {"decoded_duration_s": 1.0},
        TranscribeOptions(tuning=parse_tuning("eadgbe"), separate=True),
        [],
        separation={"model": "htdemucs_6s"},
    )
    metadata = json.loads((out / "run_metadata.json").read_text(encoding="utf-8"))
    assert metadata["parameters"]["separate"] is True
    assert metadata["separation"] == {"model": "htdemucs_6s"}
