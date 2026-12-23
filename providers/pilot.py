"""Private routing metadata for the synthetic V2 registry and V3 provider pilot.

This is separate from the older HIP demo, whose inventory assumes one document
per patient at each site. No patient-facing route or record grant is created.
"""
import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from patient_generation.pilot.dataset import COHORT, ROOT, build_cohort, verify


@dataclass(frozen=True)
class PilotVisit:
    patient_id: str
    doctor_id: str
    hospital_id: str
    hospital_name: str
    hip_id: str
    local_patient_ref: str
    visit_date: str
    context_id: str
    document_id: str
    file: str
    sha256: str


@dataclass(frozen=True)
class PilotCatalog:
    visits: tuple[PilotVisit, ...]

    def for_patient(self, patient_id: str, *, hospital_id: str | None = None) -> tuple[PilotVisit, ...]:
        """Look up visits by exact local registry IDs, preserving every encounter."""
        return tuple(v for v in self.visits if v.patient_id == patient_id
                     and (hospital_id is None or v.hospital_id == hospital_id))


def load_pilot(root: Path = COHORT) -> PilotCatalog:
    """Verify the full export before indexing any visits, including its validation receipt."""
    # Rebuild from the pinned histories and V2 crosswalk. Editing both a JSON
    # document and its manifest cannot change the patient or site of a visit.
    expected = build_cohort()
    paths = verify(root, expected)
    digest = sha256()
    for path in sorted(paths):
        name = path.relative_to(root).as_posix()
        digest.update(f"{name} {sha256(expected[name]).hexdigest()}\n".encode())
    report = json.loads((ROOT / "cohort-validation-6.5.0.json").read_bytes())
    hl7 = report["hl7_validation"]
    if (report["datasets"] != [{"name": "cohort", "documents": len(paths), "inventory_sha256": digest.hexdigest()}]
            or report["unique_documents"] != len(paths) or report["schema_or_declaration_errors"]
            or hl7["documents"] != len(paths) or hl7["has_errors"]):
        raise ValueError("Pilot documents do not match the validated V3 inventory")

    manifest = json.loads(expected["manifest.json"])
    visits = tuple(
        PilotVisit(
            patient_id=patient["patient_id"], doctor_id=doc["doctor_id"],
            hospital_id=doc["hospital_id"], hospital_name=doc["hospital"],
            hip_id=doc["hip_id"], local_patient_ref=doc["local_patient_ref"],
            visit_date=doc["date"], context_id=doc["context_id"],
            document_id=doc["document_id"], file=doc["file"], sha256=doc["sha256"],
        )
        for patient in manifest["patients"] for doc in patient["documents"]
    )
    return PilotCatalog(visits)
