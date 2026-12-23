"""Hospital-side service. Each login reads only its HFR queue in PostgreSQL."""
import os
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from backend import auth
from backend.emergency import event
from backend.identification import independent
from backend.registry import permitted
from backend.storage import connect
from backend.web import service

app = service("ECHIAS hospital review")


def serves(hospital):
    return os.getenv("ECHIAS_HOSPITAL_ID", hospital) == hospital


@app.post("/login")
def login(body: auth.PasswordLogin, request: Request, response: Response):
    account = body.account
    with connect() as db:
        if failure := auth.check_password(db, body, "hospital"):
            return failure
        if not serves(account) or not permitted("hospital", account, account):
            return auth.reject(db, account, "hospital_rejected")
        db.execute("UPDATE login_state SET failures=0 WHERE account=%s", (account,))
        auth.record(db, account, "hospital_login", hospital=account)
        return auth.start_session(db, request, response, account, "hospital", account)


@app.post("/logout")
def logout(request: Request, response: Response):
    return auth.end_session(request, response, auth.HOSPITAL_COOKIE)


@app.get("/me")
def reviewer(request: Request):
    user = auth.read_session(request, auth.HOSPITAL_COOKIE)
    if user.role != "hospital" or not serves(user.hospital):
        raise HTTPException(403, "Hospital login required")
    return user


@app.get("/profile")
def profile(user=Depends(reviewer)):
    with connect("registry") as db:
        row = db.execute("SELECT name FROM hospitals WHERE id=%s", (user.hospital,)).fetchone()
        if not row:
            raise HTTPException(403, "Hospital unavailable")
        return dict(hospital=row[0])


@app.get("/queue")
def queue(user=Depends(reviewer)):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        cases = cur.execute("""SELECT id,doctor,hospital,scenario,justification,urgency,opened_at,review_until
                              FROM case_status WHERE hospital=%s AND status='pending'
                              ORDER BY opened_at LIMIT 100""", (user.hospital,)).fetchall()
    if cases:
        with connect("registry") as registry:
            names = dict(registry.execute("""SELECT d.id,d.name FROM doctors d
                JOIN affiliations a ON d.id=a.doctor WHERE a.hospital=%s AND d.id=ANY(%s)""",
                (user.hospital, [c["doctor"] for c in cases])))
        for case in cases:
            case["doctor_name"] = names.get(case["doctor"])
    return cases


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=180)


@app.post("/queue/{case_id}")
def decide(case_id: UUID, body: Decision, user=Depends(reviewer)):
    with connect() as db:
        row = db.execute("""SELECT doctor FROM cases WHERE id=%s AND hospital=%s FOR UPDATE""",
                         (case_id, user.hospital)).fetchone()
        if not row:
            raise HTTPException(404, "Case unavailable")
        doctor, = row
        if body.decision == "approved" and not permitted("doctor", doctor, user.hospital):
            raise HTTPException(403, "Doctor affiliation no longer valid")
        updated = db.execute("""
            UPDATE cases c SET decision=%s, reviewed_by=%s, reviewed_at=statement_timestamp(),
                review_note=%s, expires_at=CASE WHEN %s THEN statement_timestamp()+interval '15 minutes' END
            FROM case_status s WHERE c.id=%s AND c.id=s.id AND s.status='pending'
            RETURNING c.reviewed_at""",
            (body.decision, user.account, body.note, body.decision == "approved", case_id)).fetchone()
        if not updated:
            raise HTTPException(409, "Case no longer awaiting review")
        event(db, user, case_id, "hospital_" + body.decision, doctor=doctor, note=body.note)
        return dict(id=case_id, status=body.decision, reviewed_at=updated[0])


@app.get("/checks")
def checks(user=Depends(reviewer)):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        return cur.execute("""SELECT s.id,s.doctor,i.deadline FROM case_status s
                              JOIN identification i ON s.id=i.case_id
                              WHERE s.hospital=%s AND s.status='approved'
                              AND i.candidate IS NOT NULL AND i.outcome='review_requested'
                              AND i.deadline>clock_timestamp()
                              ORDER BY i.deadline""", (user.hospital,)).fetchall()


class IndependentCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(pattern="^ABHA[0-9]{6}$")
    record_checked: Literal[True]


@app.post("/checks/{case_id}")
def check(case_id: UUID, body: IndependentCheck, user=Depends(reviewer)):
    result = independent(case_id, user, body.reference)
    return dict(status=result["status"])
