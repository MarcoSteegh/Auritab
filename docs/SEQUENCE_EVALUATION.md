# Sequence-evaluatie

`auritab eval --mode sequence` vergelijkt de volgorde van events met een referentie
**zonder absolute timing te gebruiken**. Het resultaat is een globale alignment
(Needleman-Wunsch/Levenshtein met eenheidskosten), geen timing-accuracy.

```powershell
auritab eval --mode sequence `
    --reference .\reference.json `
    --predicted .\predictions.json `
    --part lead `
    --output .\sequence_report.json
```

De referentie is een `ReferenceScore` in `auritab.reference/1`; de predictie mag een
JSON-lijst, een object met `events`/`notes`/`raw_notes`, of een CSV zijn. Chord-events
met een `notes`-lijst werken zonder `onset_s`; timing wordt in deze modus genegeerd.

Opties: `--part` (part-id of rol), `--compare-fingering` (vergelijkt ook snaar/fret),
`--weighted-alignment` (extra diagnostische metric), `--ensemble` (extra waarschuwing).

## Alignmentrapport

```
REF: 57 60 62 64 67 69 72
PRD: 57 60 -- 64 67 70 72
RES: OK OK FN OK OK SE OK
```

Resultaatcodes:

| Code | Betekenis |
|---|---|
| `OK` | exacte match |
| `FN` | referentie-event ontbreekt (deletion) |
| `FP` | extra predictie-event (insertion) |
| `OCT` |zelfde richting maar octaaffout (veelvoud van 12) |
| `SE` | semitone error (andere pitch, geen octaaf) |
| `SUB` | polyfoon event met afwijkende pitchset |
| `FING` | zelfde pitch, andere snaar/fret (alleen met `--compare-fingering`) |

Akkoorden worden als `60+64` weergegeven. Gelijktijdige noten worden gesorteerd op
`(pitch, string, fret)`, zodat de interne volgorde in de bron geen invloed heeft.

## Metrics

| Metric | Eenheid |
|---|---|
| `reference_note_count`, `predicted_note_count` | noten |
| `exact_matches` | noten |
| `insertions`, `deletions`, `substitutions` | events |
| `octave_errors`, `semitone_errors` | events |
| `edit_distance` | events (eenheidskosten) |
| `normalized_edit_similarity` | ratio |
| `longest_correct_run` | noten |
| `exact_string_matches`, `exact_fret_matches`, `exact_joint_matches` | events (alleen zonder `pitch_only`) |
| `reference_event_count`, `predicted_event_count` | events |

De gemengde eenheden zijn bewust: `exact_matches` telt noten (een akkoord van drie noten levert drie matches), terwijl insert/delete/substitute op eventniveau werken.

### Normalized edit similarity

```
normalized_edit_similarity = 1 - edit_distance / max(reference_event_count, predicted_event_count)
```

Bij twee lege sequenties is de uitkomst expliciet `1.0`; is één kant leeg, dan is de
similarity `0.0`.

### Muziekgewogen alignment

`--weighted-alignment` voegt `music_weighted_alignment` toe met octaaffouten die dubbel
tellen. Dit is **uitsluitend diagnostiek**: de alignmentscore zelf gebruikt altijd
eenheidskosten.

## Candidate coverage

`evaluate_reference_part()` voegt `candidate_coverage` toe als aparte metric:

- `matched_reference_events`, `reference_events`, `event_coverage` — aandeel referentie-events met een exacte match;
- `note_coverage` — `exact_matches / reference_note_count`.

Dit staat los van `edit_distance` en is bedoeld om te zien hoeveel van de referentie
daadwerkelijk door kandidaten gedekt wordt.

## Interpretatiegrenzen

- Het rapport bevat `evaluation_mode: "sequence_not_timing"` en een `warning`; presenteer
  de score nooit als absolute timing-accuracy.
- Zonder voice assignment is een volledige ensemble-predictie niet direct vergelijkbaar
  met een geïsoleerde lead-referentie. Gebruik `--ensemble` om die waarschuwing in het
  rapport op te nemen.
- `--sequence-stage raw_candidate|cleaned_candidate|selected_lead|assigned_score` labelt de
  geëvalueerde sequence in het rapport (`candidate_stage`); het is een label, geen aparte
  pipeline. Zonder optie staat er `unspecified`. Kies het juiste bronbestand zelf
  (bijv. een diagnostics-stage-JSON).
- Gedeeltelijke akkoorden krijgen geen deelkrediet: 2 van 3 noten goed telt als
  substitutie en levert 0 `exact_matches`.

## Tests

`tests/unit/test_reference_sequence.py` en `tests/unit/test_reference_sequence_loading.py`
dekken perfecte matches, insertions/deletions, octaaf- en semitoonfouten, polyfone
akkoorden, andere interne volgorde, herhaalde pitches, fingering, lege sequenties,
JSON-serialisatie, akkoordpredicties zonder timing en foutmeldingen.
