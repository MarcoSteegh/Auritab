"""Commandoregelinterface van Auritab."""

from __future__ import annotations

import argparse
import contextlib
import csv
import html
import json
import os
import shutil
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from auritab import __version__
from auritab.doctor import run_doctor
from auritab.errors import AuritabError
from auritab.evaluation.ablation import run_ablation
from auritab.evaluation.metrics import evaluate_notes, load_predictions, load_reference_csv, write_report
from auritab.evaluation.sweep import run_sweep
from auritab.export.midi import write_midi
from auritab.export.musicxml import write_musicxml
from auritab.model.score import Event, Measure, Note, Score, validate_score
from auritab.pipeline import TranscribeOptions, transcribe, validate_options
from auritab.reference.csv_import import import_tab_csv, save_reference
from auritab.reference.evaluation import evaluate_reference_part
from auritab.reference.manifest import summarize_manifest, validate_manifest
from auritab.reference.models import ReferenceScore
from auritab.reference.pdf import (
    PdfInspectionError,
    extract_six_line_tab_draft,
    inspect_pdf,
    write_extraction_previews,
    write_inspection,
    write_pdf_summary,
)
from auritab.reference.preview import render_ascii
from auritab.reference.sequence import format_alignment, load_sequence_predictions
from auritab.util.tuning import midi_to_name, parse_tuning

EXIT_CODES = {
    "E_INPUT": 2,
    "E_TUNING": 2,
    "E_ARG": 2,
    "E_TIME": 2,
    "E_TOO_SHORT": 2,
    "E_FFMPEG": 3,
    "E_MODEL": 3,
    "E_NOT_IMPLEMENTED": 4,
}
VALID_DENOMINATORS = (1, 2, 4, 8, 16, 32)
VALID_FORMATS = ("json", "musicxml", "midi")


def _exit_code(error: AuritabError) -> int:
    return EXIT_CODES.get(error.code, 1)


def _parse_bpm(value: str) -> float | None:
    text = str(value).strip().lower()
    if text in ("auto", "", "none"):
        return None
    try:
        bpm = float(text)
    except ValueError as exc:
        raise AuritabError("E_ARG", f"Ongeldig tempo {value!r}; gebruik 'auto' of een getal.") from exc
    if not 20.0 <= bpm <= 400.0:
        raise AuritabError("E_ARG", "Tempo moet tussen 20 en 400 BPM liggen.")
    return bpm


def _parse_time_signature(value: str) -> tuple[int, int]:
    try:
        num_text, den_text = value.replace(" ", "").split("/")
        num, den = int(num_text), int(den_text)
    except Exception as exc:
        raise AuritabError("E_TIME", f"Ongeldige maatsoort {value!r}; gebruik bijv. 4/4.") from exc
    if not 1 <= num <= 32 or den not in VALID_DENOMINATORS:
        raise AuritabError("E_TIME", f"Ongeldige maatsoort {value!r}.")
    return num, den


def _parse_formats(value: str) -> list[str]:
    formats = [f.strip().lower() for f in value.split(",") if f.strip()]
    unknown = [f for f in formats if f not in VALID_FORMATS]
    if unknown or not formats:
        raise AuritabError(
            "E_ARG", f"Onbekend exportformaat {unknown or value!r}; kies uit {', '.join(VALID_FORMATS)}."
        )
    return formats


def _validate_options(options: TranscribeOptions) -> None:
    if not 0 <= options.capo <= 24:
        raise AuritabError("E_ARG", "Capo moet tussen 0 en 24 liggen.")
    if not 0 <= options.max_fret <= 24:
        raise AuritabError("E_ARG", "Maximale fret moet tussen 0 en 24 liggen.")
    if not 1 <= options.max_span <= 8:
        raise AuritabError("E_ARG", "Maximale fretspanne moet tussen 1 en 8 liggen.")
    if options.profile not in {"default", "gypsy_jazz"}:
        raise AuritabError("E_ARG", "Profiel moet default of gypsy_jazz zijn.")
    lead_selection_options = {
        "none",
        "upper_cluster",
        "strong_upper",
        "context_lead",
        "collapse_cluster",
    }
    if options.lead_selection not in lead_selection_options:
        raise AuritabError(
            "E_ARG",
            "Leadselection moet none, upper_cluster, strong_upper, context_lead of collapse_cluster zijn.",
        )
    if options.lead_window_s < 0:
        raise AuritabError("E_ARG", "Leadwindow mag niet negatief zijn.")
    if not 0.0 <= options.min_amplitude <= 1.0:
        raise AuritabError("E_ARG", "Minimale amplitude moet tussen 0 en 1 liggen.")
    if not 0.0 <= options.onset_threshold <= 1.0:
        raise AuritabError("E_ARG", "Onset-drempel moet tussen 0 en 1 liggen.")
    if not 0.0 <= options.frame_threshold <= 1.0:
        raise AuritabError("E_ARG", "Frame-drempel moet tussen 0 en 1 liggen.")
    validate_options(options)


