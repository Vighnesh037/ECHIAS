"""Provision the demo registry and public verification keys for the HIPs."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives import serialization

from emergency_tokens import key_directory, key_id, provision_key, public_bytes


def publish(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
        except BaseException:
            staged.close()
            temporary.unlink()
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def initialize(fixtures, registry, trust):
    registry.mkdir(parents=True, exist_ok=True)
    trust.mkdir(parents=True, exist_ok=True)
    patients = json.loads((fixtures / "scenarios.json").read_text(encoding="utf-8"))["patients"]
    registry_data = {"schema_version": 1, "patients": {k: {"birth_date": p["birth_date"]} for k, p in patients.items()}}
    publish(registry / "patient_registry.json", json.dumps(registry_data).encode())
    publish(registry / "care_contexts.json", (fixtures / "care_contexts.json").read_bytes())
    if not (key_directory() / "active.pem").exists():
        provision_key()
    for path in key_directory().glob("*.pub.pem"):
        public = serialization.load_pem_public_key(path.read_bytes())
        if path.name != key_id(public) + ".pub.pem":
            raise ValueError("Public verification key ID mismatch")
        publish(trust / path.name, public_bytes(public))
    key = serialization.load_pem_private_key((key_directory() / "active.pem").read_bytes(), password=None)
    if not (trust / (key_id(key.public_key()) + ".pub.pem")).is_file():
        raise ValueError("Active key has no published verifier")


if __name__ == "__main__":
    initialize(Path("/fixtures"), Path("/var/lib/echias-registry"), Path("/var/lib/echias-trust"))
