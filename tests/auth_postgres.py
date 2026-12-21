"""Run on the dedicated echias-test Compose project only."""
import json
import os

import pyotp
import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.auth import COOKIE
from database.setup import CONFIG, owner
from database.enroll import DIRECTORY


@pytest.fixture
def client(monkeypatch):
    assert os.environ.get("COMPOSE_PROJECT_NAME") == "echias-test"
    assert os.environ.get("ECHIAS_PG_PORT") == "55433"
    for line in CONFIG.read_text().splitlines():
        key, value = line.split("=", 1)
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("ECHIAS_OTP_KEY", (DIRECTORY / "otp.key").read_text())
    with owner("operations") as db:
        db.execute("UPDATE login_state SET failures=0,last_step=-1")
    with TestClient(app, base_url="https://localhost", headers={"x-echias": "1"}) as api:
        yield api


def login(client, account):
    data = json.loads((DIRECTORY / f"{account}.json").read_text())
    result = client.post("/auth/login", json=dict(account=account, password=data["password"]))
    return result, pyotp.TOTP(data["otp"])


def challenge(client, account="DR10001", hospital="HFR002"):
    result, otp = login(client, account)
    assert result.status_code == 200
    return dict(challenge=result.json()["challenge"], code=otp.now(), hospital=hospital)


def test_doctor(client):
    result, otp = login(client, "DR10001")
    assert set(result.json()["hospitals"]) == {"HFR001", "HFR002"}
    body = dict(challenge=result.json()["challenge"], hospital="HFR005", code=otp.now())
    assert client.post("/auth/verify", json=body).status_code == 401
    body["hospital"] = "HFR002"
    bad = str((int(body["code"])+1) % 1000000).zfill(6)
    assert client.post("/auth/verify", json=dict(body, code=bad)).status_code == 401
    body["code"] = otp.now()
    success = client.post("/auth/verify", json=body)
    assert success.status_code == 200
    assert all(flag in success.headers["set-cookie"] for flag in ("HttpOnly", "Secure", "SameSite=strict"))
    assert client.post("/auth/verify", json=body).status_code == 401
    assert client.get("/doctor/profile").json()["hospital"] == "Synthetic Hospital 2"
    assert client.get("/admin/registry").status_code == 403
    for directory in ("hpr", "hfr"):
        assert client.get(f"/admin/{directory}").status_code == 403
    again = challenge(client)
    again["code"] = body["code"]
    assert client.post("/auth/verify", json=again).status_code == 401
    cookie = client.cookies[COOKIE]
    assert client.post("/auth/logout").status_code == 200
    client.cookies.set(COOKIE, cookie)
    assert client.get("/auth/me").status_code == 401


def test_rejections(client):
    for account in ("DR10099", "DR10100"):
        assert login(client, account)[0].status_code == 401
    for account in ("DR99999", "DR10001"):
        for _ in range(5):
            assert client.post("/auth/login", json=dict(account=account, password="bad")).status_code == 401
    assert login(client, "DR10001")[0].status_code == 401
    assert client.get("/doctor/profile").status_code == 401


def test_admin(client):
    body = challenge(client, "ADMIN01", None)
    assert client.post("/auth/verify", json=body).status_code == 200
    assert client.get("/admin/registry").json() == {"doctors": 100, "hospitals": 10}
    doctors = client.get("/admin/hpr").json()
    hospitals = client.get("/admin/hfr").json()
    assert len(doctors) == 100 and len(hospitals) == 10
    assert doctors[0]["hospitals"] == ["HFR001", "HFR002"]
    assert [d["status"] for d in doctors[-2:]] == ["suspended", "expired"]
    assert sum(h["affiliations"] for h in hospitals) == 134
    assert client.get("/doctor/profile").status_code == 403


@pytest.mark.parametrize("column", ["idle_until", "deadline"])
def test_expiry(client, column):
    assert client.post("/auth/verify", json=challenge(client)).status_code == 200
    with owner("operations") as db:
        db.execute(f"UPDATE sessions SET {column}=now() WHERE account='DR10001'")
    assert client.get("/auth/me").status_code == 401


def test_registry_recheck(client):
    assert client.post("/auth/verify", json=challenge(client)).status_code == 200
    with owner("registry") as db:
        try:
            db.execute("UPDATE hospitals SET valid_until='2020-01-01' WHERE id='HFR002'")
            assert client.get("/auth/me").status_code == 401
        finally:
            db.execute("UPDATE hospitals SET valid_until='2099-12-31' WHERE id='HFR002'")
    assert client.get("/auth/me").status_code == 401
