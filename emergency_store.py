"""Persistent state for the synthetic emergency workflow."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from audit.spool import persist_event, require_reconciled
from providers.config import dataset_root

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS case_openings (
    key_digest TEXT PRIMARY KEY, request_digest TEXT NOT NULL,
    case_id TEXT NOT NULL UNIQUE REFERENCES cases(id)
);
CREATE INDEX IF NOT EXISTS cases_by_requester ON cases (
    json_extract(body, '$.facility_id'), json_extract(body, '$.requester_id'),
    json_extract(body, '$.created_at') DESC
);
CREATE TABLE IF NOT EXISTS fingerprint_handoffs (
    handle_hash TEXT PRIMARY KEY, facility_id TEXT NOT NULL, requester_id TEXT NOT NULL,
    dataset_binding TEXT NOT NULL, patient_key TEXT NOT NULL, purpose TEXT NOT NULL, expires_at REAL NOT NULL,
    case_id TEXT UNIQUE REFERENCES cases(id), request_digest TEXT
);
CREATE INDEX IF NOT EXISTS fingerprint_handoff_expiry ON fingerprint_handoffs(expires_at);
CREATE TABLE IF NOT EXISTS patient_notifications (
    case_id TEXT PRIMARY KEY REFERENCES cases(id), released_at TEXT, released_by TEXT, release_reason TEXT,
    read_at TEXT, deferred_at TEXT, deferred_by TEXT, defer_reason TEXT
);
CREATE TABLE IF NOT EXISTS patient_concerns (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), patient_key TEXT NOT NULL,
    facility_id TEXT NOT NULL, category TEXT NOT NULL, message TEXT NOT NULL, submitted_at TEXT NOT NULL,
    reviewer_id TEXT, outcome TEXT, review_reason TEXT, reviewed_at TEXT,
    UNIQUE(case_id, patient_key, category, message)
);
CREATE TABLE IF NOT EXISTS risk_decisions (
    alert_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision > 0), case_id TEXT NOT NULL REFERENCES cases(id),
    reviewer_id TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY(alert_id, revision)
);
CREATE INDEX IF NOT EXISTS risk_decisions_by_case ON risk_decisions(case_id);
CREATE TABLE IF NOT EXISTS discovery_audit (
    id INTEGER PRIMARY KEY, facility TEXT NOT NULL, capture_hash TEXT, body TEXT NOT NULL,
    previous TEXT NOT NULL, digest TEXT NOT NULL, UNIQUE(facility, capture_hash)
);
CREATE INDEX IF NOT EXISTS discovery_by_facility ON discovery_audit(facility,id);
CREATE TRIGGER IF NOT EXISTS discovery_no_update BEFORE UPDATE ON discovery_audit BEGIN
    SELECT RAISE(ABORT, 'Discovery history is append-only');
END;
CREATE TRIGGER IF NOT EXISTS discovery_no_delete BEFORE DELETE ON discovery_audit BEGIN
    SELECT RAISE(ABORT, 'Discovery history is append-only');
END;
CREATE TRIGGER IF NOT EXISTS discovery_no_replace BEFORE INSERT ON discovery_audit
WHEN EXISTS (SELECT 1 FROM discovery_audit WHERE id=NEW.id OR (facility=NEW.facility AND capture_hash=NEW.capture_hash))
BEGIN SELECT RAISE(ABORT, 'Discovery history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS discovery_append_in_order AFTER INSERT ON discovery_audit
WHEN NEW.id<=0 OR NEW.id < (SELECT MAX(id) FROM discovery_audit)
BEGIN SELECT RAISE(ABORT, 'Discovery events must follow existing history'); END;
CREATE TABLE IF NOT EXISTS facility_coverage (
    facility_id TEXT PRIMARY KEY, unavailable_until INTEGER NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fallback_reviews (
    case_id TEXT PRIMARY KEY REFERENCES cases(id), facility_id TEXT NOT NULL,
    requester_id TEXT NOT NULL, activated INTEGER NOT NULL, completed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS fallback_queue ON fallback_reviews(facility_id, completed, activated);
CREATE INDEX IF NOT EXISTS fallback_by_requester ON fallback_reviews(requester_id, activated);
CREATE TABLE IF NOT EXISTS scope_requests (
    parent_id TEXT NOT NULL REFERENCES cases(id), fingerprint TEXT NOT NULL,
    child_id TEXT NOT NULL UNIQUE REFERENCES cases(id),
    PRIMARY KEY (parent_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS tokens (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
    expires INTEGER NOT NULL, state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tokens_by_case ON tokens(case_id);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
    body TEXT NOT NULL, previous TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_by_case ON audit(case_id, id);
CREATE TABLE IF NOT EXISTS audit_journal_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), journal_id TEXT NOT NULL, capacity INTEGER NOT NULL,
    reconciled INTEGER NOT NULL, tail INTEGER NOT NULL, digest BLOB NOT NULL, signature BLOB NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN
    SELECT RAISE(ABORT, 'Audit events are append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN
    SELECT RAISE(ABORT, 'Audit events are append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_no_replace BEFORE INSERT ON audit
WHEN EXISTS (SELECT 1 FROM audit WHERE id = NEW.id) BEGIN
    SELECT RAISE(ABORT, 'Audit events are append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_append_in_order AFTER INSERT ON audit
WHEN NEW.id <= 0 OR NEW.id < (SELECT MAX(id) FROM audit) BEGIN
    SELECT RAISE(ABORT, 'Audit events must follow existing history');
END;
"""


