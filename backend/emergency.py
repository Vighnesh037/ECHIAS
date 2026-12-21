"""Session-bound cases. Hospital review precedes patient identification."""
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend import auth
from backend.storage import connect
from database.seeds import SCENARIOS

router = APIRouter(prefix="/cases")


class Emergency(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scenario: str
    justification: str = Field(min_length=5, max_length=300)

    @field_validator("scenario")
    @classmethod
    def allowed(cls, value):
        if value not in SCENARIOS:
            raise ValueError("Unknown scenario")
        return value


def event(db, user, case_id, action, **details):
    db.execute("""INSERT INTO events(case_id,actor,action,details) VALUES (%s,%s,%s,%s)""",
               (case_id, user.account, action, Jsonb(dict(hospital=user.hospital, **details))))


def owned(db, request, user, case_id):
    with db.cursor(row_factory=dict_row) as cur:
        result = cur.execute("""SELECT id,doctor,hospital,scenario,justification,urgency,opened_at,
                                review_until,reviewed_at,review_note,status,expires_at,closed_at
                                FROM case_status WHERE id=%s AND originating_session=%s""",
                             (case_id, request.state.session_id)).fetchone()
    if not result:
        raise HTTPException(404, "Case unavailable")
    user.require_case(result["doctor"], result["hospital"])
    return result


@router.post("", status_code=201)
def create(body: Emergency, request: Request, user=Depends(auth.doctor)):
    case_id = uuid4()
    with connect() as db:
        db.execute("""INSERT INTO cases(id,doctor,hospital,scenario,justification,urgency,originating_session)
                      VALUES (%s,%s,%s,%s,%s,'critical',%s)""",
                   (case_id, user.account, user.hospital, body.scenario, body.justification,
                    request.state.session_id))
        event(db, user, case_id, "submitted_for_review", scenario=body.scenario)
        return owned(db, request, user, case_id)


@router.get("")
def recent(request: Request, user=Depends(auth.doctor)):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        return cur.execute("""SELECT id,scenario,status,opened_at FROM case_status
                              WHERE originating_session=%s AND doctor=%s AND hospital=%s
                              ORDER BY opened_at DESC LIMIT 30""",
                           (request.state.session_id, user.account, user.hospital)).fetchall()


@router.get("/{case_id}")
def status(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        return owned(db, request, user, case_id)


def locked_case(db, request, user, case_id):
    db.execute("SELECT id FROM cases WHERE id=%s AND originating_session=%s FOR UPDATE",
               (case_id, request.state.session_id))
    return owned(db, request, user, case_id)


def require_approval(db, request, user, case_id):
    case = locked_case(db, request, user, case_id)
    if case["status"] != "approved":
        raise HTTPException(403, "Active hospital approval required")
    return case


@router.get("/{case_id}/identification")
def identification_gate(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        case = require_approval(db, request, user, case_id)
        return dict(case=case_id, expires_at=case["expires_at"], step="identification")


@router.post("/{case_id}/close")
def close(case_id: UUID, request: Request, user=Depends(auth.doctor)):
    with connect() as db:
        case = locked_case(db, request, user, case_id)
        if case["status"] != "closed":
            db.execute("UPDATE cases SET closed_at=clock_timestamp() WHERE id=%s", (case_id,))
            event(db, user, case_id, "case_closed")
        return owned(db, request, user, case_id)
