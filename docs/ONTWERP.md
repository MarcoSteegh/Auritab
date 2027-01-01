# Auritab — Projectontwerp

> Status: concept v0.1 · 19 december 2026 · M0 afgerond, M1-draftpijplijn werkend op gesynthetiseerde fixtures (zie §14)
> Naam: **Auritab** (auris = oor, tab = tabulatuur) · slagzin: *Hear it. Tab it.*

## 1. Doel

Auritab maakt van een audio-opname (later ook video) een **bewerkbaar gitaartab**:

1. De gebruiker kiest een bestand in OxiGuitar (tabblad *Transcribe*) of op de commandoregel.
2. Auritab isoleert de gitaar, herkent de noten, kiest speelbare snaren/fretten en zet het ritme op een raster.
3. Het resultaat komt als score in OxiGuitar (één undo-stap), en/of als MusicXML / MIDI / `.gp`.

Auritab is nadrukkelijk een **conceptmachine met menselijke controle**: elke noot krijgt een
confidence, onzekere plekken worden gemarkeerd, en de gitarist corrigeert in de editor.

### Niet in scope (v1)

- Publicatieklare transcripties zonder correctie.
- Meerstemmige arrangementen (gitaar + bas + drums als aparte tracks) — wel voorbereid in het datamodel.
- Stemherkenning, akkoorddiagrammen, songteksten.
- Cloud-dienst of accounts. Auritab is lokaal en werkt offline (modellen worden éénmalig gedownload).

## 2. Doelgroep en use-cases

| Gebruiker | Use-case |
|---|---|
| Gitarist die een solo/riff wil leren | 30 s fragment transcriberen, fretten controleren, meespelen in OxiGuitar |
| Transcribeur | ruw concept in een paar minuten, daarna handmatig bijschaven |
| Docent | lesmateriaal snel omzetten naar tab |
| AI-assistent (OxiGuitar-chatplugin) | `transcribe-audio` aanroepen via `host.run_tool` |

## 3. Architectuur

Auritab bestaat uit drie schillen. De plugin is **dun**; alle AI en logica zit in de sidecar,
zodat die los te testen is en niet meebeweegt met elke OxiGuitar-interfacewijziging.

```
┌─────────────────── OxiGuitar (Rust, GPL-3.0) ───────────────────┐
│  Tab "Transcribe"  (Slint: bestand, stemming, capo, BPM, opties) │
│  Tool "Transcribe Audio"  (JSON-schema options, ook via run_tool)│
│        │ start sidecar, leest NDJSON-progress                       │
│        ▼                                                            │
│  auritab.oxp  (Rust, SDK oxiguitar-plugin, MIT/Apache-2.0)          │
│    • IPC: NDJSON over stdout                                       │
│    • bouwt Score-model → host.apply(rev, "Transcribe Audio", score) │
└────────────────────────────────────────────────────────────────────┘
                         │  stdin/stdout (NDJSON)
┌────────────────────────▼────────────────────────────────────────────┐
│  auritab  (Python-package + CLI, draait als sidecar)                 │
│   ingest → separate → transcribe → clean → rhythm → fret-DP → model │
│   export: JSON (kanoniek) · MusicXML · MIDI · (later .gp)            │
└──────────────────────────────────────────────────────────────────────┘
```

Waarom Python voor de sidecar: de modellen (Demucs, Basic Pitch, GAPS, Beat This!) zijn
Python-first. Waarom Rust voor de plugin: dat is de enige taal van de OxiGuitar-SDK.

### Overwogen alternatieven

| Alternatief | Waarom niet als eerste |
|---|---|
| Alles in Rust (ONNX Runtime) | Demucs/Separatie en snelle iteratie op modellen zijn in Python veel eenvoudiger; later mogelijk voor Basic Pitch |
| Eigen alphaTab-webapp | Geen host-integratie; wel goede fallback voor niet-OxiGuitar-gebruikers (fase 5) |
| TuxGuitar-bridge (Java) | Meer werk, minder rijke plugin-API; sidecar is herbruikbaar mocht OxiGuitar tegenvallen |
| Plugin bouwt zelf de noten i.p.v. sidecar | Koppelt ons aan de SDK en aan een taal zonder ML-ecosysteem |

