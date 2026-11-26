"""Inspect actual outbound HTTP requests without starting any network services."""
import json
from collections import Counter
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from providers.app import create_app
from providers.config import HIP_NUMBERS


@pytest.fixture(autouse=True)
def enable_raw_demo(monkeypatch):
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")


@pytest.fixture
def hip_requests(monkeypatch):
    providers = {f"hip{n}.test": httpx.ASGITransport(app=create_app(n)) for n in HIP_NUMBERS}
    urls = {f"HIP-{n}": f"http://hip{n}.test" for n in HIP_NUMBERS}
    monkeypatch.setattr(main, "HIP_SERVICES", urls)
    requests = Counter()

    async def send(request):
        host = request.url.host
        path = request.url.path
        requests[host, path] += 1
        assert request.method == "GET"
        return await providers[host].handle_async_request(request)

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(send)))
    return requests


def test_p5_outbound_requests_match_directory(hip_requests):
    response = TestClient(main.app).get("/federated/patients/p5/records")
    assert response.status_code == 200
    assert response.json()["status"] == "complete"
    assert hip_requests == {
        ("hip1.test", "/patients/P5/records"): 1,
        ("hip1.test", "/patients/P5"): 1,
        ("hip3.test", "/patients/P5/records"): 1,
        ("hip3.test", "/patients/P5"): 1,
    }


def test_unknown_patient_makes_no_provider_requests(hip_requests):
    response = TestClient(main.app).get("/federated/patients/UNKNOWN/records")
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["status"] == "unknown_patient"
    assert detail["sources"] == []
    assert not hip_requests


def test_stale_document_link_preserves_other_bundle(hip_requests, monkeypatch, tmp_path):
    directory = json.loads(main.CARE_CONTEXT_FILE.read_text(encoding="utf-8"))
    link = next(item for item in directory["patients"]["P5"] if item["hip_id"] == "HIP-1")
    link["document_id"] = "SYN-P5-HIP1-OPConsultRecord-02"
    path = tmp_path / "care_contexts.json"
    path.write_text(json.dumps(directory), encoding="utf-8")
    monkeypatch.setattr(main, "CARE_CONTEXT_FILE", path)

    response = TestClient(main.app).get("/federated/patients/P5/records")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial"
    assert body["clinical_absence_inferred"] is False
    sources = {item["hip_id"]: item for item in body["sources"]}
    assert set(sources) == {"HIP-1", "HIP-3"}
    assert sources["HIP-1"]["status"] == "invalid_response"
    assert sources["HIP-1"]["records"] is None
    assert sources["HIP-3"]["status"] == "success"
    assert sources["HIP-3"]["records"]["id"] == "SYN-P5-HIP3-OPConsultRecord-01"
