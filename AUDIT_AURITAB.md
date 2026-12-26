# Auritab — technische, algoritmische en muziekwetenschappelijke audit

**Auditdatum:** 19 december 2026  
**Scope:** daadwerkelijke Python-applicatie onder `src/auritab/`, tests, projectconfiguratie en ontwerpdocumentatie.  
**Wijzigingsscope:** uitsluitend dit auditrapport; bestaande applicatiecode is niet gewijzigd.  
**Bewijsniveau:** code-inspectie en uitgevoerde unit-tests. Er zijn geen echte opnames of externe transcriptiebenchmark gebruikt; daarom bevat dit rapport geen prestatieclaims of numerieke nauwkeurigheidsresultaten.

## 1. Managementsamenvatting

Auritab is in de huidige repository een **monofoon MVP-prototype**, niet de beschreven volledige Jazz-Manouche-transcriptieketen. De feitelijke route is `ffmpeg → mono 22,05 kHz → stilte trimmen/padding → Basic Pitch → heuristische filtering → tempo/16e-kwantisatie → fret-Viterbi → score/export`. Bronseparatie, gitaar/ritmegitaar-scheiding, gespecialiseerde onset-/pitch-fusie, articulatieherkenning en benchmark/evaluatie zijn niet geïmplementeerd. De projectdocumentatie meldt zelf dat het systeem alleen op synthetische fixtures is beproefd.

De grootste direct onderbouwde nauwkeurigheidsrisico’s zijn:

1. **Te lange minimumduur vóór én na modelinferentie.** Basic Pitch krijgt standaard een minimumduur van 127,7 ms; bovendien verwijdert `clean_notes` standaard alles korter dan 40 ms. Bij 180–320 BPM vallen zestienden zelfs onder de tweede grens in het snelste segment en onder de eerste grens in het hele bereik. Achtsten worden door de modelgrens potentieel al boven circa 235 BPM verwijderd; achtste-triolen liggen in het hele bereik onder de grens. Dit past slecht bij snelle manouche-frases.
2. **Timinginformatie wordt door een vaste 1/16-kwantisatie gecomprimeerd.** De maat begint bij de eerste noot; geen downbeat- of swingmodel, geen triolenraster, en noten op dezelfde tick worden samengevoegd. Daardoor wordt timing niet alleen onnauwkeurig weergegeven maar kan ook eventstructuur verloren gaan.
3. **Filterregels kunnen echte melodienoten wissen.** Amplitude wordt als proxy voor vertrouwen gebruikt; harmonischen worden verwijderd op basis van interval, overlap en relatieve amplitude zonder spectrale/fysieke verificatie. Echte octaven, sustain-overlap en noten over snaar-/registerverdelingen kunnen daardoor verdwijnen.
4. **Er is geen scheiding in ensembleaudio.** `--separate` is een expliciete niet-geïmplementeerde route; de standaard laat bas, drums en ritmegitaar bij de detector. Een polyfoon model kan dus alle bronnen als gitaarnoten teruggeven.
5. **De “confidence” in de uiteindelijke score is geen model-confidence.** Het is de amplitudewaarde uit de eventtuple, geklemd naar [0,1]. Filtering en UI-interpretatie alsof dit een gekalibreerde waarschijnlijkheid is, is niet gerechtvaardigd.
6. **Fret-Viterbi optimaliseert slechts een ruwe abstractie van speelbaarheid.** Het DP is globaal over events, maar gebruikt handpositie en enkele vaste kosten; geen speeltempo, articulatie, pickrichting, vingers, slides, frasering of werkelijke snaaridentiteit. Het reconstrueert de gespeelde tab niet.
7. **Geen bruikbare benchmark/score in de app.** `auritab eval` ontbreekt; `mir_eval` staat alleen in `requirements.lock`, niet in `pyproject.toml` en wordt niet geïmporteerd. De succesvolle tests zijn grotendeels synthetische smoke-/contracttests, geen representatieve nauwkeurigheidsmeting.

**Conclusie:** begin niet met het vervangen van Basic Pitch. Eerst moeten de informatieverliezende duur-/kwantisatiefilters meetbaar en configureerbaar worden, de output confidence correct worden gedefinieerd en een reproduceerbare referentiebenchmark worden opgezet. Pas daarna is verantwoord vast te stellen of een ander model of ensemble pitch-estimator helpt.

### Zekerheidstaal

- **Bewezen:** rechtstreeks af te lezen uit code/CLI/tests of volgt rekenkundig uit de ingestelde parameters.
- **Waarschijnlijk:** technisch sterk plausibel gevolg, maar niet gemeten op representatieve audio.
- **R&D:** experimentele hypothese; alleen behouden als ablation een verbetering aantoont.

## 2. Huidige architectuur en gegevensstroom

```text
Audio-pad
  │
  ├─ src/auritab/pipeline.py::transcribe
  │    valideert pad; --separate=True → E_NOT_IMPLEMENTED
  │
  ├─ stages/ingest.py::ingest
  │    util/audio.py::decode_audio (ffmpeg, mono, standaard 22 050 Hz)
  │    util/audio.py::load_mono → trim_silence (20 ms frames, -50 dB relatief)
  │    cap 600 s → 0,3 s stille padding aan beide uiteinden
  │    schrijf PCM-16 WAV
  │
  ├─ stages/transcribe.py::transcribe_notes
  │    Basic Pitch 0.4 predict(), ONNX indien runtime + model aanwezig;
  │    anders Basic Pitch standaardmodel/TensorFlow
  │    thresholds: onset .5, frame .3, minimum_note_length 127,7 ms
  │    map events naar RawNote(onset, offset, MIDI, amplitude, bend_cents)
  │
  ├─ stages/clean.py::clean_notes
  │    amplitude ≥ .10; duur ≥ .04 s; MIDI 21–108
  │    harmonischenfilter → dedupe zelfde MIDI binnen 30 ms
  │
  ├─ stages/rhythm.py
  │    librosa.beat.beat_track op mono audio of IOI-fallback
  │    akkoordcluster als onset binnen 40 ms; veranker op eerste event
  │    rond naar 4 ticks/kwartnoot (= 1/16), samenvoegen per tick,
  │    duur rond naar ticks en afkappen op volgende onset
  │
  ├─ stages/fret.py::assign_frets
  │    geldige snaar/fretkandidaten → per-event vingerzettingen
  │    Viterbi over eventreeksen, top_k=12; losse span-relaxatie + greedy fallback
  │
  ├─ rhythm.py::build_measures + model/score.py::validate_score
  │
  └─ CLI exports: score JSON / MusicXML / MIDI
```

### Modules, libraries en implementatiestatus

| Onderdeel     | Werkelijke implementatie                                               | Niet aanwezig / status                                                                           |
| ------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Invoer        | `ffmpeg` via systeem-PATH of `imageio-ffmpeg`; `soundfile`, NumPy      | Geen ingest van video als videotrack behalve ffmpeg-decode audio; geen expliciete stereo-analyse |
| Resampling    | ffmpeg `-ar 22050` tijdens decode                                      | Geen zelf ingestelde resampler/filterkwaliteit; geen instelbare model-native rate                |
| Notenmodel    | Basic Pitch 0.4 via `basic_pitch.inference.predict`; ONNX conditioneel | Geen expliciete Auritab-FFT/STFT/CQT; geen pYIN, CREPE, torchcrepe of multipitch-combinator      |
| Preprocessing | trim op frame-RMS, edge padding                                        | Geen gain-normalisatie, compressor, HPSS, EQ/bandpass, source separation                         |
| Tempo         | librosa beat tracker; IOI-fallback                                     | Geen downbeat tracking, swing/triolenclassificatie of tempo-map                                  |
| Opschonen     | amplitude/duur/range, intervalharmonischen, dedupe                     | Geen spectrale bronvalidatie, calibrated confidence, tuning estimation                           |
| Fretboard     | dynamische programmering (Viterbi)                                     | Geen echte snaaridentificatie; geen finger/pick/techniekmodel                                    |
| Evaluatie     | tests met assertions op vaste fixture                                  | Geen app-evaluatie, geen regressiebenchmark; `mir_eval` wordt niet aangeroepen                   |
| Separatie     | CLI-optie aanwezig                                                     | `pipeline.py` stopt met `E_NOT_IMPLEMENTED`; geen Demucs-afhankelijkheid                         |
| Export        | JSON, MusicXML, MIDI                                                   | Geen automatische techniektranscriptie; geen Guitar Pro-export                                   |

