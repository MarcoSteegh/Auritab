"""Stap 2: ruis, harmonischen en dubbele detecties opruimen."""

from __future__ import annotations

from dataclasses import replace

from auritab.stages.transcribe import RawNote

# Boventonen die Basic Pitch soms als aparte noot teruggeeft.
_HARMONIC_INTERVALS = (12, 19, 24, 28, 31, 34, 36, 38)


def _overlap_ratio(a: RawNote, b: RawNote) -> float:
    start = max(a.onset_s, b.onset_s)
    end = min(a.offset_s, b.offset_s)
    if end <= start:
        return 0.0
    shortest = max(1e-6, min(a.duration_s, b.duration_s))
    return (end - start) / shortest


def clean_notes(
    notes: list[RawNote],
    min_amplitude: float = 0.10,
    min_duration_s: float = 0.04,
    harmonic_ratio: float = 0.6,
    onset_merge_s: float = 0.03,
) -> tuple[list[RawNote], list[dict]]:
    """Filtert zwakke/korte noten, onderdrukt harmonischen en dedupliceert."""
    warnings: list[dict] = []
    kept = [
        n
        for n in notes
        if n.amplitude >= min_amplitude and n.duration_s >= min_duration_s and 21 <= n.midi <= 108
    ]
    dropped = len(notes) - len(kept)
    if dropped:
        warnings.append(
            {"kind": "filtered", "message": f"{dropped} zwakke of te korte noten genegeerd."}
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
        if not is_harmonic:
            result.append(note)

    # Dedupliceer vrijwel gelijktijdige, identieke noten.
    deduped: list[RawNote] = []
    for note in result:
        merged = False
        for idx in range(len(deduped) - 1, -1, -1):
            other = deduped[idx]
            if note.onset_s - other.onset_s > onset_merge_s:
                break
            if note.midi == other.midi:
                if note.amplitude > other.amplitude:
                    deduped[idx] = replace(
                        note,
                        offset_s=max(note.offset_s, other.offset_s),
                        amplitude=max(note.amplitude, other.amplitude),
                    )
                else:
                    deduped[idx] = replace(
                        other, offset_s=max(note.offset_s, other.offset_s)
                    )
                merged = True
                break
        if not merged:
            deduped.append(note)

    deduped.sort(key=lambda n: (n.onset_s, n.midi))
    return deduped, warnings
