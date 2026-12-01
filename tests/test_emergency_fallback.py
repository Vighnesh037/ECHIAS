from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import time

import pytest
from fastapi.testclient import TestClient

import clinician_auth
import emergency_cases
import fallback_policy
import main
from emergency_tokens import TOKEN_SECONDS, provision_key, sign_token, verify_provider_token, verify_token
from fallback_policy import record_outage, restore_coverage
from tests.test_emergency_access import critical, issue
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_progressive_federation import events_from, federation, stream_headers


FACILITY = "SYN-FACILITY-1"
OUTAGE_REASON = "On-call approver is unavailable during the synthetic drill"
REQUEST = {
    "criterion": "immediate_threat_to_life",
    "category": "allergies",
    "reason": "The synthetic emergency requires an immediate allergy check",
}
REVIEW = {"decision": "justified", "reason": "The case and coverage record support this exception"}


def pending_case(client, categories=("allergies", "active_medications"), token="requester"):
    response = client.post("/emergency-cases", headers=auth(token),
                           json={**CASE, "categories": list(categories)})
    assert response.status_code == 201
    return f"/cases/{response.json()['case_id']}"


def activate(client, path, *, token="requester", request=REQUEST):
    return client.post(path + "/fallback", headers=auth(token), json=request)


def review(client, path, *, token="approver", request=REVIEW):
    return client.post(path + "/fallback-review", headers=auth(token), json=request)


def queue(client, token="approver"):
    response = client.get("/fallback-reviews", headers=auth(token))
    assert response.status_code == 200
    return response.json()["reviews"]


def start_fallback(client):
    record_outage(FACILITY, 5, OUTAGE_REASON)
    path = pending_case(client)
    response = activate(client, path)
    assert response.status_code == 200
    return path, response.json()


def test_eligibility_requires_documented_current_facility_outage(client, monkeypatch):
    path = pending_case(client)
    assert client.post(path + "/fallback", json=REQUEST).status_code == 401
    assert activate(client, path, token="outside").status_code == 404
    assert activate(client, path, token="approver").status_code == 403
    assert activate(client, path).status_code == 409
    assert activate(client, path, request={**REQUEST, "approver_unavailable": True}).status_code == 422

    record_outage("SYN-FACILITY-2", 5, OUTAGE_REASON)
    assert activate(client, path).status_code == 409
    record_outage(FACILITY, 1, OUTAGE_REASON)
    monkeypatch.setattr(emergency_cases, "time", lambda: time() + 61)
    assert activate(client, path).status_code == 409
    assert client.get(path, headers=auth("requester")).json()["status"] == "pending_approval"
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert queue(client) == []


@pytest.mark.parametrize(("categories", "changes"), [
    (("allergies", "active_medications"), {"criterion": "routine_assessment"}),
    (("allergies", "active_medications"), {"reason": " "}),
    (("allergies", "recent_findings"), {"category": "recent_findings"}),
    (("allergies", "recent_findings"), {"category": "active_medications"}),
    (("allergies",), {}),
])
def test_requires_time_critical_reason_and_strictly_smaller_permitted_scope(client, categories, changes):
    record_outage(FACILITY, 5, OUTAGE_REASON)
    path = pending_case(client, categories)
    assert activate(client, path, request={**REQUEST, **changes}).status_code == 422
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert queue(client) == []


def test_cannot_bypass_prior_decision_revocation_or_scope_review(client):
    record_outage(FACILITY, 5, OUTAGE_REASON)
    parent = pending_case(client)
    assert client.post(parent + "/approval", headers=auth("approver"), json=DECISION).status_code == 200
    assert activate(client, parent).status_code == 409
    extension = client.post(parent + "/scope", headers=auth("requester"), json={
        "categories": ["recent_findings"], "reason": "Additional evidence required for the synthetic case",
    })
    assert extension.status_code == 201
    assert activate(client, f"/cases/{extension.json()['case_id']}").status_code == 409

    denied = pending_case(client)
    assert client.post(denied + "/approval", headers=auth("approver"),
                       json={**DECISION, "decision": "denied"}).status_code == 200
    assert activate(client, denied).status_code == 409
    revoked = pending_case(client)
    assert client.post(revoked + "/revoke", headers=auth("requester"),
                       json={"reason": "Emergency case closed"}).status_code == 200
    assert activate(client, revoked).status_code == 409
    assert queue(client) == []


