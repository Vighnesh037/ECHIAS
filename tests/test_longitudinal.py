"""Offline checks. No Docker, credentials, live healthcare APIs or mutable application state."""
import json
from datetime import datetime, timedelta

import pytest

from database import pilot
from patient_generation.longitudinal import postgres
from patient_generation.longitudinal.__main__ import publish
from patient_generation.longitudinal.dataset import build
from patient_generation.longitudinal.documents import check_bundle, patients
from patient_generation.longitudinal.registry import prepare
from patient_generation.longitudinal.validation import check_r4, ROOT, SCHEMA
from patient_generation.pilot.dataset import COHORT
from research.longitudinal import as_of, audit, fixtures, read_csv, read_json


@pytest.fixture(scope="module")
def cohort(tmp_path_factory):
    path = tmp_path_factory.mktemp("stageB")
    manifest, seed = build(path, "B", write=True, schema=False)
    return path, manifest, seed


def test_reproduces_stage_b_and_pilot(cohort):
    root, manifest, seed = cohort
    assert build(root, "B", schema=False)[0] == manifest
    assert manifest["counts"]["patients"] == 100
    assert manifest["counts"]["templates"] == 200
    assert sum(manifest["providers"].values()) == 500
    assert len(manifest["providers"]) == 10
    for path in COHORT.rglob("Bundle-*.json"):
        assert path.read_bytes() == (root / path.relative_to(COHORT)).read_bytes()
    assert sum(t == "provider_documents" for t, _ in seed.operations) == 500
    assert {t for t, _ in seed.operations} == {"provider_documents", "accounts", "login_state"}
    assert all("features" not in json.dumps(r, default=str) for _, r in seed.operations)
    original = pilot.load()
    for table, row in original.registry:
        if table in ("scan_indices", "biometrics", "patients"):
            assert (table, row) in seed.registry
    assert all(r in seed.operations for r in original.operations if r[0] == "provider_documents")


def test_preserves_plans_and_explains_reassignments(cohort):
    root, _, _ = cohort
    routes = read_csv(root / "encounters.csv")
    catalog = postgres.catalog(routes)
    links = {a["role_id"]:a for a in read_csv(root / "registry/affiliations.csv")}
    assert len(catalog.for_patient("ABHA900114", hospital_id="HFR9004")) == 3
    assert len(catalog.for_patient("ABHA900154")) == 5
    assert not catalog.for_patient("ABHA000114")
    assert any(r["assignment"] == "remote_outpatient_cover" for r in routes)
    for r in routes:
        role = links[r["role_id"]]
        assert role["doctor_id"] == r["doctor_id"] and role["hospital_id"] == r["hospital_id"]
        if r["source"] == "V3":
            assert r["planned_doctor_id"] == r["doctor_id"]
        elif r["planned_doctor_id"] != r["doctor_id"]:
            assert r["assignment"] in ("remote_outpatient_cover", "outpatient_reassignment")
        if role["source"] == "simulated_secondary":
            assert r["assignment"] == "remote_outpatient_cover"


def test_separate_oracle_and_document_rejection(cohort):
    root, manifest, _ = cohort
    answer = audit(root)
    assert answer["snapshots"] == 500
    assert answer["v3_queries"] == 14 and answer["matching_cases"] == 11
    assert answer["source_items"] == manifest["counts"]["measurements"] + manifest["counts"]["history_updates"]
    assert set(answer["rejected_document_overlays"]) == {
        "missing_field", "invalid_reference", "malformed", "wrong_patient", "wrong_provider"}
    for p in (root / "providers").rglob("*.json"):
        assert p.name == "inventory.json" or p.name.startswith("Bundle-")
        assert not any(word in p.read_bytes() for word in
                       (b"template_ref", b"features", b"review_id", b"expect_latest", b"retrospective_summary"))


