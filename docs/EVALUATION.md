# Auritab diagnostics en evaluatie

## Installatie

Activeer Python 3.11 projectvenv. Voor metrics met `mir_eval`:

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[dev,evaluation]"
```

De evaluator kan met de eigen één-op-één matching zonder `mir_eval` werken. De dependency wordt alleen gebruikt voor overlap-based note metrics.

## Referentieformaat

UTF-8 CSV met kolommen:

```csv
onset_s,offset_s,midi_pitch,string,fret,technique
0.125,0.250,64,0,0,pick
0.250,,67,,,
```

`tijd` is absolute tijd in seconden vanaf de originele audio; `midi_pitch` is een MIDI-nootnummer. `offset_s`, `string`, `fret` en `technique` zijn optioneel/leeg toegestaan. Zonder offsets wordt onset-plus-pitch geëvalueerd; offset metrics worden alleen gerapporteerd als offsets aan beide kanten beschikbaar zijn. Snaarindex volgt de Auritab-scoreconventie (0 = hoogste snaar).

## CLI-gebruik

Transcribeer met optionele diagnostics:

```powershell
auritab transcribe solo.wav --workdir work\solo --diagnostics --save-model-output --save-config work\solo\experiment.json
```

Evalueer ruwe detector-events tegen labels:

```powershell
auritab eval --reference reference.csv --predicted work\solo\diagnostics\raw_notes.json --onset-tolerance-ms 10 25 50 --output evaluation.json
```

CSV-rapport:

```powershell
auritab eval --reference reference.csv --predicted predictions.json --output evaluation.csv
```

Benchmarkmanifest (paden relatief aan het manifest). Verplicht per clip zijn
`source_type`, `split`, `parts_present`, `reference_type` en `annotation_status`;
`validate-manifest` controleert deze en detecteert recordings die in meerdere
splits voorkomen. Optioneel zijn `audio_sha256`, `target_part`, `workdir`,
`tuning` en `bpm`.

```json
{
  "clips": [
    {
      "id": "solo-fast-01",
      "audio": "audio/solo.wav",
      "reference": "labels/solo.csv",
      "source_type": "isolated",
      "split": "development",
      "parts_present": ["lead"],
      "target_part": "lead",
      "reference_type": "manual",
      "annotation_status": "verified",
      "tuning": "eadgbe",
      "bpm": 240
    },
    {
      "id": "solo-fast-02",
      "predicted": "predictions/clip2.json",
      "reference": "labels/clip2.csv",
      "source_type": "lesson",
      "split": "validation",
      "parts_present": ["lead", "rhythm"],
      "target_part": "lead",
      "reference_type": "imported",
      "annotation_status": "partially_verified"
    }
  ]
}
```

```powershell
auritab eval --benchmark-manifest benchmark.json --output benchmark-results.json
```

Parameter sweep (one-factor-at-a-time plus expliciete model-minimumduur × clean-duur interacties):

```powershell
auritab sweep --audio solo.wav --reference reference.csv --config experiment.json --output sweep.json
```

Baseline JSON configvelden omvatten onder meer `tuning`, `capo`, `bpm`, `time_signature`, `minimum_note_length_ms`, `onset_threshold`, `frame_threshold`, `min_duration_s`, `min_amplitude`, `harmonic_filter_mode`, `dedupe_tolerance_s` en `chord_tolerance_s`. Parameters die niet in een config staan houden hun bestaande defaults.

## Metrics en interpretatie

Rapportage bevat eventaantallen, TP/FP/FN, precision, recall en F1 bij de gevraagde onsettoleranties (standaard 10, 25 en 50 ms), mediane onsetfout/percentielen, extra predictions per minuut, gemiste nootfractie, diagnostische octave-/semitonefouten en optionele string/fret/joint accuracies. Offsetcontrole vereist onset+pitch match én offset binnen dezelfde tolerantie. `mir_eval.transcription` wordt gebruikt waar beide partijen onset, offset en pitch hebben.

Matching is één-op-één; één prediction kan maar één referentienoot matchen. Onset-only matching is diagnostisch, terwijl onset-plus-pitch de pitchescore rapporteert. Daardoor worden octaaf/semitone-errors op onset-gekoppelde events geclassificeerd zonder ze ten onrechte als correcte pitches te tellen. Alternatieve snaar/fretposities worden niet als pitchfout gezien; tabmetrics worden alleen gegeven wanneer labels bestaan.

Precision = aandeel predictions dat een referentienoot matcht. Recall = aandeel referentienoten dat teruggevonden is. Een agressief filter kan precision verhogen en recall verlagen. F1 vat de balans samen; inspecteer altijd aantallen en strata.

## Diagnostics output

`diagnostics/` bevat `run_metadata.json`, `audio_metadata.json`, `raw_notes.json`, `cleaned_notes.json`, `clustered_notes.json`, `quantized_notes.json`, `assigned_notes.json`, `event_history.jsonl`, `rejected_notes.csv` en `stage_summary.json`. Ruwe note-events bevatten modelprocessed tijd én herstelde oorspronkelijke audiotijd. Herstel: `source_time = processed_time + trimmed_start_s - edge_padding_s`. Inputaudio zelf blijft onaangeroerd.

`model_activations.npz` wordt alleen aangemaakt met `--save-model-output`. In Basic Pitch 0.4 zijn de predict-return activaties keys `note`, `onset`, `contour`; deze zijn modeloutputs en geen gedecodeerde events. `raw_notes.json` bevat Basic Pitch gedecodeerde events; `cleaned_notes.json` en volgende bestanden zijn Auritab-postprocessing. Een event dat al ontbreekt in de gedecodeerde lijst wordt niet zonder bewijs aan Basic Pitch minimumduur toegeschreven.

De history logt eventbeslissingen met stage, candidate IDs, action, reason, parameters en eventwaarden. Minimum-duration/minimum-amplitude/pitch-range/suspected-harmonic/duplicate/chord-cluster/quantization-collision/outside-fretboard/unplayable-chord worden waar herleidbaar gemeld. `chord_cluster` is een eventgroepering, geen rejection.

## Sweepwaarden

- `minimum_note_length_ms`: 20, 35, 50, 80, 127.7
- `min_amplitude`: 0.0, 0.05, 0.075, 0.10
- `min_duration_s`: 0.0, 0.020, 0.030, 0.040
- `harmonic_filter_mode`: legacy, annotate_only, disabled
- `dedupe_tolerance_s`: 0.0, 0.010, 0.020, 0.030
- `chord_tolerance_s`: 0.0, 0.010, 0.020, 0.040

De sweep maakt per audio/config eerst een directe `predict`-baseline en vergelijkt die met herdecodering van dezelfde compressed activations; de cache wordt alleen binnen die sweep gebruikt als de events exact gelijk zijn, anders valt de sweep terug op directe inferentie. Cache is afhankelijk van audio, modelbestand, sample rate, thresholds en modelversie; behandel caches niet als universeel uitwisselbaar. `--model-output-cache` is een handmatige herdecodeeroptie en vereist dat de gebruiker een passend cachebestand kiest.

## Beperkingen

- De voorspellingen zijn Basic Pitch gedecodeerde pitch-events; afwezigheid hiervan bewijst niet welke interne drempel een noot verwijderde.
- Octaaf/semitone-classificatie gebruikt de diagnostische onset-match en toleranties; het is niet de standaardmir_eval volledige nootmatching.
- Offsetlabels bij gitaar zijn ambigu door natuurlijke decay vs. daadwerkelijke demping.
- Score-output is gekwantiseerd; eval bij voorkeur op `raw_notes.json` of expliciete eventcandidate-dumps. Stage-effect is te isoleren door `eval` op raw, cleaned, quantized of assigned candidate JSON te draaien; assigned onset-ticks zijn score-gridtijd.
- Benchmark is alleen representatief als de dataset handmatig gevalideerd is en per opname/speler gesplitst wordt. Manifestrapporten leveren ook micro-geaggregeerde precision/recall/F1.
- Er zijn in deze repository geen handmatig gelabelde echte Jazz Manouche-audioresultaten meegeleverd; dit document claimt daarom geen modelprestatie.
- Modelactivation-cache path is optioneel voor de API; sweep verifieert cache decode-equivalentie maar draait model-inferentie voor de parameterproeven zolang activatiesettings (onset/frame) zelf veranderen.
