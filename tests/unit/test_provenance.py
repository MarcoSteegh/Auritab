import json

from auritab.diagnostics import EventRecord, HistoryEntry, write_diagnostics
from auritab.stages.clean import clean_notes
from auritab.stages.rhythm import group_and_quantize
from auritab.stages.transcribe import RawNote


def raw(onset, offset, midi, amplitude=0.8, candidate_id=""):
    return RawNote(onset, offset, midi, amplitude, candidate_id=candidate_id)


def test_event_timeline_retains_processed_and_source_times():
    event = raw(0.3, 0.4, 64, candidate_id="bp-000001")
    event.source_onset_s = 0.1
    event.source_offset_s = 0.2
    serialized = EventRecord.from_note(event).to_dict()
    assert serialized["processed_onset_s"] == 0.3
    assert serialized["source_onset_s"] == 0.1


def test_clean_rejections_have_stable_ids_and_reasons():
    history = []
    notes, _ = clean_notes(
        [raw(0.0, 0.01, 64, candidate_id="too-short")], min_duration_s=0.04, history=history
    )
    assert notes == []
    assert history[0].action == "REJECT"
    assert history[0].reason == "minimum_duration"
    assert history[0].input_candidate_ids == ["too-short"]


def test_quantization_does_not_mutate_original_event_times():
    event = raw(0.101, 0.201, 64, candidate_id="candidate-a")
    original = (event.onset_s, event.offset_s, event.source_onset_s, event.source_offset_s)
    history = []
    groups = group_and_quantize([event], 120, history=history)
    assert groups[0].onset_ticks == 0
    assert (event.onset_s, event.offset_s, event.source_onset_s, event.source_offset_s) == original
    assert any(item.action == "QUANTIZE" for item in history)


def test_diagnostics_writer_emits_required_files(tmp_path):
    note = raw(0.3, 0.4, 64, candidate_id="bp-000001")
    root = write_diagnostics(
        tmp_path,
        run_metadata={},
        audio_metadata={},
        raw_notes=[note],
        cleaned_notes=[note],
        clustered_notes=[[note]],
        quantized_notes=[],
        assigned_notes=[],
        history=[
            HistoryEntry(
                "test",
                [note.candidate_id],
                [],
                "REJECT",
                "minimum_duration",
                {},
                EventRecord.from_note(note).to_dict(),
                None,
            )
        ],
        stage_summary={},
    )
    required = {
        "run_metadata.json",
        "audio_metadata.json",
        "raw_notes.json",
        "cleaned_notes.json",
        "clustered_notes.json",
        "quantized_notes.json",
        "assigned_notes.json",
        "event_history.jsonl",
        "rejected_notes.csv",
        "stage_summary.json",
    }
    assert required.issubset({p.name for p in root.iterdir()})
    data = json.loads((root / "raw_notes.json").read_text(encoding="utf-8"))
    assert data[0]["source_onset_s"] == 0.3
