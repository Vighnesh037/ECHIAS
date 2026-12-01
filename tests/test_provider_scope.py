from shutil import copyfile
from time import time
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from emergency_tokens import PROVIDER_TOKEN_TYPE, provision_key, sign_provider_token, sign_token
from providers.app import create_app

P1_HIP1 = "SYN-P1-HIP1-OPConsultRecord-01"
P2_HIP1 = "SYN-P2-HIP1-OPConsultRecord-01"
ROUTE = "/emergency-records/" + P1_HIP1


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def hip(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("ECHIAS_ENABLE_RAW_DEMO", raising=False)
    kid = provision_key()
    public_keys = tmp_path / "provider-public-keys"
    public_keys.mkdir()
    key_name = f"{kid}.pub.pem"
    copyfile(tmp_path / "keys" / key_name, public_keys / key_name)
    monkeypatch.setenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR", str(public_keys))
    with TestClient(create_app(1)) as service:
        yield service


@pytest.fixture
def emergency_case():
    return {
        "requester_id": "SYN-CLINICIAN-1",
        "case_id": str(uuid4()),
        "patient_key": "P1",
        "facility_id": "SYN-FACILITY-1",
        "purpose": "emergency_care",
        "categories": ["allergies"],
    }


def grant(case, *, audience="HIP-1", document=P1_HIP1, lifetime=60):
    return sign_provider_token(case, audience, document, int(time()) + lifetime)


def test_hip_returns_only_scoped_evidence_and_consumes_grant(hip, emergency_case):
    token = grant(emergency_case)
    response = hip.get(ROUTE, headers=bearer(token))
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body["hip_id"] == "HIP-1"
    assert body["status"] == "success"
    assert body["document_id"] == P1_HIP1
    assert body["source_file"] == f"Bundle-{P1_HIP1}.json"
    assert body["metadata_status"] == "verified"
    assert "records" not in body
    assert set(body["evidence"]) == {"allergies"}
    allergies = body["evidence"]["allergies"]
    assert allergies and all(entry["resource_type"] == "AllergyIntolerance" for entry in allergies)
    assert hip.get(ROUTE, headers=bearer(token)).status_code == 409


def test_hip_rejects_requests_outside_grant(hip, emergency_case):
    valid = grant(emergency_case)
    assert hip.get(ROUTE).status_code == 401
    assert hip.get("/emergency-records/" + P2_HIP1, headers=bearer(valid)).status_code == 403
    wrong_patient = grant({**emergency_case, "patient_key": "P2"})
    assert hip.get(ROUTE, headers=bearer(wrong_patient)).status_code == 403
    wrong_hip = grant(emergency_case, audience="HIP-3")
    assert hip.get(ROUTE, headers=bearer(wrong_hip)).status_code == 401
    response = hip.get(ROUTE, headers=bearer(valid))
    assert response.status_code == 200


def test_hip_rejects_federation_token(hip, emergency_case):
    now = int(time())
    token = sign_token({
        "iss": "echias",
        "aud": "echias-emergency-retrieval",
        "sub": emergency_case["requester_id"],
        "jti": str(uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + 30,
        "case_id": emergency_case["case_id"],
        "patient_key": emergency_case["patient_key"],
        "facility_id": emergency_case["facility_id"],
        "purpose": emergency_case["purpose"],
        "scope": emergency_case["categories"],
        "document_id": P1_HIP1,
    })
    assert hip.get(ROUTE, headers=bearer(token)).status_code == 401


@pytest.mark.parametrize("scope", [
    [],
    ["unknown_category"],
    ["allergies", "allergies"],
    "allergies",
])
def test_hip_rejects_invalid_scope(hip, emergency_case, scope):
    token = grant({**emergency_case, "categories": scope})
    assert hip.get(ROUTE, headers=bearer(token)).status_code == 401


@pytest.mark.parametrize(("mode", "scope"), [
    ("fallback", ["allergies", "active_medications"]),
    ("fallback", ["recent_findings"]),
    ("unrecognized", ["allergies"]),
])
def test_hip_enforces_fallback_policy_on_signed_grants(hip, emergency_case, mode, scope):
    token = grant({**emergency_case, "approval_mode": mode, "categories": scope})
    assert hip.get(ROUTE, headers=bearer(token)).status_code == 401


def test_hip_rejects_wrong_issuer_and_expired_grants(hip, emergency_case):
    token = grant(emergency_case, lifetime=10)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert 0 < claims["exp"] - claims["iat"] <= 10
    wrong_issuer = sign_token({**claims, "iss": "other"}, token_type=PROVIDER_TOKEN_TYPE)
    assert hip.get(ROUTE, headers=bearer(wrong_issuer)).status_code == 401
    expired = sign_token({
        **claims,
        "iat": claims["iat"] - 20,
        "nbf": claims["nbf"] - 20,
        "exp": claims["exp"] - 20,
    }, token_type=PROVIDER_TOKEN_TYPE)
    assert hip.get(ROUTE, headers=bearer(expired)).status_code == 401


def test_raw_hip_data_is_opt_in(hip, monkeypatch):
    for path in ("/patients", "/patients/P1", "/patients/P1/records", "/documents"):
        assert hip.get(path).status_code == 404
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")
    assert hip.get("/patients/P1/records").status_code == 200
