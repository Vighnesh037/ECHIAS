import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from time import time
from unittest.mock import Mock

import httpx
import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import emergency_tokens
import main
from emergency_cases import RevocationRequest, revoke_case
from emergency_store import audit_digest, transaction
from emergency_tokens import provision_key, sign_token
from providers.app import create_app
from providers.config import HIP_NUMBERS
from tests.test_emergency_cases import CASE, DECISION, auth, client


def new_case(client, *, decision="approved"):
    response = client.post("/emergency-cases", json=CASE, headers=auth("requester"))
    assert response.status_code == 201
    path = f"/cases/{response.json()['case_id']}"
    if decision:
        response = client.post(path + "/approval", json={**DECISION, "decision": decision}, headers=auth("approver"))
        assert response.status_code == 200
    return path


def issue(client, path):
    response = client.post(path + "/eot", headers=auth("requester"))
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()["token"]


def critical(client, path, token, requester="requester"):
    return client.get(path + "/critical", headers={**auth(requester), "X-ECHIAS-EOT": token})


def test_signed_token_scoped_retrieval_replay_and_audit(client, monkeypatch):
    kid = provision_key()
    monkeypatch.delenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR", raising=False)
    calls = []
    apps = {f"hip{n}.test": create_app(n) for n in HIP_NUMBERS}
    providers = {host: httpx.ASGITransport(app=app) for host, app in apps.items()}
    monkeypatch.setattr(main, "HIP_SERVICES", {f"HIP-{n}": f"http://hip{n}.test" for n in HIP_NUMBERS})

    async def route(request):
        calls.append((request.url.host, request.url.path))
        assert request.headers["Authorization"].startswith("Bearer ")
        return await providers[request.url.host].handle_async_request(request)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(route)))
    monkeypatch.delenv("ECHIAS_ENABLE_RAW_DEMO", raising=False)
    assert client.get("/federated/patients/P5/records").status_code == 404
    path = new_case(client)
    token = issue(client, path)
    jwk = client.get("/.well-known/jwks.json").json()["keys"][0]
    assert jwk["kid"] == kid and "d" not in jwk
    claims = jwt.decode(token, jwt.PyJWK.from_dict(jwk).key, algorithms=["RS256"],
                        issuer="echias", audience="echias-emergency-retrieval")
    assert claims["scope"] == ["allergies"]
    assert claims["patient_key"] == "P5"
    assert claims["facility_id"] == "SYN-FACILITY-1"
    assert claims["exp"] - claims["iat"] <= 120
    assert critical(client, new_case(client), token).status_code == 403
    assert critical(client, path, token, "approver").status_code == 403
    assert critical(client, path, token, "outside").status_code == 404
    assert not calls

    response = critical(client, path, token)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["status"] == "complete"
    assert result["clinical_absence_inferred"] is False
    assert {source["hip_id"] for source in result["sources"]} == {"HIP-1", "HIP-3"}
    assert set(calls) == {
        ("hip1.test", "/emergency-records/SYN-P5-HIP1-OPConsultRecord-01"),
        ("hip3.test", "/emergency-records/SYN-P5-HIP3-OPConsultRecord-01"),
    }
    assert all(set(source["evidence"]) == {"allergies"} and "records" not in source for source in result["sources"])
    assert len(calls) == 2
    assert critical(client, path, token).status_code == 409
    assert len(calls) == 2

    # A new client reads the same approved case and audit trail from disk.
    with TestClient(main.app) as other_client:
        assert other_client.get(path, headers=auth("requester")).json()["status"] == "approved"
        history = other_client.get(path + "/audit-history", headers=auth("requester")).json()
    assert history["chain_valid"]
    assert [event["event"] for event in history["events"]] == [
        "case_created", "case_approved", "token_issued", "token_use_denied",
        "retrieval_started", "retrieval_finished", "token_use_denied",
    ]
    refusals = [event["details"] for event in history["events"] if event["event"] == "token_use_denied"]
    assert refusals == [{"reason": "wrong_actor", "priority": "high"}, {"reason": "replay", "priority": "high"}]
    assert token not in json.dumps(history) and CASE["identifier"] not in json.dumps(history)

    with TestClient(apps["hip3.test"]) as hip:
        assert hip.post("/simulation/outage/true").status_code == 200
    partial_response = critical(client, path, issue(client, path))
    assert partial_response.status_code == 200
    assert partial_response.json()["status"] == "partial"
    sources = {item["hip_id"]: item for item in partial_response.json()["sources"]}
    assert sources["HIP-1"]["status"] == "success"
    assert sources["HIP-3"]["status"] == "unavailable"
    assert sources["HIP-3"]["evidence"] == {"allergies": []}


@pytest.mark.parametrize("invalid_field", ["document_id", "extra_category"])
def test_invalid_provider_payload_preserves_other_source(client, monkeypatch, invalid_field):
    provision_key()
    monkeypatch.delenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR", raising=False)
    providers = {f"hip{n}.test": httpx.ASGITransport(app=create_app(n)) for n in (1, 3)}
    monkeypatch.setattr(main, "HIP_SERVICES", {f"HIP-{n}": f"http://hip{n}.test" for n in HIP_NUMBERS})

    async def route(request):
        response = await providers[request.url.host].handle_async_request(request)
        if request.url.host == "hip3.test":
            return response
        await response.aread()
        payload = response.json()
        await response.aclose()
        if invalid_field == "document_id":
            payload["document_id"] = "unrelated-document"
        else:
            payload["evidence"]["active_medications"] = []
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(route)))
    path = new_case(client)
    response = critical(client, path, issue(client, path))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial"
    sources = {source["hip_id"]: source for source in body["sources"]}
    assert sources["HIP-1"]["status"] == "invalid_response"
    assert sources["HIP-1"]["evidence"] == {"allergies": []}
    assert sources["HIP-3"]["status"] == "success"


