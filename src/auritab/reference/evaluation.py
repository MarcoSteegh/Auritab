"Reference sequence evaluation with explicit non-timing semantics."

from __future__ import annotations

from typing import Any

from auritab.reference.models import ReferencePart
from auritab.reference.sequence import align_sequences


def reference_events(part: ReferencePart) -> list[dict[str, Any]]:
    return [
        {
            "notes": [{"midi_pitch": n.midi_pitch, "string": n.string, "fret": n.fret} for n in event.notes],
            "candidate_ids": [event.id],
            "sequence_index": event.sequence_index,
        }
        for event in sorted(part.events, key=lambda e: e.sequence_index)
    ]


def evaluate_reference_part(
    part: ReferencePart,
    predicted: list[Any],
    *,
    pitch_only: bool = True,
    weighted: bool = False,
    ensemble: bool = False,
) -> dict[str, Any]:
    result = align_sequences(reference_events(part), predicted, pitch_only=pitch_only, weighted=weighted)
    rc = result["reference_event_count"]
    pc = result["predicted_event_count"]
    matched = sum(step["operation"] == "match" for step in result["alignment"])
    result["candidate_coverage"] = {
        "matched_reference_events": matched,
        "reference_events": rc,
        "event_coverage": matched / rc if rc else (1.0 if pc == 0 else 0.0),
        "note_coverage": result["exact_matches"] / result["reference_note_count"]
        if result["reference_note_count"]
        else (1.0 if result["predicted_note_count"] == 0 else 0.0),
    }
    result["evaluation_mode"] = "sequence_not_timing"
    result["warning"] = (
        "Full ensemble predictions are not directly comparable with a single-part "
        "reference before voice assignment."
        if ensemble
        else "Global sequence alignment is not absolute timing accuracy."
    )
    return result
