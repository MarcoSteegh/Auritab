"Dataset manifest validation, hashing, split leakage detection and strata."

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SOURCE_TYPES = {"isolated", "lesson", "backing_track", "studio", "live", "historic"}
SPLITS = {"development", "validation", "test"}
PARTS = {"lead", "rhythm", "bass", "other"}
ANNOTATIONS = {
    "manual",
    "imported",
    "automatically_extracted",
    "automatically_aligned",
    "manually_verified",
}
ANNOTATION_STATUSES = {"unverified", "partially_verified", "verified"}

# Optional clip metadata that may appear in a manifest. Values are validated
# only when present, so older minimal manifests stay valid.
_STRING_FIELDS = (
    "id",
    "recording_id",
    "composition_id",
    "performer_id",
    "audio_sha256",
    "tuning",
    "fingering_type",
    "bpm_category",
)
_NUMBER_FIELDS = ("capo", "tempo")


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
        if not isinstance(clip, dict):
            errors.append(f"{label}: clip must be an object")
            continue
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
        if clip.get("annotation_status") not in ANNOTATION_STATUSES:
            errors.append(f"{label}: invalid annotation_status")
        for field in _STRING_FIELDS:
            value = clip.get(field)
            if value is not None and not isinstance(value, str):
                errors.append(f"{label}: {field} must be a string")
        for field in _NUMBER_FIELDS:
            value = clip.get(field)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                errors.append(f"{label}: {field} must be a number")
        techniques = clip.get("techniques")
        if techniques is not None and not (
            isinstance(techniques, list) and all(isinstance(t, str) for t in techniques)
        ):
            errors.append(f"{label}: techniques must be a list of strings")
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


def summarize_manifest(data: dict[str, Any]) -> dict[str, Any]:
    """Count clips per stratum so benchmark reports can be split explicitly."""
    clips = [clip for clip in data.get("clips", []) if isinstance(clip, dict)]
    summary: dict[str, Any] = {
        "clip_count": len(clips),
        "by_split": {},
        "by_source_type": {},
        "by_target_part": {},
        "by_bpm_category": {},
        "by_parts_present": {},
    }
    for clip in clips:
        for key, field in (
            ("by_split", "split"),
            ("by_source_type", "source_type"),
            ("by_target_part", "target_part"),
            ("by_bpm_category", "bpm_category"),
        ):
            value = clip.get(field) or "unspecified"
            summary[key][value] = summary[key].get(value, 0) + 1
        parts = clip.get("parts_present") or ["unspecified"]
        for part in parts:
            summary["by_parts_present"][part] = summary["by_parts_present"].get(part, 0) + 1
    return summary


def load_manifest(path: Path) -> dict[str, Any]:
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = validate_manifest(data, base_dir=path.parent)
    if errors:
        raise ValueError("Invalid benchmark manifest: " + "; ".join(errors))
    return data
