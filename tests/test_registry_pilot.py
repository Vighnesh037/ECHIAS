"""Regression tests for offline fixtures. No running services or credentials needed."""
import csv
import json
import re
from collections import Counter
from io import StringIO

import pytest
from jsonschema import ValidationError

from government.registry.__main__ import build, export, verify
from government.registry.cohort import ROOT, read_source, select
from government.registry.contracts import validator
from government.registry.mapping import check_review, project


@pytest.fixture(scope="module")
def pilot():
    return build()


@pytest.fixture(scope="module")
def full():
    return build(full=True)


def rows(files, name):
    return list(csv.DictReader(StringIO(files[name + ".csv"].decode())))


def test_reproduce_frozen_dataset(pilot, full):
    verify(ROOT / "pilot", pilot)
    assert json.loads(pilot["manifest.json"])["counts"] == {
        "patients": 10, "doctors": 10, "hospitals": 3, "affiliations": 10, "visits": 50}
    assert json.loads(full["manifest.json"])["counts"] == {
        "patients": 1000, "doctors": 100, "hospitals": 10, "affiliations": 100, "visits": 5000}
    for name in ("patients", "doctors", "hospitals", "affiliations", "visits"):
        larger = {tuple(row.items()) for row in rows(full, name)}
        assert all(tuple(row.items()) in larger for row in rows(pilot, name))
    for name in ("abha.json", "hpr.json", "registration.json"):
        larger = json.loads(full[name])
        assert all(record in larger for record in json.loads(pilot[name]))
    larger = json.loads(full["hfr.json"])["facilities"]
    assert all(site in larger for site in json.loads(pilot["hfr.json"])["facilities"])


def test_named_hospitals_and_same_name_patients(pilot):
    visits = rows(pilot, "visits")
    assert Counter(v["hospital_name"] for v in visits) == {
        "SIM Coimbatore Hospital": 15, "SIM Ernakulam Hospital": 25, "SIM Chennai Hospital": 10}
    patients = [p for p in rows(pilot, "patients") if p["name"] == "Aditi Das"]
    assert {p["kit_patient_id"]: p["birth_date"] for p in patients} == {
        "SIM-P000114": "1952-05-05", "SIM-P000154": "1966-01-21"}
    histories = [[v for v in visits if v["patient_id"] == p["patient_id"]] for p in patients]
    for history in histories:
        assert Counter(v["hip_id"] for v in history) == {"HIP4": 3, "HIP5": 2}
    for field in ("context_id", "local_patient_ref"):
        assert {v[field] for v in histories[0]}.isdisjoint(v[field] for v in histories[1])


def test_patient_identifiers_and_profiles(full):
    abha = {p["ABHANumber"]: p for p in json.loads(full["abha.json"])}
    patients = rows(full, "patients")
    assert len(abha) == len({p["patient_id"] for p in patients}) == 1000
    assert {int(p["scan_index"]) for p in patients} == set(range(1, 1001))
    assert len({p["preferredAbhaAddress"] for p in abha.values()}) == 1000
    for p in patients:
        assert re.fullmatch(r"ABHA9[0-9]{5}", p["patient_id"])
        assert re.fullmatch(r"[0-9]{14}", p["abha_number"].replace("-", ""))
        assert p["contact"].startswith("sim:")
        profile = abha[p["abha_number"]]
        assert profile["name"] == p["name"]
        assert "-".join(profile[x + "OfBirth"] for x in ("year", "month", "day")) == p["birth_date"]
        assert profile["kycVerified"] is False


