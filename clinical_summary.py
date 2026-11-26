"""Group scoped synthetic evidence and retain provenance for every assertion."""

from datetime import datetime, timezone
from decimal import Decimal

from emergency_evidence import SNOMED

PENICILLIN = (SNOMED, "91936005")
NO_KNOWN_ALLERGY = (SNOMED, "716186003")
AMOXICILLIN = (SNOMED, "372687004")
DEMO_EQUIVALENCES = {
    (SNOMED, "764146007"): PENICILLIN,
    (SNOMED, "59621000"): (SNOMED, "38341003"),
}


def code_keys(codings, *, normalize=False):
    keys = {(item["system"], item["code"]) for item in codings}
    if normalize:
        keys = {DEMO_EQUIVALENCES.get(key, key) for key in keys}
    return tuple(sorted(keys))


def provenance(source, item):
    return {
        "hip_id": source["hip_id"], "document_id": source.get("document_id"),
        "source_file": source.get("source_file"), "resource_id": item["resource_id"],
        "document_version": source.get("document_version"),
        "document_timestamp": source.get("document_timestamp"),
        "resource_version": item.get("resource_version"), "resource_last_updated": item.get("resource_last_updated"),
        "recorded_at": item.get("recorded_at"), "recency": item.get("recency", "unknown"),
    }


def dose_signature(item):
    doses = set()
    for dose in item.get("doses", []):
        unit, amount = dose["unit"], Decimal(str(dose["value"]))
        doses.add(("mg", amount * 1000) if unit == "g" else (unit, amount))
    return tuple(sorted(doses))


def qualifiers(item):
    return (
        code_keys(item.get("clinical_status", [])), code_keys(item.get("verification_status", [])),
        item.get("criticality"), item.get("status"), code_keys(item.get("routes", [])),
        dose_signature(item),
        item.get("dosage_route_conflict", False), item.get("value"), item.get("unit"),
    )


def grouped_claims(entries):
    groups = {}
    for source, item in entries:
        if not item["code"]:
            continue
        observed = item.get("observed_at")
        instant = datetime.fromisoformat(observed).astimezone(timezone.utc) if observed else None
        key = (item["resource_type"], code_keys(item["code"], normalize=True), instant)
        groups.setdefault(key, []).append((source, item))
    return groups


def category_summary(category, sources, total_sources):
    entries = []
    invalid, unavailable, empty = [], [], []
    for source in sources:
        hip = source["hip_id"]
        if source["status"] != "success":
            (invalid if source["status"] == "invalid_response" else unavailable).append(hip)
            continue
        records = source["evidence"].get(category, [])
        entries.extend((source, record) for record in records)
        state = source.get("category_states", {}).get(category, {})
        if state.get("quarantined"):
            invalid.append(hip)
        elif not records:
            empty.append(hip)

    pending = max(0, total_sources - len(sources))
    if entries:
        status = "stale" if all(item.get("recency") == "stale" for _, item in entries) else "returned"
    elif pending:
        status = "pending"
    elif invalid:
        status = "invalid"
    elif unavailable or not sources:
        status = "unavailable"
    else:
        status = "no_evidence"

    groups = []
    for claims in grouped_claims(entries).values():
        signatures = {qualifiers(item) for _, item in claims}
        kind = "disagreement" if len(signatures) > 1 else "duplicate" if len(claims) > 1 else "single"
        item = claims[0][1]
        label = ", ".join(code.get("display") or code["code"] for code in item["code"])
        groups.append({
            "label": label, "status": kind,
            "provenance": [provenance(source, record) for source, record in claims],
        })
    return {
        "status": status, "groups": groups, "pending_source_count": pending,
        "empty_sources": empty, "invalid_sources": invalid, "unavailable_sources": unavailable,
    }


def has_code(item, target):
    return target in code_keys(item["code"], normalize=True)


def reported_allergy(item):
    # Evidence marked refuted or entered in error cannot support a disagreement alert.
    excluded = {"refuted", "entered-in-error"}
    return (bool(item["code"]) and not has_code(item, NO_KNOWN_ALLERGY)
            and not any(code["code"] in excluded for code in item.get("verification_status", [])))


def safety_alerts(sources, categories):
    entries = {category: [(source, item) for source in sources if source["status"] == "success"
                         for item in source["evidence"].get(category, [])] for category in categories}
    allergies = entries.get("allergies", [])
    medications = entries.get("active_medications", [])
    alerts = []

    def alert(kind, label, category, claims):
        alerts.append({
            "kind": kind, "label": label, "category": category,
            "provenance": [provenance(source, item) for source, item in claims],
        })

    negative_allergy = [(s, i) for s, i in allergies if has_code(i, NO_KNOWN_ALLERGY)
                        and not any(c["code"] in ("refuted", "entered-in-error") for c in i.get("verification_status", []))]
    positive_allergy = [(s, i) for s, i in allergies if reported_allergy(i)]
    if negative_allergy and positive_allergy:
        alert("allergy_status_disagreement", "Sources record both an allergy and no known allergy.",
              "allergies", negative_allergy + positive_allergy)

    penicillin = [(source, item) for source, item in positive_allergy if has_code(item, PENICILLIN)]
    amoxicillin = [(source, item) for source, item in medications
                   if item["resource_type"] == "MedicationRequest" and has_code(item, AMOXICILLIN)]
    if penicillin and amoxicillin:
        alert("allergy_medication_review", "Sources record penicillin allergy and an amoxicillin order.",
              "active_medications", penicillin + amoxicillin)

    for claims in grouped_claims(medications).values():
        dosed = [(source, item) for source, item in claims if item.get("doses")]
        doses = {dose_signature(item) for _, item in dosed}
        if len(doses) > 1 and len({source["hip_id"] for source, _ in dosed}) > 1:
            alert("medication_dose_disagreement", "Sources record different doses for the same medication.",
                  "active_medications", dosed)
        route_conflict = [(source, item) for source, item in claims if item.get("dosage_route_conflict")]
        if route_conflict:
            alert("medication_route_disagreement", "Recorded route fields disagree for this medication.",
                  "active_medications", route_conflict)
    return alerts


def clinical_summary(sources, categories, total_sources):
    return {
        "categories": {category: category_summary(category, sources, total_sources) for category in categories},
        "alerts": safety_alerts(sources, categories),
    }
