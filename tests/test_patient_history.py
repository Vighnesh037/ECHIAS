import json
import sqlite3
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from patients import history as patient_history
from emergency_store import case_binding, case_history, load_case, record_event, save_case, transaction
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, auth, client
from tests.test_progressive_federation import federation


RELEASE = {"reason": "Safe to contact through the authenticated portal"}
DEFER = {"reason": "Additional safety assessment is required"}


@pytest.fixture(autouse=True)
def portal_accounts(monkeypatch):
    monkeypatch.setenv("ECHIAS_AUTH_MODE", "demo")
    monkeypatch.delenv("ECHIAS_DATASET_ROOT", raising=False)
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")
    monkeypatch.setenv("ECHIAS_PATIENT_1_TOKEN", "other-patient")
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    monkeypatch.setenv("ECHIAS_REVIEWER_2_TOKEN", "outside-reviewer")


def queue(client, reviewer="reviewer"):
    result = client.get("/review/notifications", headers=auth(reviewer))
    assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
    return result.json()["notifications"]


def history(client, patient="patient"):
    result = client.get("/patient/access-history", headers=auth(patient))
    assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
    return result.json()["accesses"]


def notice_step(client, case_id, action, body, reviewer="reviewer"):
    return client.post(f"/review/notifications/{case_id}/{action}", headers=auth(reviewer), json=body)


def partial_history(*, legacy=False):
    """An interrupted historical stream emitted one result before revocation."""
    case_id = str(uuid4())
    case = {"case_id": case_id, "requester_id": "SYN-CLINICIAN-1", "patient_key": "P5",
            "facility_id": "SYN-FACILITY-1", "purpose": "emergency_care", "status": "revoked",
            "categories": ["allergies", "active_medications"]}
    context = {} if legacy else {"case_binding": case_binding(case)}
    actor = case["requester_id"]
    with transaction(write=True) as db:
        save_case(db, case)
        record_event(db, case_id, actor, "case_created", categories=case["categories"], **context)
        record_event(db, case_id, actor, "retrieval_started", categories=["allergies"])
        record_event(db, case_id, actor, "retrieval_progress", sources=[{"hip_id": "HIP-1", "status": "success"}],
                     outcome="in_progress")
        record_event(db, case_id, "SYN-APPROVER-1", "case_revoked")
        record_event(db, case_id, actor, "disclosure_blocked", sources=[{"hip_id": "HIP-2", "status": "success"}],
                     outcome="complete")
    return case_id


def test_disclosure_safety_review_and_durable_patient_receipt(client, federation):
    async def one_hip_down(request, provider):
        if request.url.host == "progressive-hip3.test":
            return httpx.Response(503)
        return await provider.handle_async_request(request)

    federation(one_hip_down)
    path = new_case(client)
    case_id = path.split("/")[-1]
    read = f"/patient/notifications/{case_id}/read"
    token = issue(client, path)
    assert queue(client) == []
    assert notice_step(client, case_id, "release", RELEASE).status_code == 409
    assert critical(client, path, token).json()["status"] == "partial"
    entry, = queue(client)
    assert (entry["patient_key"], entry["release_ready"], entry["deferred_at"]) == ("P5", False, None)
    assert entry["categories"] == ["allergies"] and queue(client, "outside-reviewer") == []
    assert notice_step(client, case_id, "release", RELEASE).status_code == 409
    assert notice_step(client, case_id, "release", RELEASE, "outside-reviewer").status_code == 404
    deferred = notice_step(client, case_id, "defer", DEFER)
    assert deferred.status_code == 200 and deferred.json()["deferred_at"]
    assert notice_step(client, case_id, "defer", DEFER).json() == deferred.json()
    assert queue(client)[0]["defer_reason"] == DEFER["reason"]
    assert history(client) == [] and client.post(read, headers=auth("patient")).status_code == 404

    assert client.post(path + "/revoke", headers=auth("approver"), json={"reason": "Access ended for the case"}).is_success
    assert queue(client)[0]["release_ready"] is True
    released = notice_step(client, case_id, "release", RELEASE)
    assert released.status_code == 200 and released.json()["read_at"] is None
    assert notice_step(client, case_id, "release", RELEASE).json() == released.json()
    assert notice_step(client, case_id, "release", DEFER).status_code == 409
    assert notice_step(client, case_id, "defer", DEFER).status_code == 409
    assert queue(client) == []
    assert history(client, "other-patient") == []
    assert client.post(read, headers=auth("other-patient")).status_code == 404
    with TestClient(main.app) as restarted:
        entry, = history(restarted)
        assert set(entry) == {"case_id", "facility_id", "purpose", "first_access_at", "last_access_at",
                              "categories", "notification"}
        assert entry["case_id"] == case_id and entry["purpose"] == "emergency_care"
        assert entry["notification"] == released.json() and entry["first_access_at"] <= entry["last_access_at"]
        acknowledged = restarted.post(read, headers=auth("patient"))
        assert acknowledged.status_code == 200 and acknowledged.json()["read_at"]
        assert restarted.post(read, headers=auth("patient")).json() == acknowledged.json()
        assert history(restarted)[0]["notification"] == acknowledged.json()

    with transaction() as db:
        audited = case_history(db, case_id)
    decisions = [e for e in audited["events"] if e["event"].startswith("patient_notification_")]
    assert audited["chain_valid"] and [e["event"] for e in decisions] == [
        "patient_notification_deferred", "patient_notification_released", "patient_notification_read"]
    for sensitive in (DEFER["reason"], RELEASE["reason"], CASE["identifier"], token):
        assert sensitive not in json.dumps(decisions) and sensitive not in json.dumps(entry)
    clinical_timeline = client.get(path + "/audit-history", headers=auth("requester")).json()
    assert clinical_timeline["chain_valid"]
    assert all(not event["event"].startswith("patient_notification_") for event in clinical_timeline["events"])


