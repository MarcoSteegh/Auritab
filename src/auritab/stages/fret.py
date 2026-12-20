"""Stap 4: speelbare snaar/fret-toewijzing met Viterbi over grepen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from auritab.diagnostics import HistoryEntry, note_values
from auritab.model.score import Note
from auritab.stages.rhythm import EventGroup, FrettedGroup
from auritab.util.tuning import Tuning

_MAX_ENUMERATIONS = 50_000


@dataclass(frozen=True, slots=True)
class FretOptions:
    tuning: Tuning
    capo: int = 0
    max_fret: int = 22
    max_span: int = 4
    top_k: int = 12


@dataclass(frozen=True, slots=True)
class Fingering:
    strings: tuple[int, ...]  # per noot, 0 = hoogste snaar
    frets: tuple[int, ...]
    position: float
    local_cost: float


def _span(frets: list[int] | tuple[int, ...]) -> int:
    fretted = [f for f in frets if f > 0]
    if len(fretted) < 2:
        return 0
    return max(fretted) - min(fretted)


def _position(frets: list[int] | tuple[int, ...]) -> float:
    fretted = [f for f in frets if f > 0]
    return float(sum(fretted) / len(fretted)) if fretted else 0.0


def candidates_for_pitch(midi: int, options: FretOptions) -> list[tuple[int, int]]:
    """Alle (snaar, fret)-combinaties voor een klinkende MIDI-noot."""
    result: list[tuple[int, int]] = []
    for string_index, open_midi in enumerate(options.tuning.high_first()):
        fret = midi - open_midi - options.capo
        if 0 <= fret <= options.max_fret:
            result.append((string_index, fret))
    return result


def _enumerate_fingerings(
    pitches: list[int], options: FretOptions
) -> list[tuple[tuple[int, ...], tuple[int, ...]]]:
    candidate_lists = [candidates_for_pitch(p, options) for p in pitches]
    if any(not candidates for candidates in candidate_lists):
        return []

    order = sorted(range(len(pitches)), key=lambda i: len(candidate_lists[i]))
    strings: list[int | None] = [None] * len(pitches)
    frets: list[int | None] = [None] * len(pitches)
    used_strings: set[int] = set()
    results: list[tuple[tuple[int, ...], tuple[int, ...]]] = []

    def recurse(depth: int) -> None:
        if len(results) >= _MAX_ENUMERATIONS:
            return
        if depth == len(order):
            # Alle posities zijn op dit punt ingevuld; cast voor de type-checker.
            results.append(
                (
                    tuple(cast(int, s) for s in strings),
                    tuple(cast(int, f) for f in frets),
                )
            )
            return
        note_index = order[depth]
        for string_index, fret in candidate_lists[note_index]:
            if string_index in used_strings:
                continue
            strings[note_index] = string_index
            frets[note_index] = fret
            used_strings.add(string_index)
            if _span([f for f in frets if f is not None]) <= options.max_span:
                recurse(depth + 1)
            used_strings.remove(string_index)
            strings[note_index] = None
            frets[note_index] = None

    recurse(0)
    return results


def _local_cost(strings: tuple[int, ...], frets: tuple[int, ...]) -> float:
    span = _span(frets)
    position = _position(frets)
    n_open = sum(1 for f in frets if f == 0)
    n_fretted = len(frets) - n_open
    return 0.6 * span + 0.04 * position + 0.02 * n_fretted - 0.12 * n_open


def fingerings_for_pitches(pitches: list[int], options: FretOptions) -> list[Fingering]:
    """Geldige, speelbare grepen voor een akkoord, gesorteerd op lokale kosten."""
    raw = _enumerate_fingerings(pitches, options)
    if not raw:
        return []

    best: dict[tuple[tuple[int, ...], tuple[int, ...]], Fingering] = {}
    for strings, frets in raw:
        cost = _local_cost(strings, frets)
        fingering = Fingering(strings, frets, _position(frets), cost)
        key = (strings, frets)
        if key not in best or cost < best[key].local_cost:
            best[key] = fingering

    ordered = sorted(best.values(), key=lambda f: (f.local_cost, f.position))
    selected: list[Fingering] = []
    seen_keys: set[tuple[tuple[int, ...], tuple[int, ...]]] = set()

    # Minimaal één greep per handpositie-bucket, daarna de goedkoopste.
    buckets: dict[int, Fingering] = {}
    for fingering in ordered:
        bucket = int(fingering.position // 5)
        buckets.setdefault(bucket, fingering)
    for fingering in buckets.values():
        selected.append(fingering)
        seen_keys.add((fingering.strings, fingering.frets))

    for fingering in ordered:
        if len(selected) >= options.top_k:
            break
        key = (fingering.strings, fingering.frets)
        if key not in seen_keys:
            selected.append(fingering)
            seen_keys.add(key)

    return selected[: options.top_k]


def _transition_cost(previous: Fingering, current: Fingering) -> float:
    shift = abs(current.position - previous.position)
    cost = 0.9 * shift + 0.05 * shift * shift
    if shift > 4:
        cost += 6.0
    if len(previous.strings) == 1 and len(current.strings) == 1 and previous.strings == current.strings:
        cost -= 0.4
    return max(cost, 0.0)


def _greedy_fingering(pitches: list[int], options: FretOptions) -> Fingering | None:
    """Noodoplossing als er geen speelbare greep bestaat: kies per noot de laagste fret."""
    used: set[int] = set()
    strings: list[int] = []
    frets: list[int] = []
    order = sorted(range(len(pitches)), key=lambda i: len(candidates_for_pitch(pitches[i], options)))
    assigned: dict[int, tuple[int, int]] = {}
    for note_index in order:
        choices = sorted(
            candidates_for_pitch(pitches[note_index], options),
            key=lambda c: (c[1] if c[1] > 0 else 0, c[0]),
        )
        choice = next((c for c in choices if c[0] not in used), None)
        if choice is None:
            return None
        assigned[note_index] = choice
        used.add(choice[0])
    for note_index in range(len(pitches)):
        string_index, fret = assigned[note_index]
        strings.append(string_index)
        frets.append(fret)
    return Fingering(tuple(strings), tuple(frets), _position(frets), 10_000.0)


def assign_frets(
    groups: list[EventGroup], options: FretOptions, history: list[HistoryEntry] | None = None
) -> tuple[list[FrettedGroup], list[dict]]:
    """Kiest per event de meest speelbare greep, met minimale positiebeweging."""
    warnings: list[dict] = []
    history = history if history is not None else []
    prepared: list[tuple[EventGroup, list[int], list[float], list[Fingering]]] = []

    for group in groups:
        pitches: list[int] = []
        amplitudes: list[float] = []
        for note in group.notes:
            if candidates_for_pitch(note.midi, options):
                pitches.append(note.midi)
                amplitudes.append(note.amplitude)
            else:
                warnings.append(
                    {
                        "kind": "note-out-of-range",
                        "message": f"Noot {note.midi} valt buiten de gekozen stemming/fretbereik.",
                        "onset_ticks": group.onset_ticks,
                    }
                )
                history.append(
                    HistoryEntry(
                        stage_name="fret",
                        input_candidate_ids=[note.candidate_id],
                        output_candidate_ids=[],
                        action="UNPLAYABLE",
                        reason="outside_fretboard",
                        parameters={
                            "max_fret": options.max_fret,
                            "capo": options.capo,
                            "tuning_midi_low_to_high": list(options.tuning.midi),
                        },
                        original_event_values=note_values(note),
                        resulting_event_values=None,
                    )
                )
        if not pitches:
            continue

        fingerings = fingerings_for_pitches(pitches, options)
        if not fingerings:
            relaxed = FretOptions(
                tuning=options.tuning,
                capo=options.capo,
                max_fret=options.max_fret,
                max_span=options.max_span + 2,
                top_k=options.top_k,
            )
            fingerings = fingerings_for_pitches(pitches, relaxed)
        if not fingerings:
            fallback = _greedy_fingering(pitches, options)
            if fallback is None:
                warnings.append(
                    {
                        "kind": "unplayable-chord",
                        "message": f"Akkoord {pitches} is niet speelbaar op deze stemming.",
                        "onset_ticks": group.onset_ticks,
                    }
                )
                history.append(
                    HistoryEntry(
                        stage_name="fret",
                        input_candidate_ids=list(group.source_candidate_ids or []),
                        output_candidate_ids=[],
                        action="UNPLAYABLE",
                        reason="unplayable_chord",
                        parameters={"max_fret": options.max_fret, "max_span": options.max_span},
                        original_event_values={"pitches": pitches},
                        resulting_event_values=None,
                    )
                )
                continue
            fingerings = [fallback]
            warnings.append(
                {
                    "kind": "unplayable-chord",
                    "message": f"Akkoord {pitches} paste niet binnen de fretspanne; noodgreep gebruikt.",
                    "onset_ticks": group.onset_ticks,
                }
            )
        if any(
            w.get("kind") == "unplayable-chord" and w.get("onset_ticks") == group.onset_ticks
            for w in warnings
        ):
            history.append(
                HistoryEntry(
                    stage_name="fret",
                    input_candidate_ids=list(group.source_candidate_ids or []),
                    output_candidate_ids=list(group.source_candidate_ids or []),
                    action="UNPLAYABLE",
                    reason="unplayable_chord",
                    parameters={"max_fret": options.max_fret, "max_span": options.max_span + 2},
                    original_event_values={"pitches": pitches},
                    resulting_event_values={"fallback": "greedy"},
                )
            )
        prepared.append((group, pitches, amplitudes, fingerings))

    if not prepared:
        return [], warnings

    # Viterbi over de grepen per event.
    costs = [f.local_cost for f in prepared[0][3]]
    backpointers: list[list[int]] = []
    for index in range(1, len(prepared)):
        previous = prepared[index - 1][3]
        current = prepared[index][3]
        new_costs: list[float] = []
        pointers: list[int] = []
        for current_fingering in current:
            best_cost = float("inf")
            best_prev = 0
            for prev_index, previous_fingering in enumerate(previous):
                cost = costs[prev_index] + _transition_cost(previous_fingering, current_fingering)
                if cost < best_cost:
                    best_cost = cost
                    best_prev = prev_index
            new_costs.append(best_cost + current_fingering.local_cost)
            pointers.append(best_prev)
        costs = new_costs
        backpointers.append(pointers)

    chosen: list[int] = [min(range(len(costs)), key=costs.__getitem__)]
    for pointers in reversed(backpointers):
        chosen.append(pointers[chosen[-1]])
    chosen.reverse()

    result: list[FrettedGroup] = []
    for (group, pitches, amplitudes, fingerings), fingering_index in zip(prepared, chosen, strict=True):
        fingering = fingerings[fingering_index]
        notes: list[Note] = []
        for midi, amplitude, string_index, fret in zip(
            pitches, amplitudes, fingering.strings, fingering.frets, strict=True
        ):
            notes.append(
                Note(
                    string=int(string_index),
                    fret=int(fret),
                    midi=int(midi),
                    velocity=max(0.05, min(1.0, float(amplitude))),
                    confidence=max(0.0, min(1.0, float(amplitude))),
                )
            )
        notes.sort(key=lambda n: n.string)
        result.append(FrettedGroup(onset_ticks=group.onset_ticks, dur_ticks=group.dur_ticks, notes=notes))
    return result, warnings
