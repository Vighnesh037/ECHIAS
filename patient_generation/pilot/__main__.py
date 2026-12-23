"""Reproduce V3 consultations and optionally run the offline HL7 validator."""
import argparse
import json
from pathlib import Path

from clinical.validate_dataset import VALIDATOR_SHA256, file_hash, validate_inventories
from standards.check import GUIDES, ROOT, SCHEMA
from .dataset import COHORT, RECORDS, build, build_cohort, export, verify


def validate(root, paths, outcomes=None):
    guide = ROOT / GUIDES["6.5.0"]
    pins = json.loads((ROOT / "sources.json").read_bytes())["files"]
    expected = next(entry["sha256"] for entry in pins if entry["path"] == GUIDES["6.5.0"])
    if file_hash(guide) != expected:
        raise ValueError("Expected the pinned ABDM 6.5.0 implementation guide")
    jar = ROOT.parent / ".echias_datasets/validator_cli-7.0.1.jar"
    result = validate_inventories([(root, paths)], ROOT / SCHEMA, jar, guide=str(guide),
                                  require_consultation=True, outcomes=outcomes)
    result["hl7_validation"].update(implementation_guide="ndhm.in#6.5.0",
                                    validator_sha256=VALIDATOR_SHA256, package_sha256=expected)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", action="store_true", help="Use all ten V3 patients and 50 visits")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--out", type=Path, help="Write a new directory or verify an identical export")
    target.add_argument("--check", type=Path, help="Verify a previous export (defaults to the committed records)")
    parser.add_argument("--hl7", action="store_true", help="Check R4 and all declared ABDM profiles")
    parser.add_argument("--outcomes", type=Path, help="Preserve HL7 OperationOutcomes at a new path")
    args = parser.parse_args()
    if args.outcomes and (not args.hl7 or args.outcomes.exists()):
        parser.error("Use --outcomes with --hl7 and a new output path")
    root = (args.out or args.check or (COHORT if args.cohort else RECORDS)).resolve()
    files = build_cohort() if args.cohort else build()
    paths = export(root, files) if args.out else verify(root, files)
    if args.hl7:
        result = validate(root, paths, args.outcomes)
        print(json.dumps(result, indent=2))
        return int(bool(result["schema_or_declaration_errors"] or result["hl7_validation"]["has_errors"]))
    print(f"Verified {len(paths)} synthetic visits in {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
