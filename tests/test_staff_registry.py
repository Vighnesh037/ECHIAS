"""Synthetic professional status is independent of credentials and case approval."""
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

import main
from emergency_store import transaction
from emergency_tokens import provision_key
from fallback_policy import record_outage
from providers.config import ROOT
from staff_registry import registry, set_status
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_emergency_fallback import OUTAGE_REASON, activate, pending_case
from tests.test_oidc_auth import oidc, signing_key


STAFF = "SYN-CLINICIAN-1"
FACILITY = "SYN-FACILITY-1"
REASON = "Synthetic registry verification drill"


def operator(*args):
    run = subprocess.run([sys.executable, "-B", "staff_registry.py", *args], cwd=ROOT,
                         capture_output=True, text=True, timeout=20, check=True)
    return json.loads(run.stdout)


def test_session_and_facility_privacy(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")
    monkeypatch.setenv("ECHIAS_PATIENT_999_TOKEN", "unlinked")
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/me", headers=auth("unlinked")).status_code == 403
    assert client.get("/v1/me", headers=auth("patient")).json() == {
        "role": "patient", "patient_key": "P5", "auth_mode": "demo", "mfa_verified": False,
    }
    for token, role, staff_id in [("requester", "clinician", STAFF), ("approver", "approver", "SYN-APPROVER-1"),
                                  ("reviewer", "reviewer", "SYN-REVIEWER-1")]:
        me = client.get("/v1/me", headers=auth(token))
        assert me.status_code == 200 and me.headers["cache-control"] == "no-store"
        assert me.json() == {"role": role, "staff_id": staff_id, "facility_id": FACILITY,
                             "auth_mode": "demo", "mfa_verified": False}
        facility = client.get("/v1/registry/facilities/" + FACILITY, headers=auth(token))
        assert facility.headers["cache-control"] == "no-store"
        assert set(facility.json()) == {"facility_id", "status", "verified_at"}
        assert facility.json()["status"] == "active" and facility.json()["facility_id"] == FACILITY
    path = "/registry/facilities/" + FACILITY
    assert client.get(path).status_code == 401
    assert client.get(path, headers=auth("patient")).status_code == 403
    assert client.get(path, headers=auth("outside")).status_code == 404
    assert client.get(path + "-unknown", headers=auth("outside")).status_code == 404


@pytest.mark.parametrize("status", ["suspended", "expired"])
def test_inactive_staff_denied(client, monkeypatch, status):
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    path = pending_case(client)
    record_outage(FACILITY, 5, OUTAGE_REASON)
    set_status("SYN-APPROVER-1", status, REASON)
    assert client.post(path + "/approval", headers=auth("approver"), json=DECISION).status_code == 403
    assert activate(client, path).status_code == 409
    set_status("SYN-REVIEWER-1", status, REASON)
    assert client.get("/review/notifications", headers=auth("reviewer")).status_code == 403
    set_status(STAFF, status, REASON)
    for method, target, payload in (("GET", path, None), ("GET", "/me", None),
                                    ("POST", "/identity/candidates", {"identifier": CASE["identifier"]}),
                                    ("POST", "/emergency-cases", CASE)):
        assert client.request(method, target, headers=auth("requester"), json=payload).status_code == 403
    assert client.get("/me", headers=auth("outside")).status_code == 200


@pytest.mark.parametrize("status", ["suspended", "expired"])
def test_inactive_facility_denied(client, monkeypatch, status):
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")
    assert client.get("/me", headers=auth("requester")).is_success
    set_status(FACILITY, status, REASON)
    for token in ("requester", "approver", "reviewer"):
        assert client.get("/me", headers=auth(token)).status_code == 403
    for token in ("patient", "outside"):
        assert client.get("/me", headers=auth(token)).is_success
    with pytest.raises(ValueError, match="active synthetic facility"):
        record_outage(FACILITY, 5, OUTAGE_REASON)


def test_oidc_session_rechecks_registry(client, oidc):
    headers = oidc[0](roles=["facility_admin"])
    me = client.get("/me", headers=headers)
    assert me.json() == {"auth_mode": "oidc", "mfa_verified": True, "role": "clinician",
                         "staff_id": STAFF, "facility_id": FACILITY}
    set_status(STAFF, "expired", REASON)
    assert client.get("/me", headers=headers).status_code == 403
    assert client.post("/emergency-cases", headers=headers, json=CASE).status_code == 403
    set_status(STAFF, "active", REASON)
    assert client.get("/me", headers=headers).is_success
    with transaction(write=True) as db:
        db.execute("UPDATE registry_assignments SET role='approver' WHERE id=?", (STAFF,))
    assert client.get("/me", headers=headers).status_code == 403


def test_registry_operator_only(client):
    for token in ("approver", "requester"):
        result = client.patch("/v1/registry/facilities/" + FACILITY, headers=auth(token),
                              json={"status": "suspended", "reason": REASON})
        assert result.status_code == 405
    snapshot = {item["id"]: item for item in operator("list")}
    assert snapshot[STAFF]["status"] == "active"
    assert snapshot["SYN-CLINICIAN-EXPIRED"]["status"] == "expired"
    assert snapshot["SYN-FACILITY-SUSPENDED"]["status"] == "suspended"
    changed = operator("set-status", STAFF, "suspended", "--reason", REASON)
    assert changed == set_status(STAFF, "suspended", REASON)
    assert client.get("/me", headers=auth("requester")).status_code == 403
    assert set_status(STAFF, "active", REASON)["audit_id"] > changed["audit_id"]
    assert client.get("/me", headers=auth("requester")).is_success
    history = operator("history", STAFF)
    assert [event["status"] for event in history] == ["active", "suspended", "active"]
    assert history[1]["actor"] == "registry_operator" and history[1]["reason"] == REASON
    assert history[1]["audit_id"] == changed["audit_id"]
    assert "requester" not in str(history) and "TOKEN" not in str(snapshot)
    for bad in [("unknown", "active", REASON), (STAFF, "admin", REASON), (STAFF, "active", "   ")]:
        with pytest.raises(ValueError):
            set_status(*bad)
    with registry(write=True) as db:
        for sql in ("UPDATE registry_changes SET status='active'", "DELETE FROM registry_changes",
                    "INSERT OR REPLACE INTO registry_changes SELECT * FROM registry_changes LIMIT 1"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)


@pytest.mark.parametrize("subject", [STAFF, FACILITY])
def test_registry_change_blocks_disclosure(client, monkeypatch, subject):
    provision_key()
    path = new_case(client)
    token = issue(client, path)
    set_status(subject, "suspended", REASON)
    assert critical(client, path, token).status_code == 403
    set_status(subject, "active", REASON)
    assert critical(client, path, token).status_code == 409

    async def suspend_during_fetch(*args):
        set_status(subject, "expired", REASON)
        return {"status": "complete", "sources": []}

    monkeypatch.setattr(main, "retrieve_emergency_evidence", suspend_during_fetch)
    blocked = critical(client, path, issue(client, path))
    assert blocked.status_code == 403 and "sources" not in blocked.json()
    set_status(subject, "active", REASON)
    history = client.get(path + "/audit-history", headers=auth("approver")).json()
    assert history["chain_valid"] and history["events"][-1]["event"] == "disclosure_blocked"


def test_concurrent_first_use_and_status_changes(client):
    with ThreadPoolExecutor(max_workers=4) as pool:
        changes = list(pool.map(lambda _: set_status(STAFF, "suspended", REASON), range(4)))
    assert len({change["audit_id"] for change in changes}) == 1
    assert client.get("/me", headers=auth("requester")).status_code == 403
    with transaction() as db:
        assert db.execute("SELECT count(*) FROM registry_changes WHERE subject_id=?", (STAFF,)).fetchone()[0] == 2
