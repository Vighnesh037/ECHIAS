"""Read the patient registry for the selected synthetic dataset."""
import json
import re
from datetime import date

from fastapi import HTTPException

from providers.config import ROOT, dataset_root


def load_patients():
    root = dataset_root()
    external = root != ROOT
    path = root / "patient_registry.json" if external else ROOT / "patient_generation" / "scenarios.json"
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
