from types import SimpleNamespace

import pytest

from auritab.evaluation import cache as cache_module
from auritab.evaluation.cache import verify_model_output_cache
from auritab.pipeline import TranscribeOptions
from auritab.stages.transcribe import RawNote
from auritab.util.tuning import parse_tuning


def test_verify_model_output_cache_accepts_reproduced_events(tmp_path, monkeypatch):
    audio = tmp_path / "tone.wav"
    audio.write_bytes(b"audio")
    cache_path = tmp_path / "cache.npz"
    cache_path.write_bytes(b"cache-bytes")
    workdir = tmp_path / "work"
    monkeypatch.setattr(
        cache_module,
        "ingest",
        lambda *args, **kwargs: SimpleNamespace(
            wav_path=tmp_path / "input.wav",
            trimmed_start_s=0.2,
            edge_padding_s=0.3,
        ),
    )
    calls: list[tuple[bool, float, object]] = []

    def fake_transcribe(wav_path, onset, frame, min_len, **kwargs):
        calls.append(
            (kwargs["cache_allowed"], kwargs["source_time_offset_s"], kwargs["model_output_cache_path"])
        )
        return [RawNote(0.1, 0.2, 64, 0.8, candidate_id="bp-000000")]

    monkeypatch.setattr(cache_module, "transcribe_notes", fake_transcribe)
    options = TranscribeOptions(tuning=parse_tuning("eadgbe"), bpm=120)
    check = verify_model_output_cache(audio, options, cache_path, workdir)

    assert check["verified"] is True
    assert check["cache_path"] == str(cache_path)
    assert check["cache_sha256"] is not None
    assert [call[0] for call in calls] == [False, True]
    assert calls[0][1] == pytest.approx(-0.1)
    assert calls[0][2] == cache_path


def test_verify_model_output_cache_rejects_mismatch(tmp_path, monkeypatch):
    cache_path = tmp_path / "cache.npz"
    cache_path.write_bytes(b"cache-bytes")
    monkeypatch.setattr(
        cache_module,
        "ingest",
        lambda *args, **kwargs: SimpleNamespace(
            wav_path=tmp_path / "input.wav",
            trimmed_start_s=0.2,
            edge_padding_s=0.3,
        ),
    )
    outputs = iter(
        [
            [RawNote(0.1, 0.2, 64, 0.8, candidate_id="bp-000000")],
            [RawNote(0.1, 0.2, 65, 0.8, candidate_id="bp-000000")],
        ]
    )
    monkeypatch.setattr(cache_module, "transcribe_notes", lambda *args, **kwargs: next(outputs))
    options = TranscribeOptions(tuning=parse_tuning("eadgbe"), bpm=120)
    check = verify_model_output_cache(tmp_path / "tone.wav", options, cache_path, tmp_path / "work")

    assert check["verified"] is False
    assert check["cache_path"] is None
    assert check["cache_sha256"] is None
    assert "mismatch" in check["message"]
