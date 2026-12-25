"""Encounter generation and reconciliation with the original V3 histories."""
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json

from patient_generation.pilot.dataset import COHORT, encode, read_pilot
from providers.pilot import load_pilot
from .histories import Consultation, history
from .registry import age, require


def patients(tables, profiles, grouped):
    pilot = read_pilot()
    original = {v.context_id: v for v in load_pilot().visits}
    sites = {h["hospital_id"]: h for h in tables["hospitals"]}
    staff = {d["doctor_id"]: d for d in tables["doctors"]}
    demographics = {p["ABHANumber"]: p for p in profiles["abha"]}
    for person in tables["patients"]:
        key = person["kit_patient_id"]
        a = demographics[person["abha_number"]]
        require(person["name"] == a["name"] and person["birth_date"] ==
                "-".join(a[k] for k in ("yearOfBirth", "monthOfBirth", "dayOfBirth")), "ABHA mismatch")
        patient = dict(person, gender={"M": "male", "F": "female"}[a["gender"]])
        visits = grouped[person["patient_id"]]
        case = pilot[key] if key in pilot else history(patient, visits)
        rows = []
        for visit, event in zip(visits, case["visits"], strict=True):
            context = visit["context_id"]
            doctor, hospital = staff[visit["doctor_id"]], sites[visit["hospital_id"]]
            if key in pilot:
                ref = original[context]
                require(ref.patient_id == patient["patient_id"] and ref.file == visit["planned_file"] and
                        ref.doctor_id == visit["doctor_id"] and ref.hospital_id == visit["hospital_id"] and
                        event["source_v2"]["context_id"] == context, "Pilot join failed")
                raw = (COHORT / ref.file).read_bytes()
                require(sha256(raw).hexdigest() == ref.sha256, "V3 changed")
                bundle = json.loads(raw)
            else:
                require(event["context_id"] == context and event["date"] == visit["visit_date"], "Wrong visit")
                bundle = Consultation(event, patient, hospital, doctor, visit).build()
                raw = encode(bundle)
            require(age(patient["birth_date"], visit["visit_date"]) == event["age_years"], "Age mismatch")
            recorded = bundle["timestamp"]
            row = {k: v for k, v in visit.items() if k not in ("planned_document_id", "planned_file", "document_status")}
            row.update(document_id=visit["planned_document_id"], file=visit["planned_file"],
                       sha256=sha256(raw).hexdigest(), recorded_at=recorded,
                       available_at=(datetime.fromisoformat(recorded) + timedelta(minutes=15)).isoformat(),
                       version=bundle["meta"]["versionId"], visit_kind=event["visit_kind"],
                       source="V3" if key in pilot else "V4")
            for e in bundle["entry"]:
                r = e["resource"]
                if r["resourceType"] in ("Patient", "Practitioner", "Organization", "Encounter", "Composition"):
                    row[r["resourceType"].lower() + "_uuid"] = r["id"]
            rows.append((row, raw))
        yield patient, case, rows


def references(node):
    if isinstance(node, list):
        for child in node:
            yield from references(child)
    elif isinstance(node, dict):
        if "reference" in node:
            yield node["reference"]
        for child in node.values():
            yield from references(child)


def check_bundle(bundle, row, patient, doctor, hospital, event):
    """Independent graph, owner, event and subject checks beyond R4 validation."""
    entries = bundle["entry"]
    resources = {e["fullUrl"]: e["resource"] for e in entries}
    require(len(entries) == len(resources) and all(u == "urn:uuid:" + r["id"] for u, r in resources.items()),
            "Duplicate or invalid fullUrl")
    pending, seen = [entries[0]["fullUrl"]], set()
    while pending:
        url = pending.pop()
        if url not in seen:
            require(url in resources, "Unresolved document reference")
            seen.add(url)
            pending.extend(references(resources[url]))
    require(seen == resources.keys(), "Orphan resource")
    note = entries[0]["resource"]
    require(note["resourceType"] == "Composition" and note["status"] == "final" and
            note["date"] == bundle["timestamp"] == row["recorded_at"] and
            note["title"] == event["title"] and "HTEST" in {c["code"] for c in bundle["meta"]["security"]},
            "Document context mismatch")
    subject = resources[note["subject"]["reference"]]
    author = resources[note["author"][0]["reference"]]
    owner = resources[note["custodian"]["reference"]]
    encounter = resources[note["encounter"]["reference"]]
    require([r["resourceType"] for r in (subject, author, owner, encounter)] ==
            ["Patient", "Practitioner", "Organization", "Encounter"], "Invalid graph roles")
    require(subject["birthDate"] == patient["birth_date"] and subject["gender"] == patient["gender"] and
            subject["name"][0]["text"] == patient["name"] and
            [i["value"] for i in subject["identifier"]] == [patient["abha_number"], row["local_patient_ref"]]
            and row["patient_id"] == patient["patient_id"], "Patient mismatch")
    require(owner["identifier"][0]["value"] == hospital["facility_id"] and
            author["identifier"][0]["value"] == doctor["hpid"] and row["hip_id"] == hospital["hip_id"]
            and row["hospital_id"] == hospital["hospital_id"] and row["doctor_id"] == doctor["doctor_id"]
            and encounter["participant"][0]["individual"]["reference"] == note["author"][0]["reference"]
            and encounter["serviceProvider"] == note["custodian"], "Invalid provider or author")
    require(encounter["identifier"][0]["value"] == row["context_id"] == bundle["id"] and
            bundle["identifier"]["value"] == row["document_id"] and
            row["file"] == f"providers/{row['hip_id'].lower()}/data/Bundle-{bundle['id']}.json" and
            encounter["period"] == {"start": row["start"], "end": row["recorded_at"]} and
            row["visit_date"] == row["start"][:10] and row["start"] < row["recorded_at"] <= row["available_at"],
            "Encounter, ownership or time mismatch")
    actual = {}
    clinical = 0
    for r in resources.values():
        for field in ("subject", "patient", "encounter"):
            if field in r:
                target = note["encounter" if field == "encounter" else "subject"]
                require(r[field]["reference"] == target["reference"], "Cross-patient or encounter reference")
        if r["resourceType"] in ("Patient", "Practitioner", "Organization", "Encounter", "Composition"):
            continue
        if "component" in r:
            for part in r["component"]:
                actual[part["id"]] = part
                clinical += 1
        else:
            actual[r["identifier"][0]["value"]] = r
            clinical += 1
    require(len(actual) == clinical == len(event["history_updates"]) + len(event["observations"]),
            "Missing or duplicate evidence")
    for f in event["history_updates"]:
        r = actual[f["fact_id"]]
        require(f["recorded_on"] == row["visit_date"] and
                (f["event_date"] or "") <= f.get("discharge_date", f["recorded_on"]) <= f["recorded_on"],
                "Future clinical event")
        if f["kind"] in ("medication", "order"):
            require(r["status"] == f["status"], "Medication state mismatch")
        if f["status"] == "unknown":
            require("dataAbsentReason" in r and "valueString" not in r, "Unknown asserted as known")
    for m in event["observations"]:
        r = actual[m["observation_id"]]
        quantity = r.get("valueQuantity", {})
        require((quantity.get("value", r.get("valueString")), quantity.get("unit")) == (m["value"], m["unit"]),
                "Measurement mismatch")
        if m["source"] != "visit":
            require("effectiveDateTime" not in r and "performer" not in r, "Fabricated outside test context")
    return seen