## 4. Pijplijn (sidecar)

Elke stap is een aparte, testbare module met een duidelijk contract. Tussenresultaten worden
gecachet op `sha256(audio) + opties + pipeline-versie`, zodat opnieuw transcriberen met andere
fret-opties niet opnieuw door het model hoeft.

### Stap 0 — Ingest

- Invoer: `wav`, `mp3`, `flac`, `m4a`, `ogg`, `mp4` (audio eruit), later YouTube-url (`yt-dlp`).
- `ffmpeg` decodeert naar mono float32 (44,1 kHz; modellen resamplen zelf).
- Stilte aan begin/eind trimmen; duur cap (bijv. 10 min in v1).
- `ffmpeg` komt via `imageio-ffmpeg` (gebundelde binary) of `winget install Gyan.FFmpeg`.

### Stap 1 — Bronseparatie

- Standaard: **Demucs** `htdemucs_6s` → het `guitar`-spoor (naast drums/bas/zang/overig/piano).
- Alternatief: `audio-separator` (MDX/ONNX, CPU-vriendelijker).
- `--no-separate` voor een opname die al alleen gitaar is (sneller en nauwkeuriger).
- Uitvoer: `stem.wav` + confidence/energie van het gitaarspoor.

### Stap 2 — Notendetectie

- **Basic Pitch** (Spotify, Apache-2.0, ONNX): polyfoon, geeft onset, offset, pitch, amplitude en pitch-bend.
- **GAPS** (gitaar-specifiek, te evalueren op installatie en licentie): kandidaat voor string/fret-suggesties.
- Monofone route voor solo's: CREPE/pYIN + onset-detectie als aanvulling/fallback.
- Uitvoer: `NoteEvent { onset_s, offset_s, midi, bend_cents, amplitude, confidence }`.

### Stap 3 — Opschonen

- Harmonischen/octaaffouten onderdrukken (energie in grondtoon t.o.v. boventoon).
- Minimale duur en amplitude-drempel; korte gaten samenvoegen; dubbele onsets dedupliceren.
- Optioneel: dubbele gitaarsporen (L/R) samenvoegen tot één partij.

### Stap 4 — Ritme en kwantisatie

- Beat-tracking: **Beat This!** (voorkeur) of `librosa.beat.beat_track` als fallback.
- BPM en maatsoort: automatisch met override (`--bpm`, `--time 3/4`); standaard 4/4.
- Raster: 1/16 (optioneel 1/32 of tripletten); swing-detectie in een latere fase.
- Onsets kwantiseren met behoud van volgorde; rusten en notenwaarden volgen uit het raster.
- Uitvoer: maat/beat-posities in kwartnoten-eenheden.

### Stap 5 — Snaar- en frettoewijzing (de kern)

Voor elke noot-pitch alle geldige `(snaar, fret)`-kandidaten onder de gekozen stemming en capo.
Gelijkklinkende noten worden gegroepeerd tot akkoorden; per akkoord worden alleen **speelbare
grepen** toegelaten.

Kostenfunctie (Viterbi / dynamic programming over de tijd):

| Term | Idee |
|---|---|
| Handpositie | gemiddelde fret van de greep; sprongen in positie zijn duur |
| Fretspanne | maximaal 4–5 frets tussen laagste en hoogste vinger (open snaren tellen niet mee) |
| Open snaren | lichte voorkeur, tenzij een gesloten positie duidelijk beter past |
| Snaarcontinuïteit | zelfde snaar bij opeenvolgende noten is goedkoper |
| Minimale beweging | kleine fretverschuivingen boven grote sprongen |
| Stemming/capo | kandidaten respecteren `tuning` en `capo` |

Uitvoer: per noot `string` (0 = hoogste snaar, bovenste tablijn … 5 = laagste) en `fret`.

### Stap 6 — Scoremodel

Kanoniek JSON-model (`auritab.score/1`), de bron voor alle exports en de plugin:

