"""Case creation, authorization revisions and routine end-of-care closure."""
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from clinician_auth import CLINICIANS
from emergency_cases import consume_eot, finish_retrieval
from emergency_store import load_case, save_case, transaction
from emergency_tokens import provision_key, sign_token, verify_provider_token, verify_token
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_emergency_fallback import REVIEW, queue as fallback_queue, review, start_fallback
from tests.test_patient_history import RELEASE, history, notice_step, portal_accounts, queue as notifications
from tests.test_progressive_federation import federation
from tests.test_scope_escalation import REQUEST, escalate

CLOSE = {"reason": "The synthetic emergency assessment is complete"}


def test_reason_is_required(client):
    for payload in ({k: v for k, v in CASE.items() if k != "reason"}, {**CASE, "reason": "        "}):
        response = client.post("/v1/emergency-cases", headers=auth("requester"), json=payload)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "reason"]
    with transaction() as db:
        assert db.execute("SELECT count(*) FROM cases").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM tokens").fetchone()[0] == 0


def test_patient_cannot_approve(client):
    path = new_case(client, decision=None)
    assert client.get("/v1/me", headers=auth("patient")).json()["patient_key"] == "P5"
    assert client.post("/v1" + path + "/approval", headers=auth("patient"), json=DECISION).status_code == 403
    assert client.get(path, headers=auth("requester")).json()["status"] == "pending_approval"
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409


def test_case_opening_retries_share_one_case(client):
    key = str(uuid4())
    headers = {**auth("requester"), "Idempotency-Key": key}
    payload = {**CASE, "categories": ["allergies", "active_medications"]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(client.post, prefix + "/emergency-cases", headers=headers, json=payload)
                 for prefix in ("/v1", "")]
        first, second = (call.result() for call in calls)
    assert sorted([first.status_code, second.status_code]) == [200, 201]
    assert first.json() == second.json()
    assert first.headers["cache-control"] == second.headers["cache-control"] == "no-store"
    case = first.json()
    path = "/cases/" + case["case_id"]
    approved = client.post(path + "/approval", headers=auth("approver"), json=DECISION).json()
    replay = client.post("/v1/emergency-cases", headers=headers,
                         json={**payload, "categories": list(reversed(payload["categories"]))})
    assert replay.status_code == 200 and replay.json() == approved
    for changes in ({"reason": "A separate emergency request"}, {"categories": ["allergies"]},
                    {"identifier": "00-0000-0000-0004", "birth_date": "1997-05-09"}):
        assert client.post("/emergency-cases", headers=headers, json={**payload, **changes}).status_code == 409
    other = client.post("/emergency-cases", headers={**headers, **auth("outside")}, json=payload)
    assert other.status_code == 201 and other.json()["case_id"] != case["case_id"]
    audit = client.get(path + "/audit-history", headers=auth("requester"))
    assert [e["event"] for e in audit.json()["events"]] == ["case_created", "case_approved"]
    with transaction() as db:
        openings = [dict(row) for row in db.execute("SELECT * FROM case_openings")]
    assert len(openings) == 2
    for value in (key, CASE["identifier"], CASE["birth_date"], CASE["reason"]):
        assert value not in str(openings) and value not in audit.text


def test_recent_cases_are_private_and_minimal(client):
    assert client.get("/v1/my-cases").status_code == 401
    assert client.get("/my-cases", headers=auth("approver")).status_code == 403
    cases = [client.post("/emergency-cases", headers=auth("requester"), json=CASE).json() for _ in range(2)]
    assert client.get("/my-cases", headers=auth("outside")).json() == {"cases": []}
    recent = client.get("/v1/my-cases", headers=auth("requester"))
    assert recent.headers["cache-control"] == "no-store"
    assert recent.json()["cases"] == [
        {key: case[key] for key in ("case_id", "created_at", "status")} for case in reversed(cases)
    ]


def test_version_and_grant_binding(client, federation):
    delegated = []

    async def inspect_grant(request, provider):
        hip = {"progressive-hip1.test": "HIP-1", "progressive-hip3.test": "HIP-3"}[request.url.host]
        delegated.append(verify_provider_token(request.headers["Authorization"].split()[1], hip))
        return await provider.handle_async_request(request)

    calls = federation(inspect_grant)
    path = "/v1" + new_case(client, decision=None)
    assert client.get(path, headers=auth("requester")).json()["case_version"] == 1
    stale = {**DECISION, "expected_version": 0}
    assert client.post(path + "/approval", headers=auth("approver"), json=stale).status_code == 409
    decision = {**DECISION, "expected_version": 1}
    approved = client.post(path + "/approval", headers=auth("approver"), json=decision).json()
    assert approved["case_version"] == 2
    assert client.post(path + "/approval", headers=auth("approver"), json=decision).json() == approved
    for action, payload in (("scope", REQUEST), ("revoke", CLOSE), ("close", CLOSE)):
        stale = {**payload, "expected_version": 1}
        assert client.post(path + "/" + action, headers=auth("requester"), json=stale).status_code == 409
    token = issue(client, path)
    claims = verify_token(token)
    binding = {key: approved[key] for key in ("grant_id", "case_version", "policy_version")}
    assert binding.items() <= claims.items()
    for key, value in (("case_version", 1), ("policy_version", "another-policy"), ("grant_id", str(uuid4()))):
        assert critical(client, path, sign_token({**claims, key: value})).status_code == 403
    assert critical(client, path, sign_token({k: v for k, v in claims.items() if k != "grant_id"})).status_code == 401
    assert critical(client, path, sign_token({k: v for k, v in claims.items() if k not in binding})).status_code == 403
    assert not calls
    assert critical(client, path, token).json()["status"] == "complete"
    assert len(delegated) == 2 and all(binding.items() <= grant.items() for grant in delegated)


