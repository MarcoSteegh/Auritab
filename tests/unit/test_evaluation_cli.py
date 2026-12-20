import json

from auritab.cli import main


def test_eval_cli_writes_json_and_csv(tmp_path, capsys):
    reference = tmp_path / "reference.csv"
    reference.write_text(
        "onset_s,offset_s,midi_pitch,string,fret,technique\n0.1,0.2,60,,,\n", encoding="utf-8"
    )
    predicted = tmp_path / "predicted.json"
    predicted.write_text(
        json.dumps([{"source_onset_s": 0.1, "source_offset_s": 0.2, "midi_pitch": 60}]), encoding="utf-8"
    )
    json_report = tmp_path / "report.json"
    assert (
        main(
            [
                "eval",
                "--reference",
                str(reference),
                "--predicted",
                str(predicted),
                "--output",
                str(json_report),
                "--onset-tolerance-ms",
                "10",
                "25",
                "50",
            ]
        )
        == 0
    )
    output = json.loads(json_report.read_text(encoding="utf-8"))
    assert output["metrics_by_onset_tolerance_ms"]["25.0"]["onset_plus_pitch"]["f1"] == 1.0
    csv_report = tmp_path / "report.csv"
    assert (
        main(
            [
                "eval",
                "--reference",
                str(reference),
                "--predicted",
                str(predicted),
                "--output",
                str(csv_report),
            ]
        )
        == 0
    )
    assert "onset_tolerance_ms" in csv_report.read_text(encoding="utf-8-sig")
