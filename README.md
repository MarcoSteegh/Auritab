# Auritab

**Hear it. Tab it.** — van audio naar een bewerkbaar gitaartab.

Auritab is een open-source transcriptietool voor gitaar: je geeft een opname, Auritab
herkent de noten, kiest speelbare snaren en fretten, zet het ritme op een raster en levert
een score die je kunt openen in OxiGuitar, Guitar Pro, MuseScore of je DAW.

> Status: **v0.1 (MVP, monofoon)** — de pijplijn `audio → noten → fretten → ritme → JSON/MusicXML/MIDI`
> werkt via de commandoregel en is getest op gesynthetiseerde gitaarfixtures. Nog niet getest op
> echte opnames. Bronseparatie (Demucs) is optioneel beschikbaar; de lokale webwerkbank
> (`auritab ui`) is er voor transcriptie, preview en diagnose. De OxiGuitar-plugin volgt.

## Wat werkt er nu?

- **Invoer**: wav, mp3, flac, m4a, ogg, opus, aiff en audio uit mp4/webm (decoderen via `ffmpeg`).
- **Notendetectie**: Basic Pitch (ONNX Runtime) — polyfoon model; akkoorden worden gegroepeerd.
- **Opschonen**: zwakke/korte noten eruit, harmonischen onderdrukken, dubbele detecties samenvoegen.
- **Ritme**: tempo automatisch schatten (librosa) of `--bpm` opgeven; kwantisatie op een 16e-raster.
- **Tab**: snaar/fret-toewijzing met Viterbi (handpositie, fretspanne, open snaren), stemmingen en capo.
- **Uitvoer**: `auritab.score/1`-JSON, MusicXML 4.0 (tab-staff) en MIDI (type 1).
- **Bronseparatie (optioneel)**: `--separate` isoleert eerst de gitaarstem met Demucs
  `htdemucs_6s`; alleen beschikbaar na installatie van de extra `separation`.
- **CLI**: `transcribe`, `export`, `doctor`, `ui` en evaluatie-/referentietools, met NDJSON-voortgang
  voor de latere plugin.
- **Lokale webwerkbank (`auritab ui`)**: browserwerkbank op `127.0.0.1` voor uploaden, transcriptie
  met voortgang, read-only tabpreview, downloads (JSON/MusicXML/MIDI) en `doctor`. Geen tab-editor
  (bewerken doe je in OxiTab); standaard alleen loopback met sessietoken.

## Installatie (Windows)

