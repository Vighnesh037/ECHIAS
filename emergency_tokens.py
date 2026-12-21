"""Provision signing keys and issue or verify emergency override tokens."""
import argparse
import hashlib
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from jwt.algorithms import RSAAlgorithm

from clinical.evidence import CATEGORIES
from emergency_store import state_directory
from fallback_policy import FALLBACK_CATEGORIES, FALLBACK_SECONDS

ISSUER = "echias"
AUDIENCE = "echias-emergency-retrieval"
TOKEN_TYPE = "echias-eot+jwt"
PROVIDER_TOKEN_TYPE = "echias-hip-access+jwt"
PROVIDER_TOKEN_SECONDS = 30
ALGORITHM = "RS256"
TOKEN_SECONDS = 120
APPROVAL_SECONDS = 900
REQUIRED = ("iss", "aud", "sub", "jti", "iat", "nbf", "exp", "case_id", "patient_key", "facility_id", "purpose", "scope")
_signing_lock = Lock()
_cached_signer: tuple[bytes, rsa.RSAPrivateKey] | None = None


def key_directory():
    return state_directory() / "keys"


def public_bytes(key):
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def key_id(key):
    return hashlib.sha256(public_bytes(key)).hexdigest()


def provision_key(*, rotate=False):
    global _cached_signer
    directory = key_directory()
    directory.mkdir(parents=True, exist_ok=True)
    active = directory / "active.pem"
    if active.exists() and not rotate:
        raise FileExistsError("An active key already exists. Use --rotate to replace it.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key()
    kid = key_id(public)
    (directory / f"{kid}.pub.pem").write_bytes(public_bytes(public))
    with NamedTemporaryFile(dir=directory, delete=False) as pending:
        pending.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    try:
        if rotate:
            with _signing_lock:
                os.replace(pending.name, active)
                _cached_signer = None
        else:
            # Publish without replacing a key provisioned by a concurrent command.
            os.link(pending.name, active)
    finally:
        if os.path.exists(pending.name):
            os.unlink(pending.name)
    return kid


def _active_signer():
    global _cached_signer
    # Re-read on every signature so a rotation by another process is visible immediately.
    with _signing_lock:
        try:
            pem = (key_directory() / "active.pem").read_bytes()
        except OSError:
            _cached_signer = None
            raise
        digest = hashlib.sha256(pem).digest()
        if _cached_signer is not None and _cached_signer[0] == digest:
            return _cached_signer[1]
        _cached_signer = None
        key = serialization.load_pem_private_key(pem, password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError("Invalid signing key")
        _cached_signer = digest, key
        return key


def sign_token(claims, *, token_type=TOKEN_TYPE):
    try:
        key = _active_signer()
        return jwt.encode(claims, key, algorithm=ALGORITHM,
                          headers={"kid": key_id(key.public_key()), "typ": token_type})
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(503, detail="Emergency token signing key is unavailable") from exc


def decode_token(token, audience, token_type, directory, required=REQUIRED):
    try:
        if len(token) > 4096:
            raise ValueError("Token is too long")
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not isinstance(kid, str) or not re.fullmatch(r"[a-f0-9]{64}", kid) or header.get("typ") != token_type:
            raise ValueError("Invalid emergency token header")
        key = serialization.load_pem_public_key((directory / f"{kid}.pub.pem").read_bytes())
        if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048 or key_id(key) != kid:
            raise ValueError("Invalid emergency verification key")
        return jwt.decode(token, key, algorithms=[ALGORITHM], issuer=ISSUER, audience=audience,
                          options={"require": required, "strict_aud": True})
    except (jwt.InvalidTokenError, OSError, ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(401, detail="Invalid or expired emergency token") from exc


def verify_token(token):
    claims = decode_token(token, AUDIENCE, TOKEN_TYPE, key_directory())
    validate_access_claims(claims, TOKEN_SECONDS)
    return claims


GRANT_FIELDS = ("grant_id", "case_version", "policy_version")


def valid_binding(fields):
    return (type(fields.get("case_version")) is int and fields["case_version"] >= 1
            and all(isinstance(fields.get(key), str) and fields[key] for key in ("grant_id", "policy_version")))


def validate_access_claims(claims, max_seconds):
    # Independently approved grants issued before approval_mode was added may
    # still be in flight. The API also checks the mode against its saved case.
    mode = claims.get("approval_mode", "independent")
    scope = claims["scope"]
    if any(key in claims for key in GRANT_FIELDS) and not valid_binding(claims):
        raise HTTPException(401, detail="Invalid emergency grant binding")
    if (mode not in ("independent", "fallback")
            or claims["purpose"] != "emergency_care"
            or not all(isinstance(claims[key], str) and claims[key] for key in
                       ("sub", "jti", "case_id", "patient_key", "facility_id"))
            or not all(type(claims[key]) is int for key in ("iat", "nbf", "exp"))
            or claims["iat"] != claims["nbf"]
            or not 0 < claims["exp"] - claims["iat"] <= max_seconds
            or not isinstance(scope, list) or not scope
            or not all(isinstance(category, str) and category in CATEGORIES for category in scope)
            or len(set(scope)) != len(scope)):
        raise HTTPException(401, detail="Invalid emergency access claims")
    if mode == "fallback" and (len(scope) != 1 or scope[0] not in FALLBACK_CATEGORIES
                               or claims["exp"] - claims["iat"] > FALLBACK_SECONDS):
        raise HTTPException(401, detail="Invalid fallback grant bounds")


def provider_audience(hip_id):
    return f"echias-hip:{hip_id}"


def grant_binding(case):
    # Legacy approvals predate revision tracking and keep their original deadline.
    if not any(key in case for key in GRANT_FIELDS):
        return {}
    if not valid_binding(case):
        raise HTTPException(503, detail="Emergency grant binding is incomplete")
    return {key: case[key] for key in GRANT_FIELDS}


def sign_provider_token(case, hip_id, document_id, deadline):
    now = int(time())
    expiry = min(deadline, now + PROVIDER_TOKEN_SECONDS)
    if expiry <= now:
        raise HTTPException(403, detail="Emergency token expired before provider retrieval")
    claims = {
        "iss": ISSUER, "aud": provider_audience(hip_id), "sub": case["requester_id"],
        "jti": str(uuid4()), "iat": now, "nbf": now, "exp": expiry,
        "case_id": case["case_id"], "patient_key": case["patient_key"], "document_id": document_id,
        "facility_id": case["facility_id"], "purpose": case["purpose"], "scope": case["categories"],
        "approval_mode": case.get("approval_mode", "independent"),
        **grant_binding(case),
    }
    return sign_token(claims, token_type=PROVIDER_TOKEN_TYPE)


def verify_provider_token(token, hip_id):
    configured = os.getenv("ECHIAS_PROVIDER_PUBLIC_KEYS_DIR")
    directory = Path(configured) if configured else key_directory()
    claims = decode_token(token, provider_audience(hip_id), PROVIDER_TOKEN_TYPE,
                          directory, (*REQUIRED, "document_id"))
    validate_access_claims(claims, PROVIDER_TOKEN_SECONDS)
    if not isinstance(claims["document_id"], str) or not claims["document_id"]:
        raise HTTPException(401, detail="Invalid delegated provider token claims")
    return claims


def public_jwks():
    keys = []
    for path in sorted(key_directory().glob("*.pub.pem")):
        try:
            public = serialization.load_pem_public_key(path.read_bytes())
            if isinstance(public, rsa.RSAPublicKey) and public.key_size >= 2048:
                kid = key_id(public)
                if path.name == f"{kid}.pub.pem":
                    keys.append({**RSAAlgorithm.to_jwk(public, as_dict=True), "kid": kid,
                                 "alg": ALGORITHM, "use": "sig"})
        except (OSError, ValueError, TypeError):
            continue
    return {"keys": keys}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provision the local emergency token signing key.")
    parser.add_argument("--rotate", action="store_true", help="Replace the active key while retaining old verification keys")
    args = parser.parse_args()
    try:
        print("Emergency signing key ID:", provision_key(rotate=args.rotate))
    except FileExistsError as exc:
        parser.error(str(exc))
