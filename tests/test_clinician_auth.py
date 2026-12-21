from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import clinician_auth
from main import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", "test-token")
    monkeypatch.setenv("ECHIAS_CLINICIAN_2_TOKEN", "other-token")
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("token", [None, "invalid"])
def test_lookup_requires_clinician_credentials(client, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = client.post("/identity/candidates", headers=headers, json={"identifier": "00-0000-0000-0005"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_clinician_context_is_bound_to_registry(client):
    response = client.get("/identity/clinician", headers={"Authorization": "Bearer other-token"})
    assert response.status_code == 200
    assert response.json() == {"clinician_id": "SYN-CLINICIAN-2", "facility_id": "SYN-FACILITY-2"}


@pytest.mark.parametrize("inactive", ["clinician", "facility"])
def test_inactive_registry_entry_blocks_lookup(client, monkeypatch, inactive):
    clinician = clinician_auth.CLINICIANS[0]
    if inactive == "clinician":
        monkeypatch.setattr(clinician_auth, "CLINICIANS", (replace(clinician, active=False),))
    else:
        monkeypatch.setitem(clinician_auth.FACILITY_ACTIVE, clinician.facility_id, False)
    response = client.post("/identity/candidates", headers={"Authorization": "Bearer test-token"},
                           json={"identifier": "00-0000-0000-0005"})
    assert response.status_code == 403
