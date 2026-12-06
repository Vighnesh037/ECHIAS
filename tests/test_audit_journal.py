"""Exercise disclosure and recovery with the primary audit sink offline."""
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import emergency_store
import main
from audit.journal import initialize, reconcile, status
from audit_checkpoint import CheckpointError, create_checkpoint, init_keys, verify_checkpoints
from emergency_store import case_history, state_directory, transaction
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, auth, client
from tests.test_progressive_federation import events_from, federation, stream_headers


@pytest.fixture
def journal(client, tmp_path_factory, monkeypatch):
    directory = tmp_path_factory.mktemp("audit-spool")
    key = tmp_path_factory.mktemp("audit-keys") / "journal.key"
    monkeypatch.setenv("ECHIAS_AUDIT_JOURNAL_DIR", str(directory))
    monkeypatch.setenv("ECHIAS_AUDIT_JOURNAL_KEY", str(key))
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")
    with transaction(write=True):
        pass
    return directory / "outage.sqlite3"


@pytest.fixture
def offline_sink(monkeypatch, tmp_path):
    # Exercise SQLite's real READONLY error inside the canonical audit insert.
    # Only the test connection sees this trigger. Authority writes still work.
    path = tmp_path / "test-sink.sqlite3"
    with closing(sqlite3.connect(path)) as sink:
        sink.execute("CREATE TABLE failed_sink (value INTEGER)")
    append = emergency_store.append_audit_body

    def offline(db, case_id, body):
        if not any(row["name"] == "test_sink" for row in db.execute("PRAGMA database_list")):
            db.execute("ATTACH DATABASE ? AS test_sink", (path.as_uri() + "?mode=ro",))
        db.execute("CREATE TEMP TRIGGER IF NOT EXISTS simulate_outage AFTER INSERT ON main.audit "
                   "BEGIN INSERT INTO failed_sink VALUES (1); END")
        append(db, case_id, body)

    def switch(enabled=True):
        monkeypatch.setattr(emergency_store, "append_audit_body", offline if enabled else append)

    return switch


def stored_events(case_path):
    with transaction() as db:
        rows = db.execute("SELECT body FROM audit WHERE case_id = ? ORDER BY id", (case_path.rsplit('/', 1)[1],))
        return [json.loads(row["body"]) for row in rows]


def token_state(case_path):
    with transaction() as db:
        return db.execute("SELECT state FROM tokens WHERE case_id = ?", (case_path.rsplit('/', 1)[1],)).fetchone()[0]


def operator(*args):
    return subprocess.run([sys.executable, "-B", "-m", "audit.journal", *args],
                          cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20)


def test_healthy_sink_keeps_journal_empty(client, federation, journal):
    initialize(capacity=16)
    federation()
    case = new_case(client)
    assert critical(client, case, issue(client, case)).status_code == 200
    assert [row["event"] for row in stored_events(case)][-2:] == ["retrieval_started", "retrieval_finished"]
    assert status()["pending"] == 0 and status()["oldest_pending_seconds"] is None


def test_outage_stream_replay_restart_and_reconcile_once(client, federation, journal, offline_sink):
    initialize(capacity=32)
    calls = federation()
    case = new_case(client)
    case_id = case.rsplit("/", 1)[1]
    token = issue(client, case)
    before = stored_events(case)
    offline_sink()
    frames = events_from(client.get(case + "/critical/stream", headers=stream_headers(token)))
    assert frames[-1]["event"] == "complete" and frames[-1]["data"]["successful_sources"] == 2
    assert len(calls) == 2 and token_state(case) == "used"
    assert critical(client, case, token).status_code == 409
    assert len(calls) == 2
    pending = status()["pending"]
    assert pending >= 4 and stored_events(case) == before
    assert status()["oldest_pending_seconds"] >= 0
    with closing(sqlite3.connect(journal)) as spool:
        payloads = b"".join(row[0] for row in spool.execute("SELECT payload FROM entries"))
    for sensitive in (token, CASE["reason"], case_id, "retrieval_finished", "SYN-CLINICIAN-1"):
        assert sensitive.encode() not in payloads

    offline_sink(False)
    with TestClient(main.app) as restarted:
        assert restarted.get(case + "/audit-history", headers=auth("requester")).status_code == 503
        assert restarted.get(case + "/audit-history/fhir", headers=auth("requester")).status_code == 503
        assert restarted.get("/review/notifications", headers=auth("reviewer")).status_code == 503
        assert restarted.get("/patient/access-history", headers=auth("patient")).status_code == 503
        result = operator("reconcile")
        assert result.returncode == 0, result.stderr
        assert status()["pending"] == 0
        history = restarted.get(case + "/audit-history", headers=auth("requester")).json()
        assert history["chain_valid"]
        resumed = stored_events(case)
        assert resumed[:len(before)] == before
        recovered = resumed[len(before):]
        assert len(recovered) == pending
        assert [item["event"] for item in recovered] == [
            "retrieval_started", "retrieval_progress", "retrieval_finished", "token_use_denied",
        ]
        assert recovered[-1]["details"]["reason"] == "replay"
        assert recovered[0]["details"]["categories"] == ["allergies"]
        assert reconcile()["pending"] == 0 and stored_events(case) == resumed
        bundle = restarted.get(case + "/audit-history/fhir", headers=auth("requester")).json()
        assert len(bundle["entry"]) == 2 * len(history["events"])
        assert restarted.post(case + "/revoke", headers=auth("approver"),
                              json={"reason": "Synthetic emergency has ended"}).is_success
        assert restarted.post(f"/review/notifications/{case_id}/release", headers=auth("reviewer"),
                              json={"reason": "Synthetic recipient verified for safe contact"}).is_success
        notices = restarted.get("/patient/access-history", headers=auth("patient")).json()["accesses"]
        assert len(notices) == 1 and notices[0]["case_id"] == case_id
        assert notices[0]["first_access_at"] == recovered[1]["timestamp"]


