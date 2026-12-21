"""Atomic consumption of verified, provider-scoped grants on one host."""
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from time import time

from fastapi import HTTPException

from emergency_tokens import PROVIDER_TOKEN_SECONDS


def consume_grant(path: Path, claims: dict) -> None:
    """Commit the replay marker before the HIP can disclose evidence."""
    jti_hash = sha256(claims["jti"].encode("utf-8")).digest()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS used_grants (
                    issuer TEXT NOT NULL, audience TEXT NOT NULL, jti_hash BLOB NOT NULL,
                    expires_at INTEGER NOT NULL, PRIMARY KEY (issuer, audience, jti_hash)
                ) WITHOUT ROWID
            """)
            db.execute("CREATE INDEX IF NOT EXISTS grant_expiry ON used_grants(expires_at)")

            # A grant can expire while another worker holds the write lock.
            now = int(time())
            if claims["exp"] <= now:
                raise HTTPException(401, detail="Provider grant expired")
            # Keep one extra grant lifetime of history without extending validity.
            db.execute("DELETE FROM used_grants WHERE expires_at <= ?", (now - PROVIDER_TOKEN_SECONDS,))
            inserted = db.execute("""
                INSERT INTO used_grants (issuer, audience, jti_hash, expires_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(issuer, audience, jti_hash) DO NOTHING
            """, (claims["iss"], claims["aud"], jti_hash, claims["exp"]))
            if not inserted.rowcount:
                raise HTTPException(409, detail="Provider grant has already been used")
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, detail="Provider grant storage is unavailable") from exc
