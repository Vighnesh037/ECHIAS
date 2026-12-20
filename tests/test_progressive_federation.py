"""Exercise the streamed case endpoint and the timing of its ASGI messages."""
import asyncio
import json
import ssl
from collections import Counter
from functools import partial
from unittest.mock import Mock

import httpx
import pytest

import main
from emergency_tokens import provision_key
from federation_policy import CircuitBreaker
from providers.app import create_app
from tests.test_emergency_access import issue
from tests.test_emergency_cases import CASE, DECISION, auth, client

AsyncClient = httpx.AsyncClient


@pytest.fixture
def federation(monkeypatch, client):
    provision_key()
    monkeypatch.delenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR", raising=False)
    urls = {f"HIP-{n}": f"http://progressive-hip{n}.test" for n in range(1, 5)}
    monkeypatch.setattr(main, "HIP_SERVICES", urls)
    monkeypatch.setattr(main, "provider_breaker", CircuitBreaker())
    hips = {url.removeprefix("http://"): httpx.ASGITransport(app=create_app(n))
            for n, url in enumerate(urls.values(), start=1)}
    calls = []

    def install(intercept=None):
        async def route(request):
            calls.append((request.url.host, request.url.path))
            assert request.headers["Authorization"].startswith("Bearer ")
            provider = hips[request.url.host]
            if intercept is not None:
                return await intercept(request, provider)
            return await provider.handle_async_request(request)

        monkeypatch.setattr(httpx, "AsyncClient", partial(AsyncClient, transport=httpx.MockTransport(route)))
        return calls

    return install


def approved_case(client):
    payload = {**CASE, "identifier": "00-0000-0000-0004", "birth_date": "1997-05-09"}
    created = client.post("/emergency-cases", json=payload, headers=auth("requester"))
    assert created.status_code == 201
    path = f"/cases/{created.json()['case_id']}"
    approved = client.post(path + "/approval", json=DECISION, headers=auth("approver"))
    assert approved.status_code == 200
    return path


def stream_headers(token, requester="requester"):
    return {**auth(requester), "X-ECHIAS-EOT": token}


def events_from(response):
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("application/x-ndjson")
    assert response.headers["Cache-Control"] == "no-store"
    return [json.loads(line) for line in response.iter_lines() if line.strip()]


def allergy_codes(snapshot, hip_id):
    source = next(source for source in snapshot["sources"] if source["hip_id"] == hip_id)
    return {entry["code"][0]["code"] for entry in source["evidence"]["allergies"]}


async def observe_stream(path, token, on_event):
    pending = bytearray()

    async def observe(scope, receive, send):
        async def observe_send(message):
            if message["type"] == "http.response.body":
                pending.extend(message.get("body", b""))
                while b"\n" in pending:
                    line, _, tail = pending.partition(b"\n")
                    pending[:] = tail
                    if line.strip():
                        await on_event(json.loads(line))
            await send(message)

        await main.app(scope, receive, observe_send)

    async with AsyncClient(transport=httpx.ASGITransport(app=observe), base_url="http://echias.test") as api:
        response = await api.get(path + "/critical/stream", headers=stream_headers(token))
    return events_from(response)


def test_progress_emits_early_and_preserves_delayed_contradictory_evidence(client, federation):
    path = approved_case(client)
    token = issue(client, path)

    async def run():
        first_sent = asyncio.Event()

        async def intercept(request, provider):
            if request.url.host == "progressive-hip2.test":
                # The late source can respond only after HIP-1's snapshot has reached ASGI send.
                await asyncio.wait_for(first_sent.wait(), timeout=2)
            return await provider.handle_async_request(request)

        async def on_event(event):
            if event["event"] == "progress" and any(
                source["hip_id"] == "HIP-1" and source["status"] == "success"
                for source in event["data"]["sources"]
            ):
                first_sent.set()

        calls = federation(intercept)
        events = await observe_stream(path, token, on_event)
        assert first_sent.is_set()
        assert len(calls) == 4
        return events

    events = asyncio.run(run())
    progress = [event["data"] for event in events if event["event"] == "progress"]
    complete = events[-1]["data"]
    early = next(snapshot for snapshot in progress if any(
        source["hip_id"] == "HIP-1" and source["status"] == "success" for source in snapshot["sources"]
    ))
    assert early["status"] == "in_progress"
    assert early["completed_sources"] < early["total_sources"] == 4
    assert allergy_codes(early, "HIP-1") == {"716186003"}
    assert early["clinical_summary"]["alerts"] == []
    assert not any(source["hip_id"] == "HIP-2" and source["status"] == "success" for source in early["sources"])
    assert events[-1]["event"] == "complete"
    assert complete["status"] == "complete"
    assert complete["completed_sources"] == complete["total_sources"] == 4
    assert allergy_codes(complete, "HIP-1") == {"716186003"}
    assert allergy_codes(complete, "HIP-2") == {"300916003"}
    assert [item["kind"] for item in complete["clinical_summary"]["alerts"]] == ["allergy_status_disagreement"]
    assert complete["clinical_absence_inferred"] is False
    assert 0 <= complete["first_evidence_ms"] <= complete["elapsed_ms"]
    assert [snapshot["elapsed_ms"] for snapshot in [*progress, complete]] == sorted(
        snapshot["elapsed_ms"] for snapshot in [*progress, complete]
    )


