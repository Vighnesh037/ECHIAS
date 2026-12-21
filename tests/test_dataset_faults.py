import json
from copy import deepcopy
from datetime import datetime, timezone

from clinical.summary import clinical_summary
from clinical.evidence import source_evidence
from patient_generation.generate import bundles
from patient_generation.faults import INVALID_DOCUMENT, STALE_DOCUMENT, apply_faults

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)


def project(hip, bundle, categories):
    return source_evidence(
        {"hip_id": f"HIP-{hip}", "status": "success", "records": bundle},
        categories,
        NOW,
        patient_key=bundle["id"].split("-")[1],
    )


def test_fault_overlay_is_deterministic_and_keeps_canonical_bundles():
    originals = list(bundles())
    snapshot = deepcopy(originals)
    overlaid, answer_key = apply_faults(originals)
    assert originals == snapshot
    assert apply_faults(originals) == (overlaid, answer_key)
    changed = {after["id"] for (_, before), (_, after) in zip(originals, overlaid, strict=True) if before != after}
    assert changed == {STALE_DOCUMENT, INVALID_DOCUMENT}
    assert len({item["id"] for item in answer_key["scenarios"]}) == 12


def test_fault_overlay_keeps_stale_evidence_and_quarantines_wrong_patient_entry():
    overlaid, answer_key = apply_faults(list(bundles()))
    results = {bundle["id"]: (hip, bundle) for hip, bundle in overlaid}
    expected = {item["id"]: item["expected"] for item in answer_key["scenarios"]}
    hip, bundle = results[STALE_DOCUMENT]
    stale = project(hip, bundle, ["recent_findings"])["evidence"]["recent_findings"]
    assert [(row["resource_id"], row["recency"]) for row in stale] == [
        (expected["p3-stale-finding"]["resource_id"], "stale"),
    ]

    hip, bundle = results[INVALID_DOCUMENT]
    scoped = project(hip, bundle, ["allergies"])
    assert scoped["category_states"] == {"allergies": {"state": "returned", "quarantined": 1}}
    assert len(scoped["evidence"]["allergies"]) == 1
    forbidden = expected["p4-wrong-subject-resource"]["withheld_resource_id"]
    encoded = json.dumps(scoped)
    assert forbidden not in encoded
    assert "synthetic-unlinked-subject" not in encoded

    p5_sources = [project(hip, bundle, ["allergies"]) for hip, bundle in overlaid
                  if bundle["id"].split("-")[1] == "P5"]
    assert clinical_summary(p5_sources, ["allergies"], len(p5_sources))["categories"]["allergies"]["status"] == "no_evidence"



def test_fault_answer_key_matches_synthetic_contradictions_and_duplicates():
    overlaid, answer_key = apply_faults(list(bundles()))
    for scenario in answer_key["scenarios"]:
        expected = scenario["expected"]
        if "alert" not in expected and "group" not in expected:
            continue
        categories = scenario["categories"]
        sources = [project(hip, bundle, categories) for hip, bundle in overlaid
                   if bundle["id"].split("-")[1] == scenario["patient_key"]]
        summary = clinical_summary(sources, categories, len(sources))
        if "alert" in expected:
            assert expected["alert"] in {alert["kind"] for alert in summary["alerts"]}
        else:
            groups = summary["categories"][categories[0]]["groups"]
            assert any(group["status"] == expected["group"]
                       and {item["hip_id"] for item in group["provenance"]} == set(expected["hips"])
                       for group in groups)
