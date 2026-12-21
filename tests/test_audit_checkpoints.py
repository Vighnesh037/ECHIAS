"""Verify the audit archive against database changes a local administrator could make."""
import json
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from audit import checkpoint as audit_checkpoint
from audit.checkpoint import CheckpointError, create_checkpoint, init_keys, verify_checkpoints
from emergency_store import audit_digest, canonical, case_history, record_event, save_case, transaction
from risk.discovery import append as append_discovery, record_search


CASE_A = "fd8409ce-7b9e-45d1-a211-c4f12b606227"
CASE_B = "95ee7f3a-7000-4bde-9b60-3bb25843cfc4"
SENSITIVE_DETAIL = "synthetic-patient-context-that-must-stay-out-of-the-checkpoint"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(tmp_path / "state"))
    keys = tmp_path / "keys"
    keys.mkdir()
    private, public = keys / "signing.pem", keys / "public.pem"
    init_keys(private, public)
    return tmp_path / "archive", private, public


def seed_events():
    with transaction(write=True) as db:
        for case_id in (CASE_A, CASE_B):
            save_case(db, {"case_id": case_id})
            record_event(db, case_id, "synthetic-requester", "case_created", context=SENSITIVE_DETAIL)
        record_event(db, CASE_A, "synthetic-reviewer", "case_approved")


def drop_append_guards(db):
    # Model the database owner. Ordinary API/store connections keep these guards.
    for name in ("audit_no_update", "audit_no_delete", "audit_no_replace", "audit_append_in_order"):
        db.execute(f"DROP TRIGGER IF EXISTS {name}")


def test_old_checkpoint_accepts_new_events_and_verification_needs_only_public_key(paths):
    archive, private, public = paths
    seed_events()
    assert create_checkpoint(archive, private, public)["sequence"] == 1
    assert create_checkpoint(archive, private, public)["sequence"] == 1
    first = archive / "checkpoint-00000001.json"
    original = first.read_bytes()
    for value in (CASE_A, CASE_B, SENSITIVE_DETAIL, "synthetic-requester", "case_approved"):
        assert value.encode() not in original
    with transaction(write=True) as db:
        record_event(db, CASE_B, "synthetic-reviewer", "case_denied")
    result = verify_checkpoints(archive, public)
    assert (result["sequence"], result["event_count"], result["live_event_count"]) == (1, 3, 4)
    assert create_checkpoint(archive, private, public)["sequence"] == 2
    assert first.read_bytes() == original
    private.unlink()
    result = verify_checkpoints(archive, public, min_sequence=2)
    assert (result["sequence"], result["event_count"], result["live_event_count"]) == (2, 4, 4)


@pytest.mark.parametrize("change", ["delete_tail", "delete_case", "rewrite_chain", "reorder_cases"])
def test_external_checkpoint_detects_database_rewrite_despite_intact_local_chains(paths, change):
    archive, private, public = paths
    seed_events()
    create_checkpoint(archive, private, public)
    with transaction(write=True) as db:
        drop_append_guards(db)
        if change == "delete_tail":
            db.execute("DELETE FROM audit WHERE id = (SELECT MAX(id) FROM audit)")
        elif change == "delete_case":
            db.execute("DELETE FROM audit WHERE case_id = ?", (CASE_B,))
            db.execute("DELETE FROM cases WHERE id = ?", (CASE_B,))
        elif change == "rewrite_chain":
            previous = ""
            rows = db.execute("SELECT id, body FROM audit WHERE case_id = ? ORDER BY id", (CASE_A,)).fetchall()
            for row in rows:
                event = json.loads(row["body"])
                event["actor_id"] = "different-account"
                body = canonical(event)
                digest = audit_digest(previous, body)
                db.execute("UPDATE audit SET body = ?, previous = ?, digest = ? WHERE id = ?",
                           (body, previous, digest, row["id"]))
                previous = digest
        else:
            db.execute("UPDATE audit SET id = -1 WHERE id = 1")
            db.execute("UPDATE audit SET id = 1 WHERE id = 2")
            db.execute("UPDATE audit SET id = 2 WHERE id = -1")
        # The mutable-log baseline can still read every remaining event as
        # ordinary JSON and attributes it to the case named in that row.
        remaining = list(db.execute("SELECT case_id, body FROM audit ORDER BY id"))
        assert remaining and all(json.loads(row["body"])["case_id"] == row["case_id"] for row in remaining)
        for row in db.execute("SELECT id FROM cases"):
            assert case_history(db, row["id"])["chain_valid"]
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, public)
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, private, public)
    assert not (archive / "checkpoint-00000002.json").exists()


