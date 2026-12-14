"""Validate and project approved evidence from local synthetic R4 documents."""
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

Category = Literal["allergies", "active_medications", "critical_conditions", "recent_findings"]
CATEGORIES = frozenset(get_args(Category))
Recency = Literal["recent", "stale", "unknown"]

SNOMED = "http://snomed.info/sct"
UCUM = "http://unitsofmeasure.org"
CRITICAL_DEMO_CODES = {"195967001", "38341003", "44054006", "59621000", "77386006"}
RECENT_DAYS = 90
FHIR_ID = re.compile(r"[A-Za-z0-9.\-]{1,64}")
SYNTHETIC_PATIENT = re.compile(r"P([1-9][0-9]*)")
SYNTHETIC_DOSE = re.compile(r"^(\d{1,6}(?:\.\d{1,4})?) (mg|g|mL|puffs?) (orally|inhaled)(?= |$)")
CATEGORY_BY_TYPE = {
    "AllergyIntolerance": "allergies", "MedicationRequest": "active_medications",
    "MedicationStatement": "active_medications", "Condition": "critical_conditions",
    "Observation": "recent_findings",
}
PATIENT_ID_SYSTEM = "https://healthid.ndhm.gov.in"
MEDICATION_UNITS = {"mg": "mg", "g": "g", "mL": "mL", "puff": "puff", "puffs": "puff", "{puff}": "puff"}
OBSERVATION_UNITS = {"/min": "per minute", "Cel": "degrees Celsius", "mm[Hg]": "mmHg", "%": "%"}
PROJECTION_DATE = {
    "AllergyIntolerance": "recordedDate", "MedicationRequest": "authoredOn",
    "MedicationStatement": "dateAsserted", "Condition": "recordedDate", "Observation": "effectiveDateTime",
}


def objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def dictionary(value):
    return value if isinstance(value, dict) else {}


def codings(concept):
    return [
        {key: value[:200] for key, value in coding.items()
         if key in ("system", "code", "display") and isinstance(value, str)}
        for coding in objects(dictionary(concept).get("coding"))
        if all(isinstance(coding.get(field), str) and coding[field].strip() and len(coding[field]) <= 200
               for field in ("system", "code"))
    ]


def includes(codings_list, system, values):
    return any(item["system"] == system and item["code"] in values for item in codings_list)


def reference(value):
    candidate = dictionary(value).get("reference")
    return candidate if isinstance(candidate, str) else ""


def fhir_id(value):
    return isinstance(value, str) and FHIR_ID.fullmatch(value) is not None


