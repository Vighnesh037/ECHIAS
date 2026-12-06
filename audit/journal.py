"""Provision, inspect and reconcile the local emergency audit journal."""
import argparse
import json
import os
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from fastapi import HTTPException

import emergency_store
from audit.files import publish_new
from audit.spool import (
    EMPTY_DIGEST, MAX_CAPACITY, JournalState, attach, authenticate, cipher, integrity_error,
    locations, read_key, registered_state, save_state, unavailable, verified_entries,
)


def report(state):
    return {"capacity": state.capacity, "pending": state.pending, "reconciled": state.reconciled, "tail": state.tail}


def initialize(capacity=None):
    if capacity is not None and (type(capacity) is not int or not 1 <= capacity <= MAX_CAPACITY):
        raise ValueError(f"Journal capacity must be between 1 and {MAX_CAPACITY}")
    with emergency_store.transaction(write=True) as db:
        row = db.execute("SELECT * FROM main.audit_journal_state WHERE singleton=1").fetchone()
        if row is not None:
            state, path, key = authenticate(db, row)
            verified_entries(db, state, path, key)
            if capacity is not None and state.capacity != capacity:
                raise ValueError("The existing journal has a different capacity")
            return report(state)

        path, key_path = locations(db)
        path.parent.mkdir(parents=True, exist_ok=True)
        attach(db, path, create=True)
        if db.execute("SELECT 1 FROM outage.sqlite_master LIMIT 1").fetchone():
            raise unavailable("The journal file already belongs to an existing store")
        try:
            publish_new(key_path, os.urandom(32))
        except FileExistsError:
            pass
        key = read_key(key_path)
        db.execute("CREATE TABLE outage.seal (singleton INTEGER PRIMARY KEY CHECK(singleton=1), signature BLOB NOT NULL)")
        db.execute("CREATE TABLE outage.entries (seq INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
        state = JournalState(uuid4().hex, capacity or 256)
        save_state(db, state, key)
        return report(state)


def checked_journal(db):
    row = registered_state(db)
    if row is None:
        raise unavailable("Initialize the audit journal for this dataset first")
    state, path, key = authenticate(db, row)
    return state, key, verified_entries(db, state, path, key)


def original_event(row, state, decryptor):
    payload = row["payload"]
    try:
        body = decryptor.decrypt(payload[:12], payload[12:], state.associated_data(row["seq"])).decode("utf-8")
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise integrity_error() from exc
    event = emergency_store.parse_audit_body(body)
    if event is None:
        raise integrity_error()
    return body, event


def status():
    with emergency_store.transaction(existing=True) as db:
        state, key, entries = checked_journal(db)
        age = None
        if entries:
            _, first = original_event(entries[0], state, cipher(key))
            try:
                recorded = datetime.fromisoformat(first["timestamp"])
                age = max(0, int((datetime.now(timezone.utc) - recorded).total_seconds()))
            except (ValueError, TypeError) as exc:
                raise integrity_error() from exc
        return {**report(state), "oldest_pending_seconds": age}


def reconcile():
    with emergency_store.transaction(write=True, existing=True) as db:
        state, key, entries = checked_journal(db)
        if not entries:
            return report(state)
        decryptor = cipher(key)
        checked_cases = set()
        for row in entries:
            body, event_body = original_event(row, state, decryptor)
            case_id = event_body["case_id"]
            if case_id not in checked_cases:
                previous = ""
                for event in db.execute("SELECT * FROM main.audit WHERE case_id=? ORDER BY id", (case_id,)):
                    if emergency_store.validated_audit_event(event, previous) is None:
                        raise unavailable("Canonical audit history failed verification during reconciliation")
                    previous = event["digest"]
                checked_cases.add(case_id)
            emergency_store.append_audit_body(db, case_id, body)
        db.execute("DELETE FROM outage.entries")
        state = replace(state, reconciled=state.tail, digest=EMPTY_DIGEST)
        save_state(db, state, key)
        return report(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="Provision the journal and key once per dataset")
    init.add_argument("--capacity", type=int, help=f"Maximum pending events (1–{MAX_CAPACITY}, default 256)")
    commands.add_parser("status", help="Verify the journal and print aggregate counts")
    commands.add_parser("reconcile", help="Verify and replay all pending events in their original order")
    args = parser.parse_args()
    try:
        if args.action == "init":
            result = initialize(args.capacity)
        elif args.action == "status":
            result = status()
        else:
            result = reconcile()
    except (HTTPException, ValueError) as exc:
        parser.exit(1, str(exc.detail if isinstance(exc, HTTPException) else exc) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
