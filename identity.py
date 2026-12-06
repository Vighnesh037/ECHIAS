"""Candidate lookup for the synthetic patient registry."""
import re
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from clinician_auth import Clinician, require_clinician
from patients.registry import load_patients

router = APIRouter(prefix="/identity", tags=["synthetic identity"])


class CandidateQuery(BaseModel):
    identifier: str
    birth_date: date | None = None


@router.get("/clinician")
def clinician_context(clinician: Clinician = Depends(require_clinician)):
    return {"clinician_id": clinician.clinician_id, "facility_id": clinician.facility_id}


@router.post("/candidates", dependencies=[Depends(require_clinician)])
def find_candidates(query: CandidateQuery):
    identifier = re.sub(r"[-\s]", "", query.identifier)
    candidates = []
    if re.fullmatch(r"0000000000[0-9]{4}", identifier):
        number = str(int(identifier[-4:]))
        patient = load_patients().get(number)
        if patient:
            corroborated = query.birth_date is not None and query.birth_date.isoformat() == patient["birth_date"]
            if query.birth_date is None or corroborated:
                candidates.append({"patient_key": f"P{number}", "birth_date_corroborated": corroborated})

    status = {0: "no_match", 1: "candidate_found"}.get(len(candidates), "ambiguous")
    return {"status": status, "candidates": candidates}
