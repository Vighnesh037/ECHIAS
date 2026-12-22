"""Validate synthetic provider inventories against FHIR R4 and their declared profiles."""
import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from jsonschema import Draft6Validator

from providers.config import HIP_NUMBERS, data_directory, dataset_root, document_ids

VALIDATOR_SHA256 = "1178b6a3a3fe98d9cd9545cadee505274967332466001d857e4d8bed7138a5bc"
SCHEMA_SHA256 = "75e5560da3cf503895a44c8ca7af17a83b4cca6c2cb5ba1883d2aec0d1cb5ac6"
GUIDE = "ndhm.in#7.0.0"
DEFINITION = "https://nrces.in/ndhm/fhir/r4/StructureDefinition/"


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inventory(root):
    paths = []
    for hip in HIP_NUMBERS:
        directory = data_directory(hip, root)
        listed = [directory / f"Bundle-{doc}.json" for doc in document_ids(hip, directory)]
        if set(listed) != set(directory.glob("Bundle-*.json")):
            raise ValueError(f"HIP-{hip} files disagree with the document inventory in {root}")
        paths.extend(listed)
    if not paths:
        raise ValueError(f"No provider documents found in {root}")
    return paths


def profile_errors(bundle, document, *, require_consultation=False):
    """Keep reference consultations tied to the profiles the generator promises."""
    if bundle.get("id") != document or bundle.get("resourceType") != "Bundle":
        return ["Document identity differs from its inventory entry"]
    if bundle.get("type") != "document":
        return ["Expected a document Bundle in the provider inventory"]
    if not require_consultation:
        _, patient, provider, *_ = document.split("-")
        if patient not in {"P1", "P2", "P3", "P4", "P5"} or provider not in {"HIP1", "HIP2"}:
            return []
    errors = []
    for resource in [bundle, *(e.get("resource", {}) for e in bundle.get("entry", []))]:
        kind = resource.get("resourceType", "")
        expected = {"Bundle": "DocumentBundle", "Composition": "OPConsultRecord"}.get(kind, kind)
        if DEFINITION + expected not in resource.get("meta", {}).get("profile", []):
            errors.append(f"Missing declared study profile for {kind}")
    return errors


def outcome_summary(result, expected):
    outcomes = ([e.get("resource", {}) for e in result.get("entry", [])]
                if result.get("resourceType") == "Bundle" else [result])
    if len(outcomes) != expected or any(o.get("resourceType") != "OperationOutcome" or not o.get("issue") for o in outcomes):
        raise ValueError("HL7 Validator did not return an OperationOutcome for every input")
    severity = Counter()
    diagnostics = Counter()
    for outcome in outcomes:
        for issue in outcome["issue"]:
            level = issue["severity"]
            if level not in {"fatal", "error", "warning", "information", "success"}:
                raise ValueError("Unrecognized HL7 issue severity")
            severity[level] += 1
            if level in {"fatal", "error", "warning"}:
                code = next((e["valueCode"] for e in issue.get("extension", [])
                             if e.get("url", "").endswith("operationoutcome-message-id") and "valueCode" in e),
                            issue.get("code", "unspecified"))
                diagnostics[level + "/" + code] += 1
    return {"documents": len(outcomes), "issues": dict(severity), "issue_groups": dict(sorted(diagnostics.items())),
            "has_errors": bool(severity["error"] or severity["fatal"])}


def run_hl7(jar, staged, expected, terminology, outcomes_path, *, guide=None):
    if file_hash(jar) != VALIDATOR_SHA256:
        raise ValueError("Expected official HL7 Validator CLI 7.0.1")
    guide = guide or GUIDE
    report = staged.parent / "outcomes.json"
    command = ["java", "-Xmx2g", "-Djava.net.preferIPv4Stack=true", "-jar", str(jar.resolve()),
               str(staged), "-version", "4.0.1", "-ig", guide, "-tx", terminology, "-output", str(report)]
    run = subprocess.run(command, stdout=sys.stderr, stderr=sys.stderr, timeout=1800)
    if not report.is_file():
        raise ValueError(f"HL7 Validator exited {run.returncode} without a result")
    raw = report.read_bytes()
    if outcomes_path:
        with outcomes_path.open("xb") as stream:
            stream.write(raw)
    stats = outcome_summary(json.loads(raw), expected)
    if run.returncode and not stats["has_errors"]:
        raise ValueError(f"HL7 Validator returned incomplete results (exit {run.returncode})")
    return {**stats, "validator_version": "7.0.1", "implementation_guide": guide, "terminology": terminology}


