"Reference sequence evaluation with explicit non-timing semantics."

from __future__ import annotations

from typing import Any

from auritab.evaluation.metrics import NoteEvent, match_notes_one_to_one
from auritab.reference.models import ReferenceEvent, ReferencePart
from auritab.reference.sequence import align_coverage, align_sequences


def reference_events(part: ReferencePart) -> list[dict[str, Any]]:
    return [
        {
            "notes": [{"midi_pitch": n.midi_pitch, "string": n.string, "fret": n.fret} for n in event.notes],
            "candidate_ids": [event.id],
            "sequence_index": event.sequence_index,
        }
        for event in sorted(part.events, key=lambda e: e.sequence_index)
    ]


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _prediction_note(event: Any) -> tuple[int, float | None, float | None] | None:
    """Pitch en onset/offset van één prediction-event of -noot."""
    if isinstance(event, dict):
        pitch = event.get("midi_pitch", event.get("midi", event.get("pitch")))
        onset = event.get("onset_s", event.get("source_onset_s"))
        offset = event.get("offset_s", event.get("source_offset_s"))
    else:
        pitch = getattr(event, "midi_pitch", None)
        onset = getattr(event, "onset_s", None)
        offset = getattr(event, "offset_s", None)
    if pitch is None:
        return None
    return int(pitch), _optional_float(onset), _optional_float(offset)


def _timed_notes(events: list[Any], *, reference: bool) -> list[NoteEvent] | None:
    """Flatten events naar NoteEvents; None zodra ergens een onset ontbreekt."""
    notes: list[NoteEvent] = []
    for event in events:
        if reference:
            if not isinstance(event, ReferenceEvent) or event.onset_s is None:
                return None
            for note in event.notes:
                notes.append(
                    NoteEvent(
                        float(event.onset_s),
                        event.offset_s,
                        note.midi_pitch,
                        note.string,
                        note.fret,
                    )
                )
            continue
        event_onset = None
        event_offset = None
        if isinstance(event, dict):
            event_onset = _optional_float(event.get("onset_s", event.get("source_onset_s")))
            event_offset = _optional_float(event.get("offset_s", event.get("source_offset_s")))
        if isinstance(event, dict) and isinstance(event.get("notes"), list):
            for note in event["notes"]:
                parsed = _prediction_note(note)
                if parsed is None:
                    return None
                pitch, onset, offset = parsed
                onset = onset if onset is not None else event_onset
                offset = offset if offset is not None else event_offset
                if onset is None:
                    return None
                notes.append(NoteEvent(onset, offset, pitch))
        else:
            parsed = _prediction_note(event)
            if parsed is None:
                return None
            pitch, onset, offset = parsed
            onset = onset if onset is not None else event_onset
            offset = offset if offset is not None else event_offset
            if onset is None:
                return None
            notes.append(NoteEvent(onset, offset, pitch))
    return notes


def timing_based_candidate_recall(
    part: ReferencePart, predicted: list[Any], *, tolerance_s: float = 0.05
) -> dict[str, Any]:
    """Recall op absolute tijd, alleen als beide kanten een compatibele tijdlijn hebben."""
    references = _timed_notes(list(part.events), reference=True)
    predictions = _timed_notes(predicted, reference=False)
    if references is None or predictions is None:
        return {
            "available": False,
            "reason": "Reference and predictions must both provide onset_s on a compatible timeline.",
            "tolerance_s": tolerance_s,
        }
    pairs = match_notes_one_to_one(references, predictions, tolerance_s, pitch_required=True)
    return {
        "available": True,
        "tolerance_s": tolerance_s,
        "matched_notes": len(pairs),
        "reference_notes": len(references),
        "predicted_notes": len(predictions),
        "recall": len(pairs) / len(references) if references else None,
        "precision": len(pairs) / len(predictions) if predictions else None,
    }


def evaluate_reference_part(
    part: ReferencePart,
    predicted: list[Any],
    *,
    pitch_only: bool = True,
    weighted: bool = False,
    ensemble: bool = False,
    timing_tolerance_s: float = 0.05,
) -> dict[str, Any]:
    predicted = list(predicted)
    result = align_sequences(reference_events(part), predicted, pitch_only=pitch_only, weighted=weighted)
    rc = result["reference_event_count"]
    pc = result["predicted_event_count"]
    matched_events = sum(step["operation"] == "match" for step in result["alignment"])

    coverage = align_coverage(reference_events(part), predicted)
    reference_notes = coverage["reference_note_count"]
    predicted_notes = coverage["predicted_note_count"]
    matched_notes = coverage["matched_note_count"]
    chord_pairs = [pair for pair in coverage["pairs"] if len(pair["reference_pitches"]) >= 2]

    result["candidate_coverage"] = {
        # 1. Exacte sequence accuracy
        "exact_event_coverage": matched_events / rc if rc else (1.0 if pc == 0 else 0.0),
        # 2. Candidate pitch coverage (multiset-intersectie per gekoppeld event)
        "candidate_pitch_coverage": matched_notes / reference_notes
        if reference_notes
        else (1.0 if predicted_notes == 0 else 0.0),
        "matched_reference_note_count": matched_notes,
        "missing_reference_note_count": reference_notes - matched_notes,
        "extra_candidate_note_count": predicted_notes - matched_notes,
        "partial_chord_matches": sum(
            1 for pair in chord_pairs if 0 < len(pair["matched_pitches"]) < len(pair["reference_pitches"])
        ),
        "complete_chord_matches": sum(
            1 for pair in chord_pairs if len(pair["matched_pitches"]) == len(pair["reference_pitches"])
        ),
        # Backwards-compatibele velden met de bestaande betekenis.
        "matched_reference_events": matched_events,
        "reference_events": rc,
        "event_coverage": matched_events / rc if rc else (1.0 if pc == 0 else 0.0),
        "note_coverage": result["exact_matches"] / result["reference_note_count"]
        if result["reference_note_count"]
        else (1.0 if result["predicted_note_count"] == 0 else 0.0),
        "coverage_alignment": coverage["pairs"],
        "method": "sequence_only_multiset_intersection",
        "diagnostic_note": (
            "Sequence-only candidate coverage is a diagnostic approximation, not proven detector recall."
        ),
    }
    # 3. Timing-based candidate recall (alleen op een gedeelde tijdlijn)
    result["timing_based_candidate_recall"] = timing_based_candidate_recall(
        part, predicted, tolerance_s=timing_tolerance_s
    )
    # 4. Selected melody accuracy: niet beschikbaar zonder voice assignment.
    result["selected_melody_accuracy"] = {
        "available": False,
        "reason": "Voice assignment is not implemented; there is no selected lead melody to evaluate.",
    }
    result["evaluation_mode"] = "sequence_not_timing"
    result["warning"] = (
        "Full ensemble predictions are not directly comparable with a single-part "
        "reference before voice assignment."
        if ensemble
        else "Global sequence alignment is not absolute timing accuracy."
    )
    return result
