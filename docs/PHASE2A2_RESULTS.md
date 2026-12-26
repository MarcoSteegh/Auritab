# Phase 2A.2 — Real-world PDF TAB extraction calibration: resultaat

## 1. Aangetroffen root cause

`pypdf` geeft in `visitor_text` een **text matrix** door. `tm[4]`/`tm[5]` (na CTM) is de
**baseline** van de glyph, niet de visuele bovenrand of het midden. De 2A.1-implementatie
vergeleek `item["y"]` rechtstreeks met de geometrische snaarlijn:

```text
distance = abs(text_y - line_y)
accept   if distance <= 0.35 * string_spacing
```

Op de pilotpagina liggen de Arial-Bold-baselines 2,16–2,40 pt onder de snaarlijnen bij
`snaarafstand ≈ 6,336 pt`, dus de tolerantie is slechts `0,35 × 6,336 = 2,22 pt`.
Daardoor werden 179 van 187 numerieke tokens afgewezen met `too_far_from_string`;
alleen 8 tokens (de twee met 2,16 pt afwijking) werden geaccepteerd.

De baselineverschuiving is ongeveer `0,345 × font_size` (`6,96 × 0,345 ≈ 2,40 pt`), dus
de fout was structureel en schaalbaar, geen losse tolerantiekwestie.

**198 vs 187:** er is geen dubbele telling van numerieke tokens. `187 = 8 accepted +
179 rejected(too_far)`. Daarnaast leverden 11 tekstobjecten die wél cijfers bevatten maar
geen enkel 1–2-cijferig fretnummer zijn een extra `not_a_single_fret_number`tschaft.
`8 + 179 + 11 = 198`. Het bestaande veld `candidate_fret_tokens` telt dus numerieke
tokens + digit-achtige tekstobjecten.

Overige geconstateerde oorzaken:

- `font_size` werd niet aangepast aan text matrix/CTM; bij schaling klopte de effectieve
  fontgrootte niet.
- De geschatte tekstbreedte (`len(text) * font_size * 0,5`) is groter dan de echte
  glyphbreedte en kon same-string botsingen verkeerd beoordelen.
- Systemen met verschillende schaal werden door één globale minimum-afstand in stukjes
  gesplitst (`_staff_candidates`).

## 2. Gewijzigde algoritmes

- `TextItem` bewaart nu `object_id` en `effective_font_size` naast de bestaande velden;
  `pdf_text_objects.csv` is additief uitgebreid.
- `_effective_font_size()` berekent de schaal van de getransformeerde verticale
  text-vector (`Tm` × `CTM`) en valt terug op de grootste CTM-schaal, daarna op nominale
  `font_size`.
- `_calibrate_offsets()` bepaalt per `(font, afgeronde effectieve fontgrootte)` een
  mediaan van residuals `nearest_line_y - text_y`, uitsluitend voor objecten binnen
  `0,75 × snaarafstand` en met residual in `[-0,02, 0,45] × snaarafstand`.
- Per object worden twee vaste hypothesen geëvalueerd: `offset 0` en de groepsoffset.
  Elke hypothese moet binnen `0,35 × lokale snaarafstand` vallen. Wijzen beide naar
  verschillende snaren → `ambiguous`, geen event. Geen hypothese → rejectie.
- `_split_staff_runs()` splitst systemen recursief op de grootste **lokale** y-sprong,
  zodat systemen met verschillende schaal elk een eigen snaarafstand krijgen.
- Eventclustering blijft per systeem; dezelfde x in twee systemen is geen akkoord.
  Same-string volgorde wordt bepaald op x-afstand, niet op de geschatte glyphbreedte.

Niet gewijzigd: audiotranscriptie, defaults, DTW/OCR/neurale herkenning, auditieve
separatie, `align_sequences()`, selectie van TAB-systemen (zes lijnen), stringconventie
(0 = hoge E), `--max-fret`, fret 0.

## 3. Exacte berekening van gecorrigeerde tekstposities

```text
baseline_y   = tm[4]*cm[0] + tm[5]*cm[2] + cm[4]   (x)
             = tm[5]*cm[3] + tm[4]*cm[1] + cm[5]   (y, PDF bottom-up)

up_vector    = (tm[2]*cm[0] + tm[3]*cm[2], tm[2]*cm[1] + tm[3]*cm[3])
scale        = |up_vector|   (fallback: max(|CTM columns|), daarna 1)
effective_font_size = font_size * scale

residual     = nearest_line_y - baseline_y
offset_group = median(residuals)   over plausibele objecten van dezelfde font-/groottegroep
corrected_y  = baseline_y + chosen_offset        (chosen_offset ∈ {0, offset_group})
accept       if |corrected_y - nearest_line_y| <= 0.35 * local_string_spacing
```

De offset is begrensd tot `0,45 × snaarafstand`. De prior bij onvoldoende bewijs is
`min(0,35 × effective_font_size, 0,45 × snaarafstand)`. Er is geen vrije offset per
fretnummer, geen optimalisatie tegen een verwachte notenreeks en geen onbeperkte
verschuiving naar de dichtstbijzijnde lijn.

