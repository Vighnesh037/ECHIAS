"""A broken local index must fail discovery before any provider request."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture(autouse=True)
def enable_raw_demo(monkeypatch):
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")


@pytest.mark.parametrize("contents", [
    None,
    "{",
    json.dumps({"schema_version": 2, "patients": {}}),
    json.dumps({"schema_version": 1, "patients": {"P1": [{"hip_id": "HIP-9", "document_id": "doc"}]}}),
], ids=["missing-file", "malformed-json", "unknown-version", "unknown-provider"])
def test_directory_error_is_distinct_from_unknown_patient(tmp_path, monkeypatch, contents):
    directory = tmp_path / "care_contexts.json"
    if contents is not None:
        directory.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(main, "CARE_CONTEXT_FILE", directory)

    async def unexpected_request(*args, **kwargs):
        pytest.fail("Discovery attempted to contact a provider with an invalid directory")

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected_request)
    with TestClient(main.app) as api:
        response = api.get("/federated/patients/P1/records")
    detail = response.json()["detail"]
    assert response.status_code == 503
    assert detail["status"] == "discovery_unavailable"
    assert detail["sources"] == []
    assert detail["clinical_absence_inferred"] is False
