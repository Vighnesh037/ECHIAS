from pathlib import Path
from threading import Event
from unittest.mock import Mock

import requests
from streamlit.testing.v1 import AppTest

from providers import config


DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard.py"


def test_dashboard_checks_services_concurrently_and_shows_actual_availability(monkeypatch):
    monkeypatch.setenv("ECHIAS_API_BASE_URL", "http://api")
    providers = {f"HIP-{number}": f"http://hip{number}" for number in range(1, 9)}
    monkeypatch.setattr(config, "HIP_SERVICES", providers)
    second_started = Event()
    healthy = {"status": "healthy"}
    responses = {
        "http://api/": (200, {"raw_demo_enabled": True, "simulation_auth_required": True}),
        "http://api/health": (200, healthy),
        "http://hip1/health": (200, {**healthy, "hip_id": "HIP-1"}),
        "http://hip2/health": (200, {**healthy, "hip_id": "HIP-2", "simulation": {"outage_enabled": True}}),
        "http://hip3/health": (200, {"status": "unhealthy", "hip_id": "HIP-3"}),
        "http://hip5/health": (200, {
            **healthy, "hip_id": "HIP-5", "loaded_patient_bundles": 2, "expected_patient_bundles": 3,
        }),
        "http://hip6/health": (200, {**healthy, "hip_id": "HIP-1"}),
        "http://hip7/health": (200, []),
        "http://hip8/health": (503, {**healthy, "hip_id": "HIP-8"}),
    }

    def get(url, timeout):
        if url == "http://hip1/health":
            assert second_started.wait(timeout=2)
        elif url == "http://hip2/health":
            second_started.set()
        elif url == "http://hip4/health":
            raise requests.Timeout()
        status, body = responses[url]
        return Mock(status_code=status, json=lambda: body)

    monkeypatch.setattr(requests, "get", get)
    screen = AppTest.from_file(str(DASHBOARD)).run(timeout=10)
    assert not screen.exception
    assert [tab.label for tab in screen.tabs] == ["Request and retrieve", "Review and approve"]
    assert not screen.sidebar.selectbox and not screen.sidebar.text_input and not screen.sidebar.button
    assert not screen.get("link_button") and not screen.get("json")
    assert not any(item.label == "Retrieve raw demo Bundles" for item in screen.button)
    assert [(metric.label, metric.value) for metric in screen.metric] == [
        ("ECHIAS API", "ONLINE"),
        ("HIP-1", "ONLINE"),
        ("HIP-2", "OUTAGE"),
        ("HIP-3", "UNHEALTHY"),
        ("HIP-4", "OFFLINE"),
        ("HIP-5", "DEGRADED"),
        ("HIP-6", "UNHEALTHY"),
        ("HIP-7", "UNHEALTHY"),
        ("HIP-8", "OFFLINE"),
    ]


def test_retired_views_clear_clinical_session_without_requesting_data(monkeypatch):
    get = Mock(side_effect=AssertionError("A retired view must not call the API"))
    monkeypatch.setattr(requests, "get", get)
    for view in ("patient", "reviewer"):
        screen = AppTest.from_file(str(DASHBOARD))
        screen.session_state["emergency_clinician"] = "old-session"
        screen.query_params["view"] = view
        screen.run(timeout=10)
        assert not screen.exception and not screen.text_input
        assert screen.error[0].value == "This dashboard view is unavailable."
        assert "emergency_clinician" not in screen.session_state
    get.assert_not_called()
