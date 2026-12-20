from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

import emergency_cases
from tests.test_emergency_cases import CASE, DECISION, auth, client
from ui import emergency


def widget(widgets, label):
    return next(item for item in widgets if item.label == label)


@pytest.fixture
def dashboard(client, monkeypatch):
    def local_api(api, method, path, credential, *, payload=None):
        response = client.request(method, path, json=payload, headers=auth(credential))
        return response.is_success, response.json() if response.is_success else response.json()["detail"]

    monkeypatch.setattr(emergency, "call", local_api)
    return AppTest.from_string(
        "from ui.emergency import dashboard\ndashboard('http://testserver')", default_timeout=10
    ).run()


def test_decision_needs_explicit_choice_and_stays_with_selected_case(client, dashboard):
    first, second = [
        client.post("/emergency-cases", json=CASE, headers=auth("requester")).json()["case_id"]
        for _ in range(2)
    ]
    dashboard.text_input(key="emergency_approver").input("approver").run()
    dashboard.selectbox(key="pending_request").set_value(first).run()
    assert not dashboard.exception
    assert dashboard.text_input(key="emergency_approver_case_id").value == first
    assert widget(dashboard.selectbox, "Decision").value is None
    widget(dashboard.text_area, "Decision reason").input(DECISION["reason"])
    widget(dashboard.button, "Submit decision").click().run()
    assert any("Choose a decision" in error.value for error in dashboard.error)
    dashboard.selectbox(key="pending_request").set_value(second).run()
    assert dashboard.text_input(key="emergency_approver_case_id").value == second
    assert widget(dashboard.text_area, "Decision reason").value == ""
    widget(dashboard.selectbox, "Decision").set_value("denied")
    widget(dashboard.text_area, "Decision reason").input("Insufficient justification")
    widget(dashboard.button, "Submit decision").click().run()
    assert not dashboard.exception and not dashboard.error
    assert any("Insufficient justification" in item.value for item in dashboard.text)
    remaining = client.get("/pending-approvals", headers=auth("approver")).json()["requests"]
    assert [row["case_id"] for row in remaining] == [first]
    dashboard.button(key="sign_out_approver").click().run()
    assert not dashboard.exception and not dashboard.error
    assert dashboard.text_input(key="emergency_approver_case_id").value == ""
    assert dashboard.text_input(key="emergency_approver").value == ""
    assert not dashboard.text


def test_identifier_case_expires_and_credential_change_clears_drafts(client, dashboard, monkeypatch):
    dashboard.text_input(key="emergency_clinician").input("requester").run()
    widget(dashboard.text_input, "Synthetic patient identifier").input(CASE["identifier"])
    widget(dashboard.date_input, "Birth date").set_value(date.fromisoformat(CASE["birth_date"]))
    widget(dashboard.text_area, "Emergency reason").input(CASE["reason"])
    widget(dashboard.button, "Open case").click().run()
    assert not dashboard.exception and not dashboard.error
    path = "/cases/" + dashboard.text_input(key="emergency_requester_case_id").value
    approved = client.post(path + "/approval", json=DECISION, headers=auth("approver")).json()
    widget(dashboard.button, "Refresh case status").click().run()
    assert any("Approved until" in item.value for item in dashboard.caption)
    monkeypatch.setattr(emergency_cases, "time", lambda: approved["approved_until"])
    widget(dashboard.button, "Refresh case status").click().run()
    assert any("Approval expired" in item.value for item in dashboard.warning)
    assert not {"Retrieve approved evidence", "Request scope approval"} & {button.label for button in dashboard.button}
    dashboard.text_input(key="emergency_clinician").input("outside").run()
    assert not dashboard.exception and not dashboard.error
    assert widget(dashboard.text_input, "Synthetic patient identifier").value == ""
    assert widget(dashboard.date_input, "Birth date").value is None
    assert widget(dashboard.text_area, "Emergency reason").value == ""
    assert dashboard.text_input(key="emergency_requester_case_id").value == ""