def normalize_date(value, *, day_allowed=True):
    """Keep FHIR date precision and accept only complete days or zoned date-times."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        if len(value) == 10 and day_allowed:
            return date.fromisoformat(value).isoformat()
        if "T" in value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def recency(recorded_at, now):
    if recorded_at is None:
        return "unknown"
    if len(recorded_at) == 10:
        day = date.fromisoformat(recorded_at)
        if day > now.date():
            return "unknown"
        return "stale" if (now.date() - day).days > RECENT_DAYS else "recent"
    recorded = datetime.fromisoformat(recorded_at)
    if recorded > now:
        return "unknown"
    return "stale" if recorded < now - timedelta(days=RECENT_DAYS) else "recent"


def version(resource):
    value = dictionary(resource.get("meta")).get("versionId")
    return value if fhir_id(value) else None


def document_context(bundle, patient_key):
    """Check document structure and verify the synthetic patient anchor."""
    identifier = dictionary(bundle.get("identifier"))
    if (bundle.get("resourceType") != "Bundle" or bundle.get("type") != "document"
            or not fhir_id(bundle.get("id")) or not normalize_date(bundle.get("timestamp"), day_allowed=False)
            or not all(isinstance(identifier.get(key), str) and identifier[key].strip() for key in ("system", "value"))):
        raise ValueError("Invalid FHIR document envelope")
    entries = bundle.get("entry")
    if not isinstance(entries, list) or not entries:
        raise ValueError("FHIR document has no entries")
    composition = dictionary(dictionary(entries[0]).get("resource"))
    if (composition.get("resourceType") != "Composition" or not fhir_id(composition.get("id"))
            or not normalize_date(composition.get("date"))
            or composition.get("status") not in ("preliminary", "final", "amended")):
        raise ValueError("Invalid document Composition")
    patients = [entry for entry in objects(entries)
                if dictionary(entry.get("resource")).get("resourceType") == "Patient"]
    if len(patients) != 1:
        raise ValueError("Document must name exactly one patient")
    patient_entry = patients[0]
    patient = patient_entry["resource"]
    patient_match = SYNTHETIC_PATIENT.fullmatch(patient_key) if isinstance(patient_key, str) else None
    if not patient_match or not valid_entry(patient_entry) or not valid_entry(entries[0]):
        raise ValueError("Invalid synthetic patient anchor")
    wanted = f"00-0000-0000-{int(patient_match[1]):04d}"
    identifiers = [id_.get("value") for id_ in objects(patient.get("identifier"))
                   if id_.get("system") == PATIENT_ID_SYSTEM]
    patient_references = {patient_entry["fullUrl"], f"Patient/{patient['id']}"}
    url_counts = Counter(entry["fullUrl"] for entry in objects(entries) if isinstance(entry.get("fullUrl"), str))
    if (identifiers != [wanted] or reference(composition.get("subject")) not in patient_references
            or url_counts[patient_entry["fullUrl"]] != 1 or url_counts[entries[0]["fullUrl"]] != 1):
        raise ValueError("Document patient association does not match the scoped key")

    local_authors = set()
    for entry in objects(entries):
        resource = dictionary(entry.get("resource"))
        if (resource.get("resourceType") in ("Practitioner", "PractitionerRole", "Organization", "Device",
                                            "Patient", "RelatedPerson")
                and valid_entry(entry) and url_counts[entry["fullUrl"]] == 1):
            local_authors.update((entry["fullUrl"], f"{resource['resourceType']}/{resource['id']}"))
    authors = composition.get("author")
    if not isinstance(authors, list) or not authors or any(reference(author) not in local_authors for author in authors):
        raise ValueError("Document author is not linked locally")
    references = set()
    sections = objects(composition.get("section"))
    while sections:
        section = sections.pop()
        references.update(reference(item) for item in objects(section.get("entry")))
        sections.extend(objects(section.get("section")))
    return entries, patient_references, references, url_counts


def valid_entry(entry):
    resource = dictionary(entry.get("resource"))
    kind, resource_id = resource.get("resourceType"), resource.get("id")
    url = entry.get("fullUrl")
    if not isinstance(kind, str) or not fhir_id(resource_id) or not isinstance(url, str):
        return False
    if url == f"urn:uuid:{resource_id}":
        try:
            return str(UUID(resource_id)) == resource_id.lower()
        except ValueError:
            return False
    return bool(re.fullmatch(r"https?://[^\s?#]+", url)) and url.endswith(f"/{kind}/{resource_id}")


def safe_quantity(quantity, units, *, positive=False):
    amount, code = dictionary(quantity).get("value"), dictionary(quantity).get("code")
    if (type(amount) not in (int, float) or abs(amount) > 1_000_000 or not isfinite(amount)
            or (positive and amount <= 0) or not isinstance(code, str)
            or quantity.get("system") != UCUM or code not in units):
        return None
    return {"value": amount, "unit": units[code]}


def medication_amounts(instructions):
    amounts = []
    conflict = False
    for instruction in instructions:
        text = instruction.get("text")
        parsed = SYNTHETIC_DOSE.match(text) if isinstance(text, str) else None
        conflict |= bool(parsed and parsed[3] == "inhaled"
                         and includes(codings(instruction.get("route")), SNOMED, {"26643006"}))
        structured = []
        for dose in objects(instruction.get("doseAndRate")):
            numeric = safe_quantity(dose.get("doseQuantity"), MEDICATION_UNITS, positive=True)
            if numeric:
                structured.append({**numeric, "basis": "structured"})
        if structured:
            amounts.extend(structured)
        elif parsed and float(parsed[1]) > 0:
            amounts.append({"value": float(parsed[1]), "unit": MEDICATION_UNITS[parsed[2]], "basis": "synthetic_text"})
    return amounts, conflict


def evidence(resource, now):
    """Return eligible fields, None for excluded records, or raise to quarantine."""
    kind = resource["resourceType"]
    coded = codings(resource.get("code"))
    status = resource.get("status")
    if kind == "AllergyIntolerance":
        if not coded:
            raise ValueError("Allergy requires a source code")
        verified = codings(resource.get("verificationStatus"))
        if any(item["code"] == "entered-in-error" for item in verified):
            return None
        criticality = resource.get("criticality")
        if criticality is not None and criticality not in ("low", "high", "unable-to-assess"):
            raise ValueError("Invalid allergy criticality")
        return {"code": coded, "clinical_status": codings(resource.get("clinicalStatus")),
                "verification_status": verified, "criticality": criticality}
    if kind in ("MedicationRequest", "MedicationStatement"):
        if status in ("completed", "entered-in-error", "intended", "stopped", "on-hold",
                      "unknown", "not-taken", "cancelled", "draft"):
            return None
        medication = codings(resource.get("medicationCodeableConcept"))
        if status != "active" or not medication:
            raise ValueError("Invalid active medication evidence")
        key = "dosageInstruction" if kind == "MedicationRequest" else "dosage"
        instructions = objects(resource.get(key))
        amounts, conflict = medication_amounts(instructions)
        return {
            "code": medication, "status": "active",
            "routes": [code for dose in instructions for code in codings(dose.get("route"))],
            "doses": amounts, "dosage_route_conflict": conflict,
        }
    if kind == "Condition":
        if not coded:
            raise ValueError("Condition requires a source code")
        if not includes(coded, SNOMED, CRITICAL_DEMO_CODES):
            return None
        if any(item["code"] == "entered-in-error" for item in codings(resource.get("verificationStatus"))):
            return None
        return {"code": coded, "clinical_status": codings(resource.get("clinicalStatus"))}
    if status in ("registered", "preliminary", "cancelled", "entered-in-error", "unknown"):
        return None
    observed = normalize_date(resource.get("effectiveDateTime"), day_allowed=False)
    quantity = safe_quantity(resource.get("valueQuantity"), OBSERVATION_UNITS)
    if not coded or status not in ("final", "amended", "corrected") or not quantity or recency(observed, now) == "unknown":
        raise ValueError("Invalid scoped finding")
    return {"code": coded, "observed_at": observed, **quantity}


def evidence_rows(resource, now):
    """Project each panel component with the source observation's timing and status."""
    if resource["resourceType"] != "Observation" or "component" not in resource:
        fields = evidence(resource, now)
        return [fields] if fields is not None else []
    components = resource["component"]
    if not isinstance(components, list) or not components or not codings(resource.get("code")):
        raise ValueError("Invalid observation panel")
    samples = [resource] if "valueQuantity" in resource else []
    for item in components:
        if not isinstance(item, dict):
            raise ValueError("Invalid observation component")
        samples.append({**resource, "code": item.get("code"), "valueQuantity": item.get("valueQuantity")})
    return [fields for sample in samples if (fields := evidence(sample, now)) is not None]


