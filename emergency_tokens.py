"""Provision signing keys and issue or verify emergency override tokens."""
import argparse
import hashlib
import os
import re
from tempfile import NamedTemporaryFile

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from jwt.algorithms import RSAAlgorithm

from emergency_store import state_directory

ISSUER = "echias"
AUDIENCE = "echias-emergency-retrieval"
TOKEN_TYPE = "echias-eot+jwt"
ALGORITHM = "RS256"
TOKEN_SECONDS = 120
APPROVAL_SECONDS = 900
REQUIRED = ("iss", "aud", "sub", "jti", "iat", "nbf", "exp", "case_id", "patient_key", "facility_id", "purpose", "scope")


def key_directory():
    return state_directory() / "keys"


def public_bytes(key):
    return key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def key_id(key):
    return hashlib.sha256(public_bytes(key)).hexdigest()


def provision_key(*, rotate=False):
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
            os.replace(pending.name, active)
        else:
            # Publish without replacing a key provisioned by a concurrent command.
            os.link(pending.name, active)
    finally:
        if os.path.exists(pending.name):
            os.unlink(pending.name)
    return kid


def sign_token(claims):
    try:
        key = serialization.load_pem_private_key((key_directory() / "active.pem").read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError("Invalid signing key")
        return jwt.encode(claims, key, algorithm=ALGORITHM,
                          headers={"kid": key_id(key.public_key()), "typ": TOKEN_TYPE})
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(503, detail="Emergency token signing key is unavailable") from exc


def verify_token(token):
    try:
        if len(token) > 4096:
            raise ValueError("Token is too long")
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not isinstance(kid, str) or not re.fullmatch(r"[a-f0-9]{64}", kid) or header.get("typ") != TOKEN_TYPE:
            raise ValueError("Invalid emergency token header")
        key = serialization.load_pem_public_key((key_directory() / f"{kid}.pub.pem").read_bytes())
        if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048 or key_id(key) != kid:
            raise ValueError("Invalid emergency verification key")
        return jwt.decode(token, key, algorithms=[ALGORITHM], issuer=ISSUER, audience=AUDIENCE,
                          options={"require": REQUIRED, "strict_aud": True})
    except (jwt.InvalidTokenError, OSError, ValueError, TypeError) as exc:
        raise HTTPException(401, detail="Invalid or expired emergency token") from exc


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
