"""Project synthetic FHIR resources into the approved emergency categories."""
from datetime import datetime, timedelta, timezone
from math import isfinite

SNOMED = "http://snomed.info/sct"
CRITICAL_DEMO_CODES = {"195967001", "38341003", "44054006", "59621000", "77386006"}
RECENT_DAYS = 90


def objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def codings(concept):
    if not isinstance(concept, dict):
        return []
    return [
        {key: value[:200] for key, value in coding.items()
         if key in ("system", "code", "display") and isinstance(value, str)}
        for coding in objects(concept.get("coding"))
        if isinstance(coding.get("system"), str) and isinstance(coding.get("code"), str)
    ]


def includes(codings_list, system, values):
    return any(item["system"] == system and item["code"] in values for item in codings_list)


def evidence(resource, now):
    kind = resource.get("resourceType")
    coded = codings(resource.get("code"))
    if kind == "AllergyIntolerance" and coded:
        return "allergies", {
            "code": coded, "clinical_status": codings(resource.get("clinicalStatus")),
            "verification_status": codings(resource.get("verificationStatus")),
            "criticality": resource.get("criticality") if resource.get("criticality") in ("low", "high", "unable-to-assess") else None,
        }
    if kind in ("MedicationRequest", "MedicationStatement") and resource.get("status") == "active":
        medication = codings(resource.get("medicationCodeableConcept"))
        if medication:
            return "active_medications", {
                "code": medication, "status": "active",
                "routes": [code for dose in objects(resource.get("dosageInstruction")) for code in codings(dose.get("route"))],
            }
    if kind == "Condition" and includes(coded, SNOMED, CRITICAL_DEMO_CODES):
        return "critical_conditions", {"code": coded, "clinical_status": codings(resource.get("clinicalStatus"))}
    if kind == "Observation" and coded and resource.get("status") in ("final", "amended", "corrected"):
        try:
            when = datetime.fromisoformat(resource["effectiveDateTime"].replace("Z", "+00:00"))
            if when.tzinfo is None or not now - timedelta(days=RECENT_DAYS) <= when <= now:
                return None
        except (AttributeError, KeyError, OverflowError, ValueError):
            return None
        quantity = resource.get("valueQuantity")
        if isinstance(quantity, dict):
            value, unit = quantity.get("value"), quantity.get("unit")
            if type(value) in (int, float) and abs(value) <= 1_000_000 and isfinite(value) and isinstance(unit, str):
                return "recent_findings", {"code": coded, "observed_at": when.isoformat(), "value": value, "unit": unit[:40]}
    return None


def source_evidence(source, categories, now=None):
    now = now if now is not None else datetime.now(timezone.utc)
    result = {key: source.get(key) for key in ("hip_id", "status", "source_file", "metadata_status")}
    result["evidence"] = {category: [] for category in categories}
    bundle = source.get("records")
    if source.get("status") != "success" or not isinstance(bundle, dict):
        return result
    result["document_id"] = bundle["id"]
    for entry in objects(bundle.get("entry")):
        resource = entry.get("resource")
        if not isinstance(resource, dict) or not isinstance(resource.get("id"), str):
            continue
        item = evidence(resource, now)
        if item and item[0] in result["evidence"]:
            category, fields = item
            result["evidence"][category].append({
                "resource_type": resource["resourceType"], "resource_id": resource["id"], **fields,
            })
    return result
