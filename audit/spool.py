"""Transaction-bound storage for the optional encrypted audit journal."""
import hashlib
import hmac
import json
import os
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException


DIRECTORY_ENV = "ECHIAS_AUDIT_JOURNAL_DIR"
KEY_ENV = "ECHIAS_AUDIT_JOURNAL_KEY"
MAX_CAPACITY = 1024
MAX_BODY = 16 * 1024
EMPTY_DIGEST = bytes(32)
DOMAIN = b"ECHIAS-audit-journal-v1/"


def unavailable(detail):
    return HTTPException(503, detail=detail)


def integrity_error():
    return unavailable("Audit journal integrity could not be verified")


def locations(db):
    directory, key = os.getenv(DIRECTORY_ENV), os.getenv(KEY_ENV)
    if not directory or not key:
        raise unavailable("Configure both the audit journal directory and key path")
    directory, key = Path(directory).resolve(), Path(key).resolve()
    state = Path(db.execute("PRAGMA database_list").fetchone()["file"]).resolve().parent
    path = (directory / "outage.sqlite3").resolve()
    if (directory.is_relative_to(state) or state.is_relative_to(directory) or path.parent != directory
            or key.is_relative_to(directory) or key.is_relative_to(state)):
        raise unavailable("Use separate locations for the emergency state, audit journal and journal key")
    return path, key


def read_key(path):
    try:
        with path.open("rb") as source:
            key = source.read(33)
    except OSError as exc:
        raise unavailable("Audit journal key is unavailable") from exc
    if len(key) != 32:
        raise unavailable("Audit journal key must contain 32 bytes")
    return key


@dataclass(frozen=True)
class JournalState:
    journal_id: str
    capacity: int
    reconciled: int = 0
    tail: int = 0
    digest: bytes = EMPTY_DIGEST

    @property
    def pending(self):
        return self.tail - self.reconciled

    def signature(self, key):
        fields = [self.journal_id, self.capacity, self.reconciled, self.tail, self.digest.hex()]
        return hmac.digest(key, DOMAIN + b"state/" + json.dumps(fields).encode("ascii"), "sha256")

    def associated_data(self, seq):
        return DOMAIN + self.journal_id.encode("ascii") + seq.to_bytes(8, "big")


def registered_state(db):
    row = db.execute("SELECT * FROM main.audit_journal_state WHERE singleton=1").fetchone()
    if row is None and (os.getenv(DIRECTORY_ENV) or os.getenv(KEY_ENV)):
        raise unavailable("Initialize the configured audit journal for this dataset")
    return row


def authenticate(db, row):
    path, key_path = locations(db)
    key = read_key(key_path)
    state = JournalState(row["journal_id"], row["capacity"], row["reconciled"], row["tail"], row["digest"])
    if (not isinstance(state.journal_id, str) or len(state.journal_id) != 32
            or not state.journal_id.isascii() or not isinstance(state.digest, bytes) or len(state.digest) != 32
            or not all(type(n) is int for n in (state.capacity, state.reconciled, state.tail))
            or not 1 <= state.capacity <= MAX_CAPACITY or not 0 <= state.reconciled <= state.tail
            or state.pending > state.capacity or not isinstance(row["signature"], bytes)
            or not hmac.compare_digest(row["signature"], state.signature(key))):
        raise integrity_error()
    return state, path, key


def attach(db, path, *, create=False):
    attached = next((row for row in db.execute("PRAGMA database_list") if row["name"] == "outage"), None)
    if attached is None:
        mode = "rwc" if create else "rw"
        try:
            db.execute("ATTACH DATABASE ? AS outage", (path.as_uri() + "?mode=" + mode,))
        except sqlite3.Error as exc:
            raise unavailable("Audit journal database is unavailable") from exc
    elif Path(attached["file"]).resolve() != path:
        raise integrity_error()
    # A disk-backed rollback journal in each database makes the authority
    # change and the encrypted intent one crash-atomic SQLite commit.
    for schema in ("main", "outage"):
        mode = db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0]
        sync = db.execute(f"PRAGMA {schema}.synchronous").fetchone()[0]
        if mode not in {"delete", "truncate", "persist"} or sync < 2:
            raise unavailable("Audit journaling requires SQLite rollback journals and FULL synchronous writes")


