"""Publish a clean offline study cohort only after the preceding stage has passed."""
import argparse
from importlib.metadata import version
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from clinical.validate_dataset import file_hash, outcome_summary, VALIDATOR_SHA256
from patient_generation.pilot.dataset import encode
from . import postgres
from .dataset import build, BASE, VERSION
from .registry import require
from .validation import GUIDE_DIGEST, validate_profiles


def profiles(path, manifest):
    report = json.loads((path / "profiles.json").read_bytes())
    require(report["inventory_sha256"] == manifest["inventory_sha256"] and
            report["outcomes_sha256"] == file_hash(path / "outcomes.json") and
            report["package_sha256"] == GUIDE_DIGEST and report["validator_sha256"] == VALIDATOR_SHA256 and
            report["implementation_guide"] == "ndhm.in#6.5.0" and report["terminology"] == "n/a",
            "Profile receipt does not cover this inventory")
    actual = outcome_summary(json.loads((path / "outcomes.json").read_bytes()), manifest["counts"]["documents"])
    require(not actual["has_errors"] and all(report[k] == v for k,v in actual.items()), "Invalid outcomes")
    return report


def gate(root, stage):
    receipt = json.loads((root / "validation.json").read_bytes())
    path = root / "dataset/manifest.json"
    manifest = json.loads(path.read_bytes())
    require(manifest["dataset"] == VERSION and manifest["stage"] == stage and
            receipt["manifest_sha256"] == file_hash(path) and receipt["stage"] == stage and
            receipt["postgres"]["operations"]["provider_documents"] == manifest["counts"]["documents"] and
            receipt["r4_documents"] == manifest["counts"]["documents"] and receipt["reproduced"] is True,
            "Missing or mismatched validation gate")
    require(profiles(root / "profiles", manifest) == receipt["profiles"], "Changed profile receipt")
    return manifest


def previous(root):
    baseline = gate(root, "B")
    actual, _ = build(root / "dataset", "B", schema=False)
    require(actual == baseline, "Stage B regeneration mismatch")
    return baseline


def publish(target, stage, prior=None, reuse=None):
    require(not target.exists(), "Output exists. Use --check or supply a new directory.")
    baseline = previous(prior) if stage == "C" else None
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        staging = Path(tmp) / "publish"
        root = staging / "dataset"
        manifest, seed = build(root, stage, write=True)
        if baseline:
            for name, digest in baseline["files"].items():
                if name.startswith(("source/", "truth/patients/")) or "/data/Bundle-" in name:
                    require(manifest["files"][name] == digest, "Intermediate patient drift")
        check = staging / "profiles"
        if reuse:
            profiles(reuse, manifest)
            check.mkdir()
            for name in ("profiles.json", "outcomes.json"):
                (check / name).write_bytes((reuse / name).read_bytes())
        else:
            documents = ((dict(file=k, sha256=v), (root / k).read_bytes())
                         for k, v in manifest["files"].items() if "/data/Bundle-" in k)
            validate_profiles(documents, check)
        report = profiles(check, manifest)
        require(build(root, stage, schema=False)[0] == manifest, "Regeneration drift")
        receipt = dict(stage=stage, reproduced=True, manifest_sha256=file_hash(root / "manifest.json"),
                       r4_documents=manifest["counts"]["documents"], profiles=report, postgres=postgres.check(seed),
                       python=platform.python_version(), dependencies={n:version(n) for n in
                           ("numpy", "psycopg", "jsonschema", "pydantic", "fastapi")},
                       generator={p.name:file_hash(p) for p in sorted(BASE.glob("*.py"))})
        (staging / "validation.json").write_bytes(encode(receipt))
        gate(staging, stage)
        staging.rename(target)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["B", "C"], required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="New output directory. Requires Docker and pinned FHIR artifacts.")
    action.add_argument("--check", type=Path, help="Read-only regeneration, R4 and saved receipt verification")
    parser.add_argument("--previous", type=Path, help="Verified Stage B directory required to produce Stage C")
    parser.add_argument("--reuse-profiles", type=Path, help="Local trusted profile receipt for identical bytes")
    args = parser.parse_args()
    if args.check:
        if args.previous or args.reuse_profiles:
            parser.error("--check accepts only --stage and an existing directory")
        result = gate(args.check, args.stage)
        require(result == build(args.check / "dataset", args.stage)[0], "Inventory changed")
    else:
        if (args.stage == "C") != bool(args.previous):
            parser.error("Specify --previous only and always for Stage C generation")
        result = publish(args.out.resolve(), args.stage, args.previous, args.reuse_profiles)
    print(json.dumps({k:result[k] for k in ("stage","counts","providers","inventory_sha256")}, indent=2))


if __name__ == "__main__":
    main()
