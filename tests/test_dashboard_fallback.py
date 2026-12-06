from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from ui import emergency as dashboard_emergency
from fallback_policy import record_outage
from main import app


def widget(widgets, label):
    return next(item for item in widgets if item.label == label)


def test_requester_and_independent_reviewer_use_fallback_dashboard(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("ECHIAS_DATASET_ROOT", raising=False)
    monkeypatch.setenv("ECHIAS_AUTH_MODE", "demo")
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", "dashboard-requester")
    monkeypatch.setenv("ECHIAS_APPROVER_1_TOKEN", "dashboard-approver")
    with TestClient(app) as client:
        def local_api(api, method, path, credential, *, payload=None):
            response = client.request(method, path, headers={"Authorization": f"Bearer {credential}"}, json=payload)
            body = response.json()
            return (True, body) if response.is_success else (False, body["detail"])

        monkeypatch.setattr(dashboard_emergency, "call", local_api)
        ok, case = local_api("", "POST", "/emergency-cases", "dashboard-requester", payload={
            "identifier": "00-0000-0000-0005", "birth_date": "1988-01-15",
            "reason": "Emergency assessment in the synthetic scenario",
            "categories": ["active_medications", "critical_conditions"],
        })
        assert ok
        script = "from ui.emergency import dashboard\ndashboard('http://testserver')"
        requester = AppTest.from_string(script).run()
        requester.text_input(key="emergency_clinician").input("dashboard-requester")
        requester.text_input(key="emergency_requester_case_id").input(case["case_id"]).run()
        allowed_categories = widget(requester.selectbox, "Fallback category")
        assert allowed_categories.options == ["Active medications"]
        allowed_categories.set_value("active_medications")
        widget(requester.selectbox, "Time-critical criterion").set_value("immediate_threat_to_life")
        widget(requester.text_area, "Why would waiting for approval cause harm?").input(
            "Synthetic case meets the immediate threat criterion."
        )
        widget(requester.button, "Activate emergency fallback").click().run()
        assert requester.error and not requester.exception
        record_outage("SYN-FACILITY-1", 10, "Synthetic overnight coverage unavailable")
        widget(requester.button, "Activate emergency fallback").click().run()
        assert not requester.exception
        assert "Retrieve fallback evidence" in [item.label for item in requester.button]
        assert "Request scope approval" not in [item.label for item in requester.button]
        assert any("Emergency fallback scope · Active medications" in item.value for item in requester.caption)

        reviewer = AppTest.from_string(script).run()
        reviewer.text_input(key="emergency_approver").input("dashboard-approver").run()
        assert widget(reviewer.selectbox, "Pending fallback case").value == case["case_id"]
        widget(reviewer.button, "Open for review").click().run()
        assert reviewer.text_input(key="emergency_approver_case_id").value == case["case_id"]
        assert "Retrieve fallback evidence" not in [item.label for item in reviewer.button]
        widget(reviewer.selectbox, "Fallback review outcome").set_value("needs_follow_up")
        widget(reviewer.text_area, "Review findings").input("Confirm the sequence with the synthetic facility.")
        widget(reviewer.button, "Complete independent review").click().run()
        assert not reviewer.exception
        assert any("No fallback reviews are pending" in item.value for item in reviewer.caption)
        assert any("Reviewed by SYN-APPROVER-1 · Needs follow-up" in item.value for item in reviewer.markdown)
        requester.run()
        assert "Retrieve fallback evidence" not in [item.label for item in requester.button]