def test_staff_and_facility_crosswalk(full):
    doctors = rows(full, "doctors")
    hospitals = {h["hospital_id"]: h for h in rows(full, "hospitals")}
    hpr = {d["hprIdNumber"]: d for d in json.loads(full["hpr.json"])}
    hfr = {h["facilityId"]: h for h in json.loads(full["hfr.json"])["facilities"]}
    practitioners = [row["practitioner"] for row in json.loads(full["registration.json"])]
    declarations = {p["registrationAcademic"]["registrationData"][0]["registrationNumber"]:
                    p["currentWorkDetails"]["facilityDeclarationData"] for p in practitioners}
    assert len(hpr) == len(declarations) == len({d["doctor_id"] for d in doctors}) == 100
    assert len(hfr) == len(hospitals) == 10
    links = {(a["doctor_id"], a["hospital_id"]): a["source"] for a in rows(full, "affiliations")}
    assert ("DR90075", "HFR9003") not in links
    for record in [*doctors, *hospitals.values()]:
        assert record["validity"] == "UNRESOLVED" and record["eligible_for_access"] == "False"
        assert not record["valid_until"]
    for d in doctors:
        assert re.fullmatch(r"[0-9]{14}", d["hpid"].replace("-", ""))
        assert hpr[d["hpid"]]["name"] == d["doctor_name"]
        assert links[d["doctor_id"], d["primary_hospital_id"]] == "kit_primary"
        hospital = hospitals[d["primary_hospital_id"]]
        site = hfr[hospital["facility_id"]]
        assert re.fullmatch(r"IN[0-9]{10}", site["facilityId"])
        assert site["facilityName"] == hospital["hospital_name"]
        assert declarations[d["registration"]] == {
            "facilityId": site["facilityId"], "facilityName": site["facilityName"]}
    for visit in rows(full, "visits"):
        assert links[visit["doctor_id"], visit["hospital_id"]] == "kit_primary"
        assert hospitals[visit["hospital_id"]]["hip_id"] == visit["hip_id"]


def test_multiple_hospitals_only_in_test_scenario():
    cohort = select(read_source())
    original, profiles = project(cohort)
    changed, second_profiles = project(cohort, secondary=[("SIM-D0075", "SIM-F003")])
    links = {(r["doctor_id"], r["hospital_id"]) for r in changed["affiliations"]}
    assert len(links) == 11 and {("DR90075", "HFR9003"), ("DR90075", "HFR9005")} <= links
    assert changed["visits"] == original["visits"] and profiles == second_profiles
    with pytest.raises(ValueError, match="duplicate secondary"):
        project(cohort, secondary=[("SIM-D0075", "SIM-F005")])


def test_v2_review_requires_identical_documents_and_ids(full):
    visits = rows(full, "visits")
    for key in ("planned_file", "planned_document_id", "context_id"):
        assert len({v[key] for v in visits}) == 5000
    assert {v["document_status"] for v in visits} == {"PLANNED"}
    tables = read_source()
    cohort = select(tables, full=True)
    review = tables["ECHIAS_Pilot_Visits"]
    check_review(cohort, visits, review)
    review[0]["ABHANumber"] = review[-1]["ABHANumber"]
    with pytest.raises(ValueError, match="differs from v2"):
        check_review(cohort, visits, review)


def test_duplicate_external_id_fails():
    tables = read_source()
    tables["crosswalk"][-1]["number"] = tables["crosswalk"][-2]["number"]
    with pytest.raises(ValueError, match="duplicate external ID"):
        select(tables)


def test_selection_is_independent_of_source_order():
    tables = read_source()
    expected = project(select(tables))
    for table in tables.values():
        table.reverse()
    assert project(select(tables)) == expected


@pytest.mark.parametrize("field,value,reason", [
    ("doctor_id", "SIM-D0002", "provider assignment"),
    ("patient_id", "SIM-P999999", "Unknown patient"),
    ("context_id", "SIM-C0000002", "duplicate context_id"),
    ("local_patient_ref", "HIP1-P000011", "provider-local"),
    ("visit_date", "1900-01-01", "follow birth"),
])
def test_invalid_source_rejected_before_selection(field, value, reason):
    tables = read_source()
    tables["care_contexts"][0][field] = value
    with pytest.raises(ValueError, match=reason):
        select(tables)


def test_pinned_source_and_no_overwrite(tmp_path, pilot):
    (tmp_path / "abha.csv").write_text("wrong cohort")
    with pytest.raises(ValueError, match="Source mismatch"):
        read_source(tmp_path)
    dest = tmp_path / "pilot"
    export(dest, pilot)
    export(dest, pilot)
    changed = dest / "patients.csv"
    changed.write_text("local change")
    with pytest.raises(ValueError, match="Export mismatch"):
        export(dest, pilot)
    assert changed.read_text() == "local change"


@pytest.mark.parametrize("name,invalid", [
    ("abha", {"ABHANumber": 123}),
    ("hpr", {"role": "1"}),
    ("registration", {"practitioner": {"currentWorkDetails": {"facility_id": "SIM-F003"}}}),
    ("hfr", {"facilities": [{"facilityName": "SIM Test Hospital", "beds": 50}]}),
])
def test_reject_unknown_or_mistyped_api_fields(name, invalid):
    with pytest.raises(ValidationError):
        validator(name).validate(invalid)
