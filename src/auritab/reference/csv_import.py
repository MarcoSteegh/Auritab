"""Import TAB CSV rows into Auritab's versioned reference model.

Comment lines (starting with ``#``) are ignored, so the CSV may carry a
human-readable header block. Only ``string`` and ``fret`` are required;
every other column has a sensible default.

Columns (see tests/reference/auritab_ref_template.csv):
    part           : part role (lead, rhythm, unknown) - default "unknown"
    sequence_index : event order within a part. When the column is absent every
                     row gets the next index per part; equal explicit values form
                     one chord; empty values in a present column are an error
    measure        : 0-based measure index - default None
    midi_pitch     : MIDI note number - optional, validated against string/fret
    string         : string index (0 = highest E) - required
    fret           : fret index (0 = open string) - required
    onset_s        : event onset in seconds - default None
    offset_s       : event offset in seconds - default None
    confidence     : annotation confidence (0.0-1.0) - default None
    technique      : playing technique - default None
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from auritab.reference.models import ReferenceEvent, ReferenceNote, ReferencePart, ReferenceScore
from auritab.util.tuning import Tuning, parse_tuning


def _optional_float(row: dict[str, Any], key: str) -> float | None:
    """Lees een optionele float-kolom; ontbrekend of onleesbaar wordt None."""
    value = row.get(key)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def import_tab_csv(
    path: Path,
    *,
    tuning: str | Tuning = "eadgbe",
    capo: int = 0,
    title: str | None = None,
    source_audio: str | None = None,
    source_pdf: str | None = None,
    source_type: str = "imported",
    fingering_type: str = "transcribed",
) -> ReferenceScore:
    path = Path(path)
    parsed = parse_tuning(tuning) if isinstance(tuning, str) else tuning

    groups: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)

    with path.open(encoding="utf-8-sig", newline="") as stream:
        # Bewaar de fysiekeregelnummers zodat foutmeldingen naar de echte regel wijzen,
        # ook wanneer commentaarregels worden overgeslagen.
        numbered_lines = [
            (line_number, line)
            for line_number, line in enumerate(stream, 1)
            if not line.lstrip().startswith("#")
        ]
        reader = csv.DictReader(line for _, line in numbered_lines)
        line_numbers = [line_number for line_number, _ in numbered_lines]
        has_sequence_column = "sequence_index" in (reader.fieldnames or [])
        next_sequence: dict[str, int] = defaultdict(int)

        for offset, row in enumerate(reader):
            row_num = line_numbers[offset + 1] if offset + 1 < len(line_numbers) else offset + 2
            part = (row.get("part") or "unknown").strip().lower() or "unknown"

            if not has_sequence_column:
                # Geen kolom: elke regel is een opeenvolgend event binnen de part.
                seq = next_sequence[part]
                next_sequence[part] += 1
            else:
                sequence_value = row.get("sequence_index")
                if sequence_value in (None, ""):
                    raise ValueError(
                        f"Row {row_num}: 'sequence_index' is leeg. Vul alle regels in of "
                        "verwijder de hele kolom voor automatische nummering."
                    )
                try:
                    seq = int(sequence_value)
                except (ValueError, TypeError) as exc:
                    raise ValueError(
                        f"Row {row_num}: 'sequence_index' moet een geheel getal zijn, "
                        f"kreeg: {sequence_value!r}"
                    ) from exc

            measure_value = row.get("measure")
            try:
                measure = int(measure_value) if measure_value not in (None, "") else None
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Row {row_num}: 'measure' moet een geheel getal zijn") from exc

            string_value = row.get("string")
            if string_value in (None, ""):
                raise ValueError(f"Row {row_num}: verplichte kolom 'string' ontbreekt of is leeg")
            try:
                string = int(string_value)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"Row {row_num}: 'string' moet een geheel getal zijn, kreeg: {string_value!r}"
                ) from exc

            fret_value = row.get("fret")
            if fret_value in (None, ""):
                raise ValueError(f"Row {row_num}: verplichte kolom 'fret' ontbreekt of is leeg")
            try:
                fret = int(fret_value)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"Row {row_num}: 'fret' moet een geheel getal zijn, kreeg: {fret_value!r}"
                ) from exc

            if not 0 <= string < parsed.n_strings:
                raise ValueError(f"Row {row_num}: invalid string index {string} (max {parsed.n_strings - 1})")
            if not 0 <= fret <= 36:
                raise ValueError(f"Row {row_num}: fret outside supported range 0..36 (got {fret})")

            midi = parsed.high_first()[string] + fret + capo
            explicit_midi = row.get("midi_pitch")
            if explicit_midi not in (None, ""):
                try:
                    explicit_midi_int = int(float(explicit_midi))
                except (ValueError, TypeError) as exc:
                    raise ValueError(
                        f"Row {row_num}: 'midi_pitch' moet een getal zijn, kreeg: {explicit_midi!r}"
                    ) from exc
                if explicit_midi_int != midi:
                    raise ValueError(
                        f"Row {row_num}: MIDI pitch conflicts with tuning/string/fret "
                        f"(expected {midi}, got {explicit_midi_int})"
                    )

            onset_s = _optional_float(row, "onset_s")
            offset_s = _optional_float(row, "offset_s")
            confidence = _optional_float(row, "confidence")

            data = groups[part].setdefault(
                seq,
                {
                    "measure": measure,
                    "onset_s": None,
                    "offset_s": None,
                    "annotation_confidence": None,
                    "notes": [],
                },
            )

            # Meerdere regels met dezelfde (part, seq) vormen één akkoord;
            # event-metadata moet dan wel overeenkomen.
            for key, value in (
                ("measure", measure),
                ("onset_s", onset_s),
                ("offset_s", offset_s),
                ("annotation_confidence", confidence),
            ):
                if value is not None:
                    if data[key] is not None and data[key] != value:
                        raise ValueError(f"Row {row_num}: conflicting {key}: {data[key]} vs {value}")
                    data[key] = value

            data["notes"].append(
                ReferenceNote(
                    midi_pitch=midi,
                    string=string,
                    fret=fret,
                    technique=row.get("technique") or None,
                )
            )

    parts: list[ReferencePart] = []
    for part, indexed in sorted(groups.items()):
        events: list[ReferenceEvent] = []
        for seq, data in sorted(indexed.items()):
            eid = hashlib.sha256(f"{path.name}|{part}|{seq}".encode()).hexdigest()[:16]
            events.append(
                ReferenceEvent(
                    id=f"ref-{eid}",
                    sequence_index=seq,
                    measure_index=data["measure"],
                    notes=data["notes"],
                    onset_s=data["onset_s"],
                    offset_s=data["offset_s"],
                    annotation_confidence=data["annotation_confidence"],
                )
            )
        parts.append(ReferencePart(part, part if part in {"lead", "rhythm"} else "unknown", events))

    return ReferenceScore(
        id=hashlib.sha256(path.read_bytes()).hexdigest()[:16],
        title=title or path.stem,
        source_audio=source_audio,
        source_pdf=source_pdf,
        tuning=parsed.note_names(),
        capo=capo,
        tempo=None,
        time_signature=None,
        source_type=source_type,
        annotation_type="imported",
        fingering_type=fingering_type,
        parts=parts,
        validation_status="unverified",
    )


def save_reference(score: ReferenceScore, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(score.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