De globale ontwerptekst `docs/ONTWERP.md` beschrijft toekomstige Demucs, Beat This!, GAPS, CREPE/pYIN en GuitarSet-plannen. Die passages zijn **geen bewijs dat die functionaliteit in de code zit**. Het script `pipeline_compare.txt` is beschrijvende vergelijking, geen uitvoerbare Auritab-stap en bevat claims over separatie die de actuele pipeline tegenspreken.

## 3. Belangrijkste bevindingen

### AUR-P0-01 — Geen evaluator of huidige successcore in applicatie

- **Locatie:** `src/auritab/cli.py` 211–256; `pyproject.toml` 21–38; `requirements.lock` 36.
- **Functie:** `build_parser`; afhankelijkheidsdefinitie.
- **Relevante code:** CLI registreert `transcribe`, `export`, `doctor`; geen `eval`. `mir-eval==0.8.2` staat in lockbestand maar staat niet bij projectafhankelijkheden en wordt nergens gebruikt.
- **Technische uitleg:** Er is geen reproduceerbare successcore in het programma. Tests bewijzen vooral dat een kleine, synthetische monofoonfixture door de keten komt. Een aantal ad-hocscripts vergelijkt PDF-noten op geschatte tijden (bijv. `scripts/compare_pdf_vs_auritab.py` 10–23, 44–85) en noemt het aantal exacte matches; dat is geen gevalideerde evaluatiemethode. Een losse referentievergelijker in `scripts/filter_first_four.py` 128–162 gebruikt onder andere een ruime 0,5 s-tolerantie en zoekt niet één-op-één, wat dubbeltellingen kan geven.
- **Gevolg:** “nauwkeurigheid” kan niet objectief worden vergeleken tussen versies, modelopties of preprocessingvarianten; filters kunnen schijnbaar verbeteren door lastige noten simpelweg weg te gooien.
- **Oplossing:** bouw een apart eval-harnas met versievaste audio/labels, matching op onset + pitch, precision/recall/F1 en aparte onset-/offset-/pitch-/octaaf-/tabmetrics. Bewaar onbewerkte en tussenstap-events.
- **Prioriteit/complexiteit/impact/zekerheid:** P0; middel; fundamenteel nodig om impact te weten; bewezen.
- **Validatie:** baseline en elke ablation op exact dezelfde data/audio/commit uitvoeren; geen ground-truth materiaal in trainingsset laten lekken.

### AUR-P1-01 — Modelminimumduur wist snelle waarden

- **Locatie:** `src/auritab/pipeline.py` 36–46, 105–112; `src/auritab/stages/transcribe.py` 49–71; `src/auritab/cli.py` 238–244; `src/auritab/stages/clean.py` 22–38.
- **Functies:** `TranscribeOptions`, `transcribe`, `transcribe_notes`, `clean_notes`.
- **Relevante code:** `minimum_note_length_ms=127.7` wordt rechtstreeks aan Basic Pitch `minimum_note_length` doorgegeven. Daarna geldt standaard `min_duration_s=0.04` en `min_amplitude=0.10`.
- **Technische uitleg:** dit is een expliciete duurfilter vóór Auritab de events ziet, dus verloren events zijn niet meer terug te halen. Rekening met kwartnootduur `60/BPM`, achtste `30/BPM`, zestiende `15/BPM`, en triplet-achtste `20/BPM`:

| BPM |    kwart |  achtste | zestiende | achtste-triool |
| --: | -------: | -------: | --------: | -------------: |
| 180 | 333,3 ms | 166,7 ms |   83,3 ms |       111,1 ms |
| 240 | 250,0 ms | 125,0 ms |   62,5 ms |        83,3 ms |
| 320 | 187,5 ms | 93,75 ms | 46,875 ms |        62,5 ms |

Onder de **127,7 ms modelgrens** vallen achtsten zodra BPM > circa **234,9**, alle getoonde zestienden en alle getoonde achtste-triolen. Een zestiende valt ook bij 180 BPM (83,3 ms) onder die drempel. De 40 ms clean-grens is lager, maar bereikt de al door het model verwijderde noten niet. Deze berekening is een direct gevolg van de parameter, geen gemeten scoreverlies; wat het model intern exact met duur doet hangt af van Basic Pitch.

- **Gevolg:** sterke vermoedelijke missed-note-bias bij het gevraagde snelle repertoire, vooral zestienden, triolen, ornamenten en korte grace notes. De automatische CLI-flag bestaat, zodat experiment mogelijk is.
- **Oplossing:** duurfilter niet vóór benchmark op één genre-universele waarde vastzetten. Sweep bijvoorbeeld 20/35/50/80/127,7 ms met recall én false positives per articulatie; modeloutput vóór duration-cleaning loggen. Kies per modus en laat in twijfelgevallen korte kandidaatnoten bestaan.
- **Voorbeeldrichting:** `minimum_note_length_ms` als conservatieve detectieparameter benchmarken; duur pas na temporele context en confidence-consensus filteren.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; laag-middel; waarschijnlijk groot voor snelle frasen; parameterverlies bewezen, uiteindelijke impact waarschijnlijk.
- **Validatie:** synthetische sweep op 180/240/320 BPM met achtsten, zestienden, triolen en grace-noten; daarna geïsoleerde echte snelle frase met handmatig onset/offset-label.

### AUR-P1-02 — Kwantisatie en eventclustering comprimeren verschillende aanslagen

- **Locatie:** `src/auritab/stages/rhythm.py` 15–16, 70–119; `pipeline.py` 129–138.
- **Functies:** `_cluster_notes`, `group_and_quantize`.
- **Relevante code:** `TICKS_PER_BEAT=4`, `chord_tolerance_s=0.04`; clusters middelen onset; ticks worden afgerond; alle clusters op dezelfde tick worden in één `by_tick[tick]`-lijst geplaatst.
- **Technische uitleg:** 1/16 is de fijnste representatie (afstand `15/BPM` seconden). Bij 320 BPM is dat 46,875 ms, al dicht bij de 40 ms chordtolerantie. Een zestien-triplet binnen één kwart heeft stapafstand `10/BPM`: 31,25 ms bij 320 BPM en 55,56 ms bij 180 BPM; meerdere snelle aanslagen vallen daardoor binnen de akkoordtolerantie. 1/32 duurt 41,67 ms bij 180 BPM en 23,44 ms bij 320 BPM. De onsetclustering ziet geen snaartransiënt/pitch-onset, en de latere afronding kan aparte events naar dezelfde tick sturen; die worden dan samengevoegd tot akkoordachtige lijst. Het anker op de eerste noot vervangt beat/downbeat-uitlijning. Swing en trioolfeel worden nergens geschat.
- **Gevolg:** herhaalde/arpeggio-noten kunnen in een akkoord veranderen of onnauwkeurig verschuiven; duur en ritmische articulatie worden genormaliseerd naar grid, ook wanneer de opname expres swingt of rubato speelt.
- **Oplossing:** houd onset-events als continue tijd tot evaluatie; chord-cluster alleen bij aantoonbare simultane transiënten; geen onomkeerbaar samenvoegen van verschillende detector-onsets. Kwantisatie moet opt-in/soft snap zijn met confidence en triplet/swing grid-keuze. Een maat/downbeatfase moet onafhankelijk geschat of door gebruiker opgegeven worden.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; middel; groot voor timing en rearticulatie; verliesroute bewezen, impact waarschijnlijk.
- **Validatie:** compare onbewerkte onsets tegen labels, onsets op grid onder jitter en echte 1/16-triplets; tel hoeveel input-events per pitch na elke stap overblijven.

