# Run the native testbed

Run these commands from the repository root. For a bundled demo with Docker, see the [Compose guide](platform.md).

## Local setup

From an activated Python 3.10+ virtual environment, run
`python -m pip install -r requirements.txt`.

## Set up the API

In the API server terminal, configure the two demo credentials and provision
a signing key before starting Uvicorn.

```powershell
$env:ECHIAS_CLINICIAN_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:ECHIAS_APPROVER_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python emergency_tokens.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Use the configured demo tokens or the issuer access tokens in their respective
dashboard tabs. Both accounts belong to the first synthetic facility.
Provision the signing key once per state directory. `python emergency_tokens.py --rotate` replaces the signing key and retains previous public verification keys.
Public keys are available at `/.well-known/jwks.json`. The API creates
`.echias_state/emergency.sqlite3` on first use. SQLite needs no separate server
or credentials. It holds case decisions, grant state, review alerts and audit
events. Each HIP keeps its clinical Bundles in its own data directory. Signing
keys live in `.echias_state/keys/`. Set `ECHIAS_STATE_DIR` before provisioning
and starting the services to use a different state directory.

## Start the testbed

Keep the API running in its configured terminal. Start each HIP and the dashboard in its own terminal.

| Process | Port | Command |
| --- | --- | --- |
| HIP-1 | 8001 | `python -m deployment.service hip1` |
| HIP-2 | 8002 | `python -m deployment.service hip2` |
| HIP-3 | 8003 | `python -m deployment.service hip3` |
| HIP-4 | 8004 | `python -m deployment.service hip4` |
| Dashboard | 8501 | `python -m streamlit run dashboard.py` |

Each HIP loads its own `documents.json` inventory and the Bundles listed there. Each has
independent latency and outage settings. HIP-3 contains synthetic heart-rate
observations and HIP-4 contains synthetic temperature observations.
To point the API and dashboard at another simulator address, set the corresponding
`HIP1_BASE_URL` through `HIP4_BASE_URL` environment variable in both processes.

Each HIP exposes `/docs` and `/health`. The raw demo also exposes
`/patients` and `/documents` when enabled.
For a local demo, POST to `/simulation/latency/2000` to add two seconds of
delay or to `/simulation/outage/true` to simulate an outage. Reset with
`/simulation/latency/0` and `/simulation/outage/false`. Settings reset on restart.

## Case workflow

1. In **Request and retrieve**, open a case with a synthetic identifier,
   matching birth date, reason, and requested categories. P1 uses identifier
   `00-0000-0000-0001` and birth date `1974-03-15`.
2. In **Review and approve**, select the matching **Pending request** or enter
   its case ID. Check the requester, patient and scope. Choose **Approved** or
   **Denied**, enter the justification and select **Submit decision**.
3. Return to **Request and retrieve**. The new case ID is selected automatically.
   Click **Refresh case status** after approval. Select **Retrieve
   approved evidence** to obtain a one-use token and retrieve the approved
   categories. **My recent cases** lists up to 20 requests for the signed-in
   clinician, with the current status, time and a short case ID.
4. When care ends, choose **Close case**, enter a reason and confirm. Closure
   ends access under the case and all scope expansions. It preserves fallback
   review and audit history. **Revoke case access** lets either the requester
   or a facility approver withdraw an authorization.

The approver queue at `GET /pending-approvals` lists the facility's pending
requests oldest first. It returns only case IDs, requester IDs and creation
times. The approver opens a case to see the details. **Sign out** clears the
current role's credential, selected case and drafts in the dashboard.

The interactive API docs show the `/v1` routes. Unprefixed paths remain
available for existing clients. Use `POST /v1/emergency-cases`,
`POST /v1/cases/{case_id}/approval`, `POST /v1/cases/{case_id}/eot`, and
`GET /v1/cases/{case_id}/critical`. The retrieval request sends the requester bearer
credential and the signed token in `X-ECHIAS-EOT`. Approvals last 15 minutes.
Tokens last up to two minutes, are consumed when retrieval starts, and can
be reissued while approval is active. Revoking the case blocks further use.
The case endpoints persist state and record a per-case hash-chained history.
The dashboard checks local audit links and digests. An operator can verify
history against signed external checkpoints using the [operator guide](operations.md#audit-checkpoints).

Use an opaque `Idempotency-Key` header on identifier-based creation. Retrying
the same request with the same key returns the existing case. Reusing the key
with different case details returns 409. Supply the displayed `case_version`
as `expected_version` when deciding, expanding, activating or reviewing
fallback, revoking, or closing a case. Conflicting stale changes return 409.
The requester can list `GET /v1/my-cases` and end care with
`POST /v1/cases/{case_id}/close` and a JSON body containing `reason` and
`expected_version`. The dashboard supplies these safeguards automatically.

Each emergency lookup delegates one signed grant to each linked HIP. The grants
are valid for at most 30 seconds and bind the requester, case, facility, patient,
document and approved categories to a single provider. Each HIP verifies its
grant and filters its local Bundle before responding. The federation API checks
the source and response schema before presenting approved evidence. New
authorizations bind both token types to the grant ID, case revision and policy
version. [One-use HIP grants](providers.md#one-use-grants) use per-provider
SQLite files shared by workers on one host. Replay protection survives service
restarts while the corresponding state volume is retained.

The local simulators read public verification keys from the default state
directory. To run a HIP with a separate public-key directory, set
`ECHIAS_PROVIDER_PUBLIC_KEYS_DIR` in its terminal and copy only the
`*.pub.pem` files there, including after each rotation.

Conditions use a study allowlist and recent findings use a rolling 90-day
window. Raw synthetic Bundle routes are disabled by default in the federation
API and the HIPs. Set `ECHIAS_ENABLE_RAW_DEMO=1` in all five server terminals
to enable the raw demo.

## Synthetic identity lookup

With a demo clinician bearer token, POST to `/identity/candidates` with `{"identifier":"00-0000-0000-0005","birth_date":"1988-01-15"}` to look up P5. The optional birth date filters identifier matches and marks an exact match as corroborated. The endpoint returns candidate keys and a match status. Record retrieval remains a separate request.

### Synthetic fingerprint lab

Run `python -m evaluation.fingerprints --seed 42 --trials 100 --gallery-sizes 5 100 500 1000`.
The generated identities used for tuning and testing are disjoint. The
report includes open-set identification errors and candidate ranks,
one-to-one verification errors, and capture failure and ambiguity checks.
Add `--no-timing` for reproducible JSON.

The requester tab also has a **Synthetic fingerprint research** panel. It
can generate a predefined capture, search the selected dataset's synthetic
gallery, and verify a single candidate with an optional independent birth
date check. Ambiguous candidates stay unresolved. The capture expires
after 90 seconds and is bound to the requester and dataset. Rate limits
and temporary capture storage apply per API worker. The API accepts
generated scenarios, so the experiment requires no scanner or real prints.
A unique match corroborated by birth date can open a pending case through a short-lived handoff. The identifier and birth-date form is also available. The offline image study and its error rates are documented in [fingerprint research](fingerprint-research.md).

### Demo authentication

Send the configured clinician token in the `Authorization: Bearer <token>` header.
`GET /identity/clinician` returns the authenticated clinician and facility IDs.
`POST /identity/candidates` requires that both registry entries be active.
Use `ECHIAS_CLINICIAN_2_TOKEN` and `ECHIAS_APPROVER_2_TOKEN` to configure the
optional requester and emergency approver at the second synthetic facility.
Use a distinct token per account.

These are preconfigured credentials for the synthetic demo. The same API and
dashboard can use issuer-authenticated clinicians by selecting OIDC mode.

### OIDC and MFA

Use an OIDC issuer that issues signed access tokens and performs MFA. Configure
a public authorization-code client with PKCE S256 and exact redirect URI
`http://127.0.0.1:8765/callback`. The access token must include the ECHIAS API
audience, authorized client ID, the MFA `acr`, and `auth_time`. For Keycloak,
configure an authentication level that requires an OTP or passkey after the
first factor, a client audience mapper for `echias-api`, and the built-in
`acr` and basic token claims. Disable direct access grants for that client.

