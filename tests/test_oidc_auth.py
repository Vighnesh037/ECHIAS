from functools import partial
from time import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from oidc import auth as oidc_auth
from main import app

ISSUER = "http://127.0.0.1:8080/realms/echias"
JWKS = ISSUER + "/protocol/openid-connect/certs"
AUDIENCE = "echias-api"


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def oidc(monkeypatch, signing_key, tmp_path):
    settings = {
        "ECHIAS_STATE_DIR": str(tmp_path),
        "ECHIAS_AUTH_MODE": "oidc", "ECHIAS_OIDC_ISSUER": ISSUER, "ECHIAS_OIDC_JWKS_URL": JWKS,
        "ECHIAS_OIDC_AUDIENCE": AUDIENCE, "ECHIAS_OIDC_CLIENT_ID": "echias-client",
        "ECHIAS_OIDC_MFA_ACR": "echias-mfa", "ECHIAS_OIDC_CLINICIAN_1_SUB": "subject-clinician",
        "ECHIAS_OIDC_APPROVER_1_SUB": "subject-approver", "ECHIAS_OIDC_TOKEN_PROFILE": "rfc9068",
        "ECHIAS_CLINICIAN_1_TOKEN": "excluded-demo-token",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(oidc_auth, "signing_keys", oidc_auth.SigningKeys())
    calls = []
    jwks = {**RSAAlgorithm.to_jwk(signing_key.public_key(), as_dict=True), "kid": "laboratory-key",
            "alg": "RS256", "use": "sig"}

    def serve(request):
        calls.append(str(request.url))
        assert str(request.url) == JWKS
        return httpx.Response(200, json={"keys": [jwks]})

    monkeypatch.setattr(oidc_auth.httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(serve)))

    def headers(*, typ="at+jwt", kid="laboratory-key", **overrides):
        now = int(time())
        claims = {"iss": ISSUER, "sub": "subject-clinician", "aud": [AUDIENCE], "client_id": "echias-client",
                  "iat": now, "exp": now + 300, "auth_time": now, "acr": "echias-mfa"}
        claims.update(overrides)
        token = jwt.encode(claims, signing_key, algorithm="RS256", headers={"typ": typ, "kid": kid})
        return {"Authorization": f"Bearer {token}"}

    return headers, calls


def test_oidc_subject_uses_local_registry_and_key_cache(oidc):
    headers, calls = oidc
    with TestClient(app) as client:
        result = client.get("/identity/clinician", headers=headers(roles=["admin"]))
        assert result.status_code == 200
        assert result.json() == {"clinician_id": "SYN-CLINICIAN-1", "facility_id": "SYN-FACILITY-1"}
        assert client.get("/identity/clinician", headers=headers(sub="subject-approver")).json()["clinician_id"] == "SYN-APPROVER-1"
        assert client.get("/identity/clinician", headers=headers(sub="unregistered")).status_code == 403
        assert client.get("/identity/clinician", headers={"Authorization": "Bearer excluded-demo-token"}).status_code == 401
        assert client.get("/").json()["auth_mode"] == "oidc"
    assert calls == [JWKS]


@pytest.mark.parametrize("bad", [
    {"iss": "https://other.example/realms/echias"},
    {"aud": ["other-api"]},
    {"client_id": "another-client"},
    {"typ": "JWT"},
    {"kid": "unknown-key"},
    {"exp": 100},
])
def test_oidc_rejects_wrong_token_context(oidc, bad):
    with TestClient(app) as client:
        assert client.get("/identity/clinician", headers=oidc[0](**bad)).status_code == 401


@pytest.mark.parametrize("bad", [
    {"acr": "password-only"}, {"auth_time": None}, {"auth_time": 100}, {"auth_time": 3_000_000_000},
])
def test_oidc_requires_recent_mfa(oidc, bad):
    with TestClient(app) as client:
        response = client.get("/identity/clinician", headers=oidc[0](**bad))
    assert response.status_code == 401
    assert 'insufficient_user_authentication' in response.headers["WWW-Authenticate"]


def test_oidc_mode_fails_closed_without_jwks_config(oidc, monkeypatch):
    monkeypatch.delenv("ECHIAS_OIDC_JWKS_URL")
    with TestClient(app) as client:
        assert client.get("/identity/clinician", headers=oidc[0]()).status_code == 503


def test_keycloak_profile_checks_access_marker_and_authorized_party(oidc, monkeypatch, signing_key):
    monkeypatch.setenv("ECHIAS_OIDC_TOKEN_PROFILE", "keycloak")
    now = int(time())
    claims = {"iss": ISSUER, "sub": "subject-clinician", "aud": AUDIENCE, "azp": "echias-client", "typ": "Bearer",
              "iat": now, "exp": now + 300, "auth_time": now, "acr": "echias-mfa"}

    def response(client, token_claims):
        token = jwt.encode(token_claims, signing_key, algorithm="RS256", headers={"typ": "JWT", "kid": "laboratory-key"})
        return client.get("/identity/clinician", headers={"Authorization": f"Bearer {token}"})

    with TestClient(app) as client:
        assert response(client, claims).status_code == 200
        assert response(client, {**claims, "typ": "ID"}).status_code == 401
        assert response(client, {**claims, "azp": "other-client"}).status_code == 401

def test_cached_jwks_refreshes_on_rotation_and_throttles_unknown_ids(monkeypatch):
    clock = [100.0]
    old_key, rotated_key = object(), object()
    answers = iter(({"old": old_key}, {"rotated": rotated_key}))
    monkeypatch.setattr(oidc_auth, "monotonic", lambda: clock[0])
    monkeypatch.setattr(oidc_auth, "fetch_jwks", lambda url: next(answers))
    cache = oidc_auth.SigningKeys()

    assert cache.find(JWKS, "old") is old_key
    clock[0] += oidc_auth.REFRESH_INTERVAL
    assert cache.find(JWKS, "rotated") is rotated_key
    with pytest.raises(oidc_auth.HTTPException) as exc:
        cache.find(JWKS, "unknown")
    assert exc.value.status_code == 401
