"""Stemmingen: presets, parser en hulpfuncties voor nootnamen."""

from __future__ import annotations

import re
from dataclasses import dataclass

from auritab.errors import AuritabError

_PITCH_CLASS = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
}

_SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

_NOTE_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d)$")


@dataclass(frozen=True)
class Tuning:
    """Een gitaarstemming, laag naar hoog (MIDI-nummers)."""

    name: str
    midi: tuple[int, ...]

    @property
    def n_strings(self) -> int:
        return len(self.midi)

    def high_first(self) -> tuple[int, ...]:
        """MIDI per snaar met de hoogste snaar eerst (tablijn 1 bovenaan)."""
        return tuple(reversed(self.midi))

    def note_names(self) -> list[str]:
        return [midi_to_name(m) for m in self.midi]


# Presets: laag -> hoog.
PRESETS: dict[str, Tuning] = {
    "eadgbe": Tuning("Standard E", (40, 45, 50, 55, 59, 64)),
    "standard": Tuning("Standard E", (40, 45, 50, 55, 59, 64)),
    "dropd": Tuning("Drop D", (38, 45, 50, 55, 59, 64)),
    "eb": Tuning("Eb standard", (39, 44, 49, 54, 58, 63)),
    "halfstepdown": Tuning("Eb standard", (39, 44, 49, 54, 58, 63)),
    "dstandard": Tuning("D standard", (38, 43, 48, 53, 57, 62)),
    "dropc": Tuning("Drop C", (36, 43, 48, 53, 57, 62)),
    "openg": Tuning("Open G", (38, 43, 50, 55, 59, 62)),
    "opend": Tuning("Open D", (38, 45, 50, 54, 57, 62)),
    "dadgad": Tuning("DADGAD", (38, 45, 50, 55, 57, 62)),
}


def parse_note(value: str) -> int:
    """Parseert 'E2', 'F#3', 'Bb4' naar een MIDI-nummer."""
    match = _NOTE_RE.match(value.strip())
    if not match:
        raise AuritabError("E_TUNING", f"Ongeldige noot: {value!r} (verwacht bijv. 'E2').")
    letter, accidental, octave = match.groups()
    pitch = _PITCH_CLASS[letter.upper() + accidental.upper()]
    return 12 * (int(octave) + 1) + pitch


def midi_to_name(midi: int) -> str:
    """MIDI -> nootnaam met kruisjes (C4 = 60)."""
    midi = int(midi)
    return f"{_SHARP_NAMES[midi % 12]}{midi // 12 - 1}"


def parse_tuning(value: str) -> Tuning:
    """Parseert een presetnaam of een kommagescheiden lijst, bijv. 'E2,A2,D3,G3,B3,E4'."""
    key = value.strip().lower().replace(" ", "")
    if key in PRESETS:
        return PRESETS[key]

    if "," in key:
        parts = [p for p in key.split(",") if p]
        if not 4 <= len(parts) <= 8:
            raise AuritabError(
                "E_TUNING",
                f"Een stemming heeft 4 tot 8 snaren, kreeg er {len(parts)}.",
            )
        midi = tuple(parse_note(p) for p in parts)
        if len(set(midi)) != len(midi):
            raise AuritabError("E_TUNING", "Dubbele snaren in de stemming.")
        if list(midi) != sorted(midi):
            if list(midi) == sorted(midi, reverse=True):
                midi = tuple(reversed(midi))
            else:
                raise AuritabError(
                    "E_TUNING", "Geef de snaren in oplopende volgorde (laag naar hoog)."
                )
        return Tuning("Custom", midi)

    known = ", ".join(sorted(PRESETS))
    raise AuritabError(
        "E_TUNING",
        f"Onbekende stemming {value!r}. Gebruik een preset ({known}) of 'E2,A2,D3,G3,B3,E4'.",
    )
