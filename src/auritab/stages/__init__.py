"""Pijplijnstappen."""

from __future__ import annotations

from auritab.stages.clean import clean_notes
from auritab.stages.fret import FretOptions, assign_frets
from auritab.stages.ingest import IngestResult, ingest
from auritab.stages.rhythm import (
    EventGroup,
    FrettedGroup,
    build_measures,
    estimate_tempo,
    group_and_quantize,
)
from auritab.stages.transcribe import RawNote, transcribe_notes

__all__ = [
    "EventGroup",
    "FretOptions",
    "FrettedGroup",
    "IngestResult",
    "RawNote",
    "assign_frets",
    "build_measures",
    "clean_notes",
    "estimate_tempo",
    "group_and_quantize",
    "ingest",
    "transcribe_notes",
]