def state_directory():
    return Path(os.getenv("ECHIAS_STATE_DIR", str(dataset_root() / ".echias_state")))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def transaction(*, write=False, existing=False):
    try:
        directory = state_directory()
        if not existing:
            directory.mkdir(parents=True, exist_ok=True)
        path = (directory / "emergency.sqlite3").resolve()
        uri = path.as_uri() + ("?mode=rw" if existing else "")
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(SCHEMA)
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, detail="Emergency case storage is unavailable") from exc


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def case_binding(case):
    fields = [case[key] for key in ("case_id", "patient_key", "facility_id", "requester_id")]
    return hashlib.sha256(canonical(fields).encode("utf-8")).hexdigest()


def load_case(db, case_id):
    row = db.execute("SELECT body FROM cases WHERE id = ?", (str(case_id),)).fetchone()
    return json.loads(row["body"]) if row else None


def save_case(db, case):
    db.execute(
        "INSERT INTO cases VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET body = excluded.body",
        (case["case_id"], canonical(case)),
    )


def audit_digest(previous, body):
    return hashlib.sha256((previous + ":" + body).encode("utf-8")).hexdigest()


def parse_audit_body(body):
    try:
        event = json.loads(body)
        if not isinstance(event, dict) or set(event) != {"case_id", "actor_id", "event", "timestamp", "details"}:
            return None
        if (not isinstance(event["details"], dict)
                or not all(isinstance(event[k], str) and event[k] for k in ("case_id", "actor_id", "event", "timestamp"))
                or canonical(event) != body):
            return None
        return event
    except (ValueError, RecursionError):
        return None


def validated_audit_event(row, previous):
    """Return a canonical event only if it belongs to this case and follows its predecessor."""
    body = row["body"]
    if not isinstance(body, str) or row["previous"] != previous or row["digest"] != audit_digest(previous, body):
        return None
    event = parse_audit_body(body)
    return event if event and event["case_id"] == row["case_id"] else None


def append_audit_body(db, case_id, body):
    """Append an original canonical event, including its original timestamp."""
    row = db.execute("SELECT digest FROM audit WHERE case_id = ? ORDER BY id DESC LIMIT 1", (case_id,)).fetchone()
    previous = row["digest"] if row else ""
    db.execute("INSERT INTO audit(case_id, body, previous, digest) VALUES (?, ?, ?, ?)",
               (case_id, body, previous, audit_digest(previous, body)))


def record_event(db, case_id, actor_id, event, **details):
    body = canonical({
        "case_id": case_id, "actor_id": actor_id, "event": event,
        "timestamp": timestamp(), "details": details,
    })
    persist_event(db, case_id, body, append_audit_body)


def case_history(db, case_id):
    require_reconciled(db)
    previous = ""
    events = []
    for row in db.execute("SELECT * FROM audit WHERE case_id = ? ORDER BY id", (case_id,)):
        event = validated_audit_event(row, previous)
        if event is None:
            return {"case_id": case_id, "chain_valid": False, "invalid_event_id": row["id"], "events": []}
        events.append({"event_id": row["id"], **event, "digest": row["digest"]})
        previous = row["digest"]
    return {"case_id": case_id, "chain_valid": bool(events), "events": events}
