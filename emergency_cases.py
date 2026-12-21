"""Durable emergency cases, independent approval, and one-use access grants."""
from hashlib import sha256
import json
import logging
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import clinician_auth
from audit.fhir import FHIRResponse, audit_bundle
from clinician_auth import Clinician, require_clinician
from clinical.evidence import Category
from emergency_store import canonical, case_binding, case_history, load_case, record_event, save_case, timestamp, transaction
from emergency_tokens import APPROVAL_SECONDS, AUDIENCE, ISSUER, TOKEN_SECONDS, grant_binding, sign_token, verify_token
from fallback_policy import FALLBACK_CATEGORIES, FALLBACK_SECONDS, URGENCY_CRITERIA, coverage_outage
from fingerprints.api import CaptureKey, ResearchRoute, registry_context
from fingerprints.handoff import find_handoff
from identity import CandidateQuery, find_candidates
from risk.discovery import append as append_discovery
from risk.rules import outside_duty_window

router = APIRouter(tags=["emergency cases"])
POLICY_VERSION = "echias-emergency-v1"
CaseReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500)]


class CaseRequest(CandidateQuery):
    model_config = ConfigDict(extra="forbid")
    reason: CaseReason
    categories: set[Category] = Field(min_length=1)


class FingerprintCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_handoff: CaptureKey
    reason: CaseReason
    categories: set[Category] = Field(min_length=1)


class CaseMutation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: CaseReason
    expected_version: int | None = Field(default=None, strict=True, ge=0)


class ApprovalRequest(CaseMutation):
    decision: Literal["approved", "denied"]


class RevocationRequest(CaseMutation):
    pass


class FallbackRequest(CaseMutation):
    criterion: str = Field(max_length=64)
    category: Category


class ReviewRequest(CaseMutation):
    decision: Literal["justified", "needs_follow_up"]


class ScopeRequest(CaseMutation):
    categories: set[Category] = Field(min_length=1)


def require_version(case, request):
    if request.expected_version is not None and request.expected_version != case.get("case_version", 0):
        raise HTTPException(409, detail="The case changed. Refresh it before submitting a new decision.")


def save_transition(db, case, actor, event, **details):
    case["case_version"] = case.get("case_version", 0) + 1
    case.setdefault("policy_version", POLICY_VERSION)
    save_case(db, case)
    record_event(db, case["case_id"], actor, event, case_version=case["case_version"],
                 policy_version=case["policy_version"], **details)


def visible_case(db, case_id, clinician):
    if not clinician_auth.staff_active(clinician, db=db):
        raise HTTPException(403, detail="Account and facility must both be active")
    return visible_record(load_case(db, case_id), clinician)


def visible_record(case, clinician):
    if (not case or case["facility_id"] != clinician.facility_id
            or (not clinician.can_approve and case["requester_id"] != clinician.clinician_id)):
        raise HTTPException(404, detail="Case not found")
    if case["status"] == "fallback_active" and case["fallback"]["expires_at"] <= int(time()):
        case["status"] = "mandatory_review"
    return case


def approval_deadline(db, case, now):
    deadline = case.get("approved_until", 0)
    seen = set()
    while case["status"] == "approved" and deadline > now:
        parent_id = case.get("parent_case_id")
        if parent_id is None:
            return deadline
        if parent_id in seen:
            return 0
        seen.add(parent_id)
        case = load_case(db, parent_id)
        if case is None:
            return 0
        deadline = min(deadline, case.get("approved_until", 0))
    return 0


def override_context(case):
    return {
        "sub": case["requester_id"], "case_id": case["case_id"],
        "patient_key": case["patient_key"], "facility_id": case["facility_id"],
        "purpose": case["purpose"], "scope": case["categories"],
        "approval_mode": case.get("approval_mode", "independent"),
        **grant_binding(case),
    }


def access_deadline(db, case, now):
    if case.get("approval_mode") == "fallback":
        deadline = case["fallback"]["expires_at"]
        return deadline if case["status"] == "fallback_active" and deadline > now else 0
    return approval_deadline(db, case, now)


def revoke_tokens(db, case_id):
    db.execute("UPDATE tokens SET state = 'revoked' WHERE case_id = ?", (case_id,))


