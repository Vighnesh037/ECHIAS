"""Exercise an operator-configured topology through live API and provider processes."""
import json
import subprocess
import sys

import httpx
import pytest

from evaluation.local import environment, service
from providers.app import create_app
from providers.config import HIP_NUMBERS, ROOT, configured_hip_numbers, data_directory
from tests.test_emergency_cases import CASE, DECISION, auth


@pytest.mark.parametrize("count", ["0", "-1", "33", "4.5", "four", ""])
def test_native_count_rejects_invalid_values(monkeypatch, count):
    monkeypatch.setenv("ECHIAS_HIP_COUNT", count)
    with pytest.raises(ValueError, match="ECHIAS_HIP_COUNT"):
        configured_hip_numbers()


def test_native_range_boundaries_and_provider_factory(monkeypatch):
    for count in (1, 32):
        monkeypatch.setenv("ECHIAS_HIP_COUNT", str(count))
        assert configured_hip_numbers() == tuple(range(1, count + 1))
    with pytest.raises(ValueError, match="outside the configured topology"):
        create_app(max(HIP_NUMBERS) + 1)


def test_configured_twelfth_provider_serves_only_approved_sparse_context(tmp_path):
    dataset = tmp_path / "dataset"
    source_id = "SYN-P5-HIP1-OPConsultRecord-01"
    document = source_id.replace("HIP1", "HIP12")
    bundle = json.loads((data_directory(1) / f"Bundle-{source_id}.json").read_text(encoding="utf-8-sig"))
    bundle["id"] = document
    for number in range(1, 13):
        directory = data_directory(number, dataset)
        directory.mkdir(parents=True)
        inventory = [document] if number == 12 else []
        (directory / "documents.json").write_text(json.dumps(inventory), encoding="utf-8")
    (data_directory(12, dataset) / f"Bundle-{document}.json").write_text(json.dumps(bundle), encoding="utf-8")
    (dataset / "patient_registry.json").write_text(json.dumps({
        "schema_version": 1, "patients": {"5": {"birth_date": CASE["birth_date"]}},
    }), encoding="utf-8")
    (dataset / "care_contexts.json").write_text(json.dumps({
        "schema_version": 1, "patients": {"P5": [{"hip_id": "HIP-12", "document_id": document}]},
    }), encoding="utf-8")
    env = environment(tmp_path)
    env.update(ECHIAS_HIP_COUNT="12", ECHIAS_DATASET_ROOT=str(dataset))
    manifest = subprocess.run([sys.executable, "-B", "-m", "patient_generation.inventory"], cwd=ROOT, env=env,
                              capture_output=True, check=True, text=True, timeout=30)
    assert json.loads(manifest.stdout)["providers"]["HIP-12"]["P5"]["bundle_id"] == document
    with service("hip12", tmp_path, env) as provider:
        env["HIP12_BASE_URL"] = provider
        with service("parallel", tmp_path, env) as api, httpx.Client(base_url=api, trust_env=False, timeout=10) as client:
            endpoints = client.get("/").json()["hip_services"]
            assert len(endpoints) == 12 and endpoints["HIP-12"] == provider
            requester = auth(env["ECHIAS_CLINICIAN_1_TOKEN"])
            approver = auth(env["ECHIAS_APPROVER_1_TOKEN"])
            case = client.post("/emergency-cases", headers=requester, json=CASE)
            assert case.status_code == 201
            path = "/cases/" + case.json()["case_id"]
            assert client.post(path + "/approval", headers=approver, json=DECISION).is_success
            token = client.post(path + "/eot", headers=requester).json()["token"]
            assert client.get(provider + "/emergency-records/" + document, headers=auth(token)).status_code == 401
            retrieved = client.get(path + "/critical", headers={**requester, "X-ECHIAS-EOT": token})
            assert retrieved.status_code == 200
            source, = retrieved.json()["sources"]
            assert (source["hip_id"], source["document_id"], source["status"]) == ("HIP-12", document, "success")
            assert set(source["evidence"]) == set(CASE["categories"])
