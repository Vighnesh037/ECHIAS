"""Verify clinician access tokens and signed MFA claims from a configured OIDC issuer."""
import json
import os
import re
from dataclasses import dataclass
from threading import Lock
from time import monotonic, time
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import HTTPException

JWKS_TTL = 300
REFRESH_INTERVAL = 5
MAX_AUTH_AGE = 900
CLOCK_SKEW = 5
MAX_JWKS_BYTES = 128 * 1024
ACR_VALUE = re.compile(r"[A-Za-z0-9:._/-]{1,120}")


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    jwks_url: str
    audience: str
    client_id: str
    mfa_acr: str
    profile: str


def trusted_url(value):
    try:
        url = urlsplit(value)
        return bool(url.hostname and not url.username and not url.password and not url.query and not url.fragment
                    and not any(char.isspace() or char in "\\" for char in value)
                    and (url.scheme == "https" or (url.scheme == "http" and url.hostname in
                         ("127.0.0.1", "::1", "localhost"))))
    except ValueError:
        return False


def config():
    issuer, jwks_url, audience, client_id, mfa_acr = (
        os.getenv("ECHIAS_OIDC_" + name, "").strip()
        for name in ("ISSUER", "JWKS_URL", "AUDIENCE", "CLIENT_ID", "MFA_ACR")
    )
    profile = os.getenv("ECHIAS_OIDC_TOKEN_PROFILE", "rfc9068")
    if (not trusted_url(issuer) or not trusted_url(jwks_url) or not audience or not client_id
            or profile not in ("rfc9068", "keycloak") or not ACR_VALUE.fullmatch(mfa_acr)):
        raise HTTPException(503, detail="Clinician OIDC configuration is incomplete or invalid")
    return OIDCConfig(issuer, jwks_url, audience, client_id, mfa_acr, profile)


def unauthorized():
    return HTTPException(401, detail="Valid clinician access token required",
                         headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})


def fetch_jwks(url):
    try:
        with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
            with client.stream("GET", url, headers={"Accept": "application/json"}) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes():
                    if len(payload) + len(chunk) > MAX_JWKS_BYTES:
                        raise ValueError("Oversized signing key set")
                    payload.extend(chunk)
        entries = json.loads(payload)["keys"]
        if not isinstance(entries, list):
            raise ValueError("Invalid signing key set")
        keys = {}
        for entry in entries:
            if (not isinstance(entry, dict) or entry.get("kty") != "RSA"
                    or entry.get("use", "sig") != "sig" or entry.get("alg", "RS256") != "RS256"
                    or ("key_ops" in entry and entry["key_ops"] != ["verify"])):
                continue
            kid = entry.get("kid")
            if not isinstance(kid, str) or not kid or len(kid) > 128:
                continue
            if kid in keys:
                raise ValueError("Repeated signing key ID")
            key = jwt.PyJWK.from_dict(entry, algorithm="RS256").key
            if isinstance(key, RSAPublicKey) and key.key_size >= 2048:
                keys[kid] = key
        if not keys:
            raise ValueError("No supported signing keys")
        return keys
    except (httpx.HTTPError, ValueError, TypeError, KeyError, jwt.PyJWTError) as exc:
        raise HTTPException(503, detail="Clinician signing keys are unavailable") from exc


class SigningKeys:
    def __init__(self):
        self.lock = Lock()
        self.url = None
        self.keys = {}
        self.fetched_at = float("-inf")
        self.last_attempt = float("-inf")

    def find(self, url, kid):
        with self.lock:
            now = monotonic()
            if self.url != url:
                self.url, self.keys = url, {}
                self.fetched_at = self.last_attempt = float("-inf")
            age = now - self.fetched_at
            needs_refresh = age >= JWKS_TTL or kid not in self.keys
            if needs_refresh and now - self.last_attempt >= REFRESH_INTERVAL:
                self.last_attempt = now
                self.keys = fetch_jwks(url)
                self.fetched_at = monotonic()
            if monotonic() - self.fetched_at >= JWKS_TTL:
                raise HTTPException(503, detail="Clinician signing keys are unavailable")
            if kid not in self.keys:
                raise unauthorized()
            return self.keys[kid]


signing_keys = SigningKeys()


def verify_access_token(token):
    settings = config()
    try:
        if not token or len(token) > 8192:
            raise ValueError("Missing or oversized token")
        header = jwt.get_unverified_header(token)
        kind, kid = header.get("typ"), header.get("kid")
        allowed_types = ("JWT",) if settings.profile == "keycloak" else ("at+jwt", "application/at+jwt")
        if (header.get("alg") != "RS256" or kind not in allowed_types
                or not isinstance(kid, str) or not kid or len(kid) > 128 or header.get("crit")):
            raise ValueError("Wrong access token type or signature metadata")
        key = signing_keys.find(settings.jwks_url, kid)
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=settings.issuer, audience=settings.audience,
                            leeway=CLOCK_SKEW, options={"require": ["iss", "sub", "aud", "iat", "exp"]})
        client_claim = "azp" if settings.profile == "keycloak" else "client_id"
        if (claims.get(client_claim) != settings.client_id
                or (settings.profile == "keycloak" and claims.get("typ") != "Bearer")
                or not claims["sub"]
                or not all(type(claims[name]) is int for name in ("iat", "exp"))):
            raise ValueError("Wrong access token client or claims")
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise unauthorized() from exc

    now = int(time())
    authenticated_at = claims.get("auth_time")
    if (claims.get("acr") != settings.mfa_acr or type(authenticated_at) is not int
            or authenticated_at > min(claims["iat"] + CLOCK_SKEW, now + CLOCK_SKEW)
            or now - authenticated_at > MAX_AUTH_AGE):
        raise HTTPException(
            401, detail="Recent clinician MFA is required",
            headers={"WWW-Authenticate": f'Bearer error="insufficient_user_authentication", acr_values="{settings.mfa_acr}", max_age="{MAX_AUTH_AGE}"'},
        )
    return claims["sub"]
