"""Reconcile every exported bundle with the frozen V2 visits and V3 clinical sources."""
import csv
import json
import shutil
from collections import Counter
from hashlib import sha256
from html import unescape

import pytest

from clinical.validate_dataset import profile_errors
from government.registry.cohort import SOURCE
from patient_generation.pilot import dataset


def table(name):
    with (SOURCE / name).open(encoding="utf-8", newline="") as rows:
        return list(csv.DictReader(rows))


@pytest.fixture(scope="module")
def files():
    return dataset.build_cohort()


def test_export_contains_every_planned_document_once(files):
    visits = table("ECHIAS_Pilot_Visits.csv")
    planned = {v["planned_file"] for v in visits}
    assert len(planned) == len(visits) == len({v["context_id"] for v in visits}) == 50
    assert Counter(v["hip_id"] for v in visits) == {"HIP3": 15, "HIP4": 25, "HIP5": 10}
    assert Counter(Counter(v["patient_id"] for v in visits).values()) == {5: 10}
    assert files.keys() == planned | {"manifest.json"}
    assert len(dataset.verify(dataset.COHORT, files)) == 50
    for path in dataset.RECORDS.rglob("Bundle-*.json"):
        assert path.read_bytes() == files[path.relative_to(dataset.RECORDS).as_posix()]


def test_index_matches_the_frozen_clinical_and_registry_sources(files):
    manifest = json.loads(files["manifest.json"])
    assert manifest["synthetic"] is True and manifest["dataset"] == "echias-kit-42-v2"
    assert manifest["history_source"] == "ECHIAS_Clinical_History_v3"
    cases = dataset.read_pilot()
    planned = {row["context_id"]: row for row in table("ECHIAS_Pilot_Visits.csv")}
    roles = Counter()
    for person in manifest["patients"]:
        case = cases.pop(person["kit_patient_id"])
        assert person["abha_number"] == case["patient"]["ABHANumber"]
        assert len(person["documents"]) == 5
        for doc, event in zip(person["documents"], case["visits"], strict=True):
            row = planned.pop(doc["context_id"])
            assert row == event["source_v2"]
            for field in ("visit_kind", "suggested_document", "clinician_role"):
                assert doc[field] == event[field]
            roles[doc["clinician_role"]] += 1
            assert doc["profile"] == "OPConsultRecord"
            assert doc["file"] == row["planned_file"] and doc["hip_id"] == row["hip_id"]
            assert doc["facility_id"] == row["facilityId"] and doc["hpid"] == row["hprIdNumber"]
            assert doc["date"] == row["visit_date"]
            assert doc["sha256"] == sha256(files[doc["file"]]).hexdigest()
    assert not cases and not planned
    assert roles == {"reviewing_specialist": 25, "consulting_specialist": 25}


