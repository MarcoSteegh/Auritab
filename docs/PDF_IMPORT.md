# PDF-inspectie en experimentele TAB-extractie

`src/auritab/reference/pdf.py` inspecteert PDF's lokaal en extraheert voorzichtig
zeslijnige gitaar-TAB. Er is **geen OCR en geen neuraal OMR-model**: alleen tekst- en
vectorgeometrie die met de PDF-contentstream beschikbaar is.

## Dependency en licentie

| Package | Rol | Licentie |
|---|---|---|
| `pypdf` (`reference` extra) | PDF-parsing | BSD-3-Clause |
| `pillow` (`reference` extra) | layout-previews (PNG) | MIT-CMU/HPND |
| `reportlab` (`test-pdf` extra) | synthetische test-PDF's | BSD |

Alle drie zijn permissieve licenties die met het MIT-project verenigbaar zijn.
PyMuPDF is niet gebruikt.

## Inspectie

```powershell
auritab reference inspect-pdf .\moonflower.pdf --out-dir .\pdf_inspection
# Eén pagina (1-based):
auritab reference inspect-pdf .\moonflower.pdf --page 2 --out-dir .\pdf_inspection
```

Per pagina rapporteert `pdf_report.json`:

- pagina-afmetingen (`width_pt`, `height_pt`);
- aantal tekstobjecten en tekstkarakters;
- gebruikte fonts en per tekstobject coördinaten (`x`, `y`, `width`, `height`, `font`, `font_size`);
- horizontale en verticale lijnen plus alle lijnsegmenten met oriëntatie en lengte;
- vectorobjecten (eenvoudige paden en rechthoeken);
- embedded images;
- numerieke tekstobjecten (1-2 cijfers, waarde ≤ `--max-fret`);
- mogelijke tablatuursystemen en kandidaat-zeslijnige snaarbalken.

Classificatie per pagina: `text/vector`, `embedded-raster-scan`, `mixed-content`,
`custom-music-font` of `unknown`.

Gegenereerde bestanden:

```
pdf_inspection/
  pdf_report.json
  pdf_text_objects.csv
  pdf_lines.csv
  pdf_layout_preview.png
```

De preview wordt alleen geschreven als Pillow beschikbaar is.

## Experimentele TAB-extractie

```powershell
auritab reference inspect-pdf .\moonflower.pdf --extract-tab `
    --tuning eadgbe --capo 0 --max-fret 22 --out-dir .\pdf_extraction
```

Extra output:

```
pdf_extraction/
  reference_draft.json          # onverified draft in auritab.reference/1
  reference_draft.csv           # part, sequence_index, measure, string, fret, midi_pitch
  extraction_warnings.json      # warnings, candidate statuses, diagnostics, limitations
  pdf_summary.json              # samenvatting inclusief per-systeemuitlijning
  fret_assignment_debug.csv     # per numeriek object: rauwe/gecorrigeerde y en beslissing
  annotated_pdf_preview.png     # geaccepteerde/ambigue kandidaten gemarkeerd
