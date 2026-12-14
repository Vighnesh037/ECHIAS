"""Regenerate the synthetic patient fixtures in the four HIP data directories."""
import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from providers.config import BUNDLED_HIPS, ROOT, data_directory
from patient_generation.consultation import Consultation
from patient_generation.observations import build_observation

DATASET = Path(__file__).resolve().parent / "patient_generation"


def bundles():
    scenarios = json.loads((DATASET / "scenarios.json").read_text(encoding="utf-8"))
    for record in scenarios["records"]:
        number, hospital = record["patient_number"], record["provider_number"]
        patient = scenarios["patients"][str(number)]
        facility = scenarios["hips"][str(hospital)]
        bundle = Consultation(record, patient, facility).build()
        yield hospital, bundle

        if hospital == 1:
            resources = (entry["resource"] for entry in bundle["entry"])
            demographics = next(resource for resource in resources if resource["resourceType"] == "Patient")
            for observation_provider in patient["observation_providers"]:
                yield observation_provider, build_observation(number, observation_provider, demographics)


def write_json(path, obj, *, newline=True):
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if newline:
        text += "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        temporary = Path(pending.name)
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def generate(root: Path, records=None):
    paths = []
    patients = {}
    inventories = {number: [] for number in BUNDLED_HIPS}
    if records is None:
        records = bundles()
    for hospital, bundle in records:
        document_id = bundle["id"]
        key = document_id.split("-")[1]
        contexts = patients.setdefault(key, [])
        hip_id = f"HIP-{hospital}"
        if any(context["hip_id"] == hip_id for context in contexts):
            raise ValueError(f"Duplicate record for {key} at {hip_id}")
        contexts.append({"hip_id": hip_id, "document_id": document_id})
        inventories[hospital].append(document_id)
        path = data_directory(hospital, root) / f"Bundle-{document_id}.json"
        write_json(path, bundle, newline=hospital in (3, 4))
        paths.append(path)

    for hospital, documents in inventories.items():
        write_json(data_directory(hospital, root) / "documents.json", sorted(documents))
    for contexts in patients.values():
        contexts.sort(key=lambda context: context["hip_id"])
    write_json(root / "care_contexts.json", {"schema_version": 1, "patients": patients})
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_root", nargs="?", type=Path, default=ROOT,
                        help="Root for the provider directories (default: this repository)")
    args = parser.parse_args()
    paths = generate(args.output_root)
    print(f"Generated or verified {len(paths)} synthetic Bundles and the care-context directory in {args.output_root.resolve()}")
