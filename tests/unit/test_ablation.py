from auritab.evaluation.ablation import _passage_metrics, ablation_matrix


def test_ablation_matrix_has_expected_fixed_runs():
    runs = ablation_matrix()
    assert [run["id"] for run in runs] == ["A0", "A1", "A2", "A3", "A4"]
    assert runs[0]["profile"] == "default"
    assert runs[2]["onset_assist"] is True
    assert runs[3]["lead_selection"] == "collapse_cluster"


def test_passage_metrics_is_unavailable_without_timed_reference():
    result = _passage_metrics([], [], start_s=0.0, end_s=4.2)
    assert result["available"] is False
    assert "onset_s" in result["reason"]
