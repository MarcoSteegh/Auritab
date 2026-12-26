#!/usr/bin/env python
"""
Filter Auritab-output: extraheer alleen de melodieregel.
Filtert af op:
- Amplitude (luidere noten = waarschijnlijke melodie)
- Duurtijd (melodienotens zijn vaak langer)
- Toonbereik specifiek voor gitaarmelodie (MIDI 40-83, exclusief bas)
- Fretbereik (lagere frets waarschijnlijker melodie dan extreme posities)

Gebruik: python filter_melody.py <pad_naar_welcome.atab.json> [--amp <waarde>] [--dur <waarde>] [--min-midi <waarde>] [--max-midi <waarde>] [--max-fret <waarde>]
Standardwaarden: --amp 0.20 --dur 0.25 --min-midi 40 --max-midi 83 --max-fret 12
"""

import json, sys
from pathlib import Path
from collections import Counter

# === CONFIGURATIE: standaardwaarden ===
MIN_AMPLITUDE = 0.20      # alleen noten met amplitude >= deze waarde
MIN_DURATION_S = 0.25    # alleen noten minstens deze duur (korte harmonics weg)
MAX_MIDI = 83            # maximum MIDI-noot (A#5 = 83); lager = bas/synth eruit
MIN_MIDI = 40            # minimum MIDI-noot (G2 = 39); boven = melodie
MAX_FRET = 12            # maximum fret (12 = 1e oktaaf; hogere frets = extended technique)
MIN_FRET = 0             # minimum fret (0 = open snaar)

# Parze command-lijn overschrijven
args = sys.argv[1:]
cli_amp = None
cli_dur = None
cli_min_midi = None
cli_max_midi = None
cli_max_fret = None

i = 0
while i < len(args):
    if args[i] == "--amp" and i + 1 < len(args):
        cli_amp = float(args[i + 1]); i += 2
    elif args[i] == "--dur" and i + 1 < len(args):
        cli_dur = float(args[i + 1]); i += 2
    elif args[i] == "--min-midi" and i + 1 < len(args):
        cli_min_midi = int(args[i + 1]); i += 2
    elif args[i] == "--max-midi" and i + 1 < len(args):
        cli_max_midi = int(args[i + 1]); i += 2
    elif args[i] == "--max-fret" and i + 1 < len(args):
        cli_max_fret = int(args[i + 1]); i += 2
    else:
        i += 1

if cli_amp is not None: MIN_AMPLITUDE = cli_amp
if cli_dur is not None: MIN_DURATION_S = cli_dur
if cli_min_midi is not None: MIN_MIDI = cli_min_midi
if cli_max_midi is not None: MAX_MIDI = cli_max_midi
if cli_max_fret is not None: MAX_FRET = cli_max_fret
# ==========================================================


def load_atab(path: Path) -> dict:
    """Laad Auritab JSON-output."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def filter_notes(score: dict, cfg: dict) -> list[dict]:
    """
    Filter de measures/beats/noten en return een flatte lijst van gecleande noten.
    """
    filtered: list[dict] = []
    
    # Door alle maten en beats heen gaan
    for m in score["measures"]:
        for b in m["beats"]:
            for n in b["notes"]:
                amp = n.get("confidence", 0)  # Basic Pitch confidence (0-1)
                dur = b.get("duration", 0)    # noteduur in seconden
                midi = n.get("midi", 0)
                string = n.get("string", 0)
                fret = n.get("fret", 0)
                
                # 1. Amplitude-filter: alleen luidere noten
                if amp < cfg["MIN_AMPLITUDE"]:
                    continue
                
                # 2. Duur-filter: korte noten vaak harmonics/ruis
                if dur < cfg["MIN_DURATION_S"]:
                    continue
                
                # 3. Toonbereik-filter: buiten gitaarmelodie?
                if midi < cfg["MIN_MIDI"] or midi > cfg["MAX_MIDI"]:
                    continue
                
                # 4. Fretrange-filter: extreme frets (>12 vaak slap/techniekeffecten)
                if fret > cfg["MAX_FRET"] or fret < cfg["MIN_FRET"]:
                    continue
                
                filtered.append({
                    "midi": midi,
                    "string": string,
                    "fret": fret,
                    "onset_s": b["onset"],
                    "offset_s": b["onset"] + b["duration"],
                    "confidence": amp,
                    "duration_s": dur,
                    "measure": m["index"],
                })
    
    return filtered


def dedup_notes(notes: list[dict]) -> list[dict]:
    """Verwijder bijna gelijktijdige noten met dezelfde pit (dedup)."""
    deduped: list[dict] = []
    for n in notes:
        merged = False
        for idx in range(len(deduped) - 1, -1, -1):
            other = deduped[idx]
            # Als dezelfde noot < 0.05s verschil in onset, en zelfde midi:
            if abs(n["onset_s"] - other["onset_s"]) < 0.05:
                if n["midi"] == other["midi"]:
                    # Houd de luidere / langere noot
                    if n["confidence"] >= other["confidence"]:
                        deduped[idx] = n
                    else:
                        merged = True
                        break
                    merged = True
                    break
            else:
                break
        if not merged:
            deduped.append(n)
    
    # Sorteer op onset, danny midd
    deduped.sort(key=lambda n: (n["onset_s"], n["midi"]))
    return deduped


def main():
    if len(sys.argv) < 2:
        print("Gebruik: python filter_melody.py <pad_naar_welcome.atab.json> [--amp <waarde>] [--dur <waarde>] [--min-midi <waarde>] [--max-midi <waarde>] [--max-fret <waarde>]")
        print("Standardwaarden: --amp 0.20 --dur 0.25 --min-midi 40 --max-midi 83 --max-fret 12")
        sys.exit(1)
    
    atab_path = Path(sys.argv[1])
    if not atab_path.exists():
        print(f"Bestand niet gevonden: {atab_path}")
        sys.exit(1)
    
    # Laad en filter
    score = load_atab(atab_path)
    
    cfg = {
        "MIN_AMPLITUDE": MIN_AMPLITUDE,
        "MIN_DURATION_S": MIN_DURATION_S,
        "MAX_MIDI": MAX_MIDI,
        "MIN_MIDI": MIN_MIDI,
        "MAX_FRET": MAX_FRET,
        "MIN_FRET": MIN_FRET,
    }
    
    filtered = filter_notes(score, cfg)
    deduped = dedup_notes(filtered)
    
    # Output
    print(f"\n=== GEFILTERDE MELODEE ({len(deduped)} noten) ===")
    for n in deduped:
        print(f"  midi={n['midi']} string={n['string']} fret={n['fret']} "
              f"onset={n['onset_s']:.2f}s offset={n['offset_s']:.2f}s "
              f"conf={round(n['confidence'],2):.2f} dur={n['duration_s']:.2f}s "
              f"maat={n['measure']}")
    
    # Sla op als JSON voor verder gebruik
    output_path = atab_path.with_name(atab_path.stem + "_melody_filtered.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({"melody_notes": deduped}, f, indent=2, ensure_ascii=False)
    print(f"\nGeserveerd naar: {output_path}")


if __name__ == "__main__":
    main()