from auritab.reference.pdf import extract_six_line_tab_draft


def _inspection_report(numeric_text_objects):
    return {
        "source_pdf": "synthetic-tab.pdf",
        "pages": [
            {
                "page": 1,
                "six_line_candidates": [
                    {
                        "line_count": 6,
                        "x1": 0.0,
                        "x2": 200.0,
                        "y_positions": [120.0, 108.0, 96.0, 84.0, 72.0, 60.0],
                        "string_spacing_pt": 12.0,
                    }
                ],
                "tab_systems": [],
                "numeric_text_objects": numeric_text_objects,
            }
        ],
    }


def _number(text, x, y):
    return {"text": str(text), "x": x, "y": y, "width": 4.0, "font_size": 10.0}


def test_same_string_collisions_are_all_marked_ambiguous_and_excluded():
    report = _inspection_report(
        [
            _number(5, 100.0, 120.0),
            _number(7, 101.0, 120.0),
            _number(3, 100.5, 108.0),
        ]
    )

    draft, extraction = extract_six_line_tab_draft(report)

    assert len(draft["parts"]) == 1
    events = draft["parts"][0]["events"]
    assert len(events) == 1
    assert events[0]["notes"] == [{"midi_pitch": 62, "string": 1, "fret": 3}]

    annotations = extraction["candidate_annotations"]
    status_by_fret = {annotation["fret"]: annotation["status"] for annotation in annotations}
    assert status_by_fret == {5: "ambiguous", 7: "ambiguous", 3: "accepted"}
    assert all(annotation["event_id"] == events[0]["id"] for annotation in annotations)
    assert any("ambiguous string candidates excluded" in warning for warning in extraction["warnings"])


def test_ambiguous_only_cluster_is_preserved_as_unassigned_annotations():
    report = _inspection_report(
        [
            _number(10, 100.0, 120.0),
            _number(12, 101.0, 120.0),
        ]
    )

    draft, extraction = extract_six_line_tab_draft(report)

    assert draft["parts"] == []
    assert [annotation["status"] for annotation in extraction["candidate_annotations"]] == [
        "ambiguous",
        "ambiguous",
    ]
    assert all(annotation["event_id"] is None for annotation in extraction["candidate_annotations"])


def test_non_overlapping_same_string_glyphs_are_sequential_events():
    report = _inspection_report([_number(10, 70.0, 120.0), _number(12, 130.0, 120.0)])

    draft, extraction = extract_six_line_tab_draft(report)

    events = draft["parts"][0]["events"]
    assert [event["sequence_index"] for event in events] == [0, 1]
    assert [event["notes"][0]["fret"] for event in events] == [10, 12]
    assert [annotation["status"] for annotation in extraction["candidate_annotations"]] == [
        "accepted",
        "accepted",
    ]
