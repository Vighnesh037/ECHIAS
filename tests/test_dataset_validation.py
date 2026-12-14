import json

import pytest

from clinical.validate_dataset import DEFINITION, inventory, outcome_summary, profile_errors
from providers.config import HIP_NUMBERS, data_directory


def test_inventory_compares_every_hip_to_its_own_files(tmp_path):
    for number in HIP_NUMBERS:
        folder = data_directory(number, tmp_path)
        folder.mkdir(parents=True)
        name = f"SYN-P1-HIP{number}-OPConsultRecord-01"
        (folder / "documents.json").write_text(json.dumps([name]))
        (folder / f"Bundle-{name}.json").write_text("{}")
    assert len(inventory(tmp_path)) == 4
    (folder / "Bundle-unlisted.json").write_text("{}")
    with pytest.raises(ValueError, match="disagree with the document inventory"):
        inventory(tmp_path)


def test_reference_consultation_requires_each_declared_profile():
    document = "SYN-P5-HIP1-OPConsultRecord-01"
    composition = {"resourceType": "Composition", "meta": {"profile": [DEFINITION + "OPConsultRecord"]}}
    bundle = {"resourceType": "Bundle", "type": "document", "id": document, "meta": {"profile": [DEFINITION + "DocumentBundle"]},
              "entry": [{"resource": composition}, {"resource": {"resourceType": "Patient"}}]}
    assert profile_errors(bundle, document) == ["Missing declared study profile for Patient"]
    bundle["entry"][1]["resource"]["meta"] = {"profile": [DEFINITION + "Patient"]}
    assert profile_errors(bundle, document) == []
    assert profile_errors(bundle, "SYN-P6-HIP1-OPConsultRecord-01") == [
        "Document identity differs from its inventory entry"
    ]
    bundle["type"] = "collection"
    assert profile_errors(bundle, document) == ["Expected a document Bundle in the provider inventory"]


def test_validator_counts_each_outcome_and_groups_errors_without_exporting_patient_details():
    issue = {"severity": "error", "code": "structure", "diagnostics": "test detail",
             "extension": [{"url": "http://hl7.org/fhir/StructureDefinition/operationoutcome-message-id",
                            "valueCode": "EXAMPLE"}]}
    outcome = {"resourceType": "OperationOutcome", "issue": [issue]}
    report = {"resourceType": "Bundle", "entry": [{"resource": outcome}, {"resource": outcome}]}
    assert outcome_summary(report, 2) == {
        "documents": 2, "issues": {"error": 2}, "issue_groups": {"error/EXAMPLE": 2}, "has_errors": True,
    }
    with pytest.raises(ValueError, match="every input"):
        outcome_summary(report, 3)
    outcome["issue"][0]["severity"] = "information"
    assert not outcome_summary(outcome, 1)["has_errors"]
