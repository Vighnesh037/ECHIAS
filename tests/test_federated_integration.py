
import time

import httpx
import pytest

ECHIAS = "http://127.0.0.1:8000"

HIPS = {
    "HIP-1": "http://127.0.0.1:8001",
    "HIP-2": "http://127.0.0.1:8002",
}


def set_simulation(hip_url, *, outage=False, latency=0):
    """Configure a HIP's demo-only simulation controls."""
    response = httpx.post(
        f"{hip_url}/simulation/outage/{str(outage).lower()}",
        timeout=10,
    )
    response.raise_for_status()

    response = httpx.post(
        f"{hip_url}/simulation/latency/{latency}",
        timeout=10,
    )
    response.raise_for_status()


@pytest.fixture
def clean_hips():
    """Reset both HIPs before and after each test."""
    for url in HIPS.values():
        set_simulation(url)

    yield

    for url in HIPS.values():
        try:
            set_simulation(url)
        except httpx.HTTPError:
            pass


def get_sources(response):
    """Index source results by HIP ID."""
    return {
        item["hip_id"]: item
        for item in response.json()["sources"]
    }


def test_both_hips_return_records(clean_hips):
    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "complete"
    assert body["successful_sources"] == 2
    assert body["total_sources"] == 2

    sources = get_sources(response)

    assert sources["HIP-1"]["status"] == "success"
    assert sources["HIP-2"]["status"] == "success"

    for source in sources.values():
        assert source["records"]["resourceType"] == "Bundle"


@pytest.mark.parametrize("patient_key", ["P2", "P3", "P4"])
def test_other_patient_records(patient_key, clean_hips):
    response = httpx.get(
        f"{ECHIAS}/federated/patients/{patient_key}/records",
        timeout=10,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "complete"


def test_unknown_patient_is_not_clinical_absence(clean_hips):
    response = httpx.get(
        f"{ECHIAS}/federated/patients/UNKNOWN-PATIENT/records",
        timeout=10,
    )

    assert response.status_code == 503

    detail = response.json()["detail"]

    assert detail["clinical_absence_inferred"] is False
    assert all(
        source["status"] == "patient_not_found"
        for source in detail["sources"]
    )


def test_hip1_outage_preserves_hip2_data(clean_hips):
    set_simulation(HIPS["HIP-1"], outage=True)

    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "partial"
    assert body["clinical_absence_inferred"] is False

    sources = get_sources(response)

    assert sources["HIP-1"]["status"] == "unavailable"
    assert sources["HIP-1"]["records"] is None

    assert sources["HIP-2"]["status"] == "success"
    assert sources["HIP-2"]["records"]["resourceType"] == "Bundle"


def test_both_hips_unavailable(clean_hips):
    for url in HIPS.values():
        set_simulation(url, outage=True)

    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert response.status_code == 503

    detail = response.json()["detail"]

    assert detail["clinical_absence_inferred"] is False
    assert all(
        source["status"] == "unavailable"
        for source in detail["sources"]
    )


def test_service_recovers_after_outage(clean_hips):
    set_simulation(HIPS["HIP-1"], outage=True)

    first = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert first.status_code == 200
    assert first.json()["status"] == "partial"

    set_simulation(HIPS["HIP-1"], outage=False)

    second = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert second.status_code == 200
    assert second.json()["status"] == "complete"


def test_slow_hip_times_out_without_losing_other_result(clean_hips):
    # ECHIAS uses a five-second request timeout.
    set_simulation(HIPS["HIP-1"], latency=6000)

    started = time.monotonic()

    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=12,
    )

    elapsed = time.monotonic() - started

    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "partial"

    sources = get_sources(response)

    assert sources["HIP-1"]["status"] == "timeout"
    assert sources["HIP-1"]["records"] is None

    assert sources["HIP-2"]["status"] == "success"
    assert elapsed < 12


def test_successful_records_have_verified_source_provenance(clean_hips):
    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert response.status_code == 200

    sources = get_sources(response)
    assert set(sources) == {"HIP-1", "HIP-2"}

    for hip_id, source in sources.items():
        assert source["status"] == "success"
        assert source["metadata_status"] == "verified"
        assert source["source_file"] is not None

        # Actual filenames use HIP1/HIP2 without a hyphen.
        expected_filename_marker = hip_id.replace("-", "")
        assert expected_filename_marker in source["source_file"]

        assert source["records"]["resourceType"] == "Bundle"
