from datetime import datetime, timezone

import pytest

from clinical.summary import clinical_summary
from clinical.evidence import source_evidence, validate_provider_evidence
from patient_generation.generate import bundles

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)
SCOPES = ["allergies", "active_medications", "critical_conditions"]


def fixture_sources(patient, categories):
    results = []
    for hip, bundle in bundles():
        if bundle["id"].split("-")[1] != patient:
            continue
        document_id = bundle["id"]
        hip_id = f"HIP-{hip}"
        source = {"hip_id": hip_id, "status": "success", "source_file": f"Bundle-{document_id}.json",
                  "metadata_status": "verified", "records": bundle}
        projected = source_evidence(source, categories, now=NOW, patient_key=patient)
        results.append(validate_provider_evidence(projected, hip_id, document_id, categories))
    return results


@pytest.mark.parametrize(("patient", "expected"), [
    ("P1", "allergy_medication_review"),
    ("P2", "medication_dose_disagreement"),
    ("P3", "medication_route_disagreement"),
    ("P4", "allergy_status_disagreement"),
])
def test_fixture_alerts_include_both_source_records(patient, expected):
    sources = fixture_sources(patient, SCOPES)
    summary = clinical_summary(sources, SCOPES, len(sources))
    assert {alert["kind"] for alert in summary["alerts"]} == {expected}
    provenance = summary["alerts"][0]["provenance"]
    assert {record["hip_id"] for record in provenance} == {"HIP-1", "HIP-2"}
    assert all(record["document_id"] and record["resource_id"] for record in provenance)


@pytest.mark.parametrize(("patient", "category", "label"), [
    ("P2", "critical_conditions", "Hypertensive disorder"),
    ("P3", "allergies", "Allergy to peanut"),
])
def test_duplicate_groups_keep_distinct_provenance(patient, category, label):
    sources = fixture_sources(patient, [category])
    group = next(g for g in clinical_summary(sources, [category], 4)["categories"][category]["groups"] if g["label"] == label)
    assert group["status"] == "duplicate"
    assert {ref["hip_id"] for ref in group["provenance"]} == {"HIP-1", "HIP-2"}
    assert len({ref["resource_id"] for ref in group["provenance"]}) == 2


def test_alerts_never_use_unapproved_categories():
    sources = fixture_sources("P1", ["allergies"])
    result = clinical_summary(sources, ["allergies"], 4)
    assert list(result["categories"]) == ["allergies"]
    assert not result["alerts"]


def test_pending_empty_offline_and_invalid_are_distinct():
    empty = fixture_sources("P5", ["allergies"])[0]
    for sources, expected in (
        ([empty], "pending"),
        ([empty, {"hip_id": "HIP-3", "status": "timeout"}], "unavailable"),
        ([empty, {"hip_id": "HIP-3", "status": "invalid_response"}], "invalid"),
        (fixture_sources("P5", ["allergies"]), "no_evidence"),
    ):
        category = clinical_summary(sources, ["allergies"], 2)["categories"]["allergies"]
        assert category["status"] == expected
        assert not category["groups"]
        assert "HIP-1" in category["empty_sources"]


def test_equal_doses_with_different_units_do_not_trigger_disagreement():
    sources = fixture_sources("P2", ["active_medications"])
    hip2 = next(source for source in sources if source["hip_id"] == "HIP-2")
    order = next(item for item in hip2["evidence"]["active_medications"]
                 if item["resource_type"] == "MedicationRequest")
    order["doses"] = [{"value": 0.005, "unit": "g", "basis": "structured"}]
    summary = clinical_summary(sources, ["active_medications"], len(sources))
    assert not summary["alerts"]
    assert all(group["status"] == "duplicate" for group in summary["categories"]["active_medications"]["groups"])
