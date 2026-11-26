import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from main import app, discover_routes
from providers.app import create_app
from providers.config import data_directory


IDENTITY = "00-0000-0000-0101"
BIRTH_DATE = "1988-01-15"
CLINICIAN_HEADERS = {"Authorization": "Bearer fixture-clinician"}
ADMIN_HEADERS = {"Authorization": "Bearer fixture-admin"}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def isolated_dataset(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHIAS_DATASET_ROOT", str(tmp_path))
    monkeypatch.setenv("ECHIAS_CLINICIAN_1_TOKEN", "fixture-clinician")
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path / "state"))
    links = []
    for hip in (1, 2, 3):
        directory = data_directory(hip, tmp_path)
        inventory = []
        if hip in (1, 3):
            prior = f"SYN-P5-HIP{hip}-OPConsultRecord-01"
            new = f"SYN-P101-HIP{hip}-OPConsultRecord-01"
            body = (data_directory(hip) / f"Bundle-{prior}.json").read_text(encoding="utf-8-sig")
            body = body.replace(prior, new).replace("00-0000-0000-0005", IDENTITY)
            write_json(directory / f"Bundle-{new}.json", json.loads(body))
            inventory.append(new)
            links.append({"hip_id": f"HIP-{hip}", "document_id": new})
        write_json(directory / "documents.json", inventory)
    write_json(tmp_path / "care_contexts.json", {"schema_version": 1, "patients": {"P101": links}})
    write_json(tmp_path / "patient_registry.json", {
        "schema_version": 1, "patients": {"101": {"birth_date": BIRTH_DATE}},
    })
    return tmp_path


def test_care_contexts_registry_and_case_share_the_selected_dataset(isolated_dataset):
    key, paths = asyncio.run(discover_routes("p101"))
    assert key == "P101"
    assert set(paths) == {"HIP-1", "HIP-3"}
    with TestClient(app, headers=CLINICIAN_HEADERS) as client:
        assert client.get("/").json()["simulation_auth_required"] is True
        identity = {"identifier": IDENTITY, "birth_date": BIRTH_DATE}
        result = client.post("/identity/candidates", json=identity)
        assert result.json() == {"status": "candidate_found", "candidates": [
            {"patient_key": "P101", "birth_date_corroborated": True},
        ]}
        case = client.post("/emergency-cases", json={
            **identity, "reason": "Check the external synthetic patient", "categories": ["allergies"],
        })
        assert case.status_code == 201
        assert case.json()["patient_key"] == "P101"
        result = client.post("/identity/candidates", json={"identifier": "00-0000-0000-0005"})
        assert result.json()["status"] == "no_match"


def test_invalid_or_missing_external_registry_fails_closed(isolated_dataset):
    registry = isolated_dataset / "patient_registry.json"
    registry.unlink()
    with TestClient(app, headers=CLINICIAN_HEADERS) as client:
        request = {"identifier": IDENTITY, "birth_date": BIRTH_DATE}
        assert client.post("/identity/candidates", json=request).status_code == 503
        write_json(registry, {"schema_version": 1, "patients": {"101": {"birth_date": "bad date"}}})
        assert client.post("/identity/candidates", json=request).status_code == 503


def test_external_hip_admin_is_required_and_fault_state_is_local(isolated_dataset, monkeypatch):
    monkeypatch.delenv("ECHIAS_TEST_ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")
    with TestClient(create_app(1)) as first, TestClient(create_app(2)) as second:
        assert first.get("/health").json()["loaded_patient_bundles"] == 1
        assert second.get("/health").json()["loaded_patient_bundles"] == 0
        assert first.get("/patients/P101/records").status_code == 200
        assert second.get("/patients/P101/records").status_code == 404
        assert first.get("/patients/P5/records").status_code == 404
        assert first.post("/simulation/outage/true", headers=ADMIN_HEADERS).status_code == 401

        monkeypatch.setenv("ECHIAS_TEST_ADMIN_TOKEN", "fixture-admin")
        assert first.get("/simulation", headers=CLINICIAN_HEADERS).status_code == 401
        assert first.post("/simulation/outage/true", headers=CLINICIAN_HEADERS).status_code == 401
        assert first.post("/simulation/outage/true", headers=ADMIN_HEADERS).status_code == 200
        assert first.get("/simulation", headers=ADMIN_HEADERS).json()["outage_enabled"] is True
        assert second.get("/simulation", headers=ADMIN_HEADERS).json()["outage_enabled"] is False
        assert first.get("/patients/P101/records").status_code == 503
