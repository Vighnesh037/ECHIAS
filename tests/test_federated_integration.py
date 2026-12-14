
import json
import os
import time
from pathlib import Path

import httpx
import pytest

from providers.config import HIP_NUMBERS

def loopback_port(variable, default):
    return f"http://127.0.0.1:{int(os.getenv(variable, default))}"


ECHIAS = loopback_port("ECHIAS_TEST_API_PORT", 8000)
HIPS = {f"HIP-{n}": loopback_port(f"ECHIAS_TEST_HIP{n}_PORT", 8000 + n) for n in HIP_NUMBERS}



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
    """Reset all HIPs before and after each test."""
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


def test_all_hips_return_records(clean_hips):
    response = httpx.get(
        f"{ECHIAS}/federated/patients/P1/records",
        timeout=10,
    )

    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "complete"
    assert body["successful_sources"] == 4
    assert body["total_sources"] == 4

    sources = get_sources(response)

    assert sources["HIP-1"]["status"] == "success"
    assert sources["HIP-2"]["status"] == "success"

    for source in sources.values():
        assert source["records"]["resourceType"] == "Bundle"


MANIFEST = Path(__file__).resolve().parents[1] / "patient_generation" / "manifest.json"
CASES = json.loads(MANIFEST.read_text(encoding="utf-8"))["bundles"]


def assert_case_evidence(source, case):
    assert source["status"] == "success"
    assert source["source_file"] == case["file"]
    bundle = source["records"]
    assert bundle["id"] == case["bundle_id"]
    resources = [entry["resource"] for entry in bundle["entry"]]
    expected = case["expected_evidence"]
    if "allergy_code" in expected:
        codes = {coding["code"] for resource in resources if resource["resourceType"] == "AllergyIntolerance"
                 for coding in resource["code"]["coding"]}
        assert expected["allergy_code"] in codes
    if "medication_code" in expected:
        prescriptions = [r for r in resources if r["resourceType"] == "MedicationRequest"
                         and any(c["code"] == expected["medication_code"] for c in r["medicationCodeableConcept"]["coding"])]
        assert prescriptions
        if "dose_prefix" in expected:
            doses = [d for rx in prescriptions for d in rx["dosageInstruction"]
                     if d["text"].startswith(expected["dose_prefix"])]
            assert doses
            if "route_code" in expected:
                assert any(c["code"] == expected["route_code"] for d in doses for c in d["route"]["coding"])


@pytest.mark.parametrize("patient_key", ["P1", "P2", "P3", "P4"])
def test_patient_scenario(patient_key, clean_hips):
    response = httpx.get(f"{ECHIAS}/federated/patients/{patient_key}/records", timeout=10)
    assert response.status_code == 200
    assert response.json()["status"] == "complete"
    sources = get_sources(response)
    cases = [case for case in CASES if case["patient"] == patient_key]
    assert {case["hip"] for case in cases} == {"HIP1", "HIP2"}
    for case in cases:
        hip_id = case["hip"].replace("HIP", "HIP-")
        assert_case_evidence(sources[hip_id], case)


def test_unknown_patient_is_not_clinical_absence():
    response = httpx.get(
        f"{ECHIAS}/federated/patients/UNKNOWN-PATIENT/records",
        timeout=10,
    )

    assert response.status_code == 404

    detail = response.json()["detail"]

    assert detail["clinical_absence_inferred"] is False
    assert detail["status"] == "unknown_patient"
    assert detail["patient_key"] == "UNKNOWN-PATIENT"
    assert detail["sources"] == []


@pytest.mark.parametrize("hip3_outage", [False, True], ids=["complete", "partial"])
def test_sparse_patient_uses_only_linked_hips(hip3_outage, clean_hips):
    if hip3_outage:
        set_simulation(HIPS["HIP-3"], outage=True)

    response = httpx.get(f"{ECHIAS}/federated/patients/P5/records", timeout=10)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == ("partial" if hip3_outage else "complete")
    assert body["total_sources"] == 2
    assert body["successful_sources"] == (1 if hip3_outage else 2)
    assert body["clinical_absence_inferred"] is False

    sources = get_sources(response)
    assert set(sources) == {"HIP-1", "HIP-3"}
    for hip_id, source in sources.items():
        if hip_id == "HIP-3" and hip3_outage:
            assert source["status"] == "unavailable"
            assert source["records"] is None
        else:
            assert source["status"] == "success"
            bundle_id = source["records"]["id"]
            assert bundle_id == f"SYN-P5-{hip_id.replace('-', '')}-OPConsultRecord-01"
            assert source["source_file"] == f"Bundle-{bundle_id}.json"


def test_unlinked_hips_do_not_substitute_for_unavailable_linked_hips(clean_hips):
    for hip_id in ("HIP-1", "HIP-3"):
        set_simulation(HIPS[hip_id], outage=True)

    response = httpx.get(f"{ECHIAS}/federated/patients/P5/records", timeout=10)
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["clinical_absence_inferred"] is False
    assert {s["hip_id"]: s["status"] for s in detail["sources"]} == {
        "HIP-1": "unavailable", "HIP-3": "unavailable",
    }


def test_hip1_outage_preserves_hip2_data(clean_hips):
    set_simulation(HIPS["HIP-1"], outage=True)

    response = httpx.get(
        f"{ECHIAS}/federated/patients/P2/records",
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
    assert body["successful_sources"] == 3
    case = next(c for c in CASES if c["patient"] == "P2" and c["hip"] == "HIP2")
    assert_case_evidence(sources["HIP-2"], case)


def test_all_hips_unavailable(clean_hips):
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
    assert set(sources) == {"HIP-1", "HIP-2", "HIP-3", "HIP-4"}

    for hip_id, source in sources.items():
        assert source["status"] == "success"
        assert source["metadata_status"] == "verified"
        assert source["source_file"] is not None

        # Actual filenames use HIP1/HIP2 without a hyphen.
        expected_filename_marker = hip_id.replace("-", "")
        assert expected_filename_marker in source["source_file"]

        assert source["records"]["resourceType"] == "Bundle"