def test_full_journal_blocks_progress_and_rolls_back_new_token_use(client, federation, journal, offline_sink):
    initialize(capacity=1)
    calls = federation()
    first, second = new_case(client), new_case(client)
    first_token, second_token = issue(client, first), issue(client, second)
    offline_sink()
    events = events_from(client.get(first + "/critical/stream", headers=stream_headers(first_token)))
    assert events[-1]["event"] == "error"
    assert all(not e["data"].get("sources") for e in events)
    assert status()["pending"] == 1 and token_state(first) == "used"
    prior_calls = list(calls)
    blocked = critical(client, second, second_token)
    assert blocked.status_code == 503 and "sources" not in blocked.json()
    assert calls == prior_calls and token_state(second) == "issued"
    offline_sink(False)
    reconcile()
    assert [e["event"] for e in stored_events(first)][-1] == "retrieval_started"
    assert client.get("/review/notifications", headers=auth("reviewer")).json()["notifications"] == []
    assert critical(client, second, second_token).is_success


@pytest.mark.parametrize("damage", ["alter", "delete", "missing_file", "wrong_key", "unset_config", "cursor"])
def test_recovery_refuses_damaged_or_unavailable_journal(damage, client, federation, journal, offline_sink,
                                                        monkeypatch, tmp_path):
    initialize(capacity=16)
    federation()
    case = new_case(client)
    token = issue(client, case)
    before = stored_events(case)
    offline_sink()
    assert critical(client, case, token).is_success and status()["pending"] == 2
    offline_sink(False)
    if damage == "missing_file":
        journal.rename(journal.with_suffix(".offline"))
    elif damage == "wrong_key":
        other_key = tmp_path.parent / (tmp_path.name + ".unused-key")
        other_key.write_bytes(b"x" * 32)
        monkeypatch.setenv("ECHIAS_AUDIT_JOURNAL_KEY", str(other_key))
    elif damage == "unset_config":
        monkeypatch.delenv("ECHIAS_AUDIT_JOURNAL_KEY")
        monkeypatch.delenv("ECHIAS_AUDIT_JOURNAL_DIR")
    elif damage == "cursor":
        with transaction(write=True) as db:
            db.execute("UPDATE audit_journal_state SET tail=reconciled")
    else:
        with closing(sqlite3.connect(journal)) as spool, spool:
            if damage == "delete":
                spool.execute("DELETE FROM entries WHERE seq = (SELECT MAX(seq) FROM entries)")
            else:
                spool.execute("UPDATE entries SET payload = ? WHERE seq = (SELECT MAX(seq) FROM entries)", (b"changed",))
    assert operator("reconcile").returncode != 0
    assert stored_events(case) == before
    assert client.get("/review/notifications", headers=auth("reviewer")).status_code == 503
    assert critical(client, case, token).status_code == 503


def test_unavailable_authority_database_cannot_use_journal_to_grant_access(client, federation, journal):
    initialize(capacity=16)
    calls = federation()
    case = new_case(client)
    token = issue(client, case)
    database = state_directory() / "emergency.sqlite3"
    original = database.with_suffix(".offline")
    database.rename(original)
    database.mkdir()
    try:
        assert critical(client, case, token).status_code == 503
        assert not calls
    finally:
        database.rmdir()
        original.rename(database)
    assert token_state(case) == "issued" and status()["pending"] == 0
    with transaction() as db:
        assert case_history(db, case.rsplit("/", 1)[1])["chain_valid"]


