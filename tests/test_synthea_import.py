import json
from copy import deepcopy
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest

from clinical.evidence import evidence, source_evidence
from patient_generation.synthea_import import SYNTHEA_SOURCE_SYSTEM, import_population

SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
DAY = "2026-11-01T12:00:00+00:00"


def coding(system, code):
    return {"coding": [{"system": system, "code": code}]}


def entry(kind, id_, **fields):
    return {"fullUrl": f"urn:uuid:{id_}", "resource": {"resourceType": kind, "id": id_, **fields}}


def transaction(rows):
    return {"resourceType": "Bundle", "type": "transaction", "entry": rows}


def fixture_rows():
    subject = {"reference": "urn:uuid:patient-1"}
    return [
        entry("Patient", "patient-1", birthDate="1980-01-01", gender="female",
              identifier=[{"system": SYNTHEA_SOURCE_SYSTEM, "value": "patient-1"}],
              name=[{"text": "Native Synthea name"}], address=[{"text": "Native synthetic address"}]),
        entry("Encounter", "routine", subject=subject, **{"class": {"code": "AMB"}, "period": {"start": DAY}}),
        entry("Encounter", "acute", subject=subject, **{"class": {"code": "EMER"}, "period": {"start": DAY}}),
        entry("Condition", "asthma", subject=subject, code=coding(SNOMED, "195967001"), recordedDate=DAY),
        entry("Condition", "wrong-patient", subject={"reference": "urn:uuid:another-patient"}, code=coding(SNOMED, "195967001")),
        entry("AllergyIntolerance", "peanut", patient=subject, code=coding(SNOMED, "91935009"), recordedDate=DAY,
              clinicalStatus=coding("http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical", "active")),
        entry("MedicationRequest", "metformin", status="active", intent="order", subject=subject, authoredOn=DAY,
              medicationCodeableConcept=coding("http://www.nlm.nih.gov/research/umls/rxnorm", "860975"),
              dosageInstruction=[{"text": "Native synthetic dosage text", "doseAndRate": [
                  {"doseQuantity": {"value": 5, "code": "mg", "system": UCUM}}
              ]}]),
        entry("Observation", "rate", status="final", effectiveDateTime=DAY, code=coding(LOINC, "8867-4"), subject=subject,
              category=[coding("http://terminology.hl7.org/CodeSystem/observation-category", "vital-signs")],
              encounter={"reference": "urn:uuid:routine"}, valueQuantity={"value": 72, "system": UCUM, "code": "/min"}),
        entry("Observation", "pressure", status="final", effectiveDateTime=DAY, code=coding(LOINC, "85354-9"), subject=subject,
              encounter={"reference": "urn:uuid:acute"}, component=[
                  {"code": coding(LOINC, "8480-6"), "valueQuantity": {"value": 112, "system": UCUM, "code": "mm[Hg]"}},
                  {"code": coding(LOINC, "8462-4"), "valueQuantity": {"value": 72, "system": UCUM, "code": "mm[Hg]"}},
              ]),
    ]


def save(path, rows):
    path.write_text(json.dumps(transaction(rows)), encoding="utf-8")


def test_respiratory_rate_uses_generic_ucum_frequency():
    observation = {"resourceType": "Observation", "status": "final", "effectiveDateTime": DAY,
                   "code": coding(LOINC, "9279-1"), "valueQuantity": {"value": 16, "system": UCUM, "code": "/min"}}
    assert evidence(observation, datetime(2026, 11, 26, tzinfo=timezone.utc))["unit"] == "per minute"


