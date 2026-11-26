import pytest

from fingerprint_lab import evaluate
from fingerprint_matching import FEATURE_COUNT, Match, Matcher, Probe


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