```json
{
  "schema": "auritab.score/1",
  "meta": { "title": "Solo", "source": "solo.mp3", "generator": "auritab 0.1.0" },
  "tuning": ["E2", "A2", "D3", "G3", "B3", "E4"],
  "capo": 0,
  "tempo": 120.0,
  "time_signature": [4, 4],
  "measures": [
    {
      "index": 0,
      "beats": [
        {
          "onset": 0.0,
          "duration": 0.5,
          "notes": [
            { "string": 0, "fret": 5, "midi": 69, "velocity": 0.8, "confidence": 0.93 }
          ]
        }
      ]
    }
  ],
  "warnings": [ { "measure": 3, "kind": "unsure-fret", "message": "…" } ]
}
```

- `onset` en `duration` in kwartnoten vanaf begin van de maat; `beats` gesorteerd.
- `confidence` per noot (0–1) voor markering in de UI.
- Later: `techniques` per noot (`bend`, `slide`, `hammer`, `pull`, `vibrato`, `palm_mute`, `harmonic`).

### Stap 7 — Export

| Formaat | Rol | Techniek |
|---|---|---|
| `auritab.score/1` JSON | kanoniek, IPC naar plugin | eigen serializer + JSON Schema-validatie |
| MusicXML | uitwisseling met MuseScore / Guitar Pro / OxiGuitar | eigen writer (`lxml`), tab-staff + `technical/string|fret` |
| MIDI | DAW, afspelen | `mido` |
| `.gp` (GP7) | Guitar Pro 7/8, OxiGuitar | via OxiGuitar-CLI (MusicXML → gp) of alphaTab `Gp7Exporter` |
| `.gp5` | ouder formaat | niet nodig zolang GP7/ MusicXML werkt |

## 5. IPC-contract (plugin/UI ↔ sidecar)

De plugin en de webwerkbank starten de sidecar als subproces:

```
auritab transcribe "<pad>" --out-dir "<map>" --workdir "<map>" --format json,musicxml,midi \
                   --tuning eadgbe --capo 0 --bpm auto --time 4/4 \
                   --progress ndjson --diagnostics
```

Stdout is **NDJSON**, één object per regel:

```json
{"type":"progress","stage":"separate","pct":0.01,"message":"Gitaarstem isoleren..."}
{"type":"progress","stage":"transcribe","pct":0.1,"message":"Noten herkennen..."}
{"type":"result","schema":"auritab.score/1","title":"solo","notes":42,"events":38,"measures":8,"tempo":120.0,"tempo_estimated":false,"time_signature":[4,4],"warnings":0,"warning_messages":[],"files":{"json":"...\\solo.atab.json","musicxml":"...\\solo.musicxml","midi":"...\\solo.mid"},"diagnostics":"...\\diagnostics"}
{"type":"error","code":"E_MODEL","message":"..."}
```

- Voortgangsfasen: `separate` (alleen met `--separate`), `ingest`, `transcribe`, `clean`, `rhythm`,
  `fret`, `assemble`, `done`.
- Stderr is alleen voor logs (nooit voor data).
- Annuleren = proces stoppen; de UI laat de taakmap staan zodat resultaten lokaal beschikbaar blijven.
- Exitcodes: `0` ok, `2` ongeldige invoer, `3` model/afhankelijkheid ontbreekt, `4` niet
  geïmplementeerd, `1` overig.

### Lokale webwerkbank (`auritab ui`)

`auritab ui` start een lokale browserwerkbank op `127.0.0.1` met alleen de Python-standaardbibliotheek
(`http.server.ThreadingHTTPServer`) en statische HTML/CSS/JS; geen Node of extra runtime-dependency.

