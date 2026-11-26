"""Obtain a clinician access token through a local OIDC PKCE browser flow."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from secrets import compare_digest, token_urlsafe
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import HTTPException

from oidc_auth import config, trusted_url, verify_access_token

CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 8765
CALLBACK = f"http://{CALLBACK_HOST}:{CALLBACK_PORT}/callback"


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def issuer_endpoints(client, settings):
    response = client.get(settings.issuer.rstrip("/") + "/.well-known/openid-configuration")
    response.raise_for_status()
    metadata = response.json()
    if metadata["issuer"] != settings.issuer or metadata["jwks_uri"] != settings.jwks_url:
        raise ValueError("The issuer metadata does not match the configured issuer and signing keys")
    endpoints = (metadata["authorization_endpoint"], metadata["token_endpoint"])
    if any(not isinstance(url, str) or not trusted_url(url) or origin(url) != origin(settings.issuer)
           for url in endpoints):
        raise ValueError("The issuer returned an unexpected login URL")
    return endpoints


def authorization_url(endpoint, settings, state, verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return endpoint + "?" + urlencode({
        "client_id": settings.client_id, "redirect_uri": CALLBACK, "response_type": "code",
        "scope": "openid", "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "acr_values": settings.mfa_acr, "prompt": "login",
    })


def capture_code(url, state):
    answer = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            target = urlsplit(self.path)
            params = parse_qs(target.query)
            valid = (target.path == "/callback" and self.headers.get("Host") == f"{CALLBACK_HOST}:{CALLBACK_PORT}"
                     and len(params.get("state", [])) == 1
                     and compare_digest(params["state"][0].encode("utf-8"), state.encode("ascii")))
            if not valid:
                status, message = 400, "Unexpected callback."
            elif len(params.get("code", [])) == 1:
                answer["code"] = params["code"][0]
                status, message = 200, "Sign-in complete. Return to your ECHIAS terminal."
            else:
                answer["error"] = True
                status, message = 400, "The identity provider did not approve the sign-in."
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(message.encode("utf-8"))

        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def log_message(self, format, *args):
            # The callback URL contains a one-use authorization code.
            pass

    with HTTPServer((CALLBACK_HOST, CALLBACK_PORT), Callback) as server:
        server.timeout = 1
        print("Open this URL in your browser and finish MFA:", url, sep="\n", flush=True)
        deadline = monotonic() + 180
        while not answer and monotonic() < deadline:
            server.handle_request()
    if "code" not in answer:
        raise ValueError("Clinician sign-in was declined or timed out")
    return answer["code"]


def login():
    settings = config()
    state, verifier = token_urlsafe(32), token_urlsafe(64)
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
        authorize, exchange = issuer_endpoints(client, settings)
        code = capture_code(authorization_url(authorize, settings, state, verifier), state)
        response = client.post(exchange, data={
            "grant_type": "authorization_code", "client_id": settings.client_id,
            "redirect_uri": CALLBACK, "code": code, "code_verifier": verifier,
        })
        response.raise_for_status()
        token = response.json()["access_token"]
        subject = verify_access_token(token)
    print(f"Clinician subject: {subject}")
    print("Copy this short-lived access token into the matching ECHIAS dashboard field:")
    print(token)


if __name__ == "__main__":
    try:
        login()
    except HTTPException as exc:
        raise SystemExit(str(exc.detail)) from None
    except (ValueError, KeyError, TypeError, OSError, httpx.HTTPError) as exc:
        raise SystemExit("OIDC sign-in failed. Check the issuer, MFA, and loopback client settings.") from exc