def source_evidence(source, categories, now=None, *, patient_key):
    now = now if now is not None else datetime.now(timezone.utc)
    result = {key: source.get(key) for key in ("hip_id", "status", "source_file", "metadata_status")}
    result["evidence"] = {category: [] for category in categories}
    bundle = source.get("records")
    if source.get("status") != "success" or not isinstance(bundle, dict):
        return result
    entries, patient_refs, composition_refs, url_counts = document_context(bundle, patient_key)
    result.update(document_id=bundle["id"], document_version=version(bundle),
                  document_timestamp=normalize_date(bundle["timestamp"], day_allowed=False))
    quarantined = Counter()
    resource_ids = Counter()
    for entry in objects(entries):
        resource = dictionary(entry.get("resource"))
        kind, resource_id = resource.get("resourceType"), resource.get("id")
        if isinstance(kind, str) and isinstance(resource_id, str):
            resource_ids[kind, resource_id] += 1
    for entry in objects(entries):
        resource = dictionary(entry.get("resource"))
        kind = resource.get("resourceType")
        category = CATEGORY_BY_TYPE.get(kind) if isinstance(kind, str) else None
        if category not in result["evidence"]:
            continue
        try:
            rows = evidence_rows(resource, now)
            if not rows:
                continue
            subject_field = "patient" if kind == "AllergyIntolerance" else "subject"
            if (not valid_entry(entry) or url_counts[entry["fullUrl"]] != 1
                    or resource_ids[kind, resource["id"]] != 1
                    or reference(resource.get(subject_field)) not in patient_refs
                    or not ({entry["fullUrl"], f"{kind}/{resource['id']}"} & composition_refs)):
                raise ValueError("Resource is not safely linked to the document and patient")
        except ValueError:
            quarantined[category] += 1
            continue
        recorded = normalize_date(resource.get(PROJECTION_DATE[kind]))
        provenance = {
            "resource_type": kind, "resource_id": resource["id"], "resource_version": version(resource),
            "resource_last_updated": normalize_date(dictionary(resource.get("meta")).get("lastUpdated"), day_allowed=False),
            "recorded_at": recorded, "recency": recency(recorded, now),
        }
        result["evidence"][category].extend({**provenance, **fields} for fields in rows)
    result["category_states"] = {
        category: {"state": "returned" if rows else "quarantined" if quarantined[category] else "empty",
                   "quarantined": quarantined[category]}
        for category, rows in result["evidence"].items()
    }
    return result


