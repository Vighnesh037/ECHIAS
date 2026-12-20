"""Import a synthetic Synthea FHIR R4 export into provider-owned study documents."""
import json
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.sax.saxutils import escape

from clinical.evidence import (
    MEDICATION_UNITS, OBSERVATION_UNITS, PATIENT_ID_SYSTEM, codings, fhir_id,
    normalize_date, objects, reference, safe_quantity, version,
)

MAPPING_VERSION = 3
SYNTHEA_SOURCE_SYSTEM = "https://github.com/synthetichealth/synthea"
FIRST_PATIENT = 101
MAX_EVENTS_PER_TYPE = 12
ACUTE_ENCOUNTERS = ("EMER", "IMP", "ACUTE", "ICU")
ALLERGY_VERIFICATION = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
DATE_FIELD = {
    "AllergyIntolerance": "recordedDate", "Condition": "recordedDate",
    "MedicationRequest": "authoredOn", "MedicationStatement": "dateAsserted",
    "Observation": "effectiveDateTime",
}
RESOURCE_LABELS = {
    "AllergyIntolerance": "Allergies", "Condition": "Conditions",
    "MedicationRequest": "Medication orders", "MedicationStatement": "Medication statements",
    "Observation": "Observations",
}
MEDICATION_STATUSES = {
    "MedicationRequest": ("active", "on-hold", "cancelled", "completed", "entered-in-error", "stopped", "draft", "unknown"),
    "MedicationStatement": ("active", "completed", "entered-in-error", "intended", "stopped", "on-hold", "unknown", "not-taken"),
}
MEDICATION_INTENTS = ("proposal", "plan", "order", "original-order", "reflex-order", "filler-order", "instance-order", "option")
OBSERVATION_STATUSES = ("registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown")


def entry_aliases(entry):
    resource = entry["resource"]
    return {value for value in (entry.get("fullUrl"), f"{resource['resourceType']}/{resource['id']}",
                                f"urn:uuid:{resource['id']}") if isinstance(value, str) and value}


def load_patients(export_directory):
    patients = {}
    for path in sorted(export_directory.glob("*.json")):
        try:
            bundle = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Cannot read Synthea JSON export {path.name}") from exc
        if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle" or not isinstance(bundle.get("entry", []), list):
            raise ValueError(f"Expected a Synthea FHIR Bundle in {path.name}")
        entries = [
            entry for entry in objects(bundle.get("entry"))
            if isinstance(entry.get("resource"), dict)
        ]
        anchors = [entry for entry in entries if entry["resource"].get("resourceType") == "Patient"]
        if not anchors:  # Synthea also exports hospital and practitioner Bundles.
            continue
        if len(anchors) != 1:
            raise ValueError(f"Expected exactly one patient in {path.name}")
        anchor = anchors[0]
        patient = anchor["resource"]
        source_id = patient.get("id")
        birth_date = normalize_date(patient.get("birthDate"))
        if not fhir_id(source_id) or not birth_date or len(birth_date) != 10 or source_id in patients:
            raise ValueError(f"Invalid or repeated patient identity in {path.name}")
        identifiers = objects(patient.get("identifier"))
        if not any(value.get("system") == SYNTHEA_SOURCE_SYSTEM and value.get("value") == source_id
                   for value in identifiers):
            raise ValueError(f"Patient in {path.name} lacks its Synthea source identifier")
        patients[source_id] = (anchor, entries)
    return patients


def concept(value):
    return {"coding": codings(value)}


def keep_concepts(fields, source, names):
    for name in names:
        if values := codings(source.get(name)):
            fields[name] = {"coding": values}


def authored_dosages(source):
    instructions = []
    for entry in objects(source):
        dosage = {}
        keep_concepts(dosage, entry, ("route",))
        amounts = []
        for dose in objects(entry.get("doseAndRate")):
            quantity = dose.get("doseQuantity")
            if safe_quantity(quantity, MEDICATION_UNITS, positive=True):
                amounts.append({"doseQuantity": {key: quantity[key] for key in ("value", "code", "system")}})
        if amounts:
            dosage["doseAndRate"] = amounts
        if dosage:
            instructions.append(dosage)
    return instructions