Pilot, eerste systeem: `residual = 600,96 - 598,80 = 2,16` en
`594,72 - 592,32 = 2,40`; mediaan `2,40 pt`. Na correctie zijn de afstanden
`median 0,00 pt`, `max 0,24 pt` (vóór correctie: mediaan/max `2,40 pt`).

## 4. Kalibratiemethode en fallback

- Alleen numerieke objecten binnen het x-bereik van een systeem en binnen
  `0,75 × snaarafstand` van een lijn worden als bewijs gebruikt.
- Groepering op fontnaam + effectieve fontgrootte (afgerond op 0,01 pt).
- Minstens 3 plausibele residuals: `calibrated_median` met `high` confidence bij
  ≥ 5 samples en spread ≤ `0,08 × snaarafstand`, anders `medium`.
- Minder dan 3 samples of een mediaan groter dan `0,45 × snaarafstand`:
  `font_metric_fallback` met `low` confidence, met de begrensd prior hierboven.
- residuals rond nul leveren `on_line_group` (offset 0) op.
- `offset 0` blijft altijd een tweede hypothese voor tekst die al op een lijn staat.

## 5. Bescherming tegen foutieve snaartoewijzing

- Tolerantie blijft conservatief: `0,35 × lokale snaarafstand`, dus nooit overlappend
  met de helft van de afstand tot een aangrenzende snaar.
- Twee plausibele hypothesen naar twee snaren → `ambiguous`; het object blijft zichtbaar
  in annotaties en diagnostics maar wordt geen score-event.
- Een vrije verschuiving van één volledige snaarafstand wordt geweigerd (synthetische
  negatieve test `test_full_one_string_shift_is_not_accepted_as_reliable_calibration`).
- Geen individuele vrije offsets, geen annotaties buiten TAB-systemen als bewijs,
  geen optimalisatie tegen de handmatig bevestigde pilotreeks.
- X-grenzen per individueel systeem, stringindex 0 = hoge E / 5 = lage E, `--max-fret`
  en fret 0 blijven ongewijzigd.
- Dubbele cijfers als losse glyphs blijven ambigu; herhaalde gelijke fretten op
  verschillende x blijven aparte events.

## 6. Nieuwe diagnostiek

`pdf_summary.json` bevat per pagina een additieve `systems`-lijst met:
`system_index`, `string_line_positions`, `mean_string_spacing`, `x_min`, `x_max`,
`numeric_objects_in_region`, `plausible_fret_candidates`, `accepted_fret_tokens`,
`ambiguous_fret_tokens`, `rejected_fret_tokens`, `extracted_events`, `extracted_notes`,
`notes_per_string`, `rejection_reasons`, `alignment_method`, `alignment_confidence`,
`baseline_offsets_pt`, `distance_before_pt` en `distance_after_pt`.

`fret_assignment_debug.csv` bevat de kolommen:
`page, system_index, object_id, original_text, normalized_text, font, font_size,
effective_font_size, x, original_y, corrected_y, baseline_offset, nearest_line_y,
nearest_string_index, distance_before, distance_after, distance_threshold,
classification, decision, rejection_reason, event_index`.

Waarschuwingen zijn niet langer beperkt tot systeemdetectie: een systeem met ≥ 5
plausibele kandidaten maar ≤ 20% geaccepteerde tokens geeft een alignment-waarschuwing;
een systeem zonder plausibele kandidaten wordt als leeg gemarkeerd. Geen accuracy-claim
zonder ground truth.

## 7. Gewijzigde bestanden

- `src/auritab/reference/pdf.py` — alle 2A.2-logica en diagnostics.
- `tests/unit/test_pdf_fret_alignment.py` — 22 nieuwe synthetische regressietests.
- `docs/PDF_IMPORT.md`, `docs/ai/HANDOVER.md`, `docs/PHASE2A2_RESULTS.md`.

