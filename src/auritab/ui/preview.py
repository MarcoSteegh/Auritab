"""Alleen-lezen browserpreview van een Auritab-score."""

from __future__ import annotations

import html
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from auritab.model.score import Score
from auritab.util.tuning import midi_to_name


def preview_payload(score: Score, path: Path) -> dict[str, Any]:
    num, den = score.time_signature
    tuning_names = score.tuning.note_names()
    measures: list[dict[str, Any]] = []
    for measure in sorted(score.measures, key=lambda m: m.index):
        events: list[dict[str, Any]] = []
        for event_index, event in enumerate(measure.beats, start=1):
            notes: list[dict[str, Any]] = []
            for note_index, note in enumerate(event.notes, start=1):
                notes.append(
                    {
                        "note_index": note_index,
                        "string": note.string,
                        "fret": note.fret,
                        "midi": note.midi,
                        "pitch_name": midi_to_name(note.midi),
                        "velocity": note.velocity,
                        "confidence": note.confidence,
                    }
                )
            events.append(
                {
                    "event_index": event_index,
                    "onset": event.onset,
                    "duration": event.duration,
                    "tie_start": event.tie_start,
                    "tie_stop": event.tie_stop,
                    "notes": notes,
                }
            )
        measures.append({"index": measure.index + 1, "event_count": len(events), "events": events})
    return {
        "schema": "auritab.score-preview/1",
        "file": str(path),
        "title": score.title,
        "source": score.source,
        "tempo_bpm": score.tempo,
        "time_signature": [num, den],
        "beats_per_measure": score.beats_per_measure,
        "capo": score.capo,
        "tuning_name": score.tuning.name,
        "tuning_low_to_high": tuning_names,
        "tuning_high_to_low": list(reversed(tuning_names)),
        "n_strings": score.tuning.n_strings,
        "n_measures": len(score.measures),
        "n_notes": score.n_notes,
        "measures": measures,
    }


