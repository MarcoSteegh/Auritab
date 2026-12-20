"""Reproducible one-factor-at-a-time threshold experiments."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from auritab.evaluation.metrics import evaluate_notes, load_predictions, load_reference_csv
from auritab.pipeline import TranscribeOptions, transcribe
from auritab.stages.transcribe import transcribe_notes

SWEEP_VALUES: dict[str, tuple[Any, ...]] = {
    "minimum_note_length_ms": (20, 35, 50, 80, 127.7),
    "min_amplitude": (0.0, 0.05, 0.075, 0.10),
    "min_duration_s": (0.0, 0.020, 0.030, 0.040),
    "harmonic_filter_mode": ("legacy", "annotate_only", "disabled"),
    "dedupe_tolerance_s": (0.0, 0.010, 0.020, 0.030),
    "chord_tolerance_s": (0.0, 0.010, 0.020, 0.040),
}


def run_sweep(
    audio_path: Path,
    reference_path: Path,
    options: TranscribeOptions,
    output_path: Path,
    *,
    cache_model_output: bool = True,
    interactions: bool = True,
) -> dict[str, Any]:
    audio_path = Path(audio_path)
    reference_path = Path(reference_path)
    reference = load_reference_csv(reference_path)
    digest = hashlib.sha256(audio_path.read_bytes()).hexdigest()
    root = Path(output_path).parent / (Path(output_path).stem + "_runs")
    root.mkdir(parents=True, exist_ok=True)
    cache_path = root / f"{digest}.npz"
    baseline_options = replace(options, diagnostics=True, save_model_output=False, workdir=root / "baseline")
    assert baseline_options.workdir is not None
    cache_verified = False
    cache_message = "disabled by request"
    if cache_model_output:
        from auritab.stages.ingest import ingest

        baseline_workdir = root / "baseline"
        baseline_workdir.mkdir(parents=True, exist_ok=True)
        baseline_ingest = ingest(
            audio_path,
            baseline_workdir,
            sample_rate=baseline_options.sample_rate,
            max_duration_s=baseline_options.max_duration_s,
        )
        time_offset = baseline_ingest.trimmed_start_s - baseline_ingest.edge_padding_s
        direct = transcribe_notes(
            baseline_ingest.wav_path,
            baseline_options.onset_threshold,
            baseline_options.frame_threshold,
            baseline_options.minimum_note_length_ms,
            source_time_offset_s=time_offset,
            model_output_cache_path=cache_path,
            cache_allowed=False,
        )
        cached = transcribe_notes(
            baseline_ingest.wav_path,
            baseline_options.onset_threshold,
            baseline_options.frame_threshold,
            baseline_options.minimum_note_length_ms,
            source_time_offset_s=time_offset,
            model_output_cache_path=cache_path,
            cache_allowed=True,
        )
        direct_signature = [(n.onset_s, n.offset_s, n.midi, n.amplitude, n.bend_cents) for n in direct]
        cached_signature = [(n.onset_s, n.offset_s, n.midi, n.amplitude, n.bend_cents) for n in cached]
        cache_verified = direct_signature == cached_signature
        cache_message = (
            "decoder reproduces events exactly" if cache_verified else "mismatch; cache is not used"
        )
    results = []
    diagnostics = {}
    for parameter, values in SWEEP_VALUES.items():
        for value in values:
            run_options = replace(
                options, **{parameter: value}, diagnostics=True, workdir=root / f"{parameter}_{value}"
            )
            if cache_verified:
                run_options.model_output_cache_path = cache_path
            run_result = transcribe(audio_path, run_options)
            assert run_result.diagnostics_dir is not None
            predicted = load_predictions(run_result.diagnostics_dir / "raw_notes.json")
            diagnostics[f"{parameter}={value}"] = str(run_result.diagnostics_dir)
            results.append(
                {"experiment": parameter, "value": value, "metrics": evaluate_notes(reference, predicted)}
            )
    if interactions:
        for model_ms in (20, 35, 50, 80, 127.7):
            for clean_s in (0.0, 0.020, 0.030, 0.040):
                run_options = replace(
                    options,
                    minimum_note_length_ms=model_ms,
                    min_duration_s=clean_s,
                    diagnostics=True,
                    workdir=root / f"interaction_{model_ms}_{clean_s}",
                )
                if model_ms == options.minimum_note_length_ms and cache_verified:
                    run_options.model_output_cache_path = cache_path
                run_result = transcribe(audio_path, run_options)
                assert run_result.diagnostics_dir is not None
                predicted = load_predictions(run_result.diagnostics_dir / "raw_notes.json")
                diagnostics[f"interaction={model_ms}|{clean_s}"] = str(run_result.diagnostics_dir)
                results.append(
                    {
                        "experiment": "minimum_note_length_ms|min_duration_s",
                        "value": {"minimum_note_length_ms": model_ms, "min_duration_s": clean_s},
                        "metrics": evaluate_notes(reference, predicted),
                    }
                )
    report = {
        "schema": "auritab.ablation/1",
        "audio_sha256": digest,
        "reference_path": str(reference_path.resolve()),
        "cache_verified": cache_verified,
        "cache_message": cache_message,
        "cache_path": str(cache_path) if cache_verified else None,
        "design": "one-factor-at-a-time plus controlled duration interaction",
        "diagnostics_directories": diagnostics,
        "results": results,
    }
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(output_path).suffix.lower() == ".csv":
        import csv

        rows = []
        for result in results:
            for tolerance, metrics in result["metrics"]["metrics_by_onset_tolerance_ms"].items():
                for metric_name in ("onset_only", "onset_plus_pitch"):
                    rows.append(
                        {
                            "experiment": result["experiment"],
                            "value": json.dumps(result["value"]),
                            "onset_tolerance_ms": tolerance,
                            "metric": metric_name,
                            **metrics[metric_name],
                        }
                    )
        with Path(output_path).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys() if rows else [])
            if rows:
                writer.writeheader()
                writer.writerows(rows)
    else:
        Path(output_path).write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report
