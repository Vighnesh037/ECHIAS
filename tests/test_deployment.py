import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deployment.provision import initialize
from deployment.setup import ACCOUNTS, generate
from deployment.telemetry import MeasuredService
from emergency_tokens import key_directory
from main import app


def test_api_health_probe_does_not_require_credentials():
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_reprovision_keeps_identity_and_publishes_only_public_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path / "state"))
    fixtures, registry, trust = (tmp_path / name for name in ("fixtures", "registry", "trust"))
    fixtures.mkdir()
    (fixtures / "scenarios.json").write_text(json.dumps({
        "patients": {"1": {"birth_date": "1974-03-15", "name": "Synthetic", "observation_providers": [3, 4]}}
    }))
    (fixtures / "care_contexts.json").write_text('{"P1":[]}')
    initialize(fixtures, registry, trust)
    private_key = (key_directory() / "active.pem").read_bytes()
    initialize(fixtures, registry, trust)
    assert (key_directory() / "active.pem").read_bytes() == private_key
    public_keys = list(trust.iterdir())
    assert len(public_keys) == 1
    assert public_keys[0].name.endswith(".pub.pem")
    assert public_keys[0].read_bytes().startswith(b"-----BEGIN PUBLIC KEY-----")
    assert json.loads((registry / "patient_registry.json").read_bytes()) == {
        "schema_version": 1, "patients": {"1": {"birth_date": "1974-03-15"}}
    }


def test_setup_keeps_existing_distinct_credentials(tmp_path):
    path = tmp_path / "state" / "compose.env"
    generate(path)
    initial = path.read_bytes()
    pairs = dict(line.split("=", 1) for line in initial.decode("ascii").splitlines())
    assert set(pairs) == {f"ECHIAS_{account}_TOKEN" for account in ACCOUNTS}
    assert len(set(pairs.values())) == len(ACCOUNTS)
    with pytest.raises(FileExistsError):
        generate(path)
    assert path.read_bytes() == initial


def test_metrics_limit_history_and_omit_request_contents(monkeypatch):
    api = FastAPI()

    @api.get("/cases/{case_id}")
    def lookup(case_id: str):
        return {"id": case_id}

    with TestClient(MeasuredService(api, "api")) as client:
        monkeypatch.delenv("ECHIAS_METRICS_TOKEN", raising=False)
        assert client.get("/ops/metrics").status_code == 403
        monkeypatch.setenv("ECHIAS_METRICS_TOKEN", "synthetic-operator")
        for _ in range(33):
            client.get("/cases/secret?query=private")
        client.get("/missing")
        assert client.get("/ops/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 403
        response = client.get("/ops/metrics", headers={"Authorization": "Bearer synthetic-operator"})
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["responses"] == {"2xx": 33, "4xx": 1}
        assert len(body["recent"]) == 32
        assert all(set(row) == {"outcome", "first_body_ms", "duration_ms"} for row in body["recent"])
        assert "secret" not in response.text and "private" not in response.text
