"""Build the opt-in Module 1 fault overlay and its offline answer key."""
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5

STALE_OBSERVATION_DATE = "2023-01-01T10:00:00+00:00"
STALE_DOCUMENT = "SYN-P3-HIP3-OPConsultRecord-01"
INVALID_DOCUMENT = "SYN-P4-HIP1-OPConsultRecord-01"


def stale_observation(bundle):
    observation = next(entry["resource"] for entry in bundle["entry"]
                       if entry["resource"]["resourceType"] == "Observation")
    observation["effectiveDateTime"] = STALE_OBSERVATION_DATE
    return observation["id"]


def wrong_subject_allergy(bundle):
    original = next(entry for entry in bundle["entry"]
                    if entry["resource"]["resourceType"] == "AllergyIntolerance")
    invalid = deepcopy(original)
    resource_id = str(uuid5(NAMESPACE_URL, f"https://echias.example/{bundle['id']}/wrong-subject-allergy"))
    invalid["fullUrl"] = f"urn:uuid:{resource_id}"
    invalid["resource"]["id"] = resource_id
    invalid["resource"]["patient"] = {"reference": "Patient/synthetic-unlinked-subject"}
    for section in bundle["entry"][0]["resource"]["section"]:
        if any(ref["reference"] == original["fullUrl"] for ref in section.get("entry", [])):
            section["entry"].append({"reference": invalid["fullUrl"]})
            break
    else:
        raise ValueError("The fixture allergy is not linked from the document")
    bundle["entry"].append(invalid)
    return resource_id


def apply_faults(records):
    """Overlay only the labeled demo records; all other records retain their content."""
    faults = {STALE_DOCUMENT: stale_observation, INVALID_DOCUMENT: wrong_subject_allergy}
    altered = []
    resource_ids = {}
    for hip, original in records:
        document_id = original["id"]
        if document_id in faults:
            bundle = deepcopy(original)
            resource_ids[document_id] = faults[document_id](bundle)
            altered.append((hip, bundle))
        else:
            altered.append((hip, original))
    if resource_ids.keys() != faults.keys():
        raise ValueError("The fault overlay requires the P3 and P4 demo documents")

    scenarios = [
        {"id": "p1-related-allergy-and-order", "patient_key": "P1",
         "categories": ["allergies", "active_medications"],
         "expected": {"alert": "allergy_medication_review"}},
        {"id": "p1-patient-name-variant", "patient_key": "P1", "hips": ["HIP-1", "HIP-2"],
         "expected": {"matching_patient_identifier": True, "different_recorded_names": True}},
        {"id": "p2-different-recorded-doses", "patient_key": "P2",
         "categories": ["active_medications"], "expected": {"alert": "medication_dose_disagreement"}},
        {"id": "p2-repeated-condition", "patient_key": "P2", "categories": ["critical_conditions"],
         "expected": {"group": "duplicate", "hips": ["HIP-1", "HIP-2"]}},
        {"id": "p3-repeated-allergy", "patient_key": "P3", "categories": ["allergies"],
         "expected": {"group": "duplicate", "hips": ["HIP-1", "HIP-2"]}},
        {"id": "p3-route-disagreement", "patient_key": "P3", "categories": ["active_medications"],
         "expected": {"alert": "medication_route_disagreement"}},
        {"id": "p3-stale-finding", "patient_key": "P3", "categories": ["recent_findings"],
         "expected": {"hip_id": "HIP-3", "resource_id": resource_ids[STALE_DOCUMENT], "recency": "stale"}},
        {"id": "p4-conflicting-allergy-records", "patient_key": "P4", "categories": ["allergies"],
         "expected": {"alert": "allergy_status_disagreement"}},
        {"id": "p4-wrong-subject-resource", "patient_key": "P4", "categories": ["allergies"],
         "expected": {"hip_id": "HIP-1", "category_state": "returned", "quarantined": 1,
                      "withheld_resource_id": resource_ids[INVALID_DOCUMENT]}},
        {"id": "p5-empty-allergy-coverage", "patient_key": "P5", "categories": ["allergies"],
         "expected": {"status": "no_evidence", "clinical_absence_inferred": False}},
        {"id": "p4-one-hip-offline", "patient_key": "P4", "categories": ["allergies"],
         "control": {"hip_id": "HIP-1", "method": "POST", "path": "/simulation/outage/true",
                     "reset_path": "/simulation/outage/false"},
         "expected": {"status": "partial", "available_hips": ["HIP-2", "HIP-3", "HIP-4"]}},
        {"id": "p4-one-hip-timeout", "patient_key": "P4", "categories": ["allergies"],
         "control": {"hip_id": "HIP-2", "method": "POST", "path": "/simulation/latency/6500",
                     "reset_path": "/simulation/latency/0"},
         "expected": {"status": "partial", "timed_out_hip": "HIP-2"}},
    ]
    return altered, {"schema_version": 1, "controls": {"authorization": "test-admin bearer"},
                     "scenarios": scenarios}
