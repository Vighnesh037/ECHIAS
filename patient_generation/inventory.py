"""Check the selected synthetic provider inventories against their care-context links.

Run from the repository root with python -m patient_generation.inventory.
"""
import hashlib
import json
from pathlib import Path

from providers.config import HIP_NUMBERS, ROOT, data_directory, dataset_root, document_ids


def build_manifest(root: Path = ROOT, *, numbers=HIP_NUMBERS) -> dict:
    providers = {}
    installed = {}
    for number in numbers:
        hip_id = f"HIP-{number}"
        directory = data_directory(number, root)
        patients = {}
        for document_id in document_ids(number, directory):
            path = directory / f"Bundle-{document_id}.json"
            key = document_id.split("-")[1]
            raw = path.read_bytes()
            bundle = json.loads(raw.decode("utf-8-sig"))
            if bundle.get("resourceType") != "Bundle" or bundle.get("type") != "document":
                raise ValueError(f"{path.name}: expected a document Bundle")
            if bundle.get("id") != document_id:
                raise ValueError(f"{path.name}: Bundle ID does not match inventory")
            resources = [entry["resource"] for entry in bundle["entry"]]
            patient_ids = [resource.get("id") for resource in resources if resource["resourceType"] == "Patient"]
            if len(patient_ids) != 1 or not patient_ids[0]:
                raise ValueError(f"{path.name}: expected exactly one Patient with an ID")
            patients[key] = {
                "bundle_id": bundle["id"],
                "patient_id": patient_ids[0],
                "source_file": path.name,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            installed.setdefault(key, []).append({"hip_id": hip_id, "document_id": document_id})
        providers[hip_id] = patients
    index = root / "care_contexts.json"
    if index.exists() or any((data_directory(n, root) / "documents.json").exists() for n in numbers):
        contexts = json.loads(index.read_text(encoding="utf-8"))
        if contexts != {"schema_version": 1, "patients": installed}:
            raise ValueError("Care-context directory does not match provider inventories")
    return {"schema_version": 1, "providers": providers}


if __name__ == "__main__":
    print(json.dumps(build_manifest(dataset_root()), indent=2, sort_keys=True))
