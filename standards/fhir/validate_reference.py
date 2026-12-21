"""Check the ECHIAS reference inventory against the published guide in a separate CLI process."""
import json

from clinical import validate_dataset as validator
from standards.check import GUIDES, ROOT, SCHEMA, pinned_files


def main():
    pinned_files(ROOT, fetch=False, core=False)
    jar = ROOT.parent / ".echias_datasets/validator_cli-7.0.1.jar"
    package = GUIDES["6.5.0"]
    # The existing CLI defaults to the preview. Scope this setting to this invocation.
    original = validator.GUIDE
    try:
        validator.GUIDE = str(ROOT / package)
        report = validator.validate([ROOT.parent], ROOT / SCHEMA, jar)
    finally:
        validator.GUIDE = original

    summary = report["hl7_validation"]
    summary["implementation_guide"] = "ndhm.in#6.5.0"
    summary["validator_sha256"] = validator.VALIDATOR_SHA256
    summary["package_sha256"] = validator.file_hash(ROOT / package)
    print(json.dumps(report, indent=2))
    return int(bool(report["schema_or_declaration_errors"] or summary["has_errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