- **Routes**: `GET /` (werkbank), `GET /static/...`, `GET /api/status`, `GET /api/doctor`,
  `GET /api/jobs`, `GET /api/jobs/<id>`, `POST /api/transcribe` (opties en `filename` als
  queryparameters, ruwe audiobytes als body), `DELETE /api/jobs/<id>` (annuleren),
  `GET /api/jobs/<id>/preview` (alleen-lezen preview),
  `GET /api/jobs/<id>/download/{json,musicxml,midi}`,
  `GET /api/jobs/<id>/diagnostics` (samenvatting van de per-stage diagnostics) en
  `POST /api/jobs/<id>/eval` (referentie-CSV als body, `stage`, `filename` en `onset_tolerance_ms`
  als queryparameters; resultaat inclusief de bestaande timing/pitch-metrics).
  Daarnaast `POST /api/experiments/audio?kind=sweep|ablate&filename=...` (ruwe audiobytes als body;
  maakt een experimenttaak aan die wacht op de referentie) en
  `POST /api/experiments/reference?kind=...&filename=...&job=<id>` (referentie als body; CSV voor
  sweep, JSON voor ablate).
  De referentietools: `POST /api/references/pdf` (PDF als body; opties `page`, `extract_tab`,
  `tuning`, `capo`, `max_fret`), `POST /api/references/import-csv` (CSV als body; opties
  `tuning`, `capo`, `title`, `fingering-type`, `mark_verified`), `POST /api/references/validate-manifest`
  (manifest als body) en `POST /api/references/preview` (referentie-JSON als body; opties `part`,
  `events_per_line`).
- **Veiligheid**: bindt uitsluitend op `127.0.0.1`, controleert de `Host`-header, vereist een
  willekeurige sessietoken (`X-Auritab-Token` of `?token=`), gebruikt eenzelfde-origin CSP, geen
  CORS, exacte routes zonder padparameters, een uploadlimiet (300 MB; 5 MB voor de referentie-CSV
  en de bestanden van de referentietools) en downloads alleen uit de taakmap van de job.
- **Geen editor**: er zijn bewust geen bewerk-, opslag- of shell-endpoints. Bewerken gebeurt in
  OxiTab of met `auritab score edit`.
- **Uitvoering**: elke taak krijgt `<runs-dir>/<job-id>/{input,out,work}` en draait als subproces
  `python -m auritab transcribe ... --progress ndjson --diagnostics` via één achtergrondworker met
  wachtrij; annuleren beëindigt het subproces. Experimenttaken (`sweep`, `ablate`) krijgen hetzelfde
  jobmap en wachten op de referentie; daarna draaien ze als `python -m auritab sweep|ablate ...`
  (geen NDJSON-contract; stdout-regels worden als log-events geretourneerd).
  De referentietools (`inspect-pdf`, `import-csv`, `validate-manifest`, `preview`) draaien
  in-process via de bestaande CLI-commando's en schrijven hun outputs naar een unieke map onder
  `<runs-dir>/_reference/<uuid>`.
  De standaardmap is `~/.auritab/ui-runs`.
- **Fasering**: UI-1 = transcriptie, voortgang, resultaat, read-only preview, downloads en
  `doctor`; UI-2 = diagnostics-viewer en `eval`; UI-3 = sweep/ablate; UI-3b = de referentietools
  (inspect-pdf, import-csv, validate-manifest, preview).
  Daarna
  een dunne OxiGuitar-plugin bovenop hetzelfde NDJSON-contract.

## 6. OxiGuitar-plugin

- **Bestand**: `auritab.oxp` (tar-archief: `manifest.json`, `plugin.dll/.so/.dylib`, `ui/*.slint`).
- **Id**: `marco.auritab` · **crate**: `auritab-plugin` · gebouwd tegen een gepinde SDK-tag.
- **Bijdragen**:
  - `tools`: `transcribe-audio` — "Transcribe Audio", met `options`-JSON-schema (`input`, `tuning`, `capo`, `bpm`, `time`, `separate`) zodat de tool ook door een chat-/LLM-plugin aanroepbaar is.
  - `tabs`: `transcribe` — paneel "Transcribe" met bestandskeuze, opties, voortgang per fase, samenvatting (noten, maten, waarschuwingen) en knop **Insert into score**.
- **Score schrijven**: score ophalen met `host.score2()`, ons model omzetten naar het SDK-scoretype, en aanbieden met `host.apply(revision, "Transcribe Audio", score)` — één undo-stap. Bij een revision-conflict: opnieuw ophalen en melden.
- **Foutafhandeling**: nooit panieken in de host; sidecar-time-out; duidelijke foutmelding in de footer/tab.
- **Configuratie**: pad naar sidecar (`auritab.exe` of `python -m auritab`) in plugin-instellingen, met automatische detectie.

