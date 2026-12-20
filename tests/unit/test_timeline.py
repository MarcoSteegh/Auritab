import numpy as np
import soundfile as sf

from auritab.stages.ingest import ingest
from auritab.stages.transcribe import transcribe_notes


def test_source_timestamp_offset_accounts_for_trim_and_edge_pad(tmp_path, monkeypatch):
    audio = tmp_path / "source.wav"
    sample_rate = 22050
    samples = np.zeros(sample_rate * 2, dtype=np.float32)
    samples[int(0.5 * sample_rate) : int(0.9 * sample_rate)] = 0.25
    sf.write(audio, samples, sample_rate)
    ingested = ingest(audio, tmp_path / "work", sample_rate=sample_rate)
    assert ingested.trimmed_start_s >= 0.44
    assert ingested.edge_padding_s == 0.3
    offset = ingested.trimmed_start_s - ingested.edge_padding_s

    def fake_predict(*args, **kwargs):
        return (
            {"note": np.zeros((1, 2)), "onset": np.zeros((1, 2)), "contour": np.zeros((1, 2))},
            None,
            [(0.36, 0.46, 64, 0.8, [])],
        )

    import basic_pitch.inference

    monkeypatch.setattr(basic_pitch.inference, "predict", fake_predict)
    result = transcribe_notes(ingested.wav_path, source_time_offset_s=offset)
    assert result[0].candidate_id == "bp-000000"
    assert abs(result[0].source_onset_s - 0.52) < 0.01
    assert result[0].onset_s == 0.36


def test_known_source_time_with_lead_silence_and_padding():
    source_onset_s = 0.575 + 0.275 - 0.3
    assert abs(source_onset_s - 0.55) < 1e-9
