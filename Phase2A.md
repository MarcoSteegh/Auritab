# Phase 2A — verificatie van de opdracht

Dit rapport controleert de Phase 2A-opdracht (reference dataset en sequence evaluation)
tegen de werkelijke implementatie in `C:\Projecten\Auritab`.

**Eindoordeel:** alle tien opdrachtonderdelen zijn geïmplementeerd. Bij de eerste
controle ontbraken echter een aantal expliciete eisen; die zijn in deze pass aangevuld
(zie “Aangevuld in deze verificatie”). De gedocumenteerde beperkingen hieronder blijven
staan en worden niet als opgelost gepresenteerd.

## Status per opdracht

| # | Opdracht | Status | Bewijs |
|---|---|---|---|
| 1 | Reference data model | Gedaan | `src/auritab/reference/models.py`; schema `auritab.reference/1` wordt afgedwongen; velden, rollen en vocabulaire gevalideerd |
| 2 | TAB reference import | Gedaan | `csv_import.py`: `#`-commentaar, string/fret verplicht, MIDI via stemming+capo, conflictcontrole, akkoorden per `sequence_index` |
| 3 | PDF inspection | Gedaan | `pdf.py` + `auritab reference inspect-pdf`; alle rapportvelden, `--page`, `pdf_report.json`, `pdf_text_objects.csv`, `pdf_lines.csv`, `pdf_layout_preview.png` |
| 4 | Experimental TAB extraction | Gedaan | `--extract-tab`; `reference_draft.json/.csv`, `extraction_warnings.json`, `annotated_pdf_preview.png`; unverified; zes- vs vijflijnig onderscheiden |
| 5 | Sequence evaluation | Gedaan | `sequence.py`: DP-alignment, alle gevraagde metrics, expliciete similarity-formule, lege sequenties, muziekgewogen alleen diagnostisch |
| 6 | Evaluation modes | Gedaan | `eval --mode timing` ongewijzigd; `--mode sequence`; `candidate_stage`-label; waarschuwing wordt geprint; candidate coverage apart |
| 7 | Dataset manifest | Gedaan | `manifest.py`: alle genoemde velden, enumvalidatie, split-leakage op hash/recording-id, stratumoverzicht in de CLI |
| 8 | Audio alignment design | Gedaan | `docs/ALIGNMENT_DESIGN.md` met alle gevraagde technieken en anti-circulaire regels |
| 9 | Tests | Gedaan | `tests/unit/test_reference_*.py`, `test_pdf_*.py`; 197 tests totaal |
| 10 | Documentation | Gedaan | `docs/REFERENCE_FORMAT.md`, `PDF_IMPORT.md`, `SEQUENCE_EVALUATION.md`, `ALIGNMENT_DESIGN.md`, `PHASE2A_RESULTS.md`; `ONTWERP.md` bijgewerkt |

## Aangevuld in deze verificatie

De eerste controle vond deze ontbrekende punten; ze zijn nu opgelost:

1. **Manifest** miste validatie van `recording_id`, `composition_id`, `performer_id`,
   `capo`, `tempo`, `tuning`, `fingering_type`, `bpm_category`, `techniques` en had geen
   stratumrapportage. Nu getypeerd/gevalideerd en `summarize_manifest()` toont tellingen
   per split, source_type, target_part, bpm_category en parts_present.
2. **Vocabulaire niet afgedwongen**: `annotation_type`, part-`role` en
   `validation_status` werden nergens gecontroleerd, en de CSV-import schreef
   `annotation_type="transcribed"` (niet in de opgegeven lijst). Nu gevalideerd in
   `models.py` en de import gebruikt `imported`.
3. **Ontbrekende docs**: `REFERENCE_FORMAT.md`, `PDF_IMPORT.md`, `SEQUENCE_EVALUATION.md`,
   `ALIGNMENT_DESIGN.md` en `PHASE2A_RESULTS.md` bestonden niet; `ONTWERP.md` noemde de
   reference-package niet. Nu geschreven/bijgewerkt.
4. **Ontbrekende tests**: capo, afwijkende stemming in de referentie-import, herhaalde
   pitches, gelijktijdige noten in andere volgorde, gedeeltelijke annotaties, dubbele
   fretnummers 15/22, end-to-end extractie uit een echte synthetische vector-PDF en
   manifestvalidatie/leakage/strata. Nu toegevoegd.
5. **Opdracht 6**: de vier sequence-stages waren niet te onderscheiden en de
   ensemble-waarschuwing stond alleen in JSON. Nu is er `--sequence-stage` en wordt de
   waarschuwing ook geprint.
6. **Feitelijke fout**: de codecomment noemde pypdf “Apache-2.0”; pypdf is BSD-3-Clause.
   Gecorrigeerd. `pillow` (nodig voor PNG-previews) is nu expliciet in de `reference`-extra opgenomen.
7. **Formatter**: 5 bestaande bestanden voldeden niet aan `ruff format`; nu schoon.

## Blijvende beperkingen (niet opgelost, bewust)

- **PDF-extractie is alleen op synthetische fixtures getest.** Er is geen
  betrouwbaarheidsclaim voor echte muziek-PDF's.
- Geen OCR/neuraal OMR; raster scans en custom muziekfonts zijn unsupported.
- Maatnummers, technieken, ties, slides, herhalingen en maatstrepen worden niet gedecodeerd.
- Sequence-evaluatie is geen absolute timing-accuracy; gedeeltelijke akkoorden krijgen geen
  deelkrediet; `--sequence-stage` is een label, geen aparte pipeline.
- Stratumrapportage is een telling, nog geen metrics per stratum.
- Er is geen adapter van `ReferenceScore` naar de bestaande timing-evaluator; de oude
  CSV-evaluator blijft ongewijzigd werken.
- Audio-uitlijning is alleen ontworpen (geen DTW-engine).
- Geen gedragswijziging aan transcriptie-algoritmes of standaardparameters.

## Verificatie (uitgevoerd)

```powershell
.venv\Scripts\python.exe -m pytest          # 197 passed, 5 warnings
.venv\Scripts\python.exe -m pyright src     # 0 errors, 0 warnings, 0 informations
.venv\Scripts\python.exe -m ruff check src tests     # All checks passed
.venv\Scripts\python.exe -m ruff format --check src tests  # 55 files already formatted
```

Daarnaast zijn de CLI-routes handmatig gedraaid op een synthetische vector-PDF en een
tijdelijk manifest: `reference inspect-pdf --extract-tab` produceerde alle acht
uitvoerbestanden, en `reference validate-manifest` gaf het stratumoverzicht.
