# Pilot 02 — ablatie op Etude_1

Datum: 2026-12-27

Scope: één audiofragment (`C:\Projecten\AuritabData\Pilot\02\Etude_1.mp3`) tegenover
de handmatige referentie `Etude_1_manual_v1.json` (maten 1–2, 16 events). Alle runs zijn
uitgevoerd met dezelfde (model)cache en BPM 180. De hercontrole met de nieuwe cachevalidatie
bevestigt dat de cache de events exact reproduceert (`cache_verified: true`,
`cache_message: "decoder reproduces events exactly"`,
`model_output_cache_sha256: 5d47cc7830ffe75ac616f9a3e62769a9ef1256bad7938f88f97061eb5405f9a9`)
en levert dezelfde cijfers als hieronder.

De referentie heeft geen individuele `onset_s`-tijden (alleen globale grenzen 0–4 s).
Daarom zijn de cijfers hieronder _sequence metrics_ op de **referentiepassage** (0–4,2 s):
de voorspellingen worden vóór evaluatie tot dat venster beperkt. Timing-metrics op absolute
tijd zijn niet beschikbaar.

## Runmatrix

| Run | Profiel    | Onset-assist | Lead-selectie    |
| --- | ---------- | ------------ | ---------------- |
| A0  | default    | uit          | none             |
| A1  | gypsy_jazz | uit          | none             |
| A2  | gypsy_jazz | aan          | none             |
| A3  | gypsy_jazz | aan          | collapse_cluster |
| A4  | gypsy_jazz | aan          | upper_cluster    |

## Resultaat (alleen de passage 0–4,2 s)

| Run | Cleaned events in passage | Exact matches | Edit distance | Candidate coverage | Extra candidates |
| --- | ------------------------: | ------------: | ------------: | -----------------: | ---------------: |
| A0  |                        19 |         11/16 |             8 |              0.750 |                7 |
| A1  |                        26 |         13/16 |            13 |              0.812 |               13 |
| A2  |                        34 |         13/16 |            21 |              0.812 |               21 |
| A3  |                        21 |         11/16 |            10 |              0.750 |                9 |
| A4  |                        21 |          7/16 |            14 |              0.500 |               13 |

Interpretatie:

- `gypsy_jazz` (A1) verbetert binnen de passage het aantal exact gematchte referentienoten
  licht ten opzichte van default (A0): 13/16 vs 11/16 (candidate coverage 0,812 vs 0,750),
  ten koste van meer extra kandidaten.
- Onset-assist (A2) geeft binnen de passage **geen extra exacte matches** ten opzichte van A1
  (13/16, coverage 0,812), maar voegt wel veel extra kandidaten toe (21 i.p.v. 13) en verhoogt de
  edit distance (21 i.p.v. 13).
- `collapse_cluster` (A3) verlaagt het aantal events, maar het aantal exacte matches valt
  terug naar 11/16 (coverage 0,750).
- `upper_cluster` (A4) presteert duidelijk slechter binnen de passage (7/16, coverage 0,500).
- De referentie ontbreekt nog per-noot timing; een echte precision/recall op onset-tijd kan
  pas worden gemeten na het aanvullen van de referentie.

## Conclusie

Op basis van de passage-evaluatie is er **geen bewijs dat `--onset-assist` de recall
verbetert**. De eerdere conclusie was een artefact van de volledige-opname-evaluatie (de
52 s-opname tegen een referentie van twee maten). Binnen de referentiepassage is alleen de
stap A0 → A1 (`gypsy_jazz`-profiel) licht positief.

Deze uitkomst ondersteunt het voorstel om:

1. `--onset-assist` en `--lead-selection` voorlopig als **experimentele** opties te
   beschouwen, niet als bewezen verbetering;
2. eerst de referentie van `Etude_1` met per-noot `onset_s` aan te vullen en de ablatie
   opnieuw te draaien;
3. de ablatie daarna op meerdere clips te herhalen voordat een standaardkeuze wordt
   gemaakt.
