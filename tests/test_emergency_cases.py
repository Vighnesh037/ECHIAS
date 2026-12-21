import pytest
from fastapi.testclient import TestClient

import emergency_cases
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


def test_pending_queue_is_private_ordered_and_tracks_decisions(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_APPROVER_2_TOKEN", "other-approver")
    first, second, remote = [
        client.post("/emergency-cases", json=CASE, headers=auth(token)).json()
        for token in ("requester", "requester", "outside")
    ]
    path = "/pending-approvals"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth("requester")).status_code == 403
    queue = client.get(path, headers=auth("approver"))
    assert queue.headers["cache-control"] == "no-store"
    assert queue.json()["requests"] == [
        {key: case[key] for key in ("case_id", "requester_id", "created_at")} for case in (first, second)
    ]
    other = client.get(path, headers=auth("other-approver")).json()["requests"]
    assert [item["case_id"] for item in other] == [remote["case_id"]]
    assert client.post(f"/cases/{first['case_id']}/approval", json=DECISION, headers=auth("approver")).is_success
    assert client.post(f"/cases/{second['case_id']}/revoke", json={"reason": "No longer needed"},
                       headers=auth("requester")).is_success
    assert client.get(path, headers=auth("approver")).json() == {"requests": []}


def test_revocation_retry_requires_same_actor_and_reason(client):
    case = client.post("/emergency-cases", headers=auth("requester"), json=CASE).json()
    path = f"/cases/{case['case_id']}/revoke"
    payload = {"reason": "Request withdrawn", "expected_version": case["case_version"]}
    revoked = client.post(path, headers=auth("requester"), json=payload)
    assert revoked.status_code == 200
    assert client.post(path, headers=auth("requester"), json=payload).json() == revoked.json()
    assert client.post(path, headers=auth("approver"), json=payload).status_code == 409
    assert client.post(path, headers=auth("requester"), json={"reason": "Other justification"}).status_code == 409


def test_recent_cases_show_current_access_status(client, monkeypatch):
    from tests.test_emergency_fallback import start_fallback

    requester = auth("requester")
    first = client.post("/emergency-cases", headers=requester, json=CASE).json()
    path = f"/cases/{first['case_id']}"
    approval = client.post(path + "/approval", headers=auth("approver"), json=DECISION).json()
    child = client.post(path + "/scope", headers=requester, json={
        "categories": ["recent_findings"], "reason": "Check recent observations",
    }).json()
    _, fallback = start_fallback(client)
    monkeypatch.setattr(emergency_cases, "time", lambda: approval["approved_until"])
    recent = client.get("/my-cases", headers=requester).json()["cases"]
    assert {row["case_id"]: row["status"] for row in recent} == {
        first["case_id"]: "approval_expired", child["case_id"]: "parent_inactive",
        fallback["case_id"]: "mandatory_review",
    }
