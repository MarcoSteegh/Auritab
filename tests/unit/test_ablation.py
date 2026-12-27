import json
from pathlib import Path

import numpy as np
import soundfile as sf

from auritab.evaluation.ablation import (
    _in_passage,
    _passage_metrics,
    ablation_matrix,
    run_ablation,
)
from auritab.evaluation.metrics import NoteEvent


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
    from auritab.evaluation import ablation as ablation_module
    from auritab.model.score import Measure, Score
    from auritab.pipeline import TranscribeResult
    from auritab.util.tuning import parse_tuning

    audio = tmp_path / "tone.wav"
    samples = np.zeros(44100, dtype=np.float32)
    samples[5000:35000] = 0.2
    sf.write(audio, samples, 22050)

    reference = {
        "schema": "auritab.reference/1",
        "id": "ref",
        "title": "Test",
        "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
        "capo": 0,
        "source_type": "imported",
        "annotation_type": "imported",
        "fingering_type": "transcribed",
        "validation_status": "unverified",
        "parts": [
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
        ],
    }
    reference_path = tmp_path / "reference.json"
    reference_path.write_text(json.dumps(reference), encoding="utf-8")

    def fake_transcribe(audio_path, options, progress=None):
        run_dir = Path(options.workdir)
        diag = run_dir / "diagnostics"
        diag.mkdir(parents=True, exist_ok=True)
        inside = {"source_onset_s": 0.5, "midi_pitch": 60}
        outside = {"source_onset_s": 30.0, "midi_pitch": 60}
        (diag / "cleaned_notes.json").write_text(json.dumps([inside, outside]), encoding="utf-8")
        (diag / "assigned_notes.json").write_text(json.dumps([inside, outside]), encoding="utf-8")
        return TranscribeResult(
            score=Score(tuning=parse_tuning("eadgbe"), measures=[Measure(index=0)]),
            workdir=run_dir,
            tempo=180.0,
            tempo_estimated=False,
            events=1,
            diagnostics_dir=diag,
        )

    monkeypatch.setattr(ablation_module, "transcribe", fake_transcribe)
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