def next_digest(previous, seq, payload):
    return hashlib.sha256(previous + seq.to_bytes(8, "big") + payload).digest()


def verified_entries(db, state, path, key):
    attach(db, path)
    seal = db.execute("SELECT signature FROM outage.seal WHERE singleton=1").fetchone()
    if not seal or seal[0] != state.signature(key):
        raise integrity_error()
    # Limit both dimensions before loading data from the separate journal file.
    max_payload = 12 + MAX_BODY + 16  # nonce + plaintext + AES-GCM tag
    rows = db.execute("SELECT seq, substr(payload, 1, ?) AS payload FROM outage.entries ORDER BY seq LIMIT ?",
                      (max_payload + 1, state.pending + 1)).fetchall()
    if len(rows) != state.pending:
        raise integrity_error()
    digest = EMPTY_DIGEST
    for expected, row in enumerate(rows, state.reconciled + 1):
        payload = row["payload"]
        if row["seq"] != expected or not isinstance(payload, bytes) or not 28 < len(payload) <= max_payload:
            raise integrity_error()
        digest = next_digest(digest, expected, payload)
    if not hmac.compare_digest(state.digest, digest):
        raise integrity_error()
    return rows


def save_state(db, state, key):
    signature = state.signature(key)
    db.execute("INSERT OR REPLACE INTO main.audit_journal_state "
               "(singleton, journal_id, capacity, reconciled, tail, digest, signature) VALUES (1, ?, ?, ?, ?, ?, ?)",
               (state.journal_id, state.capacity, state.reconciled, state.tail, state.digest, signature))
    db.execute("INSERT OR REPLACE INTO outage.seal(singleton, signature) VALUES (1, ?)", (signature,))


def cipher(key):
    return AESGCM(hmac.digest(key, DOMAIN + b"encryption", "sha256"))


def storage_outage(exc):
    # The extended result code's low byte distinguishes storage failures from
    # constraints, corruption and authorization errors. Python 3.10 exposes
    # only SQLite's message, so accept its exact standard storage messages.
    code = getattr(exc, "sqlite_errorcode", None)
    if code is None:
        return str(exc) in {"database is locked", "database table is locked", "database or disk is full",
                            "disk I/O error", "attempt to write a readonly database"}
    return (code & 0xff) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_FULL,
                             sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY}


def persist_event(db, case_id, body, append_primary):
    row = registered_state(db)
    if row is None:
        append_primary(db, case_id, body)
        return
    if not db.in_transaction:
        raise unavailable("Audit journaling requires an active emergency transaction")
    state, path, key = authenticate(db, row)
    if not state.pending:
        db.execute("SAVEPOINT canonical_audit")
        try:
            append_primary(db, case_id, body)
        except sqlite3.OperationalError as exc:
            if not db.in_transaction or not storage_outage(exc):
                raise
            db.execute("ROLLBACK TO canonical_audit")
        else:
            db.execute("RELEASE canonical_audit")
            return
        db.execute("RELEASE canonical_audit")

    verified_entries(db, state, path, key)
    if state.pending == state.capacity:
        raise unavailable("Audit journal is full")
    if not db.execute("SELECT 1 FROM main.cases WHERE id=?", (case_id,)).fetchone():
        raise unavailable("Audit journal event has no emergency case")
    plaintext = body.encode("utf-8")
    if len(plaintext) > MAX_BODY:
        raise unavailable("Audit event exceeds the journal entry size limit")
    seq = state.tail + 1
    nonce = os.urandom(12)
    payload = nonce + cipher(key).encrypt(nonce, plaintext, state.associated_data(seq))
    db.execute("INSERT INTO outage.entries(seq, payload) VALUES (?, ?)", (seq, payload))
    save_state(db, replace(state, tail=seq, digest=next_digest(state.digest, seq, payload)), key)


def require_reconciled(db):
    row = registered_state(db)
    if row is not None:
        state, _, _ = authenticate(db, row)
        if state.pending:
            raise unavailable("Audit history is awaiting journal reconciliation")
