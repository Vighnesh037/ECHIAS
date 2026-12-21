"""Exercise both services against the isolated test cluster."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from auth_postgres import client, login
from backend.auth import HOSPITAL_COOKIE, digest
from database.enroll import DIRECTORY
from database.setup import owner
from hospitals.server import app

CASE = dict(scenario="accident", justification="Unresponsive after collision")


@pytest.fixture
def hospital(client):
    with TestClient(app, base_url="https://localhost", headers={"x-echias": "1"}) as service:
        yield service


def enter(hospital, account="HFR002"):
    password = json.loads((DIRECTORY / f"{account}.json").read_text())["password"]
    return hospital.post("/login", json=dict(account=account, password=password))


def submit(client):
    assert login(client).status_code == 200
    result = client.post("/cases", json=CASE)
    assert result.status_code == 201
    assert result.json()["status"] == "pending"
    return result.json()["id"]


def test_review(client, hospital):
    case = submit(client)
    gate = f"/cases/{case}/identification"
    assert client.get(gate).status_code == 403
    assert client.post("/cases", json=dict(CASE, hospital="HFR001")).status_code == 422
    assert client.post("/cases", json=dict(CASE, scenario="unknown")).status_code == 422
    assert hospital.get("/queue").status_code == 401
    assert hospital.post("/login", json=dict(account="HFR001", password="wrong")).status_code == 401
    assert enter(hospital, "ADMIN01").status_code == 401
    assert enter(hospital, "HFR001").status_code == 200
    assert not any(c["id"] == case for c in hospital.get("/queue").json())
    decision = dict(decision="approved")
    assert hospital.post(f"/queue/{case}", json=decision).status_code == 404
    assert enter(hospital).status_code == 200
    row = next(c for c in hospital.get("/queue").json() if c["id"] == case)
    assert row["doctor"] == "DR10001" and "patient" not in row
    assert hospital.post(f"/queue/{case}", json=decision).status_code == 200
    assert hospital.post(f"/queue/{case}", json=decision).status_code == 409
    assert client.get(gate).status_code == 200
    assert client.get(f"/cases/{case}").json()["status"] == "approved"
    assert client.post(f"/cases/{case}/close").json()["status"] == "closed"
    assert client.get(gate).status_code == 403
    assert hospital.post("/logout").status_code == 200
    assert hospital.get("/queue").status_code == 401


def test_reject(client, hospital):
    case = submit(client)
    enter(hospital)
    assert hospital.post(f"/queue/{case}", json=dict(decision="rejected", note="Cannot confirm")).is_success
    assert client.get(f"/cases/{case}").json()["review_note"] == "Cannot confirm"
    assert client.get(f"/cases/{case}/identification").status_code == 403


def test_hospital_scope_and_polling(client, hospital, monkeypatch):
    monkeypatch.setenv("ECHIAS_HOSPITAL_ID", "HFR002")
    assert enter(hospital, "HFR001").status_code == 401
    assert enter(hospital).is_success
    token = digest(hospital.cookies[HOSPITAL_COOKIE])
    with owner("operations") as db:
        query = "SELECT idle_until FROM sessions WHERE digest=%s"
        before = db.execute(query, (token,)).fetchone()
        assert hospital.get("/queue", headers={"x-echias-poll":"1"}).is_success
        assert db.execute(query, (token,)).fetchone() == before


def test_pending_closure(client, hospital):
    case = submit(client)
    enter(hospital)
    assert client.post(f"/cases/{case}/close").is_success
    assert hospital.post(f"/queue/{case}", json=dict(decision="approved")).status_code == 409
    assert client.get(f"/cases/{case}/identification").status_code == 403


@pytest.mark.parametrize("column", ["review_until", "expires_at"])
def test_timeout(client, hospital, column):
    case = submit(client)
    enter(hospital)
    if column == "expires_at":
        assert hospital.post(f"/queue/{case}", json=dict(decision="approved")).is_success
    with owner("operations") as db:
        db.execute(f"UPDATE cases SET {column}=now() WHERE id=%s", (case,))
    assert hospital.post(f"/queue/{case}", json=dict(decision="approved")).status_code == 409
    assert client.get(f"/cases/{case}").json()["status"] == "expired"
    assert client.get(f"/cases/{case}/identification").status_code == 403


def test_race_and_session_binding(client, hospital):
    case = submit(client)
    enter(hospital)
    cookie = hospital.cookies[HOSPITAL_COOKIE]

    def decide(choice):
        with TestClient(app, base_url="https://localhost", headers={"x-echias": "1"}) as other:
            other.cookies.set(HOSPITAL_COOKIE, cookie)
            return other.post(f"/queue/{case}", json=dict(decision=choice)).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(decide, ["approved", "rejected"])) == [200, 409]
    with owner("operations") as db:
        assert db.execute("SELECT count(*) FROM events WHERE case_id=%s AND actor='HFR002'",
                          (case,)).fetchone() == (1,)
    assert login(client).is_success
    assert client.get(f"/cases/{case}/identification").status_code == 404
    assert client.get("/cases").json() == []