`src/auritab/cli.py` hoefde niet te wijzigen: `write_pdf_summary()` schrijft nu ook
de debug-CSV. De pilotdata en ground truth staan buiten de repository in
`C:\Projecten\AuritabData\Pilot\01\` en zijn niet toegevoegd aan Git.

## 8. Nieuwe regressietests

`tests/unit/test_pdf_fret_alignment.py` (eigen geometrie, eigen notenreeksen):

1. baseline 0,30–0,37 × font onder de lijn;
2. tekst al op de lijn;
3. verschillende fontgroottes en schaling;
4. slechts vier van zes snaren;
5. slechts één snaar;
6. sterk wisselende noten per snaar;
7. uitsluitend tweecijferige fretten;
8. open snaren (fret 0);
9. volledig ongebruikt systeem;
10. maatnummers en vingerzettingen boven de notenbalk;
11. kleine cijfers net buiten het TAB-systeem;
12. afwijkende fontnamen en subset-prefixes;
13. herhaalde identieke noten op dezelfde snaar;
14. echte verticale akkoordgroepering;
15. twee duidelijk opeenvolgende horizontale noten;
16. cijfer tussen twee gecorrigeerde snaarposities → ambiguous;
17. onvoldoende bewijs → conservatieve fallback;
18. outliers verstoren de mediaan niet;
19. meerdere systemen met verschillende schaal;
20. korte maskers naast lange snaarlijnen;
21. volledige snaarverschuiving wordt niet geaccepteerd;
22. debug-CSV en per-systeemdiagnostiek in `pdf_summary.json`.

Bestaande tests bleven ongewijzigd en slagen.

## 9. Werkelijke testresultaten

```powershell
.venv\Scripts\ruff.exe check src tests          # All checks passed
.venv\Scripts\ruff.exe format --check src tests # 60 files already formatted
.venv\Scripts\python.exe -m pyright src         # 0 errors, 0 warnings, 0 informations
.venv\Scripts\python.exe -m pytest              # 270 passed, 5 warnings
```

De suite groeide van 248 naar 270 tests (+22). De vijf warnings zijn bestaande
audioread/TensorFlow-deprecations.

## 10. Werkelijke pilotresultaten

Uitgevoerd (lokale toegang beschikbaar), in een nieuwe map zonder eerdere resultaten
te overschrijven:

```powershell
.venv\Scripts\auritab.exe reference inspect-pdf "C:\Projecten\AuritabData\Pilot\01\tab.pdf" --page 1 --extract-tab --max-fret 24 --out-dir "C:\Projecten\AuritabData\Pilot\01\inspection_2A2_final"
.venv\Scripts\auritab.exe reference preview --reference "C:\Projecten\AuritabData\Pilot\01\inspection_2A2_final\reference_draft.json" --part lead-p1 --format ascii --output "C:\Projecten\AuritabData\Pilot\01\inspection_2A2_final\preview_lead_p1.txt" --events-per-line 26
```

De handmatig bevestigde controle staat in
`C:\Projecten\AuritabData\Pilot\01\ground_truth\first_system_2A2.json` en is alléén
achteraf gebruikt voor onafhankelijke validatie, niet als parserinvoer.

| Maat | Voor (2A1) | Na (2A2) |
|---|---:|---:|
| TAB-systemen | 4 | 4 |
| Standaardnotenbalken | 4 | 4 |
| Geaccepteerde fretobjecten | 8 | 99 |
| Uitgehaalde noten | 8 | 99 |
| `too_far_from_string` | 179 | 88 |
| `not_a_single_fret_number` | 11 | 11 |
| Ambigue fretobjecten | 0 | 0 |
| Events | 8 | 91 |

Noten per systeem: systeem 0 = 26 (26 events), systeem 1 = 31 (23 events),
systeem 2 = 20 (20 events), systeem 3 = 22 (22 events). Verschil events/noten in
systeem 1 zijn akkoorden; daarvoor is geen handmatige controle beschikbaar.

**Eerste systeem, onafhankelijke controle:** exact 26 van 26 geordende
`(string, fret)`-paren, identiek aan de handmatige referentie. Ontbrekend: 0. Extra: 0.
Foutieve snaren: 0. Foutieve fretten: 0. Verwisselingen in volgorde: 0. Onbedoeld
samengevoegde events: 0. Verdeling: snaar 0 = 2, snaar 1 = 13, snaar 2 = 10,
snaar 3 = 1, snaren 4/5 = 0.

Gebruikte offsets: systeem 0 `2,40 pt`; systeem 1 en 2 `1,92` én `2,40 pt` (twee
font-/groottegroepen); systeem 3 `2,40 pt`. Alle systemen: `calibrated_median`,
`high` confidence. Afstanden vóór correctie: mediaan `2,40 pt`; erna mediaan `0,00 pt`,
max `0,24 pt`. Overblijvende rejection-redenen: `too_far_from_string` (88) en
`not_a_single_fret_number` (11). `warnings_count` is 0 omdat elk systeem voldoende
plausibele kandidaten accepteerde.

De ASCII-preview toont de 26 events in event-volgorde op zes snaren; de header meldt
explicit dat er geen ritme-informatie is.

## 11. Overgebleven beperkingen

- Geen OCR/OMR; raster-scans en muziekfonts zonder decodeerbare tekst blijven onsteunbaar.
- De tekst-bounding-box is een benadering; de PNG-preview is niet pixel-level geverifieerd.
- Alleen het eerste pilot systeem is handmatig gecontroleerd, en alléén op volgorde,
  snaar en fret. Geen accuracy-claim voor systemen 2–4, timing, duur, ritme of audio.
- Fretnummers zijn fysieke posities; MIDI-pitch is nominaal. Bends, slides, hammer-ons,
  pull-offs en andere technieken worden niet herkend; ontbrekende detectie betekent
  onbekend, niet bewezen afwezig.
- `0,35 × snaarafstand` en `0,45 × snaarafstand` zijn veilige geometrische grenzen, geen
  universele fontmetriek; een font met extreem afwijkende glyph-metrics kan alsnog
  handmatige controle vragen.
- De draft blijft `validation_status: "unverified"`. Er is geen automatische
  goedkeuring van het volledige PDF-document.
- Geen nieuwe zware dependencies, geen DTW, geen audioseparatie en geen aanpassing van
  audiotranscriptie of bestaande defaults.