def test_failed_retrieval_cannot_generate_a_contact(client, federation):
    async def outage(request, provider):
        return httpx.Response(503)

    federation(outage)
    path = new_case(client)
    case_id = path.split("/")[-1]
    assert critical(client, path, issue(client, path)).status_code == 503
    assert queue(client) == []
    assert notice_step(client, case_id, "defer", DEFER).status_code == 409
    assert notice_step(client, case_id, "release", RELEASE).status_code == 409
    assert history(client) == []


def test_legacy_stream_uses_scope_from_successful_disclosure(client):
    case_id = partial_history(legacy=True)
    entry, = queue(client)
    assert entry["categories"] == ["allergies"] and entry["first_access_at"] == entry["last_access_at"]
    assert notice_step(client, case_id, "release", RELEASE).is_success
    assert history(client)[0]["categories"] == ["allergies"]


@pytest.mark.parametrize("damage", ["recipient", "missing_requester", "reason", "missing_receipt",
                                    "missing_chain", "broken_chain"])
def test_unverifiable_receipt_is_withheld(client, damage):
    case_id = partial_history()
    assert notice_step(client, case_id, "release", RELEASE).is_success
    with transaction(write=True) as db:
        if damage in ("recipient", "missing_requester"):
            case = load_case(db, case_id)
            if damage == "recipient":
                case["patient_key"] = "P1"
            else:
                del case["requester_id"]
            save_case(db, case)
        elif damage == "reason":
            db.execute("UPDATE patient_notifications SET release_reason = 'changed' WHERE case_id = ?", (case_id,))
        elif damage == "missing_receipt":
            db.execute("DELETE FROM patient_notifications WHERE case_id = ?", (case_id,))
        elif damage == "missing_chain":
            db.execute("DROP TRIGGER audit_no_delete")
            db.execute("DELETE FROM audit WHERE case_id = ?", (case_id,))
        else:
            db.execute("DROP TRIGGER audit_no_update")
            db.execute("UPDATE audit SET digest = 'damaged' WHERE case_id = ?", (case_id,))
    account = "other-patient" if damage == "recipient" else "patient"
    response = client.get("/patient/access-history", headers=auth(account))
    assert response.status_code == 503 and "accesses" not in response.json()
    assert client.post(f"/patient/notifications/{case_id}/read", headers=auth(account)).status_code == 503


def test_audit_write_failure_rolls_back_notification_release(client, monkeypatch):
    case_id = partial_history()

    def offline(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic storage outage")

    monkeypatch.setattr(patient_history, "record_event", offline)
    assert notice_step(client, case_id, "release", RELEASE).status_code == 503
    assert history(client) == [] and queue(client)[0]["case_id"] == case_id
    with transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM patient_notifications").fetchone()[0] == 0