### AUR-P1-03 — `confidence` wordt amplitude genoemd en doorgegeven als waarschijnlijkheid

- **Locatie:** `src/auritab/stages/transcribe.py` 18–27, 85–102; `src/auritab/stages/fret.py` 261–271; `src/auritab/model/score.py` 18–35; `tests/unit/test_fret.py` 149–155.
- **Functies:** `RawNote`, `_normalise_event`, `assign_frets`.
- **Relevante code:** eventelement 3 wordt `amplitude`; daarna `confidence=clamp(amplitude,0,1)` en ook `velocity=clamp(amplitude,0,1)`. De unit-test bevestigt deze semantiek.
- **Technische uitleg:** model-event amplitude/velocity-achtige output is geen vanzelfsprekend gekalibreerde kans op correcte MIDI/onset. Amplitude is afhankelijk van dynamiek, mix, opnamegain en modeloutput. Na filtering toont het scoremodel toch een `confidence`-veld. De huidige naam kan downstream thresholding of UI-markering onterecht als onzekerheid laten interpreteren.
- **Gevolg:** zachte correcte noten zijn kwetsbaar voor amplitude-cutoff en krijgen lagere confidence; luide fouten juist hogere confidence. Velocity-/dynamiekdata wordt eveneens niet betrouwbaar gerepresenteerd.
- **Oplossing:** bewaar velden apart (`model_amplitude`/`velocity`, `onset_confidence`, `pitch_confidence`, desnoods `calibrated_confidence`). Geen probabilistische naam zonder calibratie op validatieset. Filter niet uitsluitend op amplitude.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; middel; kwaliteit van filtering/UX aanzienlijk; semantische mismatch bewezen.
- **Validatie:** reliability diagram/Brier-score voor eventuele gekalibreerde confidence; precision/recall per amplitude-kwantiel en mixniveau.

### AUR-P1-04 — Harmonischenregel is pitch-intervalheuristiek, geen harmonische analyse

- **Locatie:** `src/auritab/stages/clean.py` 9–10, 42–57; `tests/unit/test_clean.py` 22–39.
- **Functie:** `clean_notes`.
- **Relevante code:** intervallen `(12,19,24,28,31,34,36,38)`; noot wordt verwijderd bij onsetafstand ≤250 ms, overlapratio ≥0,7 en lagere amplitude onder 0,6× van lagere MIDI-noot.
- **Technische uitleg:** echte gitaarlijnen bevatten octaven, kwinten, dubbelgrepen en overlappende sustain. Regel stelt niet vast of lagere noot fysiek de boventoonbron is; alleen eventduur/onset/relatieve event-amplitude. Gelijktijdige echte octave voicing kan zwakker zijn. Omgekeerd is een hogere harmonische niet noodzakelijk exact een integer-temperament-semitone match bij inharmoniciteit, stemming of attack transient. Testrichtlijn bewijst de gekozen regel, niet dat sie op opnames klopt.
- **Gevolg:** geldige akkoordtonen, melodie-octaven of onafhankelijk aangehouden tonen kunnen verdwijnen; het verbergen van false positives kan recall verslechteren.
- **Oplossing:** eerst niet destructief annoteren (kandidaat-harmonische score) en pas met spectrum/context bevestigen. A/B vergelijken met regel uit, alleen octaaf, en alle intervallen; eventueel multi-pitch harmonic salience gebruiken.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; middel; mogelijk hoog op polyfone gitaar; risicomechanisme bewezen, foutpercentage onbekend.
- **Validatie:** labelled octaaf-/dominant-/diminished-arpeggio’s, gelijktijdige twee stemmen, resonante lage snaren.

### AUR-P1-05 — Gemengde bron wordt behandeld als gitaar; separatie ontbreekt

- **Locatie:** `src/auritab/pipeline.py` 35, 75–79, 92–112; `src/auritab/cli.py` 233–237; `README.md` 72–80.
- **Functie:** `transcribe`, `--separate` route.
- **Relevante code:** `separate=True` geeft `E_NOT_IMPLEMENTED`; bij standaard false gaat de mono-WAV direct naar Basic Pitch.
- **Technische uitleg:** modelinput omvat contrabas, andere gitaarpartij, drums/percussieve attack, zang en eventuele andere instrumenten. Er is geen instrumentclassificatie/isolatie of fallback. Basic Pitch is polyfoon en kan daarom meerdere pitched bronnen als gelijktijdige events voorstellen. Drums en pompe-percussie kunnen transient- of pitchartefacten geven.
- **Gevolg:** ensembletranscriptie kan overvolle of foutieve tab worden; geen automatische detectie welke gitaarpartij de lead is.
- **Oplossing:** voor echte mixen optionele separatiebenchmark (Demucs guitar-stem als kandidaat, niet als gegarandeerde waarheid); stemkwaliteit detecteren en ruwe/mixinput als fallback bewaren. Specificeer expliciet dat huidige supported modus droge geïsoleerde gitaar is.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; hoog; potentieel groot voor ensemble, geen voordeel voor schone solo gegarandeerd; afwezigheid bewezen.
- **Validatie:** identieke solo en mix-varianten, met en zonder separator; meet bronverlies, precision/recall en stem SNR niet als vervanging voor transcriptiemetrics.

### AUR-P1-06 — Mono-downmix kan fase- en stereo-informatie vernietigen

- **Locatie:** `src/auritab/util/audio.py` 45–72, 80–84.
- **Functies:** `decode_audio`, `load_mono`.
- **Relevante code:** ffmpeg `-ac 1`; daarnaast `data.mean(axis=1)` indien meerkanaals.
- **Technische uitleg:** downmix door kanaalgemiddelde is een lineaire som. Twee sterk gecorreleerde of fase-omgekeerde kanalen kunnen gedeeltelijk/sterk uitdoven; stereo-opnametechniek kan daarnaast lead/ritme of effecten ruimtelijk scheiden. Er is geen correlatie/energiecontrole of waarschuwing voor fasecancel. Geen normalization/compression/HPSS/filtering wordt toegepast.
- **Gevolg:** sommige tonen en transiënten kunnen vóór het model verzwakken; mono kan leiden tot false negatives. Andersom is het ontbreken van agressieve EQ/HPSS gunstig voor behoud van timbre, maar geen bewijs dat input altijd geschikt is.
- **Oplossing:** inspecteer kanaalenergie, correlatie en mid/side; bij destructieve downmix waarschuwing of selecteer best-kanaal/separate-kanalen-run en combineer hypotheses. Behoud origineel en downmix voor audit.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; middel; afhankelijk van bronmateriaal; downmixgedrag bewezen, voorkomen in dataset onbekend.
- **Validatie:** fixtures met dual-mono, polarity inversion en lead/ritme per kanaal; vergelijk input RMS en note recall.

### AUR-P1-07 — Onset trim-offset en absolute tijd worden niet bewaard in eventtijdlijn

