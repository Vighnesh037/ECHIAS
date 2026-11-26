"""Durable emergency cases, independent approval, and one-use access grants."""
from hashlib import sha256
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from clinician_auth import Clinician, require_clinician
from emergency_evidence import Category
from emergency_store import canonical, case_history, load_case, record_event, save_case, timestamp, transaction
from emergency_tokens import APPROVAL_SECONDS, AUDIENCE, ISSUER, TOKEN_SECONDS, sign_token, verify_token
from identity import CandidateQuery, find_candidates

router = APIRouter(tags=["emergency cases"])
CaseReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500)]


class CaseRequest(CandidateQuery):
    reason: CaseReason
    categories: set[Category] = Field(min_length=1)


class ApprovalRequest(BaseModel):
    decision: Literal["approved", "denied"]
    reason: CaseReason


class RevocationRequest(BaseModel):
    reason: CaseReason


class ScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: set[Category] = Field(min_length=1)
    reason: CaseReason


def visible_case(db, case_id, clinician):
    case = load_case(db, case_id)
    if (not case or case["facility_id"] != clinician.facility_id
            or (not clinician.can_approve and case["requester_id"] != clinician.clinician_id)):
        raise HTTPException(404, detail="Case not found")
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
    }


@router.post("/emergency-cases", status_code=201)
def create_case(request: CaseRequest, clinician: Clinician = Depends(require_clinician)):
    if clinician.can_approve:
        raise HTTPException(403, detail="A requesting clinician must create the case")
    candidates = find_candidates(request)["candidates"]
    if len(candidates) != 1 or not candidates[0]["birth_date_corroborated"]:
        raise HTTPException(422, detail="Case creation requires a corroborated synthetic patient")
    case = {
        "case_id": str(uuid4()), "patient_key": candidates[0]["patient_key"],
        "requester_id": clinician.clinician_id, "facility_id": clinician.facility_id,
        "purpose": "emergency_care", "reason": request.reason,
        "categories": sorted(request.categories), "status": "pending_approval",
        "created_at": timestamp(),
    }
    with transaction(write=True) as db:
        save_case(db, case)
        record_event(db, case["case_id"], clinician.clinician_id, "case_created", categories=case["categories"])
    return case


@router.get("/cases/{case_id}")
def get_case(case_id: UUID, clinician: Clinician = Depends(require_clinician)):
    with transaction() as db:
        return visible_case(db, case_id, clinician)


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

        child = {
            field: parent[field] for field in ("patient_key", "requester_id", "facility_id", "purpose")
        }
        child.update(
            case_id=str(uuid4()), parent_case_id=parent["case_id"],
            additional_categories=additional, categories=sorted(existing_categories | request.categories),
            reason=request.reason, status="pending_approval", created_at=timestamp(),
        )
        save_case(db, child)
        db.execute("INSERT INTO scope_requests VALUES (?, ?, ?)",
                   (parent["case_id"], fingerprint, child["case_id"]))
        record_event(db, parent["case_id"], clinician.clinician_id, "scope_requested",
                     child_case_id=child["case_id"], additional_categories=additional)
        record_event(db, child["case_id"], clinician.clinician_id, "case_created",
                     parent_case_id=parent["case_id"], categories=child["categories"], additional_categories=additional)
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
            case["approved_until"] = deadline
        save_case(db, case)
        record_event(db, case["case_id"], clinician.clinician_id, "case_" + request.decision)
        return case


@router.post("/cases/{case_id}/eot")
def issue_eot(case_id: UUID, response: Response, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if clinician.can_approve:
            raise HTTPException(403, detail="Only the requester can obtain an emergency token")
        now = int(time())
        deadline = approval_deadline(db, case, now)
        if not deadline:
            raise HTTPException(409, detail="An active independent approval is required")
        jti = str(uuid4())
        expiry = min(now + TOKEN_SECONDS, deadline)
        claims = {
            **override_context(case), "iss": ISSUER, "aud": AUDIENCE,
            "jti": jti, "iat": now, "nbf": now, "exp": expiry,
        }
        token = sign_token(claims)
        db.execute("UPDATE tokens SET state = 'revoked' WHERE case_id = ? AND state = 'issued'", (str(case_id),))
        db.execute("INSERT INTO tokens VALUES (?, ?, ?, 'issued')", (jti, str(case_id), expiry))
        record_event(db, str(case_id), clinician.clinician_id, "token_issued", expires_at=expiry)
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expiry, "categories": case["categories"], "single_use": True}


@router.post("/cases/{case_id}/revoke")
def revoke_case(case_id: UUID, request: RevocationRequest, clinician: Clinician = Depends(require_clinician)):
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if case["status"] == "revoked":
            return case
        if case["status"] not in ("pending_approval", "approved"):
            raise HTTPException(409, detail="Case cannot be revoked in its current state")
        case["status"] = "revoked"
        case["revocation"] = {"actor_id": clinician.clinician_id, "reason": request.reason, "revoked_at": timestamp()}
        save_case(db, case)
        db.execute("UPDATE tokens SET state = 'revoked' WHERE case_id = ?", (str(case_id),))
        record_event(db, str(case_id), clinician.clinician_id, "case_revoked")
        return case


@router.get("/cases/{case_id}/audit-history")
def audit_history(case_id: UUID, clinician: Clinician = Depends(require_clinician)):
    with transaction() as db:
        visible_case(db, case_id, clinician)
        return case_history(db, str(case_id))


def consume_eot(case_id, token, clinician):
    claims = verify_token(token) if token else {}
    with transaction(write=True) as db:
        case = visible_case(db, case_id, clinician)
        if clinician.can_approve or any(claims.get(key) != value for key, value in override_context(case).items()):
            raise HTTPException(403, detail="Emergency token does not authorize this case and requester")
        now = int(time())
        if not approval_deadline(db, case, now):
            raise HTTPException(403, detail="Emergency approval is no longer active")
        change = db.execute(
            "UPDATE tokens SET state = 'used' WHERE id = ? AND case_id = ? AND state = 'issued' AND expires > ?",
            (claims["jti"], str(case_id), now),
        )
        if change.rowcount != 1:
            raise HTTPException(409, detail="Emergency token has already been used, expired, or revoked")
        record_event(db, str(case_id), clinician.clinician_id, "retrieval_started", categories=case["categories"])
        return case, claims["jti"], claims["exp"]


def finish_retrieval(case, clinician, token_id, sources, status, *, progress=False):
    case_id = case["case_id"]
    with transaction(write=True) as db:
        current = visible_case(db, case_id, clinician)
        token = db.execute("SELECT state, expires FROM tokens WHERE id = ? AND case_id = ?",
                           (token_id, case_id)).fetchone()
        now = int(time())
        allowed = (approval_deadline(db, current, now) and token
                   and token["state"] == "used" and token["expires"] > now)
        event = "retrieval_progress" if progress else "retrieval_finished"
        record_event(db, case_id, clinician.clinician_id,
                     event if allowed else "disclosure_blocked", outcome=status, sources=sources)
    if not allowed:
        raise HTTPException(403, detail="Emergency access expired or was revoked during retrieval")
