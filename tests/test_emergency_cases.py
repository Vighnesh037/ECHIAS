import pytest
from fastapi.testclient import TestClient

from main import app

CASE = {
    "identifier": "00-0000-0000-0005",
    "birth_date": "1988-01-15",
    "reason": "Review allergies during emergency assessment",
    "categories": ["allergies"],
}
DECISION = {"decision": "approved", "reason": "Reviewed the stated emergency purpose"}


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", "requester")
    monkeypatch.setenv("ECHIAS_CLINICIAN_2_TOKEN", "outside")
    monkeypatch.setenv("ECHIAS_APPROVER_1_TOKEN", "approver")
    with TestClient(app) as test_client:
        yield test_client


def test_independent_approval_and_retry(client):
    response = client.post("/emergency-cases", json=CASE, headers=auth("requester"))
    assert response.status_code == 201
    case = response.json()
    assert (case["patient_key"], case["status"]) == ("P5", "pending_approval")
    path = f"/cases/{case['case_id']}"
    assert client.get(path, headers=auth("outside")).status_code == 404
    assert client.post(path + "/approval", json=DECISION, headers=auth("outside")).status_code == 404
    assert client.post(path + "/approval", json=DECISION, headers=auth("requester")).status_code == 403
    approval = client.post(path + "/approval", json=DECISION, headers=auth("approver"))
    assert approval.status_code == 200
    assert approval.json()["approval"]["actor_id"] == "SYN-APPROVER-1"
    assert client.get(path, headers=auth("requester")).json() == approval.json()
    assert client.post(path + "/approval", json=DECISION, headers=auth("approver")).json() == approval.json()
    assert client.post(path + "/approval", json={**DECISION, "decision": "denied"},
                       headers=auth("approver")).status_code == 409


def test_case_requires_corroborated_identity_and_allowed_categories(client):
    for payload in ({**CASE, "birth_date": None}, {**CASE, "birth_date": "1988-01-16"},
                    {**CASE, "categories": ["full_history"]}):
        assert client.post("/emergency-cases", json=payload, headers=auth("requester")).status_code == 422
    assert client.post("/emergency-cases", json=CASE, headers=auth("approver")).status_code == 403
