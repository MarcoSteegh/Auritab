# Auritab AI handover

## Current phase

Phase 2A.1 - Reference quality and evaluation hardening. Implemented and verified.

## Implemented functionality

- **Candidate coverage** (`reference/evaluation.py`, `reference/sequence.py`):
  a separate monotone DP (`align_coverage`) maximises multiset pitch intersection per paired event.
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
- **PDF diagnostics** (`write_pdf_summary`): compact `pdf_summary.json` per page with token counts
  (accepted/ambiguous/rejected), rejection reasons, per-string/fret distributions, double-digit
  count, detected systems/staffs and geometry status.
- **PDF geometry hardening**: multiple TAB systems per page, thin rectangles treated as lines,
  candidates clustered per system, systems read top-to-bottom.

## Changed files

Modified: `src/auritab/cli.py`, `src/auritab/evaluation/metrics.py`,
`src/auritab/reference/{csv_import,evaluation,pdf,sequence}.py`,
`tests/unit/test_reference_{csv_import,sequence}.py`,
`docs/{REFERENCE_FORMAT,SEQUENCE_EVALUATION}.md`.

New: `src/auritab/reference/preview.py`, `tests/unit/test_reference_coverage.py`,
`tests/unit/test_reference_preview.py`, `tests/unit/test_pdf_edge_cases.py`,
`docs/ai/HANDOVER.md`, `docs/PHASE2A1_RESULTS.md`.

## Actual test results

```
pytest                    248 passed, 5 warnings
pyright src               0 errors, 0 warnings, 0 informations
ruff check src tests      All checks passed
ruff format --check      59 files already formatted
```

## Algorithmic decisions

- Coverage pairs events monotonically and at most once, so a predicted note cannot count twice.
- Multiset intersection (Counter min) handles repeated and duplicate pitches.
- Pitch histogram is derived from the strict alignment; polyphonic substitutions are counted
  separately instead of guessing note identity.
- PDF candidates are grouped per detected system; identical x coordinates in different systems
  are independent events.
- Ambiguity is always surfaced, never heuristically corrected.

## Remaining limitations

- No OCR/neural OMR; raster scans and music fonts are unsupported.
- PDF extraction is tested on synthetic fixtures only; no claim for real music PDFs.
- Text bounding-box width is an approximation (`len(text) * font_size * 0.5`), not real glyph metrics.
- Partial chords still receive no exact credit in the strict sequence score; coverage is separate.
- No voice assignment, so no selected-melody metrics.
- Manifest strata are counts, not metrics per stratum.

## Backward compatibility

All existing sequence fields (`edit_distance`, `normalized_edit_similarity`, `octave_errors`,
`semitone_errors`, `event_coverage`, `note_coverage`, ...) keep their meaning; new keys are additive.
The timing evaluator and all transcription defaults are untouched.

## Next recommended step

Run the pilot on real PDFs, hand-verify the unverified drafts, and only then add per-stratum
benchmark metrics.

## Questions for the technical architect

1. Should partial-chord credit influence the main edit-distance score, or stay a separate metric?
2. Which onset tolerance is authoritative for timing-based recall on guitar?
3. Is `pdf_summary.json` the canonical diagnostics artifact, or should it be folded into `pdf_report.json`?