def render_score_preview_html(payload: dict[str, Any]) -> str:
    data_json = (
        json.dumps(payload, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    file_name = html.escape(str(payload.get("file", "")), quote=True)
    template = """<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy"
        content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';">
  <title>Auritab score preview</title>
  <style>
    :root {
      --paper: #f5f2eb;
      --surface: #fffdf9;
      --surface-alt: #faf8f2;
      --ink: #202622;
      --ink-soft: #4b554f;
      --muted: #6c7670;
      --border: #ded8cb;
      --border-soft: #eae5da;
      --accent: #1d6b58;
      --accent-dark: #145344;
      --accent-soft: #e6f2ec;
      --accent-line: #96c4b4;
      --shadow: 0 1px 2px rgba(32, 38, 34, 0.04), 0 8px 28px rgba(32, 38, 34, 0.05);
      --radius: 14px;
      --row-h: 48px;
      --label-w: 92px;
      --block-gap: 12px;
    }
    * { box-sizing: border-box; }
    html { background: var(--paper); }
    body {
      margin: 0;
      color: var(--ink);
      background:
        radial-gradient(circle at 12% 0%, rgba(29, 107, 88, 0.06), transparent 38%),
        radial-gradient(circle at 92% 8%, rgba(173, 100, 42, 0.04), transparent 34%),
        var(--paper);
      font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }
    button, select, input { font: inherit; }
    :focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
    code {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.9em;
    }
    .topbar {
      border-bottom: 1px solid var(--border);
      background: rgba(255, 253, 249, 0.85);
    }
    .topbar-inner {
      max-width: 1380px;
      margin: 0 auto;
      padding: 14px 28px;
      display: flex;
      align-items: center;
      gap: 14px;
      flex-wrap: wrap;
    }
    .brand { display: flex; align-items: center; gap: 11px; font-weight: 700; font-size: 1.05rem; }
    .brand-mark {
      width: 30px; height: 26px; display: grid;
      align-content: space-between; padding: 3px 0;
    }
    .brand-mark i { display: block; height: 1.5px; border-radius: 2px; background: var(--accent); }
    .brand-mark i:nth-child(2n) { opacity: 0.65; }
    .topbar-sub { color: var(--muted); font-size: 0.88rem; }
    .status-badge {
      margin-left: auto;
      display: inline-flex; align-items: center; gap: 7px;
      padding: 5px 12px; border-radius: 999px;
      background: var(--accent-soft); color: var(--accent-dark);
      border: 1px solid var(--accent-line);
      font-size: 0.8rem; font-weight: 650;
    }
    .status-badge::before {
      content: ""; width: 7px; height: 7px; border-radius: 50%;
      background: var(--accent);
    }
    .layout {
      max-width: 1380px; margin: 0 auto; padding: 26px 28px 20px;
      display: grid; grid-template-columns: minmax(0, 1fr) 326px;
      gap: 22px; align-items: start;
    }
    .card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); box-shadow: var(--shadow);
    }
    .score-card { padding: 22px 24px 20px; min-width: 0; }
    .intro {
      display: flex; align-items: baseline; justify-content: space-between;
      gap: 16px; flex-wrap: wrap; margin-bottom: 18px;
    }
    .intro h1 { margin: 0; font-size: 1.5rem; letter-spacing: -0.02em; font-weight: 680; }
    .intro p { margin: 3px 0 0; color: var(--muted); font-size: 0.88rem; }
    .file-line code { color: var(--ink-soft); overflow-wrap: anywhere; }
    .meta-chips { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .chip {
      padding: 4px 10px; border-radius: 8px;
      background: var(--surface-alt); border: 1px solid var(--border-soft);
      color: var(--ink-soft); font-size: 0.82rem; max-width: 420px;
    }
    .chip strong { color: var(--ink); font-weight: 650; }
    .nav-row, .view-row {
      display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
      padding: 12px 14px; border: 1px solid var(--border-soft);
      border-radius: 11px; background: var(--surface-alt);
    }
    .nav-row { margin-bottom: 12px; }
    .view-row { margin-bottom: 20px; }
    .nav-label, .view-label {
      font-size: 0.8rem; font-weight: 650; color: var(--muted);
      text-transform: uppercase; letter-spacing: 0.06em;
    }
    .nav-btn {
      width: 32px; height: 32px; border-radius: 9px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); cursor: pointer;
      display: grid; place-items: center; font-size: 1rem; line-height: 1;
      transition: border-color 0.15s, color 0.15s, background 0.15s;
    }
    .nav-btn:hover:not(:disabled) {
      border-color: var(--accent-line); color: var(--accent-dark); background: var(--accent-soft);
    }
    .nav-btn:disabled { opacity: 0.4; cursor: default; }
    .view-select {
      padding: 5px 10px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink); font-size: 0.85rem; font-weight: 600;
    }
    .range-info {
      font-size: 0.8rem; color: var(--ink-soft); font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .spacing-input { width: 96px; accent-color: var(--accent); cursor: pointer; }
    .measure-list { display: flex; gap: 6px; flex-wrap: wrap; }
    .measure-btn {
      padding: 6px 13px; border-radius: 9px; border: 1px solid var(--border);
      background: var(--surface); color: var(--ink-soft);
      font-size: 0.88rem; font-weight: 600; cursor: pointer; transition: all 0.15s;
    }
    .measure-btn:hover { border-color: var(--accent-line); color: var(--accent-dark); }
    .measure-btn[aria-current="true"] {
      background: var(--accent); border-color: var(--accent); color: #fff;
      box-shadow: 0 2px 6px rgba(29, 107, 88, 0.22);
    }
    .measure-heading {
      display: flex; align-items: baseline; justify-content: space-between;
      gap: 12px; flex-wrap: wrap; margin-bottom: 10px;
    }
    .measure-heading h2 {
      margin: 0; font-size: 1.08rem; font-weight: 650; letter-spacing: -0.01em;
    }
    .measure-heading span { font-size: 0.84rem; color: var(--muted); }
    .tab-frame {
      border: 1px solid var(--border-soft); border-radius: 12px;
      background: linear-gradient(180deg, #fffefb, #fbf9f3);
      padding: 16px 18px 14px;
      max-height: 72vh;
      overflow: auto;
    }
    .tab-scroll { min-width: 100%; }
    .measure-stack {
      display: grid;
      gap: var(--block-gap);
    }
    .tab-system {
      border: 1px solid var(--border-soft);
      border-radius: 10px;
      background: rgba(255, 255, 255, 0.6);
      padding: 8px 0 10px;
    }
    .system-head {
      display: grid; grid-template-columns: var(--label-w) minmax(0, 1fr);
      align-items: end; margin-bottom: 6px;
    }
    .system-hint { font-size: 0.7rem; color: var(--muted); padding-left: 4px; padding-bottom: 2px; }
    .measure-numbers { position: relative; height: 46px; }
    .measure-slot { position: absolute; top: 0; }
    .measure-pick {
      position: absolute; top: 0; left: 50%; transform: translateX(-50%);
      border: 0; background: transparent; color: var(--ink-soft);
      font-size: 0.86rem; font-weight: 680; cursor: pointer;
      padding: 2px 8px; border-radius: 6px; white-space: nowrap;
    }
    .measure-pick:hover { background: var(--surface-alt); color: var(--accent-dark); }
    .measure-pick[aria-current="true"] {
      background: var(--accent-soft); color: var(--accent-dark);
    }
    .beat-ticks { position: absolute; left: 0; right: 0; bottom: 0; height: 20px; }
    .ruler-tick {
      position: absolute; bottom: 0; transform: translateX(-50%);
      font-size: 0.72rem; font-weight: 600; color: var(--muted);
      display: flex; flex-direction: column; align-items: center; gap: 3px;
      white-space: nowrap;
    }
    .ruler-tick::after { content: ""; width: 1px; height: 6px; background: var(--border); }
    .tab-grid {
      display: grid; grid-template-columns: var(--label-w) minmax(0, 1fr); align-items: start;
    }
    .string-labels { position: relative; }
    .string-label {
      position: absolute; left: 0; right: 10px; height: var(--row-h);
      display: flex; align-items: center; justify-content: flex-end; gap: 7px;
      color: var(--ink-soft);
    }
    .string-label .pitch {
      font-size: 0.88rem; font-weight: 700;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .string-label .ord { font-size: 0.7rem; color: var(--muted); font-variant-numeric: tabular-nums; }
    .system-lanes { position: relative; min-width: 0; }
    .measure-region {
      position: absolute; top: -4px; bottom: -4px; border-radius: 6px;
      pointer-events: none;
    }
    .measure-region.is-selected {
      background: rgba(230, 242, 236, 0.42);
      border-left: 1px solid rgba(29, 107, 88, 0.28);
      border-right: 1px solid rgba(29, 107, 88, 0.28);
    }
    .staff-line {
      position: absolute; left: 0; right: 0; height: 1.5px;
      background: #c9c2b3; border-radius: 2px;
    }
    .staff-line.accent-line { background: #b5ab98; }
    .beat-line {
      position: absolute; top: -4px; bottom: -4px; width: 1px;
      background: rgba(110, 120, 112, 0.14);
    }
    .measure-end-line {
      position: absolute; top: -4px; bottom: -4px; width: 2px;
      background: #9b9384; border-radius: 1px;
    }
    .onset-line {
      position: absolute; top: -4px; bottom: -4px; width: 1px;
      background: rgba(29, 107, 88, 0.22);
    }
    .onset-line.is-active {
      border-left: 1.5px dashed rgba(29, 107, 88, 0.6);
      background: transparent;
    }
    .event-column {
      position: absolute; top: 0; bottom: 0; border-radius: 10px;
      background: rgba(29, 107, 88, 0.035); pointer-events: none;
    }
    .event-column.is-active { background: rgba(29, 107, 88, 0.085); }
    .string-guide {
      position: absolute; height: var(--row-h);
      background: rgba(29, 107, 88, 0.055); border-radius: 6px; pointer-events: none;
    }
    .shift-link {
      position: absolute; height: 2px; border-radius: 2px;
      background: rgba(29, 107, 88, 0.55); pointer-events: none;
    }
    .note-btn {
      position: absolute; transform: translate(-50%, -50%);
      min-width: 30px; height: 30px; padding: 0 6px; border-radius: 8px;
      border: 1.5px solid transparent; background: var(--surface); color: var(--ink);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 0.94rem; font-weight: 700; font-variant-numeric: tabular-nums;
      cursor: pointer; z-index: 2;
      box-shadow: 0 0 0 3px var(--surface), 0 1px 3px rgba(32, 38, 34, 0.09);
      transition: transform 0.12s, background 0.12s, border-color 0.12s, box-shadow 0.12s;
    }
    .note-btn:hover {
      border-color: var(--accent-line); transform: translate(-50%, -50%) scale(1.08);
    }
    .note-btn[aria-pressed="true"] {
      background: var(--accent); border-color: var(--accent-dark); color: #fff;
      box-shadow: 0 0 0 3px var(--surface), 0 3px 10px rgba(29, 107, 88, 0.28);
      transform: translate(-50%, -50%) scale(1.1); z-index: 3;
    }
    .note-btn[aria-pressed="true"]::after {
      content: ""; position: absolute; inset: -5px; border-radius: 11px;
      border: 1px dashed rgba(29, 107, 88, 0.45); pointer-events: none;
    }
    .empty-measure {
      position: absolute; top: calc(50% - 22px);
      text-align: center; color: var(--muted); font-size: 0.9rem;
    }
    .tab-caption {
      margin: 14px 2px 0; display: flex; gap: 8px; align-items: flex-start;
      font-size: 0.8rem; color: var(--muted);
    }
    .tab-caption strong { color: var(--ink-soft); font-weight: 600; }
    .dot {
      flex: 0 0 auto; width: 6px; height: 6px; border-radius: 50%;
      background: var(--accent-line); margin-top: 7px;
    }
    .detail-card { padding: 22px 20px 20px; position: sticky; top: 20px; }
    .eyebrow {
      font-size: 0.74rem; font-weight: 700; letter-spacing: 0.08em;
      text-transform: uppercase; color: var(--accent); margin-bottom: 12px;
    }
    .pitch-display {
      display: flex; align-items: baseline; gap: 10px;
      padding-bottom: 16px; border-bottom: 1px solid var(--border-soft);
    }
    .pitch-big {
      font-size: 2.5rem; line-height: 1; font-weight: 700;
      letter-spacing: -0.03em; color: var(--ink);
    }
    .pitch-sub { font-size: 0.84rem; color: var(--muted); }
    .fact-list { margin: 16px 0 0; display: grid; gap: 12px; }
    .fact { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
    .fact dt { color: var(--muted); font-size: 0.85rem; }
    .fact dd {
      margin: 0; text-align: right; font-weight: 620; font-size: 0.93rem; color: var(--ink);
    }
    .fact dd small { display: block; font-weight: 400; font-size: 0.76rem; color: var(--muted); }
    .time-note {
      margin-top: 16px; padding: 10px 12px; border-radius: 9px;
      background: var(--surface-alt); border: 1px solid var(--border-soft);
      font-size: 0.8rem; color: var(--ink-soft);
    }
    .readonly-note {
      margin-top: 16px; padding: 12px 13px; border-radius: 10px;
      background: var(--accent-soft); border: 1px solid var(--accent-line);
      font-size: 0.8rem; color: var(--accent-dark);
      display: flex; gap: 9px; align-items: flex-start;
    }
    .readonly-note strong { font-weight: 680; }
    .status-dot {
      flex: 0 0 auto; width: 7px; height: 7px; border-radius: 50%;
      background: var(--accent); margin-top: 6px;
    }
    details.tech {
      margin-top: 16px; border-top: 1px solid var(--border-soft); padding-top: 12px;
    }
    details.tech summary {
      cursor: pointer; font-size: 0.85rem; font-weight: 600;
      color: var(--ink-soft); list-style: none; display: flex; align-items: center; gap: 7px;
    }
    details.tech summary::-webkit-details-marker { display: none; }
    details.tech summary::before {
      content: "\\25b8"; color: var(--muted); font-size: 0.8rem; transition: transform 0.15s;
    }
    details.tech[open] summary::before { transform: rotate(90deg); }
    .tech-body { margin-top: 10px; display: grid; gap: 7px; font-size: 0.8rem; color: var(--muted); }
    .tech-row { display: flex; justify-content: space-between; gap: 10px; }
    .tech-row strong { color: var(--ink-soft); font-weight: 600; font-variant-numeric: tabular-nums; }
    .tech-caveat { margin: 6px 0 0; font-size: 0.75rem; line-height: 1.45; color: var(--muted); }
    .limits {
      max-width: 1380px; margin: 0 auto 20px; padding: 16px 20px;
      border-radius: 12px; background: rgba(255, 253, 249, 0.72);
      border: 1px solid var(--border-soft); display: flex; gap: 18px;
      flex-wrap: wrap; align-items: baseline; font-size: 0.82rem; color: var(--ink-soft);
    }
    .limits strong { font-weight: 650; color: var(--ink); }
    .limits ul {
      margin: 0; padding-left: 18px; display: flex; gap: 6px 22px;
      flex-wrap: wrap; list-style: "· ";
    }
    .limits li { padding-left: 2px; }
    .footer {
      max-width: 1380px; margin: 0 auto; padding: 0 28px 28px;
      font-size: 0.76rem; color: var(--muted);
    }
    @media (max-width: 980px) {
      .layout { grid-template-columns: 1fr; }
      .detail-card { position: static; }
    }
    @media (max-width: 640px) {
      :root { --label-w: 68px; --row-h: 42px; }
      .layout { padding: 16px 14px; }
      .score-card { padding: 16px 14px; }
      .topbar-inner { padding: 12px 14px; }
      .status-badge { margin-left: 0; }
      .string-label .ord { display: none; }
      .limits, .footer { margin-left: 14px; margin-right: 14px; padding-left: 14px; padding-right: 14px; }
    }
    @media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand" aria-label="Auritab">
        <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i></span>
        <span>Auritab</span>
      </div>
      <span class="topbar-sub">Lokale scorepreview · vier maten per TAB-systeem</span>
      <span class="status-badge">Alleen bekijken</span>
    </div>
  </header>

  <main class="layout">
    <section class="card score-card" aria-label="Tablatuurweergave">
      <div class="intro">
        <div>
          <h1 id="scoreTitle"></h1>
          <p id="scoreSubtitle"></p>
          <p class="file-line">Bestand: <code>__FILE__</code></p>
        </div>
        <div class="meta-chips" id="metaChips"></div>
      </div>

      <nav class="nav-row" aria-label="Maatnavigatie">
        <span class="nav-label">Maten</span>
        <button class="nav-btn" id="prevMeasure" type="button" aria-label="Vorige maat">&#8249;</button>
        <div class="measure-list" id="measureList"></div>
        <button class="nav-btn" id="nextMeasure" type="button" aria-label="Volgende maat">&#8250;</button>
      </nav>

      <div class="view-row" aria-label="Zichtbare maten">
        <label class="view-label" for="rangeSelect">Zichtbare maten</label>
        <select class="view-select" id="rangeSelect">
          <option value="8">8 maten</option>
          <option value="16">16 maten</option>
          <option value="24">24 maten</option>
          <option value="32">32 maten</option>
          <option value="40">40 maten</option>
          <option value="0">Alle maten</option>
        </select>
        <button class="nav-btn" id="prevBlock" type="button" aria-label="Vorig blok">&#8249;</button>
        <span class="range-info" id="rangeInfo"></span>
        <button class="nav-btn" id="nextBlock" type="button" aria-label="Volgend blok">&#8250;</button>
        <label class="view-label" for="spacingRange">Maatafstand</label>
        <input class="spacing-input" id="spacingRange" type="range"
               min="0" max="48" step="4" value="12">
        <span class="range-info" id="spacingInfo">12 px</span>
      </div>

      <div class="measure-heading">
        <h2 id="measureTitle"></h2>
        <span id="measureSummary"></span>
      </div>

      <div class="tab-frame" id="tabFrame">
        <div class="tab-scroll" id="tabScroll">
          <div class="measure-stack" id="measureStack" role="group"
               aria-label="TAB-systemen met vier maten per systeem"></div>
        </div>
      </div>

      <div class="tab-caption">
        <span class="dot" aria-hidden="true"></span>
        <span><strong>Schematische plaatsing:</strong> events staan op hun opgeslagen
          <em>onset</em> (kwartnoten vanaf de maatstart). Vier opeenvolgende maten staan op
          één TAB-systeem met doorlopende snaarlijnen, verticale maatstrepen en maatnummers
          erboven; daaronder volgt het volgende systeem. Maat-, event- en nootindexen zijn
          <strong>1-based</strong>; <code>string</code> is <strong>0-based</strong> met
          <code>string 0</code> als hoogste snaar. Dit is geen audio-synchronisatie en geen
          volledige ritmenotatie. Kies het aantal zichtbare maten of "Alle maten". Staan meerdere noten
          dicht bij elkaar op dezelfde snaar, dan wijkt een fretnummer iets uit naar rechts;
          de lijn naar de exacte onset-lijn en het detailpaneel tonen de opgeslagen positie.
          Klik op een fretnummer of maatnummer om een noot te bekijken; de weergave scrollt
          daarbij niet automatisch.</span>
      </div>
    </section>

    <aside class="card detail-card" aria-label="Geselecteerde noot">
      <div class="eyebrow">Geselecteerde noot</div>
      <div class="pitch-display">
        <span class="pitch-big" id="pitchBig"></span>
        <span class="pitch-sub">klinkende toonhoogte</span>
      </div>

      <dl class="fact-list">
        <div class="fact"><dt>Snaar</dt><dd id="factString"></dd></div>
        <div class="fact"><dt>Fret</dt><dd id="factFret"></dd></div>
        <div class="fact"><dt>Positie</dt><dd id="factPosition"></dd></div>
      </dl>

      <div class="time-note" id="timeNote"></div>

      <div class="readonly-note">
        <span class="status-dot" aria-hidden="true"></span>
        <span><strong>Alleen bekijken.</strong> Bewerken, opslaan en exporteren zijn niet
          beschikbaar in deze preview.</span>
      </div>

      <details class="tech" id="techDetails">
        <summary>Technische details</summary>
        <div class="tech-body">
          <div class="tech-row">
            <span>string (0-based, 0 = hoogste snaar)</span><strong id="techString"></strong>
          </div>
          <div class="tech-row"><span>fret</span><strong id="techFret"></strong></div>
          <div class="tech-row"><span>midi</span><strong id="techMidi"></strong></div>
          <div class="tech-row"><span>velocity (modelwaarde)</span><strong id="techVelocity"></strong></div>
          <div class="tech-row">
            <span>model-confidence (modelwaarde)</span><strong id="techConfidence"></strong>
          </div>
          <p class="tech-caveat">Velocity en confidence zijn modelwaarden uit de score;
            confidence is geen gekalibreerde zekerheid en geen belofte over juistheid.</p>
        </div>
      </details>
    </aside>
  </main>

  <section class="limits" aria-label="Beperkingen">
    <strong>Beperkingen</strong>
    <ul>
      <li>één impliciete partij</li>
      <li>geen audio-afstemming of volledige ritmenotatie</li>
      <li>geen bends, slides, hammer-ons of pull-offs in het scoremodel</li>
    </ul>
  </section>
  <footer class="footer">Lokale, alleen-lezen preview · geen netwerkverzoeken ·
    geen bestandswijzigingen.</footer>

  <script type="application/json" id="score-data">__DATA__</script>
  <script>
    (function () {
      "use strict";
      const DATA = JSON.parse(document.getElementById("score-data").textContent);
      const ROW_H = 48;
      const EDGE = 30;
      const NOTE_MIN_GAP = 34;
      const MEASURES_PER_SYSTEM = 4;
      const beats = DATA.beats_per_measure;
      const $ = (id) => document.getElementById(id);

      function fmt(value) {
        return Number(value).toFixed(3).replace(/0+$/, "").replace(/\\.$/, "").replace(".", ",");
      }

      function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = String(text);
        return node;
      }

      function xForOnset(onset, width) {
        const usable = Math.max(width - 2 * EDGE, 1);
        return EDGE + (onset / beats) * usable;
      }

      // 0 betekent "Alle maten"; anders een venster van maximaal range maten.
      const state = { measure: 0, event: 0, note: 0, range: 8, windowStart: 0, spacing: 12 };

      function visibleCount() {
        return state.range === 0
          ? DATA.measures.length
          : Math.min(state.range, DATA.measures.length);
      }

      function clampWindow(includeSelected) {
        const count = visibleCount();
        if (state.range === 0 || count >= DATA.measures.length) {
          state.windowStart = 0;
          return;
        }
        const maxStart = DATA.measures.length - count;
        state.windowStart = Math.max(0, Math.min(state.windowStart, maxStart));
        if (includeSelected &&
            (state.measure < state.windowStart || state.measure >= state.windowStart + count)) {
          state.windowStart = Math.max(0, Math.min(
            Math.floor(state.measure / count) * count, maxStart
          ));
        }
      }

      function visibleIndexes() {
        const count = visibleCount();
        const result = [];
        for (let i = state.windowStart; i < state.windowStart + count; i++) result.push(i);
        return result;
      }

      function initStatic() {
        $("scoreTitle").textContent = DATA.title || "Auritab score";
        $("scoreSubtitle").textContent = DATA.source ? "Bron: " + DATA.source : "Lokale scorepreview";
        const chips = [
          ["Maatsoort", DATA.time_signature.join("/")],
          ["Tempo", DATA.tempo_bpm + " BPM"],
          ["Capo", DATA.capo],
          ["Snaren", DATA.n_strings],
          ["Stemming", DATA.tuning_name + " · " + DATA.tuning_high_to_low.join("-") + " (hoog → laag)"]
        ];
        const meta = $("metaChips");
        for (const [label, value] of chips) {
          const chip = el("span", "chip");
          chip.append(el("strong", null, label + ": "), document.createTextNode(String(value)));
          meta.appendChild(chip);
        }
        const list = $("measureList");
        DATA.measures.forEach((_m, idx) => {
          const btn = el("button", "measure-btn", "Maat " + (idx + 1));
          btn.type = "button";
          btn.addEventListener("click", () => selectMeasure(idx));
          list.appendChild(btn);
        });
        $("prevMeasure").addEventListener("click", () => selectMeasure(state.measure - 1));
        $("nextMeasure").addEventListener("click", () => selectMeasure(state.measure + 1));
        $("rangeSelect").addEventListener("change", () => {
          const chosen = Number($("rangeSelect").value);
          state.range = chosen > 0 ? Math.min(chosen, 40) : 0;
          state.windowStart = 0;
          clampWindow(true);
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("prevBlock").addEventListener("click", () => {
          state.windowStart = Math.max(0, state.windowStart - visibleCount());
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("nextBlock").addEventListener("click", () => {
          const maxStart = Math.max(0, DATA.measures.length - visibleCount());
          state.windowStart = Math.min(maxStart, state.windowStart + visibleCount());
          renderStack();
          updateSelection();
          updateDetails();
        });
        $("spacingRange").addEventListener("input", () => {
          state.spacing = Number($("spacingRange").value);
          $("measureStack").style.setProperty("--block-gap", state.spacing + "px");
          $("spacingInfo").textContent = state.spacing + " px";
        });
      }

      function selectMeasure(index) {
        if (index < 0 || index >= DATA.measures.length) return;
        state.measure = index;
        state.event = 0;
        state.note = 0;
        const before = state.windowStart;
        clampWindow(true);
        if (state.windowStart !== before) renderStack();
        updateSelection();
        updateDetails();
      }

      function selectNote(measureIdx, eventIdx, noteIdx) {
        if (measureIdx < 0 || measureIdx >= DATA.measures.length) return;
        state.measure = measureIdx;
        state.event = eventIdx;
        state.note = noteIdx;
        const before = state.windowStart;
        clampWindow(true);
        if (state.windowStart !== before) renderStack();
        updateSelection();
        updateDetails();
      }

      function currentNote() {
        const measure = DATA.measures[state.measure];
        const event = measure.events[state.event];
        return { measure, event, note: event ? event.notes[state.note] : null };
      }

      function availableWidth() {
        const frame = $("tabFrame");
        return Math.max((frame ? frame.clientWidth : 800) - 38, 240);
      }

      function layoutNotes(measure, width) {
        const items = [];
        measure.events.forEach((ev, eventIdx) => {
          const exactX = xForOnset(ev.onset, width);
          ev.notes.forEach((n, noteIdx) => {
            items.push({
              eventIdx, noteIdx, note: n, event: ev,
              exactX, row: n.string, x: exactX, shifted: false
            });
          });
        });
        // Alleen binnen dezelfde snaar iets uitwijken bij te dichte onsets;
        // nooit naar links, zodat de exacte onset-lijn een betrouwbaar referentiepunt blijft.
        for (let row = 0; row < DATA.n_strings; row++) {
          const rowItems = items.filter((it) => it.row === row)
            .sort((a, b) => a.exactX - b.exactX || a.eventIdx - b.eventIdx);
          for (let i = 1; i < rowItems.length; i++) {
            rowItems[i].x = Math.max(rowItems[i].x, rowItems[i - 1].x + NOTE_MIN_GAP);
          }
          rowItems.forEach((it) => { it.shifted = it.x - it.exactX > 2; });
        }
        const maxX = items.reduce((m, it) => Math.max(m, it.x), EDGE);
        return { items, requiredWidth: Math.max(width, maxX + EDGE + 4) };
      }

      function labelWidth() {
        const value = parseFloat(
          getComputedStyle(document.documentElement).getPropertyValue("--label-w")
        );
        return Number.isFinite(value) && value > 0 ? value : 92;
      }

      // Gedeelde maatbreedte voor alle zichtbare maten: minimaal leesbaar,
      // groeiend bij dichte onsets, en horizontaal scrollbaar op smallere schermen.
      function systemMeasureWidth(indexes) {
        const avail = Math.max(availableWidth() - labelWidth(), 0);
        let width = Math.min(280, Math.max(200, Math.floor(avail / MEASURES_PER_SYSTEM)));
        for (let pass = 0; pass < 3; pass++) {
          let needed = width;
          for (const idx of indexes) {
            needed = Math.max(needed, layoutNotes(DATA.measures[idx], width).requiredWidth);
          }
          if (needed <= width + 1) break;
          width = needed;
        }
        return width;
      }

      function renderLabels(container) {
        const labels = el("div", "string-labels");
        labels.setAttribute("aria-hidden", "true");
        labels.style.height = (DATA.n_strings * ROW_H) + "px";
        DATA.tuning_high_to_low.forEach((name, row) => {
          const item = el("div", "string-label");
          item.style.top = (row * ROW_H) + "px";
          item.append(
            el("span", "pitch", name),
            el("span", "ord", "snaar " + (row + 1))
          );
          labels.appendChild(item);
        });
        container.appendChild(labels);
      }

      function renderSystem(systemIdx, indexes, measureWidth) {
        const systemWidth = MEASURES_PER_SYSTEM * measureWidth;
        const lanesHeight = DATA.n_strings * ROW_H;
        const system = el("div", "tab-system");
        system.setAttribute("data-system", String(systemIdx + 1));
        system.setAttribute("data-measures", indexes.map((i) => i + 1).join(","));

        const head = el("div", "system-head");
        head.appendChild(el("div", "system-hint", "tel · kwartnoten · snaar 0 = hoog"));
        const numbers = el("div", "measure-numbers");
        numbers.style.width = systemWidth + "px";
        head.appendChild(numbers);

        const grid = el("div", "tab-grid");
        renderLabels(grid);
        const lanes = el("div", "system-lanes");
        lanes.setAttribute("data-system-lanes", String(systemIdx + 1));
        lanes.style.width = systemWidth + "px";
        lanes.style.height = lanesHeight + "px";
        grid.appendChild(lanes);
        system.append(head, grid);

        // Doorlopende snaarlijnen over de vier maten van dit systeem.
        DATA.tuning_high_to_low.forEach((_name, row) => {
          const line = el("div", "staff-line" + (row === 0 ? " accent-line" : ""));
          line.style.top = (row * ROW_H + ROW_H / 2) + "px";
          lanes.appendChild(line);
        });

        indexes.forEach((measureIndex, slot) => {
          const measure = DATA.measures[measureIndex];
          const measureNo = measureIndex + 1;
          const left = slot * measureWidth;

          const region = el("div", "measure-region");
          region.setAttribute("data-measure-region", String(measureNo));
          region.style.left = left + "px";
          region.style.width = measureWidth + "px";
          lanes.appendChild(region);

          const slotHead = el("div", "measure-slot");
          slotHead.style.left = left + "px";
          slotHead.style.width = measureWidth + "px";
          const pick = el("button", "measure-pick", "Maat " + measureNo);
          pick.type = "button";
          pick.setAttribute("data-measure-pick", String(measureNo));
          pick.addEventListener("click", () => selectMeasure(measureIndex));
          const ticks = el("div", "beat-ticks");
          ticks.setAttribute("aria-hidden", "true");
          const tickValues = [];
          for (let q = 0; q < beats; q += 1) tickValues.push(q);
          if (tickValues[tickValues.length - 1] !== beats) tickValues.push(beats);
          for (const q of tickValues) {
            const tick = el("div", "ruler-tick", fmt(q));
            tick.style.left = xForOnset(q, measureWidth) + "px";
            ticks.appendChild(tick);
          }
          slotHead.append(pick, ticks);
          numbers.appendChild(slotHead);

          for (let q = 0; q < beats; q += 1) {
            const line = el("div", "beat-line");
            line.style.left = (left + xForOnset(q, measureWidth)) + "px";
            lanes.appendChild(line);
          }
          const endLine = el("div", "measure-end-line");
          endLine.setAttribute("aria-hidden", "true");
          endLine.style.left = (left + measureWidth) + "px";
          lanes.appendChild(endLine);

          if (!measure.events.length) {
            const empty = el("div", "empty-measure", "Geen events in deze maat");
            empty.style.left = left + "px";
            empty.style.width = measureWidth + "px";
            lanes.appendChild(empty);
            return;
          }

          const items = layoutNotes(measure, measureWidth).items;
          measure.events.forEach((ev, eventIdx) => {
            const exactX = left + xForOnset(ev.onset, measureWidth);
            const onsetLine = el("div", "onset-line");
            onsetLine.setAttribute("data-measure", String(measureNo));
            onsetLine.setAttribute("data-event", String(ev.event_index));
            onsetLine.style.left = exactX + "px";
            lanes.appendChild(onsetLine);
            const evItems = items.filter((it) => it.eventIdx === eventIdx);
            const minX = Math.min(...evItems.map((it) => it.x));
            const maxX = Math.max(...evItems.map((it) => it.x));
            const col = el("div", "event-column");
            col.setAttribute("data-measure", String(measureNo));
            col.setAttribute("data-event", String(ev.event_index));
            col.style.left = (left + minX - 22) + "px";
            col.style.width = (maxX - minX + 44) + "px";
            lanes.appendChild(col);
          });

          const guide = el("div", "string-guide");
          guide.setAttribute("data-string-guide", String(measureNo));
          guide.style.left = (left - 8) + "px";
          guide.style.width = (measureWidth + 16) + "px";
          guide.style.display = "none";
          lanes.appendChild(guide);

          for (const it of items) {
            const y = it.row * ROW_H + ROW_H / 2;
            const x = left + it.x;
            const exactX = left + it.exactX;
            if (it.shifted) {
              const link = el("div", "shift-link");
              link.style.left = Math.min(exactX, x) + "px";
              link.style.width = Math.abs(x - exactX) + "px";
              link.style.top = y + "px";
              lanes.appendChild(link);
            }
            const s = DATA.tuning_high_to_low[it.note.string];
            const btn = el("button", "note-btn", it.note.fret);
            btn.type = "button";
            btn.style.left = x + "px";
            btn.style.top = y + "px";
            btn.setAttribute("aria-pressed", "false");
            btn.setAttribute("data-measure", String(measureNo));
            btn.setAttribute("data-event", String(it.event.event_index));
            btn.setAttribute("data-note", String(it.note.note_index));
            btn.setAttribute("data-onset", String(it.event.onset));
            btn.setAttribute("data-shifted", it.shifted ? "true" : "false");
            btn.setAttribute(
              "aria-label",
              "Maat " + measureNo + ", event " + it.event.event_index +
              ", noot " + it.note.note_index + ": " + s + "-snaar, fret " + it.note.fret +
              ", klinkend " + it.note.pitch_name
            );
            btn.title = s + "-snaar · fret " + it.note.fret + " · " + it.note.pitch_name +
              " · onset " + fmt(it.event.onset) + " kwartnoten";
            btn.addEventListener("click", () => selectNote(measureIndex, it.eventIdx, it.noteIdx));
            lanes.appendChild(btn);
          }
        });
        return system;
      }

      function renderStack() {
        const indexes = visibleIndexes();
        const measureWidth = systemMeasureWidth(indexes);
        const frame = $("tabFrame");
        const scrollTop = frame ? frame.scrollTop : 0;
        $("tabScroll").style.minWidth =
          (labelWidth() + MEASURES_PER_SYSTEM * measureWidth + 4) + "px";
        const stack = $("measureStack");
        stack.style.setProperty("--block-gap", state.spacing + "px");
        stack.replaceChildren();
        for (let start = 0; start < indexes.length; start += MEASURES_PER_SYSTEM) {
          stack.appendChild(renderSystem(
            Math.floor(start / MEASURES_PER_SYSTEM),
            indexes.slice(start, start + MEASURES_PER_SYSTEM),
            measureWidth
          ));
        }
        if (frame) frame.scrollTop = scrollTop;
      }

      function updateSelection() {
        const measureNo = state.measure + 1;
        const eventNo = DATA.measures[state.measure].events[state.event]?.event_index;
        const selectedNote = currentNote().note;
        Array.from($("measureList").children).forEach((btn, idx) => {
          btn.setAttribute("aria-current", idx === state.measure ? "true" : "false");
        });
        document.querySelectorAll("[data-measure-region]").forEach((region) => {
          region.classList.toggle("is-selected", region.dataset.measureRegion === String(measureNo));
        });
        document.querySelectorAll("[data-measure-pick]").forEach((btn) => {
          btn.setAttribute("aria-current", btn.dataset.measurePick === String(measureNo)
            ? "true" : "false");
        });
        document.querySelectorAll(".onset-line, .event-column").forEach((node) => {
          const active = node.dataset.measure === String(measureNo) &&
            node.dataset.event === String(eventNo);
          node.classList.toggle("is-active", active);
        });
        document.querySelectorAll("[data-string-guide]").forEach((guide) => {
          guide.style.display = guide.dataset.stringGuide === String(measureNo) &&
            selectedNote ? "" : "none";
          if (selectedNote && guide.dataset.stringGuide === String(measureNo)) {
            guide.style.top = (selectedNote.string * ROW_H) + "px";
          }
        });
        document.querySelectorAll(".note-btn").forEach((btn) => {
          const active = btn.dataset.measure === String(measureNo) &&
            btn.dataset.event === String(eventNo) &&
            btn.dataset.note === String(selectedNote ? selectedNote.note_index : "");
          btn.setAttribute("aria-pressed", active ? "true" : "false");
        });
      }

      function updateDetails() {
        const { measure, event, note } = currentNote();
        const measureNo = state.measure + 1;
        const indexes = visibleIndexes();
        const first = indexes[0] + 1;
        const last = indexes[indexes.length - 1] + 1;
        $("prevMeasure").disabled = state.measure === 0;
        $("nextMeasure").disabled = state.measure === DATA.measures.length - 1;
        $("prevBlock").disabled = state.windowStart === 0;
        $("nextBlock").disabled = state.windowStart + visibleCount() >= DATA.measures.length;
        $("rangeInfo").textContent = "Maten " + first + " - " + last +
          " van " + DATA.measures.length;
        $("measureTitle").textContent = "Geselecteerd: maat " + measureNo +
          " van " + DATA.measures.length;
        $("measureSummary").textContent = measure.events.length + " events · " +
          measure.events.reduce((sum, e) => sum + e.notes.length, 0) + " noten";

        if (!event || !note) {
          $("pitchBig").textContent = "—";
          $("factString").textContent = "—";
          $("factFret").textContent = "—";
          $("factPosition").textContent = "Maat " + measureNo;
          $("timeNote").textContent = "Geen noten in deze maat.";
          ["techString", "techFret", "techMidi", "techVelocity", "techConfidence"]
            .forEach((id) => { $(id).textContent = "—"; });
          return;
        }
        const openName = DATA.tuning_high_to_low[note.string];
        const stringFact = $("factString");
        stringFact.replaceChildren(
          document.createTextNode(openName + "-snaar"),
          el("small", null, "snaar " + (note.string + 1) + " van " +
            DATA.n_strings + " (hoog → laag)")
        );
        $("pitchBig").textContent = note.pitch_name;
        $("factFret").textContent = "fret " + note.fret;
        $("factPosition").textContent = "Maat " + measureNo +
          " · event " + event.event_index +
          " · noot " + note.note_index;
        $("timeNote").textContent =
          "Op de maatliniaal bij " + fmt(event.onset) +
          " kwartnoten vanaf de maatstart; opgeslagen duur " + fmt(event.duration) +
          " kwartnoten. Schematisch, geen audio-tijd.";
        $("techString").textContent = note.string + " (0 = hoogste snaar)";
        $("techFret").textContent = note.fret;
        $("techMidi").textContent = note.midi;
        $("techVelocity").textContent = fmt(note.velocity);
        $("techConfidence").textContent = fmt(note.confidence);
      }

      initStatic();
      clampWindow(true);
      renderStack();
      updateSelection();
      updateDetails();
      window.addEventListener("resize", () => renderStack());
    })();
  </script>
</body>
</html>"""
    return template.replace("__FILE__", file_name).replace("__DATA__", data_json)


def is_local_host(host_header: str | None, server_port: int) -> bool:
    if not host_header:
        return False
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return False
        name = host[1:end]
        remainder = host[end + 1 :]
        return name == "::1" and remainder == f":{server_port}"
    if ":" not in host:
        return False
    name, port = host.rsplit(":", 1)
    return name in {"127.0.0.1", "localhost"} and port == str(server_port)


class ScorePreviewHandler(BaseHTTPRequestHandler):
    server_version = "AuritabScorePreview/1.0"
    sys_version = ""

    def _send_bytes(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _reject(self, status: HTTPStatus, message: str) -> None:
        body = (message + "\n").encode("utf-8")
        self._send_bytes(status, body, "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        self._handle_readonly()

    def do_HEAD(self) -> None:
        self._handle_readonly()

    def _handle_readonly(self) -> None:
        server = self.server
        assert isinstance(server, ScorePreviewServer)
        if not is_local_host(self.headers.get("Host"), server.server_port):
            self._reject(HTTPStatus.FORBIDDEN, "Ongeldige Host-header.")
            return
        # Alleen exacte paden zonder query/fragment; geen bestands- of padparameters.
        if self.path == "/":
            self._send_bytes(HTTPStatus.OK, server.page_bytes, "text/html; charset=utf-8")
            return
        if self.path == "/api/score":
            self._send_bytes(HTTPStatus.OK, server.payload_bytes, "application/json; charset=utf-8")
            return
        if self.path == "/favicon.ico":
            # Geen extern bestand en geen 404-ruis in de browserconsole.
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        self._reject(HTTPStatus.NOT_FOUND, "Niet gevonden.")

    def do_POST(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_PUT(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_PATCH(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_DELETE(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def do_OPTIONS(self) -> None:
        self._reject(HTTPStatus.METHOD_NOT_ALLOWED, "Alleen lezen toegestaan.")

    def log_message(self, format: str, *args: Any) -> None:
        return


class ScorePreviewServer(ThreadingHTTPServer):
    def __init__(self, payload: dict[str, Any]):
        super().__init__(("127.0.0.1", 0), ScorePreviewHandler)
        self.payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.page_bytes = render_score_preview_html(payload).encode("utf-8")
