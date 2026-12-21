"""Map verified credentials to a single synthetic clinician, patient or institutional reviewer."""
import os
import re
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from oidc.auth import verify_access_token
from patients.registry import load_patients
from staff_registry import current, registry


@dataclass(frozen=True)
class Clinician:
    clinician_id: str
    facility_id: str
    token_variable: str
    active: bool = True
    can_approve: bool = False
    oidc_subject_variable: str = ""


@dataclass(frozen=True)
class Patient:
    patient_key: str


@dataclass(frozen=True)
class Reviewer:
    reviewer_id: str
    facility_id: str
    token_variable: str
    oidc_subject_variable: str
    active: bool = True


CLINICIANS = (
    Clinician("SYN-CLINICIAN-1", "SYN-FACILITY-1", "ECHIAS_CLINICIAN_1_TOKEN",
              oidc_subject_variable="ECHIAS_OIDC_CLINICIAN_1_SUB"),
    Clinician("SYN-CLINICIAN-2", "SYN-FACILITY-2", "ECHIAS_CLINICIAN_2_TOKEN",
              oidc_subject_variable="ECHIAS_OIDC_CLINICIAN_2_SUB"),
    Clinician("SYN-APPROVER-1", "SYN-FACILITY-1", "ECHIAS_APPROVER_1_TOKEN", can_approve=True,
              oidc_subject_variable="ECHIAS_OIDC_APPROVER_1_SUB"),
    Clinician("SYN-APPROVER-2", "SYN-FACILITY-2", "ECHIAS_APPROVER_2_TOKEN", can_approve=True,
              oidc_subject_variable="ECHIAS_OIDC_APPROVER_2_SUB"),
)
FACILITY_ACTIVE = {"SYN-FACILITY-1": True, "SYN-FACILITY-2": True}
REVIEWERS = (
    Reviewer("SYN-REVIEWER-1", "SYN-FACILITY-1", "ECHIAS_REVIEWER_1_TOKEN", "ECHIAS_OIDC_REVIEWER_1_SUB"),
    Reviewer("SYN-REVIEWER-2", "SYN-FACILITY-2", "ECHIAS_REVIEWER_2_TOKEN", "ECHIAS_OIDC_REVIEWER_2_SUB"),
)
# Both authentication modes resolve to the same local assignment. Credentials,
# OIDC subjects and provider-supplied role claims never enter the registry.
STAFF_ASSIGNMENTS = {
    staff.token_variable: (staff.clinician_id, "approver" if staff.can_approve else "clinician", staff.facility_id)
    for staff in CLINICIANS
}
STAFF_ASSIGNMENTS.update({
    staff.token_variable: (staff.reviewer_id, "reviewer", staff.facility_id)
    for staff in REVIEWERS
})
PATIENT_BINDING = {
    "demo": re.compile(r"ECHIAS_PATIENT_([1-9][0-9]{0,3})_TOKEN"),
    "oidc": re.compile(r"ECHIAS_OIDC_PATIENT_([1-9][0-9]{0,3})_SUB"),
}
bearer = HTTPBearer(auto_error=False)
router = APIRouter(tags=["synthetic registry"])


def auth_mode():
    return os.getenv("ECHIAS_AUTH_MODE", "demo").strip().lower()


def facility_active(facility_id, db=None):
    if not FACILITY_ACTIVE.get(facility_id):
        return False
    with registry(db) as connection:
        facility = current(connection, facility_id)
        return bool(facility and facility["role"] == "facility" and facility["status"] == "active")


def staff_active(account: Clinician | Reviewer, db=None):
    assignment = STAFF_ASSIGNMENTS.get(account.token_variable)
    if not account.active or not assignment:
        return False
    staff_id, role, facility_id = assignment
    if account.facility_id != facility_id:
        return False
    if isinstance(account, Clinician):
        if account.clinician_id != staff_id or role != ("approver" if account.can_approve else "clinician"):
            return False
    elif role != "reviewer":
        return False
    with registry(db) as connection:
        staff = current(connection, staff_id)
        return bool(staff and staff["role"] == role and staff["facility_id"] == facility_id
                    and staff["status"] == "active" and facility_active(facility_id, db=connection))


def registered_account(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Clinician | Reviewer | Patient:
    mode = auth_mode()
    supplied = credentials.credentials if credentials else ""
    if mode == "oidc":
        supplied = verify_access_token(supplied)
    elif mode != "demo":
        raise HTTPException(503, detail="Authentication mode is invalid")
    credential = supplied.encode("utf-8")

    def matches(variable):
        value = os.getenv(variable)
        return bool(value) and compare_digest(value.encode("utf-8"), credential)

    accounts = [staff for staff in (*CLINICIANS, *REVIEWERS)
                if matches(staff.oidc_subject_variable if mode == "oidc" else staff.token_variable)]
    for variable in os.environ:
        number = PATIENT_BINDING[mode].fullmatch(variable)
        if number and matches(variable):
            accounts.append(Patient("P" + number[1]))
    if len(accounts) != 1:
        if mode == "oidc":
            raise HTTPException(403, detail="No unique account registered for this issuer subject")
        raise HTTPException(401, detail="Valid credentials required", headers={"WWW-Authenticate": "Bearer"})
    account = accounts[0]
    if isinstance(account, (Clinician, Reviewer)) and not staff_active(account):
        raise HTTPException(403, detail="Account and facility must both be active")
    return account


def require_clinician(account=Depends(registered_account)) -> Clinician:
    if not isinstance(account, Clinician):
        raise HTTPException(403, detail="Clinician access required")
    return account


def require_reviewer(account=Depends(registered_account)) -> Reviewer:
    if not isinstance(account, Reviewer):
        raise HTTPException(403, detail="Institutional reviewer access required")
    return account


def require_patient(account=Depends(registered_account)) -> Patient:
    if not isinstance(account, Patient) or account.patient_key[1:] not in load_patients():
        raise HTTPException(403, detail="A patient account for this dataset is required")
    return account


@router.get("/me")
def session_context(response: Response, account=Depends(registered_account)):
    response.headers["Cache-Control"] = "no-store"
    mode = auth_mode()
    session = {"auth_mode": mode, "mfa_verified": mode == "oidc"}
    if isinstance(account, Patient):
        return {**session, "role": "patient", "patient_key": require_patient(account).patient_key}
    staff_id, role, facility_id = STAFF_ASSIGNMENTS[account.token_variable]
    return {**session, "role": role, "staff_id": staff_id, "facility_id": facility_id}


@router.get("/registry/facilities/{facility_id}")
def facility_context(facility_id: str, response: Response, account=Depends(registered_account)):
    if isinstance(account, Patient):
        raise HTTPException(403, detail="Facility staff access required")
    if account.facility_id != facility_id:
        raise HTTPException(404, detail="Facility not found")
    response.headers["Cache-Control"] = "no-store"
    with registry() as db:
        if not staff_active(account, db=db):
            raise HTTPException(403, detail="Account and facility must both be active")
        facility = current(db, facility_id)
        return {"facility_id": facility_id, "status": facility["status"], "verified_at": facility["verified_at"]}
