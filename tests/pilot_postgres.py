"""Run explicitly after python -m database.setup --pilot. Uses only synthetic pilot cases."""
import base64
import json
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.storage import connect
from database import pilot
from hospitals.server import app as hospital_app
from research import scanner


@pytest.fixture(scope="module", autouse=True)
def configured():
    with pytest.MonkeyPatch.context() as patch:
        config = dict(line.split("=", 1) for line in pilot.CONFIG.read_text().splitlines())
        for key in ("ECHIAS_APP_PASSWORD", "ECHIAS_PG_PORT"):
            patch.setenv(key, config[key])
        patch.setenv("ECHIAS_CAPTURE_MODE", "synthetic")
        patch.delenv("ECHIAS_HOSPITAL_ID", raising=False)
        pilot.load().verify_loaded()
        yield


@pytest.fixture
def clients():
    with ExitStack() as stack:
        services = [stack.enter_context(TestClient(service, base_url="https://localhost", headers={"x-echias": "1"}))
                    for service in (app, hospital_app, scanner.app)]
        yield services
        services[0].post("/auth/logout")
        services[1].post("/logout")


def hospital_login(client, hospital):
    password = json.loads((pilot.ENROLLMENT / f"{hospital}.json").read_text())["password"]
    response = client.post("/login", json={"account": hospital, "password": password})
    assert response.status_code == 200


def start(clients, decision="approved"):
    doctor, hospital, _ = clients
    assert doctor.post("/auth/login", json={"account": "DR90044", "hospital": "HFR9004"}).status_code == 200
    profile = doctor.get("/doctor/profile").json()
    assert (profile["doctor"], profile["hospital"]) == ("Kiran Rao", "SIM Ernakulam Hospital")
    response = doctor.post("/cases", json={"scenario": "accident", "justification": "Synthetic collision case"})
    assert response.status_code == 201 and response.json()["status"] == "pending"
    case = response.json()["id"]
    path = "/cases/" + case + "/identity"
    assert doctor.post(path).status_code == 403
    assert hospital.get("/profile").status_code == 401
    hospital_login(hospital, "HFR9005")
    assert all(row["id"] != case for row in hospital.get("/queue").json())
    assert hospital.post("/queue/" + case, json={"decision": "approved"}).status_code == 404
    hospital_login(hospital, "HFR9004")
    assert hospital.get("/profile").json() == {"hospital": "SIM Ernakulam Hospital"}
    row, = [r for r in hospital.get("/queue").json() if r["id"] == case]
    assert row["doctor_name"] == "Kiran Rao" and "patient" not in row
    assert hospital.post("/queue/" + case, json={"decision": decision}).status_code == 200
    return case, path


def scan(device, pairing, sample, finger="left_index"):
    return device.post("/scan", json={"pairing": pairing, "patient": sample, "finger": finger})


def test_registry_and_enrollments(clients):
    doctor, hospital, device = clients
    with connect("registry") as db:
        for table, n in (("patients", 10), ("scan_indices", 10), ("biometrics", 20), ("abha_profiles", 10),
                         ("hpr_profiles", 10), ("hfr_profiles", 3), ("affiliations", 10)):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (n,)
            assert db.execute("SELECT has_table_privilege(%s,'INSERT,UPDATE,DELETE,TRUNCATE')",
                              (table,)).fetchone() == (False,)
        for account, site in db.execute("SELECT doctor,hospital FROM affiliations"):
            assert doctor.post("/auth/login", json={"account": account, "hospital": site}).status_code == 200
        for site, name in db.execute("SELECT id,name FROM hospitals"):
            hospital_login(hospital, site)
            assert hospital.get("/profile").json() == {"hospital": name}
        for index, patient, finger in db.execute("SELECT scan_index,patient,finger FROM scan_indices "
                                                "JOIN biometrics USING(patient)"):
            assert scanner.vector_match(index, finger, "normal") == scanner.Capture("matched", patient, finger)
    with connect() as db:
        assert db.execute("SELECT has_table_privilege('provider_documents','INSERT,UPDATE,DELETE')").fetchone() == (False,)
        assert db.execute("SELECT count(*) FROM accounts WHERE role='doctor' "
                          "AND password_hash IS NULL AND otp_secret IS NULL").fetchone() == (10,)
    samples = device.get("/samples").json()
    assert len(samples) == 10 and [s["index"] for s in samples if s["name"] == "Aditi Das"] == [114, 154]
    assert device.get("/card/114").json() == {"reference": "ABHA900114", "dob": "1952-05-05"}
    assert device.get("/card/154").json() == {"reference": "ABHA900154", "dob": "1966-01-21"}
    assert device.get("/card/1").status_code == device.get("/fixture/1/left_index").status_code == 404
    for client in (doctor, hospital):
        assert client.get("/samples").status_code == 404


def test_wrong_hospital_and_rejection(clients):
    doctor, _, _ = clients
    for account, site in (("DR90044", "HFR9005"), ("DR10001", "HFR002")):
        assert doctor.post("/auth/login", json={"account": account, "hospital": site}).status_code == 401
    case, path = start(clients, decision="rejected")
    assert doctor.post(path).status_code == 403
    assert doctor.get("/cases/" + case).json()["status"] == "rejected"


@pytest.mark.parametrize("sample,method", [(114, "dob"), (154, "second_finger"), (114, "hospital")])
def test_namesakes_and_approval(clients, sample, method):
    doctor, hospital, device = clients
    case, path = start(clients)
    pairing = doctor.post(path).json()["pairing"]
    assert scan(device, pairing, 1).json()["outcome"] == "no_reference"
    assert scan(device, pairing, sample).json()["status"] == "corroborate"
    other = 154 if sample == 114 else 114
    if method == "dob":
        assert doctor.post(path + "/dob", json={"dob": "1966-01-21"}).json()["outcome"] == "mismatch"
        png = device.get("/fixture/114/left_index").content
        result = device.post("/upload", json={"pairing": pairing, "png": base64.b64encode(png).decode()})
        assert result.json()["status"] == "corroborate"
        assert doctor.post(path + "/dob", json={"dob": "1952-05-05"}).is_success
    elif method == "second_finger":
        assert scan(device, pairing, other, "right_index").json()["outcome"] == "mismatch"
        assert scan(device, pairing, sample).json()["status"] == "corroborate"
        assert scan(device, pairing, sample, "right_index").json()["status"] == "verified"
    else:
        assert doctor.post(path + "/hospital").is_success
        body = {"reference": "ABHA900114", "record_checked": True}
        assert hospital.post("/checks/" + case, json=body).json()["status"] == "verified"
    assert doctor.get(path).json() == {"status": "verified", "method": method}
    assert scan(device, pairing, sample).status_code == 404
    with connect() as db:
        visits = db.execute("""SELECT d.context_id,d.hospital,d.local_patient_ref
            FROM cases c JOIN provider_documents d ON c.patient=d.patient
            WHERE c.id=%s ORDER BY d.context_id""", (case,)).fetchall()
        first = 566 if sample == 114 else 766
        assert [v[0] for v in visits] == [f"SIM-C{i:07d}" for i in range(first, first+5)]
        assert {v[1:] for v in visits} == {(f"HFR900{h}", f"HIP{h}-P000{sample}") for h in (4, 5)}
        events = [row[0] for row in db.execute("SELECT action FROM events WHERE case_id=%s ORDER BY id", (case,))]
        assert events.index("hospital_approved") < events.index("capture_requested") < events.index("identity_verified")
    assert doctor.post(f"/cases/{case}/close").is_success
    assert doctor.get(path).status_code == 403
