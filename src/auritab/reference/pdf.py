"Local PDF inspection and conservative vector TAB extraction."

from __future__ import annotations

import contextlib
import csv
import json
import math
import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from auritab.util.tuning import Tuning, parse_tuning


@dataclass(slots=True)
class TextItem:
    page: int
    text: str
    x: float
    y: float
    width: float
    height: float
    font: str
    font_size: float
    effective_font_size: float
    object_id: str


class PdfInspectionError(RuntimeError):
    pass


def _reader():
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise PdfInspectionError("Install the optional pypdf dependency to inspect PDFs") from exc
    return PdfReader


def _effective_font_size(font_size: float, cm: Any, tm: Any) -> float:
    """Font size in page points, including text-matrix and CTM scaling.

    PDF ``Td``/``Tm`` positions denote the glyph *baseline*. The vertical unit
    vector of text space, transformed by Tm and the current transformation
    matrix, gives the rendered height scale. A degenerate matrix falls back to
    the largest scale present in the CTM, then to the nominal font size.
    """
    size = abs(float(font_size))
    try:
        ux = float(tm[2]) * float(cm[0]) + float(tm[3]) * float(cm[2])
        uy = float(tm[2]) * float(cm[1]) + float(tm[3]) * float(cm[3])
        scale = math.hypot(ux, uy)
        if not math.isfinite(scale) or scale <= 1e-6:
            scale = max(math.hypot(float(cm[0]), float(cm[1])), math.hypot(float(cm[2]), float(cm[3])))
        if not math.isfinite(scale) or scale <= 1e-6:
            scale = 1.0
        return size * scale
    except (TypeError, ValueError, IndexError):
        return size


# Conservative vector-path inspection. pypdf is BSD-3-Clause licensed (compatible with
# this MIT project); no OCR or PDF-to-image renderer is needed for this geometry pass.
def _pdf_path_geometry(page) -> tuple[list[dict[str, Any]], int]:
    """Extract straight segments from simple PDF paths; unsupported curves are ignored."""
    try:
        from pypdf.generic import ContentStream

        content = page.get_contents()
        if content is None:
            operations = []
        elif isinstance(content, ContentStream):
            operations = content.operations
        else:
            operations = ContentStream(content, page.pdf).operations
    except Exception:
        return [], 0
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    saved_matrices = []
    points: list[tuple[float, float]] = []
    segments: list[tuple[float, float, float, float]] = []
    vector_count = 0

    def transformed(x: float, y: float) -> tuple[float, float]:
        a, b, c, d, e, f = matrix
        return a * x + c * y + e, b * x + d * y + f

    for operands, operator in operations:
        op = operator.decode("latin-1") if isinstance(operator, bytes) else str(operator)
        if op == "q":
            saved_matrices.append(matrix)
        elif op == "Q":
            matrix = saved_matrices.pop() if saved_matrices else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        elif op == "cm" and len(operands) == 6:
            a, b, c, d, e, f = matrix
            g, h, i, j, k, ell = map(float, operands)
            matrix = (
                a * g + c * h,
                b * g + d * h,
                a * i + c * j,
                b * i + d * j,
                a * k + c * ell + e,
                b * k + d * ell + f,
            )
        elif op == "m" and len(operands) >= 2:
            points = [transformed(float(operands[0]), float(operands[1]))]
            vector_count += 1
        elif op == "l" and len(operands) >= 2:
            point = transformed(float(operands[0]), float(operands[1]))
            if points:
                segments.append((*points[-1], *point))
            points.append(point)
            vector_count += 1
        elif op == "re" and len(operands) >= 4:
            x, y, width, height = map(float, operands[:4])
            if abs(height) <= 2.0 and abs(width) > 2.0:
                # Een vrijwel platte rechthoek is een getekende lijn: één segment
                # in plaats van twee bijna samenvallende randen.
                middle = y + height / 2
                segments.append((*transformed(x, middle), *transformed(x + width, middle)))
            elif abs(width) <= 2.0 and abs(height) > 2.0:
                middle = x + width / 2
                segments.append((*transformed(middle, y), *transformed(middle, y + height)))
            else:
                corners = [
                    transformed(x, y),
                    transformed(x + width, y),
                    transformed(x + width, y + height),
                    transformed(x, y + height),
                ]
                segments.extend((*corners[i], *corners[(i + 1) % 4]) for i in range(4))
            vector_count += 1
        elif op in {"S", "s", "B", "B*", "b", "b*", "f", "f*", "n"}:
            vector_count += 1
            if op in {"s", "b", "b*"} and len(points) > 1:
                segments.append((*points[-1], *points[0]))
            points = []

    lines = []
    for x1, y1, x2, y2 in segments:
        dx, dy = x2 - x1, y2 - y1
        if abs(dx) < 0.05 and abs(dy) < 0.05:
            continue
        orientation = "horizontal" if abs(dy) <= 0.75 else "vertical" if abs(dx) <= 0.75 else "diagonal"
        lines.append(
            {
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "orientation": orientation,
                "length": (dx * dx + dy * dy) ** 0.5,
                "width": None,
            }
        )
    return lines, vector_count


