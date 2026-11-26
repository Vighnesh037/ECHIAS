"""Clinician authentication and registry checks for the synthetic localhost demo."""
import os
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


@dataclass(frozen=True)
class Clinician:
    clinician_id: str
    facility_id: str
    token_variable: str
    active: bool = True
    can_approve: bool = False


CLINICIANS = (
    Clinician("SYN-CLINICIAN-1", "SYN-FACILITY-1", "ECHIAS_CLINICIAN_1_TOKEN"),
    Clinician("SYN-CLINICIAN-2", "SYN-FACILITY-2", "ECHIAS_CLINICIAN_2_TOKEN"),
    Clinician("SYN-APPROVER-1", "SYN-FACILITY-1", "ECHIAS_APPROVER_1_TOKEN", can_approve=True),
)
FACILITY_ACTIVE = {"SYN-FACILITY-1": True, "SYN-FACILITY-2": True}
bearer = HTTPBearer(auto_error=False)


def require_clinician(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Clinician:
    token = credentials.credentials.encode("utf-8") if credentials else b""
    matches = []
    for clinician in CLINICIANS:
        configured = os.environ.get(clinician.token_variable, "").encode("utf-8")
        if configured and compare_digest(token, configured):
            matches.append(clinician)

    if len(matches) != 1:
        raise HTTPException(401, detail="Valid clinician credentials required", headers={"WWW-Authenticate": "Bearer"})

    clinician = matches[0]
    if not clinician.active or not FACILITY_ACTIVE.get(clinician.facility_id, False):
        raise HTTPException(403, detail="Clinician and facility must both be active")
    return clinician
