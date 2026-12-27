import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from auritab.evaluation.ablation import (
    _in_passage,
    _passage_metrics,
    ablation_matrix,
    run_ablation,
)
from auritab.evaluation.metrics import NoteEvent


def _reference_dict(parts: list[dict] | None = None) -> dict:
    if parts is None:
        parts = [
            {
                "id": "lead",
                "role": "lead",
                "events": [
                    {
                        "id": "e1",
                        "sequence_index": 0,
                        "measure_index": 0,
                        "notes": [{"midi_pitch": 60, "string": 1, "fret": 1}],
                    }
                ],
            }
        ]
    return {
        "schema": "auritab.reference/1",
        "id": "ref",
        "title": "Test",
        "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
        "capo": 0,
        "source_type": "imported",
        "annotation_type": "imported",
        "fingering_type": "transcribed",
        "validation_status": "unverified",
        "parts": parts,
    }


def _write_reference(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _install_fake_transcribe(
    monkeypatch, cleaned_rows: list[dict], seen_caches: list[str | None] | None = None
):
    from auritab.evaluation import ablation as ablation_module
    from auritab.model.score import Measure, Score
    from auritab.pipeline import TranscribeResult
    from auritab.util.tuning import parse_tuning

    def fake_transcribe(audio_path, options, progress=None):
        if seen_caches is not None:
            cache = options.model_output_cache_path
            seen_caches.append(str(cache) if cache is not None else None)
        run_dir = Path(options.workdir)
        diag = run_dir / "diagnostics"
        diag.mkdir(parents=True, exist_ok=True)
        (diag / "cleaned_notes.json").write_text(json.dumps(cleaned_rows), encoding="utf-8")
        (diag / "assigned_notes.json").write_text(json.dumps(cleaned_rows), encoding="utf-8")
        return TranscribeResult(
            score=Score(tuning=parse_tuning("eadgbe"), measures=[Measure(index=0)]),
            workdir=run_dir,
            tempo=180.0,
            tempo_estimated=False,
            events=1,
            diagnostics_dir=diag,
        )

    monkeypatch.setattr(ablation_module, "transcribe", fake_transcribe)


def _audio_file(tmp_path: Path) -> Path:
    audio = tmp_path / "tone.wav"
    samples = np.zeros(44100, dtype=np.float32)
    samples[5000:35000] = 0.2
    sf.write(audio, samples, 22050)
    return audio


def test_ablation_matrix_has_expected_fixed_runs():
    runs = ablation_matrix()
    assert [run["id"] for run in runs] == ["A0", "A1", "A2", "A3", "A4"]
    assert runs[0]["profile"] == "default"
    assert runs[2]["onset_assist"] is True
    assert runs[3]["lead_selection"] == "collapse_cluster"


def test_passage_metrics_is_unavailable_without_timed_reference():
    result = _passage_metrics([], [], start_s=0.0, end_s=4.2)
    assert result["available"] is False
    assert "onset_s" in result["reason"]


def test_passage_metrics_available_with_timed_reference():
    refs = [NoteEvent(onset_s=1.0, offset_s=1.3, midi_pitch=60)]
    preds = [NoteEvent(onset_s=1.02, offset_s=1.3, midi_pitch=60)]
    result = _passage_metrics(refs, preds, start_s=0.0, end_s=4.2, tolerance_ms=100.0)
    assert result["available"] is True
    assert result["reference_notes"] == 1
    assert result["predicted_notes"] == 1
    metrics = result["metrics"]
    assert metrics["true_positives"] == 1
    assert metrics["false_positives"] == 0


def test_in_passage_excludes_predictions_outside_window():
    rows = [
        {"source_onset_s": 1.0, "midi_pitch": 60},
        {"source_onset_s": 10.0, "midi_pitch": 61},
        {"source_onset_s": 4.2, "midi_pitch": 62},
    ]
    selected = _in_passage(rows, 0.0, 4.2)
    assert [row["midi_pitch"] for row in selected] == [60, 62]


def test_run_ablation_scores_only_passage_predictions(tmp_path, monkeypatch):
    audio = _audio_file(tmp_path)
    reference_path = tmp_path / "reference.json"
    _write_reference(reference_path, _reference_dict())
    rows = [
        {"source_onset_s": 0.5, "midi_pitch": 60},
        {"source_onset_s": 30.0, "midi_pitch": 60},
    ]
    _install_fake_transcribe(monkeypatch, rows)

    outcome = run_ablation(
        audio,
        reference_path,
        tmp_path / "out",
        bpm=180.0,
        passage_start_s=0.0,
        passage_end_s=4.2,
    )
    assert len(outcome["runs"]) == 5
    for run in outcome["runs"]:
        # The 30s event must not count toward the reference evaluation.
        assert run["cleaned_events"] == 2
        assert run["cleaned_events_in_passage"] == 1
        assert run["sequence_extra_candidate_notes"] == 0
        assert run["sequence_exact_matches"] == 1
    assert outcome["schema"] == "auritab.profile-ablation/1"
    assert outcome["bpm"] == 180.0
    assert outcome["cache_verified"] is False
    assert outcome["timed_reference_available"] is False
    assert outcome["reference_event_count"] == 1
    assert outcome["timed_reference_event_count"] == 0


def test_run_ablation_rejects_reference_with_multiple_parts(tmp_path):
    audio = _audio_file(tmp_path)
    payload = _reference_dict(
        parts=[
            {
                "id": "lead",
                "role": "lead",
                "events": [
                    {
                        "id": "e1",
                        "sequence_index": 0,
                        "measure_index": 0,
                        "notes": [{"midi_pitch": 60, "string": 1, "fret": 1}],
                    }
                ],
            },
            {
                "id": "rhythm",
                "role": "rhythm",
                "events": [
                    {
                        "id": "e2",
                        "sequence_index": 0,
                        "measure_index": 0,
                        "notes": [{"midi_pitch": 40, "string": 5, "fret": 0}],
                    }
                ],
            },
        ]
    )
    reference_path = tmp_path / "reference.json"
    _write_reference(reference_path, payload)

    with pytest.raises(ValueError, match="exactly one part"):
        run_ablation(audio, reference_path, tmp_path / "out")


def test_run_ablation_marks_partially_timed_reference_unavailable(tmp_path, monkeypatch):
    audio = _audio_file(tmp_path)
    payload = _reference_dict(
        parts=[
            {
                "id": "lead",
                "role": "lead",
                "events": [
                    {
                        "id": "e1",
                        "sequence_index": 0,
                        "measure_index": 0,
                        "onset_s": 0.5,
                        "notes": [{"midi_pitch": 60, "string": 1, "fret": 1}],
                    },
                    {
                        "id": "e2",
                        "sequence_index": 1,
                        "measure_index": 0,
                        "notes": [{"midi_pitch": 62, "string": 1, "fret": 3}],
                    },
                ],
            }
        ]
    )
    reference_path = tmp_path / "reference.json"
    _write_reference(reference_path, payload)
    _install_fake_transcribe(monkeypatch, [{"source_onset_s": 0.5, "midi_pitch": 60}])

    outcome = run_ablation(audio, reference_path, tmp_path / "out")
    assert outcome["timed_reference_available"] is False
    assert outcome["reference_event_count"] == 2
    assert outcome["timed_reference_event_count"] == 1
    for run in outcome["runs"]:
        assert run["passage"]["available"] is False
        assert "1/2" in run["passage"]["reason"]


def test_run_ablation_uses_cache_only_when_verified(tmp_path, monkeypatch):
    from auritab.evaluation import ablation as ablation_module

    audio = _audio_file(tmp_path)
    reference_path = tmp_path / "reference.json"
    _write_reference(reference_path, _reference_dict())
    cache_path = tmp_path / "cache.npz"
    cache_path.write_bytes(b"cache")
    seen_caches: list[str | None] = []
    _install_fake_transcribe(
        monkeypatch,
        [{"source_onset_s": 0.5, "midi_pitch": 60}],
        seen_caches=seen_caches,
    )

    monkeypatch.setattr(
        ablation_module,
        "verify_model_output_cache",
        lambda *args, **kwargs: {
            "verified": True,
            "message": "decoder reproduces events exactly",
            "cache_path": str(cache_path.resolve()),
            "cache_sha256": "abc123",
        },
    )
    outcome = run_ablation(audio, reference_path, tmp_path / "out_verified", cache_path=cache_path)
    assert outcome["cache_verified"] is True
    assert outcome["model_output_cache"] == str(cache_path.resolve())
    assert outcome["model_output_cache_sha256"] == "abc123"
    assert seen_caches == [str(cache_path.resolve())] * 5

    seen_caches.clear()
    monkeypatch.setattr(
        ablation_module,
        "verify_model_output_cache",
        lambda *args, **kwargs: {
            "verified": False,
            "message": "mismatch; cache is not used",
            "cache_path": None,
            "cache_sha256": None,
        },
    )
    outcome = run_ablation(audio, reference_path, tmp_path / "out_mismatch", cache_path=cache_path)
    assert outcome["cache_verified"] is False
    assert outcome["model_output_cache"] is None
    assert outcome["model_output_cache_sha256"] is None
    assert outcome["model_output_cache_requested"] == str(cache_path.resolve())
    assert seen_caches == [None] * 5
