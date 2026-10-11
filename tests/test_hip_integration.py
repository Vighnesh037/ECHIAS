
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_echias_health():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_unknown_hip_is_not_found():
    response = client.get("/api/v1/hips/UNKNOWN/health")

    assert response.status_code in (404, 503)


def test_unknown_patient_is_not_found():
    response = client.get("/fhir/Patient/UNKNOWN")

    assert response.status_code == 404



def test_invalid_resource_type_route_not_implemented_yet():
    response = client.get(
        "/fhir/InvalidResource?patient=SYN001"
    )

    assert response.status_code == 404