def test_stream_preserves_usable_source_when_other_providers_fail(client, federation):
    async def intercept(request, provider):
        host = request.url.host
        if host == "progressive-hip2.test":
            return httpx.Response(200, json={"evidence": "malformed"})
        if host == "progressive-hip3.test":
            return httpx.Response(503)
        if host == "progressive-hip4.test":
            raise httpx.ReadTimeout("simulated slow provider", request=request)
        return await provider.handle_async_request(request)

    calls = federation(intercept)
    path = approved_case(client)
    response = client.get(path + "/critical/stream", headers=stream_headers(issue(client, path)))
    events = events_from(response)
    assert events[-1]["event"] == "complete"
    complete = events[-1]["data"]
    assert complete["status"] == "partial"
    assert complete["successful_sources"] == 1
    assert complete["completed_sources"] == complete["total_sources"] == 4
    assert complete["clinical_absence_inferred"] is False
    assert {source["hip_id"]: source["status"] for source in complete["sources"]} == {
        "HIP-1": "success", "HIP-2": "invalid_response", "HIP-3": "unavailable", "HIP-4": "timeout",
    }
    assert allergy_codes(complete, "HIP-1") == {"716186003"}
    assert len(calls) == 4


def test_stream_authorization_and_token_replay(client, federation):
    calls = federation()
    path = approved_case(client)
    token = issue(client, path)
    endpoint = path + "/critical/stream"
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=auth("requester")).status_code == 401
    assert client.get(endpoint, headers=stream_headers(token, "approver")).status_code == 403
    assert not calls

    events = events_from(client.get(endpoint, headers=stream_headers(token)))
    assert events[-1]["event"] == "complete"
    assert len(calls) == 4
    assert client.get(endpoint, headers=stream_headers(token)).status_code == 409
    assert client.get(path + "/critical", headers=stream_headers(token)).status_code == 409
    assert len(calls) == 4


def test_one_connect_retry_and_aggregate_deadline(client, federation, monkeypatch):
    monkeypatch.setattr(main, "FEDERATION_DEADLINE", 2.5)
    monkeypatch.setattr(main, "RETRY_DELAY", 0.01)
    calls_by_host = Counter()
    canceled = set()

    async def intercept(request, provider):
        host = request.url.host
        calls_by_host[host] += 1
        if host == "progressive-hip2.test" and calls_by_host[host] == 1:
            raise httpx.ConnectError("connection did not reach provider", request=request)
        if host == "progressive-hip3.test":
            try:
                await asyncio.sleep(10)
            finally:
                canceled.add(host)
        if host == "progressive-hip4.test":
            return httpx.Response(503)
        return await provider.handle_async_request(request)

    federation(intercept)
    path = approved_case(client)
    events = events_from(client.get(path + "/critical/stream", headers=stream_headers(issue(client, path))))
    assert events[-1]["event"] == "complete"
    complete = events[-1]["data"]
    assert complete["status"] == "partial"
    assert complete["completed_sources"] == 4
    assert complete["successful_sources"] == 2
    assert {source["hip_id"]: source["status"] for source in complete["sources"]} == {
        "HIP-1": "success", "HIP-2": "success", "HIP-3": "timeout", "HIP-4": "unavailable",
    }
    assert complete["elapsed_ms"] < 4_500
    assert complete["first_evidence_ms"] < complete["elapsed_ms"]
    assert complete["provider_requests"] == 5
    assert calls_by_host == {
        "progressive-hip1.test": 1, "progressive-hip2.test": 2,
        "progressive-hip3.test": 1, "progressive-hip4.test": 1,
    }
    assert canceled == {"progressive-hip3.test"}