@pytest.mark.parametrize("missing", ["grant_id", "case_version", "policy_version"])
def test_damaged_grant_cannot_lose_its_binding(client, missing):
    provision_key()
    path = new_case(client)
    token = issue(client, path)
    with transaction(write=True) as db:
        case = load_case(db, path.split("/")[-1])
        del case[missing]
        save_case(db, case)
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 503
    assert critical(client, path, token).status_code == 503


def test_legacy_approval_keeps_original_deadline_until_closure(client, federation):
    federation()
    path = new_case(client)
    with transaction(write=True) as db:
        original = load_case(db, path.split("/")[-1])
        for field in ("grant_id", "case_version", "policy_version"):
            del original[field]
        save_case(db, original)
    token = issue(client, path)
    claims = verify_token(token)
    assert not {"grant_id", "case_version", "policy_version"}.intersection(claims)
    assert claims["exp"] <= original["approved_until"]
    assert critical(client, path, token).json()["status"] == "complete"
    outstanding = issue(client, path)
    closed = client.post(path + "/close", headers=auth("requester"), json={**CLOSE, "expected_version": 0}).json()
    assert closed["status"] == "closed" and closed["case_version"] == 1
    assert critical(client, path, outstanding).status_code == 403


def test_close_ends_access_and_preserves_review(client, federation):
    federation()
    path = new_case(client)
    case_id = path.split("/")[-1]
    assert critical(client, path, issue(client, path)).json()["status"] == "complete"
    outstanding = issue(client, path)
    assert notifications(client)[0]["release_ready"] is False
    assert notice_step(client, case_id, "release", RELEASE).status_code == 409
    payload = {**CLOSE, "expected_version": 2}
    for actor, status in (("approver", 403), ("outside", 404), ("patient", 403)):
        assert client.post(path + "/close", json=payload, headers=auth(actor)).status_code == status
    response = client.post("/v1" + path + "/close", json=payload, headers=auth("requester"))
    closed = response.json()
    assert response.status_code == 200 and closed["status"] == "closed" and closed["case_version"] == 3
    assert closed["closure"]["actor_id"] == closed["requester_id"]
    assert closed["closure"]["reason"] == CLOSE["reason"]
    assert client.post(path + "/close", json=payload, headers=auth("requester")).json() == closed
    changed = client.post(path + "/close", json={"reason": "Changed findings"}, headers=auth("requester"))
    assert changed.status_code == 409
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert critical(client, path, outstanding).status_code == 403
    audit = client.get(path + "/audit-history", headers=auth("requester")).json()
    closures = [e for e in audit["events"] if e["event"] == "case_closed"]
    assert audit["chain_valid"] and len(closures) == 1 and closures[0]["details"]["case_version"] == 3
    pending, = notifications(client)
    assert pending["release_ready"] is True and history(client) == []
    released = notice_step(client, case_id, "release", RELEASE)
    assert released.status_code == 200 and notice_step(client, case_id, "release", RELEASE).json() == released.json()
    assert [entry["case_id"] for entry in history(client)] == [case_id] and notifications(client) == []


def test_closing_before_approval_withdraws_request_without_a_patient_notice(client):
    path = new_case(client, decision=None)
    assert client.post(path + "/close", headers=auth("requester"), json=CLOSE).status_code == 200
    assert client.get("/pending-approvals", headers=auth("approver")).json()["requests"] == []
    assert client.post(path + "/approval", headers=auth("approver"), json=DECISION).status_code == 409
    assert notifications(client) == []


def test_closing_fallback_keeps_mandatory_review(client):
    provision_key()
    path, case = start_fallback(client)
    token = issue(client, path)
    assert verify_token(token)["grant_id"] == case["grant_id"]
    closed = client.post(path + "/close", headers=auth("requester"), json=CLOSE).json()
    assert closed["status"] == "closed" and critical(client, path, token).status_code == 403
    assert [item["case_id"] for item in fallback_queue(client)] == [case["case_id"]]
    assert review(client, path, request={**REVIEW, "expected_version": case["case_version"]}).status_code == 409
    reviewed = review(client, path, request={**REVIEW, "expected_version": closed["case_version"]}).json()
    assert reviewed["status"] == "closed" and reviewed["fallback"]["review_status"] == "completed"
    assert fallback_queue(client) == []


def test_close_blocks_in_flight_and_descendant_access(client):
    provision_key()
    parent = new_case(client)
    child = escalate(client, parent).json()
    path = "/cases/" + child["case_id"]
    assert client.post(path + "/approval", headers=auth("approver"), json=DECISION).status_code == 200
    pending = escalate(client, parent, {**REQUEST, "categories": ["active_medications"]}).json()
    case, jti, _ = consume_eot(UUID(child["case_id"]), issue(client, path), CLINICIANS[0])
    assert client.post(parent + "/close", headers=auth("requester"), json=CLOSE).status_code == 200
    with pytest.raises(HTTPException) as blocked:
        finish_retrieval(case, CLINICIANS[0], jti, [{"hip_id": "HIP-1", "status": "success"}], "complete")
    assert blocked.value.status_code == 403
    assert client.get(path, headers=auth("requester")).json()["access_inactive_reason"] == "parent_inactive"
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    approval = client.post(f"/cases/{pending['case_id']}/approval", headers=auth("approver"), json=DECISION)
    assert approval.status_code == 409
    audit = client.get(path + "/audit-history", headers=auth("requester")).json()
    assert audit["events"][-1]["event"] == "disclosure_blocked" and notifications(client) == []
