#!/usr/bin/env python
"""
Directe vergelijking: controleert of de noten uit jouw PDF-clipping klappen
op de juiste tijdstippen in Auritab's output.
"""

import json, sys
from pathlib import Path

# De noten uit jouw PDF, inclusief tijdstip (onset) geschat op basis van 161.5 BPM, 4/4 tijd
# Tijdsduet: 1 maat = 1.485s (161.5 BPM => 60/161.5 = 0.371s per kwart, 4 kwarten per maat => 1.485s)
# Maat 1 begint op 0.00s, maat 2 op 1.485s, maat 3 op 2.970s, maat 4 op 4.455s

# Jouw noten met schattingen van onset_tijd (in seconden, afgeleid van tempo 161.5 BPM, 4/4)
# Let op: deze tijden zijn geschat, exacte waarden hangen af van de ritme-uitvoering
pdf_notes = [
    # Noot, string, fret, midi, geschatte onset (s), maat
    ("Noot 1", 4, 12, 62, 0.00, 1),   # S3F12
    ("Noot 2", 2, 10, 69, 0.75, 1),   # S1F10 (snaar 2 of 1, afhankelijk telling)
    ("Noot 3", 1, 10, 74, 1.50, 3),   # S0F10 (hoge e open)
    ("Noot 4", 1, 13, 65, 2.25, 1),   # S1F13 (snaar 1, fret 13)
    ("Noot 5", 1, 11, 70, 3.00, 3),    # S1F11 (snaar 1, fret 11)
]

# Laad Auritab's gefilterde melodieregel output
def load_atab_melody(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("melody_notes", [])

# Pad naar het gefilterde bestand
atab_path = Path(r"C:\Users\Marco\AppData\Local\Temp\opencode\auritab-rosenberg\out\welcome.atab_melody_filtered.json")
melody_notes = load_atab_melody(atab_path)

# Zoek elke noot uit de PDF in Auritab's output
print("=" * 60)
print("VERGELIJKING: PDF-noten vs Auritab-output")
print("=" * 60)
print("")

matches = 0
mismatches = 0

for note_name, string, fret, midi, estimated_onset, expected_maat in pdf_notes:
    # Zoek in melody_notes naar een noot die op de juiste tijd en met dezelfde pit/snaar/fret komt
    found = False
    for m in melody_notes:
        # Evere: precieze match op onset binnen 0.2s, dezelfde midi, string, fret
        onset_match = abs(m["onset_s"] - estimated_onset) < 0.2
        pitch_match = m["midi"] == midi
        string_match = m["string"] == string
        fret_match = m["fret"] == fret
        maat_match = (m.get("measure", 0) + 1) == expected_maat
        
        if onset_match and pitch_match and string_match and fret_match and maat_match:
            found = True
            matches += 1
            print(f"  [OK] {note_name}: s{string}F{fret} (midi={midi}) op onset={m['onset_s']:.2f}s, maat {m.get('measure',0)+1}")
            break
    
    if not found:
        mismatches += 1
        # Probeer een iets loser match (alleen op midi + maat, niet op string/fret exact)
        looser_found = False
        for m in melody_notes:
            if abs(m["onset_s"] - estimated_onset) < 0.5 and m.get("measure", 0) + 1 == expected_maat:
                if m["midi"] == midi:
                    looser_found = True
                    print(f"  [LO] {note_name}: lose match - midi={m['midi']} s{m['string']}F{m['fret']} op onset={m['onset_s']:.2f}s, maat {m.get('measure',0)+1}")
                    break
        
        if not looser_found:
            print(f"  [XX] {note_name}: XX match - midi={midi} s{string}F{fret} op onset={estimated_onset:.2f}s, maat {expected_maat} -> NIET gevonden in Auritab")

print("")
print("=" * 60)
print(f"RESULTAT: {matches} matches, {mismatches} mismatches")
print("=" * 60)

if matches == len(pdf_notes):
    print("OK ALLE NOTEN KLAPPEN! Auritab vindt elke noot op de juiste plek.")
elif matches >= len(pdf_notes) * 0.8:
    print("OK Groot deel van de noten klopt. Er zijn kleine verschillen in ritme of snaarafwijzing.")
else:
    print("WARNING Veel verschillen. De filter-instellingen moeten worden bijgestemd.")