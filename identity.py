"""Candidate lookup for the synthetic patient registry."""
import json
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from clinician_auth import Clinician, require_clinician

SCENARIOS = Path(__file__).resolve().parent / "patient_generation" / "scenarios.json"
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
        patients = json.loads(SCENARIOS.read_text(encoding="utf-8"))["patients"]
        for number, patient in patients.items():
            if identifier == f"0000000000{int(number):04d}":
                corroborated = query.birth_date is not None and query.birth_date.isoformat() == patient["birth_date"]
                if query.birth_date is None or corroborated:
                    candidates.append({"patient_key": f"P{number}", "birth_date_corroborated": corroborated})

    status = {0: "no_match", 1: "candidate_found"}.get(len(candidates), "ambiguous")
    return {"status": status, "candidates": candidates}
