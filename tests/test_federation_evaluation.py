import json
import sys

import pytest

from evaluation import federation


def snapshot(outage=None):
    sources = []
    for n in range(1, 5):
        status = outage if n == 2 and outage else "success"
        allergies = [{"code": "fixture"}] if n in (1, 2) and status == "success" else []
        sources.append({"hip_id": f"HIP-{n}", "status": status, "evidence": {"allergies": allergies}})
    return {"sources": sources, "status": "partial" if outage else "complete",
            "total_sources": 4, "successful_sources": 3 if outage else 4}


@pytest.mark.parametrize("outage", ["unavailable", "circuit_open"])
def test_simulated_outage_requires_the_correct_provider(outage):
    result = snapshot(outage)
    assert federation.matches_scenario(result, "partial_outage")
    assert not federation.matches_scenario(result, "healthy")
    result["sources"][1]["hip_id"] = "HIP-3"
    result["sources"][2]["hip_id"] = "HIP-2"
    assert not federation.matches_scenario(result, "partial_outage")


def test_terminal_snapshot_needs_all_expected_evidence_even_after_stream_progress():
    result = snapshot()
    assert federation.matches_scenario(result, "staggered")
    result["sources"][1]["evidence"]["allergies"].clear()
    assert not federation.matches_scenario(result, "staggered")


@pytest.mark.parametrize("failure", [None, "audit_covered", "first_visible_ms", "scenario_matched", "missing_arm"])
def test_cli_checks_each_trial_and_still_writes_the_report(monkeypatch, tmp_path, failure):
    trial = {"audit_covered": True, "scenario_matched": True, "first_visible_ms": 10,
             "completion_ms": 15, "requests": 4, "successes": 4, "total_sources": 4}
    other = trial.copy()
    if failure in trial:
        other[failure] = None if failure == "first_visible_ms" else False
    summary = federation.summarize([trial, other])
    report = {"scenarios": {name: {"summary": dict.fromkeys(federation.ARMS, summary)}
                            for name in federation.SCENARIOS}}
    if failure == "missing_arm":
        del report["scenarios"]["staggered"]["summary"]["parallel_wait"]
    output = tmp_path / "report.json"
    monkeypatch.setattr(federation, "run", lambda *args: report)
    monkeypatch.setattr(sys, "argv", ["federation", "--batches", "2", "--concurrency", "1", "--output", str(output)])
    assert federation.main() == int(failure is not None)
    assert json.loads(output.read_text(encoding="utf-8")) == report