def _split_staff_runs(ys: list[float]) -> list[list[float]]:
    """Splits gelijksoortige lijnafstanden in systemen, zonder globale minimum-afstand."""
    if len(ys) < 2:
        return [ys]
    gaps = [ys[index + 1] - ys[index] for index in range(len(ys) - 1)]
    biggest = max(gaps)
    position = gaps.index(biggest)
    left = gaps[position - 1] if position > 0 else biggest
    right = gaps[position + 1] if position + 1 < len(gaps) else biggest
    if biggest > 1.75 * min(left, right):
        return _split_staff_runs(ys[: position + 1]) + _split_staff_runs(ys[position + 1 :])
    return [ys]


def _staff_candidates(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find evenly spaced sets of five or six long parallel horizontal strokes."""
    horizontal = sorted(
        (line for line in lines if line["orientation"] == "horizontal" and line["length"] >= 60),
        key=lambda line: (line["x1"], line["y1"]),
    )
    groups: list[dict[str, Any]] = []
    for line in horizontal:
        group = next(
            (
                candidate
                for candidate in groups
                if abs(candidate["x1"] - line["x1"]) <= 3 and abs(candidate["x2"] - line["x2"]) <= 3
            ),
            None,
        )
        if group is None:
            groups.append({"x1": line["x1"], "x2": line["x2"], "ys": [line["y1"]]})
        else:
            group["ys"].append(line["y1"])
    result = []
    for group in groups:
        ys = sorted({round(y, 2) for y in group["ys"]})
        if len(ys) < 5:
            continue
        # Eén pagina kan meerdere systemen met dezelfde x-omvang bevatten, ook
        # met onderling verschillende schaal. Splits op de grootste lokale
        # y-sprong en bepaal daarna de snaarafstand per segment opnieuw.
        runs = _split_staff_runs(ys)
        for run in runs:
            if len(run) not in (5, 6):
                continue
            gaps = [run[i + 1] - run[i] for i in range(len(run) - 1)]
            spacing = sum(gaps) / len(gaps)
            if spacing <= 0 or max(abs(gap - spacing) for gap in gaps) > spacing * 0.15:
                continue
            result.append(
                {
                    "line_count": len(run),
                    "kind": "six-line-tab-candidate" if len(run) == 6 else "five-line-standard-notation",
                    "x1": group["x1"],
                    "x2": group["x2"],
                    "y_positions": sorted(run, reverse=True),
                    "string_spacing_pt": spacing,
                }
            )
    return result


def inspect_pdf(path: Path, *, page_number: int | None = None, max_fret: int = 36) -> dict[str, Any]:
    if not 0 <= max_fret <= 36:
        raise ValueError("max_fret must be between 0 and 36")
    path = Path(path)
    reader = _reader()(str(path), strict=False)
    if page_number is not None and not 1 <= page_number <= len(reader.pages):
        raise ValueError(f"Page must be 1..{len(reader.pages)}")
    indices = range(len(reader.pages)) if page_number is None else [page_number - 1]
    pages, total_text, total_vectors = [], 0, 0
    for index in indices:
        page = reader.pages[index]
        items, fonts = [], Counter()
        error = None

        def visit(text, cm, tm, font_dict, font_size, *, _items=items, _fonts=fonts, _page=index + 1):
            if not text:
                return
            font = str((font_dict or {}).get("/BaseFont", "unknown"))
            _fonts[font] += 1
            x = float(tm[4] * cm[0] + tm[5] * cm[2] + cm[4])
            y = float(tm[5] * cm[3] + tm[4] * cm[1] + cm[5])
            size = float(font_size)
            effective_size = _effective_font_size(size, cm, tm)
            _items.append(
                TextItem(
                    _page,
                    text,
                    x,
                    y,
                    len(text) * size * 0.5,
                    size,
                    font,
                    size,
                    effective_size,
                    f"t{_page}-{len(_items) + 1}",
                )
            )

        try:
            page.extract_text(visitor_text=visit)
        except Exception as exc:
            error = str(exc)
        lines, vectors = _pdf_path_geometry(page)
        total_text += len(items)
        total_vectors += vectors
        xobjects = page.get("/Resources", {}).get("/XObject", {})
        image_count = 0
        for reference in xobjects.values() if xobjects else []:
            with contextlib.suppress(Exception):
                image_count += int(reference.get_object().get("/Subtype") == "/Image")
        numeric = [
            asdict(item)
            for item in items
            if re.fullmatch(r"\s*\d{1,2}\s*", item.text) and int(item.text.strip()) <= max_fret
        ]
        systems = _staff_candidates(lines)
        has_vector = bool(vectors)
        if items or has_vector:
            classification = "text/vector"
        elif image_count:
            classification = "embedded-raster-scan"
        else:
            classification = "unknown"
        if (items or has_vector) and image_count:
            classification = "mixed-content"
        if any("tab" in font.lower() or "music" in font.lower() for font in fonts):
            classification = "custom-music-font"
        pages.append(
            {
                "page": index + 1,
                "width_pt": float(page.mediabox.width),
                "height_pt": float(page.mediabox.height),
                "text_object_count": len(items),
                "text_character_count": sum(len(item.text) for item in items),
                "used_fonts": sorted(fonts),
                "text_objects": [asdict(item) for item in items],
                "numeric_text_objects": numeric,
                "horizontal_lines": sum(line["orientation"] == "horizontal" for line in lines),
                "vertical_lines": sum(line["orientation"] == "vertical" for line in lines),
                "lines": lines,
                "vector_object_count": vectors,
                "embedded_image_count": image_count,
                "classification": classification,
                "tab_systems": systems,
                "six_line_candidates": [system for system in systems if system["line_count"] == 6],
                "error": error,
                "geometry_status": (
                    "simple m/l/rectangle paths parsed; curves and unusual graphics states may be incomplete"
                ),
            }
        )
    return {
        "schema": "auritab.pdf-inspection/1",
        "source_pdf": str(path.resolve()),
        "page_count": len(reader.pages),
        "inspected_page_count": len(pages),
        "text_object_count": total_text,
        "vector_operator_count": total_vectors,
        "pages": pages,
        "limitations": [
            "Only simple straight paths and rectangles are geometrically classified.",
            "No OCR for raster scans or decoding of custom music-font glyphs.",
            "A six-line candidate is geometric evidence, not proof of TAB semantics.",
        ],
    }


def _write_layout_preview(
    report: dict[str, Any], path: Path, extraction: dict[str, Any] | None = None
) -> None:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return
    pages = report.get("pages", [])
    if not pages:
        return
    scale, margin, gap = 1.5, 24, 28
    dimensions = [
        (max(1, round(page["width_pt"] * scale)), max(1, round(page["height_pt"] * scale))) for page in pages
    ]
    canvas = Image.new(
        "RGB",
        (
            max(w for w, _ in dimensions) + margin * 2,
            sum(h for _, h in dimensions) + gap * (len(pages) - 1) + margin * 2,
        ),
        "white",
    )
    draw = ImageDraw.Draw(canvas)
    top = margin
    for page, (width, height) in zip(pages, dimensions, strict=True):
        draw.rectangle((margin, top, margin + width, top + height), outline="#888")
        for line in page["lines"]:
            draw.line(
                (
                    margin + line["x1"] * scale,
                    top + height - line["y1"] * scale,
                    margin + line["x2"] * scale,
                    top + height - line["y2"] * scale,
                ),
                fill="#426b8a",
            )
        for item in page["text_objects"]:
            draw.text(
                (margin + item["x"] * scale, top + height - item["y"] * scale - 8),
                item["text"],
                fill="#222",
            )
        for candidate in (extraction or {}).get("candidate_annotations", []):
            if candidate["page"] != page["page"]:
                continue
            x = margin + candidate["x"] * scale
            y = top + height - candidate["y"] * scale
            color = "#16833b" if candidate["status"] == "accepted" else "#d98200"
            radius = max(5, round(4 * scale))
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=color, width=2)
            draw.text((x + radius, y - radius), f"{candidate['fret']} s{candidate['string']}", fill=color)
        top += height + gap
    canvas.save(path)


def write_inspection(report: dict[str, Any], output_dir: Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pdf_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with (out / "pdf_text_objects.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = [
            "page",
            "object_id",
            "text",
            "x",
            "y",
            "width",
            "height",
            "font",
            "font_size",
            "effective_font_size",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(item for page in report["pages"] for item in page["text_objects"])
    with (out / "pdf_lines.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ["page", "x1", "y1", "x2", "y2", "orientation", "length", "width"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({"page": page["page"], **line} for page in report["pages"] for line in page["lines"])
    _write_layout_preview(report, out / "pdf_layout_preview.png")


def write_extraction_previews(
    report: dict[str, Any], output_dir: Path, extraction: dict[str, Any] | None = None
) -> None:
    _write_layout_preview(report, Path(output_dir) / "annotated_pdf_preview.png", extraction)


def write_pdf_summary(
    report: dict[str, Any],
    output_dir: Path,
    *,
    extraction: dict[str, Any] | None = None,
    max_fret: int = 22,
) -> Path:
    """Schrijf een compacte per-pagina samenvatting van inspectie en extractie."""
    data = extraction or {}
    annotations = data.get("candidate_annotations", [])
    rejected = data.get("rejected_candidates", [])
    warnings = data.get("warnings", [])
    system_diagnostics = data.get("system_diagnostics", [])
    pages = []
    for page in report.get("pages", []):
        page_number = page["page"]
        page_annotations = [item for item in annotations if item.get("page") == page_number]
        page_rejected = [item for item in rejected if item.get("page") == page_number]
        accepted = [item for item in page_annotations if item.get("status") == "accepted"]
        ambiguous = [item for item in page_annotations if item.get("status") == "ambiguous"]
        event_ids = {item["event_id"] for item in accepted if item.get("event_id")}
        systems = page.get("tab_systems", [])
        page_systems = [
            {key: value for key, value in item.items() if key != "page"}
            for item in system_diagnostics
            if item.get("page") == page_number
        ]
        rejection_reasons: dict[str, int] = {}
        for item in page_rejected:
            reason = str(item.get("reason", "unknown"))
            rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
        notes_per_string: dict[str, int] = {}
        fret_distribution: dict[str, int] = {}
        for item in accepted:
            string = str(item.get("string"))
            fret = str(item.get("fret"))
            notes_per_string[string] = notes_per_string.get(string, 0) + 1
            fret_distribution[fret] = fret_distribution.get(fret, 0) + 1
        pages.append(
            {
                "page_number": page_number,
                "page_classification": page.get("classification"),
                "page_dimensions": {
                    "width_pt": page.get("width_pt"),
                    "height_pt": page.get("height_pt"),
                },
                "font_names": page.get("used_fonts", []),
                "text_objects_count": page.get("text_object_count", 0),
                "numeric_tokens_count": len(page.get("numeric_text_objects", [])),
                "horizontal_lines_count": page.get("horizontal_lines", 0),
                "vertical_lines_count": page.get("vertical_lines", 0),
                "detected_tab_systems": sum(1 for s in systems if s.get("line_count") == 6),
                "detected_standard_staffs": sum(1 for s in systems if s.get("line_count") == 5),
                # candidate = accepted + ambiguous + rejected (elke numerieke token telt één keer)
                "candidate_fret_tokens": len(accepted) + len(ambiguous) + len(page_rejected),
                "accepted_fret_tokens": len(accepted),
                "ambiguous_fret_tokens": len(ambiguous),
                "rejected_fret_tokens": len(page_rejected),
                "rejection_reasons": rejection_reasons,
                "extracted_events": len(event_ids),
                "extracted_notes": len(accepted),
                "notes_per_string": notes_per_string,
                "fret_distribution": fret_distribution,
                "double_digit_fret_count": sum(1 for item in accepted if int(item.get("fret", 0)) >= 10),
                "warnings_count": sum(1 for warning in warnings if f"Page {page_number}" in warning),
                "geometry_status": page.get("geometry_status"),
                # Additief: per-systeemdiagnostiek voor verticale uitlijning.
                "systems": page_systems,
            }
        )
    summary = {
        "schema": "auritab.pdf-summary/1",
        "source_pdf": report.get("source_pdf"),
        "max_fret": max_fret,
        "extraction_supported": bool(data.get("supported", False)),
        "pages": pages,
        "limitations": [
            "Counts come from geometric inspection; there is no OCR or music-font decoding.",
            "warnings_count telt alleen waarschuwingen die aan deze pagina zijn gekoppeld.",
            "No extraction accuracy is reported without manually validated ground truth.",
        ],
    }
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    path = output / "pdf_summary.json"
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fields = [
        "page",
        "system_index",
        "object_id",
        "original_text",
        "normalized_text",
        "font",
        "font_size",
        "effective_font_size",
        "x",
        "original_y",
        "corrected_y",
        "baseline_offset",
        "nearest_line_y",
        "nearest_string_index",
        "distance_before",
        "distance_after",
        "distance_threshold",
        "classification",
        "decision",
        "rejection_reason",
        "event_index",
    ]
    with (output / "fret_assignment_debug.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data.get("fret_assignment_debug", []))
    return path


def _placement_for_number(
    item: dict[str, Any], systems: list[dict[str, Any]], page_number: int, ordinal: int
) -> dict[str, Any]:
    """Bepaal het systeem en de ruwe (baseline) afstand tot de dichtstbijzijnde snaar."""
    original = str(item.get("text", ""))
    normalized = original.strip()
    x_left = float(item.get("x", 0.0))
    text_width = max(0.0, float(item.get("width", 0.0)))
    center_x = x_left + text_width / 2
    y = float(item.get("y", 0.0))
    font_size = float(item.get("font_size", 0.0))
    effective_font_size = float(item.get("effective_font_size", font_size)) or font_size
    best: dict[str, Any] | None = None
    saw_x_range = False
    for index, system in enumerate(systems):
        if not float(system["x1"]) <= center_x <= float(system["x2"]):
            continue
        saw_x_range = True
        ys = [float(value) for value in system["y_positions"]]
        spacing = float(system["string_spacing_pt"])
        nearest = min(range(6), key=lambda position: abs(y - ys[position]))
        distance = abs(y - ys[nearest])
        candidate = {
            "system_index": index,
            "spacing": spacing,
            "ys": ys,
            "nearest_line_y": ys[nearest],
            "nearest_string_index": nearest,
            "distance_before": distance,
        }
        if best is None or distance < best["distance_before"]:
            best = candidate
    if best is None:
        classification = "numeric_outside_tab_region"
        nearest_line_y = None
        nearest_string = None
        distance = None
        spacing = 12.0
        threshold = None
        system_index = None
    else:
        spacing = best["spacing"]
        threshold = spacing * 0.35
        system_index = best["system_index"]
        nearest_line_y = best["nearest_line_y"]
        nearest_string = best["nearest_string_index"]
        distance = best["distance_before"]
        # Ruime voorselectie voor kalibratie; de uiteindelijke tolerantie blijft
        # conservatief (0.35 * lokale snaarafstand).
        classification = (
            "plausible_fret_candidate"
            if best["distance_before"] <= spacing * 0.75
            else "numeric_annotation_near_system"
        )
    return {
        "page": page_number,
        "system_index": system_index,
        "object_id": str(item.get("object_id") or f"p{page_number}-n{ordinal + 1}"),
        "original_text": original,
        "normalized_text": normalized,
        "font": str(item.get("font", "unknown")),
        "font_size": font_size,
        "effective_font_size": effective_font_size,
        "x": center_x,
        "x_left": x_left,
        "x_right": x_left + text_width,
        "original_y": y,
        "fret": int(normalized),
        "ys": best["ys"] if best is not None else [],
        "spacing": spacing,
        "nearest_line_y": nearest_line_y,
        "nearest_string_index": nearest_string,
        "distance_before": distance,
        "distance_threshold": threshold,
        "classification": classification,
        "saw_x_range": saw_x_range,
    }


def _calibrate_offsets(placements: list[dict[str, Any]]) -> dict[tuple[str, float], dict[str, Any]]:
    """Robuuste, schaalbewuste baseline-offset per font-/groottegroep."""
    groups: dict[tuple[str, float], list[dict[str, Any]]] = {}
    for placement in placements:
        if placement["classification"] != "plausible_fret_candidate":
            continue
        key = (placement["font"], round(float(placement["effective_font_size"]), 2))
        groups.setdefault(key, []).append(placement)
    result: dict[tuple[str, float], dict[str, Any]] = {}
    for key, items in groups.items():
        residuals: list[float] = []
        spacings: list[float] = []
        for item in items:
            spacing = float(item["spacing"])
            # Alleen plausibele baseline-correcties: geen annotaties en geen
            # bijna volledige snaarverschuiving (periodieke ambiguïteit).
            residual = float(item["nearest_line_y"]) - float(item["original_y"])
            if -0.02 * spacing <= residual <= 0.45 * spacing:
                residuals.append(residual)
                spacings.append(spacing)
        font_size = key[1]
        median_spacing = statistics.median(spacings) if spacings else 12.0
        prior = min(0.35 * font_size, 0.45 * median_spacing)
        if len(residuals) < 3:
            result[key] = {
                "offset": prior,
                "method": "font_metric_fallback",
                "confidence": "low",
                "sample_count": len(residuals),
            }
            continue
        offset = statistics.median(residuals)
        limit = 0.45 * min(spacings)
        if offset < 0.02 * min(spacings):
            result[key] = {
                "offset": 0.0,
                "method": "on_line_group",
                "confidence": "medium",
                "sample_count": len(residuals),
            }
        elif offset <= limit:
            spread = max(abs(value - offset) for value in residuals)
            confidence = "high" if len(residuals) >= 5 and spread <= 0.08 * min(spacings) else "medium"
            result[key] = {
                "offset": offset,
                "method": "calibrated_median",
                "confidence": confidence,
                "sample_count": len(residuals),
            }
        else:
            result[key] = {
                "offset": prior,
                "method": "font_metric_fallback",
                "confidence": "low",
                "sample_count": len(residuals),
            }
    return result


def _debug_row(
    placement: dict[str, Any],
    *,
    decision: str,
    rejection_reason: str = "",
    corrected_y: float | None = None,
    baseline_offset: float | None = None,
    nearest_line_y: float | None = None,
    nearest_string_index: int | None = None,
    distance_after: float | None = None,
    event_index: int | None = None,
) -> dict[str, Any]:
    return {
        "page": placement["page"],
        "system_index": placement["system_index"],
        "object_id": placement["object_id"],
        "original_text": placement["original_text"],
        "normalized_text": placement["normalized_text"],
        "font": placement["font"],
        "font_size": round(float(placement["font_size"]), 3),
        "effective_font_size": round(float(placement["effective_font_size"]), 3),
        "x": round(float(placement["x"]), 3),
        "original_y": round(float(placement["original_y"]), 3),
        "corrected_y": round(corrected_y, 3) if corrected_y is not None else "",
        "baseline_offset": round(baseline_offset, 3) if baseline_offset is not None else "",
        "nearest_line_y": round(nearest_line_y, 3) if nearest_line_y is not None else "",
        "nearest_string_index": nearest_string_index if nearest_string_index is not None else "",
        "distance_before": (
            round(float(placement["distance_before"]), 3) if placement["distance_before"] is not None else ""
        ),
        "distance_after": round(distance_after, 3) if distance_after is not None else "",
        "distance_threshold": (
            round(float(placement["distance_threshold"]), 3)
            if placement["distance_threshold"] is not None
            else ""
        ),
        "classification": placement["classification"],
        "decision": decision,
        "rejection_reason": rejection_reason,
        "event_index": event_index if event_index is not None else "",
    }


def extract_six_line_tab_draft(
    report: dict[str, Any], *, tuning: str | Tuning = "eadgbe", capo: int = 0, max_fret: int = 24
):
    parsed = parse_tuning(tuning) if isinstance(tuning, str) else tuning
    if not 0 <= max_fret <= 36:
        raise ValueError("max_fret must be between 0 and 36")
    draft = {
        "schema": "auritab.reference/1",
        "id": "unverified-pdf-draft",
        "title": "Unverified PDF extraction",
        "source_audio": None,
        "source_pdf": report.get("source_pdf"),
        "tuning": parsed.note_names(),
        "capo": capo,
        "tempo": None,
        "time_signature": None,
        "source_type": "automatically_extracted",
        "annotation_type": "automatically_extracted",
        "fingering_type": "unknown",
        "parts": [],
        "validation_status": "unverified",
    }
    warnings, parts, annotations = [], [], []
    rejected: list[dict[str, Any]] = []
    debug_rows: list[dict[str, Any]] = []
    system_diagnostics: list[dict[str, Any]] = []
    for page in report.get("pages", []):
        page_number = page["page"]
        # Leesvolgorde: bovenste systeem eerst.
        systems = sorted(
            (system for system in page.get("six_line_candidates", []) if system["line_count"] == 6),
            key=lambda system: -float(system["y_positions"][0]),
        )
        numeric = [
            item
            for item in page.get("numeric_text_objects", [])
            if re.fullmatch(r"\s*\d{1,2}\s*", str(item["text"]))
            and 0 <= int(str(item["text"]).strip()) <= max_fret
        ]
        debug_by_id: dict[str, dict[str, Any]] = {}
        if not systems:
            if page.get("tab_systems"):
                warnings.append(f"Page {page_number}: five-line notation is not interpreted as guitar TAB.")
            for index, item in enumerate(numeric):
                placement = _placement_for_number(item, systems, page_number, index)
                reason = "no_six_line_system"
                rejected.append(
                    {
                        "page": page_number,
                        "text": placement["normalized_text"],
                        "x": placement["x"],
                        "y": placement["original_y"],
                        "reason": reason,
                        "object_id": placement["object_id"],
                        "original_text": placement["original_text"],
                        "normalized_text": placement["normalized_text"],
                        "font": placement["font"],
                        "font_size": placement["font_size"],
                        "effective_font_size": placement["effective_font_size"],
                        "system_index": None,
                        "classification": placement["classification"],
                        "distance_before": placement["distance_before"],
                    }
                )
                debug_rows.append(_debug_row(placement, decision="rejected", rejection_reason=reason))
            continue

        placements = [
            _placement_for_number(item, systems, page_number, index) for index, item in enumerate(numeric)
        ]
        calibration = _calibrate_offsets(placements)
        located: list[dict[str, Any]] = []
        for placement in placements:
            if placement["classification"] != "plausible_fret_candidate":
                reason = "too_far_from_string" if placement["saw_x_range"] else "outside_system_x_range"
                rejected.append(
                    {
                        "page": page_number,
                        "text": placement["normalized_text"],
                        "x": placement["x"],
                        "y": placement["original_y"],
                        "reason": reason,
                        "object_id": placement["object_id"],
                        "original_text": placement["original_text"],
                        "normalized_text": placement["normalized_text"],
                        "font": placement["font"],
                        "font_size": placement["font_size"],
                        "effective_font_size": placement["effective_font_size"],
                        "system_index": placement["system_index"],
                        "classification": placement["classification"],
                        "distance_before": placement["distance_before"],
                    }
                )
                row = _debug_row(placement, decision="rejected", rejection_reason=reason)
                debug_rows.append(row)
                debug_by_id[placement["object_id"]] = row
                continue
            key = (placement["font"], round(float(placement["effective_font_size"]), 2))
            group = calibration[key]
            ys = placement["ys"]
            threshold = float(placement["distance_threshold"])
            options = []
            for offset in sorted({0.0, float(group["offset"])}):
                corrected_y = float(placement["original_y"]) + offset
                nearest = min(range(6), key=lambda position: abs(corrected_y - ys[position]))
                options.append(
                    {
                        "offset": offset,
                        "corrected_y": corrected_y,
                        "nearest": nearest,
                        "line": ys[nearest],
                        "distance": abs(corrected_y - ys[nearest]),
                    }
                )
            accepted_options = [option for option in options if option["distance"] <= threshold]
            reason = ""
            chosen = (
                min(accepted_options, key=lambda option: (option["distance"], -option["offset"]))
                if accepted_options
                else options[-1]
            )
            if len({option["nearest"] for option in accepted_options}) > 1:
                decision = "ambiguous"
                warnings.append(
                    f"Page {page_number}: object {placement['object_id']} near x={placement['x']:.1f} has "
                    "two plausible string assignments; no fret was accepted."
                )
            elif accepted_options:
                decision = "accepted"
            else:
                decision = "rejected"
                reason = "too_far_from_string"
                rejected.append(
                    {
                        "page": page_number,
                        "text": placement["normalized_text"],
                        "x": placement["x"],
                        "y": placement["original_y"],
                        "reason": reason,
                        "object_id": placement["object_id"],
                        "original_text": placement["original_text"],
                        "normalized_text": placement["normalized_text"],
                        "font": placement["font"],
                        "font_size": placement["font_size"],
                        "effective_font_size": placement["effective_font_size"],
                        "system_index": placement["system_index"],
                        "classification": placement["classification"],
                        "distance_before": placement["distance_before"],
                        "distance_after": chosen["distance"],
                        "distance_threshold": threshold,
                        "nearest_string_index": chosen["nearest"],
                    }
                )
            row = _debug_row(
                placement,
                decision=decision,
                rejection_reason=reason if decision == "rejected" else "",
                corrected_y=chosen["corrected_y"],
                baseline_offset=chosen["offset"],
                nearest_line_y=chosen["line"],
                nearest_string_index=chosen["nearest"],
                distance_after=chosen["distance"],
            )
            debug_rows.append(row)
            debug_by_id[placement["object_id"]] = row
            if decision == "rejected":
                continue
            record = {
                "x": placement["x"],
                "x_left": placement["x_left"],
                "x_right": placement["x_right"],
                "y": placement["original_y"],
                "corrected_y": chosen["corrected_y"],
                "baseline_offset": chosen["offset"],
                "string": chosen["nearest"],
                "fret": placement["fret"],
                "page": page_number,
                "font_size": placement["font_size"],
                "effective_font_size": placement["effective_font_size"],
                "font": placement["font"],
                "object_id": placement["object_id"],
                "original_text": placement["original_text"],
                "normalized_text": placement["normalized_text"],
                "system_index": placement["system_index"],
                "distance_before": placement["distance_before"],
                "distance_after": chosen["distance"],
                "distance_threshold": threshold,
                "nearest_line_y": chosen["line"],
                "alignment_method": group["method"],
                "alignment_confidence": group["confidence"],
                "status": decision,
            }
            if decision == "accepted":
                located.append(record)
            else:
                # Blijf zichtbaar in annotaties en diagnostics, maar nooit als score-event.
                annotations.append(
                    {
                        **record,
                        "event_id": None,
                        "decision": "ambiguous",
                        "rejection_reason": "",
                    }
                )

        # Tekst die cijfers bevat maar geen schoon 1-2-cijferig fretnummer is,
        # wordt expliciet afgewezen in plaats van stil genegeerd.
        numeric_keys = {(item.get("text"), item.get("x"), item.get("y")) for item in numeric}
        for item in page.get("text_objects", []):
            text = str(item.get("text", ""))
            if not text.strip():
                continue
            if (
                any(character.isdigit() for character in text)
                and (item.get("text"), item.get("x"), item.get("y")) not in numeric_keys
            ):
                placement = _placement_for_number(
                    {**item, "text": text.strip()[:2] if text.strip()[:2].isdigit() else "0"},
                    systems,
                    page_number,
                    len(placements),
                )
                placement["original_text"] = text
                placement["normalized_text"] = text.strip()
                placement["classification"] = "non_numeric_digit_text"
                reason = "not_a_single_fret_number"
                rejected.append(
                    {
                        "page": page_number,
                        "text": text.strip(),
                        "x": placement["x"],
                        "y": placement["original_y"],
                        "reason": reason,
                        "object_id": placement["object_id"],
                        "original_text": text,
                        "normalized_text": text.strip(),
                        "font": placement["font"],
                        "font_size": placement["font_size"],
                        "effective_font_size": placement["effective_font_size"],
                        "system_index": placement["system_index"],
                        "classification": placement["classification"],
                        "distance_before": placement["distance_before"],
                    }
                )
                debug_rows.append(_debug_row(placement, decision="rejected", rejection_reason=reason))

        # Koppel kandidaten per systeem: hetzelfde x-coördinaat in twee
        # verschillende systemen is geen akkoord en geen duplicaat.
        events: list[dict[str, Any]] = []
        system_event_counts = [0] * len(systems)
        for system_index, system in enumerate(systems):
            # Close x coordinates on different strings indicate a chord, but two
            # non-overlapping frets on the same string are sequential notes. Do not
            # collapse those into one ambiguous chord merely because the system has
            # a small string spacing. Truly overlapping duplicate glyph boxes remain
            # ambiguous and are handled below.
            system_candidates = sorted(
                (candidate for candidate in located if candidate["system_index"] == system_index),
                key=lambda candidate: candidate["x"],
            )
            x_tolerance = max(1.5, float(system["string_spacing_pt"]) * 0.55)
            clusters: list[dict[str, Any]] = []
            for candidate in system_candidates:
                if not clusters or candidate["x"] - clusters[-1]["anchor_x"] > x_tolerance:
                    clusters.append({"anchor_x": candidate["x"], "items": []})
                current = clusters[-1]
                same_string = [item for item in current["items"] if item["string"] == candidate["string"]]
                overlaps_same_string = any(
                    candidate["x_left"] < item["x_right"] and item["x_left"] < candidate["x_right"]
                    for item in same_string
                )
                if same_string and not overlaps_same_string:
                    clusters.append({"anchor_x": candidate["x"], "items": []})
                    current = clusters[-1]
                current["items"].append(candidate)

            for cluster in clusters:
                group_items = cluster["items"]
                candidates_by_string: dict[int, list[dict[str, Any]]] = {}
                for candidate in group_items:
                    candidates_by_string.setdefault(candidate["string"], []).append(candidate)
                duplicate_strings = {
                    string for string, candidates in candidates_by_string.items() if len(candidates) > 1
                }
                by_string: dict[int, dict[str, Any]] = {}
                for string, candidates in candidates_by_string.items():
                    if string in duplicate_strings:
                        continue
                    candidate = candidates[0]
                    fret = candidate["fret"]
                    by_string[string] = {
                        "midi_pitch": parsed.high_first()[string] + fret + capo,
                        "string": string,
                        "fret": fret,
                    }
                if duplicate_strings:
                    duplicate_candidates = [
                        candidate
                        for string in duplicate_strings
                        for candidate in candidates_by_string[string]
                    ]
                    for candidate in duplicate_candidates:
                        candidate["status"] = "ambiguous"
                        row = debug_by_id.get(candidate["object_id"])
                        if row is not None:
                            row["decision"] = "ambiguous"
                    warnings.append(
                        f"Page {page_number}: multiple fret-like numbers on string(s) "
                        f"{', '.join(str(value) for value in sorted(duplicate_strings))} near "
                        f"x={cluster['anchor_x']:.1f}; ambiguous string candidates excluded."
                    )
                # Ambiguous candidates remain available to the preview and warning report,
                # but an event with no confidently assigned notes is not imported as a score event.
                notes = sorted(by_string.values(), key=lambda note: note["string"])
                if notes:
                    event_id = f"pdf-p{page_number}-e{len(events)}"
                    events.append(
                        {
                            "id": event_id,
                            "sequence_index": len(events),
                            "measure_index": None,
                            "onset_beats": None,
                            "duration_beats": None,
                            "onset_s": None,
                            "offset_s": None,
                            "annotation_confidence": None,
                            "notes": notes,
                        }
                    )
                    system_event_counts[system_index] += 1
                else:
                    event_id = None
                for candidate in group_items:
                    annotations.append(
                        {
                            **candidate,
                            "event_id": event_id,
                            "status": candidate.get("status", "accepted"),
                            "decision": candidate.get("status", "accepted"),
                            "rejection_reason": "",
                        }
                    )
                    row = debug_by_id.get(candidate["object_id"])
                    if row is not None and event_id is not None:
                        row["event_index"] = len(events) - 1

        for index, system in enumerate(systems):
            page_annotations = [
                item for item in annotations if item["page"] == page_number and item["system_index"] == index
            ]
            accepted_items = [item for item in page_annotations if item["status"] == "accepted"]
            ambiguous_items = [item for item in page_annotations if item["status"] == "ambiguous"]
            region_rejects = [
                item
                for item in rejected
                if item.get("page") == page_number and item.get("system_index") == index
            ]
            region_placements = [item for item in placements if item["system_index"] == index]
            plausible = [
                item for item in region_placements if item["classification"] == "plausible_fret_candidate"
            ]
            used_offsets = sorted({round(float(item["baseline_offset"]), 3) for item in accepted_items})
            before = [float(item["distance_before"]) for item in accepted_items]
            after = [float(item["distance_after"]) for item in accepted_items]
            reasons = Counter(str(item["reason"]) for item in region_rejects)
            notes_per_string = Counter(str(item["string"]) for item in accepted_items)
            diagnostics = {
                "page": page_number,
                "system_index": index,
                "string_line_positions": [float(value) for value in system["y_positions"]],
                "mean_string_spacing": round(float(system["string_spacing_pt"]), 3),
                "x_min": float(system["x1"]),
                "x_max": float(system["x2"]),
                "numeric_objects_in_region": len(region_placements),
                "plausible_fret_candidates": len(plausible),
                "accepted_fret_tokens": len(accepted_items),
                "ambiguous_fret_tokens": len(ambiguous_items),
                "rejected_fret_tokens": len(region_rejects),
                "extracted_events": system_event_counts[index],
                "extracted_notes": len(accepted_items),
                "notes_per_string": dict(sorted(notes_per_string.items())),
                "rejection_reasons": dict(sorted(reasons.items())),
                "alignment_method": (
                    ", ".join(sorted({str(item["alignment_method"]) for item in accepted_items})) or "none"
                ),
                "alignment_confidence": (
                    min(
                        (str(item["alignment_confidence"]) for item in accepted_items),
                        key=lambda value: {"low": 0, "medium": 1, "high": 2}.get(value, 0),
                        default="none",
                    )
                ),
                "baseline_offsets_pt": used_offsets,
                "distance_before_pt": {
                    "median": round(statistics.median(before), 3) if before else None,
                    "max": round(max(before), 3) if before else None,
                },
                "distance_after_pt": {
                    "median": round(statistics.median(after), 3) if after else None,
                    "max": round(max(after), 3) if after else None,
                },
            }
            system_diagnostics.append(diagnostics)
            if len(plausible) >= 5 and len(accepted_items) <= max(1, len(plausible) // 5):
                warnings.append(
                    f"Page {page_number}: system {index} has {len(plausible)} plausible numeric fret objects "
                    f"but only {len(accepted_items)} accepted; check vertical alignment."
                )
            elif not plausible and not accepted_items:
                warnings.append(
                    f"Page {page_number}: system {index} has no plausible numeric fret objects; "
                    "treated as empty."
                )
        if events:
            parts.append({"id": f"lead-p{page_number}", "role": "lead", "events": events})
    draft["parts"] = parts
    if parts:
        warnings.append(
            "Unverified geometry draft; manually review measures, techniques, ties, "
            "repeats, and TAB semantics. Fret numbers are physical positions; derived MIDI "
            "pitches are nominal and bends/slides are not detected."
        )
    else:
        warnings.append("No supported six-line TAB layout found; numeric objects were not imported as frets.")
    return draft, {
        "supported": bool(parts),
        "max_fret": max_fret,
        "warnings": warnings,
        "candidate_annotations": annotations,
        "rejected_candidates": rejected,
        "fret_assignment_debug": debug_rows,
        "system_diagnostics": system_diagnostics,
        "limitations": [
            "Numbers are treated as frets only when located on a detected six-line system.",
            "A PDF text position is a baseline; the vertical offset is calibrated per font/size group "
            "from geometrically plausible candidates, with a conservative font-metric fallback.",
            "Measure numbers, techniques, ties, repeats, and custom-font glyphs are not decoded.",
            "Fret numbers are physical positions; MIDI pitch is nominal. Missing bend/slide detection "
            "means unknown, not proven absent.",
            "Closely spaced values and ambiguous same-string collisions require manual review.",
        ],
    }


# EOF
