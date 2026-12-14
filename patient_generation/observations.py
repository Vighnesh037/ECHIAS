"""Build the vital-sign documents used by the HIP-3 and HIP-4 simulators."""
from uuid import NAMESPACE_URL, uuid5


def build_observation(patient_number, hospital, patient):
    bundle_id = f"SYN-P{patient_number}-HIP{hospital}-OPConsultRecord-01"
    timestamp = f"2026-10-{patient_number + hospital:02d}T10:00:00+05:30"
    resources = ("Composition", "Patient", "Organization", "Observation")
    ids = {kind: str(uuid5(NAMESPACE_URL, f"https://echias.example/{bundle_id}/{kind}")) for kind in resources}

    def ref(kind):
        return {"reference": "urn:uuid:" + ids[kind]}

    if hospital == 3:
        label, code, value, unit, symbol = "Heart rate", "8867-4", 70 + patient_number, "beats/minute", "/min"
    elif hospital == 4:
        label, code, value, unit, symbol = "Body temperature", "8310-5", 36 + patient_number / 10, "degrees Celsius", "Cel"
    else:
        raise ValueError(f"Unsupported vital-sign provider: {hospital}")

    consultation = "Synthetic outpatient consultation"
    composition = {
        "resourceType": "Composition", "status": "final", "type": {"text": consultation},
        "title": consultation, "date": timestamp, "subject": ref("Patient"),
        "author": [ref("Organization")], "custodian": ref("Organization"),
        "section": [{"title": "Vital signs", "entry": [ref("Observation")]}],
    }
    local_patient = {key: patient[key] for key in ("resourceType", "name", "identifier", "gender", "birthDate")}
    facility = {"resourceType": "Organization", "name": f"HIP{hospital} Synthetic Hospital"}
    observation = {
        "resourceType": "Observation", "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                  "code": "vital-signs", "display": "Vital Signs"}]}],
        "code": {"coding": [{"system": "http://loinc.org", "code": code, "display": label}]},
        "subject": ref("Patient"), "performer": [ref("Organization")], "effectiveDateTime": timestamp,
        "valueQuantity": {"value": value, "unit": unit, "system": "http://unitsofmeasure.org", "code": symbol},
    }
    entries = []
    for resource in (composition, local_patient, facility, observation):
        resource_id = ids[resource["resourceType"]]
        entries.append({"fullUrl": "urn:uuid:" + resource_id, "resource": {**resource, "id": resource_id}})
    return {
        "resourceType": "Bundle", "type": "document", "id": bundle_id,
        "identifier": {"system": "https://echias.example/bundles", "value": bundle_id},
        "timestamp": timestamp, "entry": entries,
    }
