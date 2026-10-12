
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


from tests.testresponse import (
    HIP_A_SUCCESS,
    HIP_B_NO_RECORDS,
    HIP_C_UNAVAILABLE,
)


def test_hip_a_returns_records():
    assert HIP_A_SUCCESS["status"] == "success"
    assert len(HIP_A_SUCCESS["records"]) > 0


def test_hip_b_has_no_records_but_is_available():
    assert HIP_B_NO_RECORDS["status"] == "success"
    assert HIP_B_NO_RECORDS["records"] == []


def test_hip_c_is_unavailable():
    assert HIP_C_UNAVAILABLE["status"] == "unavailable"
    assert HIP_C_UNAVAILABLE["records"] == []
