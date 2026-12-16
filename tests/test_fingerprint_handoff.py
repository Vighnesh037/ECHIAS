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


def labeled(widgets, label):
    return next(widget for widget in widgets if widget.label == label)


@pytest.fixture
def verified_screen(client, monkeypatch):
    def local_api(api, method, path, credential, *, payload=None):
        response = client.request(method, path, json=payload, headers=auth(credential))
        return response.is_success, response.json() if response.is_success else response.json()["detail"]

    monkeypatch.setattr(emergency, "call", local_api)
    screen = AppTest.from_string(
        "from ui.emergency import dashboard\ndashboard('http://testserver')",
        default_timeout=10,
    ).run()
    screen.text_input(key="emergency_clinician").input("requester").run()
    labeled(screen.text_input, "Synthetic sample patient key").input("P5")
    labeled(screen.button, "Capture and search").click().run()
    labeled(screen.date_input, "Birth date for corroboration (optional)").set_value(date(1988, 1, 15))
    labeled(screen.button, "Verify candidate").click().run()
    assert not screen.exception and not screen.error
    assert any(item.value == "Verified patient: P5" for item in screen.markdown)
    return screen


@pytest.mark.parametrize("change", ["patient", "scenario"])
def test_changing_sample_discards_verified_case_action(verified_screen, change):
    screen = verified_screen
    if change == "patient":
        labeled(screen.text_input, "Synthetic sample patient key").input("P1").run()
    else:
        labeled(screen.selectbox, "Sample scenario").select("unknown").run()
    assert not screen.exception
    assert "fingerprint_search" not in screen.session_state
    assert not any(button.label in {"Verify candidate", "Open case for verified candidate"} for button in screen.button)


def test_changing_birth_date_requires_new_verification(verified_screen):
    screen = verified_screen
    labeled(screen.date_input, "Birth date for corroboration (optional)").set_value(date(1988, 1, 16)).run()
    assert not screen.exception
    assert "Verify candidate" in [button.label for button in screen.button]
    assert "Open case for verified candidate" not in [button.label for button in screen.button]


def test_dashboard_opens_pending_case_for_corroborated_candidate(client, verified_screen):
    screen = verified_screen
    labeled(screen.text_area, "Emergency reason for this candidate").input(CASE["reason"])
    labeled(screen.button, "Open case for verified candidate").click().run()
    assert not screen.error and not screen.exception
    assert "fingerprint_search" not in screen.session_state
    assert screen.session_state["emergency_requester_case_id"] == screen.session_state["new_case_id"]
    case = client.get("/cases/" + screen.session_state["new_case_id"], headers=auth("requester")).json()
    assert (case["patient_key"], case["status"]) == ("P5", "pending_approval")
    assert "Retrieve approved evidence" not in [button.label for button in screen.button]
    path = "/cases/" + case["case_id"] + "/approval"
    assert client.post(path, json=DECISION, headers=auth("approver")).is_success
    labeled(screen.button, "Refresh case status").click().run()
    assert "Retrieve approved evidence" in [button.label for button in screen.button]
    screen.text_input(key="emergency_clinician").input("outside").run()
    assert not screen.exception and not screen.error
    assert "new_case_id" not in screen.session_state
    assert screen.text_input(key="emergency_requester_case_id").value == ""
