"""Case-bound identification. Capture adapters supply match results, never browser-selected IDs."""
import secrets
from dataclasses import dataclass
from collections.abc import Callable
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict

from backend import auth
from backend.emergency import event, require_approval
from backend.registry import permitted
from backend.storage import connect

router = APIRouter(prefix="/cases/{case_id}/identity")


@dataclass(frozen=True)
class Capture:
    outcome: str
    patient: str | None = None
    finger: str | None = None


class BirthDate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dob: date


def progress(db, case_id):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute("""SELECT *,deadline>clock_timestamp() AS live FROM identification
                              WHERE case_id=%s""", (case_id,)).fetchone()


def public(row):
    if not row:
        return dict(status="idle")
    if row["method"]:
        return dict(status="verified", method=row["method"])
    if row["failures"] >= 3:
        return dict(status="unidentified")
    if not row["live"]:
        return dict(status="expired")
    return dict(status="corroborate" if row["candidate"] else "waiting",
                pairing=row["pairing"], deadline=row["deadline"], outcome=row["outcome"],
                remaining=3-row["failures"])


def active(row):
    if public(row)["status"] not in ("waiting", "corroborate"):
        raise HTTPException(409, "No active capture")


@router.get("")
def status(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        require_approval(db, request, user, case_id)
        return public(progress(db, case_id))


@router.post("")
def start(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        require_approval(db, request, user, case_id)
        row = progress(db, case_id)
        if public(row)["status"] in ("idle", "expired"):
            pairing = secrets.token_hex(6).upper()
            db.execute("""INSERT INTO identification(case_id,pairing,deadline)
                          VALUES (%s,%s,now()+interval '3 minutes')
                          ON CONFLICT(case_id) DO UPDATE SET pairing=excluded.pairing,
                            deadline=excluded.deadline,candidate=NULL,finger=NULL,outcome='waiting'""",
                       (case_id, pairing))
            event(db, user, case_id, "capture_requested")
        return public(progress(db, case_id))


def fail(db, user, case_id, outcome):
    db.execute("""UPDATE identification SET failures=failures+1,outcome=%s,
                  candidate=NULL,finger=NULL,pairing=CASE WHEN failures<2 THEN pairing END
                  WHERE case_id=%s""", (outcome, case_id))
    event(db, user, case_id, "identity_failed", reason=outcome)
    return public(progress(db, case_id))


def verify(db, user, case_id, method):
    # Recheck the request and capture deadlines at the write boundary.
    result = db.execute("""UPDATE cases c SET patient=i.candidate
                           FROM identification i JOIN case_status s ON i.case_id=s.id
                           WHERE c.id=i.case_id AND c.id=%s AND c.patient IS NULL
                           AND i.candidate IS NOT NULL AND i.deadline>clock_timestamp()
                           AND s.status='approved' RETURNING c.patient""", (case_id,)).fetchone()
    if not result:
        raise HTTPException(409, "Verification expired or already completed")
    db.execute("""UPDATE identification SET pairing=NULL,candidate=NULL,finger=NULL,
                  method=%s,verified_at=clock_timestamp(),outcome='verified' WHERE case_id=%s""",
               (method, case_id))
    event(db, user, case_id, "identity_verified", method=method, patient=result[0])
    return public(progress(db, case_id))


@router.post("/dob")
def dob(case_id: UUID, body: BirthDate, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        require_approval(db, request, user, case_id)
        row = progress(db, case_id)
        active(row)
        if not row["candidate"]:
            raise HTTPException(409, "Fingerprint required")
        with connect("registry") as registry:
            if not registry.execute("SELECT 1 FROM patients WHERE id=%s AND dob=%s",
                                    (row["candidate"], body.dob)).fetchone():
                return fail(db, user, case_id, "mismatch")
        return verify(db, user, case_id, "dob")


def external_case(db, case_id, hospital=None):
    row = db.execute("""SELECT doctor,hospital FROM cases WHERE id=%s FOR UPDATE""",
                     (case_id,)).fetchone()
    if not row or (hospital and hospital != row[1]):
        raise HTTPException(404, "Case unavailable")
    if not db.execute("SELECT 1 FROM case_status WHERE id=%s AND status='approved'", (case_id,)).fetchone():
        raise HTTPException(403, "Active hospital approval required")
    if not permitted("doctor", *row):
        raise HTTPException(403, "Registration invalid")
    return auth.Principal(row[0], "doctor", row[1])


def receive(pairing, match: Callable[[], Capture], source):
    """Called by the trusted adapter only. All three paths serialize on the case."""
    with connect() as db:
        found = db.execute("SELECT case_id FROM identification WHERE pairing=%s", (pairing,)).fetchone()
        if not found:
            raise HTTPException(404, "Scan code unavailable")
        case_id, = found
        user = external_case(db, case_id)
        row = progress(db, case_id)
        active(row)
        if row["pairing"] != pairing:
            raise HTTPException(409, "Scan code expired")
        capture = match()
        active(progress(db, case_id))
        event(db, user, case_id, "capture_received", source=source, result=capture.outcome)
        if capture.outcome != "matched" or not capture.patient or not capture.finger:
            return fail(db, user, case_id, capture.outcome)
        if row["candidate"]:
            if row["candidate"] != capture.patient or row["finger"] == capture.finger:
                return fail(db, user, case_id, "mismatch")
            return verify(db, user, case_id, "second_finger")
        db.execute("""UPDATE identification SET candidate=%s,finger=%s,outcome='matched'
                      WHERE case_id=%s""", (capture.patient, capture.finger, case_id))
        return public(progress(db, case_id))


@router.post("/hospital")
def request_check(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        require_approval(db, request, user, case_id)
        row = progress(db, case_id)
        active(row)
        if not row["candidate"]:
            raise HTTPException(409, "Fingerprint required")
        if row["outcome"] != "review_requested":
            db.execute("UPDATE identification SET outcome='review_requested' WHERE case_id=%s", (case_id,))
            event(db, user, case_id, "independent_check_requested")
        return public(progress(db, case_id))


def independent(case_id, user, reference):
    with connect() as db:
        external_case(db, case_id, user.hospital)
        row = progress(db, case_id)
        active(row)
        if not row["candidate"] or row["outcome"] != "review_requested":
            raise HTTPException(409, "Independent check not requested")
        if row["candidate"] != reference:
            return fail(db, user, case_id, "mismatch")
        return verify(db, user, case_id, "hospital")