@router.post("/emergency-cases", status_code=201)
def create_case(
    request: CaseRequest,
    response: Response,
    clinician: Clinician = Depends(require_clinician),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")] = None,
):
    if clinician.can_approve:
        raise HTTPException(403, detail="A requesting clinician must create the case")
    candidates = find_candidates(request)["candidates"]
    if len(candidates) != 1 or not candidates[0]["birth_date_corroborated"]:
        raise HTTPException(422, detail="Case creation requires a corroborated synthetic patient")
    patient_key = candidates[0]["patient_key"]
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        if idempotency_key is None:
            return open_pending_case(db, request, clinician, patient_key)
        key = [clinician.facility_id, clinician.clinician_id, idempotency_key]
        key_digest = sha256(canonical(key).encode()).hexdigest()
        fields = [patient_key, request.reason, sorted(request.categories)]
        digest = sha256(canonical(fields).encode()).hexdigest()
        previous = db.execute("SELECT case_id, request_digest FROM case_openings WHERE key_digest = ?",
                              (key_digest,)).fetchone()
        if previous:
            if previous["request_digest"] != digest:
                raise HTTPException(409, detail="This idempotency key was used for another case request")
            response.status_code = 200
            return visible_case(db, previous["case_id"], clinician)
        case = open_pending_case(db, request, clinician, patient_key)
        db.execute("INSERT INTO case_openings VALUES (?, ?, ?)", (key_digest, digest, case["case_id"]))
        return case


def open_pending_case(db, request, clinician, patient_key, *, fingerprint=False):
    if not clinician_auth.staff_active(clinician, db=db):
        raise HTTPException(403, detail="Account and facility must both be active")
    case = {
        "case_id": str(uuid4()), "patient_key": patient_key,
        "requester_id": clinician.clinician_id, "facility_id": clinician.facility_id,
        "purpose": "emergency_care", "reason": request.reason,
        "categories": sorted(request.categories), "status": "pending_approval",
        "created_at": timestamp(),
    }
    identity = {"identity_method": "synthetic_fingerprint_and_birth_date"} if fingerprint else {}
    case.update(identity)
    save_transition(db, case, clinician.clinician_id, "case_created", categories=case["categories"],
                    case_binding=case_binding(case), **identity)
    duty_window = outside_duty_window(clinician, case["created_at"])
    if duty_window is not None:
        record_event(db, case["case_id"], clinician.clinician_id, "risk_review_outside_duty",
                     duty_window_utc=duty_window, opened_at=case["created_at"])
    return case


def create_fingerprint_case(request: FingerprintCaseRequest, response: Response,
                            clinician: Clinician = Depends(require_clinician)):
    if clinician.can_approve:
        raise HTTPException(403, detail="A requesting clinician must create the case")
    dataset, _, _ = registry_context()
    digest = sha256(canonical([request.reason, sorted(request.categories)]).encode()).hexdigest()
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        handoff = find_handoff(db, request.case_handoff, clinician, dataset)
        if handoff["case_id"] is not None:
            if digest != handoff["request_digest"]:
                raise HTTPException(409, detail="This handoff already opened another emergency request")
            response.status_code = 200
            return visible_case(db, handoff["case_id"], clinician)
        case = open_pending_case(db, request, clinician, handoff["patient_key"], fingerprint=True)
        db.execute("UPDATE fingerprint_handoffs SET case_id=?, request_digest=? WHERE handle_hash=?",
                   (case["case_id"], digest, handoff["handle_hash"]))
        return case


router.add_api_route("/emergency-cases/from-fingerprint", create_fingerprint_case, methods=["POST"], status_code=201,
                     route_class_override=ResearchRoute)


def case_view(db, case, clinician, now):
    case = visible_record(case, clinician)
    if case["status"] == "approved" and not access_deadline(db, case, now):
        case["access_inactive_reason"] = (
            "approval_expired" if case.get("approved_until", 0) <= now else "parent_inactive"
        )
    elif case["status"] == "pending_approval" and case.get("parent_case_id"):
        parent = load_case(db, case["parent_case_id"])
        if not parent or not approval_deadline(db, parent, now):
            case["access_inactive_reason"] = "parent_inactive"
    return case


@router.get("/my-cases")
def my_cases(response: Response, clinician: Clinician = Depends(require_clinician)):
    if clinician.can_approve:
        raise HTTPException(403, detail="Only requesting clinicians have a personal case list")
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        rows = db.execute("""
            SELECT body FROM cases
            WHERE json_extract(body, '$.facility_id') = ? AND json_extract(body, '$.requester_id') = ?
            ORDER BY json_extract(body, '$.created_at') DESC, rowid DESC LIMIT 20
        """, (clinician.facility_id, clinician.clinician_id))
        now = int(time())
        recent = []
        for row in rows:
            case = case_view(db, json.loads(row["body"]), clinician, now)
            recent.append({"case_id": case["case_id"], "created_at": case["created_at"],
                           "status": case.get("access_inactive_reason", case["status"])})
        return {"cases": recent}


