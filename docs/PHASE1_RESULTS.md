# Phase 1 — Transcription diagnostics and evaluation: resultaat

## Gewijzigde bestaande bestanden

- `pyproject.toml` — evaluation extra toegevoegd met `mir-eval` en SciPy.
- `src/auritab/pipeline.py` — diagnose-opties en validatie, behoud defaultthresholds, provenance door stages, absolute tijdmapping en diagnostische schrijfroute.
- `src/auritab/stages/ingest.py` — trim/padding/samplemetadata voor omzetting naar brontijd.
- `src/auritab/stages/transcribe.py` — stabiele kandidaat-ID's, bron-, processed- en model-frame timestamps, optionele Basic Pitch activations en herdecodeer-cache via Basic Pitch 0.4 API.
- `src/auritab/stages/clean.py` — configurable thresholds, harmonic modes en KEEP/REJECT/MERGE historie.
- `src/auritab/stages/rhythm.py` — configurable chord tolerance, cluster/quantize historie; raw `RawNote`-tijden worden niet gemuteerd.
- `src/auritab/stages/fret.py` — expliciete buiten-fretboard/unplayable historie.
- `src/auritab/cli.py` — flags voor nieuwe opties, `eval` en `sweep` commands.
- `src/auritab/diagnostics.py` — uitgebreid voor model-frame- en source timestamps.
- `src/auritab/evaluation/metrics.py` — uitgebreid voor raw onsetfouten en generieke nested-stage event JSON.
- `src/auritab/evaluation/sweep.py` — cache-baselineverificatie, diagnostics-per-run en CSV-rapportage.
- `docs/EVALUATION.md` — details stage-evaluatie/configuratie geactualiseerd.

## Nieuwe bestanden

- `src/auritab/diagnostics.py`
- `src/auritab/evaluation/__init__.py`
- `src/auritab/evaluation/metrics.py`
- `src/auritab/evaluation/sweep.py`
- `tests/unit/test_evaluation.py`
- `tests/unit/test_provenance.py`
- `tests/unit/test_timeline.py`
- `tests/unit/test_fast_note_events.py`
- `tests/unit/test_pipeline_diagnostics.py`
- `tests/unit/test_sweep.py`
- `tests/unit/test_evaluation_cli.py`
- `docs/EVALUATION.md`
- `docs/PHASE1_RESULTS.md`

## Implementatieoverzicht

De bestaande pipeline-defaults blijven ongewijzigd (`127.7 ms`, onset `.5`, frame `.3`, minimumduur `.04 s`, amplitude `.10`, harmonics `legacy`, dedupe `.03 s`, chord tolerance `.04 s`). Diagnostic output is opt-in; `--save-model-output` bewaart compressed NPZ. De bestaande score JSON, MusicXML en MIDI-serialisatie zijn niet aangepast.

Tijden in eventdiagnostics worden omgezet naar de originele audio-tijd via:

`source_time_s = processed_time_s + trimmed_start_s - edge_padding_s`

Basic Pitch 0.4 werd daadwerkelijk geïnspecteerd. `predict` levert een tuple van modeloutput, MIDI en gedecodeerde note-events. Modeloutput keys zijn `note`, `onset`, `contour`; deze zijn activaties en worden onderscheiden van gedecodeerde candidate-events. Afwezige detector-events worden niet toegeschreven aan filters waarvoor er geen eventbewijs is.

## Tests en resultaat

In ondersteunde projectomgeving (Python 3.11 `.venv`):

```powershell
.venv\Scripts\ruff.exe format src tests
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\python.exe -m pytest
```

Uitgevoerd in deze werksessie: Ruff check en formatter-check geslaagd; volledige unit- en integratiesuite geslaagd: **134 passed**. Basic Pitch 0.4 cache werd op een tijdelijke synthetische fixture vergeleken: 2 predict-events en 2 herdecode-events, exact gelijk; activatiecache 128,610 bytes. Dit is cachecorrectheidsvalidatie, geen transcriptiebenchmark. De integratietest heeft de echte Basic Pitch-modelroute op bestaande synthetische fixture uitgevoerd. Er zijn dependencydeprecation-warnings, geen test failures.