### Technische spike vóór de plugin (dag 1 van fase 3)

1. OxiGuitar-release en SDK-tag vaststellen (repo staat op v0.21.6, de plugingids noemt al 0.25/interface 3.0 — controleren wat er werkelijk te downloaden is).
2. Template-plugin bouwen, contract-suite draaien, `auritab.oxp` in de app laden.
3. Een lege score maken en één noot toevoegen via `host.apply` — zo leren we het score-model kennen.
4. Sidecar starten uit de plugin en NDJSON uitlezen.

## 7. Repository-indeling

```
C:\Projecten\Auritab\
├─ README.md                 # wat, installatie, snel starten
├─ docs\
│  ├─ ONTWERP.md             # dit document
│  ├─ BENCHMARK.md           # meetresultaten per pipeline-versie (fase 4)
│  └─ adr\                   # beslissingen (bv. 0001-python-sidecar.md)
├─ pyproject.toml            # Python-package "auritab" + CLI-entrypoint
├─ src\auritab\
│  ├─ cli.py                 # commando's: transcribe, export, eval, doctor, ui, ...
│  ├─ pipeline.py            # orkestratie + caching
│  ├─ stages\                # ingest, separate, transcribe, clean, rhythm, fret
│  ├─ model\                 # score-dataclasses, JSON Schema, validatie
│  ├─ export\                # musicxml.py, midi.py, gp.py
│  ├─ ui\                    # lokale webwerkbank: server, jobs, static, read-only preview
│  └─ util\                  # audio, tuning-parser, logging
├─ plugin\                   # Rust: oxiguitar-plugin
│  ├─ Cargo.toml · manifest.json · build-oxp.ps1
│  ├─ src\                   # lib.rs, tool.rs, tab.rs, ipc.rs, score_build.rs
│  └─ ui\main.slint
├─ tests\
│  ├─ unit\ · integration\ · fixtures\      # korte testclips (eigen opnames, rechtenvrij)
│  └─ eval\                  # GuitarSet-metrics (fase 4)
├─ scripts\                  # setup.ps1, doctor.ps1
└─ .venv\                    # Python 3.11 (niet committen)
```

## 8. Naamgeving en conventies

| Ding | Waarde |
|---|---|
| Product | Auritab |
| Python-package / CLI | `auritab` |
| Rust-crate | `auritab-plugin` |
| OxiGuitar-plugin-id | `marco.auritab` (vast vanaf eerste release) |
| Tool-id | `transcribe-audio` |
| Scoreformaat | `auritab.score/1`, extensie `.atab.json` |
| Licentie eigen code | MIT (plugin mag later dual MIT/Apache-2.0 krijgen, past bij de SDK) |
| Python | 3.11 in `.venv` (via `uv`): Basic Pitch 0.4 pint TensorFlow < 2.15.1, dat alleen wheels heeft voor Python ≤ 3.11 |
| Rust | ≥ 1.99 (aanwezig: 1.102 nightly) |
| Platformen | Windows eerst; Linux/macOS later (Python is platformonafhankelijk) |
| Lint/format Python | Ruff (`ruff check` + `ruff format`; regels E/F/W/I/UP/B/SIM/RUF, regellengte 110) — Python-equivalent van Prettier/ESLint |
| Lint/format Rust (M3) | `rustfmt` + `clippy` (standaard in de Rust-toolchain) |

## 9. Kwaliteit en evaluatie

### Metrieken (eval-harness)

| Metriek | Wat |
|---|---|
| Note F1 (onset + pitch, ±50 ms) | notenherkenning t.o.v. referentie |
| String/fret-accuracy | percentage noten met juiste snaar én fret |
| Playability | % akkoorden met fretspanne > 5; aantal positiegrote sprongen per 100 noten |
| Ritme-afwijking | mediaan |onset − raster| in ms, en aandeel noten op verkeerde tel |
| Fret-edit-afstand | aantal fretwijzigingen nodig om tot referentie te komen |

### Testen

