import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from emergency_store import case_history, load_case, save_case, transaction
from fallback_policy import record_outage
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, auth, client
from tests.test_progressive_federation import federation

COMPLAINT = {"category": "unrecognized_access", "message": "Please investigate this unfamiliar access."}
REVIEW = {"outcome": "referred_for_investigation", "reason": "The staff reviewer requested more evidence."}


@pytest.fixture
def released(client, federation, monkeypatch):
    monkeypatch.setenv("ECHIAS_AUTH_MODE", "demo")
    for name, value in (("PATIENT_5", "patient"), ("PATIENT_1", "other-patient"),
                        ("REVIEWER_1", "reviewer"), ("REVIEWER_2", "other-reviewer")):
        monkeypatch.setenv(f"ECHIAS_{name}_TOKEN", value)
    federation()
    path = new_case(client)
    assert critical(client, path, issue(client, path)).is_success
    assert client.post(path + "/revoke", headers=auth("approver"), json={"reason": "Emergency care ended"}).is_success
    case_id = path.split("/")[-1]
    assert client.post(f"/review/notifications/{case_id}/release", headers=auth("reviewer"),
                       json={"reason": "Portal communication confirmed safe"}).is_success
    return case_id


def submit(client, case_id, token="patient"):
    return client.post("/patient/concerns", headers=auth(token), json={"case_id": case_id, **COMPLAINT})


def test_patient_concern_idempotence_isolation_and_review(client, released):
    assert submit(client, released, "other-patient").status_code == 404
    assert submit(client, released, "approver").status_code == 403
    assert submit(client, released, "reviewer").status_code == 403
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: submit(client, released), range(2)))
    assert sorted(item.status_code for item in responses) == [200, 201]
    ticket = responses[0].json()
    assert responses[1].json() == ticket
    assert ticket["status"] == "pending" and ticket["outcome"] is None
    queue = "/review/concerns"
    ticket_path = queue + "/" + ticket["concern_id"]
    assert client.get("/patient/concerns", headers=auth("other-patient")).json() == {"concerns": []}
    assert client.get(queue, headers=auth("other-reviewer")).json() == {"concerns": []}
    assert client.get(ticket_path, headers=auth("other-reviewer")).status_code == 404
    for token in ("patient", "requester", "approver"):
        assert client.post(ticket_path + "/review", headers=auth(token), json=REVIEW).status_code == 403
    assert client.post(ticket_path + "/review", headers=auth("other-reviewer"), json=REVIEW).status_code == 404
    entry = client.get(queue, headers=auth("reviewer")).json()["concerns"][0]
    assert entry["message"] == COMPLAINT["message"] and entry["access"]["categories"] == ["allergies"]
    assert entry["access"]["case_id"] == released and entry["requester_id"] == "SYN-CLINICIAN-1"
    case_path = "/cases/" + released
    original = client.get(case_path, headers=auth("requester")).json()

    def complete(_):
        return client.post(ticket_path + "/review", headers=auth("reviewer"), json=REVIEW)

    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(pool.map(complete, range(2)))
    assert all(item.is_success for item in decisions)
    assert decisions[0].json() == decisions[1].json() == client.get(ticket_path, headers=auth("reviewer")).json()
    assert client.get(queue, headers=auth("reviewer")).json() == {"concerns": []}
    assert client.post(ticket_path + "/review", headers=auth("reviewer"),
                       json={**REVIEW, "outcome": "explained"}).status_code == 409
    tickets = client.get("/patient/concerns", headers=auth("patient"))
    assert tickets.headers["Cache-Control"] == "no-store"
    assert tickets.json()["concerns"] == [submit(client, released).json()]
    assert tickets.json()["concerns"][0]["outcome"] == REVIEW["outcome"]
    for private_value in (REVIEW["reason"], "SYN-REVIEWER-1", COMPLAINT["message"]):
        assert private_value not in tickets.text
    assert client.get(case_path, headers=auth("requester")).json() == original
    visible = client.get(case_path + "/audit-history", headers=auth("requester")).json()
    assert all(not event["event"].startswith("patient_concern_") for event in visible["events"])
    with transaction() as db:
        audit = case_history(db, released)
    assert audit["chain_valid"]
    events = [row for row in audit["events"] if row["event"].startswith("patient_concern_")]
    assert [row["event"] for row in events] == ["patient_concern_submitted", "patient_concern_reviewed"]
    assert all(len(row["details"]["ticket_digest"]) == 64 for row in events)
    assert REVIEW["reason"] not in json.dumps(events) and COMPLAINT["message"] not in json.dumps(events)


