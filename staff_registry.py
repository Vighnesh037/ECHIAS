"""Local operator controls for the synthetic facility and staff registry."""
import argparse
import json
from contextlib import contextmanager

from fastapi import HTTPException

from emergency_store import timestamp, transaction


STATUSES = ("active", "suspended", "expired")
SCHEMA = (
    """CREATE TABLE registry_assignments (
        id TEXT PRIMARY KEY NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('facility', 'clinician', 'approver', 'reviewer')),
        facility_id TEXT REFERENCES registry_assignments(id),
        CHECK((role = 'facility') = (facility_id IS NULL))
    )""",
    """CREATE TABLE registry_changes (
        audit_id INTEGER PRIMARY KEY,
        subject_id TEXT NOT NULL REFERENCES registry_assignments(id),
        status TEXT NOT NULL CHECK(status IN ('active', 'suspended', 'expired')),
        verified_at TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL
    )""",
    "CREATE INDEX registry_by_subject ON registry_changes(subject_id, audit_id)",
    """CREATE TRIGGER registry_no_update BEFORE UPDATE ON registry_changes BEGIN
        SELECT RAISE(ABORT, 'Registry history is append-only');
    END""",
    """CREATE TRIGGER registry_no_delete BEFORE DELETE ON registry_changes BEGIN
        SELECT RAISE(ABORT, 'Registry history is append-only');
    END""",
    """CREATE TRIGGER registry_no_replace BEFORE INSERT ON registry_changes
    WHEN EXISTS (SELECT 1 FROM registry_changes WHERE audit_id = NEW.audit_id) BEGIN
        SELECT RAISE(ABORT, 'Registry history is append-only');
    END""",
    """CREATE TRIGGER registry_order AFTER INSERT ON registry_changes
    WHEN NEW.audit_id <= 0 OR NEW.audit_id < (SELECT MAX(audit_id) FROM registry_changes) BEGIN
        SELECT RAISE(ABORT, 'Registry changes must follow existing history');
    END""",
    """CREATE VIEW registry_current AS
       SELECT a.id, a.role, a.facility_id, c.status, c.verified_at, c.audit_id
       FROM registry_assignments a JOIN registry_changes c ON c.audit_id = (
           SELECT MAX(audit_id) FROM registry_changes WHERE subject_id = a.id
       )""",
)


def _initialized(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name = 'registry_assignments'").fetchone() is not None


def _initialize(db):
    # Run once under the authority's write lock. Never recreate a missing assignment at login.
    if _initialized(db):
        return
    from clinician_auth import STAFF_ASSIGNMENTS, FACILITY_ACTIVE

    fixtures = [(facility, "facility", None, "active") for facility in FACILITY_ACTIVE]
    fixtures.extend((*assignment, "active") for assignment in STAFF_ASSIGNMENTS.values())
    fixtures.extend([
        ("SYN-FACILITY-SUSPENDED", "facility", None, "suspended"),
        ("SYN-CLINICIAN-EXPIRED", "clinician", "SYN-FACILITY-1", "expired"),
    ])
    for statement in SCHEMA:
        db.execute(statement)
    now = timestamp()
    db.executemany("INSERT INTO registry_assignments VALUES (?, ?, ?)", [entry[:3] for entry in fixtures])
    db.executemany(
        "INSERT INTO registry_changes(subject_id, status, verified_at, actor, reason) "
        "VALUES (?, ?, ?, 'fixture', 'Synthetic registry initialization')",
        [(subject, status, now) for subject, _, _, status in fixtures],
    )


@contextmanager
def registry(db=None, *, write=False):
    """Reuse an open case transaction, including its authorization snapshot."""
    if db is not None:
        _initialize(db)
        yield db
        return
    if not write:
        with transaction() as connection:
            if _initialized(connection):
                yield connection
                return
    with transaction(write=True) as connection:
        _initialize(connection)
        yield connection


def current(db, subject_id):
    return db.execute("SELECT * FROM registry_current WHERE id = ?", (subject_id,)).fetchone()


def set_status(subject_id, status, reason):
    if status not in STATUSES:
        raise ValueError("Unknown registry status.")
    reason = reason.strip()
    if not 8 <= len(reason) <= 500:
        raise ValueError("Provide a reason between 8 and 500 characters.")
    with registry(write=True) as db:
        entry = current(db, subject_id)
        if not entry:
            raise ValueError("Unknown synthetic registry entry.")
        if entry["status"] == status:
            return dict(entry)
        db.execute(
            "INSERT INTO registry_changes(subject_id, status, verified_at, actor, reason) "
            "VALUES (?, ?, ?, 'registry_operator', ?)", (subject_id, status, timestamp(), reason),
        )
        if status != "active" and entry["role"] in ("facility", "clinician"):
            # Reinstatement cannot resurrect an old token or an in-flight disclosure.
            owner = "$.facility_id" if entry["role"] == "facility" else "$.requester_id"
            db.execute("UPDATE tokens SET state = 'revoked' WHERE state IN ('issued', 'used') "
                       "AND case_id IN (SELECT id FROM cases WHERE json_extract(body, ?) = ?)",
                       (owner, subject_id))
        return dict(current(db, subject_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list", help="List effective synthetic assignments and statuses")
    changes = commands.add_parser("history", help="List status changes in audit order")
    changes.add_argument("subject_id", nargs="?")
    update = commands.add_parser("set-status", help="Change a facility or staff status")
    update.add_argument("subject_id")
    update.add_argument("status", choices=STATUSES)
    update.add_argument("--reason", required=True)
    args = parser.parse_args()
    try:
        if args.action == "set-status":
            result = set_status(args.subject_id, args.status, args.reason)
        else:
            with registry() as db:
                if args.action == "list":
                    rows = db.execute("SELECT * FROM registry_current ORDER BY id")
                else:
                    rows = db.execute("SELECT * FROM registry_changes WHERE ? IS NULL OR subject_id = ? "
                                      "ORDER BY audit_id", (args.subject_id, args.subject_id))
                result = [dict(row) for row in rows]
        print(json.dumps(result, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")


if __name__ == "__main__":
    main()
