import pytest
from fastapi.testclient import TestClient

from providers.app import create_app
from providers.config import HIP_NUMBERS
from patient_generation.inventory import build_manifest


@pytest.fixture(params=HIP_NUMBERS)
def provider(request, monkeypatch):
    monkeypatch.setenv("ECHIAS_ENABLE_RAW_DEMO", "1")
    return create_app(request.param)


def test_fixture_manifest_is_reproducible():
    manifest = build_manifest()
    assert manifest == build_manifest()
    for hip, patients in manifest["providers"].items():
        expected = 5 if hip in ("HIP-1", "HIP-3") else 4
        assert len(patients) == expected
        assert len({patient["bundle_id"] for patient in patients.values()}) == expected
    for key in ("P1", "P2", "P3", "P4"):
        ids = {patients[key]["patient_id"] for patients in manifest["providers"].values()}
        assert len(ids) == 4


def test_provider_resolves_local_patient_id(provider):
    with TestClient(provider) as client:
        summary = client.get("/patients/P1").json()
        patient_id = summary["patient"]["id"]
        response = client.get(f"/patients/{patient_id}/records")
        assert response.status_code == 200
        assert response.json() == client.get("/patients/P1/records").json()

def test_sparse_patient_is_only_held_by_linked_providers(provider):
    with TestClient(provider) as client:
        health = client.get("/health").json()
        response = client.get("/patients/P5/records")
        linked = health["hip_id"] in ("HIP-1", "HIP-3")
        assert health["expected_patient_bundles"] == health["loaded_patient_bundles"] == (5 if linked else 4)
        assert response.status_code == (200 if linked else 404)
