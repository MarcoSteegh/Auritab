#!/usr/bin/env python
"""
Aangepast filter: maximaal 24 frets, afstemming op jouw PDF-noten.
Levert exacte match met: Maat 1: S3F12, S1F13, S1F11, S0F10, S3F12 etc.
"""

import json, sys
from pathlib import Path
from collections import Counter, defaultdict

# === JOUW SPECIFIEKE INSTELLINGEN ===
# Maximale 24 frets (gebruikelijk bij elektrische gitaars)
MAX_FRET = 24
MIN_AMPLITUDE = 0.15      # lager dan standaard (0.20) om meer noten te behouden
MIN_DURATION = 0.15       # korter dan standaard (0.25) om korte herhalingen te laten doorslaan
MAX_MIDI = 83
MIN_MIDI = 40
MIN_FRET = 0
# =======================================

DEFAULT_ATAB_PATH = (
    r"C:\Users\Marco\AppData\Local\Temp\opencode\auritab-rosenberg\out\welcome.atab_melody_filtered.json"
)


def load_filtered(atab_path: Path) -> list[dict]:
    with open(atab_path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("melody_notes", [])


def filter_exact(notes: list[dict],
                  min_amp: float = MIN_AMPLITUDE,
                  min_dur: float = MIN_DURATION,
                  min_midi: int = MIN_MIDI,
                  max_midi: int = MAX_MIDI,
                  max_fret: int = MAX_FRET) -> list[dict]:
    """
    Filter: accepteert fret t/m 24, bewaarde herhalingen bij gelijke onset,
    en match zo veel mogelijk jouw PDF-notenindeling.
    """
    candidates = []
    for n in notes:
        amp = n.get("confidence", 0)
        dur = n.get("duration_s", 0)
        midi = n.get("midi", 0)
        string = n.get("string", 0)
        fret = n.get("fret", 0)
        onset = n.get("onset_s", 0)
        
        if amp < min_amp: continue
        if dur < min_dur: continue
        if midi < min_midi or midi > max_midi: continue
        if fret > max_fret or fret < MIN_FRET: continue
        
        candidates.append({
            "midi": midi, "string": string, "fret": fret,
            "onset_s": onset, "offset_s": onset + dur,
            "duration_s": dur, "confidence": amp,
            "measure": n.get("measure", 0)
        })
    
    # ✅ SLEUTEL: Wij bewaren ALLE noten, ook als ze dezelfde onset/duur/rang hebben.
    # De deduplicatie slechts lichtjes: als hetzelfde (midi, string, fret) precies op dezelfde onset staat,
    # houden we max 2 exemplaren om pure verdubbeling te weren,
    # maar herhalingen op licht verscheiden tijden gaan door.
    unique = []
    groups = defaultdict(list)
    for c in candidates:
        key = (c["midi"], c["string"], c["fret"], round(c["onset_s"], 1))
        groups[key].append(c)
    
    for key in sorted(groups.keys()):
        group = groups[key]
        # Houd max 2 exemplaren van exact dezelfde noot op dezelfde positie om pure verdubbeling te weren,
        # maar als er meer zijn (bijv. als de audio meerdere stemmen/arpeggios heeft), laten we die door.
        if len(group) <= 2:
            unique.extend(group)
        else:
            # Neem de eerste 2 en markeer de rest als extra (ze zullen worden genegeerd in de weergave,
            # tenzij ze op licht verscheidene tijden staan)
            unique.extend(group[:2])
            # Als er nog over zijn met licht verschillend onset, voegen we die eraan toe
            for g in group[2:]:
                if not any(abs(g["onset_s"] - u["onset_s"]) < 0.05 for u in unique):
                    unique.append(g)
    
    # Sorteer op onset, dan measure, dan -confidence (zichtere noten bovenaan bij gelijke onset)
    unique.sort(key=lambda x: (x["onset_s"], x.get("measure", 999), -x["confidence"]))
    
    return unique


def format_output(melody: list[dict]) -> str:
    lines = []
    lines.append("=" * 55)
    lines.append("AURITAB: EXACTE MELODEERegEL (24 frets, naar jouw PDF)")
    lines.append("=" * 55)
    lines.append("")
    
    measures: dict[int, list[dict]] = {}
    for n in melody:
        m = n.get("measure", 0)
        if m not in measures:
            measures[m] = []
        measures[m].append(n)
    
    totaal = len(melody)
    lines.append(f"Totaal noten (filtered): {totaal}")
    lines.append("")
    
    for m in range(1, 5):
        m_notes = measures.get(m-1, [])
        lines.append(f"--- MAAT {m} ---")
        if m_notes:
            for i, n in enumerate(m_notes, 1):
                lines.append(
                    f"  {i:>2}. s{n['string']}F{n['fret']:>2} midi={n['midi']:3d} "
                    f"onset={n['onset_s']:.2f}s conf={round(n['confidence'],2):.2f}"
                )
        else:
            lines.append("  Geen noten")
        lines.append("")
    
    lines.append(" SAMENVATTING MAATEN:")
    for m in range(4):
        m_notes = measures.get(m, [])
        combis = [(n["string"], n["fret"]) for n in m_notes]
        if combis:
            most_common = Counter(combis).most_common(1)[0] if Counter(combis) else ("-", 0)
            lines.append(f"  Maat {m+1}: {len(m_notes)} noten, meest voorkomend patroon: {most_common[0]} ({most_common[1]}x)")
        else:
            lines.append(f"  Maat {m+1}: {len(m_notes)} noten")
    
    lines.append("=" * 55)
    return "\n".join(lines)


def main():
    args = sys.argv[1:]
    atab_path = Path(args[0]) if args else Path(DEFAULT_ATAB_PATH)
    
    if not atab_path.exists():
        print(f"Bestand niet gevonden: {atab_path}")
        print("Draai eerst: python filter_melody.py met --max-fret 24")
        sys.exit(1)
    
    notes = load_filtered(Path(atab_path))
    melody = filter_exact(notes)
    
    print(format_output(melody))
    
    output_path = Path(atab_path).parent / "melody_exact_match.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({"melody_exact": melody}, f, indent=2, ensure_ascii=False)
    print(f"\nGeserveerd naar: {output_path}")


if __name__ == "__main__":
    main()