"""Orkestratie van de transcriptiepijplijn."""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from auritab.errors import AuritabError
from auritab.model.score import Score, validate_score
from auritab.stages.clean import clean_notes
from auritab.stages.fret import FretOptions, assign_frets
from auritab.stages.ingest import ingest
from auritab.stages.rhythm import (
    build_measures,
    estimate_tempo,
    group_and_quantize,
    ticks_per_measure,
)
from auritab.stages.transcribe import transcribe_notes
from auritab.util.tuning import Tuning

ProgressCallback = Callable[[str, float, str], None]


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
    # Basic Pitch's eigen standaard: kortere fragmenten zijn meestal ruis.
    minimum_note_length_ms: float = 127.7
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


def _noop(_stage: str, _pct: float, _message: str) -> None:
    pass


def transcribe(
    audio_path: Path,
    options: TranscribeOptions,
    progress: ProgressCallback | None = None,
) -> TranscribeResult:
    """Audio -> Score. Gooit AuritabError met een stabiele code bij fouten."""
    emit = progress or _noop
    source = Path(audio_path)
    if not source.exists():
        raise AuritabError("E_INPUT", f"Bestand bestaat niet: {source}")
    if options.separate:
        raise AuritabError(
            "E_NOT_IMPLEMENTED",
            "Bronseparatie (Demucs) komt in fase M2; gebruik een opname met alleen gitaar.",
        )

    owns_workdir = options.workdir is None
    workdir = (
        Path(tempfile.mkdtemp(prefix="auritab-"))
        if options.workdir is None
        else Path(options.workdir)
    )
    workdir.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    started = time.perf_counter()

    def mark(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round(now - since, 3)
        return now

    try:
        # 0. Ingest
        emit("ingest", 0.02, "Audio inladen...")
        t = time.perf_counter()
        ingested = ingest(
            source,
            workdir,
            sample_rate=options.sample_rate,
            max_duration_s=options.max_duration_s,
        )
        warnings: list[dict] = list(ingested.warnings)
        t = mark("ingest", t)

        # 1. Notendetectie
        emit("transcribe", 0.10, "Noten herkennen...")
        raw_notes = transcribe_notes(
            ingested.wav_path,
            onset_threshold=options.onset_threshold,
            frame_threshold=options.frame_threshold,
            minimum_note_length_ms=options.minimum_note_length_ms,
        )
        t = mark("transcribe", t)
        if not raw_notes:
            raise AuritabError("E_NO_NOTES", "Geen noten gevonden in de opname.")

        # 2. Opschonen
        emit("clean", 0.62, "Noten opschonen...")
        notes, clean_warnings = clean_notes(
            raw_notes,
            min_amplitude=options.min_amplitude,
            min_duration_s=options.min_duration_s,
        )
        warnings.extend(clean_warnings)
        t = mark("clean", t)
        if not notes:
            raise AuritabError("E_NO_NOTES", "Geen bruikbare noten over na opschonen.")

        # 3. Tempo en kwantisatie
        emit("rhythm", 0.68, "Tempo en ritme bepalen...")
        if options.bpm is not None:
            tempo = float(options.bpm)
            tempo_estimated = False
        else:
            tempo = estimate_tempo(ingested.wav_path, notes)
            tempo_estimated = True
        groups = group_and_quantize(notes, tempo)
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
        timings["total"] = round(time.perf_counter() - started, 3)
    except Exception:
        if owns_workdir:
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
    )