def clinical_fields(resource):
    """Keep interoperable coded fields and omit raw exports, narrative, and identifiers."""
    kind = resource["resourceType"]
    fields = {"resourceType": kind}
    if date := normalize_date(resource.get(DATE_FIELD[kind])):
        fields[DATE_FIELD[kind]] = date
    if kind in MEDICATION_STATUSES:
        status = resource.get("status")
        medication = codings(resource.get("medicationCodeableConcept"))
        if status not in MEDICATION_STATUSES[kind] or not medication:
            return []
        fields.update(status=status, medicationCodeableConcept={"coding": medication})
        if kind == "MedicationRequest":
            intent = resource.get("intent")
            if intent not in MEDICATION_INTENTS:
                return []
            fields["intent"] = intent
        dosage = "dosageInstruction" if kind == "MedicationRequest" else "dosage"
        if instructions := authored_dosages(resource.get(dosage)):
            fields[dosage] = instructions
        return [("", fields)]
    if kind != "Observation":
        if not codings(resource.get("code")):
            return []
        fields["code"] = concept(resource["code"])
        keep_concepts(fields, resource, ("clinicalStatus", "verificationStatus"))
        if kind == "AllergyIntolerance":
            entered_in_error = any(
                code["system"] == ALLERGY_VERIFICATION and code["code"] == "entered-in-error"
                for code in codings(fields.get("verificationStatus"))
            )
            if entered_in_error:
                fields.pop("clinicalStatus", None)
            elif "clinicalStatus" not in fields:
                return []
            if resource.get("criticality") in ("low", "high", "unable-to-assess"):
                fields["criticality"] = resource["criticality"]
        if kind == "Condition" and (onset := normalize_date(resource.get("onsetDateTime"))):
            fields["onsetDateTime"] = onset
        return [("", fields)]
    observed = normalize_date(resource.get("effectiveDateTime"), day_allowed=False)
    status = resource.get("status")
    if not observed or status not in OBSERVATION_STATUSES:
        return []
    categories = [{"coding": codes} for item in objects(resource.get("category")) if (codes := codings(item))]
    if categories:
        fields["category"] = categories
    fields.update(status=status, effectiveDateTime=observed)
    if not codings(resource.get("code")):
        return []
    fields["code"] = concept(resource["code"])
    for index, sample in enumerate([resource, *objects(resource.get("component"))]):
        quantity = sample.get("valueQuantity")
        if codings(sample.get("code")) and (value := safe_quantity(quantity, OBSERVATION_UNITS)):
            measured = {**value, "system": quantity["system"], "code": quantity["code"]}
            if index == 0:
                fields["valueQuantity"] = measured
            else:
                fields.setdefault("component", []).append({"code": concept(sample["code"]), "valueQuantity": measured})
    return [("", fields)] if "valueQuantity" in fields or "component" in fields else []


def instant(value):
    return datetime.fromisoformat(value if len(value) > 10 else value + "T00:00:00+00:00").astimezone(timezone.utc)


def fragment(anchor, entries):
    aliases = entry_aliases(anchor)
    encounters = {}
    for entry in entries:
        encounter = entry["resource"]
        if (encounter.get("resourceType") == "Encounter" and fhir_id(encounter.get("id"))
                and reference(encounter.get("subject")) in aliases):
            encounters.update({alias: encounter for alias in entry_aliases(entry)})

    dated_encounters = [
        instant(start) for encounter in encounters.values()
        if isinstance(encounter.get("period"), dict) and (start := normalize_date(encounter["period"].get("start")))
    ]
    fallback = max(dated_encounters, default=instant(anchor["resource"]["birthDate"]))

    ownership = defaultdict(dict)
    assigned = set()
    for entry in entries:
        resource = entry["resource"]
        kind = resource.get("resourceType")
        if not isinstance(kind, str) or kind not in DATE_FIELD or not fhir_id(resource.get("id")):
            continue
        patient_field = "patient" if kind == "AllergyIntolerance" else "subject"
        if reference(resource.get(patient_field)) not in aliases:
            continue
        if kind == "Observation":
            encounter = encounters.get(reference(resource.get("encounter")), {})
            code = encounter.get("class")
            hip = 4 if isinstance(code, dict) and code.get("code") in ACUTE_ENCOUNTERS else 3
        else:
            hip = 2 if kind in MEDICATION_STATUSES else 1
        for part, fields in clinical_fields(resource):
            recorded = fields.get(DATE_FIELD[kind]) or fields.get("onsetDateTime")
            event_time = instant(recorded) if recorded else fallback
            key = (kind, resource["id"], part)
            if key in assigned:
                raise ValueError("Duplicate clinical resource ID in Synthea patient export")
            assigned.add(key)
            ownership[hip][key] = (event_time, fields, version(resource))

    # Every registry identity has an anchor at the primary HIP. The other HIPs
    # only own a document if they hold eligible evidence for that patient.
    ownership.setdefault(1, {})
    return fallback, ownership


def concept_label(value):
    coding = value["coding"][0]
    return coding.get("display") or coding["code"]


def clinical_summary(resource):
    """Summarize only the coded fields retained in the synthetic document."""
    kind = resource["resourceType"]
    concept_field = "medicationCodeableConcept" if kind in MEDICATION_STATUSES else "code"
    parts = [concept_label(resource[concept_field])]
    for key in ("status", "intent", "criticality"):
        if key in resource:
            parts.append(f"{key} {resource[key]}")
    for key, label in (("clinicalStatus", "clinical status"), ("verificationStatus", "verification status")):
        if key in resource:
            parts.append(f"{label} {concept_label(resource[key])}")
    if onset := resource.get("onsetDateTime"):
        parts.append(f"onset {onset}")
    if date := resource.get(DATE_FIELD[kind]):
        parts.append(date)
    if quantity := resource.get("valueQuantity"):
        parts.append(f"{quantity['value']} {quantity['unit']}")
    for component in resource.get("component", []):
        quantity = component["valueQuantity"]
        parts.append(f"{concept_label(component['code'])} {quantity['value']} {quantity['unit']}")
    for instruction in resource.get("dosageInstruction", resource.get("dosage", [])):
        if route := instruction.get("route"):
            parts.append(concept_label(route))
        for dose in instruction.get("doseAndRate", []):
            quantity = dose["doseQuantity"]
            parts.append(f"{quantity['value']} {quantity['code']}")
    return ", ".join(parts)


