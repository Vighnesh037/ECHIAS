"""Patient access summaries and safety-reviewed notifications in the authenticated portal."""
from hashlib import sha256
from time import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from clinician_auth import Patient, Reviewer, require_patient, require_reviewer
from emergency_cases import CaseReason, access_deadline
from emergency_evidence import CATEGORIES
from emergency_store import canonical, case_binding, case_history, load_case, record_event, timestamp, transaction

router = APIRouter(tags=["patient accountability"])
NOTICE_EVENTS = {"patient_notification_deferred", "patient_notification_released", "patient_notification_read"}


class SafetyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: CaseReason


def integrity_failure():
    return HTTPException(503, detail="Patient access history could not be verified")


def accountability_case(db, case_id):
    try:
        case = load_case(db, case_id)
    except (ValueError, RecursionError) as exc:
        raise integrity_failure() from exc
    if case is None:
        return None
    if (not isinstance(case, dict) or case.get("case_id") != str(case_id)
            or not all(isinstance(case.get(field), str) and case[field]
                       for field in ("patient_key", "facility_id", "requester_id"))
            or case.get("purpose") != "emergency_care"):
        raise integrity_failure()
    return case


def disclosure_summary(case, events):
    """Only a successful provider response that passed a disclosure check counts."""
    created = events[0]
    binding = created["details"].get("case_binding")
    if (created["event"] != "case_created" or created["actor_id"] != case["requester_id"]
            or ("case_binding" in created["details"] and binding != case_binding(case))):
        raise integrity_failure()
    scope = None
    categories = set()
    first = last = None
    for event in events:
        if event["event"] == "retrieval_started":
            scope = event["details"].get("categories")
            if (event["actor_id"] != case["requester_id"] or not isinstance(scope, list) or not scope
                    or not all(isinstance(item, str) and item in CATEGORIES for item in scope)):
                raise integrity_failure()
        elif event["event"] in ("retrieval_progress", "retrieval_finished"):
            sources = event["details"].get("sources")
            if not isinstance(sources, list) or not all(isinstance(source, dict) for source in sources):
                raise integrity_failure()
            if any(source.get("status") == "success" for source in sources):
                if scope is None or event["actor_id"] != case["requester_id"]:
                    raise integrity_failure()
                categories.update(scope)
                last = event["timestamp"]
                if first is None:
                    first = last
    if first is None:
        return None
    return {"case_id": case["case_id"], "facility_id": case["facility_id"], "purpose": "emergency_care",
            "first_access_at": first, "last_access_at": last, "categories": sorted(categories)}


def notice_digest(case, notice, summary):
    # After release the recipient and exact patient-visible summary are fixed.
    # Free-text safety notes stay in the restricted decision row.
    content = [case_binding(case), dict(notice), summary if notice["released_at"] else None]
    return sha256(canonical(content).encode("utf-8")).hexdigest()


def verified_access(db, case):
    history = case_history(db, case["case_id"])
    if not history["chain_valid"]:
        raise integrity_failure()
    events = history["events"]
    summary = disclosure_summary(case, events)
    notice = db.execute("SELECT * FROM patient_notifications WHERE case_id = ?", (case["case_id"],)).fetchone()
    last = next((item for item in reversed(events) if item["event"] in NOTICE_EVENTS), None)
    if (last is None) != (notice is None):
        raise integrity_failure()
    if notice and (not summary or last["details"].get("decision_digest") != notice_digest(case, notice, summary)):
        raise integrity_failure()
    return summary, notice


def owned_case(db, case_id, patient_key):
    case = accountability_case(db, case_id)
    if case is None or case.get("patient_key") != patient_key:
        raise HTTPException(404, detail="Access entry not found")
    return case


def receipt(notice):
    return {"released_at": notice["released_at"], "read_at": notice["read_at"]}


def released_access(db, case_id, patient_key):
    case = owned_case(db, case_id, patient_key)
    summary, notice = verified_access(db, case)
    if not notice or not notice["released_at"]:
        raise HTTPException(404, detail="Access entry not found")
    return {**summary, "notification": receipt(notice)}


def record_decision(db, case, summary, actor_id, event):
    notice = db.execute("SELECT * FROM patient_notifications WHERE case_id = ?", (case["case_id"],)).fetchone()
    record_event(db, case["case_id"], actor_id, event, decision_digest=notice_digest(case, notice, summary))
    return notice


