from pathlib import Path

import requests
from streamlit.testing.v1 import AppTest

from ui import accountability as dashboard_accountability
from tests.test_emergency_access import critical, issue
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_progressive_federation import federation


DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard.py"


def portal(view):
    screen = AppTest.from_file(str(DASHBOARD))
    screen.query_params["view"] = view
    return screen.run()


def widget(widgets, label):
    return next(item for item in widgets if item.label == label)


def test_reviewer_can_validate_and_overturn_a_risk_alert_in_dashboard(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    case = client.post("/emergency-cases", headers=auth("requester"), json=CASE).json()
    for _ in range(3):
        assert client.get(f"/cases/{case['case_id']}/critical", headers=auth("requester")).status_code == 401

    def reviewed_api(api, method, route, credential, *, payload=None):
        response = client.request(method, route, headers=auth(credential), json=payload)
        return response.is_success, response.json() if response.is_success else response.json()["detail"]

    monkeypatch.setattr(dashboard_accountability, "call", reviewed_api)
    screen = portal("reviewer")
    screen.text_input(key="portal_credential").input("reviewer").run()
    widget(screen.radio, "Review queue").set_value("Risk alerts").run()
    assert sum(" · Case " + case["case_id"] in item.value for item in screen.text) == 3
    for outcome, reason in (("validated", "The repeated denials require follow-up."),
                            ("overturned", "A documented training drill explains the denials.")):
        widget(screen.selectbox, "Risk review decision").set_value(outcome)
        widget(screen.text_area, "Reason for the risk decision").input(reason)
        widget(screen.button, "Record risk decision").click().run()
        assert not screen.error and not screen.exception
        assert any(item.value == reason for item in screen.text)
    assert any("Overturned" in item.value for item in screen.text)


def test_patient_and_reviewer_portals_use_separate_sessions_and_real_endpoints(client, federation, monkeypatch):
    monkeypatch.setenv("ECHIAS_AUTH_MODE", "demo")
    monkeypatch.setenv("ECHIAS_PATIENT_1_TOKEN", "test-patient")
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "test-reviewer")
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")
    federation()
    request = {**CASE, "identifier": "00-0000-0000-0001", "birth_date": "1974-03-15"}
    case = client.post("/emergency-cases", json=request, headers=auth("requester")).json()
    path = "/cases/" + case["case_id"]
    assert client.post(path + "/approval", json=DECISION, headers=auth("approver")).is_success
    assert critical(client, path, issue(client, path)).is_success

    def accounts_api(api, method, route, credential, *, payload=None):
        assert route.startswith(("/patient/", "/review/"))
        response = client.request(method, route, headers=auth(credential), json=payload)
        body = response.json()
        return (True, body) if response.is_success else (False, body["detail"])

    def unexpected_call(*args, **kwargs):
        raise AssertionError("An isolated portal contacted the clinical demo or a provider")

    monkeypatch.setattr(dashboard_accountability, "call", accounts_api)
    monkeypatch.setattr(requests, "get", unexpected_call)
    monkeypatch.setattr(requests, "post", unexpected_call)
    patient = portal("patient")
    reviewer = portal("reviewer")
    assert not patient.exception and not reviewer.exception
    assert not patient.sidebar.text_input and not reviewer.sidebar.selectbox
    patient.text_input(key="portal_credential").input("test-patient").run()
    assert any("no released access notices" in item.value for item in patient.info)
    reviewer.text_input(key="portal_credential").input("test-reviewer").run()
    assert any("Patient · P1" == item.value for item in reviewer.text)
    assert widget(reviewer.selectbox, "Notification decision").options == ["Defer notification"]
    widget(reviewer.selectbox, "Notification decision").set_value("defer")
    widget(reviewer.text_area, "Reason for the safety decision").input("Wait for safe contact with the patient.")
    widget(reviewer.button, "Record notification decision").click().run()
    assert any("Previously deferred" in item.value for item in reviewer.caption)
    assert any("Deferral reason · Wait for safe contact with the patient." == item.value for item in reviewer.text)
    assert client.post(path + "/revoke", headers=auth("approver"), json={"reason": "The emergency ended"}).is_success
    reviewer.run()
    widget(reviewer.selectbox, "Notification decision").set_value("release")
    widget(reviewer.text_area, "Reason for the safety decision").input("Confirmed it is safe to notify this patient.")
    widget(reviewer.button, "Record notification decision").click().run()
    assert not reviewer.exception and not reviewer.error
    assert any("Notice released" in item.value for item in reviewer.success)

    patient.run()
    assert any("Emergency care" in item.value for item in patient.text)
    assert all(CASE["reason"] not in item.value for item in patient.text)
    assert all("Wait for safe contact" not in item.value for item in patient.text)
    widget(patient.button, "Mark as read").click().run()
    assert any("Marked as read" in item.value for item in patient.caption)
    widget(patient.selectbox, "Type of concern").set_value("unrecognized_access")
    widget(patient.text_area, "What would you like reviewed?").input("I do not recognize this access.")
    widget(patient.button, "Send concern").click().run()
    assert any("awaiting independent review" in item.value for item in patient.info)

    widget(reviewer.radio, "Review queue").set_value("Patient concerns").run()
    assert any("I do not recognize this access." == item.value for item in reviewer.text)
    widget(reviewer.selectbox, "Review outcome").set_value("referred_for_investigation")
    widget(reviewer.text_area, "Internal review findings").input("Staff-only details for the institutional reviewer.")
    widget(reviewer.button, "Complete concern review").click().run()
    assert not reviewer.exception and not reviewer.error
    assert any("Concern review recorded" in item.value for item in reviewer.success)
    patient.run()
    assert any("Referred for investigation" in item.value for item in patient.text)
    assert all("Staff-only" not in item.value for item in patient.text)
    widget(patient.button, "Sign out").click().run()
    assert patient.text_input(key="portal_credential").value == ""
    assert not patient.text_area and not patient.text
    patient.text_input(key="portal_credential").input("test-reviewer").run()
    assert patient.error and not patient.text


def test_changing_portal_view_clears_credential_and_private_drafts(monkeypatch):
    calls = []

    def fake_api(api, method, route, credential, **kwargs):
        calls.append((route, credential))
        return True, {"accesses": []}

    monkeypatch.setattr(dashboard_accountability, "call", fake_api)
    screen = portal("patient")
    screen.text_input(key="portal_credential").input("previous-patient").run()
    assert calls == [("/patient/access-history", "previous-patient")]
    screen.session_state["portal_form_saved"] = "private draft"
    screen.query_params["view"] = "reviewer"
    screen.run()
    assert not screen.exception
    assert screen.text_input(key="portal_credential").value == ""
    assert "portal_form_saved" not in screen.session_state
    assert calls == [("/patient/access-history", "previous-patient")]