def _cmd_transcribe(args: argparse.Namespace) -> int:
    ndjson = args.progress == "ndjson"
    source = Path(args.input)
    out_dir = Path(args.out_dir) if args.out_dir else source.parent

    def progress(stage: str, pct: float, message: str) -> None:
        if ndjson:
            print(
                json.dumps(
                    {"type": "progress", "stage": stage, "pct": round(pct, 3), "message": message},
                    ensure_ascii=False,
                ),
                flush=True,
            )

    try:
        options = TranscribeOptions(
            tuning=parse_tuning(args.tuning),
            capo=args.capo,
            bpm=_parse_bpm(args.bpm),
            time_signature=_parse_time_signature(args.time),
            separate=bool(args.separate),
            min_amplitude=args.min_amplitude,
            max_fret=args.max_fret,
            max_span=args.max_span,
            title=args.title,
            workdir=(
                Path(args.workdir)
                if args.workdir
                else (
                    out_dir / f".{source.stem}_auritab_work"
                    if args.diagnostics or args.save_model_output or args.save_config
                    else None
                )
            ),
            onset_threshold=args.onset_threshold,
            frame_threshold=args.frame_threshold,
            profile=args.profile,
            minimum_note_length_ms=args.min_note_ms,
            min_duration_s=args.min_duration_s,
            harmonic_filter_mode=args.harmonic_filter_mode,
            lead_selection=args.lead_selection,
            lead_window_s=args.lead_window_s,
            onset_assist=bool(args.onset_assist),
            onset_assist_threshold=args.onset_assist_threshold,
            onset_assist_selection=args.onset_assist_selection,
            dedupe_tolerance_s=args.dedupe_tolerance_s,
            chord_tolerance_s=args.chord_tolerance_s,
            diagnostics=args.diagnostics,
            save_model_output=args.save_model_output,
            model_output_cache_path=Path(args.model_output_cache) if args.model_output_cache else None,
            config_path=Path(args.save_config) if args.save_config else None,
        )
        _validate_options(options)
        formats = _parse_formats(args.format)
        result = transcribe(source, options, progress=progress)
    except AuritabError as error:
        if ndjson:
            print(
                json.dumps(
                    {"type": "error", "code": error.code, "message": error.message},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return _exit_code(error)
        raise

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name or source.stem
    written: dict[str, str] = {}

    if "json" in formats:
        path = out_dir / f"{stem}.atab.json"
        result.score.save(path)
        written["json"] = str(path)
    if "musicxml" in formats:
        path = out_dir / f"{stem}.musicxml"
        write_musicxml(result.score, path)
        written["musicxml"] = str(path)
    if "midi" in formats:
        path = out_dir / f"{stem}.mid"
        write_midi(result.score, path)
        written["midi"] = str(path)

    if (
        options.workdir is not None
        and args.workdir is None
        and not (options.diagnostics or options.save_model_output or options.config_path)
        and Path(result.workdir).exists()
    ):
        shutil.rmtree(result.workdir, ignore_errors=True)

    score = result.score
    summary: dict[str, Any] = {
        "type": "result",
        "schema": "auritab.score/1",
        "title": score.title,
        "notes": score.n_notes,
        "events": result.events,
        "measures": len(score.measures),
        "tempo": score.tempo,
        "tempo_estimated": result.tempo_estimated,
        "time_signature": list(score.time_signature),
        "warnings": len(result.warnings),
        "files": written,
        "diagnostics": str(result.diagnostics_dir) if result.diagnostics_dir else None,
    }
    if ndjson:
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    else:
        print(f"Auritab {__version__} - {score.title}")
        print(f"  noten          : {score.n_notes}")
        print(f"  tempo          : {score.tempo:g} BPM" + (" (geschat)" if result.tempo_estimated else ""))
        print(f"  maatsoort      : {score.time_signature[0]}/{score.time_signature[1]}")
        print(f"  maten          : {len(score.measures)}")
        print(f"  waarschuwingen : {len(result.warnings)}")
        for kind, path_text in written.items():
            print(f"  {kind:<14} : {path_text}")
        if result.diagnostics_dir:
            print(f"  diagnostics    : {result.diagnostics_dir}")
        for warning in result.warnings[:10]:
            print(f"  ! {warning.get('message', warning)}", file=sys.stderr)
        if len(result.warnings) > 10:
            print(f"  ! ... en nog {len(result.warnings) - 10} waarschuwingen", file=sys.stderr)
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    score = Score.load(Path(args.score))
    validate_score(score)
    out = Path(args.out)
    if args.format == "musicxml":
        write_musicxml(score, out)
    elif args.format == "midi":
        write_midi(score, out)
    else:  # pragma: no cover - argparse beperkt de keuzes
        raise AuritabError("E_ARG", f"Onbekend exportformaat {args.format!r}.")
    print(f"Geschreven: {out}")
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    if args.benchmark_manifest:
        manifest_path = Path(args.benchmark_manifest)
        manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        reports = []
        for entry in manifest_data.get("clips", []):
            base = manifest_path.parent
            reference = load_reference_csv((base / entry["reference"]).resolve())
            if entry.get("predicted"):
                predicted = load_predictions((base / entry["predicted"]).resolve())
            else:
                audio_path = (base / entry["audio"]).resolve()
                workdir = (base / entry.get("workdir", f"work/{audio_path.stem}")).resolve()
                options = TranscribeOptions(
                    tuning=parse_tuning(entry.get("tuning", "eadgbe")),
                    bpm=entry.get("bpm"),
                    workdir=workdir,
                    processing_stage=args.stage,
                    diagnostics=True,
                )
                result = transcribe(audio_path, options)
                if result.diagnostics_dir is None:
                    raise AuritabError("E_OUTPUT", "diagnostics=True should produce a diagnostics directory.")
                predicted = load_predictions(result.diagnostics_dir / f"{args.stage}.json")
            reports.append(
                {
                    "clip_id": entry.get("id", entry.get("audio", entry.get("predicted"))),
                    "metrics": evaluate_notes(reference, predicted, tuple(args.onset_tolerance_ms)),
                }
            )
        aggregate: dict[str, Any] = {}
        for tolerance in (str(float(value)) for value in args.onset_tolerance_ms):
            totals = {key: 0 for key in ("true_positives", "false_positives", "false_negatives")}
            for clip in reports:
                metrics = clip["metrics"]["metrics_by_onset_tolerance_ms"][tolerance]["onset_plus_pitch"]
                for key in totals:
                    totals[key] += metrics[key]
            tp, fp, fn = totals["true_positives"], totals["false_positives"], totals["false_negatives"]
            precision = tp / (tp + fp) if tp + fp else 0.0
            recall = tp / (tp + fn) if tp + fn else 0.0
            aggregate[tolerance] = {
                **totals,
                "precision": precision,
                "recall": recall,
                "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            }
        report = {"schema": "auritab.benchmark/1", "clips": reports, "aggregate_micro": aggregate}
        if Path(args.output).suffix.lower() == ".csv":
            import csv

            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            with Path(args.output).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=[
                        "clip_id",
                        "onset_tolerance_ms",
                        "metric",
                        "true_positives",
                        "false_positives",
                        "false_negatives",
                        "precision",
                        "recall",
                        "f1",
                    ],
                )
                writer.writeheader()
                for clip in reports:
                    for tolerance, metrics in clip["metrics"]["metrics_by_onset_tolerance_ms"].items():
                        for metric_name in ("onset_only", "onset_plus_pitch"):
                            writer.writerow(
                                {
                                    "clip_id": clip["clip_id"],
                                    "onset_tolerance_ms": tolerance,
                                    "metric": metric_name,
                                    **metrics[metric_name],
                                }
                            )
            report = {
                "schema": "auritab.benchmark/1",
                "clips": reports,
                "aggregate_micro": aggregate,
                "csv_written": True,
            }
    else:
        if not args.reference or not args.predicted:
            raise AuritabError("E_ARG", "Gebruik --reference en --predicted, of --benchmark-manifest.")
        reference = load_reference_csv(Path(args.reference))
        predicted = load_predictions(Path(args.predicted))
        report = evaluate_notes(
            reference, predicted, tuple(args.onset_tolerance_ms), audio_duration_s=args.audio_duration_s
        )
    write_report(report, Path(args.output))
    sections = report.get("metrics_by_onset_tolerance_ms", {})
    if sections:
        print(
            f"Referenties: {report['reference_note_count']} | "
            f"voorspellingen: {report['predicted_note_count']}"
        )
        for tolerance, metrics in sections.items():
            score = metrics["onset_plus_pitch"]
            print(
                f"±{tolerance} ms  P={score['precision']:.3f} R={score['recall']:.3f} "
                f"F1={score['f1']:.3f} TP={score['true_positives']} FP={score['false_positives']} "
                f"FN={score['false_negatives']}"
            )
    else:
        print(f"Benchmarkclips geëvalueerd: {len(report['clips'])}")
        for tolerance, score in report.get("aggregate_micro", {}).items():
            print(
                f"micro ±{tolerance} ms  P={score['precision']:.3f} "
                f"R={score['recall']:.3f} F1={score['f1']:.3f}"
            )
    print(f"Rapport: {args.output}")
    return 0


def _cmd_sweep(args: argparse.Namespace) -> int:
    config = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else {}
    options = TranscribeOptions(
        tuning=parse_tuning(config.get("tuning", "eadgbe")),
        capo=int(config.get("capo", 0)),
        bpm=config.get("bpm"),
        time_signature=tuple(config.get("time_signature", [4, 4])),
        minimum_note_length_ms=float(config.get("minimum_note_length_ms", 127.7)),
        onset_threshold=float(config.get("onset_threshold", 0.5)),
        frame_threshold=float(config.get("frame_threshold", 0.3)),
        min_duration_s=float(config.get("min_duration_s", 0.04)),
        min_amplitude=float(config.get("min_amplitude", 0.10)),
        harmonic_filter_mode=config.get("harmonic_filter_mode", "legacy"),
        dedupe_tolerance_s=float(config.get("dedupe_tolerance_s", 0.03)),
        chord_tolerance_s=float(config.get("chord_tolerance_s", 0.04)),
    )
    report = run_sweep(
        Path(args.audio),
        Path(args.reference),
        options,
        Path(args.output),
        cache_model_output=not args.no_cache,
        interactions=not args.no_interactions,
    )
    print(f"Experimenten: {len(report['results'])}; cache gevalideerd: {report['cache_verified']}")
    print(f"Rapport: {args.output}")
    return 0


def _cmd_ablate(args: argparse.Namespace) -> int:
    report = run_ablation(
        Path(args.audio),
        Path(args.reference),
        Path(args.output_dir),
        bpm=args.bpm,
        cache_path=Path(args.model_output_cache) if args.model_output_cache else None,
        passage_start_s=args.passage_start_s,
        passage_end_s=args.passage_end_s,
    )
    for run in report["runs"]:
        print(
            f"{run['id']} profile={run['profile']} assist={run['onset_assist']} "
            f"lead={run['lead_selection']} score={run['notes_in_score']} "
            f"clean={run['cleaned_events']} exact={run['sequence_exact_matches']} "
            f"edit={run['sequence_edit_distance']} cov={run['sequence_candidate_coverage']:.3f}"
        )
    print(f"Rapport: {Path(args.output_dir) / 'ablation.json'}")
    return 0


def _cmd_reference_inspect_pdf(args: argparse.Namespace) -> int:
    try:
        report = inspect_pdf(Path(args.pdf), page_number=args.page, max_fret=args.max_fret)
    except PdfInspectionError as exc:
        raise AuritabError("E_ARG", str(exc)) from exc
    write_inspection(report, Path(args.out_dir))
    extraction = None
    if args.extract_tab:
        draft, extraction = extract_six_line_tab_draft(
            report, tuning=args.tuning, capo=args.capo, max_fret=args.max_fret
        )
        out = Path(args.out_dir)
        (out / "reference_draft.json").write_text(
            json.dumps(draft, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        with (out / "reference_draft.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["part", "sequence_index", "measure", "string", "fret", "midi_pitch"])
            for part in draft["parts"]:
                for event in part["events"]:
                    for note in event["notes"]:
                        writer.writerow(
                            [
                                part["role"],
                                event["sequence_index"],
                                "",
                                note["string"],
                                note["fret"],
                                note["midi_pitch"],
                            ]
                        )
        (out / "extraction_warnings.json").write_text(
            json.dumps(extraction, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        write_extraction_previews(report, out, extraction)

        print(
            "Experimental six-line TAB extraction produced an unverified draft."
            if extraction["supported"]
            else "No supported six-line TAB layout; empty unverified draft written."
        )
    write_pdf_summary(report, Path(args.out_dir), extraction=extraction, max_fret=args.max_fret)
    for page in report["pages"]:
        print(
            f"page {page['page']}: {page['classification']}; "
            f"text={page['text_object_count']}, vectors={page['vector_object_count']}, "
            f"images={page['embedded_image_count']}"
        )
    print(f"PDF report: {Path(args.out_dir) / 'pdf_report.json'}")
    return 0


def _cmd_reference_import_csv(args: argparse.Namespace) -> int:
    reference = import_tab_csv(
        Path(args.csv),
        tuning=parse_tuning(args.tuning),
        capo=args.capo,
        title=args.title,
        source_audio=args.source_audio,
        source_pdf=args.source_pdf,
        fingering_type=args.fingering_type,
    )
    if args.mark_verified:
        reference.validation_status = "verified"
        reference.annotation_type = "manually_verified"
    save_reference(reference, Path(args.output))
    event_count = sum(len(part.events) for part in reference.parts)
    print(f"Reference events: {event_count}; status={reference.validation_status}")
    return 0


def _cmd_reference_preview(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    score = ReferenceScore.from_dict(data)
    text = render_ascii(score, part=args.part, events_per_line=args.events_per_line)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
        print(f"ASCII preview: {output}")
    else:
        print(text, end="")
    return 0


def _cmd_reference_validate_manifest(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    errors = validate_manifest(data, base_dir=Path(args.manifest).parent)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2
    summary = summarize_manifest(data)
    print(f"Manifest valid: {summary['clip_count']} clips")
    for key in ("by_split", "by_source_type", "by_target_part", "by_bpm_category", "by_parts_present"):
        if summary[key]:
            values = ", ".join(f"{name}={count}" for name, count in sorted(summary[key].items()))
            print(f"  {key}: {values}")
    return 0


def _cmd_eval_sequence(args: argparse.Namespace) -> int:
    ref_data = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    reference = ReferenceScore.from_dict(ref_data)
    part = next((part for part in reference.parts if part.id == args.part or part.role == args.part), None)
    if part is None:
        raise AuritabError("E_ARG", f"Reference does not contain part {args.part!r}.")
    predictions = load_sequence_predictions(Path(args.predicted))
    result = evaluate_reference_part(
        part,
        predictions,
        pitch_only=not args.compare_fingering,
        weighted=args.weighted_alignment,
        ensemble=args.ensemble,
    )
    result["candidate_stage"] = args.sequence_stage or "unspecified"
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Sequence evaluation — not absolute timing accuracy")
    print(result["warning"])
    print(format_alignment(result))
    print(
        f"Edit distance={result['edit_distance']} "
        f"similarity={result['normalized_edit_similarity']:.3f}; "
        f"insertions={result['insertions']} deletions={result['deletions']} "
        f"substitutions={result['substitutions']}"
    )
    print(f"Report: {args.output}")
    return 0


def _expected_midi(score: Score, string: int, fret: int) -> int:
    n_strings = score.tuning.n_strings
    if not 0 <= string < n_strings:
        raise AuritabError("E_ARG", f"Snaar-index {string} buiten bereik 0..{n_strings - 1}.")
    if not 0 <= fret <= 24:
        raise AuritabError("E_ARG", "Fret moet tussen 0 en 24 liggen.")
    return int(score.tuning.high_first()[string]) + int(score.capo) + int(fret)


def _render_score_view(score: Score, path: Path) -> str:
    num, den = score.time_signature
    lines: list[str] = []
    lines.append(f"Bestand: {path}")
    lines.append(f"Titel: {score.title}")
    if score.source:
        lines.append(f"Bron: {score.source}")
    lines.append(
        "Meta: "
        f"tempo={score.tempo:g} BPM, maatsoort={num}/{den}, capo={score.capo}, "
        f"stemming={score.tuning.name} ({'-'.join(score.tuning.note_names())}), noten={score.n_notes}"
    )
    lines.append("Indexering: maat/event/noot zijn 1-based (eerste = 1).")
    lines.append(
        "Eventvelden: onset,duration,tie_start,tie_stop (onset/duration in kwartnoten vanaf maatstart)."
    )
    lines.append("Nootvelden: string,fret,midi,velocity,confidence (string 0=hoogste snaar).")
    if not score.measures:
        lines.append("(geen maten)")
        return "\n".join(lines) + "\n"
    for measure in sorted(score.measures, key=lambda m: m.index):
        lines.append(f"Maat {measure.index + 1} (index {measure.index + 1}/{len(score.measures)}):")
        if not measure.beats:
            lines.append("  (geen events)")
            continue
        for event_index, event in enumerate(measure.beats, start=1):
            lines.append(
                "  "
                f"event {event_index}: onset={event.onset:g} duration={event.duration:g} "
                f"tie_start={str(event.tie_start).lower()} tie_stop={str(event.tie_stop).lower()} "
                f"noten={len(event.notes)}"
            )
            for note_index, note in enumerate(event.notes, start=1):
                lines.append(
                    "    "
                    f"noot {note_index}: string={note.string} fret={note.fret} midi={note.midi} "
                    f"velocity={note.velocity:g} confidence={note.confidence:g}"
                )
    return "\n".join(lines) + "\n"


def _cmd_score_view(args: argparse.Namespace) -> int:
    path = Path(args.score)
    score = Score.load(path)
    validate_score(score)
    print(_render_score_view(score, path), end="")
    return 0


def _same_existing_path(left: Path, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _paths_same(left: Path, right: Path) -> bool:
    left_resolved = left.resolve(strict=False)
    right_resolved = right.resolve(strict=False)
    if left_resolved == right_resolved:
        return True
    left_norm = os.path.normcase(os.path.normpath(str(left_resolved)))
    right_norm = os.path.normcase(os.path.normpath(str(right_resolved)))
    if left_norm == right_norm:
        return True
    return _same_existing_path(left, right)


def _select_measure(score: Score, measure_1based: int) -> Measure:
    if measure_1based < 1:
        raise AuritabError("E_ARG", "Maat-index moet 1 of hoger zijn (1-based).")
    for measure in score.measures:
        if measure.index == measure_1based - 1:
            return measure
    available = ", ".join(str(m.index + 1) for m in score.measures) or "(geen)"
    raise AuritabError("E_ARG", f"Maat {measure_1based} niet gevonden; beschikbare maten: {available}.")


def _select_event(measure: Measure, event_1based: int) -> Event:
    if event_1based < 1 or event_1based > len(measure.beats):
        raise AuritabError(
            "E_ARG",
            f"Event-index {event_1based} buiten bereik 1..{len(measure.beats)} "
            f"voor maat {measure.index + 1}.",
        )
    return measure.beats[event_1based - 1]


def _select_note(event: Event, note_1based: int, measure_index_1based: int, event_index_1based: int) -> Note:
    if note_1based < 1 or note_1based > len(event.notes):
        raise AuritabError(
            "E_ARG",
            "Noot-index "
            f"{note_1based} buiten bereik 1..{len(event.notes)} voor maat {measure_index_1based}, "
            f"event {event_index_1based}.",
        )
    return event.notes[note_1based - 1]


def _parse_set_values(values: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in values:
        if "=" not in item:
            raise AuritabError("E_ARG", f"Ongeldige --set waarde {item!r}; gebruik veld=waarde.")
        key, raw = item.split("=", 1)
        key = key.strip().lower()
        if not key:
            raise AuritabError("E_ARG", f"Ongeldige --set waarde {item!r}; veldnaam ontbreekt.")
        result[key] = raw.strip()
    return result


def _parse_bool(value: str, field: str) -> bool:
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "ja"}:
        return True
    if text in {"0", "false", "no", "nee"}:
        return False
    raise AuritabError("E_ARG", f"Ongeldige boolean voor {field}: {value!r}; gebruik true/false.")


def _parse_int(value: str, field: str) -> int:
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise AuritabError("E_ARG", f"Ongeldige integer voor {field}: {value!r}.") from exc


def _parse_float(value: str, field: str) -> float:
    try:
        number = float(str(value).strip())
    except ValueError as exc:
        raise AuritabError("E_ARG", f"Ongeldig getal voor {field}: {value!r}.") from exc
    if number != number:  # NaN
        raise AuritabError("E_ARG", f"Ongeldig getal voor {field}: {value!r}.")
    return number


def _apply_note_edit(score: Score, note: Note, updates: dict[str, str]) -> list[str]:
    allowed = {"string", "fret", "midi", "velocity", "confidence"}
    unknown = sorted(set(updates) - allowed)
    if unknown:
        raise AuritabError("E_ARG", f"Onbekend(e) nootveld(en): {', '.join(unknown)}.")

    new_string = _parse_int(updates["string"], "string") if "string" in updates else note.string
    new_fret = _parse_int(updates["fret"], "fret") if "fret" in updates else note.fret
    if "string" in updates and not 0 <= new_string < score.tuning.n_strings:
        raise AuritabError(
            "E_ARG",
            f"Snaar-index {new_string} buiten bereik 0..{score.tuning.n_strings - 1}.",
        )
    if "fret" in updates and not 0 <= new_fret <= 24:
        raise AuritabError("E_ARG", "Fret moet tussen 0 en 24 liggen.")

    pitch_changed = "string" in updates or "fret" in updates
    midi_changed = "midi" in updates
    expected = _expected_midi(score, new_string, new_fret)

    if midi_changed:
        new_midi = _parse_int(updates["midi"], "midi")
        if not 0 <= new_midi <= 127:
            raise AuritabError("E_ARG", "MIDI moet tussen 0 en 127 liggen.")
        if new_midi != expected:
            raise AuritabError(
                "E_ARG",
                "Inconsistente noot: midi="
                f"{new_midi} past niet bij string={new_string}, fret={new_fret}, capo={score.capo}, "
                f"stemming {score.tuning.name} (verwacht midi {expected}). "
                "Geef string/fret zonder midi (MIDI wordt afgeleid) of geef een consistente combinatie.",
            )
    else:
        # Expliciete regel: bij wijziging van string/fret leiden we MIDI af uit stemming+capo.
        new_midi = expected if pitch_changed else note.midi

    if "velocity" in updates:
        velocity = _parse_float(updates["velocity"], "velocity")
        if not 0.0 <= velocity <= 1.0:
            raise AuritabError("E_ARG", "Velocity moet tussen 0 en 1 liggen.")
        note.velocity = velocity
    if "confidence" in updates:
        confidence = _parse_float(updates["confidence"], "confidence")
        if not 0.0 <= confidence <= 1.0:
            raise AuritabError("E_ARG", "Confidence moet tussen 0 en 1 liggen.")
        note.confidence = confidence

    note.string = new_string
    note.fret = new_fret
    note.midi = new_midi
    return sorted(updates)


def _apply_event_edit(event: Event, updates: dict[str, str]) -> list[str]:
    allowed = {"onset", "duration", "tie_start", "tie_stop"}
    unknown = sorted(set(updates) - allowed)
    if unknown:
        raise AuritabError("E_ARG", f"Onbekend(e) eventveld(en): {', '.join(unknown)}.")
    if "onset" in updates:
        event.onset = _parse_float(updates["onset"], "onset")
    if "duration" in updates:
        event.duration = _parse_float(updates["duration"], "duration")
    if "tie_start" in updates:
        event.tie_start = _parse_bool(updates["tie_start"], "tie_start")
    if "tie_stop" in updates:
        event.tie_stop = _parse_bool(updates["tie_stop"], "tie_stop")
    return sorted(updates)


def _cmd_score_edit(args: argparse.Namespace) -> int:
    input_path = Path(args.score)
    output_path = Path(args.out)
    if _paths_same(input_path, output_path):
        raise AuritabError("E_ARG", "Uitvoerpad mag niet hetzelfde zijn als het invoerpad.")
    if output_path.exists():
        raise AuritabError(
            "E_ARG",
            f"Uitvoerbestand bestaat al: {output_path}. "
            "Kies een nieuw --out-pad (bestaande bestanden worden niet overschreven).",
        )

    score = Score.load(input_path)
    validate_score(score)

    measure = _select_measure(score, args.measure)
    event = _select_event(measure, args.event)
    updates = _parse_set_values(args.set_values)
    if not updates:
        raise AuritabError("E_ARG", "Geef minstens één veld met --set veld=waarde.")

    if args.note is not None:
        note = _select_note(event, args.note, args.measure, args.event)
        changed = _apply_note_edit(score, note, updates)
        target = f"maat {args.measure}, event {args.event}, noot {args.note}"
    else:
        changed = _apply_event_edit(event, updates)
        target = f"maat {args.measure}, event {args.event}"

    try:
        validate_score(score)
    except AuritabError as err:
        raise AuritabError(
            "E_SCORE",
            f"Ongeldige bewerking ({target}): {err.message} Geen bestand geschreven.",
        ) from err

    if output_path.exists() or _paths_same(input_path, output_path):
        # Extra veiligheidsnet tegen race/raar pad.
        raise AuritabError("E_ARG", "Uitvoerpad is ongeldig of bestaat al; geen bestand geschreven.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(output_path.name + ".tmp-auritab-edit")
    try:
        if temp_path.exists():
            temp_path.unlink()
        score.save(temp_path)
        if output_path.exists() or _paths_same(input_path, output_path):
            raise AuritabError("E_ARG", "Uitvoerpad is ongeldig of bestaat al; geen bestand geschreven.")
        os.replace(temp_path, output_path)
    finally:
        if temp_path.exists() and not _paths_same(temp_path, output_path):
            with contextlib.suppress(OSError):
                temp_path.unlink()
    print(f"Gewijzigd: {target}")
    print(f"Velden: {', '.join(changed)}")
    print(f"Geschreven: {output_path}")
    print("Origineel ongewijzigd gelaten.")
    return 0


def _preview_payload(score: Score, path: Path) -> dict[str, Any]:
    num, den = score.time_signature
    tuning_names = score.tuning.note_names()
    measures: list[dict[str, Any]] = []
    for measure in sorted(score.measures, key=lambda m: m.index):
        events: list[dict[str, Any]] = []
        for event_index, event in enumerate(measure.beats, start=1):
            notes: list[dict[str, Any]] = []
            for note_index, note in enumerate(event.notes, start=1):
                notes.append(
                    {
                        "note_index": note_index,
                        "string": note.string,
                        "fret": note.fret,
                        "midi": note.midi,
                        "pitch_name": midi_to_name(note.midi),
                        "velocity": note.velocity,
                        "confidence": note.confidence,
                    }
                )
            events.append(
                {
                    "event_index": event_index,
                    "onset": event.onset,
                    "duration": event.duration,
                    "tie_start": event.tie_start,
                    "tie_stop": event.tie_stop,
                    "notes": notes,
                }
            )
        measures.append({"index": measure.index + 1, "event_count": len(events), "events": events})
    return {
        "schema": "auritab.score-preview/1",
        "file": str(path),
        "title": score.title,
        "source": score.source,
        "tempo_bpm": score.tempo,
        "time_signature": [num, den],
        "beats_per_measure": score.beats_per_measure,
        "capo": score.capo,
        "tuning_name": score.tuning.name,
        "tuning_low_to_high": tuning_names,
        "tuning_high_to_low": list(reversed(tuning_names)),
        "n_strings": score.tuning.n_strings,
        "n_measures": len(score.measures),
        "n_notes": score.n_notes,
        "measures": measures,
    }


def _render_score_preview_html(payload: dict[str, Any]) -> str:
    data_json = (
        json.dumps(payload, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    file_name = html.escape(str(payload.get("file", "")), quote=True)
    template = """<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy"
        content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';">
  <title>Auritab score preview</title>
  <style>
    :root {
      --paper: #f5f2eb;
      --surface: #fffdf9;
      --surface-alt: #faf8f2;
      --ink: #202622;
      --ink-soft: #4b554f;
      --muted: #6c7670;
      --border: #ded8cb;
      --border-soft: #eae5da;
      --accent: #1d6b58;
      --accent-dark: #145344;
      --accent-soft: #e6f2ec;
      --accent-line: #96c4b4;
      --shadow: 0 1px 2px rgba(32, 38, 34, 0.04), 0 8px 28px rgba(32, 38, 34, 0.05);
      --radius: 14px;
      --row-h: 48px;
      --label-w: 92px;
      --block-gap: 12px;
    }
    * { box-sizing: border-box; }
    html { background: var(--paper); }
    body {
      margin: 0;
      color: var(--ink);
      background:
        radial-gradient(circle at 12% 0%, rgba(29, 107, 88, 0.06), transparent 38%),
        radial-gradient(circle at 92% 8%, rgba(173, 100, 42, 0.04), transparent 34%),
        var(--paper);
      font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }
    button, select, input { font: inherit; }
    :focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
    code {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.9em;
    }
    .topbar {
      border-bottom: 1px solid var(--border);
      background: rgba(255, 253, 249, 0.85);
    }
    .topbar-inner {
      max-width: 1380px;
      margin: 0 auto;
      padding: 14px 28px;
      display: flex;
      align-items: center;
      gap: 14px;
      flex-wrap: wrap;
    }
    .brand { display: flex; align-items: center; gap: 11px; font-weight: 700; font-size: 1.05rem; }
    .brand-mark {
      width: 30px; height: 26px; display: grid;
      align-content: space-between; padding: 3px 0;
    }
    .brand-mark i { display: block; height: 1.5px; border-radius: 2px; background: var(--accent); }
    .brand-mark i:nth-child(2n) { opacity: 0.65; }
    .topbar-sub { color: var(--muted); font-size: 0.88rem; }
    .status-badge {
      margin-left: auto;
      display: inline-flex; align-items: center; gap: 7px;
      padding: 5px 12px; border-radius: 999px;
      background: var(--accent-soft); color: var(--accent-dark);
      border: 1px solid var(--accent-line);
      font-size: 0.8rem; font-weight: 650;
    }
    .status-badge::before {
      content: ""; width: 7px; height: 7px; border-radius: 50%;
      background: var(--accent);
    }
    .layout {
      max-width: 1380px; margin: 0 auto; padding: 26px 28px 20px;
      display: grid; grid-template-columns: minmax(0, 1fr) 326px;
      gap: 22px; align-items: start;
    }
    .card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); box-shadow: var(--shadow);
    }
    .score-card { padding: 22px 24px 20px; min-width: 0; }
    .intro {
      display: flex; align-items: baseline; justify-content: space-between;
      gap: 16px; flex-wrap: wrap; margin-bottom: 18px;
    }
    .intro h1 { margin: 0; font-size: 1.5rem; letter-spacing: -0.02em; font-weight: 680; }
    .intro p { margin: 3px 0 0; color: var(--muted); font-size: 0.88rem; }
    .file-line code { color: var(--ink-soft); overflow-wrap: anywhere; }
    .meta-chips { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .chip {
      padding: 4px 10px; border-radius: 8px;
      background: var(--surface-alt); border: 1px solid var(--border-soft);
      color: var(--ink-soft); font-size: 0.82rem; max-width: 420px;
    }
    .chip strong { color: var(--ink); font-weight: 650; }
    .nav-row, .view-row {
      display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
      padding: 12px 14px; border: 1px solid var(--border-soft);
      border-radius: 11px; background: var(--surface-alt);
    }
    .nav-row { margin-bottom: 12px; }
    .view-row { margin-bottom: 20px; }
    .nav-label, .view-label {
      font-size: 0.8rem; font-weight: 650; color: var(--muted);
      text-transform: uppercase; letter-spacing: 0.06em;
    }
    .nav-btn {
      width: 32px; height: 32px; border-radius: 9px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); cursor: pointer;
      display: grid; place-items: center; font-size: 1rem; line-height: 1;
      transition: border-color 0.15s, color 0.15s, background 0.15s;
    }
    .nav-btn:hover:not(:disabled) {
      border-color: var(--accent-line); color: var(--accent-dark); background: var(--accent-soft);
    }
    .nav-btn:disabled { opacity: 0.4; cursor: default; }
    .view-select {
      padding: 5px 10px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); font-size: 0.85rem; font-weight: 600;
    }
    .range-info {
      font-size: 0.8rem; color: var(--ink-soft); font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .spacing-input { width: 96px; accent-color: var(--accent); cursor: pointer; }
    .measure-list { display: flex; gap: 6px; flex-wrap: wrap; }
    .measure-btn {
      padding: 6px 13px; border-radius: 9px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink-soft);
      font-size: 0.88rem; font-weight: 600; cursor: pointer; transition: all 0.15s;
    }
    .measure-btn:hover { border-color: var(--accent-line); color: var(--accent-dark); }
    .measure-btn[aria-current="true"] {
      background: var(--accent); border-color: var(--accent); color: #fff;
      box-shadow: 0 2px 6px rgba(29, 107, 88, 0.22);
    }
    .measure-heading {
      display: flex; align-items: baseline; justify-content: space-between;
      gap: 12px; flex-wrap: wrap; margin-bottom: 10px;
    }
    .measure-heading h2 {
      margin: 0; font-size: 1.08rem; font-weight: 650; letter-spacing: -0.01em;
    }
    .measure-heading span { font-size: 0.84rem; color: var(--muted); }
    .tab-frame {
      border: 1px solid var(--border-soft); border-radius: 12px;
      background: linear-gradient(180deg, #fffefb, #fbf9f3);
      padding: 16px 18px 14px;
      max-height: 72vh;
      overflow: auto;
    }
    .tab-scroll { min-width: 100%; }
    .measure-stack {
      display: grid;
      gap: var(--block-gap);
    }
    .tab-system {
      border: 1px solid var(--border-soft);
      border-radius: 10px;
      background: rgba(255, 255, 255, 0.6);
      padding: 8px 0 10px;
    }
    .system-head {
      display: grid; grid-template-columns: var(--label-w) minmax(0, 1fr);
      align-items: end; margin-bottom: 6px;
    }
    .system-hint { font-size: 0.7rem; color: var(--muted); padding-left: 4px; padding-bottom: 2px; }
    .measure-numbers { position: relative; height: 46px; }
    .measure-slot { position: absolute; top: 0; }
    .measure-pick {
      position: absolute; top: 0; left: 50%; transform: translateX(-50%);
      border: 0; background: transparent; color: var(--ink-soft);
      font-size: 0.86rem; font-weight: 680; cursor: pointer;
      padding: 2px 8px; border-radius: 6px; white-space: nowrap;
    }
    .measure-pick:hover { background: var(--surface-alt); color: var(--accent-dark); }
    .measure-pick[aria-current="true"] {
      background: var(--accent-soft); color: var(--accent-dark);
    }
    .beat-ticks { position: absolute; left: 0; right: 0; bottom: 0; height: 20px; }
    .ruler-tick {
      position: absolute; bottom: 0; transform: translateX(-50%);
      font-size: 0.72rem; font-weight: 600; color: var(--muted);
      display: flex; flex-direction: column; align-items: center; gap: 3px;
      white-space: nowrap;
    }
    .ruler-tick::after { content: ""; width: 1px; height: 6px; background: var(--border); }
    .tab-grid {
      display: grid; grid-template-columns: var(--label-w) minmax(0, 1fr); align-items: start;
    }
    .string-labels { position: relative; }
    .string-label {
      position: absolute; left: 0; right: 10px; height: var(--row-h);
      display: flex; align-items: center; justify-content: flex-end; gap: 7px;
      color: var(--ink-soft);
    }
    .string-label .pitch {
      font-size: 0.88rem; font-weight: 700;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .string-label .ord { font-size: 0.7rem; color: var(--muted); font-variant-numeric: tabular-nums; }
    .system-lanes { position: relative; min-width: 0; }
    .measure-region {
      position: absolute; top: -4px; bottom: -4px; border-radius: 6px;
      pointer-events: none;
    }
    .measure-region.is-selected {
      background: rgba(230, 242, 236, 0.42);
      border-left: 1px solid rgba(29, 107, 88, 0.28);
      border-right: 1px solid rgba(29, 107, 88, 0.28);
    }
    .staff-line {
      position: absolute; left: 0; right: 0; height: 1.5px;
      background: #c9c2b3; border-radius: 2px;
    }
    .staff-line.accent-line { background: #b5ab98; }
    .beat-line {
      position: absolute; top: -4px; bottom: -4px; width: 1px;
      background: rgba(110, 120, 112, 0.14);
    }
    .measure-end-line {
      position: absolute; top: -4px; bottom: -4px; width: 2px;
      background: #9b9384; border-radius: 1px;
    }
    .onset-line {
      position: absolute; top: -4px; bottom: -4px; width: 1px;
      background: rgba(29, 107, 88, 0.22);
    }
    .onset-line.is-active {
      border-left: 1.5px dashed rgba(29, 107, 88, 0.6);
      background: transparent;
    }
    .event-column {
      position: absolute; top: 0; bottom: 0; border-radius: 10px;
      background: rgba(29, 107, 88, 0.035); pointer-events: none;
    }
    .event-column.is-active { background: rgba(29, 107, 88, 0.085); }
    .string-guide {
      position: absolute; height: var(--row-h);
      background: rgba(29, 107, 88, 0.055); border-radius: 6px; pointer-events: none;
    }
    .shift-link {
      position: absolute; height: 2px; border-radius: 2px;
      background: rgba(29, 107, 88, 0.55); pointer-events: none;
    }
    .note-btn {
      position: absolute; transform: translate(-50%, -50%);
      min-width: 30px; height: 30px; padding: 0 6px; border-radius: 8px;
      border: 1.5px solid transparent; background: var(--surface); color: var(--ink);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.94rem; font-weight: 700; font-variant-numeric: tabular-nums;
      cursor: pointer; z-index: 2;
      box-shadow: 0 0 0 3px var(--surface), 0 1px 3px rgba(32, 38, 34, 0.09);
      transition: transform 0.12s, background 0.12s, border-color 0.12s, box-shadow 0.12s;
    }
    .note-btn:hover {
      border-color: var(--accent-line); transform: translate(-50%, -50%) scale(1.08);
    }
    .note-btn[aria-pressed="true"] {
      background: var(--accent); border-color: var(--accent-dark); color: #fff;
      box-shadow: 0 0 0 3px var(--surface), 0 3px 10px rgba(29, 107, 88, 0.28);
      transform: translate(-50%, -50%) scale(1.1); z-index: 3;
    }
    .note-btn[aria-pressed="true"]::after {
      content: ""; position: absolute; inset: -5px; border-radius: 11px;
      border: 1px dashed rgba(29, 107, 88, 0.45); pointer-events: none;
    }
    .empty-measure {
      position: absolute; top: calc(50% - 22px);
      text-align: center; color: var(--muted); font-size: 0.9rem;
    }
    .tab-caption {
      margin: 14px 2px 0; display: flex; gap: 8px; align-items: flex-start;
      font-size: 0.8rem; color: var(--muted);
    }
    .tab-caption strong { color: var(--ink-soft); font-weight: 600; }
    .dot {
      flex: 0 0 auto; width: 6px; height: 6px; border-radius: 50%;
      background: var(--accent-line); margin-top: 7px;
    }
    .detail-card { padding: 22px 20px 20px; position: sticky; top: 20px; }
    .eyebrow {
      font-size: 0.74rem; font-weight: 700; letter-spacing: 0.08em;
      text-transform: uppercase; color: var(--accent); margin-bottom: 12px;
    }
    .pitch-display {
      display: flex; align-items: baseline; gap: 10px;
      padding-bottom: 16px; border-bottom: 1px solid var(--border-soft);
    }
    .pitch-big {
      font-size: 2.5rem; line-height: 1; font-weight: 700;
      letter-spacing: -0.03em; color: var(--ink);
    }
    .pitch-sub { font-size: 0.84rem; color: var(--muted); }
    .fact-list { margin: 16px 0 0; display: grid; gap: 12px; }
    .fact { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
    .fact dt { color: var(--muted); font-size: 0.85rem; }
    .fact dd {
      margin: 0; text-align: right; font-weight: 620; font-size: 0.93rem; color: var(--ink);
    }
    .fact dd small { display: block; font-weight: 400; font-size: 0.76rem; color: var(--muted); }
    .time-note {
      margin-top: 16px; padding: 10px 12px; border-radius: 9px;
      background: var(--surface-alt); border: 1px solid var(--border-soft);
      font-size: 0.8rem; color: var(--ink-soft);
    }
    .readonly-note {
      margin-top: 16px; padding: 12px 13px; border-radius: 10px;
      background: var(--accent-soft); border: 1px solid var(--accent-line);
      font-size: 0.8rem; color: var(--accent-dark);
      display: flex; gap: 9px; align-items: flex-start;
    }
    .readonly-note strong { font-weight: 680; }
    .status-dot {
      flex: 0 0 auto; width: 7px; height: 7px; border-radius: 50%;
      background: var(--accent); margin-top: 6px;
    }
    details.tech {
      margin-top: 16px; border-top: 1px solid var(--border-soft); padding-top: 12px;
    }
    details.tech summary {
      cursor: pointer; font-size: 0.85rem; font-weight: 600;
      color: var(--ink-soft); list-style: none; display: flex; align-items: center; gap: 7px;
    }
    details.tech summary::-webkit-details-marker { display: none; }
    details.tech summary::before {
      content: "\\25b8"; color: var(--muted); font-size: 0.8rem; transition: transform 0.15s;
    }
    details.tech[open] summary::before { transform: rotate(90deg); }
    .tech-body { margin-top: 10px; display: grid; gap: 7px; font-size: 0.8rem; color: var(--muted); }
    .tech-row { display: flex; justify-content: space-between; gap: 10px; }
    .tech-row strong { color: var(--ink-soft); font-weight: 600; font-variant-numeric: tabular-nums; }
    .tech-caveat { margin: 6px 0 0; font-size: 0.75rem; line-height: 1.45; color: var(--muted); }
    .limits {
      max-width: 1380px; margin: 0 auto 20px; padding: 16px 20px;
      border-radius: 12px; background: rgba(255, 253, 249, 0.72);
      border: 1px solid var(--border-soft); display: flex; gap: 18px;
      flex-wrap: wrap; align-items: baseline; font-size: 0.82rem; color: var(--ink-soft);
    }
    .limits strong { font-weight: 650; color: var(--ink); }
    .limits ul {
      margin: 0; padding-left: 18px; display: flex; gap: 6px 22px;
      flex-wrap: wrap; list-style: "· ";
    }
    .limits li { padding-left: 2px; }
    .footer {
      max-width: 1380px; margin: 0 auto; padding: 0 28px 28px;
      font-size: 0.76rem; color: var(--muted);
    }
    @media (max-width: 980px) {
      .layout { grid-template-columns: 1fr; }
      .detail-card { position: static; }
    }
    @media (max-width: 640px) {
      :root { --label-w: 68px; --row-h: 42px; }
      .layout { padding: 16px 14px; }
      .score-card { padding: 16px 14px; }
      .topbar-inner { padding: 12px 14px; }
      .status-badge { margin-left: 0; }
      .string-label .ord { display: none; }
      .limits, .footer { margin-left: 14px; margin-right: 14px; padding-left: 14px; padding-right: 14px; }
    }
    @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand" aria-label="Auritab">
        <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i></span>
        <span>Auritab</span>
      </div>
      <span class="topbar-sub">Lokale scorepreview · vier maten per TAB-systeem</span>
      <span class="status-badge">Alleen bekijken</span>
    </div>
  </header>

  <main class="layout">
    <section class="card score-card" aria-label="Tablatuurweergave">
      <div class="intro">
        <div>
          <h1 id="scoreTitle"></h1>
          <p id="scoreSubtitle"></p>
          <p class="file-line">Bestand: <code>__FILE__</code></p>
        </div>
        <div class="meta-chips" id="metaChips"></div>
      </div>

      <nav class="nav-row" aria-label="Maatnavigatie">
        <span class="nav-label">Maten</span>
        <button class="nav-btn" id="prevMeasure" type="button" aria-label="Vorige maat">&#8249;</button>
        <div class="measure-list" id="measureList"></div>
        <button class="nav-btn" id="nextMeasure" type="button" aria-label="Volgende maat">&#8250;</button>
      </nav>

      <div class="view-row" aria-label="Zichtbare maten">
        <label class="view-label" for="rangeSelect">Zichtbare maten</label>
        <select class="view-select" id="rangeSelect">
          <option value="8">8 maten</option>
          <option value="16">16 maten</option>
          <option value="24">24 maten</option>
          <option value="32">32 maten</option>
          <option value="40">40 maten</option>
          <option value="0">Alle maten</option>
        </select>
        <button class="nav-btn" id="prevBlock" type="button" aria-label="Vorig blok">&#8249;</button>
        <span class="range-info" id="rangeInfo"></span>
        <button class="nav-btn" id="nextBlock" type="button" aria-label="Volgend blok">&#8250;</button>
        <label class="view-label" for="spacingRange">Maatafstand</label>
        <input class="spacing-input" id="spacingRange" type="range"
               min="0" max="48" step="4" value="12">
        <span class="range-info" id="spacingInfo">12 px</span>
      </div>

      <div class="measure-heading">
        <h2 id="measureTitle"></h2>
        <span id="measureSummary"></span>
      </div>

      <div class="tab-frame" id="tabFrame">
        <div class="tab-scroll" id="tabScroll">
          <div class="measure-stack" id="measureStack" role="group"
               aria-label="TAB-systemen met vier maten per systeem"></div>
        </div>
      </div>

      <div class="tab-caption">
        <span class="dot" aria-hidden="true"></span>
        <span><strong>Schematische plaatsing:</strong> events staan op hun opgeslagen
          <em>onset</em> (kwartnoten vanaf de maatstart). Vier opeenvolgende maten staan op
          één TAB-systeem met doorlopende snaarlijnen, verticale maatstrepen en maatnummers
          erboven; daaronder volgt het volgende systeem. Maat-, event- en nootindexen zijn
          <strong>1-based</strong>; <code>string</code> is <strong>0-based</strong> met
          <code>string 0</code> als hoogste snaar. Dit is geen audio-synchronisatie en geen
          volledige ritmenotatie. Kies het aantal zichtbare maten of "Alle maten". Staan meerdere noten
          dicht bij elkaar op dezelfde snaar, dan wijkt een fretnummer iets uit naar rechts;
          de lijn naar de exacte onset-lijn en het detailpaneel tonen de opgeslagen positie.
          Klik op een fretnummer of maatnummer om een noot te bekijken; de weergave scrollt
          daarbij niet automatisch.</span>
      </div>
    </section>

    <aside class="card detail-card" aria-label="Geselecteerde noot">
      <div class="eyebrow">Geselecteerde noot</div>
      <div class="pitch-display">
        <span class="pitch-big" id="pitchBig"></span>
        <span class="pitch-sub">klinkende toonhoogte</span>
      </div>

      <dl class="fact-list">
        <div class="fact"><dt>Snaar</dt><dd id="factString"></dd></div>
        <div class="fact"><dt>Fret</dt><dd id="factFret"></dd></div>
        <div class="fact"><dt>Positie</dt><dd id="factPosition"></dd></div>
      </dl>

      <div class="time-note" id="timeNote"></div>

      <div class="readonly-note">
        <span class="status-dot" aria-hidden="true"></span>
        <span><strong>Alleen bekijken.</strong> Bewerken, opslaan en exporteren zijn niet
          beschikbaar in deze preview.</span>
      </div>

      <details class="tech" id="techDetails">
        <summary>Technische details</summary>
        <div class="tech-body">
          <div class="tech-row">
            <span>string (0-based, 0 = hoogste snaar)</span><strong id="techString"></strong>
          </div>
          <div class="tech-row"><span>fret</span><strong id="techFret"></strong></div>
          <div class="tech-row"><span>midi</span><strong id="techMidi"></strong></div>
          <div class="tech-row"><span>velocity (modelwaarde)</span><strong id="techVelocity"></strong></div>
          <div class="tech-row">
            <span>model-confidence (modelwaarde)</span><strong id="techConfidence"></strong>
          </div>
          <p class="tech-caveat">Velocity en confidence zijn modelwaarden uit de score;
            confidence is geen gekalibreerde zekerheid en geen belofte over juistheid.</p>
        </div>
      </details>
    </aside>
  </main>

  <section class="limits" aria-label="Beperkingen">
    <strong>Beperkingen</strong>
    <ul>
      <li>één impliciete partij</li>
      <li>geen audio-afstemming of volledige ritmenotatie</li>
      <li>geen bends, slides, hammer-ons of pull-offs in het scoremodel</li>
    </ul>
  </section>
  <footer class="footer">Lokale, alleen-lezen preview · geen netwerkverzoeken ·
    geen bestandswijzigingen.</footer>

  <script type="application/json" id="score-data">__DATA__</script>
  <script>
    (function () {
      "use strict";
      const DATA = JSON.parse(document.getElementById("score-data").textContent);
      const ROW_H = 48;
      const EDGE = 30;
      const NOTE_MIN_GAP = 34;
      const MEASURES_PER_SYSTEM = 4;
      const beats = DATA.beats_per_measure;
      const $ = (id) => document.getElementById(id);

      function fmt(value) {
        return Number(value).toFixed(3).replace(/0+$/, "").replace(/\\.$/, "").replace(".", ",");
      }

      function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = String(text);
        return node;
      }

      function xForOnset(onset, width) {
        const usable = Math.max(width - 2 * EDGE, 1);
        return EDGE + (onset / beats) * usable;
      }

      // 0 betekent "Alle maten"; anders een venster van maximaal range maten.
      const state = { measure: 0, event: 0, note: 0, range: 8, windowStart: 0, spacing: 12 };

      function visibleCount() {
        return state.range === 0
          ? DATA.measures.length
          : Math.min(state.range, DATA.measures.length);
      }

      function clampWindow(includeSelected) {
        const count = visibleCount();
        if (state.range === 0 || count >= DATA.measures.length) {
          state.windowStart = 0;
          return;
        }
        const maxStart = DATA.measures.length - count;
        state.windowStart = Math.max(0, Math.min(state.windowStart, maxStart));
        if (includeSelected &&
            (state.measure < state.windowStart || state.measure >= state.windowStart + count)) {
          state.windowStart = Math.max(0, Math.min(
            Math.floor(state.measure / count) * count, maxStart
          ));
        }
      }

      function visibleIndexes() {
        const count = visibleCount();
        const result = [];
        for (let i = state.windowStart; i < state.windowStart + count; i++) result.push(i);
        return result;
      }

      function initStatic() {
        $("scoreTitle").textContent = DATA.title || "Auritab score";
        $("scoreSubtitle").textContent = DATA.source ? "Bron: " + DATA.source : "Lokale scorepreview";
        const chips = [
          ["Maatsoort", DATA.time_signature.join("/")],
          ["Tempo", DATA.tempo_bpm + " BPM"],
          ["Capo", DATA.capo],
          ["Snaren", DATA.n_strings],
          ["Stemming", DATA.tuning_name + " · " + DATA.tuning_high_to_low.join("-") + " (hoog → laag)"]
        ];
        const meta = $("metaChips");
        for (const [label, value] of chips) {
          const chip = el("span", "chip");
          chip.append(el("strong", null, label + ": "), document.createTextNode(String(value)));
          meta.appendChild(chip);
        }
        const list = $("measureList");
        DATA.measures.forEach((_m, idx) => {
          const btn = el("button", "measure-btn", "Maat " + (idx + 1));
          btn.type = "button";
          btn.addEventListener("click", () => selectMeasure(idx));
          list.appendChild(btn);
        });
        $("prevMeasure").addEventListener("click", () => selectMeasure(state.measure - 1));
        $("nextMeasure").addEventListener("click", () => selectMeasure(state.measure + 1));
        $("rangeSelect").addEventListener("change", () => {
          const chosen = Number($("rangeSelect").value);
          state.range = chosen > 0 ? Math.min(chosen, 40) : 0;
          state.windowStart = 0;
          clampWindow(true);
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("prevBlock").addEventListener("click", () => {
          state.windowStart = Math.max(0, state.windowStart - visibleCount());
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("nextBlock").addEventListener("click", () => {
          const maxStart = Math.max(0, DATA.measures.length - visibleCount());
          state.windowStart = Math.min(maxStart, state.windowStart + visibleCount());
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("spacingRange").addEventListener("input", () => {
          state.spacing = Number($("spacingRange").value);
          $("measureStack").style.setProperty("--block-gap", state.spacing + "px");
          $("spacingInfo").textContent = state.spacing + " px";
        });
      }

      function selectMeasure(index) {
        if (index < 0 || index >= DATA.measures.length) return;
        state.measure = index;
        state.event = 0;
        state.note = 0;
        const before = state.windowStart;
        clampWindow(true);
        if (state.windowStart !== before) renderStack();
        updateSelection();
        updateDetails();
      }

      function selectNote(measureIdx, eventIdx, noteIdx) {
        if (measureIdx < 0 || measureIdx >= DATA.measures.length) return;
        state.measure = measureIdx;
        state.event = eventIdx;
        state.note = noteIdx;
        const before = state.windowStart;
        clampWindow(true);
        if (state.windowStart !== before) renderStack();
        updateSelection();
        updateDetails();
      }

      function currentNote() {
        const measure = DATA.measures[state.measure];
        const event = measure.events[state.event];
        return { measure, event, note: event ? event.notes[state.note] : null };
      }

      function availableWidth() {
        const frame = $("tabFrame");
        return Math.max((frame ? frame.clientWidth : 800) - 38, 240);
      }

      function layoutNotes(measure, width) {
        const items = [];
        measure.events.forEach((ev, eventIdx) => {
          const exactX = xForOnset(ev.onset, width);
          ev.notes.forEach((n, noteIdx) => {
            items.push({
              eventIdx, noteIdx, note: n, event: ev,
              exactX, row: n.string, x: exactX, shifted: false
            });
          });
        });
        // Alleen binnen dezelfde snaar iets uitwijken bij te dichte onsets;
        // nooit naar links, zodat de exacte onset-lijn een betrouwbaar referentiepunt blijft.
        for (let row = 0; row < DATA.n_strings; row++) {
          const rowItems = items.filter((it) => it.row === row)
            .sort((a, b) => a.exactX - b.exactX || a.eventIdx - b.eventIdx);
          for (let i = 1; i < rowItems.length; i++) {
            rowItems[i].x = Math.max(rowItems[i].x, rowItems[i - 1].x + NOTE_MIN_GAP);
          }
          rowItems.forEach((it) => { it.shifted = it.x - it.exactX > 2; });
        }
        const maxX = items.reduce((m, it) => Math.max(m, it.x), EDGE);
        return { items, requiredWidth: Math.max(width, maxX + EDGE + 4) };
      }

      function labelWidth() {
        const value = parseFloat(
          getComputedStyle(document.documentElement).getPropertyValue("--label-w")
        );
        return Number.isFinite(value) && value > 0 ? value : 92;
      }

      // Gedeelde maatbreedte voor alle zichtbare maten: minimaal leesbaar,
      // groeiend bij dichte onsets, en horizontaal scrollbaar op smallere schermen.
      function systemMeasureWidth(indexes) {
        const avail = Math.max(availableWidth() - labelWidth(), 0);
        let width = Math.min(280, Math.max(200, Math.floor(avail / MEASURES_PER_SYSTEM)));
        for (let pass = 0; pass < 3; pass++) {
          let needed = width;
          for (const idx of indexes) {
            needed = Math.max(needed, layoutNotes(DATA.measures[idx], width).requiredWidth);
          }
          if (needed <= width + 1) break;
          width = needed;
        }
        return width;
      }

      function renderLabels(container) {
        const labels = el("div", "string-labels");
        labels.setAttribute("aria-hidden", "true");
        labels.style.height = (DATA.n_strings * ROW_H) + "px";
        DATA.tuning_high_to_low.forEach((name, row) => {
          const item = el("div", "string-label");
          item.style.top = (row * ROW_H) + "px";
          item.append(
            el("span", "pitch", name),
            el("span", "ord", "snaar " + (row + 1))
          );
          labels.appendChild(item);
        });
        container.appendChild(labels);
      }

      function renderSystem(systemIdx, indexes, measureWidth) {
        const systemWidth = MEASURES_PER_SYSTEM * measureWidth;
        const lanesHeight = DATA.n_strings * ROW_H;
        const system = el("div", "tab-system");
        system.setAttribute("data-system", String(systemIdx + 1));
        system.setAttribute("data-measures", indexes.map((i) => i + 1).join(","));

        const head = el("div", "system-head");
        head.appendChild(el("div", "system-hint", "tel · kwartnoten · snaar 0 = hoog"));
        const numbers = el("div", "measure-numbers");
        numbers.style.width = systemWidth + "px";
        head.appendChild(numbers);

        const grid = el("div", "tab-grid");
        renderLabels(grid);
        const lanes = el("div", "system-lanes");
        lanes.setAttribute("data-system-lanes", String(systemIdx + 1));
        lanes.style.width = systemWidth + "px";
        lanes.style.height = lanesHeight + "px";
        grid.appendChild(lanes);
        system.append(head, grid);

        // Doorlopende snaarlijnen over de vier maten van dit systeem.
        DATA.tuning_high_to_low.forEach((_name, row) => {
          const line = el("div", "staff-line" + (row === 0 ? " accent-line" : ""));
          line.style.top = (row * ROW_H + ROW_H / 2) + "px";
          lanes.appendChild(line);
        });

        indexes.forEach((measureIndex, slot) => {
          const measure = DATA.measures[measureIndex];
          const measureNo = measureIndex + 1;
          const left = slot * measureWidth;

          const region = el("div", "measure-region");
          region.setAttribute("data-measure-region", String(measureNo));
          region.style.left = left + "px";
          region.style.width = measureWidth + "px";
          lanes.appendChild(region);

          const slotHead = el("div", "measure-slot");
          slotHead.style.left = left + "px";
          slotHead.style.width = measureWidth + "px";
          const pick = el("button", "measure-pick", "Maat " + measureNo);
          pick.type = "button";
          pick.setAttribute("data-measure-pick", String(measureNo));
          pick.addEventListener("click", () => selectMeasure(measureIndex));
          const ticks = el("div", "beat-ticks");
          ticks.setAttribute("aria-hidden", "true");
          const tickValues = [];
          for (let q = 0; q < beats; q += 1) tickValues.push(q);
          if (tickValues[tickValues.length - 1] !== beats) tickValues.push(beats);
          for (const q of tickValues) {
            const tick = el("div", "ruler-tick", fmt(q));
            tick.style.left = xForOnset(q, measureWidth) + "px";
            ticks.appendChild(tick);
          }
          slotHead.append(pick, ticks);
          numbers.appendChild(slotHead);

          for (let q = 0; q < beats; q += 1) {
            const line = el("div", "beat-line");
            line.style.left = (left + xForOnset(q, measureWidth)) + "px";
            lanes.appendChild(line);
          }
          const endLine = el("div", "measure-end-line");
          endLine.setAttribute("aria-hidden", "true");
          endLine.style.left = (left + measureWidth) + "px";
          lanes.appendChild(endLine);

          if (!measure.events.length) {
            const empty = el("div", "empty-measure", "Geen events in deze maat");
            empty.style.left = left + "px";
            empty.style.width = measureWidth + "px";
            lanes.appendChild(empty);
            return;
          }

          const items = layoutNotes(measure, measureWidth).items;
          measure.events.forEach((ev, eventIdx) => {
            const exactX = left + xForOnset(ev.onset, measureWidth);
            const onsetLine = el("div", "onset-line");
            onsetLine.setAttribute("data-measure", String(measureNo));
            onsetLine.setAttribute("data-event", String(ev.event_index));
            onsetLine.style.left = exactX + "px";
            lanes.appendChild(onsetLine);
            const evItems = items.filter((it) => it.eventIdx === eventIdx);
            const minX = Math.min(...evItems.map((it) => it.x));
            const maxX = Math.max(...evItems.map((it) => it.x));
            const col = el("div", "event-column");
            col.setAttribute("data-measure", String(measureNo));
            col.setAttribute("data-event", String(ev.event_index));
            col.style.left = (left + minX - 22) + "px";
            col.style.width = (maxX - minX + 44) + "px";
            lanes.appendChild(col);
          });

          const guide = el("div", "string-guide");
          guide.setAttribute("data-string-guide", String(measureNo));
          guide.style.left = (left - 8) + "px";
          guide.style.width = (measureWidth + 16) + "px";
          guide.style.display = "none";
          lanes.appendChild(guide);

          for (const it of items) {
            const y = it.row * ROW_H + ROW_H / 2;
            const x = left + it.x;
            const exactX = left + it.exactX;
            if (it.shifted) {
              const link = el("div", "shift-link");
              link.style.left = Math.min(exactX, x) + "px";
              link.style.width = Math.abs(x - exactX) + "px";
              link.style.top = y + "px";
              lanes.appendChild(link);
            }
            const s = DATA.tuning_high_to_low[it.note.string];
            const btn = el("button", "note-btn", it.note.fret);
            btn.type = "button";
            btn.style.left = x + "px";
            btn.style.top = y + "px";
            btn.setAttribute("aria-pressed", "false");
            btn.setAttribute("data-measure", String(measureNo));
            btn.setAttribute("data-event", String(it.event.event_index));
            btn.setAttribute("data-note", String(it.note.note_index));
            btn.setAttribute("data-onset", String(it.event.onset));
            btn.setAttribute("data-shifted", it.shifted ? "true" : "false");
            btn.setAttribute(
              "aria-label",
              "Maat " + measureNo + ", event " + it.event.event_index +
              ", noot " + it.note.note_index + ": " + s + "-snaar, fret " + it.note.fret +
              ", klinkend " + it.note.pitch_name
            );
            btn.title = s + "-snaar · fret " + it.note.fret + " · " + it.note.pitch_name +
              " · onset " + fmt(it.event.onset) + " kwartnoten";
            btn.addEventListener("click", () => selectNote(measureIndex, it.eventIdx, it.noteIdx));
            lanes.appendChild(btn);
          }
        });
        return system;
      }

      function renderStack() {
        const indexes = visibleIndexes();
        const measureWidth = systemMeasureWidth(indexes);
        const frame = $("tabFrame");
        const scrollTop = frame ? frame.scrollTop : 0;
        $("tabScroll").style.minWidth =
          (labelWidth() + MEASURES_PER_SYSTEM * measureWidth + 4) + "px";
        const stack = $("measureStack");
        stack.style.setProperty("--block-gap", state.spacing + "px");
        stack.replaceChildren();
        for (let start = 0; start < indexes.length; start += MEASURES_PER_SYSTEM) {
          stack.appendChild(renderSystem(
            Math.floor(start / MEASURES_PER_SYSTEM),
            indexes.slice(start, start + MEASURES_PER_SYSTEM),
            measureWidth
          ));
        }
        if (frame) frame.scrollTop = scrollTop;
      }

      function updateSelection() {
        const measureNo = state.measure + 1;
        const eventNo = DATA.measures[state.measure].events[state.event]?.event_index;
        const selectedNote = currentNote().note;
        Array.from($("measureList").children).forEach((btn, idx) => {
          btn.setAttribute("aria-current", idx === state.measure ? "true" : "false");
        });
        document.querySelectorAll("[data-measure-region]").forEach((region) => {
          region.classList.toggle("is-selected", region.dataset.measureRegion === String(measureNo));
        });
        document.querySelectorAll("[data-measure-pick]").forEach((btn) => {
          btn.setAttribute("aria-current", btn.dataset.measurePick === String(measureNo)
            ? "true" : "false");
        });
        document.querySelectorAll(".onset-line, .event-column").forEach((node) => {
          const active = node.dataset.measure === String(measureNo) &&
            node.dataset.event === String(eventNo);
          node.classList.toggle("is-active", active);
        });
        document.querySelectorAll("[data-string-guide]").forEach((guide) => {
          guide.style.display = guide.dataset.stringGuide === String(measureNo) &&
            selectedNote ? "" : "none";
          if (selectedNote && guide.dataset.stringGuide === String(measureNo)) {
            guide.style.top = (selectedNote.string * ROW_H) + "px";
          }
        });
        document.querySelectorAll(".note-btn").forEach((btn) => {
          const active = btn.dataset.measure === String(measureNo) &&
            btn.dataset.event === String(eventNo) &&
            btn.dataset.note === String(selectedNote ? selectedNote.note_index : "");
          btn.setAttribute("aria-pressed", active ? "true" : "false");
        });
      }

      function updateDetails() {
        const { measure, event, note } = currentNote();
        const measureNo = state.measure + 1;
        const indexes = visibleIndexes();
        const first = indexes[0] + 1;
        const last = indexes[indexes.length - 1] + 1;
        $("prevMeasure").disabled = state.measure === 0;
        $("nextMeasure").disabled = state.measure === DATA.measures.length - 1;
        $("prevBlock").disabled = state.windowStart === 0;
        $("nextBlock").disabled = state.windowStart + visibleCount() >= DATA.measures.length;
        $("rangeInfo").textContent = "Maten " + first + " - " + last +
          " van " + DATA.measures.length;
        $("measureTitle").textContent = "Geselecteerd: maat " + measureNo +
          " van " + DATA.measures.length;
        $("measureSummary").textContent = measure.events.length + " events · " +
          measure.events.reduce((sum, e) => sum + e.notes.length, 0) + " noten";

        if (!event || !note) {
          $("pitchBig").textContent = "—";
          $("factString").textContent = "—";
          $("factFret").textContent = "—";
          $("factPosition").textContent = "Maat " + measureNo;
          $("timeNote").textContent = "Geen noten in deze maat.";
          ["techString", "techFret", "techMidi", "techVelocity", "techConfidence"]
            .forEach((id) => { $(id).textContent = "—"; });
          return;
        }
        const openName = DATA.tuning_high_to_low[note.string];
        const stringFact = $("factString");
        stringFact.replaceChildren(
          document.createTextNode(openName + "-snaar"),
          el("small", null, "snaar " + (note.string + 1) + " van " +
            DATA.n_strings + " (hoog → laag)")
        );
        $("pitchBig").textContent = note.pitch_name;
        $("factFret").textContent = "fret " + note.fret;
        $("factPosition").textContent = "Maat " + measureNo +
          " · event " + event.event_index +
          " · noot " + note.note_index;
        $("timeNote").textContent =
          "Op de maatliniaal bij " + fmt(event.onset) +
          " kwartnoten vanaf de maatstart; opgeslagen duur " + fmt(event.duration) +
          " kwartnoten. Schematisch, geen audio-tijd.";
        $("techString").textContent = note.string + " (0 = hoogste snaar)";
        $("techFret").textContent = note.fret;
        $("techMidi").textContent = note.midi;
        $("techVelocity").textContent = fmt(note.velocity);
        $("techConfidence").textContent = fmt(note.confidence);
      }

      initStatic();
      clampWindow(true);
      renderStack();
      updateSelection();
      updateDetails();
      window.addEventListener("resize", () => renderStack());
    })();
  </script>
</body>
</html>"""
    return template.replace("__FILE__", file_name).replace("__DATA__", data_json)


def _is_local_host(host_header: str | None, server_port: int) -> bool:
    if not host_header:
        return False
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return False
        name = host[1:end]
        remainder = host[end + 1 :]
        return name == "::1" and remainder == f":{server_port}"
    if ":" not in host:
        return False
    name, port = host.rsplit(":", 1)
    return name in {"127.0.0.1", "localhost"} and port == str(server_port)


class _ScorePreviewHandler(BaseHTTPRequestHandler):
    server_version = "AuritabScorePreview/1.0"
    sys_version = ""

    def _send_bytes(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _reject(self, status: HTTPStatus, message: str) -> None:
        body = (message + "\n").encode("utf-8")
        self._send_bytes(status, body, "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        self._handle_readonly()

    def do_HEAD(self) -> None:
        self._handle_readonly()

    def _handle_readonly(self) -> None:
        server = self.server
        assert isinstance(server, _ScorePreviewServer)
        if not _is_local_host(self.headers.get("Host"), server.server_port):
            self._reject(HTTPStatus.FORBIDDEN, "Ongeldige Host-header.")
            return
        # Alleen exacte paden zonder query/fragment; geen bestands- of padparameters.
        if self.path == "/":
            self._send_bytes(HTTPStatus.OK, server.page_bytes, "text/html; charset=utf-8")
            return
        if self.path == "/api/score":
            self._send_bytes(HTTPStatus.OK, server.payload_bytes, "application/json; charset=utf-8")
            return
        if self.path == "/favicon.ico":
            # Geen extern bestand en geen 404-ruis in de browserconsole.
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        self._reject(HTTPStatus.NOT_FOUND, "Niet gevonden.")

    def do_POST(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_PUT(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_PATCH(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_DELETE(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_OPTIONS(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def log_message(self, format: str, *args: Any) -> None:
        return


class _ScorePreviewServer(ThreadingHTTPServer):
    def __init__(self, payload: dict[str, Any]):
        super().__init__(("127.0.0.1", 0), _ScorePreviewHandler)
        self.payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.page_bytes = _render_score_preview_html(payload).encode("utf-8")


def _cmd_score_preview(args: argparse.Namespace) -> int:
    path = Path(args.score)
    score = Score.load(path)
    validate_score(score)
    payload = _preview_payload(score, path)
    server = _ScorePreviewServer(payload)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Score preview: {url}", flush=True)
    print(f"Bestand: {path}", flush=True)
    print("Alleen-lezen preview op 127.0.0.1 (geen bestandsuploads, geen bewerkingen).", flush=True)
    print("Druk op Ctrl+C om te stoppen.", flush=True)
    if not args.no_open:
        threading.Timer(0.1, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPreview gestopt.")
    finally:
        # serve_forever() is teruggekeerd; server_close() volstaat (shutdown() blokkeert
        # als de serveerloop niet actief is).
        server.server_close()
    return 0


def _cmd_doctor(_args: argparse.Namespace) -> int:
    ok, checks = run_doctor()
    for check in checks:
        status = "OK  " if check.ok else ("FAIL" if check.critical else "WARN")
        print(f"[{status}] {check.name:<16} {check.detail}")
    print("Omgeving in orde." if ok else "Omgeving NIET in orde - zie FAIL-regels.")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auritab",
        description="Auritab - AI-gestuurde gitaartranscriptie: audio in, bewerkbaar tab eruit.",
    )
    parser.add_argument("--version", action="version", version=f"auritab {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    t = sub.add_parser("transcribe", help="Audio transcriberen naar tab (JSON/MusicXML/MIDI).")
    t.add_argument("input", help="Audiobestand (wav, mp3, flac, m4a, ogg, mp4, ...)")
    t.add_argument("--out-dir", help="Map voor uitvoerbestanden (standaard: map van de invoer)")
    t.add_argument(
        "--format",
        default="json,musicxml,midi",
        help="Kommagescheiden exportformaten: json, musicxml, midi (standaard: alle drie)",
    )
    t.add_argument("--tuning", default="eadgbe", help="Stemming: preset of 'E2,A2,D3,G3,B3,E4'")
    t.add_argument("--capo", type=int, default=0, help="Capo-fret (0 = geen capo)")
    t.add_argument("--bpm", default="auto", help="Tempo in BPM of 'auto' (standaard)")
    t.add_argument("--time", default="4/4", help="Maatsoort, bijv. 4/4 of 3/4")
    t.add_argument("--title", default=None, help="Titel voor de score")
    t.add_argument("--name", default=None, help="Bestandsnaam zonder extensie (standaard: invoernaam)")
    t.add_argument(
        "--separate",
        action="store_true",
        help="Gitaar uit mix isoleren (fase M2; nog niet beschikbaar)",
    )
    t.add_argument(
        "--profile",
        choices=["default", "gypsy_jazz"],
        default="default",
        help=(
            "Transcription profile. gypsy_jazz lowers minimum duration, keeps interval harmonics "
            "as annotations, and reduces event clustering for fast subdivisions."
        ),
    )
    t.add_argument("--min-amplitude", type=float, default=0.10, help="Minimale modelamplitude (0-1)")
    t.add_argument("--min-duration-s", type=float, default=0.04, help="Minimale eventduur in seconden")
    t.add_argument(
        "--harmonic-filter-mode", choices=["legacy", "annotate_only", "disabled"], default="legacy"
    )
    t.add_argument(
        "--lead-selection",
        choices=[
            "none",
            "upper_cluster",
            "strong_upper",
            "context_lead",
            "collapse_cluster",
        ],
        default="none",
        help=(
            "Diagnostic lead selector. Every mode is a heuristic: upper_cluster keeps the highest "
            "pitch per onset cluster; stronger/context variants prefer upper-register or "
            "pitch-continuous candidates; collapse_cluster keeps one melody-priority candidate "
            "(strongest upper-register note, otherwise strongest bass note) per short onset cluster."
        ),
    )
    t.add_argument("--lead-window-s", type=float, default=0.035, help="Venster voor --lead-selection")
    t.add_argument(
        "--onset-assist",
        action="store_true",
        help="Herstel korte/zwakke noten uit sterke onset-pieken die de standaarddecoder mist.",
    )
    t.add_argument(
        "--onset-assist-threshold",
        type=float,
        default=0.55,
        help="Minimale onset-activatie voor --onset-assist (0-1)",
    )
    t.add_argument(
        "--onset-assist-selection",
        choices=["highest_note_activation", "highest_onset"],
        default="highest_note_activation",
        help="Kieswijze wanneer meerdere pitches in dezelfde onset-cluster vallen.",
    )
    t.add_argument("--dedupe-tolerance-s", type=float, default=0.03)
    t.add_argument("--chord-tolerance-s", type=float, default=0.04)
    t.add_argument("--diagnostics", action="store_true", help="Bewaar per-stage diagnostics")
    t.add_argument(
        "--save-model-output", action="store_true", help="Bewaar modelactivaties als gecomprimeerde NPZ"
    )
    t.add_argument(
        "--model-output-cache", default=None, help="Herdecodeer activaties uit eerder geverifieerde NPZ"
    )
    t.add_argument("--save-config", default=None, help="Sla effectieve experimentconfiguratie op als JSON")
    t.add_argument("--max-fret", type=int, default=22, help="Hoogste fret op de hals")
    t.add_argument("--max-span", type=int, default=4, help="Maximale fretspanne per greep")
    t.add_argument("--onset-threshold", type=float, default=0.5, help="Basic Pitch onset-drempel")
    t.add_argument("--frame-threshold", type=float, default=0.3, help="Basic Pitch frame-drempel")
    t.add_argument(
        "--min-note-ms",
        "--minimum-note-length-ms",
        dest="min_note_ms",
        type=float,
        default=127.7,
        help="Minimale nootlengte in ms",
    )
    t.add_argument("--progress", choices=["ndjson"], default=None, help="Machineleesbare voortgang op stdout")
    t.add_argument("--workdir", default=None, help="Werkmap voor tussenbestanden (blijft bewaard)")
    t.set_defaults(func=_cmd_transcribe)

    e = sub.add_parser("export", help="Bestaande score-JSON omzetten naar MusicXML of MIDI.")
    e.add_argument("score", help="Pad naar een .atab.json-bestand")
    e.add_argument("--format", required=True, choices=["musicxml", "midi"], help="Uitvoerformaat")
    e.add_argument("--out", required=True, help="Pad van het uitvoerbestand")
    e.set_defaults(func=_cmd_export)

    e = sub.add_parser("eval", help="Evalueer voorspellingen tegen referentie of benchmarkmanifest.")
    e.add_argument("--mode", choices=["timing", "sequence"], default="timing")
    e.add_argument(
        "--reference",
        help="Referentie-CSV met onset_s, offset_s, midi_pitch (timing) of reference JSON (sequence)",
    )
    e.add_argument(
        "--predicted",
        help="Voorspellingen in CSV/JSON (sequence accepteert akkoorden zonder timing)",
    )
    e.add_argument("--benchmark-manifest", help="JSON-manifest voor meerdere clips")
    e.add_argument("--part", default="lead", help="Reference part-id of role voor sequence mode")
    e.add_argument("--compare-fingering", action="store_true")
    e.add_argument("--weighted-alignment", action="store_true", help="Optionele muziekgewogen diagnostiek")
    e.add_argument("--ensemble", action="store_true", help="Prediction bevat volledige ensemblepartijen")
    e.add_argument(
        "--sequence-stage",
        choices=["raw_candidate", "cleaned_candidate", "selected_lead", "assigned_score"],
        default=None,
        help="Label van de geëvalueerde sequence in --mode sequence",
    )
    e.add_argument("--onset-tolerance-ms", type=float, nargs="+", default=[10.0, 25.0, 50.0])
    e.add_argument("--audio-duration-s", type=float, default=None)
    e.add_argument(
        "--stage",
        choices=["raw_notes", "cleaned_notes", "quantized_notes", "assigned_notes"],
        default="raw_notes",
    )
    e.add_argument("--output", default="evaluation.json")
    e.set_defaults(func=lambda args: _cmd_eval_sequence(args) if args.mode == "sequence" else _cmd_eval(args))

    r = sub.add_parser("reference", help="Importeer en inspecteer referentiedata.")
    rs = r.add_subparsers(dest="reference_command", required=True)
    ri = rs.add_parser("inspect-pdf", help="Inspecteer PDF-geometrie en tekst zonder universele OMR-claims.")
    ri.add_argument("pdf")
    ri.add_argument("--page", type=int, help="Inspecteer één pagina (1-based)")
    ri.add_argument("--out-dir", default="pdf_inspection")
    ri.add_argument("--extract-tab", action="store_true", help="Experimentele zeslijnige TAB-draft-extractie")
    ri.add_argument("--tuning", default="eadgbe")
    ri.add_argument("--capo", type=int, default=0)
    ri.add_argument("--max-fret", type=int, default=22)
    ri.set_defaults(func=_cmd_reference_inspect_pdf)
    rc = rs.add_parser("import-csv", help="Importeer string/fret-annotaties als versioned reference JSON.")
    rc.add_argument("csv")
    rc.add_argument("--output", required=True)
    rc.add_argument("--title", default="Untitled reference")
    rc.add_argument("--source-audio")
    rc.add_argument("--source-pdf")
    rc.add_argument("--tuning", default="eadgbe")
    rc.add_argument("--capo", type=int, default=0)
    rc.add_argument("--fingering-type", default="unknown")
    rc.add_argument("--mark-verified", action="store_true")
    rc.set_defaults(func=_cmd_reference_import_csv)
    rp = rs.add_parser("preview", help="Leesbare ASCII-tab op eventvolgorde (geen ritme).")
    rp.add_argument("--reference", required=True, help="Reference JSON (auritab.reference/1)")
    rp.add_argument("--part", help="Part-id of rol; standaard alle partijen")
    rp.add_argument("--format", choices=["ascii"], default="ascii")
    rp.add_argument("--output", help="Schrijf de preview naar dit bestand in plaats van stdout")
    rp.add_argument("--events-per-line", type=int, default=8)
    rp.set_defaults(func=_cmd_reference_preview)
    rm = rs.add_parser("validate-manifest", help="Controleer manifestvelden, splits en audio hashes.")
    rm.add_argument("manifest")
    rm.set_defaults(func=_cmd_reference_validate_manifest)

    s = sub.add_parser("sweep", help="Draai reproduceerbare parameterablations.")
    s.add_argument("--audio", required=True)
    s.add_argument("--reference", required=True)
    s.add_argument("--config", help="JSON-baselineconfiguratie")
    s.add_argument("--output", default="sweep.json")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--no-interactions", action="store_true")
    s.set_defaults(func=_cmd_sweep)

    ab = sub.add_parser("ablate", help="Draai de profiel/onset-assist/lead-selectie-ablatematrix.")
    ab.add_argument("--audio", required=True)
    ab.add_argument("--reference", required=True, help="Reference JSON")
    ab.add_argument("--output-dir", required=True)
    ab.add_argument("--bpm", type=float, default=180.0)
    ab.add_argument("--model-output-cache", help="NPZ met gecachte modelactivaties")
    ab.add_argument("--passage-start-s", type=float, default=0.0)
    ab.add_argument("--passage-end-s", type=float, default=4.2)
    ab.set_defaults(func=_cmd_ablate)

    sc = sub.add_parser("score", help="Bekijk of bewerk een bestaande .atab.json-score.")
    sc_sub = sc.add_subparsers(dest="score_command", required=True)
    sv = sc_sub.add_parser(
        "view",
        help="Toon een leesbaar score-overzicht per maat (1-based maat/event/noot-indexen).",
    )
    sv.add_argument("score", help="Pad naar een .atab.json-bestand")
    sv.set_defaults(func=_cmd_score_view)
    sp = sc_sub.add_parser(
        "preview",
        help="Open een lokale alleen-lezen browserpreview voor een bestaande .atab.json-score.",
    )
    sp.add_argument("score", help="Pad naar een .atab.json-bestand")
    sp.add_argument(
        "--no-open",
        action="store_true",
        help="Start alleen de lokale server en open geen browser",
    )
    sp.set_defaults(func=_cmd_score_preview)
    se = sc_sub.add_parser(
        "edit",
        help="Pas een bestaande event/noot aan en schrijf naar een nieuw bestand (origineel blijft intact).",
    )
    se.add_argument("score", help="Pad naar een bestaand .atab.json-bestand")
    se.add_argument(
        "--out",
        required=True,
        help="Nieuw uitvoerbestand (.atab.json); mag niet gelijk zijn aan invoer",
    )
    se.add_argument("--measure", type=int, required=True, help="Maatnummer (1-based, zoals in 'score view')")
    se.add_argument("--event", type=int, required=True, help="Event-index binnen de maat (1-based)")
    se.add_argument(
        "--note",
        type=int,
        default=None,
        help="Noot-index binnen het event (1-based). Laat weg om eventvelden te wijzigen.",
    )
    se.add_argument(
        "--set",
        dest="set_values",
        action="append",
        default=[],
        metavar="VELD=WAARDE",
        help=(
            "Veldwijziging. Nootvelden: string,fret,midi,velocity,confidence. "
            "Eventvelden (zonder --note): onset,duration,tie_start,tie_stop. "
            "Regel: bij gewijzigde string/fret wordt MIDI automatisch afgeleid uit stemming+capo; "
            "als midi wordt meegegeven moet die consistent zijn."
        ),
    )
    se.set_defaults(func=_cmd_score_edit)

    d = sub.add_parser("doctor", help="Controleer de omgeving (Python, ffmpeg, modellen).")
    d.set_defaults(func=_cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except AuritabError as error:
        print(f"error[{error.code}]: {error.message}", file=sys.stderr)
        return _exit_code(error)
    except KeyboardInterrupt:  # pragma: no cover
        print("Afgebroken.", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
