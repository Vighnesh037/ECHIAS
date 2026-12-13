"""Short-lived identity corroboration for opening a synthetic emergency case."""
from hashlib import sha256
from time import time

from fastapi import HTTPException

from emergency_store import canonical, transaction


def handle_hash(capture_id):
    return sha256(capture_id.encode("ascii")).hexdigest()


def dataset_binding(dataset):
    return sha256(canonical(dataset).encode("utf-8")).hexdigest()


def issue_handoff(capture_id, owner, dataset, patient_key, deadline):
    with transaction(write=True) as db:
        now = time()
        db.execute("DELETE FROM fingerprint_handoffs WHERE expires_at <= ?", (now,))
        if deadline <= now:
            raise HTTPException(404, detail="Synthetic capture not found or expired")
        db.execute(
            "INSERT INTO fingerprint_handoffs(handle_hash, facility_id, requester_id, dataset_binding, patient_key, "
            "purpose, expires_at) VALUES (?, ?, ?, ?, ?, 'emergency_care', ?) ON CONFLICT(handle_hash) DO NOTHING",
            (handle_hash(capture_id), *owner, dataset_binding(dataset), patient_key, deadline),
        )
    return capture_id


def find_handoff(db, capture_id, clinician, dataset):
    row = db.execute(
        "SELECT * FROM fingerprint_handoffs WHERE handle_hash=? AND facility_id=? AND requester_id=? "
        "AND dataset_binding=? AND purpose='emergency_care' AND expires_at>?",
        (handle_hash(capture_id), clinician.facility_id, clinician.clinician_id, dataset_binding(dataset), time()),
    ).fetchone()
    if row is None:
        raise HTTPException(404, detail="Corroborated case handoff not found or expired")
    return row
