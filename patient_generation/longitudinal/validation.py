"""Pinned R4 checks and offline profile receipts for explicitly staged inventories."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from jsonschema import Draft6Validator, validators

from clinical.validate_dataset import (SCHEMA_SHA256, VALIDATOR_SHA256, file_hash,
                                       profile_errors, run_hl7)
from standards.check import ROOT, GUIDES, SCHEMA
from .registry import require

GUIDE = ROOT / GUIDES["6.5.0"]
JAR = ROOT.parent / ".echias_datasets/validator_cli-7.0.1.jar"
GUIDE_DIGEST = "fc5a7a539238fb30dd9134b4c915a62c8bc052db1e5d286af98d74a0a730cafe"


@lru_cache
def r4():
    require(file_hash(ROOT / SCHEMA) == SCHEMA_SHA256, "Wrong R4 schema")
    with ZipFile(ROOT / SCHEMA) as z:
        schema = json.loads(z.read("fhir.schema.json"))
    # In the pinned R4 schema every resource choice has a mutually exclusive
    # resourceType const. Dispatch only that oneOf, preserving the entire branch.
    choices = schema["oneOf"]
    branches = {}
    for ref in choices:
        name = ref["$ref"].split("/")[-1]
        branch = schema["definitions"][name]
        require(branch["properties"]["resourceType"]["const"] == name, "Unsafe schema dispatch")
        branches[name] = branch

    def dispatch(validator, alternatives, instance, parent):
        name = instance.get("resourceType") if isinstance(instance, dict) else None
        if alternatives == choices and isinstance(name, str) and name in branches:
            yield from validator.descend(instance, branches[name])
        else:
            yield from Draft6Validator.VALIDATORS["oneOf"](validator, alternatives, instance, parent)

    return validators.extend(Draft6Validator, {"oneOf": dispatch})(schema)


def check_r4(bundle, key):
    require(not profile_errors(bundle, key, require_consultation=True), "Missing R4 profile")
    r4().validate(bundle)


def inventory_hash(files):
    return sha256("".join(f"{name} {digest}\n" for name, digest in sorted(files.items())).encode()).hexdigest()


def validate_profiles(documents, receipt):
    """Run HL7 on precisely these bytes. Keep the outcomes separate from the immutable cohort."""
    require(file_hash(GUIDE) == GUIDE_DIGEST, "Wrong NRCeS guide")
    require(not receipt.exists(), "Choose a new receipt path")
    receipt.mkdir(parents=True)
    files = {}
    with TemporaryDirectory() as temp:
        inputs = Path(temp) / "inputs"
        inputs.mkdir()
        for row, raw in documents:
            require(sha256(raw).hexdigest() == row["sha256"], "Document digest mismatch")
            files[row["file"]] = row["sha256"]
            with (inputs / Path(row["file"]).name).open("xb") as f:
                f.write(raw)
        outcomes = receipt / "outcomes.json"
        result = run_hl7(JAR, inputs, len(files), "n/a", outcomes, guide=str(GUIDE))
    result.update(implementation_guide="ndhm.in#6.5.0", package_sha256=GUIDE_DIGEST,
                  validator_sha256=VALIDATOR_SHA256, inventory_sha256=inventory_hash(files),
                  outcomes_sha256=file_hash(outcomes))
    with (receipt / "profiles.json").open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    require(not result["has_errors"], "HL7 validation failed. See the separate receipt.")
    return result
