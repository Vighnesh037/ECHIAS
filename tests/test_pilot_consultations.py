"""The V2 documents must be attributable independently of names and filenames."""
import csv
import json
from collections import Counter
from hashlib import sha256

import pytest

from clinical.validate_dataset import profile_errors
from government.registry.cohort import SOURCE
from patient_generation.pilot.dataset import RECORDS, ROOT, build, export, verify


def references(value):
    if isinstance(value, list):
        for item in value:
            yield from references(item)
    if isinstance(value, dict):
        if "reference" in value:
            yield value["reference"]
        for item in value.values():
            yield from references(item)


@pytest.fixture(scope="module")
def files():
    return build()


def test_matches_five_frozen_visits(files):
    verify(RECORDS, files)
    with (SOURCE / "ECHIAS_Pilot_Visits.csv").open(encoding="utf-8", newline="") as stream:
        visits = [r for r in csv.DictReader(stream) if r["patient_id"] == "SIM-P000114"]
    assert Counter(row["hip_id"] for row in visits) == {"HIP4": 3, "HIP5": 2}
    manifest = json.loads(files["manifest.json"])
    assert manifest["patient_id"] == "ABHA900114"
    assert [d["file"] for d in manifest["documents"]] == [v["planned_file"] for v in visits]
    urls = set()
    for visit, document in zip(visits, manifest["documents"], strict=True):
        data = files[visit["planned_file"]]
        assert sha256(data).hexdigest() == document["sha256"]
        bundle = json.loads(data)
        assert not profile_errors(bundle, visit["context_id"], require_consultation=True)
        assert bundle["identifier"]["value"] == visit["planned_document_id"]
        assert bundle["timestamp"][:10] == visit["visit_date"]
        assert "HTEST" in {code["code"] for code in bundle["meta"]["security"]}
        objects = {entry["fullUrl"]: entry["resource"] for entry in bundle["entry"]}
        assert len(objects) == len(bundle["entry"]) and urls.isdisjoint(objects)
        urls.update(objects)
        assert set(references(bundle)) == objects.keys() - {bundle["entry"][0]["fullUrl"]}
        note = bundle["entry"][0]["resource"]
        assert note["resourceType"] == "Composition" and note["date"] == bundle["timestamp"]
        patient = objects[note["subject"]["reference"]]
        assert patient["name"][0]["text"] == visit["synthetic_patient"]
        assert patient["birthDate"] == visit["dob"] and patient["gender"] == "female"
        assert {i["type"]["coding"][0]["code"]: i["value"] for i in patient["identifier"]} == {
            "ABHA": visit["ABHANumber"], "MR": visit["local_patient_ref"]}
        doctor = objects[note["author"][0]["reference"]]
        site = objects[note["custodian"]["reference"]]
        assert doctor["identifier"][0]["value"] == visit["hprIdNumber"]
        assert doctor["name"][0]["text"] == visit["synthetic_doctor"]
        assert site["identifier"][0]["value"] == visit["facilityId"]
        assert site["name"] == "SIM " + visit["hospital_district"] + " Hospital"
        encounter = objects[note["encounter"]["reference"]]
        assert encounter["identifier"][0]["value"] == visit["context_id"]
        assert encounter["participant"][0]["individual"] == note["author"][0]
        assert encounter["serviceProvider"] == note["custodian"]
        for resource in objects.values():
            for field in ("subject", "patient"):
                if field in resource:
                    assert resource[field] == note["subject"]
            if resource["resourceType"] == "Observation" and "encounter" in resource:
                assert resource["encounter"]["reference"] == note["encounter"]["reference"]
                if "performer" in resource:
                    assert resource["performer"] == note["author"]
                else:
                    assert "effectiveDateTime" not in resource
                    assert "performing site unknown" in resource["note"][0]["text"]


def test_saved_validator_report_matches_the_export(files):
    report = json.loads((ROOT / "validation-6.5.0.json").read_bytes())
    digest = sha256()
    for name in sorted(files):
        if name.startswith("providers/"):
            digest.update(f"{name} {sha256(files[name]).hexdigest()}\n".encode())
    assert report["datasets"] == [{"name": "records", "documents": 5, "inventory_sha256": digest.hexdigest()}]
    assert report["schema_or_declaration_errors"] == []
    summary = report["hl7_validation"]
    assert summary["documents"] == 5 and not summary["has_errors"]
    assert summary["implementation_guide"] == "ndhm.in#6.5.0"


