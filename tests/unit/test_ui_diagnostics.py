import json
from pathlib import Path

import pytest

from auritab.ui.diagnostics import (
    diagnostics_summary,
    parse_onset_tolerances,
    run_stage_evaluation,
    validate_reference_filename,
)


def test_parse_onset_tolerances():
    assert parse_onset_tolerances(None) == (10.0, 25.0, 50.0)
    assert parse_onset_tolerances("") == (10.0, 25.0, 50.0)
    assert parse_onset_tolerances("5, 5, 10") == (5.0, 10.0)
    assert parse_onset_tolerances("10 25") == (10.0, 25.0)
    assert parse_onset_tolerances(["10", "25"]) == (10.0, 25.0)
    for bad in ("abc", "0", "600", "1,2,3,4,5,6,7"):
        with pytest.raises(ValueError):
            parse_onset_tolerances(bad)


def test_validate_reference_filename():
    assert validate_reference_filename("../../ref.csv") == "ref.csv"
    assert validate_reference_filename("C:\\x\\Mijn Ref.csv") == "Mijn_Ref.csv"
    assert validate_reference_filename(".hidden.csv") == ".hidden.csv"
    for bad in ("", "ref.txt", "ref", "C:\\x\\ref.txt"):
        with pytest.raises(ValueError):
            validate_reference_filename(bad)


def _write_diagnostics(root: Path) -> None:
    (root / "run_metadata.json").write_text(
        json.dumps({"schema": "auritab.diagnostics/1", "tempo_bpm": 120.0}), encoding="utf-8"
    )
    (root / "stage_summary.json").write_text(
        json.dumps({"candidate_counts": {"raw": 1}, "rejection_counts": {}}), encoding="utf-8"
    )
    (root / "rejected_notes.csv").write_text(
        "candidate_id,stage_name,reason,midi_pitch,source_onset_s,source_offset_s\nx,fret,bad,1,0.0,0.1\n",
        encoding="utf-8",
    )
    with (root / "event_history.jsonl").open("w", encoding="utf-8") as stream:
        entry = {
            "stage_name": "detector",
            "input_candidate_ids": [],
            "output_candidate_ids": ["a"],
            "action": "KEEP",
            "reason": None,
            "parameters": {},
        }
        stream.write(json.dumps(entry) + "\n")


def test_diagnostics_summary(tmp_path):
    root = tmp_path / "diag"
    root.mkdir()
    _write_diagnostics(root)
    summary = diagnostics_summary(root)
    assert summary["run_metadata"]["schema"] == "auritab.diagnostics/1"
    assert summary["stage_summary"]["candidate_counts"]["raw"] == 1
    assert summary["rejected_notes"]["total"] == 1
    assert summary["history"]["total"] == 1
    assert summary["available_stages"] == []
    assert [item["name"] for item in summary["artifacts"]] == [
        "run_metadata.json",
        "stage_summary.json",
        "event_history.jsonl",
        "rejected_notes.csv",
    ]


def test_diagnostics_summary_missing_dir_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        diagnostics_summary(tmp_path / "missing")


def test_run_stage_evaluation(tmp_path):
    pytest.importorskip("auritab.evaluation.metrics")
    diag = tmp_path / "diag"
    diag.mkdir()
    (diag / "assigned_notes.json").write_text(
        json.dumps(
            [
                {
                    "candidate_id": "a",
                    "source_onset_s": 0.0,
                    "source_offset_s": 0.5,
                    "midi_pitch": 64,
                }
            ]
        ),
        encoding="utf-8",
    )
    reference = tmp_path / "ref.csv"
    reference.write_text("onset_s,offset_s,midi_pitch\n0.0,0.5,64\n0.5,1.0,60\n", encoding="utf-8")
    report = run_stage_evaluation(diag, "assigned_notes", reference, [10.0])
    assert report["reference_note_count"] == 2
    assert report["predicted_note_count"] == 1

    with pytest.raises(FileNotFoundError):
        run_stage_evaluation(diag, "raw_notes", reference, [10.0])
    with pytest.raises(ValueError):
        run_stage_evaluation(diag, "unknown", reference, [10.0])
    with pytest.raises(FileNotFoundError):
        run_stage_evaluation(diag, "assigned_notes", tmp_path / "nope.csv", [10.0])

    empty = tmp_path / "empty.csv"
    empty.write_text("onset_s,offset_s,midi_pitch\n", encoding="utf-8")
    with pytest.raises(ValueError):
        run_stage_evaluation(diag, "assigned_notes", empty, [10.0])

    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        run_stage_evaluation(diag, "assigned_notes", bad, [10.0])
