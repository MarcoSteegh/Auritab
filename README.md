# Auritab

**Hear it. Tab it.** — van audio naar een bewerkbaar gitaartab.

Auritab is een open-source transcriptietool voor gitaar: je geeft een opname, Auritab
herkent de noten, kiest speelbare snaren en fretten, zet het ritme op een raster en levert
een score die je kunt openen in OxiGuitar, Guitar Pro, MuseScore of je DAW.

> Status: **v0.1 (MVP, monofoon)** — de pijplijn `audio → noten → fretten → ritme → JSON/MusicXML/MIDI`
> werkt via de commandoregel en is getest op gesynthetiseerde gitaarfixtures. Nog niet getest op
> echte opnames. Bronseparatie (Demucs) is optioneel beschikbaar; de OxiGuitar-plugin volgt.

## Wat werkt er nu?

- **Invoer**: wav, mp3, flac, m4a, ogg, opus, aiff en audio uit mp4/webm (decoderen via `ffmpeg`).
- **Notendetectie**: Basic Pitch (ONNX Runtime) — polyfoon model; akkoorden worden gegroepeerd.
- **Opschonen**: zwakke/korte noten eruit, harmonischen onderdrukken, dubbele detecties samenvoegen.
- **Ritme**: tempo automatisch schatten (librosa) of `--bpm` opgeven; kwantisatie op een 16e-raster.
- **Tab**: snaar/fret-toewijzing met Viterbi (handpositie, fretspanne, open snaren), stemmingen en capo.
- **Uitvoer**: `auritab.score/1`-JSON, MusicXML 4.0 (tab-staff) en MIDI (type 1).
- **Bronseparatie (optioneel)**: `--separate` isoleert eerst de gitaarstem met Demucs
  `htdemucs_6s`; alleen beschikbaar na installatie van de extra `separation`.
- **CLI**: `transcribe`, `export` en `doctor`, met NDJSON-voortgang voor de latere plugin.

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
```

Voorbeeld met machineleesbare voortgang (één JSON-object per regel op stdout):

```powershell
.venv\Scripts\auritab.exe transcribe solo.wav --out-dir out --progress ndjson
```

## Wat Auritab (nog) niet doet

- **Bronseparatie** (`--separate`, Demucs) is optioneel en alleen beschikbaar met de extra
  `separation`; de kwaliteit op echte mixes is nog niet gevalideerd.
- **Alleen monofone melodieën zijn getest**; akkoorden en distortion zijn nog niet op echte
  opnames gemeten.
- **Technieken** zoals bends, slides, hammer-ons en palm mutes worden nog niet genoteerd.
- **Opmaat en triolen**: het raster ankert op de eerste noot en gebruikt zestienden.
- Geen caching en geen `auritab eval`; die volgen in M2/M4.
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
tests/              unit- en integratietests + synth-fixtures
scripts/check.ps1   lint + format-controle + tests in één keer
```

## Licentie

MIT — zie [LICENSE](LICENSE).
