"""Orkestratie van de transcriptiepijplijn."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from auritab.diagnostics import HistoryEntry, note_values, write_diagnostics, write_json
from auritab.errors import AuritabError
from auritab.model.score import Score, validate_score
from auritab.stages.clean import (
    LEAD_SELECTION_MODES,
    LEAD_SELECTION_MODES_TEXT,
    clean_notes,
)
from auritab.stages.fret import FretOptions, assign_frets
from auritab.stages.ingest import ingest
from auritab.stages.rhythm import (
    build_measures,
    estimate_tempo,
    group_and_quantize,
    ticks_per_measure,
)
from auritab.stages.separate import separate_guitar_stem
from auritab.stages.transcribe import (
    ONSET_ASSIST_SELECTIONS,
    ONSET_ASSIST_SELECTIONS_TEXT,
    transcribe_notes,
)
from auritab.util.tuning import Tuning

ProgressCallback = Callable[[str, float, str], None]


def _write_empty_diagnostics(
    workdir: Path,
    source: Path,
    audio_metadata: dict[str, Any],
    options: TranscribeOptions,
    history: list[HistoryEntry],
    input_path: Path | None = None,
    *,
    raw_notes: list[Any] | None = None,
    cleaned_notes: list[Any] | None = None,
    separation: dict[str, Any] | None = None,
) -> Path:
    empty_parameters = {
        "separate": options.separate,
        "minimum_note_length_ms": options.minimum_note_length_ms,
        "onset_threshold": options.onset_threshold,
        "frame_threshold": options.frame_threshold,
        "min_duration_s": options.min_duration_s,
        "min_amplitude": options.min_amplitude,
        "harmonic_filter_mode": options.harmonic_filter_mode,
        "lead_selection": options.lead_selection,
        "lead_window_s": options.lead_window_s,
        "onset_assist": options.onset_assist,
        "onset_assist_threshold": options.onset_assist_threshold,
        "onset_assist_selection": options.onset_assist_selection,
        "dedupe_tolerance_s": options.dedupe_tolerance_s,
        "chord_tolerance_s": options.chord_tolerance_s,
    }
    if options.config_path is not None:
        empty_parameters["tuning"] = ",".join(options.tuning.note_names())
        empty_parameters["capo"] = options.capo
        empty_parameters["bpm"] = options.bpm
        empty_parameters["time_signature"] = list(options.time_signature)
        empty_parameters["sample_rate_hz"] = options.sample_rate
        write_json(Path(options.config_path), empty_parameters)
    return write_diagnostics(
        workdir,
        run_metadata={
            "schema": "auritab.diagnostics/1",
            "audio_path": str(source.resolve()),
            "audio_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest() if input_path else None,
            "parameters": {**empty_parameters, "profile": options.profile},
            "separation": separation,
            "status": "no_events",
        },
        audio_metadata=audio_metadata,
        raw_notes=raw_notes or [],
        cleaned_notes=cleaned_notes or [],
        clustered_notes=[],
        quantized_notes=[],
        assigned_notes=[],
        history=history,
        stage_summary={
            "candidate_counts": {"raw": len(raw_notes or []), "cleaned": len(cleaned_notes or [])},
            "rejection_counts": {},
        },
    )


@dataclass(slots=True)
class TranscribeOptions:
    tuning: Tuning
    capo: int = 0
    bpm: float | None = None
    time_signature: tuple[int, int] = (4, 4)
    separate: bool = False
    min_amplitude: float = 0.10
    min_duration_s: float = 0.04
    max_fret: int = 22
    max_span: int = 4
    title: str | None = None
    max_duration_s: float = 600.0
    sample_rate: int = 22050
    onset_threshold: float = 0.5
    frame_threshold: float = 0.3
    profile: str = "default"
    lead_selection: str = "none"
    lead_window_s: float = 0.035
    onset_assist: bool = False
    onset_assist_threshold: float = 0.55
    onset_assist_selection: str = "highest_note_activation"
    # Existing defaults are intentionally preserved for compatibility.
    minimum_note_length_ms: float = 127.7
    harmonic_filter_mode: str = "legacy"
    dedupe_tolerance_s: float = 0.03
    chord_tolerance_s: float = 0.04
    diagnostics: bool = False
    save_model_output: bool = False
    model_output_cache_path: Path | None = None
    config_path: Path | None = None
    processing_stage: str = "full"
    workdir: Path | None = None


@dataclass(slots=True)
class TranscribeResult:
    score: Score
    workdir: Path
    tempo: float
    tempo_estimated: bool
    events: int
    timings_s: dict[str, float] = field(default_factory=dict)
    warnings: list[dict] = field(default_factory=list)
    diagnostics_dir: Path | None = None


def validate_options(options: TranscribeOptions) -> None:
    for name, value in (
        ("min_amplitude", options.min_amplitude),
        ("onset_threshold", options.onset_threshold),
        ("frame_threshold", options.frame_threshold),
    ):
        if not 0.0 <= value <= 1.0:
            raise AuritabError("E_ARG", f"{name} moet tussen 0 en 1 liggen.")
    for name, value in (
        ("minimum_note_length_ms", options.minimum_note_length_ms),
        ("min_duration_s", options.min_duration_s),
        ("dedupe_tolerance_s", options.dedupe_tolerance_s),
        ("chord_tolerance_s", options.chord_tolerance_s),
    ):
        if value < 0:
            raise AuritabError("E_ARG", f"{name} mag niet negatief zijn.")
    if options.profile not in {"default", "gypsy_jazz"}:
        raise AuritabError("E_ARG", "profile moet default of gypsy_jazz zijn.")
    lead_selections = LEAD_SELECTION_MODES
    if options.lead_selection not in lead_selections:
        raise AuritabError(
            "E_ARG",
            f"lead_selection moet {LEAD_SELECTION_MODES_TEXT} zijn.",
        )
    if options.lead_window_s < 0:
        raise AuritabError("E_ARG", "lead_window_s mag niet negatief zijn.")
    if not 0.0 <= options.onset_assist_threshold <= 1.0:
        raise AuritabError("E_ARG", "onset_assist_threshold moet tussen 0 en 1 liggen.")
    if options.onset_assist_selection not in ONSET_ASSIST_SELECTIONS:
        raise AuritabError(
            "E_ARG",
            f"onset_assist_selection moet {ONSET_ASSIST_SELECTIONS_TEXT} zijn.",
        )
    if options.harmonic_filter_mode not in {"legacy", "annotate_only", "disabled"}:
        raise AuritabError("E_ARG", "harmonic_filter_mode moet legacy, annotate_only of disabled zijn.")


def _noop(_stage: str, _pct: float, _message: str) -> None:
    pass


def transcribe(
    audio_path: Path,
    options: TranscribeOptions,
    progress: ProgressCallback | None = None,
) -> TranscribeResult:
    """Audio -> Score. Gooit AuritabError met een stabiele code bij fouten."""
    emit = progress or _noop
    validate_options(options)
    if options.profile == "gypsy_jazz":
        # Gypsy-jazz solo's contain fast subdivisions and a melody above a
        # lively comping bass. Preserve short candidates and avoid the
        # interval-only harmonic rule that removes genuine upper octaves.
        options = replace(
            options,
            minimum_note_length_ms=min(options.minimum_note_length_ms, 40.0),
            min_duration_s=min(options.min_duration_s, 0.02),
            harmonic_filter_mode="annotate_only",
            dedupe_tolerance_s=min(options.dedupe_tolerance_s, 0.015),
            chord_tolerance_s=min(options.chord_tolerance_s, 0.015),
        )
    source = Path(audio_path)
    if not source.exists():
        raise AuritabError("E_INPUT", f"Bestand bestaat niet: {source}")

    owns_workdir = options.workdir is None
    workdir = Path(tempfile.mkdtemp(prefix="auritab-")) if options.workdir is None else Path(options.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    started = time.perf_counter()

    def mark(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round(now - since, 3)
        return now

    separation_metadata: dict[str, Any] | None = None
    separation_warnings: list[dict] = []
    ingest_source = source
    try:
        if options.separate:
            emit("separate", 0.01, "Gitaarstem isoleren...")
            t = time.perf_counter()
            separation = separate_guitar_stem(source, workdir)
            ingest_source = separation.stem_path
            separation_metadata = separation.metadata
            t = mark("separate", t)
            if float(separation_metadata.get("stem_peak_amplitude", 1.0)) < 1e-4:
                separation_warnings.append(
                    {
                        "kind": "separation_silent",
                        "message": (
                            "De geisoleerde gitaarstem is vrijwel stil; de mix bevat mogelijk geen "
                            "gitaar of Demucs kon de stem niet isoleren."
                        ),
                    }
                )

        # 0. Ingest
        emit("ingest", 0.02, "Audio inladen...")
        t = time.perf_counter()
        ingested = ingest(
            ingest_source,
            workdir,
            sample_rate=options.sample_rate,
            max_duration_s=options.max_duration_s,
        )
        warnings: list[dict] = list(ingested.warnings) + separation_warnings
        t = mark("ingest", t)

        # 1. Notendetectie. Basic Pitch times are relative to padded model audio.
        emit("transcribe", 0.10, "Noten herkennen...")
        history: list[HistoryEntry] = []
        model_output_path = (
            workdir / "diagnostics" / "model_activations.npz" if options.save_model_output else None
        )
        source_time_offset_s = ingested.trimmed_start_s - ingested.edge_padding_s
        raw_notes = transcribe_notes(
            ingested.wav_path,
            onset_threshold=options.onset_threshold,
            frame_threshold=options.frame_threshold,
            minimum_note_length_ms=options.minimum_note_length_ms,
            source_time_offset_s=source_time_offset_s,
            model_output_path=model_output_path,
            model_output_cache_path=options.model_output_cache_path,
            cache_allowed=options.model_output_cache_path is not None,
            onset_assist=options.onset_assist,
            onset_assist_threshold=options.onset_assist_threshold,
            onset_assist_selection=options.onset_assist_selection,
        )
        for note in raw_notes:
            history.append(
                HistoryEntry(
                    stage_name="detector",
                    input_candidate_ids=[],
                    output_candidate_ids=[note.candidate_id],
                    action="KEEP",
                    reason=None,
                    parameters={"detection_source": note.detection_source},
                    original_event_values=None,
                    resulting_event_values=note_values(note),
                )
            )
        t = mark("transcribe", t)
        if not raw_notes:
            if options.diagnostics:
                _write_empty_diagnostics(
                    workdir,
                    source,
                    ingested.audio_metadata,
                    options,
                    history,
                    input_path=source,
                    separation=separation_metadata,
                )
            raise AuritabError("E_NO_NOTES", "Geen noten gevonden in de opname.")

        # 2. Opschonen
        emit("clean", 0.62, "Noten opschonen...")
        notes, clean_warnings = clean_notes(
            raw_notes,
            min_amplitude=options.min_amplitude,
            min_duration_s=options.min_duration_s,
            onset_merge_s=options.dedupe_tolerance_s,
            harmonic_filter_mode=options.harmonic_filter_mode,
            lead_selection=options.lead_selection,
            lead_window_s=options.lead_window_s,
            history=history,
        )
        warnings.extend(clean_warnings)
        t = mark("clean", t)
        if not notes:
            if options.diagnostics:
                _write_empty_diagnostics(
                    workdir,
                    source,
                    ingested.audio_metadata,
                    options,
                    history,
                    input_path=source,
                    raw_notes=raw_notes,
                    cleaned_notes=notes,
                    separation=separation_metadata,
                )
            raise AuritabError("E_NO_NOTES", "Geen bruikbare noten over na opschonen.")

        # 3. Tempo en kwantisatie
        emit("rhythm", 0.68, "Tempo en ritme bepalen...")
        if options.bpm is not None:
            tempo = float(options.bpm)
            tempo_estimated = False
        else:
            tempo = estimate_tempo(ingested.wav_path, notes)
            tempo_estimated = True
        groups = group_and_quantize(
            notes, tempo, chord_tolerance_s=options.chord_tolerance_s, history=history
        )
        t = mark("rhythm", t)

        # 4. Snaar/fret-toewijzing
        emit("fret", 0.78, "Snaren en fretten kiezen...")
        fretted, fret_warnings = assign_frets(
            groups,
            FretOptions(
                tuning=options.tuning,
                capo=options.capo,
                max_fret=options.max_fret,
                max_span=options.max_span,
            ),
            history=history,
        )
        t = mark("fret", t)
        if not fretted:
            raise AuritabError(
                "E_NO_NOTES",
                "Geen noten binnen het bereik van de gekozen stemming en het fretbereik.",
            )

        # 5. Maten en score
        emit("assemble", 0.9, "Score opbouwen...")
        tpm = ticks_per_measure(options.time_signature)
        for warning in fret_warnings:
            onset_ticks = warning.pop("onset_ticks", None)
            if onset_ticks is not None:
                warning["measure"] = onset_ticks // tpm + 1
            warnings.append(warning)

        measures = build_measures(fretted, tempo, options.time_signature)
        score = Score(
            tuning=options.tuning,
            capo=options.capo,
            tempo=tempo,
            time_signature=options.time_signature,
            title=options.title or source.stem,
            source=source.name,
            measures=measures,
            warnings=warnings,
        )
        validate_score(score)
        diagnostics_dir: Path | None = None
        if options.diagnostics or options.save_model_output or options.config_path:
            audio_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            config = {
                "separate": options.separate,
                "tuning": ",".join(options.tuning.note_names()),
                "capo": options.capo,
                "minimum_note_length_ms": options.minimum_note_length_ms,
                "onset_threshold": options.onset_threshold,
                "frame_threshold": options.frame_threshold,
                "min_duration_s": options.min_duration_s,
                "min_amplitude": options.min_amplitude,
                "harmonic_filter_mode": options.harmonic_filter_mode,
                "lead_selection": options.lead_selection,
                "lead_window_s": options.lead_window_s,
                "onset_assist": options.onset_assist,
                "onset_assist_threshold": options.onset_assist_threshold,
                "onset_assist_selection": options.onset_assist_selection,
                "dedupe_tolerance_s": options.dedupe_tolerance_s,
                "chord_tolerance_s": options.chord_tolerance_s,
                "bpm": options.bpm,
                "time_signature": list(options.time_signature),
                "sample_rate_hz": options.sample_rate,
                "profile": options.profile,
            }
            by_id = {note.candidate_id: note for note in notes}
            clustered = [
                [
                    by_id[candidate_id]
                    for candidate_id in (group.source_candidate_ids or [])
                    if candidate_id in by_id
                ]
                for group in groups
            ]
            quantized_records = [
                {
                    "onset_ticks": group.onset_ticks,
                    "duration_ticks": group.dur_ticks,
                    "onset_s": group.onset_s,
                    "candidate_ids": group.source_candidate_ids or [],
                    "events": [note_values(note) for note in group.notes],
                }
                for group in groups
            ]
            assigned_records: list[dict] = []
            source_groups = {group.onset_ticks: list(group.notes) for group in groups}
            assigned_candidate_ids: set[str] = set()
            for fretted_group in fretted:
                source_notes = source_groups.get(fretted_group.onset_ticks, [])
                for assigned_note in fretted_group.notes:
                    source_note = next((n for n in source_notes if n.midi == assigned_note.midi), None)
                    record = {
                        "onset_ticks": fretted_group.onset_ticks,
                        "duration_ticks": fretted_group.dur_ticks,
                        "midi_pitch": assigned_note.midi,
                        "string": assigned_note.string,
                        "fret": assigned_note.fret,
                        "candidate_id": source_note.candidate_id if source_note else None,
                        "source_onset_s": source_note.source_onset_s if source_note else None,
                        "source_offset_s": source_note.source_offset_s if source_note else None,
                    }
                    assigned_records.append(record)
                    if source_note is not None:
                        source_notes.remove(source_note)
                        assigned_candidate_ids.add(source_note.candidate_id)
                        history.append(
                            HistoryEntry(
                                stage_name="fret",
                                input_candidate_ids=[source_note.candidate_id],
                                output_candidate_ids=[source_note.candidate_id],
                                action="KEEP",
                                reason=None,
                                parameters={"max_fret": options.max_fret, "max_span": options.max_span},
                                original_event_values=note_values(source_note),
                                resulting_event_values=record,
                            )
                        )
            for warning in fret_warnings:
                if warning.get("kind") == "note-out-of-range":
                    for group in groups:
                        if group.onset_ticks == warning.get("onset_ticks"):
                            for note in group.notes:
                                if not any(
                                    entry.reason == "outside_fretboard"
                                    and note.candidate_id in entry.input_candidate_ids
                                    for entry in history
                                ):
                                    history.append(
                                        HistoryEntry(
                                            stage_name="fret",
                                            input_candidate_ids=[note.candidate_id],
                                            output_candidate_ids=[],
                                            action="UNPLAYABLE",
                                            reason="outside_fretboard",
                                            parameters={"max_fret": options.max_fret, "capo": options.capo},
                                            original_event_values=note_values(note),
                                            resulting_event_values=None,
                                        )
                                    )
            for group in groups:
                for note in group.notes:
                    if note.candidate_id not in assigned_candidate_ids and not any(
                        entry.action == "UNPLAYABLE" and note.candidate_id in entry.input_candidate_ids
                        for entry in history
                    ):
                        history.append(
                            HistoryEntry(
                                stage_name="fret",
                                input_candidate_ids=[note.candidate_id],
                                output_candidate_ids=[],
                                action="UNPLAYABLE",
                                reason="unplayable_chord",
                                parameters={"max_fret": options.max_fret, "max_span": options.max_span},
                                original_event_values=note_values(note),
                                resulting_event_values=None,
                            )
                        )
            stage_summary: dict[str, Any] = {
                "candidate_counts": {
                    "raw": len(raw_notes),
                    "cleaned": len(notes),
                    "clustered": sum(len(c) for c in clustered),
                    "quantized_groups": len(groups),
                    "assigned_notes": len(assigned_records),
                },
                "rejection_counts": {},
            }
            for entry in history:
                if entry.action in {"REJECT", "UNPLAYABLE"}:
                    key = entry.reason or "unknown"
                    stage_summary["rejection_counts"][key] = stage_summary["rejection_counts"].get(
                        key, 0
                    ) + len(entry.input_candidate_ids)
            if options.config_path is not None:
                write_json(Path(options.config_path), config)
            diagnostics_dir = write_diagnostics(
                workdir,
                run_metadata={
                    "schema": "auritab.diagnostics/1",
                    "created_utc": datetime.now(UTC).isoformat(),
                    "auritab_version": "0.1.0",
                    "audio_path": str(source.resolve()),
                    "audio_sha256": audio_hash,
                    "tempo_bpm": tempo,
                    "tempo_estimated": tempo_estimated,
                    "parameters": config,
                    "separation": separation_metadata,
                    "basic_pitch_model_output": "model_activations.npz"
                    if options.save_model_output
                    else None,
                    "basic_pitch_model_output_keys": ["note", "onset", "contour"],
                    "basic_pitch_decoded_events_key": "predict tuple element 3",
                    "basic_pitch_notes_semantics": (
                        "raw Notes include decoded Basic Pitch events"
                        + (" and onset-assisted recovered candidates" if options.onset_assist else "")
                        + "; no evidence for absent candidates"
                    ),
                },
                audio_metadata=ingested.audio_metadata,
                raw_notes=raw_notes,
                cleaned_notes=notes,
                clustered_notes=clustered,
                quantized_notes=quantized_records,
                assigned_notes=assigned_records,
                history=history,
                stage_summary=stage_summary,
            )
        timings["total"] = round(time.perf_counter() - started, 3)
    except Exception:
        if owns_workdir and not options.diagnostics:
            shutil.rmtree(workdir, ignore_errors=True)
        raise

    emit("done", 1.0, "Klaar.")
    return TranscribeResult(
        score=score,
        workdir=workdir,
        tempo=tempo,
        tempo_estimated=tempo_estimated,
        events=len(fretted),
        timings_s=timings,
        warnings=warnings,
        diagnostics_dir=diagnostics_dir,
    )
