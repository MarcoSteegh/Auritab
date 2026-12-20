"Sequence-level global alignment for mono- and polyphonic score events."

from __future__ import annotations

import csv
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TypedDict


class AlignmentStep(TypedDict):
    operation: str
    reference_index: int | None
    prediction_index: int | None
    reference_pitches: list[int] | None
    predicted_pitches: list[int] | None
    candidate_ids: list[str]
    result: str
    # Tokens als dicts (via asdict), zodat het volledige rapport JSON-serialiseerbaar is.
    reference_token: dict[str, Any] | None
    prediction_token: dict[str, Any] | None


def _pitch_from_mapping(value: Any, label: str) -> int:
    """Haal een MIDI-pitch op uit een mapping, met een duidelijke fout bij afwezigheid."""
    if not isinstance(value, dict):
        raise ValueError(f"Expected note mapping for {label}, got {type(value).__name__}")
    for key in ("midi_pitch", "midi", "pitch"):
        pitch = value.get(key)
        if pitch is not None:
            return int(pitch)
    raise ValueError(f"Cannot determine pitch from {label}: {value!r}")


def _note_key(note: tuple[int, int | None, int | None]) -> tuple[int, int, int]:
    """Sorteer-sleutel die optionele snaar/fret veilig behandelt (beide zijn >= 0)."""
    return (note[0], -1 if note[1] is None else note[1], -1 if note[2] is None else note[2])


@dataclass(frozen=True, slots=True)
class SequenceToken:
    notes: tuple[tuple[int, int | None, int | None], ...]
    candidate_ids: tuple[str, ...] = ()

    @property
    def pitches(self) -> tuple[int, ...]:
        return tuple(sorted(n[0] for n in self.notes))

    @classmethod
    def from_event(cls, event: Any) -> SequenceToken:
        if isinstance(event, dict) and isinstance(event.get("notes"), list):
            notes = tuple(
                sorted(
                    (
                        (
                            _pitch_from_mapping(n, f"notes[{idx}]"),
                            n.get("string"),
                            n.get("fret"),
                        )
                        for idx, n in enumerate(event["notes"])
                    ),
                    key=_note_key,
                )
            )
            ids = tuple(event.get("candidate_ids", []))
        elif isinstance(event, dict):
            pitch = _pitch_from_mapping(event, "event")
            notes = ((pitch, event.get("string"), event.get("fret")),)
            ids = (str(event["candidate_id"]),) if event.get("candidate_id") else ()
        elif hasattr(event, "notes") and event.notes and hasattr(event.notes[0], "midi_pitch"):
            notes = tuple(
                sorted(
                    (
                        (int(n.midi_pitch), getattr(n, "string", None), getattr(n, "fret", None))
                        for n in event.notes
                    ),
                    key=_note_key,
                )
            )
            ids = (str(event.id),) if getattr(event, "id", None) else ()
        elif hasattr(event, "midi_pitch"):
            notes = ((int(event.midi_pitch), getattr(event, "string", None), getattr(event, "fret", None)),)
            ids = (str(event.candidate_id),) if getattr(event, "candidate_id", None) else ()
        else:
            try:
                pitch = int(event)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Cannot interpret event as a pitch: {event!r}") from exc
            notes = ((pitch, None, None),)
            ids = ()
        return cls(notes, ids)


def _substitution(ref: SequenceToken, pred: SequenceToken, pitch_only: bool) -> tuple[int, str]:
    if ref.pitches == pred.pitches:
        return (0, "OK") if pitch_only or ref.notes == pred.notes else (1, "FING")
    if len(ref.pitches) == len(pred.pitches) == 1:
        delta = pred.pitches[0] - ref.pitches[0]
        return 1, "OCT" if abs(delta) >= 12 and delta % 12 == 0 else "SE"
    return 1, "SUB"