def test_concurrent_signing_reuses_only_the_current_valid_key(monkeypatch, tmp_path):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    first = provision_key()
    active = tmp_path / "keys" / "active.pem"
    original = active.read_bytes()
    parse = Mock(wraps=emergency_tokens.serialization.load_pem_private_key)
    monkeypatch.setattr(emergency_tokens.serialization, "load_pem_private_key", parse)
    with ThreadPoolExecutor(max_workers=8) as pool:
        tokens = list(pool.map(sign_token, [{"trial": n} for n in range(8)]))
    assert {jwt.get_unverified_header(token)["kid"] for token in tokens} == {first}
    assert parse.call_count == 1

    rotated = provision_key(rotate=True)
    assert jwt.get_unverified_header(sign_token({}))["kid"] == rotated
    active.write_bytes(original)
    assert jwt.get_unverified_header(sign_token({}))["kid"] == first
    assert parse.call_count == 3

    active.write_bytes(b"damaged key")
    with pytest.raises(HTTPException) as error:
        sign_token({})
    assert error.value.status_code == 503
    active.write_bytes(original)
    sign_token({})
    active.unlink()
    with pytest.raises(HTTPException) as error:
        sign_token({})
    assert error.value.status_code == 503


def test_token_revocation_reissue_expiry_and_rotation(client):
    first_key = provision_key()
    pending = new_case(client, decision=None)
    denied = new_case(client, decision="denied")
    for path in (pending, denied):
        assert client.post(path + "/eot", headers=auth("requester")).status_code == 409

    path = new_case(client)
    first = issue(client, path)
    second = issue(client, path)
    assert critical(client, path, first).status_code == 409
    second_key = provision_key(rotate=True)
    assert {key["kid"] for key in client.get("/.well-known/jwks.json").json()["keys"]} == {first_key, second_key}
    assert jwt.get_unverified_header(second)["kid"] == first_key
    claims = jwt.decode(second, options={"verify_signature": False})
    assert critical(client, path, sign_token({**claims, "exp": int(time()) - 1})).status_code == 401
    assert critical(client, path, sign_token({**claims, "aud": "another-service"})).status_code == 401
    head, payload, signature = second.split(".")
    changed = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert critical(client, path, ".".join((head, payload, changed))).status_code == 401
    assert client.post(path + "/revoke", headers=auth("approver"),
                       json={"reason": "Access is no longer needed"}).status_code == 200
    assert critical(client, path, second).status_code == 403
    assert client.post(path + "/eot", headers=auth("requester")).status_code == 409


def test_legacy_independent_token_and_case_survive_upgrade(client, monkeypatch):
    from emergency_store import load_case, save_case

    provision_key()
    path = new_case(client)
    case_id = path.rsplit("/", 1)[-1]
    claims = jwt.decode(issue(client, path), options={"verify_signature": False})
    del claims["approval_mode"]
    legacy_token = sign_token(claims)
    assert critical(client, path, legacy_token).status_code == 403
    with transaction(write=True) as db:
        case = load_case(db, case_id)
        del case["approval_mode"]
        save_case(db, case)

    async def empty_retrieval(case, expires_at):
        return {"sources": [], "status": "complete"}

    monkeypatch.setattr(main, "retrieve_emergency_evidence", empty_retrieval)
    assert critical(client, path, legacy_token).status_code == 200
    assert critical(client, path, legacy_token).status_code == 409


def test_revocation_during_retrieval_blocks_disclosure(client, monkeypatch):
    provision_key()
    path = new_case(client)
    token = issue(client, path)

    async def revoke_while_fetching(case, expires_at):
        from uuid import UUID

        from clinician_auth import CLINICIANS

        approver = next(person for person in CLINICIANS if person.can_approve)
        revoke_case(UUID(path.rsplit("/", 1)[1]), RevocationRequest(reason="Emergency request canceled"), approver)
        return {"status": "complete", "sources": []}

    monkeypatch.setattr(main, "retrieve_emergency_evidence", revoke_while_fetching)
    assert critical(client, path, token).status_code == 403
    history = client.get(path + "/audit-history", headers=auth("requester")).json()
    assert history["events"][-1]["event"] == "disclosure_blocked"

    with transaction(write=True) as db:
        # A database owner can disable application-level append-only guards.
        db.execute("DROP TRIGGER audit_no_update")
        db.execute("UPDATE audit SET digest = 'altered' WHERE id = (SELECT MAX(id) FROM audit)")
    damaged = client.get(path + "/audit-history", headers=auth("requester")).json()
    assert damaged["chain_valid"] is False and damaged["events"] == []


def test_malformed_audit_body_returns_integrity_failure(client):
    path = new_case(client, decision=None)
    case_id = path.rsplit("/", 1)[-1]
    with transaction(write=True) as db:
        db.execute("DROP TRIGGER audit_no_update")
        db.execute("UPDATE audit SET body = ?, digest = ? WHERE case_id = ?",
                   ("[]", audit_digest("", "[]"), case_id))
    response = client.get(path + "/audit-history", headers=auth("approver"))
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    history = response.json()
    assert history["chain_valid"] is False and history["invalid_event_id"] > 0 and history["events"] == []