For a local Keycloak instance, copy `oidc/echias-realm.json` into the Keycloak
installation's `data/import` directory and start it with `--import-realm`.
The template provisions the client and password-plus-OTP flow. Create two
separate users in that realm, set their passwords, and have each enroll OTP
through Keycloak. Start a fresh sign-in after enrollment to test both factors.

Set these values in the API terminal. This is an example for a local Keycloak
realm named `echias` where level 2 requires MFA.

```powershell
$env:ECHIAS_AUTH_MODE = "oidc"
$env:ECHIAS_OIDC_ISSUER = "http://127.0.0.1:8180/realms/echias"
$env:ECHIAS_OIDC_JWKS_URL = "$env:ECHIAS_OIDC_ISSUER/protocol/openid-connect/certs"
$env:ECHIAS_OIDC_AUDIENCE = "echias-api"
$env:ECHIAS_OIDC_CLIENT_ID = "echias-client"
$env:ECHIAS_OIDC_MFA_ACR = "2"
$env:ECHIAS_OIDC_TOKEN_PROFILE = "keycloak"
python -m oidc.login
```

Open the URL printed by the helper and complete MFA in your browser. The
helper prints the account's stable subject and the short-lived access token.
Set `ECHIAS_OIDC_CLINICIAN_1_SUB` and `ECHIAS_OIDC_APPROVER_1_SUB` to the subjects
for two distinct accounts before starting the API. The optional
`ECHIAS_OIDC_CLINICIAN_2_SUB` and `ECHIAS_OIDC_APPROVER_2_SUB` map a distinct
requester and emergency approver to the second synthetic facility. Paste the
access tokens into the corresponding dashboard fields. The API accepts
an MFA authentication up to 15 minutes old and uses the issuer's token expiry.

For an issuer that produces RFC 9068 access tokens, use
`ECHIAS_OIDC_TOKEN_PROFILE=rfc9068`. OIDC mode uses the configured issuer and
JWKS, RS256 signatures, audience and client checks, and the local clinician
and facility registry. Demo credentials only apply in demo mode.

[Keycloak authentication flow setup](https://www.keycloak.org/docs/latest/server_admin/#_step_up_authentication)
[OAuth 2.0 step-up authentication](https://www.rfc-editor.org/rfc/rfc9470.html)