def _pitch_error_bucket(delta: int) -> str:
    """Classificeer een getekende MIDI-afwijking (predicted - reference)."""
    if delta == 0:
        return "exact"
    if abs(delta) == 1:
        return "semitone_1"
    if abs(delta) == 2:
        return "semitone_2"
    if abs(delta) == 7:
        return "seventh_7"
    if delta % 12 == 0:
        return "octave_multiple_12"
    return "other"


def _multiset_intersection(first: Iterable[int], second: Iterable[int]) -> list[int]:
    """Pitch-overlap zonder hergebruik: elke noot telt min(count_first, count_second)."""
    common = Counter(first) & Counter(second)
    return sorted(common.elements())


def align_coverage(reference: Iterable[Any], predicted: Iterable[Any]) -> dict[str, Any]:
    """Monotone alignment die gedeeltelijke akkoordoverlap toestaat.

    Anders dan ``align_sequences`` (exacte events, eenheidskosten) maximaliseert
    deze DP het totale aantal gematchte noten via multiset-intersectie. Elke
    referentie- en predictie-event wordt hooguit één keer gekoppeld, dus een
    predicted note kan niet voor meerdere reference notes tellen.
    """
    refs = [x if isinstance(x, SequenceToken) else SequenceToken.from_event(x) for x in reference]
    preds = [x if isinstance(x, SequenceToken) else SequenceToken.from_event(x) for x in predicted]
    m, n = len(refs), len(preds)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    choice: list[list[str | None]] = [[None] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            overlap = len(_multiset_intersection(refs[i - 1].pitches, preds[j - 1].pitches))
            options = [(dp[i - 1][j], "skip_reference"), (dp[i][j - 1], "skip_prediction")]
            if overlap:
                options.append((dp[i - 1][j - 1] + overlap, "pair"))
            value, operation = max(options, key=lambda item: (item[0], item[1] == "pair"))
            dp[i][j] = value
            choice[i][j] = operation
    pairs = []
    i, j = m, n
    while i and j:
        operation = choice[i][j]
        if operation == "pair":
            matched = _multiset_intersection(refs[i - 1].pitches, preds[j - 1].pitches)
            pairs.append(
                {
                    "reference_index": i - 1,
                    "prediction_index": j - 1,
                    "reference_pitches": list(refs[i - 1].pitches),
                    "predicted_pitches": list(preds[j - 1].pitches),
                    "matched_pitches": matched,
                    "reference_candidate_ids": list(refs[i - 1].candidate_ids),
                    "prediction_candidate_ids": list(preds[j - 1].candidate_ids),
                }
            )
            i -= 1
            j -= 1
        elif operation == "skip_reference":
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return {
        "pairs": pairs,
        "matched_note_count": sum(len(pair["matched_pitches"]) for pair in pairs),
        "reference_note_count": sum(len(token.pitches) for token in refs),
        "predicted_note_count": sum(len(token.pitches) for token in preds),
    }


def align_sequences(
    reference: Iterable[Any], predicted: Iterable[Any], *, pitch_only: bool = True, weighted: bool = False
) -> dict[str, Any]:
    refs = [x if isinstance(x, SequenceToken) else SequenceToken.from_event(x) for x in reference]
    preds = [x if isinstance(x, SequenceToken) else SequenceToken.from_event(x) for x in predicted]
    m, n = len(refs), len(preds)
    dp: list[list[int]] = [[0] * (n + 1) for _ in range(m + 1)]
    back: list[list[tuple[int, int, str, str] | None]] = [[None] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        dp[i][0] = i
        back[i][0] = (i - 1, 0, "deletion", "FN")
    for j in range(1, n + 1):
        dp[0][j] = j
        back[0][j] = (0, j - 1, "insertion", "FP")
    priority = {"match": 0, "substitution": 1, "deletion": 2, "insertion": 3}
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            cost, label = _substitution(refs[i - 1], preds[j - 1], pitch_only)
            choices = [
                (dp[i - 1][j - 1] + cost, i - 1, j - 1, "match" if cost == 0 else "substitution", label),
                (dp[i - 1][j] + 1, i - 1, j, "deletion", "FN"),
                (dp[i][j - 1] + 1, i, j - 1, "insertion", "FP"),
            ]
            value, pi, pj, op, res = min(choices, key=lambda x: (x[0], priority[x[3]]))
            dp[i][j] = value
            back[i][j] = (pi, pj, op, res)
    steps: list[AlignmentStep] = []
    i, j = m, n
    while i or j:
        previous = back[i][j]
        if previous is None:
            raise RuntimeError(f"Missing alignment backpointer at ({i}, {j})")
        pi, pj, op, res = previous
        ri = i - 1 if op in {"match", "substitution", "deletion"} else None
        qi = j - 1 if op in {"match", "substitution", "insertion"} else None
        rt = refs[ri] if ri is not None else None
        pt = preds[qi] if qi is not None else None
        steps.append(
            {
                "operation": op,
                "reference_index": ri,
                "prediction_index": qi,
                "reference_pitches": list(rt.pitches) if rt else None,
                "predicted_pitches": list(pt.pitches) if pt else None,
                "candidate_ids": list(pt.candidate_ids) if pt else [],
                "result": res,
                "reference_token": asdict(rt) if rt is not None else None,
                "prediction_token": asdict(pt) if pt is not None else None,
            }
        )
        i, j = pi, pj
    steps.reverse()
    insertions = sum(s["operation"] == "insertion" for s in steps)
    deletions = sum(s["operation"] == "deletion" for s in steps)
    substitutions = sum(s["operation"] == "substitution" for s in steps)
    octaves = sum(s["result"] == "OCT" for s in steps)
    semitones = sum(s["result"] == "SE" for s in steps)
    exact = 0
    longest = run = 0
    string_matches = fret_matches = joint_matches = 0
    pitch_error_histogram = {
        "exact": 0,
        "semitone_1": 0,
        "semitone_2": 0,
        "seventh_7": 0,
        "octave_multiple_12": 0,
        "other": 0,
        "fingering_only": 0,
        "polyphonic_substitution": 0,
    }
    signed_deltas: Counter[int] = Counter()
    for s in steps:
        if s["operation"] == "match":
            ref_pitches = s["reference_pitches"] or []
            exact += len(ref_pitches)
            pitch_error_histogram["exact"] += len(ref_pitches)
            run += len(ref_pitches)
            longest = max(longest, run)
            if not pitch_only:
                ri, qi = s["reference_index"], s["prediction_index"]
                if ri is None or qi is None:
                    raise RuntimeError(f"Match step without both indices: {s!r}")
                rt = refs[ri].notes
                pt = preds[qi].notes
                string_matches += int({(x[0], x[1]) for x in rt} == {(x[0], x[1]) for x in pt})
                fret_matches += int({(x[0], x[2]) for x in rt} == {(x[0], x[2]) for x in pt})
                joint_matches += int(rt == pt)
        else:
            run = 0
            if s["operation"] == "substitution":
                ref_pitches = s["reference_pitches"] or []
                pred_pitches = s["predicted_pitches"] or []
                if s["result"] == "FING":
                    pitch_error_histogram["fingering_only"] += 1
                elif len(ref_pitches) == 1 and len(pred_pitches) == 1:
                    delta = pred_pitches[0] - ref_pitches[0]
                    pitch_error_histogram[_pitch_error_bucket(delta)] += 1
                    if delta:
                        signed_deltas[delta] += 1
                else:
                    # Polyfone verschillen worden apart geteld: zonder note-identiteit
                    # is het koppelen van losse noten een willekeurige aanname.
                    pitch_error_histogram["polyphonic_substitution"] += 1
    dist = dp[m][n]
    denom = max(m, n)
    # Eenheden: exact_matches / longest_correct_run / *_note_count tellen NOTEN,
    # insertions / deletions / substitutions / *_event_count tellen EVENTS.
    report = {
        "reference_note_count": sum(len(x.pitches) for x in refs),
        "predicted_note_count": sum(len(x.pitches) for x in preds),
        "reference_event_count": m,
        "predicted_event_count": n,
        "exact_matches": exact,
        "insertions": insertions,
        "deletions": deletions,
        "substitutions": substitutions,
        "octave_errors": octaves,
        "semitone_errors": semitones,
        # Nieuwe classificatie naast de bestaande octave_/semitone_errors:
        # 'exact' telt gematchte noten; de overige buckets tellen substituties.
        # Deletions/insertions zijn geen pitchfouten en komen hier niet in.
        "pitch_error_histogram": pitch_error_histogram,
        "pitch_error_signed_deltas": {str(delta): count for delta, count in sorted(signed_deltas.items())},
        "edit_distance": dist,
        "normalized_edit_similarity": 1.0 if denom == 0 else 1.0 - dist / denom,
        "longest_correct_run": longest,
        "exact_string_matches": string_matches if not pitch_only else None,
        "exact_fret_matches": fret_matches if not pitch_only else None,
        "exact_joint_matches": joint_matches if not pitch_only else None,
        "alignment": steps,
        "music_weighted_alignment": None,
    }
    if weighted:
        report["music_weighted_alignment"] = {
            "weighted_distance": float(
                sum(2 if s["result"] == "OCT" else 1 for s in steps if s["operation"] != "match")
            ),
            "note": "diagnostic only",
        }
    return report


def format_alignment(report: dict[str, Any]) -> str:
    def fmt(p: tuple[int, ...] | list[int] | None) -> str:
        return "--" if p is None else "+".join(map(str, p))

    return (
        "REF: "
        + " ".join(fmt(s["reference_pitches"]) for s in report["alignment"])
        + "\nPRD: "
        + " ".join(fmt(s["predicted_pitches"]) for s in report["alignment"])
        + "\nRES: "
        + " ".join(s["result"] for s in report["alignment"])
    )


def load_sequence_predictions(path: Path | str) -> list[Any]:
    """Laad predicties voor sequence-evaluatie; absolute timing is niet vereist.

    JSON accepteert een lijst events of een object met ``events``/``notes``/
    ``raw_notes``. Een event mag een akkoord-dict met een ``notes``-lijst zijn,
    een platte noot-dict of een scalair MIDI-nummer. CSV heeft één noot per
    regel; regels met dezelfde ``sequence_index`` vormen samen één akkoord-event.
    """
    path = Path(path)
    events: list[Any]

    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            lines = (line for line in stream if not line.lstrip().startswith("#"))
            rows = list(csv.DictReader(lines))
        indexed = any((row.get("sequence_index") or "").strip() for row in rows)
        grouped: dict[int, list[dict[str, Any]]] = {}
        events = []
        for offset, row in enumerate(rows):
            note = {key: value for key, value in row.items() if value not in (None, "")}
            if not indexed:
                events.append({"notes": [note]})
                continue
            try:
                seq = int(row.get("sequence_index") or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Row {offset + 2}: 'sequence_index' moet een geheel getal zijn") from exc
            grouped.setdefault(seq, []).append(note)
        for seq in sorted(grouped):
            events.append({"notes": grouped[seq], "sequence_index": seq})
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw_events = data.get("events", data.get("notes", data.get("raw_notes", [])))
        elif isinstance(data, list):
            raw_events = data
        else:
            raise ValueError("Sequence predictions JSON must be an object or list")

        events = []

        def collect(item: Any) -> None:
            if isinstance(item, dict) and isinstance(item.get("events"), list):
                for child in item["events"]:
                    collect(child)
            else:
                events.append(item)

        for item in raw_events:
            collect(item)

    for index, event in enumerate(events):
        try:
            SequenceToken.from_event(event)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Sequence prediction {index}: {exc}") from exc
    return events
