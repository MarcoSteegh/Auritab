# Auritab AI handover

## Current phase

Phase 2A.2 - Real-world PDF TAB extraction calibration. Implemented, locally piloted and verified.

## Implemented functionality

- **Candidate coverage** (`reference/evaluation.py`, `reference/sequence.py`):
  separate monotone DP (`align_coverage`) maximising multiset pitch intersection per paired event.
  New metrics: `exact_event_coverage`, `candidate_pitch_coverage`, `matched_reference_note_count`,
  `missing_reference_note_count`, `extra_candidate_note_count`, `partial_chord_matches`,
  `complete_chord_matches`, plus `coverage_alignment` with candidate IDs.
- **Timing-based candidate recall**: only when reference and predictions share a compatible
  `onset_s` timeline; otherwise `available: false` with a reason. Uses the existing one-to-one matcher.
- **Selected melody accuracy**: explicitly `available: false` because voice assignment does not exist.
- **Pitch error classification**: `pitch_error_histogram` on signed MIDI delta
  (`predicted - reference`) with buckets `exact`, `semitone_1`, `semitone_2`, `seventh_7`,
  `octave_multiple_12`, `other`, `fingering_only`, `polyphonic_substitution`, plus
  `pitch_error_signed_deltas`. Legacy `octave_errors`/`semitone_errors` unchanged.
- **CSV sequence_index** (`reference/csv_import.py`): absent column -> auto-numbered events per part;
  equal explicit values -> chord; empty value in a present column -> `ValueError` with physical line.
- **ASCII preview** (`reference/preview.py`, CLI `reference preview`): six-line tab in event order,
  dynamic cell width, measure bars only when known, marks unknown string/fret and unverified status.
- **PDF alignment (2A.2)** (`reference/pdf.py`): PDF text Y is a baseline. Effective font size is
  derived from text matrix × CTM. Per font/size group a robust median residual is calibrated from
  geometrically plausible candidates only; fallback is `min(0.35 * effective_font_size,
  0.45 * spacing)`. Hypothesis `offset 0` remains available for on-line text. Both hypotheses must
  fall inside `0.35 * local string spacing`; conflicting strings are marked `ambiguous`, never
  silently chosen. Near-full-string offsets are rejected.
- **PDF geometry**: multiple systems per page, different scales per system (recursive local split),
  thin rectangles as lines, candidates grouped per system, systems read top-to-bottom.
- **PDF diagnostics**: `pdf_summary.json` with per-system diagnostics and `fret_assignment_debug.csv`
  with per-object provenance, raw/corrected Y, offsets, distances and decisions.

## Changed files

Modified: `src/auritab/cli.py`, `src/auritab/evaluation/metrics.py`,
`src/auritab/reference/{csv_import,evaluation,pdf,sequence}.py`,
`tests/unit/test_reference_{csv_import,sequence}.py`,
`docs/{REFERENCE_FORMAT,SEQUENCE_EVALUATION,PDF_IMPORT}.md`.

New: `src/auritab/reference/preview.py`, `tests/unit/test_reference_coverage.py`,
`tests/unit/test_reference_preview.py`, `tests/unit/test_pdf_edge_cases.py`,
`tests/unit/test_pdf_fret_alignment.py`, `docs/ai/HANDOVER.md`,
`docs/PHASE2A1_RESULTS.md`, `docs/PHASE2A2_RESULTS.md`.

## Actual test results

```
pytest                    270 passed, 5 warnings
pyright src               0 errors, 0 warnings, 0 informations
ruff check src tests      All checks passed
ruff format --check      60 files already formatted
```

## Local pilot (actual execution)

`C:\Projecten\AuritabData\Pilot\01\tab.pdf`, page 1, written to a new directory
`inspection_2A2_final` (pilot data is outside Git).

- 4 TAB systems and 4 standard staffs still detected.
- Accepted fret tokens: 8 -> 99; extracted notes: 8 -> 99.
- First system: exactly 26 ordered `(string, fret)` pairs, zero missing, zero extra,
  zero order swaps, zero merged events; offset 2.40 pt (`calibrated_median`, high confidence).
- Remaining rejections: 88 `too_far_from_string`, 11 `not_a_single_fret_number`.
- No accuracy claim for systems 2-4; draft remains `unverified`.

## Algorithmic decisions

- Coverage pairs events monotonically and at most once, so a predicted note cannot count twice.
- Multiset intersection (Counter min) handles repeated and duplicate pitches.
- Pitch histogram is derived from the strict alignment; polyphonic substitutions are counted
  separately instead of guessing note identity.
- PDF calibration is per font/size group, uses medians, excludes annotations and near-full-string
  shifts, and never optimises toward any expected note sequence.
- Ambiguity is always surfaced, never heuristically corrected.

## Remaining limitations

- No OCR/neural OMR; raster scans and music fonts are unsupported.
- PDF extraction is tested on synthetic fixtures; only the first pilot system was manually verified.
- Text bounding-box width is an approximation (`len(text) * font_size * 0.5`); the PNG preview is
  visually generated but not pixel-verified.
- Fret numbers are physical positions; derived MIDI pitch is nominal. Bends/slides are not detected;
  missing technique detection means unknown, not proven absent.
- Partial chords still receive no exact credit in the strict sequence score; coverage is separate.
- No voice assignment, so no selected-melody metrics.
- Manifest strata are counts, not metrics per stratum.

## Backward compatibility

All existing sequence fields keep their meaning; new keys are additive. Existing PDF summary fields
keep their meaning; `systems` and the debug CSV are additive. Timing evaluator and transcription
defaults are untouched.

## Next recommended step

Hand-verify the remaining three pilot systems, then decide per-stratum benchmark metrics.

## Questions for the technical architect

1. Should partial-chord credit influence the main edit-distance score, or stay a separate metric?
2. Which onset tolerance is authoritative for timing-based recall on guitar?
3. Is `pdf_summary.json` the canonical diagnostics artifact, or should it be folded into `pdf_report.json`?
4. Should group calibration require a minimum sample count higher than three for production use?