def test_healthy_primary_works_while_empty_spool_is_offline(client, federation, journal, offline_sink):
    initialize(8)
    journal.rename(journal.with_suffix(".offline"))
    calls = federation()
    case = new_case(client)
    first = issue(client, case)
    assert critical(client, case, first).is_success and len(calls) == 2
    second = issue(client, case)
    offline_sink()
    assert critical(client, case, second).status_code == 503
    assert len(calls) == 2 and not journal.exists()
    with transaction() as db:
        states = [r[0] for r in db.execute("SELECT state FROM tokens ORDER BY rowid")]
        assert states == ["used", "issued"]


def test_integrity_error_on_primary_never_falls_back(client, federation, journal):
    initialize(8)
    calls = federation()
    case = new_case(client)
    token = issue(client, case)
    with transaction(write=True) as db:
        db.execute("CREATE TRIGGER reject_event BEFORE INSERT ON audit BEGIN "
                   "SELECT RAISE(ABORT, 'rejected by audit constraint'); END")
    assert critical(client, case, token).status_code == 503
    assert not calls and token_state(case) == "issued" and status()["pending"] == 0


def test_wal_journal_cannot_commit_a_disclosure(client, federation, journal, offline_sink):
    initialize(8)
    calls = federation()
    case = new_case(client)
    token = issue(client, case)
    with closing(sqlite3.connect(journal)) as spool:
        assert spool.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    offline_sink()
    assert critical(client, case, token).status_code == 503
    assert not calls and token_state(case) == "issued"


def test_provisioning_is_idempotent_and_rejects_rebinding(journal, monkeypatch, tmp_path):
    first = operator("init", "--capacity", "3")
    assert first.returncode == 0 and json.loads(first.stdout) == initialize()
    assert operator("init", "--capacity", "4").returncode != 0
    assert operator("init", "--capacity", "0").returncode != 0
    assert status()["capacity"] == 3
    with monkeypatch.context() as changed:
        changed.setenv("ECHIAS_STATE_DIR", str(tmp_path / "different-dataset"))
        with pytest.raises(HTTPException):
            initialize()
    assert status()["capacity"] == 3


def test_replay_survives_process_exit_and_competing_operators(client, journal, offline_sink, monkeypatch,
                                                             tmp_path_factory):
    initialize(8)
    first, second = (new_case(client).rsplit("/", 1)[1] for _ in range(2))
    keys = tmp_path_factory.mktemp("independent-checkpoints")
    private, public, archive = keys / "signer.pem", keys / "trust.pem", keys / "archive"
    init_keys(private, public)
    prefix = create_checkpoint(archive, private, public)["event_count"]

    times = iter(f"2026-01-01T00:00:0{i}+00:00" for i in range(3))
    monkeypatch.setattr(emergency_store, "timestamp", lambda: next(times))
    events = [(first, "one"), (second, "two"), (first, "three")]
    offline_sink()
    for case_id, event in events:
        with transaction(write=True) as db:
            emergency_store.record_event(db, case_id, "synthetic-actor", event)
        offline_sink(False)  # A recovered primary waits behind the queued first event.
    assert status()["pending"] == 3
    with pytest.raises(CheckpointError, match="Reconcile"):
        create_checkpoint(archive, private, public)
    with monkeypatch.context() as verifier:
        verifier.delenv("ECHIAS_AUDIT_JOURNAL_DIR")
        verifier.delenv("ECHIAS_AUDIT_JOURNAL_KEY")
        with pytest.raises(CheckpointError, match="Reconcile"):
            verify_checkpoints(archive, public)

    crash_after_first_append = """
import os
import emergency_store
from audit.journal import reconcile
append = emergency_store.append_audit_body
def interrupted(db, case_id, body):
    append(db, case_id, body)
    os._exit(23)
emergency_store.append_audit_body = interrupted
reconcile()
"""
    crash = subprocess.run([sys.executable, "-B", "-c", crash_after_first_append],
                           cwd=Path(__file__).resolve().parents[1], timeout=20)
    assert crash.returncode == 23 and status()["pending"] == 3
    with transaction() as db:
        assert db.execute("SELECT count(*) FROM audit").fetchone()[0] == prefix

    with ThreadPoolExecutor(max_workers=2) as workers:
        replays = [workers.submit(reconcile) for _ in range(2)]
        assert [job.result()["reconciled"] for job in replays] == [3, 3]
    with transaction() as db:
        replayed = [json.loads(row[0]) for row in db.execute("SELECT body FROM audit ORDER BY id LIMIT -1 OFFSET ?",
                                                            (prefix,))]
    assert [(e["case_id"], e["event"]) for e in replayed] == events
    assert [e["timestamp"] for e in replayed] == [f"2026-01-01T00:00:0{i}+00:00" for i in range(3)]
    assert create_checkpoint(archive, private, public)["event_count"] == prefix + 3
    assert verify_checkpoints(archive, public)["sequence"] == 2
