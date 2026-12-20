# Phase 2A.1 — Reference quality and evaluation hardening: resultaat

## Status

Alle acht opdrachtonderdelen zijn uitgevoerd. Bestaande transcriptie-algoritmes en
standaardparameters zijn niet gewijzigd; de nieuwe evaluatiemetrics zijn additief en de
bestaande rapportvelden behouden hun betekenis.

## Gewijzigde bestaande bestanden

- `src/auritab/reference/sequence.py` — `align_coverage()` (monotone multiset-coverage),
  `_multiset_intersection()`, `_pitch_error_bucket()`, pitch error histogram.
- `src/auritab/reference/evaluation.py` — candidate-coverage-metrics, timing-based recall,
  expliciete selected-melody-afwezigheid.
- `src/auritab/reference/csv_import.py` — `sequence_index`-gedrag bij ontbrekende/lege kolom,
  fysieke regelnummers in fouten.
- `src/auritab/reference/pdf.py` — rejection-redenen, `write_pdf_summary()`, meerdere
  systemen per pagina, dunne rechthoeken als lijnen, kandidaten gegroepeerd per systeem,
  leesvolgorde boven naar beneden.
- `src/auritab/cli.py` — `reference preview`, `pdf_summary.json`-output.
- `src/auritab/evaluation/metrics.py` — publieke `match_notes_one_to_one()`-wrapper.
- `tests/unit/test_reference_csv_import.py`, `tests/unit/test_reference_sequence.py`.
- `docs/REFERENCE_FORMAT.md`, `docs/SEQUENCE_EVALUATION.md`.

## Nieuwe bestanden

- `src/auritab/reference/preview.py`
- `tests/unit/test_reference_coverage.py`
- `tests/unit/test_reference_preview.py`
- `tests/unit/test_pdf_edge_cases.py`
- `docs/ai/HANDOVER.md`
- `docs/PHASE2A1_RESULTS.md`

## Per opdracht

1. **Candidate coverage** — `exact_event_coverage` behoudt de bestaande exacte eventdekking;
   daarnaast `candidate_pitch_coverage`, matched/missing reference notes, extra candidate notes,
   partial/complete chord matches. Aparte coverage-alignment met multiset-intersectie; elk event
   hooguit één keer gekoppeld. De opdrachtcase levert exact de verwachte waarden:
   `exact_event_coverage=0.0`, `candidate_pitch_coverage=1.0`, matched `4`, extra `12`.
   Timing-recall wordt alleen berekend bij een gedeelde `onset_s`-tijdlijn; selected melody
   metrics worden expliciet niet gerapporteerd zonder voice assignment. Sequence-only coverage
   is in het rapport gemarkeerd als diagnostische benadering.
2. **Pitch error classification** — histogram op `predicted_pitch - reference_pitch` met
   exact, ±1, ±2, ±7, veelvouden van 12, other, fingering-only en polyfone substituties;
   getekende delta's apart. `octave_errors`/`semitone_errors` blijven bestaan.
3. **CSV sequence index** — ontbrekende kolom: automatisch oplopend per part; expliciete gelijke
   waarden: akkoord; gedeeltelijk gevulde kolom: `ValueError` met fysiek regelnummer.
4. **ASCII preview** — `auritab reference preview --reference ... --part ... --format ascii
   --output ... --events-per-line N`. Monofoon, akkoorden, open snaren, frets 10-36, meerdere
   systemen en partijen, ontbrekende fingering en onbekende maten worden ondersteund of
   gemarkeerd. Geen ritmische informatie; de header zegt dat expliciet.
5. **PDF diagnostics** — `pdf_summary.json` met alle gevraagde per-pagina velden,
   rejection-redenen (`too_far_from_string`, `outside_system_x_range`, `no_six_line_system`,
   `not_a_single_fret_number`) en de invariant
   `candidate = accepted + ambiguous + rejected`. Geen accuracy-claim zonder ground truth.
6. **PDF edge cases** — dertien synthetische regressietests toegevoegd:
   enkel "12"-object; "1"+"2" als losse glyphs (ambigu, niet gecorrigeerd); opeenvolgende 1 en 2;
   meerdere getallen in één tekstobject; onderbroken snaarlijnen; dunne rechthoeken; geschaalde
   canvas; afwijkende fontgroottes; getransformeerde coördinaten; getal op de snaarlijn;
   maatnummer boven het systeem; verticale dubbele maatstrepen; twee TAB-systemen op één pagina.
7. **Compacte handover** — `docs/ai/HANDOVER.md`.
8. **Verificatie** — hieronder.

## Werkelijke testresultaten

```powershell
.venv\Scripts\ruff.exe check src tests          # All checks passed
.venv\Scripts\ruff.exe format --check src tests # 59 files already formatted
.venv\Scripts\python.exe -m pyright src         # 0 errors, 0 warnings, 0 informations
.venv\Scripts\python.exe -m pytest              # 248 passed, 5 warnings
```

De vijf warnings zijn deprecation-warnings van bestaande audioread/TensorFlow-dependencies,
geen testfouten. De suite groeide van 197 naar 248 tests (+51).

## Exacte PowerShell-commando's

```powershell
# Checks
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\ruff.exe format --check src tests
.venv\Scripts\python.exe -m pyright src
.venv\Scripts\python.exe -m pytest

# Reference importeren en previewen
.venv\Scripts\auritab.exe reference import-csv .\notes.csv --output .\reference.json
.venv\Scripts\auritab.exe reference preview --reference .\reference.json --part lead --format ascii --output .\preview.txt --events-per-line 8

# PDF inspecteren met diagnostics en experimentele extractie
.venv\Scripts\auritab.exe reference inspect-pdf .\tab.pdf --extract-tab --max-fret 22 --out-dir .\pdf_extraction

# Sequence-evaluatie
.venv\Scripts\auritab.exe eval --mode sequence --reference .\reference.json --predicted .\predictions.json --part lead --sequence-stage raw_candidate --output .\sequence_report.json
```

## Bekende beperkingen

- PDF-extractie is uitsluitend op synthetische vector-PDF's en handmatig opgebouwde
  inspectierapporten getest; er is geen betrouwbaarheidsclaim voor echte muziekdocumenten.
- Geen OCR/OMR; raster scans en muziekfonts worden niet geëxtraheerd.
- De tekst-bounding-box is een benadering (`len(text) * font_size * 0.5`), geen echte
  glyph-metriek. Coördinaten van tekstmatrix, transformatiematrix en paginagrenzen zijn
  getest; de PNG-preview is visueel gegenereerd maar niet pixel-level geverifieerd.
- "12" als losse glyphs versus opeenvolgende frets 1 en 2 is geometrisch alleen te
  onderscheiden door x-afstand; het ambigue geval wordt gemarkeerd, nooit gecorrigeerd.
- Gedeeltelijke akkoorden krijgen geen deelkrediet in de strikte sequence-score; de
  coverage-metric staat daar los van.
- Geen voice assignment, dus geen selected melody metrics.
- Er is geen automatische DTW en geen neurale PDF-herkenning toegevoegd.
