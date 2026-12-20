# Ontwerp: audio-uitlijning van referenties (volgende fase)

Deze fase implementeert **geen** automatische DTW-engine. Dit document legt de
mogelijkheden vast waarmee een PDF-/tab-referentie later aan een opname gekoppeld kan
worden, zodat timing-evaluatie mogelijk wordt zonder de referentie aan het model aan
te passen.

## Uitgangspunt

De referentie is leidend en onafhankelijk. Uitlijning mag alleen tijdsinformatie
toevoegen (of een expliciet gemarkeerde `automatically_aligned`-annotatie maken); nooit
pitches, fretten of volgorde veranderen op basis van modelvoorspellingen.

## Circular evaluation

Verboden patronen:

- referentienoten verwijderen of toevoegen omdat het model ze niet voorspelt;
- referentie-timing optimaliseren op dezelfde predictions die geëvalueerd worden;
- thresholds of alignment-parameters tunen op de testset en die set daarna als test
  rapporteren;
- dezelfde opname in development en test (zie split-leakage in `manifest.py`).

Toegestaan:

- uitlijning op de audio (niet op modeloutput);
- handmatige ankers en correcties, met annotator en versie in het manifest;
- parameters kiezen op development/validation en pas daarna op test rapporteren.

## Technische mogelijkheden

| Techniek | Wat het oplost | Kosten/risico |
|---|---|---|
| **Handmatige maatankers** | directe koppeling maat → tijd; eenvoudig en controleerbaar | arbeidsintensief; vraagt maatnummers in de referentie |
| **Tempo-map** | rubato, accelerando, live uitvoeringen | vereist betrouwbare beat tracking of handmatige tempo-punten |
| **Score following** | online/offline volgen van de referentie in audio | fragiel bij polyfonie en herhalingen; lastig te valideren |
| **Chroma-based alignment** | harmonische gelijkenis, robuust voor timbre | chroma ziet geen octaaf/lead-detail; slecht voor snelle melodieën |
| **CQT-based alignment** | fijnmazigere toonhoogteresolutie dan chroma | duurder; gevoelig voor stemming en instrumentatie |
| **Constrained DTW** | monotone, bandgelimiteerde uitlijning | bandbreedte is een keuze die fouten kan forceren |
| **Swing-aware alignment** | achtsten/triolen in manouche-frasering | vereist een swingmodel en maatgrid |
| **Repeats en alternate endings** | PDF-notatie met herhalingen | lineaire DTW faalt; vraagt een ontvouwde referentievolgorde |
| **Afwijkende stemming** | drop-D, DADGAD, capo | referentie en audio moeten dezelfde stemming aannemen; expliciet vastleggen |
| **Instrument-contaminatie** | ritmegitaar/bas/drums in de mix | verwacht alignmentverlies; stratificeer of isoleer eerst de bron |

## Gefaseerde aanpak

1. **Maatankers handmatig** (klein, betrouwbaar): referentie-event krijgt `onset_beats`
   en `measure_index`; een ankerlijst maat → seconde. Daarna lineaire interpolatie.
2. **Tempo-map per maat**: ankers verfijnen met beat tracking op de audio.
3. **Constrained DTW** binnen een maatvenster, met chroma of CQT als kostfunctie.
4. **Swing-aware grid** voor manouche-passages.
5. **Herhalingen ontvouwen** vóór uitlijning; alternatieve endings als aparte paden.
6. **Validatie**: uitgelijnde timing vergelijken met handmatig gelabelde fragmenten en de
   fout rapporteren (mediaan en p90 in ms), niet als waarheid aannemen.

## Datacontract (voorstel)

```json
{
  "schema": "auritab.alignment/1",
  "reference_id": "6bbe303ee8d269b2",
  "audio_sha256": "…",
  "method": "manual_anchors | tempo_map | constrained_dtw",
  "anchors": [{ "measure_index": 0, "time_s": 0.0 }],
  "tempo_map": [{ "time_s": 0.0, "bpm": 161.5 }],
  "confidence": 0.0,
  "validation_status": "unverified"
}
```

De uitlijning wordt als apart bestand bewaard, niet in de referentie zelf gemuteerd,
zodat originele annotaties altijd herleidbaar blijven.
