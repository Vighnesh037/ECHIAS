"""Candidate lookup for the synthetic patient registry."""
import json
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from clinician_auth import Clinician, require_clinician
from providers.config import ROOT, dataset_root

SCENARIOS = Path(__file__).resolve().parent / "patient_generation" / "scenarios.json"
router = APIRouter(prefix="/identity", tags=["synthetic identity"])


class CandidateQuery(BaseModel):
    identifier: str
    birth_date: date | None = None


def load_patients():
    root = dataset_root()
    external = root != ROOT
    path = root / "patient_registry.json" if external else SCENARIOS
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(registry, dict):
            raise ValueError("Unsupported patient registry")
        version = registry.get("schema_version")
        if external and (type(version) is not int or version != 1):
            raise ValueError("Unsupported patient registry")
        patients = registry["patients"]
        if not isinstance(patients, dict) or not patients:
            raise ValueError("Invalid patient registry")
        for number, patient in patients.items():
            if not re.fullmatch(r"[1-9][0-9]{0,3}", number) or not isinstance(patient, dict):
                raise ValueError("Invalid patient registry entry")
            birth_date = patient["birth_date"]
            if not isinstance(birth_date, str) or date.fromisoformat(birth_date).isoformat() != birth_date:
                raise ValueError("Invalid registry birth date")
        return patients
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(503, detail="Synthetic patient registry is unavailable") from exc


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