@pytest.mark.parametrize("malformed", ["malformed audit JSON", "nonfinite"])
def test_malformed_event_with_valid_local_digest_cannot_be_checkpointed(paths, malformed):
    archive, private, public = paths
    seed_events()
    create_checkpoint(archive, private, public)
    with transaction(write=True) as db:
        previous = db.execute("SELECT digest FROM audit WHERE case_id = ? ORDER BY id DESC", (CASE_A,)).fetchone()[0]
        body = malformed
        if malformed == "nonfinite":
            body = json.dumps({"case_id": CASE_A, "actor_id": "operator", "event": "case_closed",
                               "timestamp": "2026-11-30T00:00:00+00:00", "details": {"count": float("nan")}},
                              sort_keys=True, separators=(",", ":"))
        db.execute("INSERT INTO audit(case_id, body, previous, digest) VALUES (?, ?, ?, ?)",
                   (CASE_A, body, previous, audit_digest(previous, body)))
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, public)
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, private, public)


def test_signed_archive_rejects_wrong_trust_key_and_alteration_of_an_earlier_checkpoint(paths, tmp_path):
    archive, private, public = paths
    seed_events()
    create_checkpoint(archive, private, public)
    wrong_private, wrong_public = tmp_path / "different.pem", tmp_path / "different.pub.pem"
    init_keys(wrong_private, wrong_public)
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, wrong_public)
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, wrong_private, public)
    with transaction(write=True) as db:
        record_event(db, CASE_B, "synthetic-reviewer", "case_denied")
    create_checkpoint(archive, private, public)
    first = archive / "checkpoint-00000001.json"
    payload = json.loads(first.read_bytes())
    payload["body"]["event_count"] += 1
    first.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, public)


def test_existing_keypair_and_incomplete_published_checkpoint_are_never_overwritten(paths):
    archive, private, public = paths
    original_public = public.read_bytes()
    with pytest.raises(FileExistsError):
        init_keys(private, public)
    assert public.read_bytes() == original_public
    seed_events()
    create_checkpoint(archive, private, public)
    incomplete = archive / "checkpoint-00000002.json"
    incomplete.write_bytes(b'{"body":')
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, public)
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, private, public)
    assert incomplete.read_bytes() == b'{"body":'


def test_interrupted_key_initialization_resumes_with_original_signer(paths):
    archive, private, public = paths
    seed_events()
    create_checkpoint(archive, private, public)
    original_private, original_public = private.read_bytes(), public.read_bytes()
    public.unlink()
    init_keys(private, public)
    assert (private.read_bytes(), public.read_bytes()) == (original_private, original_public)
    assert verify_checkpoints(archive, public)["sequence"] == 1


def test_missing_latest_anchor_is_detected_with_external_sequence_floor(paths):
    archive, private, public = paths
    seed_events()
    create_checkpoint(archive, private, public)
    with transaction(write=True) as db:
        record_event(db, CASE_B, "synthetic-reviewer", "case_denied")
    create_checkpoint(archive, private, public)
    (archive / "checkpoint-00000002.json").unlink()
    with pytest.raises(CheckpointError):
        verify_checkpoints(archive, public, min_sequence=2)
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, private, public, min_sequence=2)


def test_periodic_operator_signs_new_events_and_stops_on_rollback(paths, monkeypatch, capsys):
    archive, private, public = paths
    seed_events()
    monkeypatch.setattr(sys, "argv", ["audit.checkpoint", "watch", "--archive", str(archive),
                        "--private-key", str(private), "--public-key", str(public), "--interval-seconds", "5"])
    ticks = []

    def next_interval(seconds):
        ticks.append(seconds)
        if len(ticks) == 1:
            with transaction(write=True) as db:
                record_event(db, CASE_A, "synthetic-reviewer", "case_closed")
        elif len(ticks) == 2:
            (archive / "checkpoint-00000002.json").unlink()
        else:
            pytest.fail("The signer continued past a rollback")

    monkeypatch.setattr(audit_checkpoint, "sleep", next_interval)
    with pytest.raises(SystemExit) as stopped:
        audit_checkpoint.main()
    assert stopped.value.code == 1 and ticks == [5, 5]
    output = capsys.readouterr()
    assert [json.loads(line)["sequence"] for line in output.out.splitlines()] == [1, 2]
    assert "minimum sequence" in output.err


