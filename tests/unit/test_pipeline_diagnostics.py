import json

import numpy as np
import soundfile as sf

from auritab.pipeline import TranscribeOptions, transcribe
from auritab.stages.transcribe import RawNote
from auritab.util.tuning import parse_tuning


def test_diagnostic_pipeline_writes_events_and_cache_outputs(tmp_path, monkeypatch):
    audio = tmp_path / "tone.wav"
    samples = np.zeros(22050, dtype=np.float32)
    samples[5000:12000] = 0.2
    sf.write(audio, samples, 22050)

    def fake_transcribe(path, onset_threshold, frame_threshold, minimum_note_length_ms, **kwargs):
        note = RawNote(0.31, 0.41, 64, 0.8, candidate_id="bp-000001")
        offset = kwargs["source_time_offset_s"]
        note.source_onset_s = note.onset_s + offset
        note.source_offset_s = note.offset_s + offset
        if kwargs.get("model_output_path"):
            kwargs["model_output_path"].parent.mkdir(parents=True, exist_ok=True)
            kwargs["model_output_path"].write_bytes(b"NPZ-placeholder")
        return [note]

    monkeypatch.setattr("auritab.pipeline.transcribe_notes", fake_transcribe)
    config = tmp_path / "saved-config.json"
    result = transcribe(
        audio,
        TranscribeOptions(
            tuning=parse_tuning("eadgbe"),
            bpm=120,
            diagnostics=True,
            save_model_output=True,
            workdir=tmp_path / "work",
            config_path=config,
        ),
    )
    diag = result.diagnostics_dir
    assert diag is not None
    files = {p.name for p in diag.iterdir()}
    assert {"raw_notes.json", "assigned_notes.json", "event_history.jsonl", "run_metadata.json"}.issubset(
        files
    )
    raw = json.loads((diag / "raw_notes.json").read_text(encoding="utf-8"))[0]
    assert raw["processed_onset_s"] == 0.31
    assert raw["source_onset_s"] != raw["processed_onset_s"]
    assert raw["model_frame_onset_s"] == 0.31
    assert config.exists()


def test_gypsy_jazz_profile_preserves_fast_candidates(tmp_path, monkeypatch):
    audio = tmp_path / "tone.wav"
    samples = np.zeros(44100, dtype=np.float32)
    samples[5000:35000] = 0.2
    sf.write(audio, samples, 22050)
    seen: dict[str, float | str] = {}

    def fake_transcribe(path, onset_threshold, frame_threshold, minimum_note_length_ms, **kwargs):
        seen["minimum_note_length_ms"] = minimum_note_length_ms
        return [RawNote(0.31, 0.34, 64, 0.8, candidate_id="bp-000001")]

    monkeypatch.setattr("auritab.pipeline.transcribe_notes", fake_transcribe)
    result = transcribe(
        audio,
        TranscribeOptions(
            tuning=parse_tuning("eadgbe"),
            bpm=120,
            profile="gypsy_jazz",
        ),
    )
    assert seen["minimum_note_length_ms"] == 40.0
    assert result.score.n_notes == 1