def test_patient_can_only_report_released_access(client, released):
    unreviewed = new_case(client)
    assert critical(client, unreviewed, issue(client, unreviewed)).is_success
    assert submit(client, unreviewed.split("/")[-1]).status_code == 404
    assert client.get("/review/concerns", headers=auth("reviewer")).json() == {"concerns": []}


def test_reviewer_sees_audited_fallback_mode_after_case_body_changes(client, released):
    record_outage("SYN-FACILITY-1", 10, "Synthetic facility coverage interrupted")
    opened = client.post("/emergency-cases", headers=auth("requester"),
                         json={**CASE, "categories": ["allergies", "active_medications"]})
    case_id = opened.json()["case_id"]
    path = "/cases/" + case_id
    assert client.post(path + "/fallback", headers=auth("requester"),
                       json={"category": "allergies", "criterion": "immediate_threat_to_life",
                             "reason": "Synthetic illness requires urgent assessment"}).is_success
    assert critical(client, path, issue(client, path)).is_success
    assert client.post(path + "/revoke", headers=auth("requester"), json={"reason": "The emergency ended"}).is_success
    assert client.post(f"/review/notifications/{case_id}/release", headers=auth("reviewer"),
                       json={"reason": "Portal communication confirmed safe"}).is_success
    concern_id = submit(client, case_id).json()["concern_id"]
    with transaction(write=True) as db:
        case = load_case(db, case_id)
        case["approval_mode"] = "independent"
        save_case(db, case)
    response = client.get("/review/concerns/" + concern_id, headers=auth("reviewer"))
    assert response.is_success and response.json()["approval_mode"] == "fallback"


@pytest.mark.parametrize("damage", ["message", "remove_ticket", "fake_decision", "undo_decision", "remove_review_event"])
def test_concern_reads_and_retries_fail_closed_on_mismatched_records(client, released, damage):
    ticket = submit(client, released).json()
    path = "/review/concerns/" + ticket["concern_id"]
    if damage in ("undo_decision", "remove_review_event"):
        assert client.post(path + "/review", json=REVIEW, headers=auth("reviewer")).is_success
    with transaction(write=True) as db:
        if damage == "remove_review_event":
            # Simulate loss of the final receipt without any broken local links.
            db.execute("DROP TRIGGER audit_no_delete")
            db.execute("DELETE FROM audit WHERE id = (SELECT MAX(id) FROM audit)")
        elif damage == "remove_ticket":
            db.execute("DELETE FROM patient_concerns")
        elif damage == "fake_decision":
            db.execute("UPDATE patient_concerns SET reviewer_id = 'SYN-REVIEWER-1', outcome = 'explained', "
                       "review_reason = 'Changed outside review', reviewed_at = submitted_at")
        elif damage == "undo_decision":
            db.execute("UPDATE patient_concerns SET reviewer_id = NULL, outcome = NULL, review_reason = NULL, reviewed_at = NULL")
        else:
            db.execute("UPDATE patient_concerns SET message = 'Changed without a receipt'")
    assert client.get("/patient/concerns", headers=auth("patient")).status_code == 503
    assert client.get("/review/concerns", headers=auth("reviewer")).status_code == 503
    assert submit(client, released).status_code == 503
    if damage != "remove_ticket":
        assert client.post(path + "/review", json=REVIEW, headers=auth("reviewer")).status_code == 503
