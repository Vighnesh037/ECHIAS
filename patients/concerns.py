"""Patient concerns and independent facility review of released emergency access."""
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from clinician_auth import Patient, Reviewer, require_patient, require_reviewer
from emergency_cases import CaseReason
from emergency_store import canonical, case_history, record_event, timestamp, transaction
from patients.history import accountability_case, released_access

router = APIRouter(tags=["patient concerns"])
SUBMITTED = "patient_concern_submitted"
REVIEWED = "patient_concern_reviewed"
SUBMISSION_FIELDS = ("id", "case_id", "patient_key", "facility_id", "category", "message", "submitted_at")
REVIEW_FIELDS = ("reviewer_id", "outcome", "review_reason", "reviewed_at")


class ConcernRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: UUID
    category: Literal["unrecognized_access", "incorrect_information", "other"]
    message: CaseReason


class ConcernReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["explained", "correction_requested", "referred_for_investigation"]
    reason: CaseReason


def ticket_digest(row, event):
    fields = SUBMISSION_FIELDS if event == SUBMITTED else SUBMISSION_FIELDS + REVIEW_FIELDS
    values = [row[key] for key in fields]
    if not all(isinstance(value, str) and value for value in values):
        raise HTTPException(503, detail="Concern history could not be verified")
    return sha256(canonical([event, *values]).encode("utf-8")).hexdigest()


def case_tickets(db, case_id):
    """Check the restricted rows against every concern receipt, including removed tickets."""
    history = case_history(db, case_id)
    invalid = HTTPException(503, detail="Concern history could not be verified")
    if not history["chain_valid"]:
        raise invalid
    receipts = {}
    for entry in history["events"]:
        event = entry["event"]
        if event in (SUBMITTED, REVIEWED):
            ticket_id = entry["details"].get("concern_id")
            if not isinstance(ticket_id, str):
                raise invalid
            receipts.setdefault(ticket_id, []).append((event, entry["actor_id"], entry["details"].get("ticket_digest")))
    rows = db.execute("SELECT * FROM patient_concerns WHERE case_id = ?", (case_id,)).fetchall()
    for row in rows:
        expected = [(SUBMITTED, "patient", ticket_digest(row, SUBMITTED))]
        if any(row[key] is not None for key in REVIEW_FIELDS):
            expected.append((REVIEWED, row["reviewer_id"], ticket_digest(row, REVIEWED)))
        if receipts.pop(row["id"], []) != expected:
            raise invalid
    if receipts:
        raise invalid
    return rows


def patient_ticket(row):
    return {
        "concern_id": row["id"], "case_id": row["case_id"], "category": row["category"],
        "submitted_at": row["submitted_at"], "status": "reviewed" if row["reviewed_at"] else "pending",
        "outcome": row["outcome"], "reviewed_at": row["reviewed_at"],
    }


def review_context(db, case_id, reviewer):
    case = accountability_case(db, case_id)
    if not case or case["facility_id"] != reviewer.facility_id:
        raise HTTPException(404, detail="Concern not found")
    access = released_access(db, case_id, case["patient_key"])
    history = case_history(db, case_id)
    modes = {"case_approved": "independent", "fallback_activated": "fallback"}
    decisions = [event for event in history["events"] if event["event"] in modes]
    if not history["chain_valid"] or len(decisions) != 1:
        raise HTTPException(503, detail="The recorded authorization could not be verified")
    decision = decisions[0]
    mode = modes[decision["event"]]
    for event in history["events"]:
        if event["event"] in ("case_created", "case_approved", "fallback_activated", "fallback_reviewed"):
            if reviewer.reviewer_id == event["actor_id"]:
                raise HTTPException(403, detail="An independent institutional reviewer is required")
        if event["event"] == "token_issued" and (
            event["event_id"] < decision["event_id"] or event["details"].get("approval_mode", mode) != mode
        ):
            raise HTTPException(503, detail="The recorded authorization could not be verified")
    return {
        "facility_id": case["facility_id"],
        "requester_id": case["requester_id"], "approval_mode": mode,
        "access": {key: access[key] for key in
                   ("case_id", "facility_id", "purpose", "first_access_at", "last_access_at", "categories")},
    }


