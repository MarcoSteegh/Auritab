"Dataset manifest validation, hashing and split leakage detection."

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SOURCE_TYPES = {"isolated", "lesson", "backing_track", "studio", "live", "historic"}
SPLITS = {"development", "validation", "test"}
PARTS = {"lead", "rhythm", "bass", "other"}
ANNOTATIONS = {"manual", "imported", "automatically_extracted", "automatically_aligned", "manually_verified"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_manifest(data: dict[str, Any], *, base_dir: Path | None = None) -> list[str]:
    errors = []
    assignments = {}
    for i, clip in enumerate(data.get("clips", [])):
        label = f"clips[{i}]"
        if clip.get("source_type") not in SOURCE_TYPES:
            errors.append(f"{label}: invalid source_type")
        if clip.get("split") not in SPLITS:
            errors.append(f"{label}: invalid split")
        if not set(clip.get("parts_present", [])).issubset(PARTS):
            errors.append(f"{label}: invalid parts_present")
        if clip.get("target_part") and clip["target_part"] not in PARTS:
            errors.append(f"{label}: invalid target_part")
        if clip.get("reference_type") not in ANNOTATIONS:
            errors.append(f"{label}: invalid reference_type")
        if clip.get("annotation_status") not in {"unverified", "partially_verified", "verified"}:
            errors.append(f"{label}: invalid annotation_status")
        digest = clip.get("audio_sha256")
        if base_dir is not None and clip.get("audio"):
            path = Path(base_dir) / clip["audio"]
            if path.exists():
                actual = sha256_file(path)
                if digest and digest != actual:
                    errors.append(f"{label}: audio_sha256 mismatch")
                digest = actual
        identity = digest or clip.get("recording_id") or clip.get("audio")
        split = clip.get("split")
        if identity and split:
            prior = assignments.get(identity)
            if prior and prior != split:
                errors.append(f"{label}: recording assigned to both {prior} and {split}")
            assignments[identity] = split
    return errors


def load_manifest(path: Path) -> dict[str, Any]:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_manifest(data, base_dir=path.parent)
    if errors:
        raise ValueError("Invalid benchmark manifest: " + "; ".join(errors))
    return data
