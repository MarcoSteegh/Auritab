# Phase 2A — Reference dataset and sequence evaluation: resultaat

## Status

Phase 2A is geïmplementeerd: versioneerbaar referentieformaat, TAB-CSV-import,
PDF-inspectie, experimentele zeslijnige TAB-extractie, sequence-evaluatie,
evaluatiemodi, manifest-uitbreiding en het uitlijningsontwerp. De
transcriptiestandaarden en -algoritmes zijn niet gewijzigd.

## Gewijzigde bestaande bestanden

- `pyproject.toml` — optionele extras `reference` (pypdf, pillow) en `test-pdf` (reportlab).
- `src/auritab/cli.py` — `reference inspect-pdf/import-csv/validate-manifest`, `eval --mode sequence`,
  `--part`, `--compare-fingering`, `--weighted-alignment`, `--ensemble`; sequence gebruikt een
  timingloze loader en het manifest toont stratumtellingen.
- `src/auritab/evaluation/metrics.py` — `load_predictions` ondersteunt chord-events (`notes`-lijst)
  door ze naar losse `NoteEvent`s te flatten met gedeelde eventtiming; onbekende vormen falen expliciet.
- `src/auritab/diagnostics.py`, `src/auritab/export/musicxml.py`, `src/auritab/stages/clean.py`,
  `src/auritab/stages/fret.py` — type- en formatterfixes zonder gedragswijziging.
- `docs/EVALUATION.md` — manifestvoorbeeld met alle verplichte velden.
- `docs/ONTWERP.md` — Phase 2A-sectie.
- `tests/unit/test_evaluation.py` — tests voor chord-flattening en onbekende eventvormen.

## Nieuwe bestanden

- `src/auritab/reference/__init__.py`, `models.py`, `csv_import.py`, `sequence.py`,
  `evaluation.py`, `manifest.py`, `pdf.py`
- `tests/reference/auritab_ref_template.csv`
- `tests/unit/test_reference_csv_import.py`, `test_reference_sequence.py`,
  `test_reference_sequence_loading.py`, `test_reference_manifest.py`,
  `test_pdf_inspection.py`, `test_pdf_extraction.py`
- `pyrightconfig.json`
- `docs/REFERENCE_FORMAT.md`, `PDF_IMPORT.md`, `SEQUENCE_EVALUATION.md`,
  `ALIGNMENT_DESIGN.md`, `PHASE2A_RESULTS.md`
- `Phase2A.md` (verificatierapport van deze opdracht)

## Ondersteunde PDF-layouts

Alleen digitaal gegenereerde PDF's met echte tekst- en vectoroperatoren:

- zeslijnige TAB-systemen met gelijkmatige snaarafstand;
- vijf­lijnige standaardnotatie (gedetecteerd als zódanig, niet als TAB);
- tekst/vector, embedded raster scan, mixed content en custom music font worden
  geclassificeerd; raster scans en muziekfonts worden niet geëxtraheerd.

## Bekende beperkingen

- Geen OCR en geen neurale OMR; scans en custom-font-glyphs zijn unsupported.
- Maatnummers, technieken, ties, slides, herhalingen en maatstrepen worden niet gedecodeerd.
- Fretnummers worden alleen buiten beschouwing gelaten wanneer ze niet op een gedetecteerd
  zeslijnig systeem liggen; ongebruikelijke glyph-positie kan tot fouten leiden.
- Er is getest met synthetische PDF's en handmatig opgebouwde inspectierapporten; er is
  **geen betrouwbaarheidsclaim** voor echte muziekdocumenten.
- Sequence-evaluatie is geen absolute timing-accuracy en kent nog geen stage-selectors.
- Er is geen automatische DTW-engine; `ALIGNMENT_DESIGN.md` beschrijft alleen het ontwerp.

## Dependencylicenties

| Dependency | Extra | Licentie | Compatibel met MIT |
|---|---|---|---|
| pypdf | reference | BSD-3-Clause | ja |
| pillow | reference | MIT-CMU/HPND | ja |
| reportlab | test-pdf | BSD | ja (alleen test) |

PyMuPDF is niet gebruikt.

## Uitgevoerde tests en resultaten

In de projectomgeving (`.venv`, Python 3.11):

- `pytest` (volledige suite): **197 passed, 5 warnings**
- `pyright src/`: **0 errors, 0 warnings, 0 informations**
- `ruff check src tests`: **All checks passed**
- `ruff format --check src tests`: **55 files already formatted**

De warnings zijn deprecation-warnings van bestaande audioread/TensorFlow-dependencies,
geen testfouten.

## Exacte PowerShell-commando's

```powershell
# Installatie
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev,evaluation,reference,test-pdf]"

# Reference CSV importeren
.venv\Scripts\auritab.exe reference import-csv .\notes.csv --output .\reference.json --tuning eadgbe --capo 0

# PDF inspecteren (optioneel één pagina, optioneel TAB-draft)
.venv\Scripts\auritab.exe reference inspect-pdf .\tab.pdf --page 1 --out-dir .\pdf_inspection
.venv\Scripts\auritab.exe reference inspect-pdf .\tab.pdf --extract-tab --max-fret 22 --out-dir .\pdf_extraction

# Manifest controleren (met stratumoverzicht)
.venv\Scripts\auritab.exe reference validate-manifest .\benchmark.json

# Sequence-evaluatie zonder timing
.venv\Scripts\auritab.exe eval --mode sequence --reference .\reference.json --predicted .\predictions.json --part lead --output .\sequence_report.json

# Checks
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\ruff.exe format --check src tests
.venv\Scripts\python.exe -m pyright src
.venv\Scripts\python.exe -m pytest
```
