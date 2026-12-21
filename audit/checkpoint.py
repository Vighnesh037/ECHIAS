"""Sign and verify external checkpoints of the case and discovery audit histories."""
import argparse
import base64
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import sleep

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from audit.files import publish_new
from emergency_store import canonical, state_directory, timestamp, validated_audit_event
from risk.discovery import validated_activity

FORMAT = "echias-audit-checkpoint-v1"
FORMATS = {"cases": FORMAT, "discovery": "echias-discovery-checkpoint-v1"}


class CheckpointError(ValueError):
    """The checkpoint could not be established or verified."""


def encoded(obj):
    return canonical(obj).encode("utf-8")


def outside_state(path):
    path = Path(path).resolve()
    if path.is_relative_to(state_directory().resolve()):
        raise CheckpointError("Keep the checkpoint archive and keys outside the API state directory.")
    return path


def init_keys(private_key, public_key):
    private_path, public_path = outside_state(private_key), outside_state(public_key)
    if private_path == public_path:
        raise CheckpointError("Choose distinct private and public key files.")
    if public_path.exists():
        raise FileExistsError("The checkpoint public key already exists.")
    if not private_path.exists():
        key = Ed25519PrivateKey.generate()
        publish_new(private_path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
    # A previous initialization may have stopped between publishing the two files.
    key = load_key(private_path, private=True)
    publish_new(public_path, key.public_key().public_bytes(serialization.Encoding.PEM,
                                                           serialization.PublicFormat.SubjectPublicKeyInfo))


def load_key(path, archive=None, *, private=False):
    path = outside_state(path)
    if archive is not None and path.is_relative_to(archive):
        raise CheckpointError("Keep the signing key and trusted public key outside the checkpoint archive.")
    try:
        data = path.read_bytes()
        if private:
            key = serialization.load_pem_private_key(data, password=None)
            if isinstance(key, Ed25519PrivateKey):
                return key
        else:
            key = serialization.load_pem_public_key(data)
            if isinstance(key, Ed25519PublicKey):
                return key
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise CheckpointError("Could not read the specified checkpoint key.") from exc
    raise CheckpointError("Use a dedicated Ed25519 checkpoint key.")


def archive_history(archive, key, min_sequence, stream="cases"):
    if type(min_sequence) is not int or min_sequence < 0:
        raise CheckpointError("Minimum sequence must be a nonnegative integer.")
    paths = sorted(path for path in archive.iterdir() if path.name.startswith("checkpoint-"))
    if len(paths) < min_sequence:
        raise CheckpointError("Archive is behind the externally recorded minimum sequence.")
    prefixes = {}
    previous = ""
    last = None
    for sequence, path in enumerate(paths, 1):
        if path.name != f"checkpoint-{sequence:08d}.json":
            raise CheckpointError("Unexpected filename or missing checkpoint in the archive sequence.")
        try:
            with path.open("rb") as checkpoint_file:
                data = checkpoint_file.read(4097)
            if len(data) > 4096:
                raise ValueError
            envelope = json.loads(data)
            body = envelope["body"]
            if set(envelope) != {"body", "signature"} or encoded(envelope) + b"\n" != data:
                raise ValueError
            key.verify(base64.b64decode(envelope["signature"], validate=True), encoded(body))
            if (set(body) != {"format", "sequence", "created_at", "previous_checkpoint", "event_count", "audit_digest"}
                    or body["format"] != FORMATS[stream] or type(body["sequence"]) is not int or body["sequence"] != sequence
                    or body["previous_checkpoint"] != previous or not isinstance(body["created_at"], str)
                    or type(body["event_count"]) is not int or body["event_count"] < 0
                    or len(bytes.fromhex(body["audit_digest"])) != 32
                    or (last and body["event_count"] <= last["event_count"])):
                raise ValueError
        except (ValueError, TypeError, KeyError, RecursionError, InvalidSignature) as exc:
            raise CheckpointError(f"Invalid checkpoint content, signature or link at sequence {sequence}.") from exc
        previous = hashlib.sha256(data).hexdigest()
        prefixes[body["event_count"]] = body["audit_digest"]
        last = body
    return last, previous, prefixes


def audit_snapshot(prefixes, stream="cases"):
    """Read one snapshot and compare every anchored prefix in global event order."""
    path = (state_directory() / "emergency.sqlite3").resolve()
    rolling = hashlib.sha256()
    count = 0
    if 0 in prefixes and prefixes[0] != rolling.hexdigest():
        raise CheckpointError("Invalid empty audit checkpoint.")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            # Older datasets predate the optional outage journal. Verification
            # still uses only the public key and a read-only canonical snapshot.
            if stream == "cases" and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_journal_state'"
            ).fetchone():
                if db.execute("SELECT 1 FROM audit_journal_state WHERE tail != reconciled").fetchone():
                    raise CheckpointError("Reconcile pending audit events before checkpointing this history.")
            heads = {}
            table = {"cases": "audit", "discovery": "discovery_audit"}[stream]
            for row in db.execute(f"SELECT * FROM {table} ORDER BY id"):
                owner = row["case_id"] if stream == "cases" else row["facility"]
                previous = heads.get(owner, "")
                if stream == "discovery":
                    try:
                        validated_activity(row, previous)
                    except (ValueError, TypeError, RecursionError) as exc:
                        raise CheckpointError("Invalid discovery audit event or chain.") from exc
                elif validated_audit_event(row, previous) is None:
                    raise CheckpointError("Invalid audit event or broken per-case hash chain.")
                if row["id"] <= 0:
                    raise CheckpointError("Invalid audit event ordinal.")
                heads[owner] = row["digest"]
                # The row ID binds the interleaving of independently chained histories.
                rolling.update(f"{row['id']}:{row['digest']}\n".encode("ascii"))
                count += 1
                if count in prefixes and prefixes[count] != rolling.hexdigest():
                    raise CheckpointError("Audit history differs from a signed checkpoint.")
            if stream == "cases" and heads.keys() != {row["id"] for row in db.execute("SELECT id FROM cases")}:
                raise CheckpointError("Case and audit histories disagree.")
    except sqlite3.Error as exc:
        raise CheckpointError("Could not read the existing emergency audit database.") from exc
    if count < max(prefixes, default=0):
        raise CheckpointError("Audit history ends before a signed checkpoint.")
    return count, rolling.hexdigest()


