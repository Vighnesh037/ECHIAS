"""Evaluate clinical evidence rules with an optional latest-document baseline."""
import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from clinical.evidence import source_evidence
from clinical.summary import clinical_summary
from patient_generation.generate import bundles

AS_OF = datetime(2026, 11, 26, tzinfo=timezone.utc)
SCOPES = {
    "P1": ("allergies", "active_medications"),
    "P2": ("critical_conditions", "active_medications"),
    "P3": ("allergies", "critical_conditions", "active_medications"),
    "P4": ("allergies", "critical_conditions", "active_medications"),
    "P5": ("allergies",),
}
EXPECTED_ALERTS = {
    "P1": ("allergy_medication_review",),
    "P2": ("medication_dose_disagreement",),
    "P3": ("medication_route_disagreement",),
    "P4": ("allergy_status_disagreement",),
    "P5": (),
}
# Each label identifies two consultation resources that report the same finding.
# The codes describe the original fixtures independently of the normalizer.
EXPECTED_REPEATS = (
    ("P2", "critical_conditions", "Condition", "38341003", "59621000"),
    ("P2", "active_medications", "MedicationStatement", "386864001", "386864001"),
    ("P3", "allergies", "AllergyIntolerance", "91935009", "91935009"),
    ("P3", "critical_conditions", "Condition", "195967001", "195967001"),
    ("P3", "active_medications", "MedicationStatement", "372897005", "372897005"),
    ("P3", "active_medications", "MedicationRequest", "372897005", "372897005"),
    ("P4", "critical_conditions", "Condition", "77386006", "77386006"),
    ("P4", "active_medications", "MedicationRequest", "63718003", "63718003"),
)


def score(expected, predicted):
    true_positive = sum((expected & predicted).values())
    expected_count = sum(expected.values())
    predicted_count = sum(predicted.values())
    return {
        "precision": true_positive / predicted_count if predicted_count else None,
        "recall": true_positive / expected_count if expected_count else None,
        "true_positive": true_positive,
        "false_positive": predicted_count - true_positive,
        "false_negative": expected_count - true_positive,
        "expected": expected_count,
        "predicted": predicted_count,
    }


def fixture_resource_id(bundle, resource_type, code):
    matches = []
    for entry in bundle["entry"]:
        item = entry["resource"]
        if item["resourceType"] == resource_type:
            concept = item.get("medicationCodeableConcept", item.get("code", {}))
            if any(coding["code"] == code for coding in concept.get("coding", [])):
                matches.append(item["id"])
    if len(matches) != 1:
        raise ValueError(f"Expected one {resource_type} with code {code} in {bundle['id']}")
    return matches[0]


def expected_duplicates(fixtures):
    labels = Counter()
    for patient, category, resource_type, hip1_code, hip2_code in EXPECTED_REPEATS:
        lineage = tuple(
            (hip, fixture_resource_id(fixtures[patient][hip], resource_type, code))
            for hip, code in (("HIP-1", hip1_code), ("HIP-2", hip2_code))
        )
        labels[patient, category, lineage] += 1
    return labels


def missing_evidence_checks(empty_source, summarize=clinical_summary):
    category = "allergies"
    unavailable = {"hip_id": "HIP-3", "status": "unavailable", "evidence": {category: []}}
    invalid = {"hip_id": "HIP-3", "status": "invalid_response", "evidence": {category: []}}
    scenarios = (
        ("empty", [empty_source], 1, "no_evidence"),
        ("pending", [empty_source], 2, "pending"),
        ("empty_plus_unavailable", [empty_source, unavailable], 2, "unavailable"),
        ("empty_plus_invalid", [empty_source, invalid], 2, "invalid"),
    )
    results = []
    for name, sources, total_sources, expected in scenarios:
        summary = summarize(sources, [category], total_sources)
        result = summary["categories"][category]
        results.append({
            "scenario": name,
            "expected_status": expected,
            "observed_status": result["status"],
            "false_assertion": bool(result["groups"] or summary["alerts"] or result["status"] in {"returned", "assumed_absent"}),
            "correct_status": result["status"] == expected,
        })
    return {
        "scenarios": results,
        "false_empty_to_assertion": sum(check["false_assertion"] for check in results),
        "correct_statuses": sum(check["correct_status"] for check in results),
        "evaluated": len(results),
    }