def test_generated_narratives_use_only_retained_fields_and_escape_markup(tmp_path):
    rows = fixture_rows()
    rate = next(row["resource"] for row in rows if row["resource"]["id"] == "rate")
    rate["code"]["coding"][0]["display"] = "Rate <sample> & rest"
    rate["text"] = {"status": "additional", "div": "<div>Raw source notes</div>"}
    save(tmp_path / "patient.json", rows)
    records, _ = import_population(tmp_path, seed=88, population=1)
    summaries = {}
    for hip, bundle in records:
        for item in bundle["entry"]:
            resource = item["resource"]
            assert resource["text"]["status"] == "generated"
            div = ElementTree.fromstring(resource["text"]["div"])
            assert div.tag == "{http://www.w3.org/1999/xhtml}div" and len(div) == 0
            assert f"P101 at HIP-{hip}" in div.text
            assert "Native" not in div.text and "Raw source notes" not in div.text
            summaries[hip, resource["resourceType"]] = div.text
    assert "5 mg" in summaries[2, "MedicationRequest"]
    assert "Rate <sample> & rest" in summaries[3, "Observation"]
    assert "72 per minute" in summaries[3, "Observation"]
    assert "8480-6 112" in summaries[4, "Observation"]
    assert "8462-4 72" in summaries[4, "Observation"]


def test_import_produces_independent_projectable_documents(tmp_path):
    rows = fixture_rows()
    save(tmp_path / "patient.json", rows)
    save(tmp_path / "auxiliary.json", [entry("Organization", "synthea-hospital")])

    records, registry = import_population(tmp_path, seed=88, population=1)
    assert registry == {"101": {"birth_date": "1980-01-01"}}
    assert [hip for hip, bundle in records] == [1, 2, 3, 4]
    payload = json.dumps(records)
    assert "Native synthetic" not in payload and "Native Synthea name" not in payload
    assert "wrong-patient" not in payload
    patient_ids = set()

    for hip, bundle in records:
        assert bundle["id"] == f"SYN-P101-HIP{hip}-OPConsultRecord-01"
        assert bundle["entry"][0]["resource"]["resourceType"] == "Composition"
        patient_ids.add(bundle["entry"][1]["resource"]["id"])
        categories = ["allergies", "active_medications", "critical_conditions", "recent_findings"]
        projected = source_evidence({"hip_id": f"HIP-{hip}", "status": "success", "records": bundle},
                                    categories, patient_key="P101", now=datetime(2026, 11, 26, tzinfo=timezone.utc))
        evidence = projected["evidence"]
        assert all(state["quarantined"] == 0 for state in projected["category_states"].values())
        if hip == 1:
            assert len(evidence["allergies"]) == len(evidence["critical_conditions"]) == 1
        if hip == 2:
            assert evidence["active_medications"][0]["doses"] == [{"value": 5, "unit": "mg", "basis": "structured"}]
        if hip == 3:
            assert evidence["recent_findings"][0]["value"] == 72
            observation = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation")
            assert observation["category"][0]["coding"][0]["code"] == "vital-signs"
        if hip == 4:
            assert {part["value"] for part in evidence["recent_findings"]} == {112, 72}
            panel = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation")
            assert panel["code"]["coding"][0]["code"] == "85354-9"
            assert len(panel["component"]) == 2
            assert {part["resource_id"] for part in evidence["recent_findings"]} == {panel["id"]}
            wrong_subject = deepcopy(bundle)
            next(e["resource"] for e in wrong_subject["entry"] if e["resource"]["id"] == panel["id"])["subject"] = {
                "reference": "Patient/other"
            }
            withheld = source_evidence({"hip_id": "HIP-4", "status": "success", "records": wrong_subject},
                                       ["recent_findings"], patient_key="P101")
            assert withheld["evidence"]["recent_findings"] == []
            assert withheld["category_states"]["recent_findings"]["quarantined"] == 1

    assert len(patient_ids) == 4
    save(tmp_path / "patient.json", list(reversed(rows)))
    assert import_population(tmp_path, seed=88, population=1) == (records, registry)


def test_rejects_insufficient_population_and_duplicate_identity(tmp_path):
    rows = fixture_rows()
    save(tmp_path / "patient.json", rows)
    with pytest.raises(ValueError, match="only 1"):
        import_population(tmp_path, seed=88, population=2)
    save(tmp_path / "duplicate.json", rows)
    with pytest.raises(ValueError, match="repeated patient"):
        import_population(tmp_path, seed=88, population=1)


def test_rejects_export_without_native_synthea_identity(tmp_path):
    rows = fixture_rows()
    rows[0]["resource"].pop("identifier")
    save(tmp_path / "guard.json", rows)
    with pytest.raises(ValueError, match="lacks its Synthea source identifier"):
        import_population(tmp_path, seed=88, population=1)
