import base64

import pytest
from fastapi.testclient import TestClient

from auth_postgres import client, login
from review_postgres import hospital, enter, submit
from database.setup import owner
from research.scanner import app


@pytest.fixture
def scanner(client, monkeypatch):
    monkeypatch.setenv("ECHIAS_CAPTURE_MODE", "synthetic")
    with TestClient(app, base_url="https://localhost", headers={"x-echias": "1"}) as service:
        yield service


def begin(client,hospital):
    case = submit(client)
    url = f"/cases/{case}/identity"
    assert client.post(url).status_code == 403
    assert enter(hospital).is_success
    assert hospital.post(f"/queue/{case}", json=dict(decision="approved")).is_success
    response = client.post(url)
    assert response.status_code == 200
    return case, url, response.json()["pairing"]


def scan(scanner, code, patient=1, finger="left_index", quality="normal"):
    return scanner.post("/scan", json=dict(pairing=code,patient=patient,finger=finger,quality=quality))


def upload(scanner, code, patient=1):
    data = scanner.get(f"/fixture/{patient}/left_index").content
    return scanner.post("/upload", json=dict(pairing=code, png=base64.b64encode(data).decode()))


def test_image_and_dob(client,hospital,scanner):
    case, url, code = begin(client,hospital)
    dob = scanner.get("/card/1").json()["dob"]
    assert client.post(url+"/dob",json=dict(dob=dob)).status_code == 409
    assert scanner.post("/upload",json=dict(pairing=code,png="AQID")).status_code == 422
    assert upload(scanner,code).json()["status"] == "corroborate"
    assert "ABHA" not in client.get(url).text
    assert client.post(url+"/dob",json=dict(dob=dob)).json() == dict(status="verified",method="dob")
    assert scan(scanner,code).status_code == 404
    with owner("operations") as db:
        assert db.execute("SELECT patient FROM cases WHERE id=%s",(case,)).fetchone() == ("ABHA000001",)
        assert db.execute("SELECT pairing,candidate,finger FROM identification WHERE case_id=%s",
                          (case,)).fetchone() == (None,None,None)
        assert code not in str(db.execute("SELECT details FROM events WHERE case_id=%s",(case,)).fetchall())


def test_second_finger(client,hospital,scanner):
    case,url,code = begin(client,hospital)
    assert scan(scanner,code).json()["status"] == "corroborate"
    assert scan(scanner,code).json()["outcome"] == "mismatch"
    assert scan(scanner,code).json()["status"] == "corroborate"
    assert scan(scanner,code,2,"right_index").json()["outcome"] == "mismatch"
    assert upload(scanner,code).json()["status"] == "corroborate"
    assert scan(scanner,code,1,"right_index").json()["status"] == "verified"
    assert client.get(url).json()["method"] == "second_finger"


def test_independent(client,hospital,scanner):
    case,url,code = begin(client,hospital)
    assert scan(scanner,code).is_success
    check = f"/checks/{case}"
    body = dict(record_checked=True,reference="ABHA000001")
    assert hospital.post(check,json=body).status_code == 409
    assert client.post(url+"/hospital").is_success
    assert enter(hospital,"HFR001").is_success
    assert hospital.post(check,json=body).status_code == 404
    assert enter(hospital).is_success
    assert any(c["id"]==case for c in hospital.get("/checks").json())
    assert hospital.post(check,json=dict(body,record_checked=False)).status_code == 422
    assert hospital.post(check,json=dict(body,reference="ABHA000002")).json()["status"]=="waiting"
    assert scan(scanner,code).is_success
    assert client.post(url+"/hospital").is_success
    assert hospital.post(check,json=body).json()["status"]=="verified"
    assert client.get(url).json()["method"]=="hospital"


def test_failed_samples(client,hospital,scanner):
    case,url,code = begin(client,hospital)
    assert scan(scanner,code,quality="damaged").json()["outcome"] == "capture_failed"
    assert scan(scanner,code,quality="unknown").json()["outcome"] == "no_match"
    assert upload(scanner,code,2).json()["status"] == "unidentified"
    assert client.post(url).json()["status"] == "unidentified"
    with owner("operations") as db:
        assert db.execute("SELECT patient FROM cases WHERE id=%s",(case,)).fetchone() == (None,)
        assert db.execute("""SELECT count(*) FROM events WHERE case_id=%s
                             AND details->>'reason'='match_ambiguous'""",(case,)).fetchone()==(1,)


def test_wrong_birth_date_and_expiry(client,hospital,scanner):
    case,url,code = begin(client,hospital)
    assert scan(scanner,code).is_success
    assert client.post(url+"/dob",json=dict(dob="1900-01-01")).json()["outcome"]=="mismatch"
    with owner("operations") as db:
        db.execute("UPDATE identification SET deadline=now() WHERE case_id=%s",(case,))
    assert scan(scanner,code).status_code == 409
    renewed=client.post(url).json()
    assert renewed["pairing"]!=code and renewed["remaining"]==2
    assert scan(scanner,code).status_code == 404
    assert client.post(f"/cases/{case}/close").is_success
    assert scan(scanner,renewed["pairing"]).status_code == 404
    assert client.get(url).status_code == 403


def test_approval_expired(client,hospital,scanner):
    case,url,code = begin(client,hospital)
    with owner("operations") as db:
        db.execute("UPDATE cases SET expires_at=now() WHERE id=%s",(case,))
    assert scan(scanner,code).status_code==403
    assert client.get(url).status_code==403


def test_device_disabled(client,hospital,scanner,monkeypatch):
    case,url,code=begin(client,hospital)
    monkeypatch.delenv("ECHIAS_CAPTURE_MODE")
    assert scan(scanner,code).status_code==404
    assert scanner.get("/fixture/1/left_index").status_code==404
    assert client.get("/card/1").status_code==404
    assert login(client).is_success
    assert client.get(url).status_code==404
