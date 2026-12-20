from auritab.evaluation.sweep import SWEEP_VALUES


def test_sweep_is_one_factor_at_a_time_and_has_requested_values():
    assert SWEEP_VALUES["minimum_note_length_ms"] == (20, 35, 50, 80, 127.7)
    assert SWEEP_VALUES["min_amplitude"] == (0.0, 0.05, 0.075, 0.10)
    assert SWEEP_VALUES["min_duration_s"] == (0.0, 0.020, 0.030, 0.040)
    assert SWEEP_VALUES["harmonic_filter_mode"] == ("legacy", "annotate_only", "disabled")
    assert SWEEP_VALUES["dedupe_tolerance_s"] == (0.0, 0.010, 0.020, 0.030)
    assert SWEEP_VALUES["chord_tolerance_s"] == (0.0, 0.010, 0.020, 0.040)