- **Locatie:** `src/auritab/stages/ingest.py` 18–25, 41–70; `src/auritab/pipeline.py` 96–112; `src/auritab/stages/rhythm.py` 93–110.
- **Functies:** `ingest`, `group_and_quantize`.
- **Relevante code:** trim start/eind staan in `IngestResult`, maar detector-outputtijd wordt niet gecorrigeerd of als metadata in score opgeslagen; quantisatie ankert op eerste waargenomen onset.
- **Technische uitleg:** model timestamps zijn relatief aan gepadde, getrimde `input.wav`; de oorspronkelijke trimstart en 0,3 s padding zijn niet teruggeteld. Omdat kwantisatie ook weer op de eerste noot ankert, kan de fout onzichtbaar blijven voor relatieve tab-onsets, maar absolute tijd/latency en vergelijken met oorspronkelijke audio zijn niet correct reconstrueerbaar. De pad maakt timing rond grenzen ook anders dan input. Eerste noot als maat-anker is daarnaast geen downbeatbewijs.
- **Gevolg:** onset/offset accuracy tegen originele audio of audiovisuele bron heeft systematische offset/ambiguïteit; fragment begint altijd genormaliseerd als maatstart, ook bij opmaat.
- **Oplossing:** noteer tijdtransformatie expliciet (`trim_start_s`, `edge_pad_s`, eventuele model latency) en herstel timestamps naar broncoördinaten; aparte maatfase-estimator/optionele user anchor.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; laag-middel; belangrijk voor evaluatie/synchronisatie; metadataverlies bewezen.
- **Validatie:** impulstransiënten op bekende tijden met stiltes, trimrand en lead-in; absolute timing exact op originaal sampleframe vergelijken.

### AUR-P1-08 — IOI-fallback verwart melodienootsnelheid met beattempo

- **Locatie:** `src/auritab/stages/rhythm.py` 37–67.
- **Functies:** `_fallback_bpm`, `estimate_tempo`.
- **Relevante code:** mediane IOI omgezet naar BPM, verdubbelen onder 70 en halveren boven 180; librosa exceptions worden stil genegeerd.
- **Technische uitleg:** IOI van een solo is vaak achtste-/zestiende-nootafstand, niet kwartnootbeat. Mediaan is gevoelig voor herhaalde noten, ornamenten en geclusterde akkoordtonen. Bij alleen één onset valt terug op vaste 100 BPM. Librosa-resultaat wordt geaccepteerd binnen 40–240 BPM zonder confidence- of metrical-level controle; 180–320 BPM-repertoire wordt niet in zijn volle bereik teruggegeven als trackerwaarden boven 240 zijn.
- **Gevolg:** tempo kan gehalveerd/verdubbeld of op arbitraire fallback staan; een fout tempo maakt daarna de 16e-grid en duurconversie fout.
- **Oplossing:** bewaar kandidaat-tempi/metrische niveaus en confidence; vraag override wanneer onzeker; gebruik downbeat/beatmodel of audio-metrum met robuustheid tegen onsets van melodie. Geen stilzwijgende except zonder diagnostiek.
- **Prioriteit/complexiteit/impact/zekerheid:** P1; middel; kan ritme volledig beïnvloeden; codegedrag bewezen, frequentie onbekend.
- **Validatie:** langzame/fast passages, sparse melody, syncopen en twee melodische subdivisies per beat; tempo-octave error apart meten.

### AUR-P1-09 — Viterbi heeft een globaal pad, maar beperkte muzikale/lichamelijke kosten

- **Locatie:** `src/auritab/stages/fret.py` 14–28, 94–147, 174–275.
- **Functies:** `_local_cost`, `_transition_cost`, `fingerings_for_pitches`, `assign_frets`.
- **Relevante code:** positie, span, voorkeur open snaar, kleine constante korting voor zelfde snaar; Viterbi DP per event met `top_k=12`.
- **Technische uitleg:** **Ja, het is globaal** over opeenvolgende events, niet alleen greedy per noot. Maar optimalisatie gebruikt heuristische costs die niet uit speler-/manouchedata zijn geleerd. Geen duur/tempo-afhankelijke positiewisselkosten, vingerzetting/barre, hoge-fret ergonomie per hand, gewenste snaar/klankkleur, rest-stroke/downstroke, string crossing, slurs, vibrato of frasegrenzen. Een globale optimale uitkomst van deze objective is niet per se idiomatisch of de werkelijk gespeelde vingerzetting.
- **Gevolg:** technisch speelbare maar onidiomatische alternatieve tab; werkelijke snaar niet terug te leiden uit alleen MIDI-pitch. `max_span` is akkoordconstraint, niet toetsing van handbreedte over tijd.
- **Oplossing:** benoem output als “alternatieve logische fingering”. Als speelbaarheid verbeteren: kandidaatnode per noot/akkoord, transition cost laten afhangen van tijdsafstand en handbeweging, speelbaarheid constraints expliciteren, meerdere n-best paden aanbieden. Werkelijke snaarherkenning vereist onafhankelijke string-classifier of visuele/gesuperviseerde labels.
- **Prioriteit/complexiteit/impact/zekerheid:** P2; middel-hoog; verhoogt tabkwaliteit, niet pitch-note F1; structuur bewezen.
- **Validatie:** fret/string ground truth én onafhankelijke expert playability-rating; rapporteer string accuracy alleen op exact gespeelde tab.

### AUR-P2-01 — Fretkandidaten kunnen geldige akkoordvoicings/duplicaten modelleren als onmogelijke greep

- **Locatie:** `src/auritab/stages/fret.py` 53–91, 179–225.
- **Functies:** `_enumerate_fingerings`, `assign_frets`.
- **Relevante code:** één noot per snaar per event (`used_strings`) en vaste max-span; onoplosbare grepen worden verruimd met twee frets of met greedy fallback geprobeerd.
- **Technische uitleg:** één snaar kan niet tegelijk twee verschillende gefrette pitches produceren, maar dezelfde MIDI pitch uit parallelle/dubbele bronnen wordt door de eerdere clean/rhythm-stappen mogelijk in één event gestopt. Twee gelijke-pitch events leveren een kunstmatig multi-string doublure; dit is geen correcte representatie van twee herhaalde aanslagen. De `max_span+2`-relaxatie kan een fysieke onmogelijkheid verdoezelen; de fallback is niet hand-/vingerbewust.
- **Gevolg:** een gedetecteerde eventcluster kan verdwijnen (`unplayable-chord`) of een onwaarschijnlijke tabvorm krijgen.
- **Oplossing:** onderscheid event-onsetherhalingen van gelijktijdige tonen voor fretmapping; duplicate-pitch candidates expliciet beoordelen; warnings bewaren. Scheid pitchset-conversie en fingeringtaak.
- **Prioriteit/complexiteit/impact/zekerheid:** P2; middel; afhankelijk van polyfone/clustergevallen; codegedrag bewezen.
- **Validatie:** akkoorden met pitchdoublures, herhaalde pitch rond 30–50 ms, zeven-pitch inputs, bekende speelbare manouche-grepen.

### AUR-P2-02 — Bend/event- en articulatie-informatie valt weg vóór score