- **Unit**: fret-DP (bekende gevallen), kwantisator, tuning-parser, MusicXML-writer, schema-validatie.
- **Golden**: korte fixtures → snapshot van het score-JSON (met toleranties).
- **Integratie**: `auritab transcribe` end-to-end op een fixture.
- **Plugin**: `cargo test` met `oxiguitar-plugin-test` (contract-suite).
- **Accuracy**: GuitarSet (hex-ground-truth) en eigen opnames; resultaten in `docs/BENCHMARK.md`, regressiecheck in CI.

### Privacy en determinisme

- Geen netwerk tijdens transcriptie (alleen eenmalig modellen downloaden).
- Zelfde invoer + opties + pipeline-versie ⇒ zelfde uitvoer.
- Audio verlaat de machine nooit.

## 10. Risico's en mitigaties

| Risico | Kans/impact | Mitigatie |
|---|---|---|
| ML-wheels ontbreken voor nieuwe Python-versies (Basic Pitch 0.4 pint TensorFlow < 2.15.1 → alleen Python 3.11; TensorFlow 2.14 vereist NumPy 1.x; resampy vereist setuptools < 81) | hoog | venv met Python 3.11 via `uv`; pins in `pyproject.toml` + `requirements.lock`; `doctor` controleert |
| Geen CUDA-GPU: Demucs op CPU traag | hoog | `--no-separate` voor solo's, caching, korte fragmenten, ONNX-modellen; later optioneel GPU |
| Fret-toewijzing onnauwkeurig bij virtuoze solo's | middel | DP-kosten tunen, confidence-markering, menselijke correctie in OxiGuitar |
| Separatie-artefacten (gitaar verdwijnt in mix) | middel | energiecheck op gitaarspoor + waarschuwing; `--no-separate`-fallback |
| OxiGuitar-plugin-API verandert (pre-1.0) | middel | SDK-tag pinnen, plugin dun houden, sidecar als stabiele laag |
| Onbekend score-model in de SDK | middel | spike in fase 3; eerst MusicXML/CLI-pad dat altijd werkt |
| Licenties van modellen (GAPS e.d.) | laag/middel | alleen heldere licenties (Apache/MIT) in de standaardpijplijn; twijfelgevallen optioneel |
| Notatiekwaliteit (maatsoort, syncopen) | middel | gebruiker kan BPM/maatsoort forceren; fouten blijven corrigeerbaar |
| Grote installatie (torch + modellen) | laag | modellen naar keuze downloaden; lichte modus zonder separatie |

## 11. Roadmap

| Fase | Inhoud | Klaar als… | Schatting |
|---|---|---|---|
| **M0 Fundering** ✅ | repo-structuur, `.venv` (3.11), `auritab doctor`, score-schema + JSON Schema, testraamwerk | `pytest` groen, `doctor` meldt ontbrekende tools | ½–1 dag |
| **M1 Monofoon MVP** 🔶 | ingest (ffmpeg) → Basic Pitch (ONNX, `--no-separate`) → opschonen → ritme → fret-DP → JSON + MusicXML + MIDI; CLI | 30 s clean solo → geldige MusicXML, open in OxiGuitar/MuseScore | 2–3 dagen |
| **M2 Polyfoon & mix** | Demucs-separatie, akkoordgroepering, GAPS-evaluatie, tuning/capo, BPM/maatsoort-override, caching | solo- én mixfragment leveren bruikbaar concept met waarschuwingen | 3–5 dagen |
| **M3 OxiGuitar-plugin** | spike (score-model), manifest, tool `transcribe-audio`, tab met voortgang, `host.apply`, contract-tests | tab in OxiGuitar → audio kiezen → concept in de score, undo-baar | 3–5 dagen |
| **M4 Evaluatie & technieken** | GuitarSet-harness, confidence-kalibratie, bends/slides/hammer-ons, betere kwantisatie | `docs/BENCHMARK.md` met cijfers; technieken in het model | 1–2 weken |
| **M5 Extra's** | video/frethand (MediaPipe), LLM-reviewlaag, `.gp`-export, alphaTab-webeditor, TuxGuitar-bridge | optioneel | later |

