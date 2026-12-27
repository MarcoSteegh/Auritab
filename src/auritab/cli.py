"""Commandoregelinterface van Auritab."""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import shutil
import sys
import threading
import webbrowser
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
from auritab.stages.clean import LEAD_SELECTION_MODES, LEAD_SELECTION_MODES_TEXT
from auritab.stages.transcribe import ONSET_ASSIST_SELECTIONS
from auritab.ui.preview import ScorePreviewServer as _ScorePreviewServer
from auritab.ui.preview import preview_payload as _preview_payload
from auritab.ui.preview import render_score_preview_html
from auritab.util.tuning import parse_tuning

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
    if options.lead_selection not in LEAD_SELECTION_MODES:
        raise AuritabError(
            "E_ARG",
            f"Leadselection moet {LEAD_SELECTION_MODES_TEXT} zijn.",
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
        "warning_messages": [str(warning.get("message", warning)) for warning in result.warnings[:20]],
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


def _render_score_preview_html(payload: dict[str, Any]) -> str:
    # Backwards-compatible wrapper for existing callers/tests.
    return render_score_preview_html(payload)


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


def _cmd_ui(args: argparse.Namespace) -> int:
    from auritab.ui.server import DEFAULT_MAX_UPLOAD_BYTES, UiServer

    if not 0 <= args.port <= 65535:
        raise AuritabError("E_ARG", "Poort moet tussen 0 en 65535 liggen.")
    runs_dir = Path(args.runs_dir) if args.runs_dir else Path.home() / ".auritab" / "ui-runs"
    try:
        server = UiServer(
            runs_dir,
            port=args.port,
            max_upload_bytes=DEFAULT_MAX_UPLOAD_BYTES,
        )
    except OSError as exc:
        raise AuritabError("E_UI", f"Kon de UI-server niet starten op poort {args.port}: {exc}") from exc
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Auritab UI: {url}", flush=True)
    print(f"Uitvoermap: {runs_dir}", flush=True)
    print(
        "Lokale werkbank op 127.0.0.1 (transcriptie, preview en diagnose; geen editor).",
        flush=True,
    )
    print("Druk op Ctrl+C om te stoppen.", flush=True)
    if not args.no_open:
        threading.Timer(0.1, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nUI gestopt.")
    finally:
        server.shutdown_jobs()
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
        help=(
            "Isoleer eerst de gitaarstem met Demucs htdemucs_6s "
            "(optionele extra 'separation'; modelgewichten niet meegeleverd)"
        ),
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
        choices=sorted(LEAD_SELECTION_MODES),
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
        choices=sorted(ONSET_ASSIST_SELECTIONS),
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

    u = sub.add_parser(
        "ui",
        help="Start de lokale webwerkbank (transcriptie, preview en diagnose; geen editor).",
    )
    u.add_argument("--port", type=int, default=0, help="Poort op 127.0.0.1 (0 = vrije poort)")
    u.add_argument("--no-open", action="store_true", help="Open geen browser")
    u.add_argument(
        "--runs-dir",
        default=None,
        help="Map voor uploads en resultaten (standaard: ~/.auritab/ui-runs)",
    )
    u.set_defaults(func=_cmd_ui)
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
