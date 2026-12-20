"""Event-order ASCII TAB preview without invented rhythmic information."""

from __future__ import annotations

from auritab.reference.models import ReferenceEvent, ReferencePart, ReferenceScore

DEFAULT_STRING_LABELS = ("e", "B", "G", "D", "A", "E")


def _string_labels(score: ReferenceScore, n_strings: int) -> list[str]:
    """Labels van hoge naar lage snaar (string 0 eerst)."""
    tuning = list(score.tuning or [])
    if len(tuning) >= n_strings:
        # tuning staat laag -> hoog; de hoogste snaar is string 0.
        return [name[:1] for name in reversed(tuning[-n_strings:])]
    labels: list[str] = list(DEFAULT_STRING_LABELS[:n_strings])
    return labels or [str(index) for index in range(n_strings)]


def _event_cells(event: ReferenceEvent, n_strings: int) -> tuple[dict[int, str], list[str]]:
    """Snaar -> frettekst, plus markeringen voor noten zonder geldige snaar."""
    cells: dict[int, str] = {}
    unknown: list[str] = []
    for note in event.notes:
        text = "?" if note.fret is None else str(note.fret)
        if note.string is None or not 0 <= note.string < n_strings:
            unknown.append(f"midi {note.midi_pitch} fret {text}")
            continue
        cells[note.string] = f"{cells[note.string]}/{text}" if note.string in cells else text
    return cells, unknown


def _system_lines(
    events: list[ReferenceEvent],
    *,
    labels: list[str],
    measure_before: int | None,
) -> tuple[list[str], int | None]:
    """Render één systeem; geeft regels en de laatst bekende measure terug."""
    n_strings = len(labels)
    prepared: list[tuple[dict[int, str], int | None]] = []
    unknown_strings: list[str] = []
    last_measure = measure_before
    for event in events:
        measure = event.measure_index
        cells, unknown = _event_cells(event, n_strings)
        unknown_strings.extend(unknown)
        bar = measure is not None and last_measure is not None and measure != last_measure
        prepared.append((cells, measure if bar else None))
        if measure is not None:
            last_measure = measure

    width = max([3] + [len(text) + 2 for cells, _ in prepared for text in cells.values() if text])
    lines = [f"{label}|" for label in labels[:n_strings]]
    for cells, bar_measure in prepared:
        if bar_measure is not None:
            for index in range(n_strings):
                lines[index] += "|"
        for string in range(n_strings):
            text = cells.get(string, "")
            lines[string] += text.center(width, "-")
    for index in range(n_strings):
        lines[index] += "|"
    for text in unknown_strings:
        lines.append(f"# ?: {text} (unknown string)")
    return lines, last_measure


def render_part_ascii(
    score: ReferenceScore,
    part: ReferencePart,
    *,
    events_per_line: int = 8,
) -> list[str]:
    if events_per_line < 1:
        raise ValueError("events_per_line must be at least 1")
    n_strings = len(score.tuning) or len(DEFAULT_STRING_LABELS)
    labels = _string_labels(score, n_strings)
    status = "" if score.validation_status == "verified" else f" ({score.validation_status})"
    lines = [f"# {part.id} [{part.role}]{status} - event-order preview, no rhythmic information"]
    last_measure = None
    for start in range(0, len(part.events), events_per_line):
        system = part.events[start : start + events_per_line]
        if start:
            lines.append("")
        system_lines, last_measure = _system_lines(system, labels=labels, measure_before=last_measure)
        lines.extend(system_lines)
    if not part.events:
        lines.append("# (no events)")
    return lines


def render_ascii(
    score: ReferenceScore,
    *,
    part: str | None = None,
    events_per_line: int = 8,
) -> str:
    parts = [
        candidate
        for candidate in score.parts
        if part is None or candidate.id == part or candidate.role == part
    ]
    if not parts:
        raise ValueError(f"Reference does not contain part {part!r}.")
    lines: list[str] = []
    for index, candidate in enumerate(parts):
        if index:
            lines.append("")
        lines.extend(render_part_ascii(score, candidate, events_per_line=events_per_line))
    return "\n".join(lines) + "\n"
