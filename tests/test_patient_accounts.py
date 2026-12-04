from dataclasses import replace

import clinician_auth
from tests.test_dataset_runtime import isolated_dataset
from tests.test_emergency_cases import auth, client
from tests.test_oidc_auth import oidc, signing_key


def test_credentials_have_one_role_and_one_patient(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    for path, token in (("/identity/clinician", "patient"), ("/review/notifications", "patient"),
                        ("/patient/access-history", "reviewer"), ("/review/notifications", "approver"),
                        ("/patient/access-history", "requester"), ("/identity/clinician", "reviewer")):
        assert client.get(path, headers=auth(token)).status_code == 403
    assert client.get("/patient/access-history").status_code == 401
    monkeypatch.setenv("ECHIAS_PATIENT_1_TOKEN", "patient")
    assert client.get("/patient/access-history", headers=auth("patient")).status_code == 401
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "requester")
    for path in ("/identity/clinician", "/review/notifications"):
        assert client.get(path, headers=auth("requester")).status_code == 401


def test_enrollment_and_active_facility_are_required(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_PATIENT_999_TOKEN", "absent")
    assert client.get("/patient/access-history", headers=auth("absent")).status_code == 403
    monkeypatch.setenv("ECHIAS_REVIEWER_2_TOKEN", "reviewer")
    assert client.get("/review/notifications", headers=auth("reviewer")).json() == {"notifications": []}
    reviewer = clinician_auth.REVIEWERS[1]
    monkeypatch.setattr(clinician_auth, "REVIEWERS", (replace(reviewer, active=False),))
    assert client.get("/review/notifications", headers=auth("reviewer")).status_code == 403
    monkeypatch.setattr(clinician_auth, "REVIEWERS", (reviewer,))
    monkeypatch.setitem(clinician_auth.FACILITY_ACTIVE, reviewer.facility_id, False)
    assert client.get("/review/notifications", headers=auth("reviewer")).status_code == 403


def test_patient_account_uses_selected_research_dataset(client, isolated_dataset, monkeypatch):
    monkeypatch.setenv("ECHIAS_PATIENT_101_TOKEN", "research-patient")
    monkeypatch.setenv("ECHIAS_PATIENT_1_TOKEN", "absent-from-this-dataset")
    history = "/patient/access-history"
    assert client.get(history, headers=auth("research-patient")).json() == {"accesses": []}
    assert client.get(history, headers=auth("absent-from-this-dataset")).status_code == 403


def test_oidc_subject_and_mfa_bind_patient_and_reviewer_roles(client, oidc, monkeypatch):
    headers, _ = oidc
    monkeypatch.setenv("ECHIAS_OIDC_PATIENT_5_SUB", "subject-patient")
    monkeypatch.setenv("ECHIAS_OIDC_REVIEWER_1_SUB", "subject-reviewer")
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "demo-only")
    history = "/patient/access-history"
    queue = "/review/notifications"
    assert client.get(history, headers=headers(sub="subject-patient")).status_code == 200
    assert client.get(queue, headers=headers(sub="subject-reviewer")).status_code == 200
    assert client.get(queue, headers=headers(sub="subject-patient", roles=["reviewer"])).status_code == 403
    assert client.get(history, headers=headers(sub="subject-reviewer", roles=["patient"])).status_code == 403
    assert client.get(history, headers=headers(sub="subject-patient", acr="password")).status_code == 401
    assert client.get(history, headers=auth("demo-only")).status_code == 401
    monkeypatch.setenv("ECHIAS_OIDC_PATIENT_1_SUB", "subject-reviewer")
    assert client.get(queue, headers=headers(sub="subject-reviewer")).status_code == 403
