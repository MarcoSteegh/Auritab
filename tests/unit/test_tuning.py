import pytest

from auritab.errors import AuritabError
from auritab.util.tuning import Tuning, midi_to_name, parse_note, parse_tuning


def test_parse_note_accidentals_and_octaves():
    assert parse_note("E2") == 40
    assert parse_note("E4") == 64
    assert parse_note("C4") == 60
    assert parse_note("F#3") == 54
    assert parse_note("Bb3") == 58
    assert parse_note("eb2") == 39


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("eadgbe", (40, 45, 50, 55, 59, 64)),
        ("STANDARD", (40, 45, 50, 55, 59, 64)),
        ("drop d".replace(" ", ""), (38, 45, 50, 55, 59, 64)),
        ("dadgad", (38, 45, 50, 55, 57, 62)),
        ("openg", (38, 43, 50, 55, 59, 62)),
    ],
)
def test_presets(name, expected):
    tuning = parse_tuning(name)
    assert tuning.midi == expected
    assert tuning.high_first() == tuple(reversed(expected))


def test_custom_tuning():
    tuning = parse_tuning("E2,A2,D3,G3,B3,E4")
    assert tuning.name == "Custom"
    assert tuning.midi == (40, 45, 50, 55, 59, 64)
    assert tuning.note_names() == ["E2", "A2", "D3", "G3", "B3", "E4"]


def test_custom_tuning_high_to_low_is_normalised():
    tuning = parse_tuning("E4,B3,G3,D3,A2,E2")
    assert tuning.midi == (40, 45, 50, 55, 59, 64)


def test_four_string_bass_tuning():
    tuning = parse_tuning("E1,A1,D2,G2")
    assert isinstance(tuning, Tuning)
    assert tuning.n_strings == 4
    assert tuning.high_first() == (43, 38, 33, 28)


@pytest.mark.parametrize("value", ["", "onbekend", "E2,A2,D3", "E2,E2,A2,D3,B3,E4", "E2,X2,D3,G3,B3,E4"])
def test_invalid_tunings(value):
    with pytest.raises(AuritabError) as info:
        parse_tuning(value)
    assert info.value.code == "E_TUNING"


def test_midi_to_name():
    assert midi_to_name(60) == "C4"
    assert midi_to_name(64) == "E4"
    assert midi_to_name(40) == "E2"
    assert midi_to_name(61) == "C#4"
    assert midi_to_name(21) == "A0"