def test_category_choice_and_concurrent_retries_cannot_extend_outage_deadline(client, monkeypatch):
    provision_key()
    monkeypatch.setattr(fallback_policy, "time", lambda: time() - 35)
    outage = record_outage(FACILITY, 1, OUTAGE_REASON)
    path = pending_case(client)
    request = {**REQUEST, "criterion": "imminent_serious_harm", "category": "active_medications"}
    with ThreadPoolExecutor(max_workers=2) as threads:
        results = [threads.submit(activate, client, path, request=request) for _ in range(2)]
        first, duplicate = [result.result() for result in results]
    assert first.status_code == duplicate.status_code == 200 and first.json() == duplicate.json()
    case = first.json()
    assert case["fallback"]["expires_at"] == outage["unavailable_until"]
    assert case["categories"] == ["active_medications"]
    assert verify_token(issue(client, path))["exp"] == outage["unavailable_until"]
    assert activate(client, path).status_code == 409
    assert [row["case_id"] for row in queue(client)] == [case["case_id"]]


def test_fallback_token_scope_and_lifetime_reach_every_provider_and_stream_frame(client, federation):
    path, case = start_fallback(client)
    assert case["approval_mode"] == "fallback" and case["status"] == "fallback_active"
    assert case["categories"] == ["allergies"]
    assert set(case["requested_categories"]) == {"allergies", "active_medications"}
    extension = {"categories": ["recent_findings"], "reason": "A wider category would require a new approval"}
    assert client.post(path + "/scope", headers=auth("requester"), json=extension).status_code == 409
    assert client.post(path + "/approval", headers=auth("approver"), json=DECISION).status_code == 409
    token = issue(client, path)
    claims = verify_token(token)
    assert claims["approval_mode"] == "fallback"
    assert claims["scope"] == case["categories"]
    assert 0 < claims["exp"] - claims["iat"] <= 60 < TOKEN_SECONDS
    assert claims["exp"] <= case["fallback"]["expires_at"]

    grants = []

    async def inspect_grant(request, provider):
        hip_number = request.url.host.removeprefix("progressive-hip").removesuffix(".test")
        delegated = request.headers["Authorization"].removeprefix("Bearer ")
        grants.append(verify_provider_token(delegated, f"HIP-{hip_number}"))
        return await provider.handle_async_request(request)

    calls = federation(inspect_grant)
    for key, value in {
        "approval_mode": "independent", "scope": case["requested_categories"], "purpose": "research",
        "facility_id": "SYN-FACILITY-2", "patient_key": "P1", "sub": "SYN-CLINICIAN-2",
    }.items():
        altered = sign_token({**claims, key: value})
        assert critical(client, path, altered).status_code in (401, 403)
    assert not calls

    events = events_from(client.get(path + "/critical/stream", headers=stream_headers(token)))
    assert events[-1]["event"] == "complete" and events[-1]["data"]["status"] == "complete"
    for event in events:
        assert event["data"]["categories"] == ["allergies"]
        for source in event["data"]["sources"]:
            assert set(source["evidence"]) == {"allergies"}
    assert len(grants) == 2
    for delegated in grants:
        assert delegated["approval_mode"] == "fallback"
        assert all(delegated[field] == claims[field] for field in
                   ("scope", "sub", "case_id", "facility_id", "purpose", "patient_key"))
        assert delegated["exp"] <= claims["exp"]
    assert critical(client, path, token).status_code == 409
    assert len(calls) == 2
    history = client.get(path + "/audit-history", headers=auth("approver")).json()
    assert history["chain_valid"]
    assert history["events"][-1]["event"] == "token_use_denied"
    assert history["events"][-1]["details"] == {"reason": "replay", "priority": "high"}


