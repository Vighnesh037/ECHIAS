"""Clinician authentication and registry checks for the synthetic localhost demo."""
import os
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from oidc_auth import verify_access_token


@dataclass(frozen=True)
class Clinician:
    clinician_id: str
    facility_id: str
    token_variable: str
    active: bool = True
    can_approve: bool = False
    oidc_subject_variable: str = ""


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
bearer = HTTPBearer(auto_error=False)


def auth_mode():
    return os.getenv("ECHIAS_AUTH_MODE", "demo").strip().lower()


def require_clinician(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Clinician:
    mode = auth_mode()
    if mode == "oidc":
        subject = verify_access_token(credentials.credentials if credentials else "")
        matches = [person for person in CLINICIANS if os.getenv(person.oidc_subject_variable) == subject]
        if len(matches) != 1:
            raise HTTPException(403, detail="Clinician is not registered for this issuer")
    elif mode == "demo":
        token = credentials.credentials.encode("utf-8") if credentials else b""
        matches = []
        for person in CLINICIANS:
            configured = os.getenv(person.token_variable, "").encode("utf-8")
            if configured and compare_digest(token, configured):
                matches.append(person)
        if len(matches) != 1:
            raise HTTPException(401, detail="Valid clinician credentials required", headers={"WWW-Authenticate": "Bearer"})
    else:
        raise HTTPException(503, detail="Clinician authentication mode is invalid")

    clinician = matches[0]
    if not clinician.active or not FACILITY_ACTIVE.get(clinician.facility_id, False):
        raise HTTPException(403, detail="Clinician and facility must both be active")
    return clinician