@router.get("/patient/access-history")
def patient_access_history(response: Response, patient: Patient = Depends(require_patient)):
    accesses = []
    with transaction() as db:
        for row in db.execute("SELECT id FROM cases WHERE json_extract(body, '$.patient_key') = ?",
                              (patient.patient_key,)):
            case = owned_case(db, row["id"], patient.patient_key)
            summary, notice = verified_access(db, case)
            if notice and notice["released_at"]:
                accesses.append({**summary, "notification": receipt(notice)})
    response.headers["Cache-Control"] = "no-store"
    return {"accesses": sorted(accesses, key=lambda item: (item["last_access_at"], item["case_id"]), reverse=True)}


@router.post("/patient/notifications/{case_id}/read")
def acknowledge_notification(case_id: UUID, response: Response, patient: Patient = Depends(require_patient)):
    with transaction(write=True) as db:
        case = owned_case(db, case_id, patient.patient_key)
        summary, notice = verified_access(db, case)
        if not notice or not notice["released_at"]:
            raise HTTPException(404, detail="Access entry not found")
        if not notice["read_at"]:
            db.execute("UPDATE patient_notifications SET read_at = ? WHERE case_id = ?", (timestamp(), str(case_id)))
            notice = record_decision(db, case, summary, "patient_portal", "patient_notification_read")
        response.headers["Cache-Control"] = "no-store"
        return receipt(notice)


@router.get("/review/notifications")
def notification_queue(response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    pending = []
    with transaction() as db:
        for row in db.execute("SELECT id FROM cases WHERE json_extract(body, '$.facility_id') = ?",
                              (reviewer.facility_id,)):
            case = accountability_case(db, row["id"])
            if case["requester_id"] == reviewer.reviewer_id:
                continue
            summary, notice = verified_access(db, case)
            if summary and (not notice or not notice["released_at"]):
                pending.append({**summary, "patient_key": case["patient_key"],
                                "release_ready": not access_deadline(db, case, int(time())),
                                "deferred_at": notice["deferred_at"] if notice else None,
                                "defer_reason": notice["defer_reason"] if notice else None})
    response.headers["Cache-Control"] = "no-store"
    return {"notifications": sorted(pending, key=lambda item: (item["first_access_at"], item["case_id"]))}


def reviewable_case(db, case_id, reviewer):
    case = accountability_case(db, case_id)
    if case is None or case.get("facility_id") != reviewer.facility_id:
        raise HTTPException(404, detail="Notification not found")
    if case["requester_id"] == reviewer.reviewer_id:
        raise HTTPException(403, detail="An independent institutional reviewer is required")
    summary, notice = verified_access(db, case)
    if not summary:
        raise HTTPException(409, detail="No successful emergency disclosure has been recorded")
    return case, summary, notice


@router.post("/review/notifications/{case_id}/release")
def release_notification(case_id: UUID, request: SafetyDecision, response: Response,
                         reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        case, summary, notice = reviewable_case(db, case_id, reviewer)
        if notice and notice["released_at"]:
            if notice["released_by"] == reviewer.reviewer_id and notice["release_reason"] == request.reason:
                return receipt(notice)
            raise HTTPException(409, detail="A release decision is already recorded")
        if access_deadline(db, case, int(time())):
            raise HTTPException(409, detail="Emergency access must end before releasing a notification")
        db.execute("INSERT INTO patient_notifications(case_id, released_at, released_by, release_reason) "
                   "VALUES (?, ?, ?, ?) ON CONFLICT(case_id) DO UPDATE SET released_at = excluded.released_at, "
                   "released_by = excluded.released_by, release_reason = excluded.release_reason",
                   (str(case_id), timestamp(), reviewer.reviewer_id, request.reason))
        return receipt(record_decision(db, case, summary, reviewer.reviewer_id, "patient_notification_released"))


@router.post("/review/notifications/{case_id}/defer")
def defer_notification(case_id: UUID, request: SafetyDecision, response: Response,
                       reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        case, summary, notice = reviewable_case(db, case_id, reviewer)
        if notice and notice["released_at"]:
            raise HTTPException(409, detail="The patient notification has already been released")
        if notice and notice["deferred_by"] == reviewer.reviewer_id and notice["defer_reason"] == request.reason:
            return {"deferred_at": notice["deferred_at"]}
        db.execute("INSERT INTO patient_notifications(case_id, deferred_at, deferred_by, defer_reason) "
                   "VALUES (?, ?, ?, ?) ON CONFLICT(case_id) DO UPDATE SET deferred_at = excluded.deferred_at, "
                   "deferred_by = excluded.deferred_by, defer_reason = excluded.defer_reason",
                   (str(case_id), timestamp(), reviewer.reviewer_id, request.reason))
        notice = record_decision(db, case, summary, reviewer.reviewer_id, "patient_notification_deferred")
        return {"deferred_at": notice["deferred_at"]}