def report(body, live_count):
    return {"sequence": body["sequence"], "created_at": body["created_at"],
            "event_count": body["event_count"], "live_event_count": live_count}


def create_checkpoint(archive, private_key, public_key, *, min_sequence=0, stream="cases"):
    archive = outside_state(archive)
    signer = load_key(private_key, archive, private=True)
    verifier = load_key(public_key, archive)
    raw = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if signer.public_key().public_bytes(*raw) != verifier.public_bytes(*raw):
        raise CheckpointError("Signing key does not match the trusted public key.")
    archive.mkdir(parents=True, exist_ok=True)
    while True:
        last, previous, prefixes = archive_history(archive, verifier, min_sequence, stream)
        count, digest = audit_snapshot(prefixes, stream)
        if last and count == last["event_count"]:
            return report(last, count)
        sequence = last["sequence"] + 1 if last else 1
        body = {"format": FORMATS[stream], "sequence": sequence, "previous_checkpoint": previous,
                "created_at": timestamp(), "event_count": count, "audit_digest": digest}
        signature = base64.b64encode(signer.sign(encoded(body))).decode("ascii")
        try:
            publish_new(archive / f"checkpoint-{sequence:08d}.json",
                        encoded({"body": body, "signature": signature}) + b"\n")
        except FileExistsError:
            # A competing operator published this sequence. Check it before advancing.
            continue
        return report(body, count)


def verify_checkpoints(archive, public_key, *, min_sequence=0, stream="cases"):
    archive = outside_state(archive)
    verifier = load_key(public_key, archive)
    if not archive.is_dir():
        raise CheckpointError("Checkpoint archive is unavailable.")
    last, _, prefixes = archive_history(archive, verifier, min_sequence, stream)
    if not last:
        raise CheckpointError("No signed checkpoints in the archive.")
    count, _ = audit_snapshot(prefixes, stream)
    return report(last, count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init-keys", help="Provision a dedicated checkpoint key pair once")
    init.add_argument("--private-key", required=True)
    init.add_argument("--public-key", required=True)
    for action in ("create", "verify", "watch"):
        command = commands.add_parser(action)
        command.add_argument("--archive", required=True)
        command.add_argument("--stream", choices=FORMATS, default="cases", help="Use a distinct archive for each stream")
        command.add_argument("--public-key", required=True, help="Independently trusted checkpoint public key")
        command.add_argument("--min-sequence", type=int, default=0, help="Minimum externally retained sequence")
        if action in ("create", "watch"):
            command.add_argument("--private-key", required=True)
        if action == "watch":
            command.add_argument("--interval-seconds", type=int, default=60,
                                 help="Seconds between checkpoint checks (default 60)")
    args = parser.parse_args()
    if args.action == "watch" and args.interval_seconds < 1:
        parser.error("--interval-seconds must be positive")
    try:
        if args.action == "init-keys":
            init_keys(args.private_key, args.public_key)
            print("Checkpoint key pair created.")
        elif args.action == "verify":
            print(canonical(verify_checkpoints(args.archive, args.public_key, min_sequence=args.min_sequence, stream=args.stream)))
        else:
            minimum = args.min_sequence
            while True:
                result = create_checkpoint(args.archive, args.private_key, args.public_key, min_sequence=minimum, stream=args.stream)
                print(canonical(result), flush=True)
                if args.action == "create":
                    break
                minimum = result["sequence"]
                sleep(args.interval_seconds)
    except KeyboardInterrupt:
        if args.action != "watch":
            parser.exit(130, "Checkpoint operation interrupted.\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Checkpoint operation failed: {exc}\n")


if __name__ == "__main__":
    main()