- **Locatie:** `src/auritab/stages/transcribe.py` 18–27, 85–102; `src/auritab/model/score.py` 18–69.
- **Functies:** `RawNote`, `_normalise_event`, `Note`/`Event`.
- **Relevante code:** `bend_cents` wordt uit Basic Pitch opgehaald, maar downstream `clean_notes`, `rhythm`, `fret`, `Score` en exports gebruiken het niet. Scoremodel heeft geen technieken/articulatievelden.
- **Technische uitleg:** rounding van pitch naar integer MIDI verliest microtonale pitch/bend. Slides, bends, vibrato, hammer-on/pull-off, grace-notes en palm mute zijn niet gerepresenteerd. `RawNote` houdt een tuple, maar die gaat bij creatie van `Note` verloren.
- **Gevolg:** pitched articulaties kunnen als vaste chromatische noot of onverklaarde fout verschijnen; manouche phrasing wordt niet genoteerd. Dit is geen defect als expliciete MVP-scope, maar wel een domeinbeperking.
- **Oplossing:** bewaar continuous pitch curve/bend en transient descriptors als aparte, optionele annotaties; modelleer onzekerheid/techniek na benchmarking. Integer MIDI blijft hoofdrepresentatie voor standaardnotatie.
- **Prioriteit/complexiteit/impact/zekerheid:** P2; hoog; gespecialiseerde notatie-impact; informatieverlies bewezen.
- **Validatie:** opgenomen bend/slide/hammer/pull/vibrato fixtures met technieklabels; pitch contour error en techniek F1.

### AUR-P2-03 — Gitaarstemming is gekozen, niet uit audio geschat

- **Locatie:** `src/auritab/util/tuning.py` 35–66, 69–106; `pipeline.py` 30–46.
- **Functies:** `Tuning`, `parse_tuning`, `TranscribeOptions`.
- **Relevante code:** presets/custom stemmingen en capo bestaan; detectie van tuning/intonatie niet.
- **Technische uitleg:** gitaar kan anders gestemd zijn, intonatie- of tape-speed-afwijking hebben. Eventpitch wordt naar `round(float(pitch))` omgezet. Er is geen A4-referentieparameter of cents-offset, en de opgegeven stemming wordt uitsluitend voor fretmapping gebruikt.
- **Gevolg:** bij fout gekozen stemming zijn MIDI-pitches mogelijk juist maar snaar/fretopties onjuist; afwijkende toonhoogte kan naar naburige semitone quantiseren of verkeerd octaaf krijgen.
- **Oplossing:** expliciete referentiestemming/cents-calibratie op stabiele open snaren; toon pitch residuals/warnings. Automatische tuning alleen experimenteel en nooit onzichtbaar toepassen.
- **Prioriteit/complexiteit/impact/zekerheid:** P2; middel; materieel voor afwijkende opnames; ontbrekende functie bewezen.
- **Validatie:** test ±5/±15/±30 cents en halve-toon tuning, meerdere snaren/registers.

### AUR-P3-01 — DSP-configuratie niet controleerbaar; hardcoded preprocessing en globale exceptions

- **Locatie:** `src/auritab/util/audio.py` 45–90, 93–131; `src/auritab/stages/ingest.py` 13–16, 28–63; `stages/rhythm.py` 53–67.
- **Functies:** `decode_audio`, `load_mono`, `write_wav`, `trim_silence`, `estimate_tempo`.
- **Relevante code:** 22 050 Hz default, trim -50 dB ten opzichte van piek in 20 ms, 50 ms trim-pad, 0,3 s edge padding, PCM-16 output; geen normalize/compression/EQ/HPSS. `estimate_tempo` verbergt iedere exception en gaat over naar IOI.
- **Technische uitleg:** processing kan worden gereproduceerd maar niet per stap diagnostisch gecontroleerd. Trimthreshold relatief aan hoogste 20 ms-frame kan rustige sustain/ambience onderbreken aan uiteinden; niet adaptief aan noise-floor. PCM16 maakt extra quantisatieronde. Er is geen uitgevoerde HPSS of separation; dat niet toepassen is niet per definitie verkeerd voor gitaartransiënten.
- **Gevolg:** stille aanzetten/decays en stereo/panning kunnen verloren gaan; fouten in tempo-route blijven onzichtbaar.
- **Oplossing:** log input/output metadata (rate/channel/peak/RMS/clipping/trim offsets), geen destructieve compressie standaard. Beoordeel preprocessing via ablation en preserve raw input. Maak exceptions diagnostisch zichtbaar.
- **Prioriteit/complexiteit/impact/zekerheid:** P3; laag-middel; onderhoudbaarheid en randgevallen; configuratie bewezen.
- **Validatie:** fixture-level signal preservation, silence/noise sweeps, decode reproduceerbaarheid.

## 4. Preprocessing: expliciete beoordeling

- **Sample rate:** In `TranscribeOptions` en `ingest` staat 22,05 kHz. `ffmpeg` doet resampling in dezelfde decode-call. Auritab configureert geen filterkwaliteit en inspecteert de oorspronkelijke sample rate niet verder. Dit is een relevante rate voor veel audio-ML, maar kan bovenste harmonischen/transiënten beperken; de werkelijke Basic Pitch frontend bepaalt verdere verwerking. Geen claim dat 22,05 kHz op zichzelf fout is.
- **Mono/stereo:** kanaalreductie vindt al in ffmpeg plaats, waarna `load_mono` nog een kanaalgemiddelde als bestand meerkanaals bleef. Fasecancel is concreet mogelijk. Stereo-informatie voor lead/ritme/pan wordt weggegooid.
- **Normalisatie/dynamiek:** er is geen peak- of loudness-normalisatie of compressor. `min_amplitude=0.10` filtert de door het model gerapporteerde amplitude, dus stille input/partij kan selectief worden verwijderd. Dit zijn twee verschillende kwesties: niet-normaliseren kan modelinputniveau beïnvloeden; amplitude-filter beïnvloedt events na model.
- **Filters/HPSS:** geen bandpass, high-pass, equalizer, HPSS of transient-removal. Geen informatieverlies door een niet-bestaand filter; ook geen bescherming tegen bas/percussie/ritmegitaar.
- **Source separation:** niet aanwezig ondanks roadmap. `--separate` stopt met foutcode; het pad is geen zachte fallback.
- **Artefacten:** resampling/downmix en PCM-16 conversie, trimming en zero padding kunnen rand-/fase-/dynamiek-effecten toevoegen. Er is geen auditlog van vóór/na intermediate waveforms.

## 5. Pitchdetectie, onset en polyfonie

Auritab zelf configureert geen FFT-, STFT-, CQT-window- of hop-parameters. Pitch/onsetdetectie wordt aan Basic Pitch `predict` gedelegeerd; ONNX is alleen runtimekeuze, niet een tweede methode. `model_output` en `_midi` worden bewust genegeerd; er is geen eigen spectral peak-check, harmonische salience, octaafcorrector, pitch smoothing of confidence fusion. MIDI wordt afgerond naar integer en pitch-bend alleen kort opgeslagen.

Dit betekent:

- Geen onafhankelijk meetbare Auritab-FFT-resolutie/tijdresolutie; specificeer modelversie en frontend in runmetadata voordat conclusies over frames/hop worden getrokken.
- Basic Pitch polyfoon betekent niet automatisch correcte meerstemmige gitaartranscriptie. Bas en ritmegitaar tellen mee; de architectuur claimt monofoon MVP in README.
- Geen eigen expliciete octaafdisambiguatie. De harmonischenregel probeert specifieke pitch-intervallen te onderdrukken, maar kan octaafnoten ten onrechte verwijderen en is geen pitch-detector.
- Geen behandeling van afwijkende stemming of cents-contour vóór MIDI-rounding.
- Geen eigen onsettransient-detectie naast modelonsets. Herhaalde noot van dezelfde pitch kan door modelduur, 30 ms clean-dedupe of latere 40 ms cluster/kwantisatie worden samengevoegd.
- Overlap van sustain-resonanties wordt met eventduur-overlapheuristiek behandeld; een aangeslagen nieuwe snaar tijdens eerdere sustain kan harmonisch als duplicaat worden verwijderd.

### Kunnen methoden elkaar aanvullen?