def build_document(anchor, hip, number, fallback, events, seed):
    bundle_id = f"SYN-P{number}-HIP{hip}-OPConsultRecord-01"
    source = anchor["resource"]
    namespace = uuid5(NAMESPACE_URL, f"https://echias.example/synthea-r4/{MAPPING_VERSION}/{seed}/{source['id']}/{hip}")

    def uid(key):
        return str(uuid5(namespace, key))

    def ref(resource_id):
        return {"reference": f"urn:uuid:{resource_id}"}

    def entry(resource, summary):
        label = f"Synthetic {resource['resourceType']} for P{number} at HIP-{hip}. {summary}"
        narrative = {"status": "generated", "div": f'<div xmlns="http://www.w3.org/1999/xhtml">{escape(label)}</div>'}
        return {"fullUrl": ref(resource["id"])["reference"], "resource": {**resource, "text": narrative}}

    patient = {
        "resourceType": "Patient", "id": uid("patient"),
        "identifier": [{"system": PATIENT_ID_SYSTEM, "value": f"00-0000-0000-{number:04d}"}],
        "name": [{"text": f"Synthea research patient P{number}"}], "birthDate": source["birthDate"],
    }
    if source.get("gender") in ("male", "female", "other", "unknown"):
        patient["gender"] = source["gender"]
    provider = {"resourceType": "Organization", "id": uid("organization"), "name": f"HIP-{hip} synthetic provider"}
    clinical_entries, sections = [], []
    newest = None
    for kind in DATE_FIELD:
        rows = [(when, source_id, part, fields, source_version)
                for (resource_type, source_id, part), (when, fields, source_version) in events.items()
                if resource_type == kind]
        rows.sort(key=lambda row: row[:3], reverse=True)
        refs = []
        for when, source_id, part, fields, source_version in rows[:MAX_EVENTS_PER_TYPE]:
            resource_id = uid(f"{kind}/{source_id}/{part}")
            metadata = {"source": f"urn:echias:synthea:r4:{kind}:{source_id}"}
            if source_version:
                metadata["versionId"] = source_version
            binding = "patient" if kind == "AllergyIntolerance" else "subject"
            clinical = {**fields, "id": resource_id, "meta": metadata, binding: ref(patient["id"])}
            clinical_entries.append(entry(clinical, clinical_summary(clinical)))
            refs.append(ref(resource_id))
            newest = when if newest is None else max(when, newest)
        if refs:
            sections.append({"title": RESOURCE_LABELS[kind], "entry": refs})
    timestamp = (newest or fallback).isoformat(timespec="seconds")
    composition = {
        "resourceType": "Composition", "id": uid("composition"), "status": "final",
        "type": {"text": "Synthetic FHIR research extract"}, "title": "Scoped synthetic clinical document",
        "date": timestamp, "subject": ref(patient["id"]), "author": [ref(provider["id"])],
        "custodian": ref(provider["id"]),
    }
    if sections:
        composition["section"] = sections
    contents = ", ".join(section["title"] for section in sections) or "Patient registration only"
    entries = [
        entry(composition, f"{composition['title']}, {timestamp}. {contents}."),
        entry(patient, f"{patient['name'][0]['text']}, born {patient['birthDate']}."),
        entry(provider, provider["name"]),
    ]
    return {
        "resourceType": "Bundle", "id": bundle_id, "type": "document", "timestamp": timestamp,
        "identifier": {"system": "https://echias.example/bundles", "value": bundle_id},
        "meta": {
            "source": f"urn:echias:synthea-import:v{MAPPING_VERSION}",
            "security": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ActReason", "code": "HTEST"}],
        },
        "entry": [*entries, *clinical_entries],
    }


def import_population(export_directory: Path, *, seed: int, population: int):
    """Return deterministic provider documents and the pseudonymous identity registry."""
    if not 0 < population <= 9900:
        raise ValueError("Population must fit the synthetic patient identifier range")
    patients = load_patients(Path(export_directory))
    if len(patients) < population:
        raise ValueError(f"Synthea exported only {len(patients)} patient Bundles, expected {population}")
    ranked = sorted(patients, key=lambda key: (sha256(f"{seed}:{key}".encode()).digest(), key))
    records, registry = [], {}
    for number, source_id in enumerate(ranked[:population], start=FIRST_PATIENT):
        anchor, entries = patients[source_id]
        registry[str(number)] = {"birth_date": anchor["resource"]["birthDate"]}
        fallback, ownership = fragment(anchor, entries)
        records.extend((hip, build_document(anchor, hip, number, fallback, events, seed))
                       for hip, events in sorted(ownership.items()))
    return records, registry