def reviewer_ticket(row, context):
    return {**patient_ticket(row), **context, "message": row["message"],
            "reviewer_id": row["reviewer_id"], "review_reason": row["review_reason"]}


@router.post("/patient/concerns", status_code=201)
def submit_concern(request: ConcernRequest, response: Response, patient: Patient = Depends(require_patient)):
    case_id = str(request.case_id)
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        access = released_access(db, case_id, patient.patient_key)
        for row in case_tickets(db, case_id):
            if (row["patient_key"], row["category"], row["message"]) == (
                patient.patient_key, request.category, request.message
            ):
                response.status_code = 200
                return patient_ticket(row)
        concern_id = str(uuid4())
        db.execute(
            "INSERT INTO patient_concerns(id, case_id, patient_key, facility_id, category, message, submitted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (concern_id, case_id, patient.patient_key, access["facility_id"], request.category, request.message,
             timestamp()),
        )
        row = db.execute("SELECT * FROM patient_concerns WHERE id = ?", (concern_id,)).fetchone()
        record_event(db, case_id, "patient", SUBMITTED, concern_id=concern_id, ticket_digest=ticket_digest(row, SUBMITTED))
        return patient_ticket(row)


@router.get("/patient/concerns")
def patient_concerns(response: Response, patient: Patient = Depends(require_patient)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        concerns = []
        cases = db.execute("SELECT id FROM cases WHERE json_extract(body, '$.patient_key') = ?", (patient.patient_key,))
        for case in cases:
            rows = case_tickets(db, case["id"])
            if rows:
                released_access(db, case["id"], patient.patient_key)
                concerns.extend(patient_ticket(row) for row in rows)
        return {"concerns": sorted(concerns, key=lambda item: (item["submitted_at"], item["concern_id"]), reverse=True)}


@router.get("/review/concerns")
def review_queue(response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        concerns = []
        cases = db.execute("SELECT id FROM cases WHERE json_extract(body, '$.facility_id') = ?", (reviewer.facility_id,))
        for case in cases:
            pending = [row for row in case_tickets(db, case["id"]) if not row["reviewed_at"]]
            if pending:
                context = review_context(db, case["id"], reviewer)
                concerns.extend(reviewer_ticket(row, context) for row in pending)
        return {"concerns": sorted(concerns, key=lambda item: (item["submitted_at"], item["concern_id"]))}


def find_ticket(db, concern_id, reviewer):
    row = db.execute("SELECT * FROM patient_concerns WHERE id = ? AND facility_id = ?",
                     (str(concern_id), reviewer.facility_id)).fetchone()
    if row is None:
        raise HTTPException(404, detail="Concern not found")
    case_tickets(db, row["case_id"])
    return reviewer_ticket(row, review_context(db, row["case_id"], reviewer))


@router.get("/review/concerns/{concern_id}")
def inspect_concern(concern_id: UUID, response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        return find_ticket(db, concern_id, reviewer)


@router.post("/review/concerns/{concern_id}/review")
def review_concern(concern_id: UUID, request: ConcernReview, response: Response,
                   reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        ticket = find_ticket(db, concern_id, reviewer)
        if ticket["status"] == "reviewed":
            if (ticket["reviewer_id"], ticket["outcome"], ticket["review_reason"]) == (
                reviewer.reviewer_id, request.outcome, request.reason
            ):
                return ticket
            raise HTTPException(409, detail="A review decision has already been recorded")
        when = timestamp()
        db.execute("UPDATE patient_concerns SET reviewer_id = ?, outcome = ?, review_reason = ?, reviewed_at = ? "
                   "WHERE id = ?", (reviewer.reviewer_id, request.outcome, request.reason, when, str(concern_id)))
        row = db.execute("SELECT * FROM patient_concerns WHERE id = ?", (str(concern_id),)).fetchone()
        record_event(db, ticket["case_id"], reviewer.reviewer_id, REVIEWED,
                     concern_id=str(concern_id), ticket_digest=ticket_digest(row, REVIEWED))
        return {**ticket, "status": "reviewed", "reviewer_id": reviewer.reviewer_id,
                "outcome": request.outcome, "review_reason": request.reason, "reviewed_at": when}