Ja, als **candidate consensus**, niet door outputs blind samen te voegen. Pitchsalience van polyfone Basic Pitch kan worden aangevuld met monofone CREPE/torchcrepe of pYIN op passages die als één melodische stem zijn geselecteerd. Onset/transient detector kan heraanslagen beter lokaliseren. Multipitch estimation kan akkoorden helpen. Maar pYIN/CREPE zijn primair F0/monofone kandidaten, geen drop-in vervanging voor volledige polyfonie; een ensemble van modellen kan systematische fouten delen. Vergelijk per subset en ablate elk model afzonderlijk.

## 6. Gypsy-jazzspecifieke audit

| Aspect                                                        | Huidige ondersteuning                           | Risico/aanpak                                                                                                                                                                                          |
| ------------------------------------------------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Rest-stroke picking / downstroke bij snaarwissel              | Niet gemodelleerd                               | Geen pickrichting/dynamiek per aanslag; niet uit MIDI-pitch alleen afleidbaar                                                                                                                          |
| Snelle arpeggio’s                                             | Geen speciale behandeling                       | 127,7 ms minimum en onsetclustering/1/16-grid zijn direct ongunstig voor korte waarden                                                                                                                 |
| Chromatische benadering/enclosures                            | Geen key/scale filter aanwezig in core          | Positief: geen schaalfilter dat chromatiek expliciet verwijdert; duur-/amplitude-/harmonicsfilters kunnen ze nog wissen                                                                                |
| Diminished/dominant arpeggio’s                                | Geen akkoord-/manouche-model                    | Polyfone notes mogen blijven, maar harmonische heuristic en chord clustering kunnen fout samenvoegen/verwijderen                                                                                       |
| Positiewisselingen                                            | Viterbi handpositie abstractie                  | Geen frase-/speelsnelheid-/vingerzetting-aware kosten                                                                                                                                                  |
| Slides, hammer-ons, pull-offs, trillers, vibrato, grace notes | Niet in scoremodel; bend tuple wordt weggegooid | Microtonale/continu pitch en korte ornamenten verdwijnen of worden losse pitch events                                                                                                                  |
| Sweepachtige bewegingen                                       | Geen technieklabel                              | Events kunnen op grid worden gesnapt/zelfde tick gegroepeerd                                                                                                                                           |
| Swing                                                         | Geen swingratio of swing-aware raster           | Kwart-/zestiende-grid trekt ongelijke swing-subdivisies recht                                                                                                                                          |
| La pompe                                                      | Geen percussieve onset-/instrumentclassificatie | Ritmegitaar blijft in mono; chord strum decay/transients kunnen meerdere pitch-events/artefacten geven                                                                                                 |
| Selmer/Maccaferri-achtige klank                               | Geen akoestisch model/profile                   | Inharmoniciteit, sterke aanslag, resonanties en body/noise zijn niet apart gemodelleerd; testsynth klinkt volgens fixturecommentaar als cleane elektrische gitaar, niet als gevalideerde Selmer-opname |

**Geen key/scale filtering in bestaande kernpipeline** is een belangrijk onderscheid: die correctie verwijderen zou nu niets doen. Scripts voor melodieregels zijn losstaand en worden niet door `pipeline.py` aangeroepen. De ad-hoc `scripts/filter_melody.py` 18–24/63–104 bevat bovendien amplitude-, duur-, bereik- en fretfilters; die kunnen chromatische/hoog-fret manouche-noten uitsluiten als dat script buiten de pipeline wordt gebruikt. Het hanteert duration als scorebeats, niet seconden, hoewel variabelen/commentaar “seconden” zeggen—zie AUR-P0-02.

### AUR-P0-02 — Los filter-script heeft foutieve duursemantiek en geen plek in pipeline

- **Locatie:** `scripts/filter_melody.py` 63–104, met name 73–85; `scripts/filter_melody_exact.py` 42–60.
- **Functies:** `filter_notes`, `filter_exact`.
- **Relevante code:** `b["duration"]` uit score is volgens `model/score.py` 50–53 en 158 in kwartnoten, maar scripts vergelijken dat rechtstreeks met `MIN_DURATION_S=0.25` en benoemen het als seconden. `onset_s` krijgt `b["onset"]` in maatbeats; maatindex ontbreekt in deze als seconden behandelde waarde. In exact-filter wordt `offset_s=onset+dur` op dezelfde onjuiste tijdsbasis gebouwd.
- **Technische uitleg:** dit is een bewezen unit/semantiekfout in analysehulpmiddel, niet in hoofdtranscriptiepipeline. De filterinstellingen selecteren dus op beatduur alsof het seconden zijn en genereren geen echte audio-timestamps. Het script is niet geïmporteerd in app.
- **Gevolg:** ad-hoc vergelijking/output kan onterecht noten als kort/lang labelen en onjuiste timingclaims geven; het kan diagnose van hoofdmodelbias vertekenen.
- **Oplossing:** óf alle scoreduur/onset als kwartnootposities benoemen, óf omrekenen met BPM én maatabsolute positie; scheid scripts van officiële evaluator.
- **Prioriteit/complexiteit/impact/zekerheid:** P0 voor interpretatie van hulpresultaten, geen core-data-loss; laag; bewezen.
- **Validatie:** unit-test beatduur 0,25 bij 120 BPM moet 125 ms zijn; onset van maat 2 moet absolute maatduur omvatten.

## 7. Postprocessing en ablationplan

Huidige hoofdpostprocessing is beperkt tot:

1. Basic Pitch interne eventthresholds (`onset=.5`, `frame=.3`, `minimum_note_length=127.7 ms`),
2. amplitude/duur/range-filter,
3. harmonics-intervalfilter,
4. duplicate-pitch merge binnen 30 ms,
5. onset clustering binnen 40 ms,
6. 16e-kwantisatie/gelijke tick samenvoegen,
7. globale eventduur-afkap op volgende onset,
8. fret-range en speelbaarheid selectie.

Er is geen aparte confidence-filter, key/scale-filter, postprocessor octaafcorrectie, expliciete quantize threshold of pitch smoothing in Auritab-core. De opeenstapeling is wel risicovol: modelduur verwijdert eerst korte noten, amplitude filtert zachte noten, harmonicsregel verwijdert geselecteerde intervallen, clustering vouwt nabije aanslagen samen en fretmapping kan buitenbereiknoten verwijderen. Elke stap moet input/output IDs en verwijderreden leveren.

### Voorgestelde ablations

| Run | Aan/uit of sweep                                    | Meet wat                                     |
| --- | --------------------------------------------------- | -------------------------------------------- |
| A0  | Baseline, volledige huidige keten                   | Referentiescore en eventcounts per stap      |
| A1  | `minimum_note_length` sweep, overige gelijk         | Precision/recall/F1 per nootduur/articulatie |
| A2  | amplitude-filter uit / thresholds sweep             | Precision/recall per velocity/SNR            |
| A3  | harmonicsregel uit, daarna elke intervalgroep apart | FP en missed genuine octave/chord tones      |
| A4  | dedupe 0/10/30/50 ms; behoud raw candidates         | Herhaalde noot onset recall en duplicate FP  |
| A5  | chord tolerance 0/10/20/40 ms en cluster uit        | Onset error en chord-vs-arpeggio confusion   |
| A6  | kwantisatie uit / 1/16 / 1/32 / triplet / swing     | Onset/offset error en event merge/split      |
| A7  | trim/stereo/resample varianten                      | sample/input robustness en absolute timing   |
| A8  | fret DP vs lokale mapping vs expert tab reference   | String/fret accuracy en speelbaarheid apart  |

