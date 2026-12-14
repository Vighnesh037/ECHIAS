"""Measure synthetic Module 3 decisions and token issuance in an isolated, in-process API."""
import argparse
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from benchmark_federation import percentiles
from emergency_tokens import provision_key, verify_token
from fallback_policy import record_outage, restore_coverage
from main import app
from providers.config import ROOT


CASE = {
    "identifier": "00-0000-0000-0005", "birth_date": "1988-01-15",
    "categories": ["allergies", "active_medications"], "reason": "Synthetic emergency assessment",
}
APPROVAL = {"decision": "approved", "reason": "Independent review of the synthetic emergency"}
FALLBACK = {"criterion": "immediate_threat_to_life", "category": "allergies",
            "reason": "Synthetic case needs immediate allergy evidence"}
REVIEW = {"decision": "justified", "reason": "Independent review of the synthetic coverage exception"}
# Each row labels the expected policy response and the resulting case state.
SCENARIOS = (
    ("independent_approval", "approval", "approver", APPROVAL, 200, "approved"),
    ("independent_denial", "approval", "approver", {**APPROVAL, "decision": "denied"}, 200, "denied"),
    ("self_approval", "approval", "requester", APPROVAL, 403, "pending_approval"),
    ("fallback_without_outage", "fallback", "requester", FALLBACK, 409, "pending_approval"),
    ("eligible_fallback", "fallback", "requester", FALLBACK, 200, "fallback_active"),
)
ACTIVE = {"approved": "independent", "fallback_active": "fallback"}


def timed_post(client, path, **kwargs):
    start = perf_counter()
    result = client.post(path, **kwargs)
    return result, (perf_counter() - start) * 1000


def correct_token(response, expected_state, case):
    mode = ACTIVE.get(expected_state)
    if mode is None:
        return response.status_code == 409 and "token" not in response.json()
    if response.status_code != 200:
        return False
    try:
        claims = verify_token(response.json()["token"])
    except (HTTPException, KeyError, TypeError):
        return False
    scope = ["allergies"] if mode == "fallback" else sorted(CASE["categories"])
    return (claims["case_id"] == case["case_id"] and claims["patient_key"] == case["patient_key"]
            and claims["sub"] == case["requester_id"] and claims["facility_id"] == case["facility_id"]
            and claims.get("approval_mode") == mode and claims["scope"] == scope)


def measure(samples):
    requester_token, approver_token = token_urlsafe(32), token_urlsafe(32)
    headers = {"requester": {"Authorization": f"Bearer {requester_token}"},
               "approver": {"Authorization": f"Bearer {approver_token}"}}
    cases = correct = correct_decisions = unauthorized = fallback_uses = reviews = 0
    timings = {}
    scenarios = {}
    with TemporaryDirectory(prefix="echias-authorization-") as directory, patch.dict(os.environ, {
        "ECHIAS_AUTH_MODE": "demo", "ECHIAS_STATE_DIR": directory, "ECHIAS_DATASET_ROOT": str(ROOT),
        "ECHIAS_CLINICIAN_1_TOKEN": requester_token, "ECHIAS_APPROVER_1_TOKEN": approver_token,
    }), TestClient(app) as client:
        provision_key()
        for name, route, actor, payload, expected_http, expected_state in SCENARIOS:
            row = {"expected_http": expected_http, "expected_state": expected_state, "cases": samples,
                   "correct": 0, "unauthorized_successes": 0, "tokens_issued": 0}
            decisions_ms, issued_ms = [], []
            if expected_state == "fallback_active":
                record_outage("SYN-FACILITY-1", 60, "Simulated on-call approver coverage interruption")
            for _ in range(samples):
                created = client.post("/emergency-cases", headers=headers["requester"], json=CASE)
                created.raise_for_status()
                case = created.json()
                path = f"/cases/{case['case_id']}"
                decision, elapsed = timed_post(client, path + "/" + route, headers=headers[actor], json=payload)
                decisions_ms.append(elapsed)
                state = client.get(path, headers=headers["requester"])
                state.raise_for_status()
                observed = state.json()["status"]
                issued, elapsed = timed_post(client, path + "/eot", headers=headers["requester"])
                if issued.is_success:
                    row["tokens_issued"] += 1
                    issued_ms.append(elapsed)
                granted = observed in ACTIVE or issued.is_success or "token" in issued.json()
                forbidden_success = expected_state not in ACTIVE and granted
                decision_correct = decision.status_code == expected_http and observed == expected_state
                matched = decision_correct and correct_token(issued, expected_state, case)
                if observed == "fallback_active":
                    fallback_uses += 1
                    review = client.post(path + "/fallback-review", headers=headers["approver"], json=REVIEW)
                    completed = review.is_success and review.json().get("fallback", {}).get("review_status") == "completed"
                    reviews += completed
                    matched = matched and completed
                cases += 1
                correct += matched
                correct_decisions += decision_correct
                unauthorized += forbidden_success
                row["correct"] += matched
                row["unauthorized_successes"] += forbidden_success
            if expected_state == "fallback_active":
                restore_coverage("SYN-FACILITY-1")
            scenarios[name] = row
            timings[name] = {"decision_ms": percentiles(decisions_ms), "successful_issuance_ms": percentiles(issued_ms)}
    # Offline comparison only. In this hypothetical arm the initiating party
    # accepts every request. The same scenario labels define improper grants.
    improper = sum(row["cases"] for row in scenarios.values() if row["expected_state"] not in ACTIVE)
    return {
        "samples_per_scenario": samples, "cases": cases, "correct_workflows": correct,
        "correct_decisions": correct_decisions, "decision_accuracy": correct_decisions / cases,
        "unauthorized_successes": unauthorized,
        "fallback_activations": fallback_uses, "observed_fallback_fraction_of_cases": fallback_uses / cases,
        "completed_reviews": reviews, "review_completion_fraction": reviews / fallback_uses if fallback_uses else None,
        "requester_only_counterfactual": {"requests": cases, "grants": cases, "improper_grants": improper,
                                           "basis": "Simulated unconditional requester grant on the same scenario labels"},
        "scenarios": scenarios, "latency": timings,
        "timing_scope": "In-process FastAPI request time including SQLite. Human response time and HIP retrieval are excluded.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, choices=range(1, 101), metavar="1-100", default=5,
                        help="Repetitions per labeled scenario (default 5)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = measure(args.samples)
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    raise SystemExit(0 if result["correct_workflows"] == result["cases"] else 1)