Nieuwe tests dekken one-to-one matching (geen hergebruik van prediction), lege en ontbrekende predictions, optionele labels/offsets, pitchdiagnostiek, alternate fingering versus pitchscore, eventtijden en IDs, stagehistory, vereiste diagnosebestanden, CLI JSON/CSV, experimentparameterlijsten, temporele events op 180/240/280/320 BPM en config saving. De bestaande testset blijft slagen.

## Benchmarkstatus

In de repository zijn **geen handmatig gelabelde echte Jazz Manouche-opnames** beschikbaar. Er zijn daarom geen echte-audio benchmarkresultaten gegenereerd en geen transcriptienauwkeurigheidsclaims gedaan. De evaluator en sweeprunner zijn geïmplementeerd voor gebruik zodra referenties beschikbaar zijn.

## Resterende problemen / grenzen

- Stage history registreert pipeline-filterbeslissingen en eventgroepering; Basic Pitch' interne oorzaak voor niet-uitgegeven events is niet beschikbaar in de `predict` API. Er is geen verzonnen “minimum duration rejection” voor absent notes.
- `mir_eval` note-overlap score wordt toegevoegd wanneer offsets bestaan; eigen één-op-één onset/pitch matcher is leidend voor de opgegeven onset tolerances.
- Activation cache wordt in `sweep` pas toegepast na een exacte predict-versus-decoder vergelijking op die audio/configuratie. `--model-output-cache` als losse CLI-optie is een expliciet herdecodeerpad en moet uitsluitend met een cache van dezelfde audio/modelinstellingen gebruikt worden.
- De huidige `quantized_notes.json` bewaart originele source tijden per kandidaat, maar score-eventtijd blijft het bestaande gekwantiseerde schema.
- Synthetische hoge-tempo fixtures zijn als unit-eventgevallen deels afgedekt door de evaluator; grootschalige integratie met werkelijk gegenereerde audio per elk tempo/subdivisie/articulatiegeval is niet volledig aanwezig.
- Benchmarkmanifest ondersteunt evalueren van vooraf berekende predictions of het uitvoeren van pipeline-transcriptie per clip; manifest per-clip parameters zijn beperkt tot tuning/BPM.
- `stage_summary` geeft eventaantallen en rejection redenen; matched-reference bijdrage per stage kan door `eval` afzonderlijk op raw/cleaned/clustered/quantized/assigned diagnostics te draaien. Assignments blijven aan candidate ID's gelinkt; pitchmatching straft geen alternatieve snaar/fret. De evaluator meldt zowel ruwe model-frame onsetafwijking als bron-event onsetafwijking.

## Exacte PowerShell-commando's

```powershell
# Installatie (Python 3.11 zoals vastgelegd in README)
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev,evaluation]"

# Diagnostische transcriptie
.venv\Scripts\auritab.exe transcribe .\solo.wav --out-dir .\out --workdir .\work\solo --diagnostics --save-model-output --save-config .\work\solo\experiment.json
# Evaluatie tegen annotatie CSV
.venv\Scripts\auritab.exe eval --reference .\reference.csv --predicted .\work\solo\diagnostics\raw_notes.json --onset-tolerance-ms 10 25 50 --output .\evaluation.json
# Benchmarkmanifest
.venv\Scripts\auritab.exe eval --benchmark-manifest .\benchmark.json --output .\benchmark-results.json
# OFAT sweep + interactie
.venv\Scripts\auritab.exe sweep --audio .\solo.wav --reference .\reference.csv --config .\experiment.json --output .\sweep.json
# Checks
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\ruff.exe format --check src tests
.venv\Scripts\python.exe -m pytest
```

## Volgende aanbevolen stap

Voeg een kleine, handmatig dubbel-geannoteerde echte Jazz Manouche validatieset toe (geïsoleerde melodie, snelle triplets/zestienden, herhaalde aanslagen en lead+la-pompe), met expliciete onset/offset, pitch en waar bekend snaar/fret. Draai daarna `auritab eval` en `auritab sweep`; gebruik resultaten om pas dan thresholds/postprocessing te wijzigen.
