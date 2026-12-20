# Referentieformaat (auritab.reference/1)

Het referentieformaat beschrijft gitaartablatuur onafhankelijk van de transcriptiepijplijn.
Het wordt gedefinieerd in `src/auritab/reference/models.py` en heeft schema-ID
`auritab.reference/1`. `ReferenceScore.from_dict()` weigert een ander schema.

Referenties zijn bedoeld als **evaluatiedata**, niet als modelinvoer: de reference-package
importeert niets uit de prediction-pipeline.

## Structuur

```json
{
  "schema": "auritab.reference/1",
  "id": "6bbe303ee8d269b2",
  "title": "moonflower-maat-1",
  "source_audio": null,
  "source_pdf": "Moonflower_-_Complete.pdf",
  "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
  "capo": 0,
  "tempo": null,
  "time_signature": [4, 4],
  "source_type": "imported",
  "annotation_type": "imported",
  "fingering_type": "unknown",
  "validation_status": "unverified",
  "parts": [
    {
      "id": "lead",
      "role": "lead",
      "events": [
        {
          "id": "ref-92ca3f2f70ac7fb8",
          "sequence_index": 0,
          "measure_index": 0,
          "onset_beats": null,
          "duration_beats": null,
          "onset_s": 0.0,
          "offset_s": 0.75,
          "annotation_confidence": 0.67,
          "notes": [
            { "midi_pitch": 62, "string": 3, "fret": 12, "technique": null }
          ]
        }
      ]
    }
  ]
}
```

## Velden

| Object | Verplicht | Optioneel |
|---|---|---|
| `ReferenceScore` | `id`, `title`, `source_audio`, `source_pdf`, `tuning`, `capo`, `tempo`, `time_signature`, `source_type`, `annotation_type`, `fingering_type`, `parts` | `validation_status` (default `unverified`), `schema` |
| `ReferencePart` | `id`, `role`, `events` | — |
| `ReferenceEvent` | `id`, `sequence_index`, `measure_index`, `notes` | `onset_beats`, `duration_beats`, `onset_s`, `offset_s`, `annotation_confidence` |
| `ReferenceNote` | `midi_pitch` | `string`, `fret`, `technique` |

`measure_index` is 0-based. `sequence_index` ordent events binnen een part; gelijktijdige
noten (dubbelgrepen, akkoorden) zitten als meerdere `notes` in één event.

## Vocabularia

- `annotation_type`: `manual`, `imported`, `automatically_extracted`, `automatically_aligned`,
  `manually_verified`.
- `ReferencePart.role`: `lead`, `rhythm`, `unknown`.
- `validation_status`: `unverified`, `partially_verified`, `verified`.

Deze waarden worden bij constructie gevalideerd (`models.py`). `source_type` is vrije tekst;
de bestaande importers gebruiken `imported` en `automatically_extracted`.

## Snaarconventie

`string` volgt dezelfde conventie als het Auritab-scoremodel: **0 = hoogste snaar**
(standaard hoge E), 5 = laagste snaar. `midi_pitch` wordt berekend met
`Tuning.high_first()[string] + fret + capo`.

## CSV-import

```powershell
auritab reference import-csv notes.csv --output reference.json --tuning eadgbe --capo 0
```

Alleen `string` en `fret` zijn verplicht. Overige kolommen zijn optioneel:

| Kolom | Betekenis | Default |
|---|---|---|
| `part` | partij (`lead`, `rhythm`, ...) | `unknown` |
| `sequence_index` | volgorde binnen de part; zelfde waarde = akkoord | automatisch oplopend per part als de kolom ontbreekt |
| `measure` | 0-based maatnummer | `None` |
| `midi_pitch` | expliciete MIDI-pitch; wordt gecontroleerd tegen stemming/snaar/fret/capo | berekend |
| `onset_s`, `offset_s` | eventtijd in seconden | `None` |
| `confidence` | annotatiezekerheid (opgeslagen als `annotation_confidence`) | `None` |
| `technique` | speeltechniek | `None` |

Regels die met `#` beginnen worden genegeerd, zodat een toelichtingsblok in hetzelfde
bestand mag staan. Fretten moeten in `0..36` liggen; snaarindices binnen de gekozen stemming.
Een expliciete `midi_pitch` die niet overeenkomt met de berekende waarde is een fout.

Meerdere regels met dezelfde `(part, sequence_index)` vormen één event. Als die regels
tegenstrijdige `measure`/`onset_s`/`offset_s`/`confidence` hebben, faalt de import met een
duidelijke melding.

Gedrag van `sequence_index`:

- **Kolom ontbreekt volledig** → elke regel krijgt de volgende index binnen zijn part, dus
  losse events in bestandsvolgorde (niet één groot akkoord).
- **Expliciete gelijke waarde** → die regels worden één akkoord/dubbelgreep.
- **Kolom bestaat maar een waarde is leeg** → `ValueError` met het fysieke regelnummer;
  vul alle regels in of verwijder de hele kolom.

## Compatibiliteit met de bestaande timing-evaluator

De klassieke referentie-CSV voor `auritab eval --mode timing`
(`onset_s,offset_s,midi_pitch,string,fret,technique`) wordt onveranderd door
`auritab.evaluation.metrics.load_reference_csv` gelezen. Het nieuwe formaat is een
uitbreiding daarnaast; er is geen adapter die een `ReferenceScore` automatisch naar
`NoteEvent`s omzet.
