import json

import pytest

from emergency_store import state_directory
from patient_generation.synthea import build_dataset
from tests.test_synthea_import import fixture_rows, save


def test_generation_publishes_reproducible_isolated_cohorts(tmp_path):
    export = tmp_path / "native"
    export.mkdir()
    save(export / "patient.json", fixture_rows())
    clean = tmp_path / "clean"
    options = {"export_directory": export, "seed": 88, "population": 1}

    first = build_dataset(clean, **options)
    assert first == build_dataset(clean, **options)
    assert first["synthea_patients"] == 1
    assert first["demo_patients"] == 5
    assert first["synthea_documents_by_hip"] == {"HIP-1": 1, "HIP-2": 1, "HIP-3": 1, "HIP-4": 1}
    assert first["synthea_clinical_entries"] == 5
    assert "fault_scenarios.json" not in first["files"]
    registry = json.loads((clean / "patient_registry.json").read_text(encoding="utf-8"))
    assert registry["patients"]["101"]["birth_date"] == "1980-01-01"

    faults = tmp_path / "faults"
    second = build_dataset(faults, include_faults=True, **options)
    assert "fault_scenarios.json" in second["files"]
    assert (faults / "fault_scenarios.json").is_file()
    changed = {name for name, digest in first["files"].items() if second["files"].get(name) != digest}
    assert changed == {
        "providers/hip3/data/Bundle-SYN-P3-HIP3-OPConsultRecord-01.json",
        "providers/hip1/data/Bundle-SYN-P4-HIP1-OPConsultRecord-01.json",
    }


def test_generation_refuses_to_overwrite_a_modified_cohort(tmp_path):
    export = tmp_path / "native"
    export.mkdir()
    save(export / "patient.json", fixture_rows())
    root = tmp_path / "study"
    options = {"export_directory": export, "population": 1}
    build_dataset(root, **options)
    registry = root / "patient_registry.json"
    registry.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="differs"):
        build_dataset(root, **options)
    assert registry.read_text(encoding="utf-8") == "{}"


def test_runtime_state_follows_isolated_dataset(tmp_path, monkeypatch):
    monkeypatch.delenv("ECHIAS_STATE_DIR", raising=False)
    monkeypatch.setenv("ECHIAS_DATASET_ROOT", str(tmp_path))
    assert state_directory() == tmp_path / ".echias_state"