Naast de M-fasen is de lokale webwerkbank (`auritab ui`) geïmplementeerd: transcriptie, voortgang,
read-only preview, downloads, `doctor`, diagnostics-viewer, `eval` en de sweep/ablate-experimenten
(sweep en ablate); geen editor. De referentietools volgen.

## 12. Definition of Done voor v1.0

- [ ] `auritab transcribe solo.wav` levert binnen enkele minuten een score-JSON, MusicXML en MIDI.
- [ ] `auritab transcribe mix.mp3` isoleert de gitaar en levert een bruikbaar concept met waarschuwingen.
- [ ] In OxiGuitar: *Transcribe Audio…* → bestand kiezen → voortgang → **Insert into score** (één undo-stap).
- [ ] Onzekere noten zijn gemarkeerd (confidence) en de tab is speelbaar (geen onmogelijke grepen).
- [ ] Unit-, golden- en contracttests groen; benchmark-cijfers vastgelegd.
- [ ] Installatiehandleiding voor Windows (en `doctor`-check).

## 13. Beslissingen (vastgelegd 19 december 2026)

1. **Doel**: open source (MIT).
2. **Volgorde**: eerst CLI + MusicXML (M0–M2), daarna de OxiGuitar-plugin (M3).
3. **Sidecar**: Python naast de Rust-plugin — akkoord.
4. **Installatiegemak**: eenmalige download van ±300 MB (PyTorch CPU + Demucs-gewichten) is acceptabel.
5. **Testmateriaal**: korte opnames (clean solo, distortion, mix) worden later toegevoegd; tot die tijd
   gebruiken we gesynthetiseerde fixtures.

### Publicatie

- GitHub-repository: <https://github.com/MarcoSteegh/Auritab> (publiek, MIT).

### Nog te bepalen (niet blokkerend)

- Of de Rust-plugin ook dual MIT/Apache-2.0 krijgt (aanbevolen, past bij de SDK).

## 14. Implementatiestatus (19 december 2026)

**Afgerond (M0 + groot deel M1):**

- `pyproject.toml`, MIT-licentie, `.gitignore`, `README.md`, `requirements.lock`; Python 3.11-venv via `uv`.
- `auritab doctor` controleert Python, verplichte/optionele modules, ffmpeg (via `imageio-ffmpeg`),
  Basic Pitch-model (ONNX) en schrijfrechten.
- Scoremodel `auritab.score/1` met JSON Schema (`src/auritab/model/score.schema.json`), validatie
  (inclusief ties over maatgrenzen) en round-trip-serialisatie.
- Pijplijn `transcribe`: ingest (ffmpeg → mono 22,05 kHz, stilte trimmen, **0,3 s stille randpadding**
  tegen randartefacten van het model, duurcap) → notendetectie (Basic Pitch via ONNX Runtime,
  `minimum_note_length` 127,7 ms) → opschonen (amplitude/duur, harmonischen, dedupe) → tempo
  (librosa beat-tracking met IOI-fallback) + kwantisatie op 16e-raster → fret-DP (Viterbi, fretspanne,
  open snaren, positiecontinuïteit) → maten (met tie-splitsing op maatgrenzen) → score.
- Export: MusicXML 4.0 (tab-staff met stemming, capo, tempo, ties) en MIDI (type 1, ties samengevoegd,
  retrigger-volgorde correct).
- CLI: `auritab transcribe <audio>` met `--out-dir`, `--format json,musicxml,midi`, `--tuning`
  (presets of `E2,A2,D3,G3,B3,E4`), `--capo`, `--bpm`, `--time`, `--title`, `--name`, `--progress ndjson`,
  `--workdir`, `--min-amplitude`, `--max-fret`, `--max-span`, `--onset-threshold`, `--frame-threshold`,
  `--min-note-ms`; plus `auritab export` en `auritab doctor`. NDJSON-contract zoals in §6; foutcodes
  met exitcodes 0/2/3/4/1. Basic Pitch's eigen stdout-print wordt onderdrukt zodat NDJSON schoon blijft.