def test_interrupted_verification_exits_unsuccessfully(paths, monkeypatch):
    archive, _, public = paths
    monkeypatch.setattr(sys, "argv", ["audit.checkpoint", "verify", "--archive", str(archive),
                                      "--public-key", str(public)])

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(audit_checkpoint, "verify_checkpoints", interrupt)
    with pytest.raises(SystemExit) as stopped:
        audit_checkpoint.main()
    assert stopped.value.code == 130


def test_concurrent_publication_of_same_snapshot_is_idempotent(paths):
    archive, private, public = paths
    seed_events()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(create_checkpoint, archive, private, public) for _ in range(4)]
    assert [future.result()["sequence"] for future in futures] == [1, 1, 1, 1]
    assert list(archive.glob("checkpoint-*.json")) == [archive / "checkpoint-00000001.json"]
    assert verify_checkpoints(archive, public)["event_count"] == 3


def test_missing_database_and_storage_inside_database_directory_are_rejected(paths, tmp_path):
    archive, private, public = paths
    with pytest.raises(CheckpointError):
        create_checkpoint(archive, private, public)
    assert not (tmp_path / "state" / "emergency.sqlite3").exists()
    with transaction():
        pass
    with pytest.raises(CheckpointError):
        create_checkpoint(tmp_path / "state" / "archive", private, public)
    assert create_checkpoint(archive, private, public)["event_count"] == 0


def test_store_blocks_update_delete_and_replacement_of_audit_events(paths):
    seed_events()
    with transaction(write=True) as db:
        for sql in (
            "UPDATE audit SET digest = 'changed' WHERE id = 1",
            "DELETE FROM audit WHERE id = 1",
            "INSERT OR REPLACE INTO audit SELECT * FROM audit WHERE id = 1",
            "INSERT INTO audit SELECT -1, case_id, body, previous, digest FROM audit WHERE id = 1",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
        assert db.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 3


def test_discovery_checkpoint_uses_separate_archive_and_detects_stale_snapshot(paths, tmp_path, monkeypatch):
    case_archive, private, public = paths
    discovery_archive = tmp_path / "discovery-archive"
    seed_events()
    record_search("facility-one", "operator-one", "synthetic-capture-one")
    record_search("facility-two", "operator-two", "synthetic-capture-two")
    assert create_checkpoint(case_archive, private, public)["event_count"] == 3
    assert create_checkpoint(discovery_archive, private, public, stream="discovery")["event_count"] == 2
    backup = tmp_path / "earlier-snapshot"
    shutil.copytree(tmp_path / "state", backup)
    record_search("facility-one", "operator-one", "synthetic-capture-three")
    assert verify_checkpoints(discovery_archive, public, stream="discovery")["live_event_count"] == 3
    checkpoint = create_checkpoint(discovery_archive, private, public, stream="discovery")
    assert checkpoint["event_count"] == 3 and checkpoint["sequence"] == 2
    assert create_checkpoint(discovery_archive, private, public, stream="discovery") == checkpoint
    for archive, wrong_stream in ((case_archive, "discovery"), (discovery_archive, "cases")):
        with pytest.raises(CheckpointError):
            verify_checkpoints(archive, public, stream=wrong_stream)
        with pytest.raises(CheckpointError):
            create_checkpoint(archive, private, public, stream=wrong_stream)
    assert "synthetic-capture" not in (discovery_archive / "checkpoint-00000002.json").read_text()
    monkeypatch.setenv("ECHIAS_STATE_DIR", str(backup))
    assert verify_checkpoints(case_archive, public)["event_count"] == 3
    with pytest.raises(CheckpointError, match="ends before a signed checkpoint"):
        verify_checkpoints(discovery_archive, public, min_sequence=2, stream="discovery")


@pytest.mark.parametrize("event,details,capture_hash", [
    ("fingerprint_search", {"capture_hash": "1234"}, "1234"),
    ("fingerprint_search", {"capture_hash": "0" * 64}, "1" * 64),
    ("review", {"alert_id": CASE_A, "decision": {}}, None),
])
def test_discovery_checkpoint_validates_event_contents(paths, event, details, capture_hash):
    archive, private, public = paths
    with transaction(write=True) as db:
        append_discovery(db, "synthetic-facility", "synthetic-operator", event, details, capture_hash)
    with pytest.raises(CheckpointError, match="Invalid discovery audit event"):
        create_checkpoint(archive, private, public, stream="discovery")