@router.get("/cases/{case_id}")
def get_case(case_id: UUID, response: Response, clinician: Clinician = Depends(require_clinician)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        case = load_case(db, case_id)
        if case is None or case["facility_id"] == clinician.facility_id:
            return case_view(db, case, clinician, int(time()))
    # The caller and the caller's reviewers must never receive foreign case identifiers.
    try:
        with transaction(write=True) as db:
            append_discovery(db, clinician.facility_id, clinician.clinician_id, "facility_mismatch", {})
    except HTTPException:
        logging.getLogger(__name__).warning("Unable to record a denied cross-facility case lookup")
    raise HTTPException(404, detail="Case not found")


@router.get("/pending-approvals")
def pending_approvals(response: Response, clinician: Clinician = Depends(require_clinician)):
    if not clinician.can_approve:
        raise HTTPException(403, detail="An independent facility approver is required")
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        rows = db.execute("""
            SELECT id AS case_id, json_extract(body, '$.requester_id') AS requester_id,
                   json_extract(body, '$.created_at') AS created_at
            FROM cases
            WHERE json_extract(body, '$.facility_id') = ?
              AND json_extract(body, '$.status') = 'pending_approval'
              AND json_extract(body, '$.requester_id') != ?
            ORDER BY created_at, rowid
        """, (clinician.facility_id, clinician.clinician_id))
        return {"requests": [dict(row) for row in rows]}


@router.post("/cases/{case_id}/scope", status_code=201)
def request_scope(case_id: UUID, request: ScopeRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        parent = visible_case(db, case_id, clinician)
        if clinician.can_approve or parent["requester_id"] != clinician.clinician_id:
            raise HTTPException(403, detail="Only the requester can request additional scope")
        if not approval_deadline(db, parent, int(time())):
            raise HTTPException(409, detail="An active independent approval is required to expand scope")

        existing_categories = set(parent["categories"])
        if request.categories & existing_categories:
            raise HTTPException(422, detail="Specify only additional categories")
        additional = sorted(request.categories)
        fingerprint = sha256(canonical([additional, request.reason]).encode("utf-8")).hexdigest()
        previous = db.execute("SELECT child_id FROM scope_requests WHERE parent_id = ? AND fingerprint = ?",
                              (parent["case_id"], fingerprint)).fetchone()
        if previous:
            return load_case(db, previous["child_id"])

        require_version(parent, request)
        child = {
            field: parent[field] for field in ("patient_key", "requester_id", "facility_id", "purpose")
        }
        child.update(
            case_id=str(uuid4()), parent_case_id=parent["case_id"],
            additional_categories=additional, categories=sorted(existing_categories | request.categories),
            reason=request.reason, status="pending_approval", created_at=timestamp(),
        )
        save_transition(db, child, clinician.clinician_id, "case_created",
                        parent_case_id=parent["case_id"], categories=child["categories"],
                        additional_categories=additional, case_binding=case_binding(child))
        db.execute("INSERT INTO scope_requests VALUES (?, ?, ?)",
                   (parent["case_id"], fingerprint, child["case_id"]))
        record_event(db, parent["case_id"], clinician.clinician_id, "scope_requested",
                     child_case_id=child["case_id"], additional_categories=additional)
        return child


@router.post("/cases/{case_id}/approval")
def decide_case(case_id: UUID, request: ApprovalRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if not clinician.can_approve or case["requester_id"] == clinician.clinician_id:
            raise HTTPException(403, detail="An independent facility approver is required")
        if case["status"] != "pending_approval":
            previous = case.get("approval", {})
            if (case["status"], previous.get("actor_id"), previous.get("reason")) == (
                request.decision, clinician.clinician_id, request.reason
            ):
                return case
            raise HTTPException(409, detail="Case cannot receive this decision")
        require_version(case, request)
        case["status"] = request.decision
        case["approval"] = {
            "actor_id": clinician.clinician_id, "reason": request.reason, "decided_at": timestamp(),
        }
        if request.decision == "approved":
            now = int(time())
            deadline = now + APPROVAL_SECONDS
            if parent_id := case.get("parent_case_id"):
                parent = load_case(db, parent_id)
                parent_deadline = approval_deadline(db, parent, now) if parent else 0
                if not parent_deadline:
                    raise HTTPException(409, detail="The parent case no longer has an active approval")
                deadline = min(deadline, parent_deadline)
            case["approval_mode"] = "independent"
            case["grant_id"] = str(uuid4())
            case["approved_until"] = deadline
        save_transition(db, case, clinician.clinician_id, "case_" + request.decision)
        return case


FALLBACK_DENIALS = {
    "wrong_actor": (403, "Only the requesting clinician can activate fallback"),
    "unsupported_urgency": (422, "Select a configured time-critical criterion"),
    "inactive_or_child_case": (409, "Fallback requires an original case awaiting independent approval"),
    "scope_not_narrowed": (422, "Fallback requires one permitted category strictly within the original scope"),
    "unavailability_unconfirmed": (409, "No active facility record of independent approver unavailability"),
    "no_registered_reviewer": (409, "The facility requires a registered independent reviewer"),
}


def fallback_denial(db, case, request, clinician, outage):
    if clinician.can_approve or case["requester_id"] != clinician.clinician_id:
        return "wrong_actor"
    if request.criterion not in URGENCY_CRITERIA:
        return "unsupported_urgency"
    if case["status"] != "pending_approval" or case.get("parent_case_id"):
        return "inactive_or_child_case"
    if request.category not in FALLBACK_CATEGORIES or not {request.category} < set(case["categories"]):
        return "scope_not_narrowed"
    if not outage:
        return "unavailability_unconfirmed"
    if not any(person.can_approve and person.facility_id == case["facility_id"]
               and person.clinician_id != clinician.clinician_id and clinician_auth.staff_active(person, db=db)
               for person in clinician_auth.CLINICIANS):
        return "no_registered_reviewer"
    return None


@router.post("/cases/{case_id}/fallback")
def activate_fallback(case_id: UUID, request: FallbackRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if case["status"] == "fallback_active" and not clinician.can_approve:
            previous = case["fallback"]
            if (previous["criterion"], previous["reason"], case["categories"]) == (
                request.criterion, request.reason, [request.category]
            ):
                return case
        now = int(time())
        outage = coverage_outage(db, case["facility_id"], now)
        denial = fallback_denial(db, case, request, clinician, outage)
        if denial:
            criterion = request.criterion if request.criterion in URGENCY_CRITERIA else "unrecognized"
            record_event(db, case["case_id"], clinician.clinician_id, "fallback_denied",
                         reason=denial, criterion=criterion, category=request.category)
        else:
            require_version(case, request)
            return grant_fallback(db, case, request, outage, now)
    status, detail = FALLBACK_DENIALS[denial]
    raise HTTPException(status, detail=detail)


def grant_fallback(db, case, request, outage, now):
    expires = min(now + FALLBACK_SECONDS, outage["unavailable_until"])
    db.execute("INSERT INTO fallback_reviews(case_id, facility_id, requester_id, activated) VALUES (?, ?, ?, ?)",
               (case["case_id"], case["facility_id"], case["requester_id"], now))
    recent_count = db.execute("SELECT count(*) FROM fallback_reviews WHERE requester_id = ? "
                              "AND activated BETWEEN ? AND ?",
                              (case["requester_id"], now - 86400, now)).fetchone()[0]
    fallback = {
        "criterion": request.criterion, "reason": request.reason, "unavailability_reason": outage["reason"],
        "unavailable_until": outage["unavailable_until"], "activated_at": timestamp(), "expires_at": expires,
        "review_status": "pending", "priority": "high", "requester_fallbacks_24h": recent_count,
    }
    case.update(status="fallback_active", approval_mode="fallback", requested_categories=case["categories"],
                categories=[request.category], fallback=fallback, grant_id=str(uuid4()))
    save_transition(db, case, case["requester_id"], "fallback_activated", categories=case["categories"], **fallback)
    return case


def close_facility_fallbacks(db, facility_id):
    """Withdraw access when the coverage operator restores independent approval."""
    rows = db.execute("SELECT case_id FROM fallback_reviews WHERE facility_id = ? AND completed = 0",
                      (facility_id,)).fetchall()
    for row in rows:
        case = load_case(db, row["case_id"])
        if case["status"] == "fallback_active":
            case["status"] = "mandatory_review"
            revoke_tokens(db, case["case_id"])
            save_transition(db, case, "coverage_operator", "coverage_restored")


@router.get("/fallback-reviews")
def list_fallback_reviews(clinician: Clinician = Depends(require_clinician)):
    if not clinician.can_approve:
        raise HTTPException(403, detail="An independent facility approver is required")
    with transaction() as db:
        rows = db.execute("SELECT case_id FROM fallback_reviews WHERE facility_id = ? AND completed = 0 "
                          "AND requester_id != ? ORDER BY activated, rowid",
                          (clinician.facility_id, clinician.clinician_id))
        reviews = []
        for row in rows:
            case = load_case(db, row["case_id"])
            fallback = case["fallback"]
            reviews.append({
                "case_id": case["case_id"], "requester_id": case["requester_id"], "status": "pending",
                "category": case["categories"][0],
                **{key: fallback[key] for key in (
                    "priority", "reason", "criterion", "unavailability_reason", "activated_at",
                    "expires_at", "requester_fallbacks_24h",
                )},
            })
        return {"reviews": reviews}


@router.post("/cases/{case_id}/fallback-review")
def review_fallback(case_id: UUID, request: ReviewRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if not clinician.can_approve or case["requester_id"] == clinician.clinician_id:
            raise HTTPException(403, detail="An independent facility approver is required")
        fallback = case.get("fallback")
        if not fallback:
            raise HTTPException(409, detail="This case has no fallback to review")
        previous = fallback.get("review")
        if previous:
            if (previous["actor_id"], previous["decision"], previous["reason"]) == (
                clinician.clinician_id, request.decision, request.reason
            ):
                return case
            raise HTTPException(409, detail="A review decision is already recorded")
        require_version(case, request)
        review = {"actor_id": clinician.clinician_id, "decision": request.decision, "reason": request.reason,
                  "reviewed_at": timestamp()}
        fallback.update(review_status="completed", review=review)
        if case["status"] not in ("revoked", "closed"):
            case["status"] = "fallback_reviewed"
        db.execute("UPDATE fallback_reviews SET completed = 1 WHERE case_id = ?", (case["case_id"],))
        revoke_tokens(db, case["case_id"])
        save_transition(db, case, clinician.clinician_id, "fallback_reviewed",
                        decision=request.decision, reason=request.reason)
        return case


@router.post("/cases/{case_id}/eot")
def issue_eot(case_id: UUID, response: Response, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if clinician.can_approve:
            raise HTTPException(403, detail="Only the requester can obtain an emergency token")
        now = int(time())
        deadline = access_deadline(db, case, now)
        if not deadline:
            raise HTTPException(409, detail="An active emergency authorization is required")
        jti = str(uuid4())
        expiry = min(now + TOKEN_SECONDS, deadline)
        claims = {
            **override_context(case), "iss": ISSUER, "aud": AUDIENCE,
            "jti": jti, "iat": now, "nbf": now, "exp": expiry,
        }
        token = sign_token(claims)
        db.execute("UPDATE tokens SET state = 'revoked' WHERE case_id = ? AND state = 'issued'", (str(case_id),))
        db.execute("INSERT INTO tokens VALUES (?, ?, ?, 'issued')", (jti, str(case_id), expiry))
        record_event(db, str(case_id), clinician.clinician_id, "token_issued", expires_at=expiry,
                     approval_mode=claims["approval_mode"])
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expiry, "categories": case["categories"], "single_use": True}


@router.post("/cases/{case_id}/revoke")
def revoke_case(case_id: UUID, request: RevocationRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if (case["status"] == "revoked" and case["revocation"]["actor_id"] == clinician.clinician_id
                and case["revocation"]["reason"] == request.reason):
            return case
        if case["status"] not in ("pending_approval", "approved", "fallback_active"):
            raise HTTPException(409, detail="Case cannot be revoked in its current state")
        require_version(case, request)
        case["status"] = "revoked"
        case["revocation"] = {"actor_id": clinician.clinician_id, "reason": request.reason, "revoked_at": timestamp()}
        revoke_tokens(db, str(case_id))
        save_transition(db, case, clinician.clinician_id, "case_revoked")
        return case


@router.post("/cases/{case_id}/close")
def close_case(case_id: UUID, request: CaseMutation, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if clinician.can_approve or case["requester_id"] != clinician.clinician_id:
            raise HTTPException(403, detail="Only the requester can close the case")
        if case["status"] == "closed" and case["closure"]["reason"] == request.reason:
            return case
        if case["status"] not in ("pending_approval", "approved", "fallback_active", "mandatory_review"):
            raise HTTPException(409, detail="Case cannot be closed in its current state")
        require_version(case, request)
        case["closure"] = {"actor_id": clinician.clinician_id, "reason": request.reason, "closed_at": timestamp()}
        case["status"] = "closed"
        revoke_tokens(db, case["case_id"])
        save_transition(db, case, clinician.clinician_id, "case_closed")
        return case


def clinician_history(db, case_id, clinician):
    visible_case(db, case_id, clinician)
    history = case_history(db, str(case_id))
    # Both formats verify the entire chain before projecting the clinician's timeline.
    history["events"] = [event for event in history["events"] if not
                         event["event"].startswith(("patient_notification_", "patient_concern_", "risk_review_"))]
    return history


@router.get("/cases/{case_id}/audit-history")
def audit_history(case_id: UUID, response: Response, clinician: Clinician = Depends(require_clinician)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        return clinician_history(db, case_id, clinician)


@router.get("/cases/{case_id}/audit-history/fhir", response_class=FHIRResponse)
def fhir_audit_history(case_id: UUID, response: Response, clinician: Clinician = Depends(require_clinician)):
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        history = clinician_history(db, case_id, clinician)
        bundle = audit_bundle(history)
        record_event(db, str(case_id), clinician.clinician_id, "audit_export_prepared",
                     visible_event_count=len(history["events"]), bundle_digest=sha256(canonical(bundle).encode()).hexdigest())
    return bundle


TOKEN_DENIALS = {
    "wrong_actor": (403, "Only the requesting clinician can use the emergency token"),
    "missing_token": (401, "An emergency token is required"),
    "invalid_or_expired_token": (401, "Invalid or expired emergency token"),
    "binding_mismatch": (403, "Emergency token does not authorize this case and requester"),
    "inactive_authorization": (403, "Emergency authorization is no longer active"),
    "replay": (409, "Emergency token has already been used"),
    "unknown_or_inactive_token": (409, "Emergency token has expired or was revoked"),
}


def token_denial(db, case, claims, clinician, now):
    if clinician.can_approve or case["requester_id"] != clinician.clinician_id:
        return "wrong_actor"
    if claims is None:
        return "invalid_or_expired_token"
    if not claims:
        return "missing_token"
    if not access_deadline(db, case, now):
        return "inactive_authorization"
    context = override_context(case)
    # Previously issued independent tokens and cases predate the approval_mode claim.
    if "approval_mode" not in case and "approval_mode" not in claims:
        del context["approval_mode"]
    if any(claims.get(key) != value for key, value in context.items()):
        return "binding_mismatch"
    row = db.execute("SELECT state, expires FROM tokens WHERE id = ? AND case_id = ?",
                     (claims["jti"], case["case_id"])).fetchone()
    if row and row["state"] == "used":
        return "replay"
    if not row or row["state"] != "issued" or row["expires"] <= now:
        return "unknown_or_inactive_token"
    if claims["exp"] != row["expires"]:
        return "binding_mismatch"
    return None


def consume_eot(case_id, token, clinician):
    try:
        claims = verify_token(token) if token else {}
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        claims = None
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        denial = token_denial(db, case, claims, clinician, int(time()))
        if denial:
            priority = "high" if denial in ("wrong_actor", "binding_mismatch", "replay") else "normal"
            record_event(db, str(case_id), clinician.clinician_id, "token_use_denied", reason=denial, priority=priority)
        else:
            db.execute("UPDATE tokens SET state = 'used' WHERE id = ?", (claims["jti"],))
            record_event(db, str(case_id), clinician.clinician_id, "retrieval_started", categories=case["categories"])
    if denial:
        status, detail = TOKEN_DENIALS[denial]
        raise HTTPException(status, detail=detail)
    return case, claims["jti"], claims["exp"]


def finish_retrieval(case, clinician, token_id, sources, status, *, progress=False):
    case_id = case["case_id"]
    with transaction(write=True) as db:
        # A suspension during retrieval must leave a disclosure_blocked audit event.
        current = visible_record(load_case(db, case_id), clinician)
        token = db.execute("SELECT state, expires FROM tokens WHERE id = ? AND case_id = ?",
                           (token_id, case_id)).fetchone()
        now = int(time())
        allowed = (clinician_auth.staff_active(clinician, db=db) and access_deadline(db, current, now)
                   and override_context(current) == override_context(case) and token
                   and token["state"] == "used" and token["expires"] > now)
        event = "retrieval_progress" if progress else "retrieval_finished"
        record_event(db, case_id, clinician.clinician_id,
                     event if allowed else "disclosure_blocked", outcome=status, sources=sources)
    if not allowed:
        raise HTTPException(403, detail="Emergency access expired or was revoked during retrieval")
