"""Map verified credentials to a single synthetic clinician, patient or institutional reviewer."""
import os
import re
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from oidc_auth import verify_access_token
from patients.registry import load_patients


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
PATIENT_BINDING = {
    "demo": re.compile(r"ECHIAS_PATIENT_([1-9][0-9]{0,3})_TOKEN"),
    "oidc": re.compile(r"ECHIAS_OIDC_PATIENT_([1-9][0-9]{0,3})_SUB"),
}
bearer = HTTPBearer(auto_error=False)


def auth_mode():
    return os.getenv("ECHIAS_AUTH_MODE", "demo").strip().lower()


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
    if isinstance(account, (Clinician, Reviewer)) and (not account.active or not FACILITY_ACTIVE.get(account.facility_id)):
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