def test_preserve_v3_evidence_by_visit(files):
    source = (ROOT / "case.json").read_bytes()
    assert sha256(source).hexdigest() == "4012c6e51536b3bd3eea18fdd7a00faab0b148378e24630e6981c0851d7abd0d"
    case = json.loads(source)
    count = Counter()
    for visit in case["visits"]:
        bundle = json.loads(files[visit["source_v2"]["planned_file"]])
        resources = [entry["resource"] for entry in bundle["entry"]]
        assert visit["title"] == resources[0]["title"]
        assert case["retrospective_summary"] not in resources[0]["text"]["div"]
        facts, measurements = {}, {}
        for resource in resources:
            kind = resource["resourceType"]
            assert kind not in {"MedicationRequest", "DiagnosticReport"}
            if "component" in resource:
                for part in resource["component"]:
                    measurements[part["id"]] = part["valueQuantity"]
            if kind in {"Composition", "Patient", "Practitioner", "Organization", "Encounter"} or "component" in resource:
                continue
            key = resource["identifier"][0]["value"]
            if "-O" in key:
                measurements[key] = resource["valueQuantity"]
            else:
                facts[key] = resource
        assert measurements.keys() == {o["observation_id"] for o in visit["observations"]}
        for item in visit["observations"]:
            value = measurements[item["observation_id"]]
            assert (value["value"], value["unit"]) == (item["value"], item["unit"])
        assert facts.keys() == {f["fact_id"] for f in visit["history_updates"]}
        for fact in visit["history_updates"]:
            r = facts[fact["fact_id"]]
            assert fact["detail"] in r["note"][0]["text"]
            assert fact["recorded_on"] in r["note"][0]["text"]
            if fact["kind"] == "medication":
                assert r["resourceType"] == "MedicationStatement" and "dosage" not in r
                assert r["status"] == fact["status"]
                if r["status"] == "stopped":
                    assert r["effectivePeriod"] == {"end": "2025-06-03"}
            if fact["kind"] == "allergy":
                assert r["resourceType"] == "AllergyIntolerance" and r["code"]["text"] == "Diclofenac"
                assert r["verificationStatus"]["coding"][0]["code"] == "unconfirmed"
            if fact["kind"] == "adverse_effect":
                assert r["resourceType"] == "Observation" and "suspected" in r["valueString"]
        count.update(measurements=len(measurements), facts=len(facts))
    assert count == {"measurements": 30, "facts": 19}


@pytest.mark.parametrize("query", json.loads((ROOT / "retrieval_cases.json").read_bytes()), ids=lambda q: q["case_id"])
def test_latest_facts_within_scope(files, query):
    # Offline fixture check only. The running authorization service is not involved.
    manifest = json.loads(files["manifest.json"])
    assert query["patient_id"] == manifest["kit_patient_id"]
    latest = {}
    for doc in manifest["documents"]:
        if doc["date"] > query["as_of"] or (query["hip_filter"] and doc["hip_id"] not in query["hip_filter"]):
            continue
        for entry in json.loads(files[doc["file"]])["entry"]:
            r = entry["resource"]
            if r["resourceType"] in {"Condition", "AllergyIntolerance"}:
                label = r["code"]["text"]
            elif r["resourceType"] == "MedicationStatement":
                label = r["medicationCodeableConcept"]["text"]
            else:
                continue
            latest[r["resourceType"], label] = r["identifier"][0]["value"]
    assert set(query["expect_latest"]) <= set(latest.values())
    assert set(query["exclude_from_latest"]).isdisjoint(latest.values())


def test_same_name_is_not_an_identity():
    case = json.loads((ROOT / "case.json").read_bytes())
    case["patient"]["patient_id"] = "SIM-P000154"
    with pytest.raises(ValueError, match="Demographics differ"):
        build(case)


def test_no_substitution_or_future_updates():
    case = json.loads((ROOT / "case.json").read_bytes())
    case["visits"][0]["source_v2"]["doctor_id"] = "SIM-D0075"
    with pytest.raises(ValueError, match="differs from the frozen registry"):
        build(case)
    case = json.loads((ROOT / "case.json").read_bytes())
    case["visits"][0]["history_updates"][0]["recorded_on"] = "2026-05-01"
    with pytest.raises(ValueError, match="chronology"):
        build(case)


def test_no_missing_or_swapped_visit(files, tmp_path):
    root = tmp_path / "out"
    paths = export(root, files)
    paths[1].write_bytes(paths[0].read_bytes())
    with pytest.raises(ValueError, match="differs"):
        export(root, files)
    paths[1].unlink()
    with pytest.raises(ValueError, match="missing"):
        verify(root, files)
