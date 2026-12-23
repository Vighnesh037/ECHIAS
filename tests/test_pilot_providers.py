"""Exercise the private provider catalog independently of the legacy demo."""
import csv
import json
import shutil
from collections import Counter
from hashlib import sha256

import pytest

from government.registry.cohort import ROOT as REGISTRY
from patient_generation.pilot.dataset import COHORT
from providers import pilot


@pytest.fixture(scope="module")
def catalog():
    return pilot.load_pilot()


def test_all_provider_documents_match_registry_visits(catalog):
    with (REGISTRY / "pilot/visits.csv").open(encoding="utf-8", newline="") as stream:
        planned = {row["context_id"]: row for row in csv.DictReader(stream)}
    assert len({v.document_id for v in catalog.visits}) == len(planned) == 50
    assert Counter(v.hospital_name for v in catalog.visits) == {
        "SIM Coimbatore Hospital": 15, "SIM Ernakulam Hospital": 25, "SIM Chennai Hospital": 10,
    }
    for visit in catalog.visits:
        row = planned.pop(visit.context_id)
        for field in ("patient_id", "doctor_id", "hospital_id", "hospital_name", "hip_id",
                      "local_patient_ref", "visit_date"):
            assert getattr(visit, field) == row[field]
        assert visit.document_id == row["planned_document_id"]
        assert visit.file == row["planned_file"]
        raw = (COHORT / visit.file).read_bytes()
        assert visit.sha256 == sha256(raw).hexdigest()
        bundle = json.loads(raw)
        assert visit.context_id == bundle["id"]
        assert visit.document_id == bundle["identifier"]["value"]
    assert not planned


def test_repeated_visits_and_namesakes_are_separate(catalog):
    for number in (114, 154):
        patient = f"ABHA900{number}"
        visits = catalog.for_patient(patient)
        assert len(visits) == 5
        assert [v.visit_date for v in visits] == sorted(v.visit_date for v in visits)
        assert not catalog.for_patient(patient, hospital_id="HFR9003")
        for hip, expected in ((4, 3), (5, 2)):
            local = catalog.for_patient(patient, hospital_id=f"HFR900{hip}")
            assert len(local) == expected
            assert {v.local_patient_ref for v in local} == {f"HIP{hip}-P000{number}"}
    assert not catalog.for_patient("Aditi Das")
    assert not catalog.for_patient("ABHA000114")
    assert not catalog.for_patient("ABHA900114", hospital_id="")


def test_catalog_rejects_missing_or_swapped_bundles(tmp_path, catalog):
    root = tmp_path / "cohort"
    shutil.copytree(COHORT, root)
    first, second = catalog.for_patient("ABHA900114")[0], catalog.for_patient("ABHA900154")[0]
    (root / first.file).write_bytes((root / second.file).read_bytes())
    with pytest.raises(ValueError, match="Document differs"):
        pilot.load_pilot(root)
    (root / first.file).unlink()
    with pytest.raises(ValueError, match="missing files"):
        pilot.load_pilot(root)


def test_catalog_ignores_legacy_root_and_rejects_a_stale_validation_report(tmp_path, monkeypatch, catalog):
    monkeypatch.setenv("ECHIAS_DATASET_ROOT", str(tmp_path))
    assert pilot.load_pilot() == catalog
    filename = "cohort-validation-6.5.0.json"
    report = json.loads((pilot.ROOT / filename).read_bytes())
    report["datasets"][0]["inventory_sha256"] = "0" * 64
    (tmp_path / filename).write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(pilot, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="validated V3 inventory"):
        pilot.load_pilot()
