import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fingerprints import api as fingerprint

API = "/identity/fingerprint"
FIRST = {"Authorization": "Bearer test-fingerprint-requester-1"}
SECOND = {"Authorization": "Bearer test-fingerprint-requester-2"}
APPROVER = {"Authorization": "Bearer test-fingerprint-approver"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("ECHIAS_DATASET_ROOT", raising=False)
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", FIRST["Authorization"].split()[-1])
    monkeypatch.setenv("ECHIAS_CLINICIAN_2_TOKEN", SECOND["Authorization"].split()[-1])
    monkeypatch.setenv("ECHIAS_APPROVER_1_TOKEN", APPROVER["Authorization"].split()[-1])
    monkeypatch.setattr(fingerprint, "capture_store", fingerprint.CaptureStore())
    app = FastAPI()
    app.include_router(fingerprint.router)
    with TestClient(app) as client:
        yield client


def capture(client, scenario, patient=None, headers=FIRST):
    payload = {"scenario": scenario}
    if patient:
        payload["patient_key"] = patient
    response = client.post(API + "/captures", json=payload, headers=headers)
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()["capture_id"]


def search(client, capture_id, headers=FIRST):
    return client.post(API + "/candidates", json={"capture_id": capture_id}, headers=headers)


def verify(client, capture_id, candidate, birth_date=None):
    return client.post(API + "/verify", json={"capture_id": capture_id,
                                             "patient_key": candidate, "birth_date": birth_date}, headers=FIRST)


def test_fingerprint_routes_require_a_requesting_clinician(client):
    body = {"scenario": "unknown"}
    assert client.post(API + "/captures", json=body).status_code == 401
    assert client.post(API + "/captures", json=body, headers=APPROVER).status_code == 403
    fake = "A" * 32
    assert search(client, fake, headers={}).status_code == 401
    assert search(client, fake, headers=APPROVER).status_code == 403


def test_api_only_accepts_generated_fixtures_and_does_not_echo_input(client):
    body = {"scenario": "unknown", "features": ["arbitrary-input"]}
    response = client.post(API + "/captures", json=body, headers=FIRST)
    assert response.status_code == 422
    assert "arbitrary-input" not in response.text
    assert client.post(API + "/captures", json={"scenario": "enrolled"}, headers=FIRST).status_code == 422
    assert client.post(API + "/captures", json={"scenario": "enrolled", "patient_key": "P99"},
                       headers=FIRST).status_code == 404


def test_enrolled_candidate_verification_keeps_independent_corroboration_separate(client):
    capture_id = capture(client, "enrolled", "P5")
    candidate = [{"patient_key": "P5"}]
    assert search(client, capture_id).json() == {"status": "candidate_found", "candidates": candidate}
    assert verify(client, capture_id, "P5").json() == {
        "status": "candidate_supported", "candidates": candidate, "birth_date_corroborated": False,
    }
    assert verify(client, capture_id, "P5", "1988-01-15").json() == {
        "status": "candidate_supported", "candidates": candidate, "birth_date_corroborated": True,
    }
    assert verify(client, capture_id, "P5", "1988-01-16").json() == {
        "status": "demographic_mismatch", "candidates": [], "birth_date_corroborated": False,
    }
    assert verify(client, capture_id, "P1").json()["status"] == "no_match"
    assert verify(client, capture_id, "P99").json()["status"] == "no_reference"


@pytest.mark.parametrize(("scenario", "expected"), [
    ("unknown", "no_match"), ("missing", "capture_failed"), ("low_quality", "capture_failed"),
    ("tamper", "spoof_or_tamper_suspected"),
])
def test_unreliable_probes_return_no_candidate(client, scenario, expected):
    capture_id = capture(client, scenario)
    assert search(client, capture_id).json() == {"status": expected, "candidates": []}
    assert verify(client, capture_id, "P1").json() == {
        "status": expected, "candidates": [], "birth_date_corroborated": False,
    }


def test_ambiguous_probe_cannot_be_promoted_by_verification(client):
    capture_id = capture(client, "ambiguous")
    result = search(client, capture_id).json()
    assert result["status"] == "match_ambiguous"
    assert {candidate["patient_key"] for candidate in result["candidates"]} == {"P1", "P2"}
    assert verify(client, capture_id, "P1", "1974-03-15").json() == {**result, "birth_date_corroborated": False}


def test_capture_is_bound_to_operator_dataset_revision_and_expiry(client, monkeypatch, tmp_path):
    now = [100.0]
    monkeypatch.setattr(fingerprint, "monotonic", lambda: now[0])
    original = capture(client, "enrolled", "P5")
    assert search(client, original, headers=SECOND).status_code == 404

    # The external registry supports P101 and can reuse P5 without inheriting old captures.
    monkeypatch.setenv("ECHIAS_DATASET_ROOT", str(tmp_path))
    registry = tmp_path / "patient_registry.json"
    patients = {"5": {"birth_date": "1988-01-15"}, "101": {"birth_date": "1980-01-01"}}
    registry.write_text(json.dumps({"schema_version": 1, "patients": patients}), encoding="utf-8")
    assert search(client, original).status_code == 404
    isolated = capture(client, "enrolled", "P101")
    assert search(client, isolated).json()["candidates"] == [{"patient_key": "P101"}]
    patients["101"]["birth_date"] = "1980-01-02"
    registry.write_text(json.dumps({"schema_version": 1, "patients": patients}), encoding="utf-8")
    assert search(client, isolated).status_code == 404
    current = capture(client, "enrolled", "P101")
    now[0] += fingerprint.CAPTURE_SECONDS
    assert search(client, current).status_code == 404


def test_actor_rate_limit_and_capture_capacity_are_bounded(client, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(fingerprint, "monotonic", lambda: now[0])
    monkeypatch.setattr(fingerprint, "RATE_LIMIT", 2)
    monkeypatch.setattr(fingerprint, "MAX_CAPTURES", 1)
    capture_id = capture(client, "enrolled", "P5")
    assert search(client, capture_id).status_code == 200
    blocked = search(client, capture_id)
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    assert client.post(API + "/captures", json={"scenario": "unknown"}, headers=SECOND).status_code == 503
    now[0] += fingerprint.CAPTURE_SECONDS + 1
    assert capture(client, "unknown")

def test_synthetic_capture_body_is_bounded(client):
    response = client.post(API + "/captures", json={"scenario": "unknown", "features": "X" * 5000}, headers=FIRST)
    assert response.status_code == 413
    assert "XXXXX" not in response.text