Vergelijk dezelfde clips met één vaste audio-set; niet per setting de clips opnieuw kiezen. Houd testset ongezien bij parameterkeuze. Rapporteer thresholds, model/backend, libraryversies, inputhash, stemmingslabel, tempo, GPU/CPU, outputs en random seeds.

## 8. Fretboard-mapping en muzieklogica

Standaardstemming wordt als MIDI `(40,45,50,55,59,64)` laag→hoog weergegeven; `high_first()` maakt snaarindex 0 de hoge E-snaar. Kandidaten zijn `midi - open_midi - capo`, fret van 0 t/m `max_fret` (standaard 22). Deze mapping van pitch naar mogelijke posities is rekenkundig consistent met capo als klinkende verhoging; tests controleren standaardstemming, open snaren en capo.

De code berekent kandidaatposities correct als alternatieven, maar weet niet welke snaar in de opname is aangeslagen. Per akkoord worden snaren uniek gehouden en fretspanne beperkt; indien geen vorm wordt gevonden wordt max-span met 2 verruimd, dan greedy geprobeerd. Viterbi loopt globaal over `prepared` eventgroepen. Transition cost bevat positieafstand, kwadratische component en bonus voor dezelfde snaar bij opeenvolgende éénnoot-events, maar kent geen onsetinterval of instrumenttechniek. `top_k=12` en enumeratielimiet 50 000 kunnen kandidaatruimten reduceren; truncatie kan theoretisch afhangen van enumeratievolgorde.

**Aanbeveling:** houd twee problemen uit elkaar:

1. **Werkelijk gespeelde snaar reconstrueren:** alleen oplossen met directe snaar-specifieke akoestische signalen/gelabelde data of video; niet claimen dat pitch-mapping dit herkent.
2. **Alternatieve speelbare tab genereren:** Viterbi/beam search is passend, maar objective moet speeltempo-, vinger-, overgangs-, melodische-context- en stijlfeatures hebben, met meerdere hypotheses en expliciete speelbaarheidscore.

Beam search kan nuttig zijn als kandidaatruimte groot is of n-best uitvoer nodig is; huidige per-event top_k en Viterbi zijn al een DP-aanpak. Een transformer is geen eerste noodzakelijke wijziging zonder benchmarkdata.

## 9. Evaluatie van huidige tests en successcore

- Geen `eval`-CLI, geen `mir_eval`-call en geen gemeten benchmarkresultaten.
- `tests/integration/test_pipeline_synthetic.py` test een zevennoots melody met kwartnoten op 100 BPM, gesynthetiseerd als Karplus–Strong. Dit controleert de eenvoudige route, niet snelle gypsy-jazz, stems, echte opnames, herhaalde aanslag, triolen, swing, distortion, polyfonie of Selmer-timbre.
- Unit tests in `test_clean.py`, `test_rhythm.py`, `test_fret.py` coderen bewust de heuristieken. Ze bewijzen regressiegedrag maar niet dat de heuristiek muziekcorrect is.
- `scripts/compare_pdf_vs_auritab.py` gebruikt handgeschatte onsetstijden/maatvelden en exact pitch+string+fret match. Exact snaar/fret-match straft een alternatieve maar speelbare fingering als transcription failure, terwijl een timingtolerantie van 0,2 sec ruim kan zijn ten opzichte van snelle subdivisies. Matcht niet één-op-één.
- `scripts/filter_first_four.py` gebruikt onsettolerantie 0,5 sec en hergebruikt outputnoten voor meerdere referenties; accuracy is daarom geen note precision/recall/F1.

## 10. Reproduceerbaar benchmarksysteem

### Dataset en provenance

Versiebeheer aparte manifestbestanden: audio-ID + SHA-256, sample rate/channel, annotator/reviewer, bron/licentie, instrument/timbre, tempo/maat/swing, tuning/capo, annotatieversie, annotatiezekerheid. Houd originele audio en gescheiden stems gescheiden. Split per opname/speler/compositie (niet random noten) om leakage te vermijden. Laat lastige labels dubbel annoteren; noteer inter-annotator agreement.

### Metrics

Gebruik waar passend `mir_eval.transcription`-metrics (installeren expliciet als eval-extra, niet impliciet lock-only):

- **Note precision/recall/F1:** note-event matching met vooraf geregistreerde pitch-/onset-/offsettoleranties. Rapporteer meerdere onsettoleranties, waaronder een strakke absolute millisecondegrens passend bij snelle passages; geen enkele tolerantie verstoppen in één score.
- **Onset accuracy/error:** mediane absolute onset error en percentage binnen 25/50 ms; meet matching met onset-only en onset+pitch afzonderlijk.
- **Offset accuracy/error:** matched-note offset absolute error; interpretatie voor gitaardecay apart van afgeslagen/nootduur ground truth.
- **Pitch accuracy:** pitch correctness bij gematchte onset; aparte cents-contour en integer-semitone resultaten.
- **Octave error rate:** aandeel pitch-mismatches met exact ±12/±24 semitonen.
- **False positive rate / missed note rate:** FP / predicted notes en FN / reference notes (definities expliciet); rapporteer per clip en micro/macro gemiddelden.
- **String accuracy en fret accuracy:** alleen subset met werkelijk gespeelde snaar/fretlabels. Rapporteer string exact, fret exact en joint exact; onderscheid prediction van alternatief speelbare tab.
- **Playability score:** vooraf gespecificeerde constraint-/transitionkost (span, bereik, positieafstand per tijd, onmogelijke simultane snaarassignments) plus geblindeerde expertbeoordeling. Niet hetzelfde als pitchaccuracy.
- Rapporteer ook event split/merge rate, tempo-octave error en percentage clips zonder output.

`mir_eval` laat timingtoleranties toe maar een enkele nootmatching-score kan string/fret of speelbaarheid niet evalueren; bereken die apart. Voorkom één prediction voor meerdere referenties (bipartite/standaard note matching).

### Verplichte strata

1. Geïsoleerde leadgitaar.
2. Lead plus ritmegitaar/la pompe.
3. Volledige ensembleopname incl. bas/drums.
4. Langzaam, middelmatig, snel (bijv. strata rond <180, 180–240, >240 BPM; definieer echte metrische beat).
5. Zestienden, triolen en swingfrases apart.
6. Herhaalde zelfde-pitch aanslagen.
7. Chromatische passages, enclosures, diminished- en dominant-arpeggio’s.
8. Slides/bends/hammer-ons/pull-offs/vibrato/grace notes.
9. Instrument-/opnametimbre waaronder Selmer/Maccaferri, clean elektrisch, akoestisch en verschillende microfoonposities.

Alle numerieke grenzen hierboven zijn **voorgestelde protocolkeuzes**, geen bestaande meetresultaten.

### Testresultaat in deze audit

Uitgevoerd: `python -m pytest tests/unit/test_clean.py tests/unit/test_rhythm.py tests/unit/test_tuning.py` → **37 passed**. Daarna uitgebreid met fretmodule: `python -m pytest tests/unit/test_fret.py tests/unit/test_rhythm.py tests/unit/test_clean.py tests/unit/test_tuning.py` → **51 passed**.

De volledige unit-suite is geprobeerd, maar testcollectie faalde in huidige systeem-Python 3.14 vanwege ontbrekend `auritab` importpad en/of `mido`. Met `PYTHONPATH=src` bleven CLI/export-tests door ontbrekend `mido` oncollectable. Er is geen `.venv` aanwezig en `pyproject.toml` vereist Python 3.11; volledige suite/integratiemodeltest is dus niet als groen bevestigd. Dit is omgevingsbeperking, geen bewijs van applicatiefout. Applicatiecode is niet gewijzigd.

## 11. Alternatieve technologie — alleen met concrete aanleiding

