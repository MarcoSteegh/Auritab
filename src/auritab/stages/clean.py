"""Stap 2: ruis, harmonischen en dubbele detecties opruimen."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import cast

from auritab.diagnostics import HistoryEntry, note_values
from auritab.stages.transcribe import RawNote

# Boventonen die Basic Pitch soms als aparte noot teruggeeft.
_HARMONIC_INTERVALS = (12, 19, 24, 28, 31, 34, 36, 38)

LEAD_SELECTION_MODES = frozenset(
    {"none", "upper_cluster", "strong_upper", "context_lead", "collapse_cluster"}
)
LEAD_SELECTION_MODES_TEXT = "none, upper_cluster, strong_upper, context_lead of collapse_cluster"

_LEAD_MODE_MAP = {
    "upper_cluster": "upper",
    "strong_upper": "strong_upper",
    "context_lead": "context_lead",
    "collapse_cluster": "collapse_cluster",
}


def _overlap_ratio(a: RawNote, b: RawNote) -> float:
    start = max(a.onset_s, b.onset_s)
    end = min(a.offset_s, b.offset_s)
    if end <= start:
        return 0.0
    shortest = max(1e-6, min(a.duration_s, b.duration_s))
    return (end - start) / shortest


def _select_lead_candidates(
    notes: list[RawNote], window_s: float, *, mode: str = "upper", continuity_semitones: int = 7
) -> tuple[list[RawNote], list[RawNote]]:
    """Return (kept, dropped) lead candidates grouped by onset window.

    This is a diagnostic voice-selection heuristic, not a trained separator.
    Each mode collapses or prefers candidates for an almost-simultaneous onset
    cluster and returns the notes it dropped so callers can log them.
    """
    if not notes:
        return [], []
    ordered = sorted(notes, key=lambda n: (n.onset_s, -n.midi, -n.amplitude))
    groups: list[list[RawNote]] = []
    for note in ordered:
        if not groups or note.onset_s - groups[-1][0].onset_s > window_s:
            groups.append([note])
        else:
            groups[-1].append(note)
    selected: list[RawNote] = []
    dropped: list[RawNote] = []
    previous: RawNote | None = None
    for group in groups:
        if mode == "collapse_cluster":
            # Collapse one event per onset cluster. The melody candidate is the
            # strongest note in the upper register; if the cluster has only bass
            # notes, the strongest bass note is kept. Trade-off: simultaneous
            # bass + melody in the same cluster are reduced to a single note.
            upper = [n for n in group if n.midi >= 55]
            if upper:
                chosen = max(upper, key=lambda n: (n.amplitude, n.midi))
            else:
                chosen = max(group, key=lambda n: n.amplitude)
            selected.append(chosen)
            dropped.extend(n for n in group if n is not chosen)
            continue
        if mode == "strong_upper":
            # Keep the strongest upper candidate when it exists, otherwise keep
            # all strong notes (this can keep more than one event in a cluster).
            upper = [n for n in group if n.midi >= 55 and n.amplitude >= 0.25]
            if upper:
                chosen = max(upper, key=lambda n: (n.amplitude, n.midi))
                kept_group = [chosen]
            else:
                kept_group = [n for n in group if n.amplitude >= 0.25]
            selected.extend(kept_group)
            kept_ids = {id(n) for n in kept_group}
            dropped.extend(n for n in group if id(n) not in kept_ids)
            previous = selected[-1] if selected else None
            continue
        if mode == "context_lead":
            candidates = [n for n in group if n.amplitude >= 0.25]
            if not candidates:
                candidates = group
            upper = [n for n in candidates if n.midi >= 55]
            if previous is not None and upper:
                near = [n for n in upper if abs(n.midi - previous.midi) <= continuity_semitones]
                if near:
                    upper = near
            if upper:
                chosen = max(upper, key=lambda n: (n.amplitude, n.midi))
                kept_group = [chosen]
                previous = chosen
            else:
                kept_group = candidates
            selected.extend(kept_group)
            kept_ids = {id(n) for n in kept_group}
            dropped.extend(n for n in group if id(n) not in kept_ids)
            continue
        upper = max(group, key=lambda n: n.midi)
        kept_group = [upper] if upper.midi >= 55 else list(group)
        selected.extend(kept_group)
        kept_ids = {id(n) for n in kept_group}
        dropped.extend(n for n in group if id(n) not in kept_ids)
    return selected, dropped


def clean_notes(
    notes: list[RawNote],
    min_amplitude: float = 0.10,
    min_duration_s: float = 0.04,
    harmonic_ratio: float = 0.6,
    onset_merge_s: float = 0.03,
    harmonic_filter_mode: str = "legacy",
    lead_selection: str = "none",
    lead_window_s: float = 0.035,
    history: list[HistoryEntry] | None = None,
) -> tuple[list[RawNote], list[dict]]:
    """Filtert zwakke/korte noten, onderdrukt harmonischen en dedupliceert."""
    if harmonic_filter_mode not in {"legacy", "annotate_only", "disabled"}:
        raise ValueError("harmonic_filter_mode must be legacy, annotate_only, or disabled")
    if lead_selection not in LEAD_SELECTION_MODES:
        raise ValueError(f"lead_selection must be {LEAD_SELECTION_MODES_TEXT}")
    history = history if history is not None else []
    warnings: list[dict] = []
    parameter_values = {
        "min_amplitude": min_amplitude,
        "min_duration_s": min_duration_s,
        "harmonic_ratio": harmonic_ratio,
        "dedupe_tolerance_s": onset_merge_s,
        "harmonic_filter_mode": harmonic_filter_mode,
        "lead_selection": lead_selection,
        "lead_window_s": lead_window_s,
    }
    for index, note in enumerate(notes):
        if not note.candidate_id:
            identity = f"{note.onset_s:.9f}|{note.offset_s:.9f}|{note.midi}|{note.amplitude:.7f}|{index}"
            note.candidate_id = "evt-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
        if note.amplitude < min_amplitude:
            reason = "minimum_amplitude"
        elif note.duration_s < min_duration_s:
            reason = "minimum_duration"
        elif not 21 <= note.midi <= 108:
            reason = "pitch_range"
        else:
            reason = None
        if reason:
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[],
                    action="REJECT",
                    reason=reason,
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=None,
                )
            )
        else:
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[note.candidate_id],
                    action="KEEP",
                    reason=None,
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=note_values(note),
                )
            )
    kept = [
        n
        for n in notes
        if n.amplitude >= min_amplitude and n.duration_s >= min_duration_s and 21 <= n.midi <= 108
    ]
    if lead_selection in _LEAD_MODE_MAP and kept:
        kept, lead_dropped = _select_lead_candidates(kept, lead_window_s, mode=_LEAD_MODE_MAP[lead_selection])
        for note in lead_dropped:
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[],
                    action="REJECT",
                    reason="lead_selection",
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=None,
                )
            )
    dropped = len(notes) - len(kept)
    if dropped:
        warnings.append(
            {"kind": "filtered", "message": f"{dropped} noten genegeerd door filters of leadselectie."}
        )

    kept.sort(key=lambda n: (n.onset_s, n.midi))

    # Harmonischen: een boventoon die vrijwel volledig samenvalt met een luidere
    # grondtoon (of lagere harmonische) valt af.
    result: list[RawNote] = []
    for note in kept:
        is_harmonic = False
        for lower in reversed(result):
            if note.onset_s - lower.onset_s > 0.25:
                break
            if _overlap_ratio(note, lower) < 0.7:
                continue
            interval = note.midi - lower.midi
            if interval in _HARMONIC_INTERVALS and note.amplitude < harmonic_ratio * lower.amplitude:
                is_harmonic = True
                break
        if is_harmonic and harmonic_filter_mode == "disabled":
            is_harmonic = False
        if is_harmonic and harmonic_filter_mode == "annotate_only":
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[note.candidate_id],
                    action="KEEP",
                    reason="suspected_harmonic",
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=note_values(note),
                )
            )
        if is_harmonic and harmonic_filter_mode == "legacy":
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[],
                    action="REJECT",
                    reason="suspected_harmonic",
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=None,
                )
            )
            continue
        result.append(note)

    # Dedupliceer vrijwel gelijktijdige, identieke noten.
    deduped: list[RawNote] = []
    for note in result:
        if not any(
            entry.action == "KEEP" and entry.input_candidate_ids == [note.candidate_id] for entry in history
        ):
            history.append(
                HistoryEntry(
                    stage_name="clean",
                    input_candidate_ids=[note.candidate_id],
                    output_candidate_ids=[note.candidate_id],
                    action="KEEP",
                    reason=None,
                    parameters=parameter_values,
                    original_event_values=note_values(note),
                    resulting_event_values=note_values(note),
                )
            )
        merged = False
        if onset_merge_s <= 0:
            deduped.append(note)
            continue
        for idx in range(len(deduped) - 1, -1, -1):
            other = deduped[idx]
            if note.onset_s - other.onset_s > onset_merge_s:
                break
            if note.midi == other.midi:
                source_offset = max(cast(float, note.source_offset_s), cast(float, other.source_offset_s))
                raw_offset = max(cast(float, note.raw_offset_s), cast(float, other.raw_offset_s))
                if note.amplitude > other.amplitude:
                    merged_note = replace(
                        note,
                        offset_s=max(note.offset_s, other.offset_s),
                        source_offset_s=source_offset,
                        raw_offset_s=raw_offset,
                        amplitude=max(note.amplitude, other.amplitude),
                        parent_candidate_ids=tuple(
                            sorted(
                                set(
                                    note.parent_candidate_ids
                                    + other.parent_candidate_ids
                                    + (note.candidate_id, other.candidate_id)
                                )
                            )
                        ),
                    )
                else:
                    merged_note = replace(
                        other,
                        offset_s=max(note.offset_s, other.offset_s),
                        source_offset_s=source_offset,
                        raw_offset_s=raw_offset,
                        parent_candidate_ids=tuple(
                            sorted(
                                set(
                                    note.parent_candidate_ids
                                    + other.parent_candidate_ids
                                    + (note.candidate_id, other.candidate_id)
                                )
                            )
                        ),
                    )
                deduped[idx] = merged_note
                history.append(
                    HistoryEntry(
                        stage_name="clean",
                        input_candidate_ids=[other.candidate_id, note.candidate_id],
                        output_candidate_ids=[merged_note.candidate_id],
                        action="MERGE",
                        reason="duplicate",
                        parameters=parameter_values,
                        original_event_values={"events": [note_values(other), note_values(note)]},
                        resulting_event_values=note_values(merged_note),
                    )
                )
                merged = True
                break
        if not merged:
            deduped.append(note)

    deduped.sort(key=lambda n: (n.onset_s, n.midi))
    return deduped, warnings
