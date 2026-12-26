#!/usr/bin/env python
"""
Filter Auritab-output: extraheer ONLY de eerste 4 maten (maat 1 t/m 4).
Gebruik na of naast filter_melody.py om de opening van het stuk te analyseren.
"""

import json, sys
from pathlib import Path

# Standaard pad naar het gefilterde outputbestand van vorige script
DEFAULT_FILTERED_PATH = (
    r"C:\Users\Marco\AppData\Local\Temp\opencode\auritab-rosenberg\out\welcome.atab_melody_filtered.json"
)


def load_melody(path: Path) -> dict:
    """Laad de gefilterde melodieregel JSON."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def extract_first_four_measures(melody_data: dict) -> tuple[list[dict], dict[int, list[dict]]]:
    """
    Haal alleen de noten op uit de eerste 4 maten (indices 0, 1, 2, 3).
    Returnt een flatte lijst van noten en een dict per maat.
    """
    notes = melody_data.get("melody_notes", [])
    
    # Filter: alleen noten waarvan de maat-index 0, 1, 2 of 3 is
    first_four = [n for n in notes if n.get("measure") in [0, 1, 2, 3]]
    
    # Sorteer op maat, dan onset
    first_four.sort(key=lambda n: (n.get("measure", 999), n.get("onset_s", 999)))
    
    # Groepeer per maat voor duidelijke output
    measures: dict[int, list[dict]] = {}
    for n in first_four:
        m = n.get("measure", 0)
        if m not in measures:
            measures[m] = []
        measures[m].append(n)
    
    # Zorg dat alle 4 maten aanwezig zijn (lege maten toevoegen als nodig)
    for m in range(4):
        if m not in measures:
            measures[m] = []
    
    return first_four, measures


def format_output(first_four: list[dict], measures: dict[int, list[dict]]) -> str:
    """Maak een leesbare tekstoutput van de eerste 4 maten."""
    lines = []
    lines.append("=" * 60)
    lines.append("AURITAB: EERSTE 4 MAATEN (MELODIEREGEL)")
    lines.append("=" * 60)
    lines.append("")
    
    totaal_noten = len(first_four)
    lines.append(f"Totaal noten in eerste 4 maten: {totaal_noten}")
    lines.append("")
    
    for m in range(4):
        m_notes = measures.get(m, [])
        lines.append(f"--- MAAT {m+1} (index {m}) ---")
        if m_notes:
            lines.append(f"  Eerste noot: onset={m_notes[0]['onset_s']:.2f}s")
            lines.append(f"  Laatste noot: onset={m_notes[-1]['onset_s']:.2f}s")
            lines.append(f"  Aantal noten: {len(m_notes)}")
            # Toon elke noot kort
            for n in m_notes:
                onset = n.get("onset_s", 0)
                offset = n.get("offset_s", onset + n.get("duration_s", 0))
                lines.append(
                    f"    • midi={n['midi']} string={n['string']} fret={n['fret']} "
                    f"onset={onset:.2f}s offset={offset:.2f}s "
                    f"dur={n.get('duration_s', 0):.2f}s conf={round(n.get('confidence', 0), 2):.2f}"
                )
        else:
            lines.append("  Geen noten in deze maat")
        lines.append("")
    
    # Samenvatting per maat
    lines.append(" SAMENVATTING PER MAAT:")
    for m in range(4):
        m_notes = measures.get(m, [])
        unique_strings = set(n["string"] for n in m_notes)
        unique_frets = set(n["fret"] for n in m_notes)
        unique_midis = set(n["midi"] for n in m_notes)
        lines.append(
            f"  Maat {m+1}: {len(m_notes)} noten, "
            f"snaren: {sorted(unique_strings)}, "
            f"frets: {sorted(unique_frets)}, "
            f"MIDI's: {sorted(unique_midis)}"
        )
    
    lines.append("")
    lines.append("=" * 60)
    return "\n".join(lines)


def compare_with_reference(first_four: list[dict], reference_csv_path: Path | None = None) -> str:
    """
    Optionele compare met een referentie-CSV bestand.
    De CSV moet kolommen hebben: midi,string,fret,onset_s,offset_s,confidence,duration_s
    """
    if reference_csv_path is None or not reference_csv_path.exists():
        return ""
    
    import csv
    ref_notes = []
    try:
        with open(reference_csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ref_notes.append({
                    "midi": int(row["midi"]),
                    "string": int(row["string"]),
                    "fret": int(row["fret"]),
                    "onset_s": float(row["onset_s"]),
                    "offset_s": float(row["offset_s"]),
                    "confidence": float(row.get("confidence", 1.0)),
                    "duration_s": float(row.get("duration_s", 0)),
                })
    except Exception as e:
        return f"\n[Fout bij lezen referentie-CSV: {e}]\n"
    
    # Eenvoudige matching: gevonden noten uit dezelfde maat met dezelfde pitch
    matches = 0
    misses = 0
    
    for rf in ref_notes:
        # Zoek matching in Auritab-output (dezelfde maat, gleiche midi, string, fret)
        found = False
        for af in first_four:
            if (af["midi"] == rf["midi"] and 
                af["string"] == rf["string"] and 
                af["fret"] == rf["fret"] and
                abs(af["onset_s"] - rf["onset_s"]) < 0.5):  # binnen 0.5s tolerantie
                found = True
                break
        if found:
            matches += 1
        else:
            misses += 1
    
    total = matches + misses
    accuracy = f"{100 * matches / total:.1f}%" if total > 0 else "0%"
    
    return f"""
[REFERENTIE COMPARISIE]
  Matches: {matches}
  Mis:     {misses}
  Accurate: {accuracy}
  
  [Details]
  - Elke noot uit jouw referentie-CSV wordt vergeleken met de eerste 4 maten van Auritab.
  - Een 'match' betekent: dezelfde pit (midi), dezelfde snaar en hetzelfde fret,
    en de onset-tijd ligt binnen 0.5 seconde.
  - 'Mis' kan betekenen: de noot staat op een andere maat, andere fret, of 
    Auritab hoort er een andere noot bij (bijv. basgitaar).
"""


def main():
    args = sys.argv[1:]
    
    # Pad naar gefilterd bestand (standaard of via argument)
    filtered_path = DEFAULT_FILTERED_PATH
    if len(args) >= 1:
        filtered_path = Path(args[0])
    
    # Optioneel: pad naar referentie CSV
    ref_csv = Path(args[1]) if len(args) >= 2 else None
    
    if not Path(filtered_path).exists():
        print(f"Bestand niet gevonden: {filtered_path}")
        print(f"Draai eerst: python filter_melody.py")
        sys.exit(1)
    
    # Laad en extraheer
    melody_data = load_melody(filtered_path)
    first_four, measures = extract_first_four_measures(melody_data)
    
    # Toon output
    print(format_output(first_four, measures))
    
    # Optionele referentie vergelijking
    if ref_csv:
        print(compare_with_reference(first_four, ref_csv))
    
    # Sla op als JSON voor verdere verwerking
    output_path = Path(filtered_path).parent / "first_four_measures.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({
            "first_four_notes": first_four,
            "measures": measures,
            "source_filtered": str(filtered_path),
        }, f, indent=2, ensure_ascii=False)
    print(f"\nGeserveerd naar: {output_path}")


if __name__ == "__main__":
    main()