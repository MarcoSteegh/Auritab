import json
from pathlib import Path

import jsonschema
import pytest

import auritab.model
from auritab.errors import AuritabError
from auritab.model.score import Event, Measure, Note, Score, validate_score
from auritab.util.tuning import parse_tuning

SCHEMA_PATH = Path(auritab.model.__file__).parent / "score.schema.json"


def make_score(**overrides) -> Score:
    score = Score(
        tuning=parse_tuning("eadgbe"),
        tempo=100.0,
        time_signature=(4, 4),
        title="Test",
        source="test.wav",
        measures=[
            Measure(
                index=0,
                beats=[
                    Event(0.0, 1.0, [Note(string=1, fret=1, midi=60, velocity=0.8, confidence=0.9)]),
                    Event(
                        1.0,
                        2.0,
                        [
                            Note(string=0, fret=0, midi=64, velocity=0.7, confidence=0.8),
                            Note(string=2, fret=0, midi=55, velocity=0.6, confidence=0.7),
                        ],
                    ),
                ],
            )
        ],
    )
    for key, value in overrides.items():
        setattr(score, key, value)
    return score


def test_validate_ok():
    validate_score(make_score())


def test_json_roundtrip_and_schema():
    score = make_score()
    data = score.to_dict()
    jsonschema.validate(data, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))

    restored = Score.from_json(score.to_json())
    assert restored.to_dict()["measures"] == data["measures"]
    assert restored.tempo == 100.0
    assert restored.title == "Test"
    assert restored.tuning.midi == score.tuning.midi
    assert restored.n_notes == 3


def test_tie_flags_roundtrip_and_validate():
    score = make_score()
    score.measures[0].beats[0].tie_start = True
    score.measures.append(
        Measure(
            index=1,
            beats=[
                Event(
                    0.0,
                    0.5,
                    [Note(string=1, fret=1, midi=60)],
                    tie_stop=True,
                )
            ],
        )
    )
    validate_score(score)
    data = score.to_dict()
    jsonschema.validate(data, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    assert "tie_start" not in data["measures"][0]["beats"][1]
    restored = Score.from_dict(data)
    assert restored.measures[0].beats[0].tie_start is True
    assert restored.measures[1].beats[0].tie_stop is True


def test_schema_rejects_wrong_shape():
    data = make_score().to_dict()
    data["schema"] = "auritab.score/2"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(data, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    ("mutate", "message_part"),
    [
        (lambda s: setattr(s, "measures", []), "geen maten"),
        (lambda s: setattr(s, "tempo", 0), "Tempo"),
        (lambda s: setattr(s, "time_signature", (4, 5)), "maatsoort"),
        (lambda s: setattr(s, "capo", 30), "Capo"),
        (lambda s: s.measures[0].beats[0].__setattr__("onset", 4.5), "buiten de maat"),
        (lambda s: s.measures[0].beats[0].__setattr__("duration", 0.0), "nootduur"),
        (lambda s: s.measures[0].beats[1].__setattr__("duration", 3.5), "maateinde"),
        (lambda s: s.measures[0].beats[1].__setattr__("onset", 0.5), "overlappend"),
        (lambda s: s.measures[0].beats[0].__setattr__("notes", []), "lege beat"),
        (lambda s: s.measures[0].beats[0].notes[0].__setattr__("string", 6), "Snaar"),
        (lambda s: s.measures[0].beats[0].notes[0].__setattr__("fret", 25), "Fret"),
        (lambda s: s.measures[0].beats[0].notes[0].__setattr__("midi", 200), "MIDI"),
        (lambda s: s.measures[0].beats[0].notes[0].__setattr__("velocity", 1.5), "Velocity"),
        (lambda s: s.measures[0].beats[0].notes[0].__setattr__("confidence", -0.1), "Confidence"),
    ],
)
def test_validate_errors(mutate, message_part):
    score = make_score()
    mutate(score)
    with pytest.raises(AuritabError) as info:
        validate_score(score)
    assert info.value.code == "E_SCORE"
    assert message_part in info.value.message


def test_load_errors(tmp_path):
    with pytest.raises(AuritabError) as info:
        Score.load(tmp_path / "bestaat-niet.atab.json")
    assert info.value.code == "E_INPUT"

    bad = tmp_path / "stuk.atab.json"
    bad.write_text("{niet echt json", encoding="utf-8")
    with pytest.raises(AuritabError) as info:
        Score.load(bad)
    assert info.value.code == "E_SCORE"

    bad.write_text(json.dumps({"schema": "iets-anders"}), encoding="utf-8")
    with pytest.raises(AuritabError) as info:
        Score.load(bad)
    assert info.value.code == "E_SCORE"


def test_save_and_load(tmp_path):
    score = make_score()
    path = tmp_path / "sub" / "score.atab.json"
    score.save(path)
    loaded = Score.load(path)
    assert loaded.to_dict()["measures"] == score.to_dict()["measures"]
