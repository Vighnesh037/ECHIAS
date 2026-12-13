"""Check identity handoff, approval boundaries, retries, and recovery using normal APIs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from emergency_store import transaction
from fingerprints import api as fingerprint
from tests.test_emergency_access import critical, issue
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_progressive_federation import federation
from ui import emergency


FP = "/identity/fingerprint"
CASES = "/emergency-cases/from-fingerprint"


@pytest.fixture(autouse=True)
def isolated_captures(monkeypatch):
    monkeypatch.setattr(fingerprint, "capture_store", fingerprint.CaptureStore())


def proof(client, *, dob="1988-01-15", purpose="emergency_care", scenario="enrolled"):
    request = {"scenario": scenario}
    if scenario == "enrolled":
        request["patient_key"] = "P5"
    capture = client.post(FP + "/captures", json=request, headers=auth("requester")).json()["capture_id"]
    verification = client.post(FP + "/verify", headers=auth("requester"), json={
        "capture_id": capture, "patient_key": "P5", "birth_date": dob, "purpose": purpose,
    })
    assert verification.is_success
    return capture, verification.json()


def open_case(client, handle, actor="requester", **changes):
    return client.post(CASES, headers=auth(actor), json={
        "case_handoff": handle, "reason": CASE["reason"], "categories": CASE["categories"], **changes,
    })


@pytest.mark.parametrize(("dob", "purpose", "scenario"), [
    (None, "emergency_care", "enrolled"), ("1988-01-16", "emergency_care", "enrolled"),
    ("1988-01-15", None, "enrolled"), ("1988-01-15", "emergency_care", "ambiguous"),
])
def test_only_explicitly_corroborated_emergency_verification_can_open_a_case(client, dob, purpose, scenario):
    handle, verification = proof(client, dob=dob, purpose=purpose, scenario=scenario)
    assert "case_handoff" not in verification
    assert open_case(client, handle).status_code == 404


def test_case_handoff_persists_across_workers_and_keeps_independent_approval(client, federation, monkeypatch):
    federation()
    _, verification = proof(client)
    handle = verification["case_handoff"]
    monkeypatch.setattr(fingerprint, "capture_store", fingerprint.CaptureStore())
    assert open_case(client, handle, "outside").status_code == 404
    assert open_case(client, handle, "approver").status_code == 403
    assert open_case(client, handle, patient_key="P1").status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: open_case(client, handle), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    case = responses[0].json()
    assert responses[1].json()["case_id"] == case["case_id"]
    assert (case["patient_key"], case["status"]) == ("P5", "pending_approval")
    assert open_case(client, handle, categories=["recent_findings"]).status_code == 409
    path = "/cases/" + case["case_id"]
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert client.post(path + "/approval", json=DECISION, headers=auth("approver")).is_success
    assert critical(client, path, issue(client, path)).is_success
    events = client.get(path + "/audit-history", headers=auth("requester")).json()["events"]
    assert events[0]["details"]["identity_method"] == "synthetic_fingerprint_and_birth_date"
    assert handle not in str(events) and "1988-01-15" not in str(events)
    with transaction() as db:
        row = db.execute("SELECT * FROM fingerprint_handoffs").fetchone()
        assert handle not in tuple(row) and "1988-01-15" not in tuple(row)


def test_stale_handoff_and_failed_case_write(client, monkeypatch):
    handle = proof(client)[1]["case_handoff"]
    with transaction(write=True) as db:
        db.execute("CREATE TRIGGER reject_creation BEFORE INSERT ON audit "
                   "BEGIN SELECT RAISE(ABORT,'audit write rejected'); END")
    assert open_case(client, handle).status_code == 503
    with transaction(write=True) as db:
        assert not db.execute("SELECT * FROM cases").fetchall()
        assert db.execute("SELECT case_id FROM fingerprint_handoffs").fetchone()[0] is None
        db.execute("DROP TRIGGER reject_creation")
    with monkeypatch.context() as changed:
        changed.setattr(fingerprint, "load_patients", lambda: {"5": {"birth_date": "1988-01-16"}})
        assert open_case(client, handle).status_code == 404
    with transaction(write=True) as db:
        db.execute("UPDATE fingerprint_handoffs SET expires_at=0")
    assert open_case(client, handle).status_code == 404


def test_dashboard_opens_pending_case_for_corroborated_candidate(client, monkeypatch):
    def local_api(api, method, path, credential, *, payload=None):
        response = client.request(method, path, json=payload, headers=auth(credential))
        return response.is_success, response.json() if response.is_success else response.json()["detail"]

    def labeled(widgets, label):
        return next(widget for widget in widgets if widget.label == label)

    monkeypatch.setattr(emergency, "call", local_api)
    screen = AppTest.from_string(
        "from ui.emergency import fingerprint_panel\nfingerprint_panel('http://testserver', 'requester')"
    ).run()
    labeled(screen.text_input, "Synthetic sample patient key").input("P5")
    labeled(screen.button, "Capture and search").click().run()
    labeled(screen.date_input, "Birth date for corroboration (optional)").set_value(date(1988, 1, 15))
    labeled(screen.button, "Verify candidate").click().run()
    labeled(screen.text_area, "Emergency reason for this candidate").input(CASE["reason"])
    labeled(screen.button, "Open case for verified candidate").click().run()
    assert not screen.error and not screen.exception
    case = client.get("/cases/" + screen.session_state["new_case_id"], headers=auth("requester")).json()
    assert (case["patient_key"], case["status"]) == ("P5", "pending_approval")