- Tests: 92 unit-tests + 6 integratietests (echte Basic Pitch-inferentie op gesynthetiseerde
  Karplus-Strong-melodie, tempo-auto-detectie, CLI end-to-end). Alle 98 groen.
- Tooling: Ruff 0.17 als linter + formatter (configuratie in `pyproject.toml`; `ruff check`
  en `ruff format --check` zijn schoon) en `scripts\check.ps1` voor lint + format + tests in één keer.
  Prettier/ESLint zijn niet ingezet: die zijn voor JavaScript/TypeScript (relevant vanaf de
  alphaTab-webeditor in M5); de Rust-plugin krijgt later `rustfmt` + `clippy`.

**Bewust nog niet gedaan / afwijkingen van het ontwerp:**

- Alleen monofone melodieën getest; akkoordgroepering en fret-DP zijn voorbereid en met unit-tests
  gedekt, maar nog niet op echte akkoorden/distortion gemeten.
- `--separate` (Demucs `htdemucs_6s`) is geïmplementeerd als optionele stage achter de extra
  `separation` (Demucs + PyTorch, niet in de kerninstallatie). Zonder die extra geeft de vlag een
  `E_MODEL`-fout met installatiehint; de modelgewichten worden niet meegeleverd.
- Nog geen caching, geen `auritab eval`, geen Rust-plugin.
- `--format` is een kommagescheiden lijst (i.p.v. één waarde).
- Kwantisatie ankerpunten op de eerste noot (opmaat wordt niet herkend) en gebruikt een vast
  16e-raster; maatsoort-tempo-combinaties met triolen volgen in M4.
- Echte opnames (clean solo, distortion, mix) wachten op de fixtures van de gebruiker.

## 15. Phase 2A — reference dataset en sequence-evaluatie

Doel: bestaande tablatuur bruikbaar maken voor objectieve evaluatie, ook zonder exacte
audiotimestamps. De volledige opdracht en het resultaat staan in `Phase2A.md` en
`PHASE2A_RESULTS.md`.

- **Referentieformaat** `auritab.reference/1` in `src/auritab/reference/`: `ReferenceScore`,
  `ReferencePart`, `ReferenceEvent`, `ReferenceNote`, met optionele beats/seconden,
  fingering en annotatiezekerheid. Referenties zijn volledig onafhankelijk van de
  predictiepijplijn. Zie `docs/REFERENCE_FORMAT.md`.
- **TAB-CSV-import** zonder verplichte timestamps: string/fret verplicht, MIDI afgeleid uit
  stemming + capo, expliciete MIDI gecontroleerd, meerdere noten per `sequence_index`
  (akkoorden/dubbelgrepen), `#`-commentaarregels genegeerd.
- **PDF-inspectie** met `pypdf` (BSD-3-Clause): per-pagina tekst-, lijn- en vectorgeometrie,
  classificatie van tekst/vector, raster, mixed, muziekfont of unknown. CLI:
  `auritab reference inspect-pdf`. Zie `docs/PDF_IMPORT.md`.
- **Experimentele TAB-extractie** voor digitaal gegenereerde zeslijnige TAB, met
  ambiguïteitsmarkering en `unverified` drafts. Geen OCR/neuraal OMR.
- **Sequence-evaluatie** zonder timing: globale DP-alignment (Needleman-Wunsch) met
  eenheidskosten, polyfone pitchsets onafhankelijk van interne volgorde, octaaf- en
  semitoonlabels, fingeringmetrics, normalized edit similarity en candidate coverage.
  CLI: `auritab eval --mode sequence`. Zie `docs/SEQUENCE_EVALUATION.md`.
- **Benchmarkmanifest** uitgebreid met o.a. `recording_id`, `composition_id`,
  `performer_id`, `audio_sha256`, `reference_type`, `annotation_status`, `tuning`, `capo`,
  `tempo`, `parts_present`, `target_part`, `fingering_type`, `bpm_category`, `techniques`
  en `split`; validatie, split-leakage-detectie en stratumoverzicht in
  `auritab reference validate-manifest`.
- **Audio-uitlijning** is alleen ontworpen, niet geïmplementeerd; zie
  `docs/ALIGNMENT_DESIGN.md`.