def test_reject_edits_to_source_and_extra_histories(tmp_path):
    shutil.copytree(dataset.ROOT / "histories", tmp_path / "histories")
    for name in ("case.json", "source_hashes.json", "queries.json"):
        shutil.copyfile(dataset.ROOT / name, tmp_path / name)
    assert len(dataset.read_pilot(tmp_path)) == 10
    (tmp_path / "queries.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="checksum mismatch"):
        dataset.read_pilot(tmp_path)
    (tmp_path / "histories" / "extra.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="unexpected V3"):
        dataset.read_pilot(tmp_path)


def references(item):
    if isinstance(item, list):
        for element in item:
            yield from references(element)
    elif isinstance(item, dict):
        if "reference" in item:
            yield item["reference"]
        for value in item.values():
            yield from references(value)


def reachable_resources(bundle):
    entries = bundle["entry"]
    resources = {entry["fullUrl"]: entry["resource"] for entry in entries}
    assert len(resources) == len(entries)
    # Starting at the Composition catches orphan cycles as well as dangling references.
    pending, seen = [entries[0]["fullUrl"]], set()
    while pending:
        url = pending.pop()
        if url not in seen:
            assert url in resources, (bundle["id"], url)
            seen.add(url)
            pending.extend(references(resources[url]))
    assert seen == resources.keys(), bundle["id"]
    return resources


def test_identity_and_reference_graph_per_visit(files):
    patients = {p["patient_id"]: p for p in table("abha.csv")}
    hospitals = {f["facility_id"]: f["facilityName"] for f in table("hfr.csv")}
    urls = set()
    for visit in table("ECHIAS_Pilot_Visits.csv"):
        bundle = json.loads(files[visit["planned_file"]])
        assert not profile_errors(bundle, visit["context_id"], require_consultation=True)
        assert bundle["identifier"]["value"] == visit["planned_document_id"]
        assert bundle["timestamp"][:10] == visit["visit_date"]
        assert "HTEST" in {c["code"] for c in bundle["meta"]["security"]}
        resources = reachable_resources(bundle)
        assert urls.isdisjoint(resources)
        urls.update(resources)
        note = bundle["entry"][0]["resource"]
        assert note["resourceType"] == "Composition" and note["date"] == bundle["timestamp"]
        person = resources[note["subject"]["reference"]]
        assert sum(r["resourceType"] == "Patient" for r in resources.values()) == 1
        assert person["resourceType"] == "Patient"
        assert person["name"][0]["text"] == visit["synthetic_patient"]
        assert person["birthDate"] == visit["dob"]
        assert person["gender"] == {"F": "female", "M": "male"}[patients[visit["patient_id"]]["gender"]]
        assert {i["type"]["coding"][0]["code"]: i["value"] for i in person["identifier"]} == {
            "ABHA": visit["ABHANumber"], "MR": visit["local_patient_ref"]}
        practitioner = resources[note["author"][0]["reference"]]
        organization = resources[note["custodian"]["reference"]]
        assert practitioner["identifier"][0]["value"] == visit["hprIdNumber"]
        assert practitioner["name"][0]["text"] == visit["synthetic_doctor"]
        assert organization["identifier"][0]["value"] == visit["facilityId"]
        assert organization["name"] == hospitals[visit["facility_id"]]
        encounter = resources[note["encounter"]["reference"]]
        assert encounter["identifier"][0]["value"] == visit["context_id"]
        assert encounter["participant"][0]["individual"]["reference"] == note["author"][0]["reference"]
        assert encounter["serviceProvider"]["reference"] == note["custodian"]["reference"]
        for resource in resources.values():
            for field in ("subject", "patient"):
                if field in resource:
                    assert resource[field]["reference"] == note["subject"]["reference"]
            if "encounter" in resource:
                assert resource["encounter"]["reference"] == note["encounter"]["reference"]


def test_clinical_evidence_stays_in_its_own_visit(files):
    paths = [dataset.ROOT / "case.json", *(dataset.ROOT / "histories").glob("SIM-P*.json")]
    visits = {r["context_id"]: r for r in table("ECHIAS_Pilot_Visits.csv")}
    measurements, facts = set(), set()
    assert len(paths) == 10
    for path in paths:
        case = json.loads(path.read_bytes())
        for event in case["visits"]:
            row = visits.pop(event["source_v2"]["context_id"])
            assert row == event["source_v2"] and row["patient_id"] == case["patient"]["patient_id"]
            bundle = json.loads(files[row["planned_file"]])
            assert bundle["entry"][0]["resource"]["title"] == event["title"]
            summary = unescape(bundle["entry"][0]["resource"]["text"]["div"])
            for field in ("reason", "assessment", "follow_up_or_disposition"):
                assert event[field] in summary
            assert case["retrospective_summary"] not in summary
            expected = [o["observation_id"] for o in event["observations"]]
            expected.extend(f["fact_id"] for f in event["history_updates"])
            actual = []
            for entry in bundle["entry"]:
                r = entry["resource"]
                if r["resourceType"] in {"Patient", "Practitioner", "Organization", "Composition", "Encounter"}:
                    continue
                if "component" in r:
                    actual.extend(part["id"] for part in r["component"])
                else:
                    actual.append(r["identifier"][0]["value"])
            assert Counter(actual) == Counter(expected), row["context_id"]
            measurements.update(o["observation_id"] for o in event["observations"])
            facts.update(f["fact_id"] for f in event["history_updates"])
    assert not visits
    assert len(measurements) == 224 and len(facts) == 126


def test_preserve_measurements_and_provenance(files):
    counts = Counter()
    for case in dataset.read_pilot().values():
        for event in case["visits"]:
            bundle = json.loads(files[event["source_v2"]["planned_file"]])
            actual = {}
            for entry in bundle["entry"]:
                r = entry["resource"]
                if r["resourceType"] != "Observation" or "encounter" not in r:
                    continue
                if "component" in r:
                    assert len(r["component"]) == 2
                    for part in r["component"]:
                        actual[part["id"]] = part, r
                else:
                    actual[r["identifier"][0]["value"]] = r, r
            for item in event["observations"]:
                value, resource = actual.pop(item["observation_id"])
                counts[item["source"]] += 1
                if item["unit"] is None:
                    assert value["valueString"] == item["value"]
                    counts["qualitative"] += 1
                else:
                    quantity = value["valueQuantity"]
                    assert (quantity["value"], quantity["unit"]) == (item["value"], item["unit"])
                if item["source"] == "visit":
                    assert resource["effectiveDateTime"] == event["source_v2"]["visit_date"]
                    assert resource["performer"] == bundle["entry"][0]["resource"]["author"]
                else:
                    assert "performer" not in resource and "effectiveDateTime" not in resource
                    assert "performing site unknown" in resource["note"][0]["text"]
            assert not actual
    assert counts == {"visit": 154, "reviewed_result": 10, "external_report": 60, "qualitative": 21}


def test_preserve_evidence_and_uncertainty(files):
    for case in dataset.read_pilot().values():
        for event in case["visits"]:
            bundle = json.loads(files[event["source_v2"]["planned_file"]])
            resources = [entry["resource"] for entry in bundle["entry"]]
            assert all(r["resourceType"] not in {"MedicationRequest", "ServiceRequest", "DiagnosticReport"}
                       for r in resources)
            by_id = {identifier["value"]: r for r in resources[1:] for identifier in r.get("identifier", [])
                     if identifier["system"].endswith("/history")}
            for fact in event["history_updates"]:
                r = by_id[fact["fact_id"]]
                kind, status, event_date = fact["kind"], fact["status"], fact["event_date"]
                note = r["note"][0]["text"]
                for value in (fact["label"], fact["detail"], fact["recorded_on"], status.replace("_", " "),
                              fact["evidence"].replace("_", " "), event_date or ""):
                    assert value in note
                if kind == "medication":
                    assert r["resourceType"] == "MedicationStatement" and r["status"] == status
                    assert r["medicationCodeableConcept"]["text"] == fact["label"] and "dosage" not in r
                    if event_date:
                        assert r["effectivePeriod"] == {"start" if status == "active" else "end": event_date}
                elif kind == "procedure" and status != "proposed":
                    assert r["resourceType"] == "Procedure"
                    assert r["status"] == ("in-progress" if status == "ongoing" else "completed")
                elif kind == "condition":
                    assert r["resourceType"] == "Condition" and r["code"]["text"] == fact["label"]
                    if status in {"treated", "under_surveillance"}:
                        assert "clinicalStatus" not in r
                    if status == "provisional":
                        assert r["verificationStatus"]["coding"][0]["code"] == "provisional"
                elif kind == "allergy":
                    assert r["resourceType"] == "AllergyIntolerance"
                    assert r["verificationStatus"]["coding"][0]["code"] == "unconfirmed"
                    assert ("asserter" in r) == (fact["evidence"] == "patient_report")
                else:
                    assert r["resourceType"] == "Observation"
                    if status == "unknown":
                        assert r["dataAbsentReason"]["coding"][0]["code"] == "unknown" and "valueString" not in r
                    elif kind == "blood_group":
                        assert r["valueString"] == f"{fact['ABO']} {fact['RhD']}"
                    else:
                        assert fact["detail"] in r["valueString"]
                    if kind == "admission":
                        assert r["effectivePeriod"] == {"start": event_date, "end": fact["discharge_date"]}


@pytest.mark.parametrize("query", json.loads((dataset.ROOT / "queries.json").read_bytes()), ids=lambda q: q["case_id"])
def test_latest_in_scope(files, query):
    # Resolve the V3 grouping keys by evidence ID. Take membership and dates from the actual documents.
    source = dataset.read_pilot()[query["patient_id"]]
    groups = {f["fact_id"]: (f["kind"], f["label"]) for v in source["visits"] for f in v["history_updates"]}
    patients = json.loads(files["manifest.json"])["patients"]
    patient, = [p for p in patients if p["kit_patient_id"] == query["patient_id"]]
    latest = {}
    for doc in sorted(patient["documents"], key=lambda d: d["date"]):
        if query["hip_filter"] is not None and doc["hip_id"] not in query["hip_filter"]:
            continue
        entries = json.loads(files[doc["file"]])["entry"]
        if entries[0]["resource"]["date"][:10] > query["as_of"]:
            continue
        for entry in entries[1:]:
            for identifier in entry["resource"].get("identifier", []):
                if identifier["system"].endswith("/history"):
                    key = identifier["value"]
                    latest[groups[key]] = key
    assert set(query["expect_latest"]) <= set(latest.values())
    assert set(query["exclude_from_latest"]).isdisjoint(latest.values())


def test_validation_covers_this_inventory(files):
    report = json.loads((dataset.ROOT / "cohort-validation-6.5.0.json").read_bytes())
    digest = sha256()
    for name in sorted(files):
        if name.startswith("providers/"):
            digest.update(f"{name} {sha256(files[name]).hexdigest()}\n".encode())
    assert report["datasets"] == [{"name": "cohort", "documents": 50, "inventory_sha256": digest.hexdigest()}]
    assert not report["schema_or_declaration_errors"]
    result = report["hl7_validation"]
    assert result["implementation_guide"] == "ndhm.in#6.5.0"
    assert report["unique_documents"] == result["documents"] == 50 and not result["has_errors"]
