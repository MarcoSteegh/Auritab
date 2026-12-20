"""Stap 3: tempo, kwantisatie en maatindeling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from auritab.diagnostics import HistoryEntry, note_values
from auritab.errors import AuritabError
from auritab.model.score import Event, Measure, Note
from auritab.stages.transcribe import RawNote

# Aantal ticks per kwartnoot. 4 = zestiende-noten als kleinste eenheid.
TICKS_PER_BEAT = 4


@dataclass(slots=True)
class EventGroup:
    """Noten die op hetzelfde (gekwantiseerde) moment beginnen."""

    onset_ticks: int
    dur_ticks: int
    notes: list[RawNote]
    source_candidate_ids: list[str] | None = None
    onset_s: float | None = None


@dataclass(slots=True)
class FrettedGroup:
    """Als EventGroup, maar met snaar/fret ingevuld."""

    onset_ticks: int
    dur_ticks: int
    notes: list[Note]


def _fallback_bpm(onsets: list[float]) -> float:
    """Schat een plausibel tempo uit de inter-onset-intervallen."""
    if len(onsets) < 2:
        return 100.0
    iois = np.diff(np.asarray(sorted(onsets), dtype=np.float64))
    iois = iois[(iois > 0.05) & (iois < 2.0)]
    if iois.size == 0:
        return 100.0
    bpm = 60.0 / float(np.median(iois))
    while bpm < 70.0:
        bpm *= 2.0
    while bpm > 180.0:
        bpm /= 2.0
    return round(bpm, 1)


def estimate_tempo(wav_path: Path, notes: list[RawNote]) -> float:
    """Beat-tracking via librosa, met een IOI-fallback voor korte fragmenten."""
    try:
        import librosa
        import soundfile as sf

        data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
        y = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
        tempo, _beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
        value = float(np.atleast_1d(tempo)[0])
        if math.isfinite(value) and 40.0 <= value <= 240.0:
            return round(value, 1)
    except Exception:
        pass
    return _fallback_bpm([n.onset_s for n in notes])


def _cluster_notes(notes: list[RawNote], tolerance_s: float) -> list[list[RawNote]]:
    """Groepeert noten die vrijwel gelijktijdig beginnen tot akkoorden."""
    if tolerance_s <= 0:
        return [[note] for note in sorted(notes, key=lambda n: (n.onset_s, n.midi))]
    clusters: list[list[RawNote]] = []
    for note in sorted(notes, key=lambda n: (n.onset_s, n.midi)):
        if clusters and note.onset_s - clusters[-1][0].onset_s <= tolerance_s:
            clusters[-1].append(note)
        else:
            clusters.append([note])
    return clusters


def group_and_quantize(
    notes: list[RawNote],
    bpm: float,
    ticks_per_beat: int = TICKS_PER_BEAT,
    chord_tolerance_s: float = 0.04,
    history: list[HistoryEntry] | None = None,
) -> list[EventGroup]:
    """Zet noten op een constant temporeel raster, geankerd op de eerste noot."""
    if not notes:
        raise AuritabError("E_NO_NOTES", "Geen noten gevonden in de opname.")
    if bpm <= 0:
        raise AuritabError("E_RHYTHM", "Tempo moet groter dan 0 zijn.")

    history = history if history is not None else []
    tick_s = 60.0 / bpm / ticks_per_beat
    clusters = _cluster_notes(notes, chord_tolerance_s)
    for cluster in clusters:
        if len(cluster) > 1:
            ids = [n.candidate_id for n in cluster]
            history.append(
                HistoryEntry(
                    stage_name="cluster",
                    input_candidate_ids=ids,
                    output_candidate_ids=ids,
                    action="KEEP",
                    reason="chord_cluster",
                    parameters={"chord_tolerance_s": chord_tolerance_s},
                    original_event_values={"events": [note_values(n) for n in cluster]},
                    resulting_event_values={"candidate_ids": ids},
                )
            )
    anchor = float(np.mean([n.onset_s for n in clusters[0]]))

    by_tick: dict[int, list[RawNote]] = {}
    for cluster in clusters:
        onset = float(np.mean([n.onset_s for n in cluster]))
        tick = round((onset - anchor) / tick_s)
        tick = max(0, tick)
        existing = by_tick.setdefault(tick, [])
        if existing:
            input_ids = [n.candidate_id for n in cluster]
            history.append(
                HistoryEntry(
                    stage_name="quantize",
                    input_candidate_ids=input_ids,
                    output_candidate_ids=[n.candidate_id for n in existing + cluster],
                    action="QUANTIZE",
                    reason="quantization_collision",
                    parameters={"ticks_per_beat": ticks_per_beat, "tick_s": tick_s},
                    original_event_values={"onset_s": onset},
                    resulting_event_values={"tick": tick},
                )
            )
        existing.extend(cluster)

    groups: list[EventGroup] = []
    for tick in sorted(by_tick):
        cluster = by_tick[tick]
        onset = anchor + tick * tick_s
        end = max(n.offset_s for n in cluster)
        dur_ticks = max(1, round((end - onset) / tick_s))
        groups.append(
            EventGroup(
                onset_ticks=tick,
                dur_ticks=dur_ticks,
                notes=cluster,
                source_candidate_ids=[n.candidate_id for n in cluster],
                onset_s=onset,
            )
        )
        if len(cluster) > 1:
            history.append(
                HistoryEntry(
                    stage_name="cluster",
                    input_candidate_ids=[n.candidate_id for n in cluster],
                    output_candidate_ids=[n.candidate_id for n in cluster],
                    action="MERGE",
                    reason="chord_cluster",
                    parameters={"chord_tolerance_s": chord_tolerance_s},
                    original_event_values={"events": [note_values(n) for n in cluster]},
                    resulting_event_values={"onset_s": onset, "onset_ticks": tick},
                )
            )
        for note in cluster:
            history.append(
                HistoryEntry(
                    stage_name="quantize",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[note.candidate_id],
                    action="QUANTIZE",
                    reason=None,
                    parameters={"ticks_per_beat": ticks_per_beat, "tick_s": tick_s, "anchor_s": anchor},
                    original_event_values={
                        "processed_onset_s": note.onset_s,
                        "processed_offset_s": note.offset_s,
                        "source_onset_s": note.source_onset_s,
                        "source_offset_s": note.source_offset_s,
                    },
                    resulting_event_values={"onset_ticks": tick, "dur_ticks": dur_ticks},
                )
            )

    # Geen overlappende events: knip een noot af bij de volgende onset.
    for idx, group in enumerate(groups):
        if idx + 1 < len(groups):
            gap = groups[idx + 1].onset_ticks - group.onset_ticks
            if gap > 0:
                group.dur_ticks = min(group.dur_ticks, gap)
        group.dur_ticks = max(1, group.dur_ticks)
    return groups


def ticks_per_measure(time_signature: tuple[int, int], ticks_per_beat: int = TICKS_PER_BEAT) -> int:
    num, den = time_signature
    return round(num * ticks_per_beat * 4 / den)


def build_measures(
    groups: list[FrettedGroup],
    tempo: float,
    time_signature: tuple[int, int],
    ticks_per_beat: int = TICKS_PER_BEAT,
) -> list[Measure]:
    """Verdeelt gefrette groepen over maten; splitst noten op maatgrenzen met tie's."""
    tpm = ticks_per_measure(time_signature, ticks_per_beat)
    if tpm <= 0:
        raise AuritabError("E_RHYTHM", "Ongeldige maatsoort.")

    max_end = max((g.onset_ticks + g.dur_ticks for g in groups), default=0)
    n_measures = max(1, math.ceil(max_end / tpm))
    measures = [Measure(index=i) for i in range(n_measures)]

    for group in groups:
        position = group.onset_ticks
        remaining = group.dur_ticks
        first_piece = True
        while remaining > 0:
            index = position // tpm
            offset = position % tpm
            duration = min(remaining, tpm - offset)
            if duration <= 0:  # pragma: no cover - tpm > 0 en offset < tpm
                break
            if index >= len(measures):  # pragma: no cover - door max_end ondervangen
                measures.extend(Measure(index=i) for i in range(len(measures), index + 1))
            tie_start = remaining > duration
            measures[index].beats.append(
                Event(
                    onset=offset / ticks_per_beat,
                    duration=duration / ticks_per_beat,
                    notes=group.notes,
                    tie_start=tie_start,
                    tie_stop=not first_piece,
                )
            )
            position += duration
            remaining -= duration
            first_piece = False

    for measure in measures:
        measure.beats.sort(key=lambda b: b.onset)
    return measures
