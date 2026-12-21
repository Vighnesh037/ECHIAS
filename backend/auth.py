import hashlib
import os
import secrets
import time
from dataclasses import dataclass

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from backend.registry import permitted
from backend.storage import connect

router = APIRouter(prefix="/auth")
COOKIE = "__Host-echias"
hasher = PasswordHasher()
dummy = hasher.hash(secrets.token_hex(32))


class DoctorLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(pattern="^[A-Z0-9]{3,24}$")
    hospital: str = Field(pattern="^[A-Z0-9]{3,32}$")


class AdminLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(pattern="^[A-Z0-9]{3,24}$")
    password: str = Field(min_length=1, max_length=128)


class Verification(BaseModel):
    challenge: str = Field(max_length=64)
    code: str = Field(pattern="^[0-9]{6}$")
    hospital: str | None = Field(default=None, max_length=32)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def record(db, account, action, **details):
    db.execute("INSERT INTO events(actor,action,details) VALUES (%s,%s,%s)",
               (account, action, Jsonb(details)))


def reject(db, account, action, increment=False, **details):
    if increment:
        db.execute("""UPDATE login_state SET failures=CASE WHEN last_failure >
                      now()-interval '10 minutes' THEN failures+1 ELSE 1 END,
                      last_failure=now() WHERE account=%s""", (account,))
    record(db, account, action, **details)
    return JSONResponse({"detail": "Authentication failed"}, status_code=401)


def state(db, account):
    return db.execute("""SELECT role,password_hash,otp_secret,last_step,
                         failures>=5 AND last_failure>now()-interval '10 minutes'
                         FROM accounts JOIN login_state ON account=id
                         WHERE id=%s AND role='super_admin' FOR UPDATE OF login_state""",
                      (account,)).fetchone()


def start_session(db, request, response, account, role, hospital):
    db.execute("DELETE FROM sessions WHERE digest=%s OR deadline<=now() OR idle_until<=now()",
               (digest(request.cookies.get(COOKIE, "")),))
    session = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(digest,account,hospital) VALUES (%s,%s,%s)",
               (digest(session), account, hospital))
    response.set_cookie(COOKIE, session, secure=True, httponly=True, samesite="strict", max_age=28800)
    return dict(account=account, role=role, hospital=hospital)


@router.post("/login")
def login(body: DoctorLogin | AdminLogin, request: Request, response: Response):
    account = body.account
    with connect() as db:
        if isinstance(body, DoctorLogin):
            if not permitted("doctor", account, body.hospital):
                return reject(db, account, "registration_rejected", hospital=body.hospital)
            if not db.execute("SELECT ensure_doctor(%s)", (account,)).fetchone()[0]:
                return reject(db, account, "role_conflict", hospital=body.hospital)
            record(db, account, "registry_login", hospital=body.hospital)
            return start_session(db, request, response, account, "doctor", body.hospital)

        row = state(db, account)
        try:
            hasher.verify(row[1] if row and row[1] else dummy, body.password)
        except VerifyMismatchError:
            return reject(db, account, "password_failed", bool(row and not row[4]))
        if not row or row[4]:
            return reject(db, account, "login_locked")
        challenge = secrets.token_urlsafe(32)
        db.execute("""INSERT INTO challenges(digest,account) VALUES (%s,%s)
                      ON CONFLICT(account) DO UPDATE SET digest=excluded.digest,
                      deadline=excluded.deadline""", (digest(challenge), account))
        record(db, account, "password_verified")
        return dict(challenge=challenge)


@router.post("/verify")
def verify(body: Verification, response: Response, request: Request):
    token = digest(body.challenge)
    with connect() as db:
        match = db.execute("SELECT account FROM challenges WHERE digest=%s", (token,)).fetchone()
        if not match:
            return reject(db, "unknown", "challenge_invalid")
        account, = match
        row = state(db, account)
        if not row:
            return reject(db, account, "challenge_rejected")
        role, _, encrypted, previous, locked = row
        if locked or not db.execute("""SELECT 1 FROM challenges WHERE digest=%s
                                       AND deadline>clock_timestamp()""", (token,)).fetchone():
            return reject(db, account, "challenge_rejected")
        if not permitted(role, account, body.hospital):
            return reject(db, account, "hospital_rejected", True)
        secret = Fernet(os.environ["ECHIAS_OTP_KEY"].encode()).decrypt(encrypted).decode()
        now = int(time.time())
        if now // 30 <= previous or not pyotp.TOTP(secret).verify(body.code, for_time=now):
            return reject(db, account, "otp_rejected", True)
        db.execute("UPDATE login_state SET failures=0,last_step=%s WHERE account=%s", (now // 30, account))
        db.execute("DELETE FROM challenges WHERE account=%s", (account,))
        record(db, account, "mfa_verified")
        return start_session(db, request, response, account, role, None)


@dataclass(frozen=True)
class Principal:
    account: str
    role: str
    hospital: str | None

    def require_case(self, doctor, hospital):
        if self.role != "doctor" or (doctor, hospital) != (self.account, self.hospital):
            raise HTTPException(403, "Case access denied")


def current(request: Request):
    token = digest(request.cookies.get(COOKIE, ""))
    with connect() as db:
        row = db.execute("""UPDATE sessions s SET idle_until=now()+interval '15 minutes'
                            FROM accounts a WHERE s.account=a.id AND s.digest=%s
                            AND s.deadline>now() AND s.idle_until>now()
                            RETURNING s.account,a.role,s.hospital""", (token,)).fetchone()
        if row and permitted(row[1], row[0], row[2]):
            return Principal(*row)
        db.execute("DELETE FROM sessions WHERE digest=%s", (token,))
        if row:
            record(db, row[0], "registration_revoked")
    raise HTTPException(401, "Sign in required")


def require(role):
    def check(request: Request):
        user = current(request)
        if user.role != role:
            raise HTTPException(403, "Access denied")
        return user
    return check


doctor = require("doctor")
admin = require("super_admin")


@router.post("/logout")
def logout(request: Request, response: Response):
    with connect() as db:
        row = db.execute("DELETE FROM sessions WHERE digest=%s RETURNING account",
                         (digest(request.cookies.get(COOKIE, "")),)).fetchone()
        if row:
            record(db, row[0], "logout")
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return {"signed_out": True}
