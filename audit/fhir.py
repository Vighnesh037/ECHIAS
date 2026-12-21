"""FHIR R4 representations of a verified clinician-visible audit history."""
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException
from fastapi.responses import JSONResponse


BASE = "https://echias.example"
INITIATED_EVENTS = {
    "case_created", "case_approved", "case_denied", "case_revoked", "case_closed", "scope_requested", "token_issued",
    "fallback_activated", "fallback_denied", "fallback_reviewed", "coverage_restored",
    "token_use_denied", "retrieval_started", "audit_export_prepared",
}


class FHIRResponse(JSONResponse):
    media_type = "application/fhir+json"


def reference(system, value):
    return {"identifier": {"system": f"{BASE}/{system}", "value": value}}


def recorded_instant(timestamp):
    try:
        moment = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if moment.tzinfo is not None:
            return moment.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        pass
    raise HTTPException(503, detail="An audit event has an invalid recorded time")


def audit_bundle(history):
    if not history["chain_valid"]:
        raise HTTPException(503, detail="Case audit history failed integrity verification")
    exported = datetime.now(timezone.utc).isoformat()
    bundle = {"resourceType": "Bundle", "type": "collection", "timestamp": exported}
    entries = []
    for event in history["events"]:
        digest = event["digest"]
        audit_id = uuid5(NAMESPACE_URL, f"{BASE}/audit-events/{digest}")
        audit = {
            "resourceType": "AuditEvent", "id": str(audit_id),
            "type": {"system": "http://dicom.nema.org/resources/ontology/DCM",
                     "code": "110100", "display": "Application Activity"},
            "subtype": [{"system": f"{BASE}/audit-event-kind", "code": event["event"]}],
            "recorded": recorded_instant(event["timestamp"]),
            "agent": [{"who": reference("actors", event["actor_id"]), "requestor": event["event"] in INITIATED_EVENTS}],
            "source": {"observer": reference("systems", "federation-api")},
            "entity": [{"what": reference("emergency-cases", history["case_id"])}],
        }
        # Each export is a new transformation of the same canonical source.
        provenance_id = uuid4()
        provenance = {
            "resourceType": "Provenance", "id": str(provenance_id),
            "target": [{"reference": audit_id.urn}], "recorded": exported,
            "activity": {"text": "FHIR R4 audit projection"},
            "agent": [{"who": reference("systems", "audit-exporter")}],
            "entity": [{"role": "source", "what": reference("canonical-audit-sha256", digest)}],
        }
        entries.append({"fullUrl": audit_id.urn, "resource": audit})
        entries.append({"fullUrl": provenance_id.urn, "resource": provenance})
    if entries:
        bundle["entry"] = entries
    return bundle
