import json
from datetime import datetime, timezone
from shutil import copytree
from time import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from clinical.evidence import source_evidence, validate_provider_evidence
from emergency_tokens import provision_key, sign_provider_token
from providers.app import create_app
from providers.config import data_directory

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)


def load_bundle(patient, hip):
    document = f"SYN-P{patient}-HIP{hip}-OPConsultRecord-01"
    path = data_directory(hip) / f"Bundle-{document}.json"
    return json.loads(path.read_text(encoding="utf-8-sig"))


def resource(bundle, kind):
    return next(entry["resource"] for entry in bundle["entry"] if entry["resource"]["resourceType"] == kind)


def project(bundle, hip, patient, categories, now=NOW):
    return source_evidence({
        "hip_id": f"HIP-{hip}", "status": "success", "source_file": f"Bundle-{bundle['id']}.json",
        "metadata_status": "verified", "records": bundle,
    }, categories, now, patient_key=f"P{patient}")


@pytest.mark.parametrize(("hip", "value"), [(1, 5), (2, 10)])
def test_dose_and_provenance_preserve_only_safe_fields(hip, value):
    bundle = load_bundle(2, hip)
    medication = resource(bundle, "MedicationRequest")
    medication["meta"].update({"versionId": "v2", "lastUpdated": "2026-09-29T10:00:00Z"})
    result = project(bundle, hip, 2, ["active_medications"])
    row = next(item for item in result["evidence"]["active_medications"] if item["resource_type"] == "MedicationRequest")
    assert row["resource_id"] == medication["id"]
    assert row["resource_version"] == "v2"
    assert row["resource_last_updated"] == "2026-09-29T10:00:00+00:00"
    assert row["recency"] == "recent"
    assert row["doses"] == [{"value": value, "unit": "mg", "basis": "synthetic_text"}]
    assert result["document_version"] == bundle["meta"]["versionId"]
    assert result["document_timestamp"] == bundle["timestamp"]
    assert "DOSE DIFFERS" not in json.dumps(result)
    assert set(result["category_states"]) == {"active_medications"}


def test_structured_dose_takes_precedence_and_route_conflict_is_indicated():
    bundle = load_bundle(3, 1)
    instructions = resource(bundle, "MedicationRequest")["dosageInstruction"]
    instructions[0]["doseAndRate"] = [{"doseQuantity": {
        "value": 3, "system": "http://unitsofmeasure.org", "code": "{puff}", "unit": "puffs",
    }}]
    result = project(bundle, 1, 3, ["active_medications"])
    order = next(row for row in result["evidence"]["active_medications"] if row["resource_type"] == "MedicationRequest")
    assert order["doses"] == [{"value": 3, "unit": "puff", "basis": "structured"}]
    assert order["dosage_route_conflict"] is True
    assert "when wheezing" not in json.dumps(result)


def test_mismatched_resource_is_quarantined_without_exposing_unapproved_evidence():
    bundle = load_bundle(1, 1)
    resource(bundle, "AllergyIntolerance")["patient"]["reference"] = "Patient/another-patient"
    result = project(bundle, 1, 1, ["allergies"])
    assert result["evidence"] == {"allergies": []}
    assert result["category_states"] == {"allergies": {"state": "quarantined", "quarantined": 1}}
    assert "another-patient" not in json.dumps(result)
    assert "metformin" not in json.dumps(result).lower()
    assert project(load_bundle(5, 1), 1, 5, ["allergies"])["category_states"]["allergies"] == {
        "state": "empty", "quarantined": 0,
    }


def test_unlinked_resource_is_quarantined_without_discarding_valid_evidence():
    bundle = load_bundle(1, 1)
    original = resource(bundle, "AllergyIntolerance")
    copied_id = str(uuid4())
    bundle["entry"].append({
        "fullUrl": f"urn:uuid:{copied_id}", "resource": {**original, "id": copied_id},
    })
    result = project(bundle, 1, 1, ["allergies"])
    assert [item["resource_id"] for item in result["evidence"]["allergies"]] == [original["id"]]
    assert result["category_states"]["allergies"] == {"state": "returned", "quarantined": 1}


@pytest.mark.parametrize("damage", ["missing_composition", "wrong_patient", "duplicate_patient", "wrong_type"])
def test_invalid_document_anchor_rejected(damage):
    bundle = load_bundle(1, 1)
    if damage == "missing_composition":
        bundle["entry"].pop(0)
    elif damage == "wrong_patient":
        resource(bundle, "Patient")["identifier"][0]["value"] = "00-0000-0000-0004"
    elif damage == "duplicate_patient":
        bundle["entry"].append(bundle["entry"][3])
    else:
        bundle["type"] = "collection"
    with pytest.raises(ValueError):
        project(bundle, 1, 1, ["allergies"])


def test_stale_findings_are_retained_and_unknown_future_findings_quarantined():
    bundle = load_bundle(1, 3)
    finding = resource(bundle, "Observation")
    finding["effectiveDateTime"] = "2025-05-01T10:00:00Z"
    result = project(bundle, 3, 1, ["recent_findings"])
    row = result["evidence"]["recent_findings"][0]
    assert row["recency"] == "stale"
    assert row["observed_at"] == "2025-05-01T10:00:00+00:00"
    row["recency"] = "recent"
    row["unit"] = "beats/minute"  # Historical provider response for UCUM /min.
    sanitized = validate_provider_evidence(result, "HIP-3", bundle["id"], ["recent_findings"])
    assert sanitized["evidence"]["recent_findings"][0]["recency"] == "stale"
    assert sanitized["evidence"]["recent_findings"][0]["unit"] == "per minute"
    finding["effectiveDateTime"] = "2099-05-01T10:00:00Z"
    result = project(bundle, 3, 1, ["recent_findings"])
    assert result["category_states"]["recent_findings"]["state"] == "quarantined"


@pytest.mark.parametrize("invalid_json", [False, True])
def test_invalid_document_isolated_at_provider_boundary(monkeypatch, tmp_path, invalid_json):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR", raising=False)
    provision_key()
    directory = tmp_path / "data"
    copytree(data_directory(1), directory)
    bundle = load_bundle(1, 1)
    resource(bundle, "Patient")["identifier"][0]["value"] = "00-0000-0000-0004"
    (directory / f"Bundle-{bundle['id']}.json").write_text(
        "{{invalid" if invalid_json else json.dumps(bundle), encoding="utf-8",
    )

    def retrieve(client, patient):
        document = f"SYN-P{patient}-HIP1-OPConsultRecord-01"
        case = {
            "case_id": str(uuid4()), "requester_id": "clinician", "patient_key": f"P{patient}",
            "facility_id": "facility", "purpose": "emergency_care", "categories": ["allergies"],
        }
        grant = sign_provider_token(case, "HIP-1", document, int(time()) + 30)
        return client.get(f"/emergency-records/{document}", headers={"Authorization": f"Bearer {grant}"})

    with TestClient(create_app(1, directory)) as client:
        response = retrieve(client, 1)
        assert response.status_code == 422
        assert response.json() == {"detail": "Provider document failed scoped validation"}
        assert retrieve(client, 2).status_code == 200