```

De draft heeft altijd `validation_status: "unverified"` en
`annotation_type: "automatically_extracted"`. Handmatige controle is verplicht
voordat de referentie als ground truth gebruikt mag worden.

### Wat de parser doet

- Detecteert zes parallelle, horizontaal uitgelijnde lijnen met gelijke onderlinge afstand
  (tolerantie 15% van de snaarafstand). Vijf lijnen worden als standaardnotatie
  geclassificeerd en **niet** als gitaar-TAB geïnterpreteerd.
- **Corrigeert de PDF-textbaseline** voordat een snaar wordt gekozen. `text.y` is een
  baseline, geen visuele boven- of mid-rand. De effectieve fontgrootte wordt berekend uit
  text matrix × current transformation matrix. Per font-/groottegroep wordt een robuuste
  mediaan-offset van geometrisch plausibele kandidaten gebruikt; bij onvoldoende bewijs
  volgt een conservatieve `0.35 × effective_font_size`-fallback, begrensd tot `0.45 ×
  snaarafstand`. Daarnaast blijft `offset 0` een toegestane hypothese voor tekst die al op
  een lijn staat. Beide hypothesen worden alleen geaccepteerd binnen `0.35 × lokale
  snaarafstand`; als ze naar verschillende snaren wijzen, wordt het object `ambiguous`.
  Een verschuiving van bijna een volledige snaarafstand wordt nooit als betrouwbare
  kalibratie geaccepteerd.
- Koppelt numerieke tekstobjecten alleen aan een snaar als ze binnen het x-bereik van het
  systeem liggen en na correctie verticaal binnen 35% van de snaarafstand van die snaar.
- Bepaalt horizontale volgorde via x-coördinaten. Waarden met (bijna) dezelfde x vormen
  één akkoord-cluster; niet-overlappende waarden op dezelfde snaar blijven sequentiële
  events.
- Dubbelcijferige fretten (bijv. 10, 12, 15, 22) zijn toegestaan tot `--max-fret`
  (maximaal 36).
- Bij meerdere kandidaten op dezelfde snaar binnen één cluster worden **alle** kandidaten
  als `ambiguous` gemarkeerd en uit het score-event gehaald; ze blijven zichtbaar in de
  annotaties en warnings.
- Technieken, ties, slides, herhalingen en maatstrepen worden niet betrouwbaar geëxtraheerd;
  de warnings zeggen dat expliciet.

## Diagnostiek per systeem en per object

`pdf_summary.json` bevat per pagina een `systems`-lijst met onder andere
`string_line_positions`, `mean_string_spacing`, `x_min`/`x_max`,
`numeric_objects_in_region`, `plausible_fret_candidates`, geaccepteerde/ambigue/
afgewezen tokens, `extracted_events`, `extracted_notes`, `notes_per_string`,
`rejection_reasons`, `alignment_method`, `alignment_confidence`,
`baseline_offsets_pt` en afstandsstatistieken vóór en na correctie.

`fret_assignment_debug.csv` bevat per numeriek tekstobject de oorspronkelijke tekst en
object-ID, font en (effectieve) fontgrootte, x, rauwe en gecorrigeerde y, gebruikte offset,
dichtstbijzijnde lijn/snaar, afstanden vóór en na, tolerantie, classificatie, beslissing,
afwijkingsreden en event-index. Een systeem met veel plausibele kandidaten maar bijna geen
geaccepteerde tokens levert een expliciete waarschuwing; een werkelijk leeg systeem wordt
ook gemarkeerd. Er wordt geen accuracy-percentage gerapporteerd zonder ground truth.

## Fretnummers zijn geen volledige transcriptie

Fretgetallen zijn **fysieke posities**. De afgeleide MIDI-pitch is een **nominale** toonhoogte.
Een bend kan een andere werkelijk klinkende toonhoogte hebben; een slide kan een continu
toonhoogteverloop omvatten. Omdat techniekherkenning ontbreekt, is de techniek **onbekend**,
niet bewezen afwezig. Het extraheren van fretnummers is niet hetzelfde als volledige
muzikale transcriptie. De oorspronkelijke PDF-geometrie en tekstobjecten blijven in
`pdf_report.json` beschikbaar voor toekomstige techniekherkenning.

## Wat NIET wordt ondersteund

- Raster-scans en muziekfonts zonder decodeerbare tekst (geen OCR).
- Vijf­lijnige standaardnotatie als bron van TAB.
- Maatnummers, vingerzettingscijfers, tempo- en paginanummers onderscheiden van fretten is
  alleen impliciet: alleen cijfers binnen een gedetecteerd zeslijnig systeem tellen.
- Gebogen lijnen, ongewone graphics states en geneste clipping kunnen in de geometrie
  ontbreken; `geometry_status` in het rapport benoemt deze grens.
- Gelijktijdige noten worden alleen gegroepeerd als ze binnen dezelfde x-tolerantie liggen;
  slechte PDF-glyph-positionering vraagt handmatige correctie.

## Bewijsstatus

De regressietests draaien op synthetische, zelfstandig gegenereerde vector-PDF's en op
handmatig opgebouwde inspectierapporten. Daarnaast is de lokale pilotpagina daadwerkelijk
verwerkt en is alléén het eerste systeem onafhankelijk handmatig gecontroleerd op
volgorde, snaar en fret. Er wordt **geen** betrouwbaarheidsclaim gedaan voor de overige
systemen, voor timing/ritme of voor overeenkomst met audio. Zie
`docs/PHASE2A2_RESULTS.md` voor de gemeten pilotresultaten.