| Technologie                                    | Mogelijke rol                           | Beoordeling/advies                                                                                                                                                                                                                  |
| ---------------------------------------------- | --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Basic Pitch**                                | Huidige polyfone note-event basis       | Eerst houden als baseline; concrete pijnpunten zijn te lange min-duur, mixinput en ontbrekende evaluatie. Eerst parameters/ablation isoleren, niet blind vervangen.                                                                 |
| **CREPE / torchcrepe**                         | F0 voor geïsoleerde monofone lead       | Kandidaat als complement of solo-mode. Bij akkoorden geen adequate volledige multipitch-oplossing; vraagt onsets/voicing en kalibratie.                                                                                             |
| **pYIN**                                       | Monofone F0 met voicing                 | Zelfde monofoon-voorwaarde; kan sustained lead versterken, minder geschikt voor akkoord- of volledige mixtranscriptie.                                                                                                              |
| **Demucs**                                     | Lead-/gitaarstemkandidaat uit ensemble  | Technisch relevante proef omdat scheiding aantoonbaar ontbreekt. Geen garantie: ritmegitaar en lead kunnen in één guitar stem blijven, of transiënten/pitches kunnen verdwijnen. Meet voor/na.                                      |
| **GuitarSet**                                  | Dataset met gitaaropnamen en annotaties | Relevante externe start voor benchmark/training indien gebruik/licentie/labels passen. Niet zonder manouche-dekking als representatief voor Gypsy Jazz claimen; annotaties en splits controleren.                                   |
| **Guitar-specifieke modellen / GAPS**          | Pitch + mogelijk snaar/fret             | Potentieel nuttig voor de kern-domeinmismatch, maar licentie, reproduceerbare weights, dataset/timbre match en splits eerst auditen. Voor werkelijk gespeelde string/fret is dit directer relevant dan alleen F0.                   |
| **Transformer-transcriptie**                   | Contextuele polyfone patronen           | R&D na dataset/benchmark. Groter model alleen is geen oplossing voor onjuiste labels, mixbronambiguïteit of verlies door postprocessing.                                                                                            |
| **Multipitch estimation**                      | Akkoorden/overlappende partijen         | Relevante kandidaat; test op volledige pitchset met octave/false-positive analyses. Vervangt geen onset- en snaartoewijzing.                                                                                                        |
| **Modelensemble**                              | Complementaire kandidaatnotengeneratie  | Alleen probabilistisch/consensus-aware en met ablation. Blind union verhoogt vaak kandidaatvolume/false positives.                                                                                                                  |
| **Gypsy-jazz fine-tuning / synthetische data** | Domeindekking, ornamenten, speelstijl   | Pas na handmatig gelabelde echte testset. Synths moeten realistische aanslag/decay/inharmoniciteit/snaarkruising, room/mics, timing, articulaties en mix bevatten; synthetisch resultaat kan niet gelden als echte opnamebenchmark. |

## 12. Quick wins en structurele verbeteringen

### Quick wins (zonder nu code aan te passen)

1. Voor snelle geïsoleerde frases `--min-note-ms` als gecontroleerde parameter sweep gebruiken; huidige default niet als universele waarheid zien.
2. Gebruik geen ad-hoc `filter_melody.py` output als evaluator zolang duur/onset-eenheden niet zijn hersteld.
3. Noteer expliciet monofoon/isolated input; draai mixed-source recordings niet alsof source separation plaatsvindt.
4. Bewaar `--workdir` artefacten en audio-identiteit tijdens diagnostiek; run dezelfde clips met vaste parameters.
5. Rapporteer `confidence` voorlopig als model amplitude/proxy, niet als gecalibreerde nootkans.

### Structurele verbeteringen

- Introduceer event provenance en per-stage candidate ledger: input-id, behouden/verwijderd, reason, parameter, model/backend.
- Houd raw audio, stereo, resampled mono en events apart op disk; hash en pipeline-versie in scoremetadata.
- Splits duur-, amplitude-, harmonische- en dedupe filters los van modeladapter.
- Behoud floating-point onset, offset en pitchcurve tot export; kwantisatie is afgeleide view, niet destructieve bron.
- Maak evaluator/dataset vóór grootschalige modelwijzigingen.
- Scheid pitch transcription, source/voice assignment, rhythm inference en fingering optimization in outputs en metrics.

## 13. Gefaseerd implementatieplan

**Fase A — meetbaarheid en semantics (eerst)**

1. Maak referentieset/manifest, handmatig gevalideerde annotaties, matching metrics en pipeline metadata.
2. Fix/normaliseer eenheden in hulpmiddelscripts; test absolute timestamps en trim offset.
3. Voeg per-event provenance/verwijderredenen toe; definieer amplitude vs confidence.

**Fase B — recall en timing zonder modelwissel** 4. Ablate/sweep Basic Pitch minimumduur, frame/onset threshold, amplitude/duration filters, clean harmonic/dedupe rules. 5. Bewaar detectoronsets; maak clustering/quantization configureerbaar en non-destructief; voeg triplet/swing/downbeat mode toe. 6. Test stereo/downmix en trim/resampling op gecontroleerde fixtures.

**Fase C — realistische bron en stijl** 7. Bouw afzonderlijke subsets voor solo, pompe-duo en ensemble; pas bronseparatie als optionele candidate route toe en meet verlies. 8. Verzamel echte Jazz Manouche annotaties (chromatiek, snelle arpeggio’s, herhalingen, articulaties, Selmer-timbre); benchmark playback/labels door gitarist. 9. Verrijk scoremodel met pitchbend/technique candidates en expliciete onzekerheid.

**Fase D — tabkwaliteit en R&D** 10. Verbeter playability objective, n-best fingering, tempo-afhankelijke overgangskosten en expertbeoordeling. 11. Vergelijk Basic Pitch vs monofoon F0/hybride/multipitch/guitar-specific models op vaste testset. 12. Fine-tune/transformer pas bij voldoende gelabelde data en gescheiden train/validation/test-opnames.

## 14. De vijf wijzigingen die ik als eerste adviseer

1. **Benchmark harness en representatieve ground truth (AUR-P0-01).** Zonder dit kan geen wijziging objectief als nauwkeurigheidsverbetering worden aangeduid; voorkomt optimaliseren op synthetische kwartnoten.
2. **Duration-threshold ablation met snelle noten (AUR-P1-01).** De 127,7 ms instelling botst rekenkundig direct met snelle achtsten, zestienden en triolen; dit is de meest concrete waarschijnlijke bron van gemiste manouche-noten.
3. **Onset-events behouden en kwantisatie/clustering loskoppelen (AUR-P1-02).** Voorkomt dat snelle opeenvolgende noten irreversibel als akkoord of één tick worden weergegeven; nodig voor betrouwbare timingmetrics.
4. **Amplitude en confidence semantisch scheiden (AUR-P1-03).** Voorkomt dat zwakke echte noten op basis van een ongeldige kansinterpretatie worden verwijderd en maakt onzekerheid toetsbaar.
5. **Harmonischenregel als kandidaat/ablation behandelen (AUR-P1-04).** Beschermt echte octaven, dubbelgrepen en arpeggio’s; de huidige relatieve-amplitude-heuristiek heeft geen onafhankelijke grondtoonbewijs.

Bronseparatie is een belangrijke volgende stap voor gemixte input, maar krijgt pas na die vijf een implementatieadvies: de gebruiker moet het inputdomein eerst expliciet kiezen en separatoruitvoer moet tegen de directe-modelbaseline worden gemeten. Vervang Basic Pitch niet voordat bovenstaande stappen een concreet, dataset-gesegmenteerd tekort aantonen.