Vereist [uv](https://docs.astral.sh/uv/). Python 3.11 wordt door uv geregeld; gebruik bewust
3.11, want Basic Pitch 0.4 pint TensorFlow < 2.15.1 en daarvan bestaan alleen wheels voor
Python 3.11. De belangrijkste pins staan in `requirements.lock`.

```powershell
git clone https://github.com/MarcoSteegh/Auritab.git C:\Projecten\Auritab
cd C:\Projecten\Auritab
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\auritab.exe doctor
```

`ffmpeg` hoeft niet apart geïnstalleerd te worden: Auritab gebruikt de gebundelde binary van
`imageio-ffmpeg`. Het transcriptiemodel (Basic Pitch) wordt meegeleverd in het Python-pakket.

Optionele bronseparatie (`--separate`) installeer je met de extra `separation` (Demucs + PyTorch):

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[separation]"
```

Let op: dit is een zware extra en de modelgewichten worden niet meegeleverd; Demucs haalt ze bij
de eerste `--separate`-run op. De Demucs-code is MIT, maar de licentie van de pretrained
gewichten is onduidelijk en voor de zesbronvariant `htdemucs_6s` vermoedelijk niet-commercieel
(CC-NC-BY volgens de upstream-README). Ze vallen dus niet onder de MIT-licentie van Auritab.

## Snel starten

```powershell
# 1. Controleer de omgeving
.venv\Scripts\auritab.exe doctor

# 2. Transcribeer een (bij voorkeur droge, cleane) gitaaropname
.venv\Scripts\auritab.exe transcribe solo.wav --out-dir out

# 3. Open out\solo.musicxml in OxiGuitar / MuseScore / Guitar Pro, of out\solo.mid in je DAW

# 4. Of open de lokale webwerkbank (transcriptie, preview en diagnose; geen editor)
.venv\Scripts\auritab.exe ui
```

Opties:

```
auritab transcribe <audio> [--out-dir DIR] [--format json,musicxml,midi]
                   [--tuning eadgbe|standard|dropd|eb|dstandard|dropc|openg|opend|dadgad|"E2,A2,D3,G3,B3,E4"]
                   [--capo N] [--bpm auto|120] [--time 4/4] [--title "..."]
                   [--name BESTANDSNAAM] [--progress ndjson] [--workdir DIR]
                   [--min-amplitude 0.10] [--max-fret 22] [--max-span 4]
                   [--onset-threshold 0.5] [--frame-threshold 0.3] [--min-note-ms 127.7]
                   [--separate]   # gitaarstem isoleren met Demucs (extra 'separation')
auritab export <score.atab.json> --format musicxml|midi --out <bestand>
auritab doctor
auritab ui [--port N] [--no-open] [--runs-dir DIR]
```

Voorbeeld met machineleesbare voortgang (één JSON-object per regel op stdout):

```powershell
.venv\Scripts\auritab.exe transcribe solo.wav --out-dir out --progress ndjson
```

## Lokale webwerkbank (`auritab ui`)

`auritab ui` start een lokale browserwerkbank op `127.0.0.1` (standaard op een vrije poort) en opent
die in je browser. De UI gebruikt alleen de Python-standaardbibliotheek en start transcripties als
subproces via het bestaande `auritab transcribe --progress ndjson`-contract.

Wat de werkbank nu doet (UI-1 t/m UI-3b):

- een audiobestand kiezen (max. 300 MB; wav, mp3, flac, m4a, ogg, opus, aiff, aif, mp4, webm, mkv,
  mov, wma) met opties voor stemming, capo, tempo (`auto` of BPM), maatsoort, profiel (`default` of
  `gypsy_jazz`) en optioneel gitaarstem isoleren (`--separate`; alleen selecteerbaar als `torch` en
  `demucs` in de omgeving geïnstalleerd zijn);
- voortgang per stage volgen en een wachtende of lopende taak annuleren;
- het resultaat bekijken (noten, events, maten, tempo, waarschuwingen), de read-only tabpreview openen
  en JSON, MusicXML en MIDI downloaden;
- de omgevingscontrole (`auritab doctor`, via `/api/doctor`) bekijken;
- voor een taak met diagnostics een **diagnose**-paneel: per-stage noten/counts, afgewezen noten,
  het gebeurtenislog per stage en audio-/parameterinfo (alleen-lezen);
- een transcriptie tegen een referentie-CSV evalueren: kies een stage (`raw_notes`, `cleaned_notes`,
  `quantized_notes`, `assigned_notes`), upload een CSV met `onset_s` en `midi_pitch` (optioneel
  `offset_s`, `string`, `fret`) en kies de onset-toleranties in ms (standaard 10, 25, 50). De
  evaluatie hergebruikt de bestaande timing/pitch-metrics. Dit vereist de extra `evaluation`
  (`scipy`; `mir_eval` is optioneel);
- **sweep en ablate** via de "Sweep / Ablate"-kaart: kies `sweep` (audio + referentie-CSV) of
  `ablate` (audio + referentie-JSON). Het audio wordt eerst geüpload (een taak die wacht op de
  referentie); daarna wordt de referentie met het job-id meegegeven. De taken draaien via de bestaande
  CLI-commando's en zijn geen NDJSON-jobs.
- de **referentietools** via de "Referentiedata"-kaart: PDF-inspect (`/api/references/pdf` met
  `page`, `extract_tab`, `tuning`, `capo`, `max_fret`), import-csv (`/api/references/import-csv` met
  `tuning`, `capo`, `title`, `fingering-type`, `mark_verified`), validate-manifest
  (`/api/references/validate-manifest`) en preview (`/api/references/preview` met `part`,
  `events_per_line`). De tools hergebruiken de bestaande CLI-commando's in-process; de outputs
  (PDF-rapport, referentie-JSON) blijven lokaal in een unieke map onder de runs-dir.

De in de werkbank zichtbare "testfuncties" zijn: `doctor` (`/api/doctor`), de
diagnostics-viewer (per-stage diagnose-bestanden van een taak), `eval` (timing/pitch tegen een
referentie-CSV), de sweep/ablate-experimenten en de referentietools (PDF-inspect, import-csv,
validate-manifest, preview).

Bewust **geen editor**: score-editing gebeurt in OxiTab (of via de CLI). De server luistert alleen op
`127.0.0.1`, controleert de `Host`-header en vereist een sessietoken dat bij het laden van de pagina
wordt meegegeven. Elke taak krijgt een eigen map onder `--runs-dir` (standaard
`%USERPROFILE%\.auritab\ui-runs`, met invoer, uitvoer, werkmap en `stderr.log`); die mappen worden
niet automatisch opgeruimd. Nog niet in de UI: de OxiGuitar-integratie (latere stappen).
Evaluatie zonder scipy geeft in de UI een melding dat de extra `evaluation` ontbreekt.

## Wat Auritab (nog) niet doet

- **Bronseparatie** (`--separate`, Demucs) is optioneel en alleen beschikbaar met de extra
  `separation`; de kwaliteit op echte mixes is nog niet gevalideerd.
- **Alleen monofone melodieën zijn getest**; akkoorden en distortion zijn nog niet op echte
  opnames gemeten.
- **Technieken** zoals bends, slides, hammer-ons en palm mutes worden nog niet genoteerd.
- **Opmaat en triolen**: het raster ankert op de eerste noot en gebruikt zestienden.
- **Geen tab-editor in Auritab**: de webwerkbank is read-only voor scores; bewerken doe je in OxiTab
  of met `auritab score edit`.
- Het resultaat is een **concept**: controleer het in de editor en corrigeer waar nodig.

## Ontwikkelen en testen

Voor Python gebruiken we **Ruff** (lint én formatter in één) in plaats van Prettier/ESLint; die
laatste twee zijn voor JavaScript/TypeScript. De configuratie staat in `pyproject.toml`.

```powershell
# Lint en formattering controleren
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\ruff.exe format --check src tests

# Automatisch formatteren (en veilige fixes toepassen)
.venv\Scripts\ruff.exe format src tests
.venv\Scripts\ruff.exe check --fix src tests

# Alleen de snelle unit-tests (geen modelinferentie)
.venv\Scripts\python.exe -m pytest tests/unit

# Alles, inclusief de integratietests met het echte Basic Pitch-model
.venv\Scripts\python.exe -m pytest

# In één keer: lint + format-controle + volledige testsuite
.\scripts\check.ps1
```

## Projectstructuur

```
docs/ONTWERP.md     projectontwerp, architectuur, roadmap, implementatiestatus
src/auritab/        Python-package en CLI
  stages/           ingest, transcribe (Basic Pitch), clean, rhythm, fret (Viterbi)
  model/            score-dataclasses, validatie, JSON Schema
  export/           MusicXML en MIDI
  ui/               lokale webwerkbank: server, jobrunner, diagnostics, static (HTML/CSS/JS), read-only preview
tests/              unit- en integratietests + synth-fixtures (incl. UI-server-tests)
scripts/check.ps1   lint + format-controle + tests in één keer
```

## Licentie

MIT — zie [LICENSE](LICENSE).
