"""Build an isolated ECHIAS cohort from versioned Synthea R4 exports."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from clinical.evidence import CATEGORIES, source_evidence
from patient_generation.generate import DATASET, bundles, generate, write_json
from patient_generation.faults import apply_faults
from patient_generation.synthea_import import MAPPING_VERSION, import_population
from providers.config import BUNDLED_HIPS
from patient_generation.inventory import build_manifest

SYNTHEA_VERSION = "3.4.0"
SYNTHEA_SHA256 = "38678aab1e667d26671163824aad60ee5e30fa366f3d59d5ea5765ebb5702432"
DEFAULT_SEED = 4273
REFERENCE_DAY = "20261001"
EXPORT_SETTINGS = {
    "generate.thread_pool_size": "4",
    "exporter.use_uuid_filenames": "true",
    "exporter.fhir.export": "true",
    "exporter.fhir.use_us_core_ig": "false",
    "exporter.fhir.transaction_bundle": "true",
    "exporter.fhir.bulk_data": "false",
    "exporter.hospital.fhir.export": "false",
    "exporter.practitioner.fhir.export": "false",
    "exporter.metadata.export": "false",
}


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_synthea(jar, work, *, seed, population):
    base = work / "raw"
    settings = {**EXPORT_SETTINGS, "exporter.baseDirectory": base.as_posix()}
    log = work / "synthea.log"
    command = [
        "java", "-Xmx2g", "-Duser.timezone=UTC", "-jar", str(jar),
        "-s", str(seed), "-cs", str(seed), "-p", str(population), "-o", "false",
        "-r", REFERENCE_DAY, "-e", REFERENCE_DAY,
        *(f"--{key}={value}" for key, value in settings.items()), "Massachusetts",
    ]
    with log.open("wb") as sink:
        result = subprocess.run(command, cwd=work, stdout=sink, stderr=subprocess.STDOUT, timeout=600)
    export = base / "fhir"
    if result.returncode != 0 or not export.is_dir():
        details = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-10:])
        raise ValueError(f"Synthea generation failed (exit {result.returncode}).\n{details}")
    return export


def manifest_config(seed, population, jar_hash, include_faults):
    return {
        "synthea_version": SYNTHEA_VERSION if jar_hash else "external R4 export",
        "jar_sha256": jar_hash,
        "generator_seed": seed if jar_hash else None,
        "assignment_seed": seed,
        "population": population,
        "reference_date": REFERENCE_DAY if jar_hash else None,
        "export_settings": EXPORT_SETTINGS if jar_hash else None,
        "mapping_version": MAPPING_VERSION,
        "fault_overlay": include_faults,
    }


def populate(output, export, config):
    records, registry = import_population(export, seed=config["assignment_seed"], population=config["population"])
    demo = json.loads((DATASET / "scenarios.json").read_text(encoding="utf-8"))["patients"]
    patients = {**{key: {"birth_date": value["birth_date"]} for key, value in demo.items()}, **registry}
    clinical_entries = sum(len(bundle["entry"]) - 3 for _, bundle in records)
    if clinical_entries <= 0:
        raise ValueError("Synthea import found no supported clinical evidence")
    ownership = {f"HIP-{hip}": sum(number == hip for number, _ in records) for hip in BUNDLED_HIPS}
    if config["population"] >= 100 and not all(ownership.values()):
        raise ValueError("The research cohort must include clinical ownership across all four HIPs")
    records = list(bundles()) + records
    answer_key = None
    if config["fault_overlay"]:
        records, answer_key = apply_faults(records)

    for hip, bundle in records:
        patient = bundle["id"].split("-")[1]
        scoped = source_evidence({
            "hip_id": f"HIP-{hip}", "status": "success", "records": bundle,
        }, sorted(CATEGORIES), patient_key=patient)
        if not config["fault_overlay"] and any(state["quarantined"] for state in scoped["category_states"].values()):
            raise ValueError(f"Unexpected malformed clinical entries in {bundle['id']}")
    generate(output, records)
    write_json(output / "patient_registry.json", {"schema_version": 1, "patients": patients})
    write_json(output / "evaluation_identities.json", {
        "schema_version": 1, "synthetic_only": True,
        "identities": {f"P{key}": f"SYN-FINGERPRINT-P{key}" for key in patients},
    })
    if answer_key is not None:
        write_json(output / "fault_scenarios.json", answer_key)

    verified = build_manifest(output, numbers=BUNDLED_HIPS)
    by_hip = {hip: len(patient_documents) for hip, patient_documents in verified["providers"].items()}
    linked_patients = {patient for documents in verified["providers"].values() for patient in documents}
    if linked_patients != {f"P{number}" for number in patients}:
        raise ValueError("Care contexts and registry do not describe the same patients")
    # Include only relative output paths. Raw Synthea exports remain in scratch storage.
    files = {path.relative_to(output).as_posix(): sha256_file(path) for path in sorted(output.rglob("*.json"))}
    config_json = json.dumps(config, sort_keys=True, separators=(",", ":"))
    manifest = {
        "schema_version": 1, "config": config,
        "config_sha256": hashlib.sha256(config_json.encode("utf-8")).hexdigest(),
        "synthea_patients": len(registry), "demo_patients": len(demo), "documents_by_hip": by_hip,
        "synthea_documents_by_hip": ownership, "synthea_clinical_entries": clinical_entries, "files": files,
    }
    write_json(output / "dataset_manifest.json", manifest)
    return manifest


def publish(output, workspace, manifest):
    if output.exists():
        saved = output / "dataset_manifest.json"
        if (not saved.is_file() or json.loads(saved.read_text(encoding="utf-8")) != manifest
                or any(not (output / name).is_file() or sha256_file(output / name) != digest
                       for name, digest in manifest["files"].items())):
            raise ValueError("Output directory differs from this build. Use a new dataset directory.")
    else:
        workspace.rename(output)


def build_dataset(output, *, jar=None, export_directory=None, seed=DEFAULT_SEED, population=100, include_faults=False):
    if not 1 <= population <= 9900 or not -(2**63) <= seed < 2**63:
        raise ValueError("Population must be 1–9900 and seed must fit a signed 64-bit integer")
    if (jar is None) == (export_directory is None):
        raise ValueError("Choose one Synthea JAR or native FHIR export directory")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    jar = jar.resolve(strict=True) if jar else None
    jar_hash = sha256_file(jar) if jar else None
    if jar_hash and jar_hash != SYNTHEA_SHA256:
        raise ValueError(f"Expected the official Synthea {SYNTHEA_VERSION} release JAR")
    config = manifest_config(seed, population, jar_hash, include_faults)
    with TemporaryDirectory(prefix="echias-build-", dir=output.parent) as scratch:
        work = Path(scratch)
        export = run_synthea(jar, work, seed=seed, population=population) if jar else export_directory.resolve(strict=True)
        workspace = work / "dataset"
        manifest = populate(workspace, export, config)
        publish(output, workspace, manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--jar", type=Path, help="Path to the official Synthea 3.4.0 release JAR")
    inputs.add_argument("--export-dir", type=Path, help="Existing directory of native Synthea FHIR R4 Bundles")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--population", type=int, default=100)
    parser.add_argument("--faults", action="store_true", help="Apply the labeled test-only fault overlay")
    args = parser.parse_args()
    try:
        result = build_dataset(args.output, jar=args.jar, export_directory=args.export_dir, seed=args.seed,
                               population=args.population, include_faults=args.faults)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Dataset build failed: {exc}\n")
    count = sum(result["documents_by_hip"].values())
    print(f"Verified {result['synthea_patients']} Synthea patients, {result['demo_patients']} demo patients, "
          f"and {count} documents in {args.output.resolve()}")
