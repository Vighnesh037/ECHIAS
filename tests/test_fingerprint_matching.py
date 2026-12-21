import pytest

from evaluation.fingerprints import build_gallery, evaluate, percentile_latency
from fingerprints.matching import FEATURE_COUNT, Match, Matcher, Probe


def vector(value):
    return (value,) * FEATURE_COUNT


@pytest.fixture
def matcher():
    return Matcher({"P1": vector(0.30), "P2": vector(0.44)})


def test_search_and_verify_candidate(matcher):
    probe = Probe(vector(0.31))
    assert matcher.search(probe) == Match("candidate_found", ("P1",))
    assert matcher.verify(probe, "P1") == Match("candidate_supported", ("P1",))
    assert matcher.verify(probe, "P2") == Match("no_match")


def test_search_abstains_for_close_candidates(matcher):
    result = matcher.search(Probe(vector(0.37)))
    assert result.status == "match_ambiguous"
    assert set(result.candidates) == {"P1", "P2"}


def test_no_match_and_missing_enrollment(matcher):
    assert matcher.search(Probe(vector(0.90))) == Match("no_match")
    assert matcher.verify(Probe(vector(0.30)), "UNKNOWN") == Match("no_reference")
    assert Matcher({}).search(Probe(vector(0.30))) == Match("no_reference")


@pytest.mark.parametrize(("probe", "status"), [
    (Probe(vector(0.30), quality=0.2), "capture_failed"),
    (Probe(vector(float("nan"))), "capture_failed"),
    (Probe((0.30,)), "capture_failed"),
    (Probe(vector(0.30), integrity_ok=False), "spoof_or_tamper_suspected"),
])
def test_capture_failures_return_no_candidates(matcher, probe, status):
    assert matcher.search(probe) == Match(status)
    assert matcher.verify(probe, "P1") == Match(status)


def test_lab_is_reproducible():
    report = evaluate(seed=42, trials=100)
    assert report == evaluate(seed=42, trials=100)
    assert report["scenario_results"]["midpoint"] == "match_ambiguous"


def test_lab_tuning_and_test_partitions_are_disjoint():
    tuning = build_gallery(42, "TUNING", 100)
    test = build_gallery(42, "TEST", 100)
    assert tuning.keys().isdisjoint(test)
    assert set(tuning.values()).isdisjoint(test.values())
    assert test == build_gallery(42, "TEST", 100)
    assert test != build_gallery(43, "TEST", 100)


def test_lab_reports_open_set_recognition_and_control_failures():
    report = evaluate(seed=42, trials=12, gallery_size=100)
    assert report["partition_inventory"] == {
        "tuning_enrolled": 100, "test_enrolled": 100, "shared_enrolled_identities": 0,
    }
    for fold in (report, report["tuning"]):
        assert fold["search"]["thresholded_rank_1_recall"] <= fold["search"]["thresholded_rank_5_recall"] <= 1
        assert fold["search"]["unique_false_identification_rate"] <= fold["search"]["false_positive_identification_rate"] <= 1
        assert sum(row["trials"] for row in fold["capture_conditions"].values()) == 12
    assert report["scenario_results"]["missing"] == "capture_failed"
    assert report["scenario_results"]["suspected_tamper"] == "spoof_or_tamper_suspected"
    assert report["controlled_failures"]["unsafe_unique_control_candidates"] == 0
    assert report["controlled_failures"]["failure_to_acquire_rate"] == 2 / 5
    assert report["controlled_failures"]["failure_to_enroll_rate"] == 2 / 102


def test_lab_latency_uses_nearest_rank_percentiles():
    assert percentile_latency([4_000_000, 2_000_000, 3_000_000, 1_000_000]) == {"p50_ms": 2, "p95_ms": 4}
    assert "matcher_latency" not in evaluate(42, 2)
    timed = evaluate(42, 2, measure_latency=True)
    for fold in (timed, timed["tuning"]):
        for kind in ("search", "verification"):
            latency = fold["matcher_latency"][kind]
            assert 0 <= latency["p50_ms"] <= latency["p95_ms"]