def test_revocation_after_first_snapshot_blocks_late_disclosure(client, federation):
    path = approved_case(client)
    token = issue(client, path)

    async def run():
        revoked = asyncio.Event()

        async def intercept(request, provider):
            if request.url.host != "progressive-hip1.test":
                await asyncio.wait_for(revoked.wait(), timeout=2)
            return await provider.handle_async_request(request)

        async def on_event(event):
            if event["event"] == "progress" and event["data"]["successful_sources"] == 1 and not revoked.is_set():
                async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://echias.test") as api:
                    response = await api.post(
                        path + "/revoke", headers=auth("approver"), json={"reason": "Emergency access canceled"}
                    )
                    assert response.status_code == 200
                revoked.set()

        federation(intercept)
        events = await observe_stream(path, token, on_event)
        assert revoked.is_set()
        return events

    events = asyncio.run(run())
    assert events[-1]["event"] == "error"
    assert isinstance(events[-1]["data"]["detail"], str)
    assert all("300916003" not in json.dumps(event["data"]) for event in events)
    assert [event["event"] for event in events].count("complete") == 0


def test_scoped_retrieval_reuses_verified_tls_context_with_separate_clients(client, federation, monkeypatch):
    federation()
    path = approved_case(client)
    factory = Mock(wraps=httpx.AsyncClient)
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    for _ in range(2):
        response = client.get(path + "/critical", headers=stream_headers(issue(client, path)))
        assert response.json()["status"] == "complete"
    first, second = factory.call_args_list
    context = first.kwargs["verify"]
    assert context is second.kwargs["verify"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    assert context.cert_store_stats()["x509_ca"] > 0
    assert first.kwargs["trust_env"] is second.kwargs["trust_env"] is False


def test_provider_concurrency_limit_is_shared_by_parallel_lookups(client, federation, monkeypatch):
    monkeypatch.setattr(main, "MAX_PROVIDER_CONCURRENCY", 2)
    paths = [approved_case(client) for _ in range(2)]
    tokens = [issue(client, path) for path in paths]

    async def run():
        active, peak = 0, 0
        two_active = asyncio.Event()

        async def intercept(request, provider):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            if active >= 2:
                two_active.set()
            try:
                await asyncio.wait_for(two_active.wait(), timeout=2)
                await asyncio.sleep(0.01)
                return await provider.handle_async_request(request)
            finally:
                active -= 1

        federation(intercept)
        async with AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://echias.test") as api:
            responses = await asyncio.gather(*(
                api.get(path + "/critical/stream", headers=stream_headers(token))
                for path, token in zip(paths, tokens)
            ))
        assert active == 0 and peak == 2
        return responses

    for response in asyncio.run(run()):
        terminal = events_from(response)[-1]
        assert terminal["event"] == "complete"
        assert terminal["data"]["status"] == "complete"
        assert terminal["data"]["provider_requests"] == 4


def test_circuit_open_skips_failed_provider_until_recovery(client, federation, monkeypatch):
    now = 0.0
    monkeypatch.setattr(main, "provider_breaker", CircuitBreaker(clock=lambda: now))
    hip2_is_down = True
    failed_host = "progressive-hip2.test"

    async def intercept(request, provider):
        if hip2_is_down and request.url.host == failed_host:
            return httpx.Response(503)
        return await provider.handle_async_request(request)

    calls = federation(intercept)
    path = approved_case(client)

    def retrieve():
        response = client.get(path + "/critical/stream", headers=stream_headers(issue(client, path)))
        terminal = events_from(response)[-1]
        assert terminal["event"] == "complete"
        return terminal["data"]

    for _ in range(2):
        terminal = retrieve()
        assert terminal["status"] == "partial"
        assert next(source["status"] for source in terminal["sources"] if source["hip_id"] == "HIP-2") == "unavailable"

    terminal = retrieve()
    assert terminal["status"] == "partial"
    assert next(source["status"] for source in terminal["sources"] if source["hip_id"] == "HIP-2") == "circuit_open"
    assert terminal["provider_requests"] == 3
    assert sum(host == failed_host for host, _ in calls) == 2

    now = 11.0
    hip2_is_down = False
    terminal = retrieve()
    assert terminal["status"] == "complete"
    assert allergy_codes(terminal, "HIP-2") == {"300916003"}
    assert sum(host == failed_host for host, _ in calls) == 3