def valid_date(value):
    normalized = normalize_date(value)
    if normalized is None:
        raise ValueError("Invalid provenance date")
    return normalized


SafeDate = Annotated[str, AfterValidator(valid_date)]
SafeId = Annotated[str, Field(pattern=r"^[A-Za-z0-9.\-]{1,64}$")]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Coding(WireModel):
    system: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=200)
    display: str | None = Field(default=None, max_length=200)


class EvidenceRecord(WireModel):
    resource_id: SafeId
    code: list[Coding] = Field(min_length=1)
    resource_version: SafeId | None = None
    resource_last_updated: SafeDate | None = None
    recorded_at: SafeDate | None = None
    recency: Recency = "unknown"


class AllergyEvidence(EvidenceRecord):
    resource_type: Literal["AllergyIntolerance"]
    clinical_status: list[Coding]
    verification_status: list[Coding]
    criticality: Literal["low", "high", "unable-to-assess"] | None


class Dose(WireModel):
    value: float = Field(gt=0, le=1_000_000)
    unit: Literal["mg", "g", "mL", "puff"]
    basis: Literal["structured", "synthetic_text"]


class MedicationEvidence(EvidenceRecord):
    resource_type: Literal["MedicationRequest", "MedicationStatement"]
    status: Literal["active"]
    routes: list[Coding]
    doses: list[Dose] = Field(default_factory=list)
    dosage_route_conflict: bool = False


class ConditionEvidence(EvidenceRecord):
    resource_type: Literal["Condition"]
    clinical_status: list[Coding]


class FindingEvidence(EvidenceRecord):
    resource_type: Literal["Observation"]
    observed_at: SafeDate
    value: float = Field(ge=-1_000_000, le=1_000_000)
    unit: str = Field(min_length=1, max_length=40)


class CategoryState(WireModel):
    state: Literal["returned", "empty", "quarantined"]
    quarantined: int = Field(ge=0)


class DocumentMetadata(WireModel):
    document_version: SafeId | None = None
    document_timestamp: SafeDate | None = None


WIRE_MODELS = {
    "allergies": AllergyEvidence,
    "active_medications": MedicationEvidence,
    "critical_conditions": ConditionEvidence,
    "recent_findings": FindingEvidence,
}


def validate_provider_evidence(body, hip_id, document_id, categories):
    expected = {
        "hip_id": hip_id, "status": "success", "source_file": f"Bundle-{document_id}.json",
        "metadata_status": "verified", "document_id": document_id,
    }
    if not isinstance(body, dict) or any(body.get(key) != value for key, value in expected.items()):
        raise ValueError("Provider evidence source does not match the request")
    fields = body.get("evidence")
    if not isinstance(fields, dict) or set(fields) != set(categories):
        raise ValueError("Provider included unrequested categories")
    states = body.get("category_states")
    if states is not None and (not isinstance(states, dict) or set(states) != set(categories)):
        raise ValueError("Provider category states do not match the request")
    validated = {}
    validated_states = {}
    now = datetime.now(timezone.utc)
    for category in categories:
        items = fields[category]
        if not isinstance(items, list):
            raise ValueError("Provider sent invalid evidence")
        validated[category] = []
        for item in items:
            record = WIRE_MODELS[category].model_validate(item).model_dump()
            if category == "recent_findings":
                if record["unit"] == "beats/minute":  # Earlier providers used this label for every UCUM /min.
                    record["unit"] = OBSERVATION_UNITS["/min"]
                observed = normalize_date(record["observed_at"], day_allowed=False)
                if observed is None or recency(observed, now) == "unknown" or record["unit"] not in OBSERVATION_UNITS.values():
                    raise ValueError("Invalid finding timestamp or unit")
                if record["recorded_at"] not in (None, observed):
                    raise ValueError("Finding timestamps disagree")
                record["recorded_at"] = observed
            if category == "critical_conditions" and not includes(record["code"], SNOMED, CRITICAL_DEMO_CODES):
                raise ValueError("Condition falls outside the synthetic emergency allowlist")
            record["recency"] = recency(record["recorded_at"], now)
            validated[category].append(record)
        count = CategoryState.model_validate(states[category]).quarantined if states is not None else 0
        state = "returned" if items else "quarantined" if count else "empty"
        if states is not None and states[category]["state"] != state:
            raise ValueError("Provider category state disagrees with evidence")
        validated_states[category] = {"state": state, "quarantined": count}
    provenance = DocumentMetadata(document_version=body.get("document_version"),
                                  document_timestamp=body.get("document_timestamp")).model_dump()
    return {**expected, **provenance, "evidence": validated, "category_states": validated_states}
