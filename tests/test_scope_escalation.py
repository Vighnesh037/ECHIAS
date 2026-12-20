from concurrent.futures import ThreadPoolExecutor
from time import time
from uuid import UUID

import jwt
import pytest
from fastapi import HTTPException

from clinician_auth import CLINICIANS
from emergency_cases import consume_eot, finish_retrieval
from emergency_store import load_case, save_case, transaction
from emergency_tokens import provision_key
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import DECISION, auth, client

REQUEST = {"categories": ["recent_findings"], "reason": "Additional observations needed for this emergency"}


def escalate(client, parent, request=None, token="requester"):
    return client.post(parent + "/scope", json=request or REQUEST, headers=auth(token))


def test_additional_scope_requires_its_own_independent_approval(client):
    provision_key()
    parent = new_case(client)
    original_token = issue(client, parent)
    original_claims = jwt.decode(original_token, options={"verify_signature": False})
    assert original_claims["scope"] == ["allergies"]

    response = escalate(client, parent)
    assert response.status_code == 201
    child = response.json()
    child_path = f"/cases/{child['case_id']}"
    original = client.get(parent, headers=auth("requester")).json()
    assert original["categories"] == ["allergies"]
    assert child["parent_case_id"] == original["case_id"]
    assert child["additional_categories"] == ["recent_findings"]
    assert child["categories"] == ["allergies", "recent_findings"]
    assert child["status"] == "pending_approval"
    for field in ("patient_key", "requester_id", "facility_id", "purpose"):
        assert child[field] == original[field]

    assert client.post(child_path + "/eot", headers=auth("requester")).status_code == 409
    assert client.post(child_path + "/approval", json=DECISION, headers=auth("requester")).status_code == 403
    assert client.post(child_path + "/approval", json=DECISION, headers=auth("outside")).status_code == 404
    approved = client.post(child_path + "/approval", json=DECISION, headers=auth("approver"))
    assert approved.status_code == 200
    assert approved.json()["approved_until"] <= original["approved_until"]
    assert escalate(client, parent).json() == approved.json()
    assert critical(client, child_path, original_token).status_code == 403

    # The parent token survives the escalation and still binds only its previous scope.
    requester = CLINICIANS[0]
    original_case, _, _ = consume_eot(UUID(original["case_id"]), original_token, requester)
    assert original_case["categories"] == ["allergies"]
    child_token = issue(client, child_path)
    assert critical(client, parent, child_token).status_code == 403
    claims = jwt.decode(child_token, options={"verify_signature": False})
    assert claims["case_id"] == child["case_id"]
    assert claims["scope"] == child["categories"]

    parent_history = client.get(parent + "/audit-history", headers=auth("requester")).json()
    requests = [event for event in parent_history["events"] if event["event"] == "scope_requested"]
    assert len(requests) == 1
    assert requests[0]["details"] == {
        "child_case_id": child["case_id"], "additional_categories": ["recent_findings"],
    }


def test_invalid_request_and_denied_extension(client):
    pending = new_case(client, decision=None)
    assert escalate(client, pending).status_code == 409
    parent = new_case(client)
    assert escalate(client, parent, token="approver").status_code == 403
    assert escalate(client, parent, token="outside").status_code == 404
    assert escalate(client, parent, {**REQUEST, "categories": ["allergies"]}).status_code == 422
    assert escalate(client, parent, {**REQUEST, "categories": []}).status_code == 422
    assert escalate(client, parent, {**REQUEST, "patient_key": "P1"}).status_code == 422

    child = escalate(client, parent).json()
    child_path = f"/cases/{child['case_id']}"
    denied = client.post(child_path + "/approval", json={**DECISION, "decision": "denied"}, headers=auth("approver"))
    assert denied.status_code == 200
    assert escalate(client, parent).json() == denied.json()
    assert client.post(child_path + "/eot", headers=auth("requester")).status_code == 409


def test_concurrent_repeated_scope_request_creates_one_case(client):
    parent = new_case(client)
    with ThreadPoolExecutor(max_workers=2) as threads:
        first, second = [threads.submit(escalate, client, parent) for _ in range(2)]
        first, second = first.result(), second.result()
    assert first.status_code == second.status_code == 201
    assert first.json()["case_id"] == second.json()["case_id"]


def test_descendant_cannot_outlive_or_disclose_after_ancestor_revocation(client):
    provision_key()
    parent = new_case(client)
    parent_id = parent.rsplit("/", 1)[-1]
    deadline = int(time()) + 60
    with transaction(write=True) as db:
        original = load_case(db, parent_id)
        original["approved_until"] = deadline
        save_case(db, original)

    child_path = f"/cases/{escalate(client, parent).json()['case_id']}"
    approval = client.post(child_path + "/approval", json=DECISION, headers=auth("approver"))
    assert approval.json()["approved_until"] == deadline
    grandchild = escalate(client, child_path, {**REQUEST, "categories": ["critical_conditions"]}).json()
    grandchild_path = f"/cases/{grandchild['case_id']}"
    assert client.post(grandchild_path + "/approval", json=DECISION, headers=auth("approver")).status_code == 200

    requester = CLINICIANS[0]
    used_token = issue(client, grandchild_path)
    case, jti, _ = consume_eot(UUID(grandchild["case_id"]), used_token, requester)
    unspent_token = issue(client, grandchild_path)
    pending_extension = escalate(client, parent, {**REQUEST, "categories": ["active_medications"]}).json()
    assert client.post(parent + "/revoke", json={"reason": "Emergency authorization withdrawn"},
                       headers=auth("approver")).status_code == 200
    for path in (grandchild_path, f"/cases/{pending_extension['case_id']}"):
        case = client.get(path, headers=auth("requester")).json()
        assert case["access_inactive_reason"] == "parent_inactive"
        with transaction() as db:
            assert "access_inactive_reason" not in load_case(db, case["case_id"])
    assert client.post(f"/cases/{pending_extension['case_id']}/approval", json=DECISION,
                       headers=auth("approver")).status_code == 409
    assert client.post(grandchild_path + "/eot", headers=auth("requester")).status_code == 409
    assert critical(client, grandchild_path, unspent_token).status_code == 403
    with pytest.raises(HTTPException) as blocked:
        finish_retrieval(case, requester, jti, [], "complete")
    assert blocked.value.status_code == 403