def test_availability_precedes_neither_recording_nor_cutoff(cohort):
    root, _, _ = cohort
    visits = [r for r in read_json(root / "care_contexts.json") if r["patient_id"] == "ABHA900114"]
    instant = datetime.fromisoformat(visits[1]["available_at"])
    assert as_of(visits, instant - timedelta(microseconds=1)) == visits[:1]
    assert as_of(visits, instant) == visits[:2]
    assert not as_of(visits, instant, {"HIP5"})
    answers = read_json(root / "truth/patients/SIM-P000114.json")["snapshots"]
    assert answers[0]["medication_states"]["Amlodipine"] == "active"
    assert answers[1]["medication_states"]["Amlodipine"] == "stopped"


def test_policy_stimuli_have_no_credentials_or_runtime_side_effects(cohort):
    root, _, seed = cohort
    cases, truth = fixtures(root, "controls")
    for k in ("wrong_case", "wrong_site", "wrong_audience", "wrong_patient", "scope"):
        case = cases[k]
        assert len([f for f,v in case["expected_binding"].items() if case["presented_claims"][f] != v]) == 1
        assert truth[k]["outcome"] == "deny"
    assert len({e["patient"] for e in cases["volume"]["events"]}) == 6
    assert truth["complaint"]["outcome"] == "unchanged_trust"
    assert truth["corrected"]["outcome"] == "restore_trust"
    assert all(not any(row[2:]) for name,row in seed.operations if name == "accounts")
    assert "Bearer " not in json.dumps(cases)


def test_ambiguity_and_corroboration_require_abstention(cohort):
    inputs, truth = fixtures(cohort[0], "probes")
    assert len(truth["ambiguous"]["candidates"]) == 2
    assert truth["forced_false_candidate"]["actual"] is None
    assert truth["forced_false_negative"]["expected"] == "no_match"
    for name in ("corroboration_mismatch", "incorrect_finger", "ambiguous", "partial"):
        assert truth[name]["identity_action"] == "abstain"
        assert not truth[name]["authorizes_access"]
        assert "actual" not in inputs[name]


def test_stage_gate_and_overwrite_protection(cohort, tmp_path):
    root, _, _ = cohort
    with pytest.raises(ValueError, match="exists"):
        publish(root, "B")
    with pytest.raises(FileNotFoundError):
        publish(tmp_path / "C", "C", tmp_path / "missing")
    assert not (tmp_path / "C").exists()


def test_mutated_registry_is_never_repaired(cohort, tmp_path):
    path = tmp_path / "registry"
    path.mkdir()
    file = path / "patients.csv"
    file.write_bytes(b"edited")
    with pytest.raises(ValueError, match="Changed registry/patients.csv"):
        build(tmp_path, "B", schema=False)
    assert file.read_bytes() == b"edited"


def test_cross_patient_reference_and_future_event_fail():
    tables, profiles, groups = prepare("B")
    patient, case, pairs = next(patients(tables, profiles, groups))
    row, raw = pairs[0]
    doctor = next(d for d in tables["doctors"] if d["doctor_id"] == row["doctor_id"])
    site = next(h for h in tables["hospitals"] if h["hospital_id"] == row["hospital_id"])
    event = case["visits"][0]
    edited = json.loads(raw)
    edited["entry"][-1]["resource"]["subject"]["reference"] = edited["entry"][1]["fullUrl"]
    with pytest.raises(ValueError, match="Cross-patient|Orphan"):
        check_bundle(edited, row, patient, doctor, site, event)
    event["history_updates"][0]["event_date"] = "2099-01-01"
    with pytest.raises(ValueError, match="Future"):
        check_bundle(json.loads(raw), row, patient, doctor, site, event)


@pytest.mark.skipif(not (ROOT / SCHEMA).exists(), reason="Restore pinned R4 archive for this check")
def test_schema_rejects_invalid_nested_resource(cohort):
    from jsonschema.exceptions import ValidationError
    path = next((cohort[0] / "providers").rglob("Bundle-*.json"))
    bundle = read_json(path)
    check_r4(bundle, bundle["id"])
    # R4 JSON Schema constrains the primitive's enum but leaves presence to
    # other checks. The missing status overlay exercises check_bundle instead.
    bundle["entry"][0]["resource"]["status"] = "invented"
    with pytest.raises(ValidationError):
        check_r4(bundle, bundle["id"])
