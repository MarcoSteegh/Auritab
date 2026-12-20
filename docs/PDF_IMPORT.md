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
  extraction_warnings.json      # warnings, candidate statuses, limitations
  annotated_pdf_preview.png     # geaccepteerde/ambigue kandidaten gemarkeerd
```

De draft heeft altijd `validation_status: "unverified"` en
`annotation_type: "automatically_extracted"`. Handmatige controle is verplicht
voordat de referentie als ground truth gebruikt mag worden.

### Wat de parser doet

- Detecteert zes parallelle, horizontaal uitgelijnde lijnen met gelijke onderlinge afstand
  (tolerantie 15% van de snaarafstand). Vijf lijnen worden als standaardnotatie
  geclassificeerd en **niet** als gitaar-TAB geïnterpreteerd.
- Koppelt numerieke tekstobjecten alleen aan een snaar als ze binnen het x-bereik van het
  systeem liggen en verticaal binnen 35% van de snaarafstand van die snaar.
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

De tests draaien op synthetische met reportlab gegenereerde vector-PDF's en op
handmatig opgebouwde inspectierapporten. Er is **geen** betrouwbaarheidsclaim gedaan
voor echte muziek-PDF's zolang alleen zulke fixtures zijn getest.
