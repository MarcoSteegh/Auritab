"""Verify cached Basic Pitch activations against a direct decoder run."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from auritab.pipeline import TranscribeOptions
from auritab.stages.ingest import ingest
from auritab.stages.transcribe import RawNote, transcribe_notes


def _event_signature(notes: list[RawNote]) -> list[tuple[float, float, int, float, tuple[float, ...]]]:
    return [(n.onset_s, n.offset_s, n.midi, n.amplitude, n.bend_cents) for n in notes]


def verify_model_output_cache(
    audio_path: Path,
    options: TranscribeOptions,
    cache_path: Path,
    workdir: Path,
) -> dict[str, Any]:
    """Run the model once, decode the written cache, and compare decoded events.

    The direct pass writes the activation cache; the second pass decodes from the
    cache only and must reproduce the same events. Callers should only use the
    cache when ``verified`` is true.
    """
    audio_path = Path(audio_path)
    cache_path = Path(cache_path)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    ingested = ingest(
        audio_path,
        workdir,
        sample_rate=options.sample_rate,
        max_duration_s=options.max_duration_s,
    )
    time_offset = ingested.trimmed_start_s - ingested.edge_padding_s
    cache_kwargs: dict[str, Any] = {
        "source_time_offset_s": time_offset,
        "model_output_cache_path": cache_path,
    }
    direct = transcribe_notes(
        ingested.wav_path,
        options.onset_threshold,
        options.frame_threshold,
        options.minimum_note_length_ms,
        cache_allowed=False,
        **cache_kwargs,
    )
    cached = transcribe_notes(
        ingested.wav_path,
        options.onset_threshold,
        options.frame_threshold,
        options.minimum_note_length_ms,
        cache_allowed=True,
        **cache_kwargs,
    )
    verified = _event_signature(direct) == _event_signature(cached)
    return {
        "verified": verified,
        "message": "decoder reproduces events exactly" if verified else "mismatch; cache is not used",
        "cache_path": str(cache_path) if verified else None,
        "cache_sha256": hashlib.sha256(cache_path.read_bytes()).hexdigest()
        if verified and cache_path.exists()
        else None,
        "events": len(direct),
    }
