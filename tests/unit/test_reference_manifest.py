"""Tests voor benchmarkmanifest-validatie, split-leakage en stratumrapportage."""

import hashlib
import json

from auritab.reference.manifest import summarize_manifest, validate_manifest


def clip(**overrides):
    base = {
        "id": "clip-1",
        "source_type": "isolated",
        "split": "development",
        "parts_present": ["lead"],
        "reference_type": "manual",
        "annotation_status": "verified",
    }
    base.update(overrides)
    return base


def test_minimal_valid_manifest_has_no_errors():
    assert validate_manifest({"clips": [clip()]}) == []


def test_optional_metadata_fields_are_accepted():
    data = {
        "clips": [
            clip(
                recording_id="rec-1",
                composition_id="comp-1",
                performer_id="perf-1",
                audio_sha256="a" * 64,
                tuning="dadgad",
                capo=2,
                tempo=161.5,
                target_part="lead",
                fingering_type="played",
                bpm_category="fast",
                techniques=["hammer-on", "slide"],
            )
        ]
    }

    assert validate_manifest(data) == []


def test_invalid_enums_are_reported():
    errors = validate_manifest(
        {
            "clips": [
                clip(
                    source_type="youtube",
                    split="training",
                    parts_present=["lead", "drums"],
                    target_part="drums",
                    reference_type="guessed",
                    annotation_status="maybe",
                )
            ]
        }
    )

    assert any("invalid source_type" in error for error in errors)
    assert any("invalid split" in error for error in errors)
    assert any("invalid parts_present" in error for error in errors)
    assert any("invalid target_part" in error for error in errors)
    assert any("invalid reference_type" in error for error in errors)
    assert any("invalid annotation_status" in error for error in errors)


def test_wrong_metadata_types_are_reported():
    errors = validate_manifest({"clips": [clip(recording_id=1, capo="2", tempo="fast", techniques="bend")]})

    assert any("recording_id must be a string" in error for error in errors)
    assert any("capo must be a number" in error for error in errors)
    assert any("tempo must be a number" in error for error in errors)
    assert any("techniques must be a list of strings" in error for error in errors)


def test_same_recording_in_two_splits_is_rejected():
    errors = validate_manifest(
        {
            "clips": [
                clip(id="a", recording_id="rec-1", split="development"),
                clip(id="b", recording_id="rec-1", split="test"),
            ]
        }
    )

    assert errors == ["clips[1]: recording assigned to both development and test"]


def test_same_recording_in_one_split_is_allowed():
    data = {
        "clips": [
            clip(id="a", recording_id="rec-1", split="development"),
            clip(id="b", recording_id="rec-1", split="development"),
        ]
    }

    assert validate_manifest(data) == []


def test_audio_hash_mismatch_is_detected(tmp_path):
    audio = tmp_path / "solo.wav"
    audio.write_bytes(b"fake wav data")
    wrong = hashlib.sha256(b"other").hexdigest()

    errors = validate_manifest({"clips": [clip(audio="solo.wav", audio_sha256=wrong)]}, base_dir=tmp_path)

    assert errors == ["clips[0]: audio_sha256 mismatch"]


def test_actual_audio_hash_is_used_for_leakage_detection(tmp_path):
    audio = tmp_path / "solo.wav"
    audio.write_bytes(b"fake wav data")
    digest = hashlib.sha256(b"fake wav data").hexdigest()

    errors = validate_manifest(
        {
            "clips": [
                clip(id="a", audio="solo.wav", audio_sha256=digest, split="development"),
                clip(id="b", audio="solo.wav", audio_sha256=digest, split="validation"),
            ]
        },
        base_dir=tmp_path,
    )

    assert errors == ["clips[1]: recording assigned to both development and validation"]


def test_summarize_manifest_counts_strata():
    data = {
        "clips": [
            clip(id="a", split="development", bpm_category="slow"),
            clip(id="b", split="development", bpm_category="fast", parts_present=["lead", "rhythm"]),
            clip(id="c", split="test", source_type="live", target_part="rhythm"),
        ]
    }

    summary = summarize_manifest(data)

    assert summary["clip_count"] == 3
    assert summary["by_split"] == {"development": 2, "test": 1}
    assert summary["by_source_type"] == {"isolated": 2, "live": 1}
    assert summary["by_bpm_category"] == {"slow": 1, "fast": 1, "unspecified": 1}
    assert summary["by_parts_present"] == {"lead": 3, "rhythm": 1}


def test_documented_manifest_example_validates():
    from pathlib import Path

    text = Path(__file__).resolve().parents[2] / "docs" / "EVALUATION.md"
    content = text.read_text(encoding="utf-8")
    block = "{" + content.split("json\n{", 1)[1].split("\n}", 1)[0] + "\n}"
    data = json.loads(block)

    assert validate_manifest(data) == []