def validate(roots, schema_path, jar=None, terminology="n/a", outcomes=None):
    return validate_inventories(((root, inventory(root)) for root in roots), schema_path, jar, terminology, outcomes)


def validate_inventories(datasets, schema_path, jar=None, terminology="n/a", outcomes=None, *,
                         guide=None, require_consultation=False):
    """Validate explicitly indexed exports as well as the original provider directories."""
    if not jar and (terminology != "n/a" or outcomes):
        raise ValueError("Terminology and OperationOutcome options require the HL7 Validator JAR")
    schema_digest = file_hash(schema_path)
    if schema_digest != SCHEMA_SHA256:
        raise ValueError("Expected the pinned official HL7 FHIR R4 4.0.1 schema archive")
    with ZipFile(schema_path) as archive:
        schema = json.loads(archive.read("fhir.schema.json"))
    if schema.get("id") != "http://hl7.org/fhir/json-schema/4.0":
        raise ValueError("Expected the HL7 FHIR R4 JSON schema archive")
    validator = Draft6Validator(schema)
    report = {"fhir_version": "4.0.1", "schema_sha256": schema_digest, "datasets": [],
              "schema_or_declaration_errors": [], "hl7_validation": None}
    seen = set()
    with TemporaryDirectory(prefix="echias-validator-") as scratch:
        staged = Path(scratch) / "inputs"
        staged.mkdir()
        for root, paths in datasets:
            if not paths:
                raise ValueError(f"No provider documents found in {root}")
            build = hashlib.sha256()
            for path in sorted(paths):
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                build.update(f"{path.relative_to(root).as_posix()} {digest}\n".encode())
                document = path.stem.removeprefix("Bundle-")
                if (document, digest) in seen:
                    continue
                seen.add((document, digest))
                bundle = json.loads(raw)
                failures = [f"{error.json_path} ({error.validator})" for error in validator.iter_errors(bundle)]
                if not failures:
                    failures = profile_errors(bundle, document, require_consultation=require_consultation)
                if failures:
                    report["schema_or_declaration_errors"].append({"document": document, "sha256": digest, "errors": failures})
                if jar:
                    (staged / f"{document}-{digest}.json").write_bytes(raw)
            report["datasets"].append({"name": root.name, "documents": len(paths), "inventory_sha256": build.hexdigest()})
        report["unique_documents"] = len(seen)
        if jar:
            report["hl7_validation"] = run_hl7(jar, staged, len(seen), terminology, outcomes, guide=guide)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("datasets", nargs="*", type=Path, default=[dataset_root()])
    parser.add_argument("--schema", type=Path, required=True, help="HL7 R4 fhir.schema.zip")
    parser.add_argument("--validator-jar", type=Path, help="Run pinned HL7 CLI with the ABDM implementation guide")
    parser.add_argument("--tx", default="n/a", help="Terminology service URL (default: no remote terminology)")
    parser.add_argument("--outcomes", type=Path, help="Keep the full HL7 OperationOutcome JSON at this new path")
    args = parser.parse_args()
    if args.outcomes and args.outcomes.exists():
        parser.error("Choose a new OperationOutcome output path")
    try:
        report = validate([d.resolve() for d in args.datasets], args.schema, args.validator_jar, args.tx, args.outcomes)
    except (ValueError, OSError, BadZipFile, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"Validation incomplete: {exc}\n")
    print(json.dumps(report, indent=2))
    return int(bool(report["schema_or_declaration_errors"] or (report["hl7_validation"] or {}).get("has_errors")))


if __name__ == "__main__":
    sys.exit(main())