def evaluate(summarize=clinical_summary):
    fixtures = defaultdict(dict)
    for number, bundle in bundles():
        fixtures[bundle["id"].split("-")[1]][f"HIP-{number}"] = bundle
    if set(fixtures) != set(SCOPES):
        raise ValueError("Fixture patients differ from the labeled evaluation set")

    predicted_alerts = Counter()
    predicted_duplicates = Counter()
    raw_entries = 0
    scoped_records = 0
    evaluation_cases = []
    scoped_sources = {}
    for patient, categories in SCOPES.items():
        documents = fixtures[patient]
        sources = []
        for hip, bundle in documents.items():
            raw_entries += len(bundle["entry"])
            source = source_evidence({
                "hip_id": hip,
                "status": "success",
                "source_file": f"Bundle-{bundle['id']}.json",
                "metadata_status": "verified",
                "records": bundle,
            }, categories, now=AS_OF, patient_key=patient)
            scoped_records += sum(map(len, source["evidence"].values()))
            sources.append(source)
        scoped_sources[patient] = sources
        summary = summarize(sources, categories, len(documents))
        kinds = [alert["kind"] for alert in summary["alerts"]]
        predicted_alerts.update((patient, kind) for kind in kinds)
        for category, section in summary["categories"].items():
            for group in section["groups"]:
                if group["status"] == "duplicate":
                    lineage = tuple(sorted((item["hip_id"], item["resource_id"]) for item in group["provenance"]))
                    predicted_duplicates[patient, category, lineage] += 1
        evaluation_cases.append({
            "patient": patient, "approved_categories": categories, "source_documents": len(documents),
            "expected_alerts": EXPECTED_ALERTS[patient], "observed_alerts": kinds,
        })

    expected = Counter((patient, kind) for patient, kinds in EXPECTED_ALERTS.items() for kind in kinds)
    critical_cases = {patient for patient, kinds in EXPECTED_ALERTS.items() if kinds}
    detected_cases = sum(all(predicted_alerts[patient, kind] for kind in EXPECTED_ALERTS[patient])
                         for patient in critical_cases)
    empty_source = next(source for source in scoped_sources["P5"] if source["hip_id"] == "HIP-1")
    return {
        "as_of": AS_OF.isoformat(),
        "cases": evaluation_cases,
        "conflict_alerts": score(expected, predicted_alerts),
        "duplicate_groups": score(expected_duplicates(fixtures), predicted_duplicates),
        "critical_case_recall": {
            "detected": detected_cases, "expected": len(critical_cases),
            "recall": detected_cases / len(critical_cases),
        },
        "missing_evidence": missing_evidence_checks(empty_source, summarize),
        "exposure": {
            "scoped_evidence_records": scoped_records, "raw_fhir_entries": raw_entries,
            "record_ratio": scoped_records / raw_entries,
        },
    }


def latest_document(sources, categories, total_sources):
    # Pick the newest document containing each category, ignoring older
    # documents. Both arms then use the same alert and grouping logic.
    selected = {source["hip_id"]: {**source, "evidence": {}} for source in sources}
    empty = []
    for category in categories:
        available = [source for source in sources if source["evidence"].get(category)]
        if available:
            source = max(available, key=lambda item: (datetime.fromisoformat(item["document_timestamp"]), item["hip_id"]))
            selected[source["hip_id"]]["evidence"][category] = source["evidence"][category]
        else:
            empty.append(category)
    result = clinical_summary(list(selected.values()), categories, total_sources)
    for category in empty:
        result["categories"][category]["status"] = "assumed_absent"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-only", action="store_true", help="Skip the latest-document comparison")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate() if args.evidence_only else {
        "latest_document_empty_as_absent": evaluate(latest_document), "evidence_state": evaluate(),
    }
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
