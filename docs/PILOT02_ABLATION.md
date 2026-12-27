# Pilot 02 — ablatie op Etude_1

Datum: 2026-12-26

Scope: één audiofragment (`C:\Projecten\AuritabData\Pilot\02\Etude_1.mp3`) gegenover
de handmatige referentie `Etude_1_manual_v1.json`. Alle runs zijn uitgevoerd met dezelfde
(model)cache en BPM 180.

De referentie heeft geen individuele `onset_s`-tijden (alleen globale grenzen 0–4 s).
Daarom zijn de rapportcijfers _sequence metrics_ over de volledige referentie; de
passage-metrics op absolute tijd zijn niet beschikbaar.

## Runmatrix

| Run | Profiel    | Onset-assist | Lead-selectie    |
| --- | ---------- | ------------ | ---------------- |
| A0  | default    | uit          | none             |
| A1  | gypsy_jazz | uit          | none             |
| A2  | gypsy_jazz | aan          | none             |
| A3  | gypsy_jazz | aan          | collapse_cluster |
| A4  | gypsy_jazz | aan          | upper_cluster    |

## Resultaat

| Run | Score-noten | Cleaned events | Exact matches | Edit distance | Candidate coverage | Extra candidates |
| --- | ----------: | -------------: | ------------: | ------------: | -----------------: | ---------------: |
| A0  |         281 |            233 |         13/16 |           220 |             0.8125 |              220 |
| A1  |         336 |            297 |         13/16 |           284 |             0.8125 |              284 |
| A2  |         423 |            396 |     **15/16** |           381 |         **0.9375** |              381 |
| A3  |         256 |            241 |         14/16 |           227 |              0.875 |              227 |
| A4  |         254 |            242 |         14/16 |           228 |              0.875 |              228 |

Interpretatie:

- `gypsy_jazz` zonder onset-assist (A1) geeft dezelfde recall als default (A0), maar
  meer events: de profieldrempels alleen verbeteren niets op deze clip.
- Onset-assist (A2) geeft de beste recall (15/16) en de laagste edit distance per
  referentienoot, maar verdubbelt het aantal events.
- Lead-selectie (A3/A4) halveert het aantal events, maar verliest één extra
  referentienoot (14/16). `collapse_cluster` en `upper_cluster` ontlopen elkaar nauwelijks
  op deze clip.
- De referentie ontbreekt nog per-noot timing; een echte precision/recall op
  onset-tijd kan pas worden gemeten na het aanvullen van de referentie.

## Conclusie

Op deze clip is **onset-assist de enige wijziging die de recall aantoonbaar verhoogt**.
De lead-selecties zijn een ruis-/grootte-optimalisatie, geen recall-verbetering. Om te
bepalen of `collapse_cluster` de juiste standaard is, is minstens één clip met
handmatige per-noot onset_times nodig (en liefst meerdere clips).

Deze uitkomst ondersteunt het voorstel om:

1. `--profile gypsy_jazz` en `--onset-assist` als experimentele maar zinvolle opties te
   bestuderen;
2. `--lead-selection collapse_cluster` vooralsnog alleen als gefilterd alternatief te
   beschouwen;
3. eerst de referentie van `Etude_1` met `onset_s` aan te vullen en dan de ablatie
   opnieuw te draaien.