def test_review_queue_is_durable_facility_scoped_and_review_ends_authority(client, monkeypatch):
    provision_key()
    path, case = start_fallback(client)
    token = issue(client, path)
    monkeypatch.setenv("ECHIAS_APPROVER_2_TOKEN", "outside-reviewer")
    with TestClient(main.app) as reopened:
        assert reopened.get("/fallback-reviews").status_code == 401
        assert reopened.get("/fallback-reviews", headers=auth("requester")).status_code == 403
        assert queue(reopened, "outside-reviewer") == []
        summaries = queue(reopened)
        assert len(summaries) == 1
        summary = summaries[0]
        assert summary["case_id"] == case["case_id"] and summary["priority"] == "high"
        assert summary["status"] == "pending" and summary["unavailability_reason"] == OUTAGE_REASON
        assert summary["criterion"] == REQUEST["criterion"] and summary["reason"] == REQUEST["reason"]
        assert summary["requester_id"] == case["requester_id"] and summary["activated_at"]
        assert "patient_key" not in summary and "birth_date" not in summary
        assert review(reopened, path, token="requester").status_code == 403
        assert review(reopened, path, token="outside-reviewer").status_code == 404
        reviewed = review(reopened, path)
        assert reviewed.status_code == 200
        final = reviewed.json()
        assert final["status"] == "fallback_reviewed"
        assert final["fallback"]["review_status"] == "completed"
        decision = final["fallback"]["review"]
        assert decision["actor_id"] == "SYN-APPROVER-1" and decision["reviewed_at"]
        assert decision["decision"] == REVIEW["decision"] and decision["reason"] == REVIEW["reason"]
        assert review(reopened, path).json() == final
        assert review(reopened, path, request={**REVIEW, "decision": "needs_follow_up"}).status_code == 409
        assert queue(reopened) == []
    assert critical(client, path, token).status_code == 403
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert activate(client, path).status_code == 409
    history = client.get(path + "/audit-history", headers=auth("approver")).json()
    assert history["chain_valid"]
    activations = [event for event in history["events"] if event["event"] == "fallback_activated"]
    decisions = [event for event in history["events"] if event["event"] == "fallback_reviewed"]
    assert len(activations) == len(decisions) == 1
    assert activations[0]["details"]["unavailability_reason"] == OUTAGE_REASON
    assert decisions[0]["actor_id"] == decision["actor_id"] and decisions[0]["details"]["reason"] == REVIEW["reason"]


def test_second_facility_can_complete_its_own_independent_review(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_APPROVER_2_TOKEN", "outside-reviewer")
    record_outage("SYN-FACILITY-2", 5, OUTAGE_REASON)
    path = pending_case(client, token="outside")
    response = activate(client, path, token="outside")
    assert response.status_code == 200
    assert queue(client) == []
    assert [row["case_id"] for row in queue(client, "outside-reviewer")] == [response.json()["case_id"]]
    assert review(client, path).status_code == 404
    reviewed = review(client, path, token="outside-reviewer")
    assert reviewed.status_code == 200
    assert reviewed.json()["fallback"]["review"]["actor_id"] == "SYN-APPROVER-2"
    assert queue(client, "outside-reviewer") == []


def test_facility_without_registered_active_reviewer_cannot_open_unreviewable_exception(client, monkeypatch):
    clinicians = tuple(replace(person, active=False) if person.facility_id == "SYN-FACILITY-2" and person.can_approve
                       else person for person in clinician_auth.CLINICIANS)
    monkeypatch.setattr(clinician_auth, "CLINICIANS", clinicians)
    record_outage("SYN-FACILITY-2", 5, OUTAGE_REASON)
    path = pending_case(client, token="outside")
    assert activate(client, path, token="outside").status_code == 409
    assert client.post(path + "/eot", headers=auth("outside")).status_code == 409
    history = client.get(path + "/audit-history", headers=auth("outside")).json()
    assert history["chain_valid"]
    denial = next(event for event in history["events"] if event["event"] == "fallback_denied")
    assert denial["details"]["reason"] == "no_registered_reviewer"


def test_repeated_activations_remain_reviewable_and_retries_do_not_raise_the_count(client):
    first, case = start_fallback(client)
    assert case["fallback"]["requester_fallbacks_24h"] == 1
    assert review(client, first, request={**REVIEW, "decision": "needs_follow_up"}).status_code == 200
    second = pending_case(client)
    assert activate(client, second).status_code == 200
    assert activate(client, second).status_code == 200
    alerts = queue(client)
    assert len(alerts) == 1
    assert alerts[0]["requester_fallbacks_24h"] == 2
    assert alerts[0]["status"] == "pending"


@pytest.mark.parametrize("end", ["expired", "revoked", "coverage_restored"])
def test_ended_fallback_preserves_review_obligation(client, monkeypatch, end):
    provision_key()
    path, case = start_fallback(client)
    token = issue(client, path)
    expected_status = "mandatory_review"
    if end == "expired":
        monkeypatch.setattr(emergency_cases, "time", lambda: case["fallback"]["expires_at"])
    elif end == "revoked":
        assert client.post(path + "/revoke", headers=auth("requester"),
                           json={"reason": "The synthetic emergency has ended"}).status_code == 200
        expected_status = "revoked"
    else:
        restore_coverage(FACILITY)
        record_outage(FACILITY, 5, "A separate synthetic coverage outage has started")
    assert client.get(path, headers=auth("requester")).json()["status"] == expected_status
    assert critical(client, path, token).status_code == 403
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409
    assert activate(client, path).status_code == 409
    assert [row["case_id"] for row in queue(client)] == [case["case_id"]]
    response = review(client, path, request={**REVIEW, "decision": "needs_follow_up"})
    assert response.status_code == 200
    assert response.json()["status"] == ("revoked" if end == "revoked" else "fallback_reviewed")
    assert response.json()["fallback"]["review"]["decision"] == "needs_follow_up"
    assert queue(client) == []


def test_coverage_restoration_during_retrieval_blocks_disclosure(client, monkeypatch):
    provision_key()
    path, case = start_fallback(client)

    async def restore_during_fetch(*_):
        restore_coverage(FACILITY)
        return {"status": "complete", "sources": []}

    monkeypatch.setattr(main, "retrieve_emergency_evidence", restore_during_fetch)
    response = critical(client, path, issue(client, path))
    assert response.status_code == 403 and "sources" not in response.json()
    history = client.get(path + "/audit-history", headers=auth("approver")).json()
    assert history["chain_valid"] and history["events"][-1]["event"] == "disclosure_blocked"
    assert [row["case_id"] for row in queue(client)] == [case["case_id"]]


def test_approval_racing_fallback_grants_only_one_mode(client):
    record_outage(FACILITY, 5, OUTAGE_REASON)
    path = pending_case(client)
    with ThreadPoolExecutor(max_workers=2) as threads:
        fallback = threads.submit(activate, client, path)
        normal = threads.submit(client.post, path + "/approval", headers=auth("approver"), json=DECISION)
        fallback, normal = fallback.result(), normal.result()
    assert sorted([normal.status_code, fallback.status_code]) == [200, 409]
    current = client.get(path, headers=auth("requester")).json()
    if normal.status_code == 200:
        assert current["status"] == "approved" and queue(client) == []
        assert set(current["categories"]) == {"active_medications", "allergies"}
    else:
        assert current["status"] == "fallback_active" and current["categories"] == ["allergies"]
        assert [row["case_id"] for row in queue(client)] == [current["case_id"]]
