# ECHIAS

ECHIAS is a local synthetic testbed for retrieving emergency records across independent healthcare providers. The bundled demo runs four. The native runtime supports 1–32 providers with matching inventories and care-context links. [Native provider setup](docs/providers.md)

**Joining the project?** Start with the [fresh-clone and contribution guide](docs/contributing.md). Use the `dev1` branch. The demo fixtures are tracked in Git. Each developer generates their own credentials, signing keys and local database. Keep `.echias_state/`, `.echias_datasets/`, `.venv/` and Docker volumes private.

## Open the dashboard

Run these commands from the repository root with Docker running.

```shell
python -m deployment.setup
docker compose --env-file .echias_state/compose.env up --build --wait
```

Open the clinician dashboard at [localhost:8501](http://localhost:8501). Use the requester and approver credentials from the generated `.echias_state/compose.env` in separate browser sessions. The [interactive API docs](http://localhost:8000/docs) let you inspect and call the same endpoints.

For a first case, choose **Request and retrieve → Synthetic fingerprint research**, select **Enrolled synthetic patient** and enter `P5`. Capture and search, then verify with the synthetic birth date `1988-01-15`. Changing the sample or scenario requires a new capture. Changing the birth date requires fresh verification.

Enter the emergency reason and categories, then open the case. In the approver session, choose **Review and approve → Pending request** and check the patient, requester, requested categories and reason. After independent approval, click **Refresh case status** in the requester session to retrieve evidence.

See the [deployment and smoke test](docs/platform.md), [staff registry](docs/registry.md), [nine-module evaluation](docs/evaluation.md) and [Phase 2 capability tracker](docs/phase2-capabilities.md).

## Repository layout

```text
main.py                Federation API
emergency_cases.py     Case creation, approval and emergency access
emergency_store.py     SQLite storage and audit history
staff_registry.py      Local operator controls for staff and facility status
audit_checkpoint.py    Operator signing and verification of external audit checkpoints
audit/                 Outage journal, recovery commands and FHIR audit export
emergency_tokens.py    Token signing, verification and key rotation
fallback_policy.py     Local operator controls for temporary approver outages
care_contexts.json     Generated patient, provider and document links
dashboard.py           Streamlit dashboard
fingerprint_lab.py     Run the synthetic fingerprint matching benchmark
clinical/              Scoped evidence extraction and clinical summaries
fingerprints/          Synthetic fingerprint matching and case-bound API routes
patients/              Patient registry, access notices and concern review
ui/                    Dashboard views for emergency access and accountability
compose.yaml           Start the provisioner, four HIPs, API and dashboard
deployment/            Local provisioning, health checks, metrics and smoke test
evaluation/            Isolated regression launcher, research comparisons and results
docs/                  Operator instructions, validation and experimental findings
risk/                  Facility review signals, decision history and labeled evaluation
oidc_login.py          Browser sign-in with OIDC authorization code and PKCE
oidc/echias-realm.json Optional Keycloak setup for the synthetic demo
providers/
  app.py               Shared HIP API and simulation controls
  config.py            Provider URLs and data paths
  hip1/data/           HIP-1 consultation documents
  hip2/data/           HIP-2 consultation documents
  hip3/data/           HIP-3 heart-rate documents
  hip4/data/           HIP-4 temperature documents
patient_generation/    Patient scenarios, FHIR builders and source notes
tests/                 Fixture, API and live federation tests
run_hip.py             Start a HIP
gen_all.py             Regenerate patient fixtures
testbed_manifest.py    Inspect fixture identities and hashes
benchmark_federation.py Measure scoped retrieval on a local approved case
benchmark_clinical_safety.py Check evidence rules against labeled synthetic cases
```

## Local setup

From an activated Python 3.10+ virtual environment, run
`python -m pip install -r requirements.txt`.

## Start the testbed

From the repository root, start each service in its own terminal.

| Process | Port | Command |
| --- | --- | --- |
| HIP-1 | 8001 | `python run_hip.py 1` |
| HIP-2 | 8002 | `python run_hip.py 2` |
| HIP-3 | 8003 | `python run_hip.py 3` |
| HIP-4 | 8004 | `python run_hip.py 4` |
| Federation API | 8000 | `python -m uvicorn main:app --host 127.0.0.1 --port 8000` |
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

## Care-context discovery

Emergency retrieval uses the synthetic patient key to look up provider and
document IDs in `care_contexts.json`. The raw Bundle demo route
`GET /federated/patients/{patient_key}/records` also uses these links when enabled. The federation API reads the directory for each lookup and resolves provider
IDs using configured HIP URLs. Each provider response must match the linked
document ID.

| Lookup | HTTP | Result |
| --- | --- | --- |
| P1 through P4, all linked HIPs online | 200 | `complete`, four sources |
| P5, HIP-1 and HIP-3 online | 200 | `complete`, two sources |
| P5, HIP-3 offline | 200 | `partial`, one of two sources successful |
| P5, both linked HIPs offline | 503 | Two individual source outcomes |
| Key absent from the directory | 404 | `unknown_patient`, zero provider requests |
| Directory missing or invalid | 503 | `discovery_unavailable`, zero provider requests |

Completeness is relative to the links in the local directory. The demo supports
one document per patient per HIP. Case and surrounding whitespace in the
synthetic key are ignored. Emergency retrieval sends one scoped request per linked provider. The raw demo
uses separate record and metadata requests and supports HIP-local patient IDs.

### Regenerate the demo patients

From the repository root, run `python gen_all.py` to regenerate the 18
provider documents and their care-context links. To build a separate copy, pass an output
root, for example `python gen_all.py demo-output`. Both commands use the same
provider directory layout. Restart any running HIP after changing its files
because each simulator loads its records at startup.

| File | Purpose |
| --- | --- |
| `patient_generation/scenarios.json` | Synthetic patient profiles, consultations and provider assignments |
| `patient_generation/consultation.py` | Builds the HIP-1 and HIP-2 consultation documents with deterministic IDs |
| `patient_generation/observations.py` | Builds the HIP-3 and HIP-4 vital-sign documents for those patients |
| `patient_generation/manifest.json` | Case descriptions, expected retrieval evidence, terminology notes and historical validation status for the eight original consultation fixtures |
| `patient_generation/DATA_NOTES.md` | Source notes on synthetic data and validation limits |
| `testbed_manifest.py` | Prints the inventory and SHA-256 hashes of the files currently installed in all four HIPs |

The live federation tests read each consultation's `expected_evidence` from the manifest. They check the returned source file, Bundle ID and scenario-specific allergy or prescription fields. The P2 outage case verifies that HIP-2 still returns its recorded dose when HIP-1 is unavailable.

The supplied scenarios deliberately include annotations inside clinical text.
P3 also carries an oral route code alongside an inhaled dosage description in
the supplied consultation data. These fixture details matter when evaluating
conflict detection. The generation checks compare fixtures and resolve local
references. Formal FHIR profile and terminology validation is separate.

Run `python -m pytest tests/test_patient_generation.py tests/test_testbed.py` for the generation and local HIP
checks. For the full live suite, run `python -m evaluation.check`.
It starts its own local API and four HIPs, runs pytest and cleans up their temporary state.

## Synthetic identity lookup

With a demo clinician bearer token, POST to `/identity/candidates` with `{"identifier":"00-0000-0000-0005","birth_date":"1988-01-15"}` to look up P5. The optional birth date filters identifier matches and marks an exact match as corroborated. The endpoint returns candidate keys and a match status. Record retrieval remains a separate request.

### Synthetic fingerprint lab

Run `python fingerprint_lab.py --seed 42 --trials 100 --gallery-sizes 5 100 500 1000`.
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
A unique match corroborated by birth date can open a pending case through a short-lived handoff. The identifier and birth-date form is also available. The offline image study and its error rates are documented in [fingerprint research](docs/fingerprint-research.md).

### Demo clinician authentication

Set `ECHIAS_CLINICIAN_1_TOKEN` in the API server terminal before starting
Uvicorn. To generate a token in PowerShell, run the following command.

```powershell
$env:ECHIAS_CLINICIAN_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Send the configured value in the `Authorization: Bearer <token>` header.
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
python oidc_login.py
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
? [OAuth 2.0 step-up authentication](https://www.rfc-editor.org/rfc/rfc9470.html)

## Emergency access in the dashboard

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
Provision the signing key once per state directory. `python emergency_tokens.py
--rotate` replaces the signing key and retains previous public verification keys.
Public keys are available at `/.well-known/jwks.json`. The API creates
`.echias_state/emergency.sqlite3` on first use. SQLite needs no separate server
or credentials. It holds case decisions, grant state, review alerts and audit
events. Each HIP keeps its clinical Bundles in its own data directory. Signing
keys live in `.echias_state/keys/`. Set `ECHIAS_STATE_DIR` before provisioning
and starting the services to use a different state directory.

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
history against signed external checkpoints using the Module 6 workflow below.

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
version. [One-use HIP grants](docs/providers.md#one-use-grants) use per-provider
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

## Module 3 emergency fallback

Independent approval is the default. For a synthetic coverage drill, a local
operator with access to the API's state directory can record a confirmed
facility approver outage for 1–60 minutes. Use the API's dataset and state
directory settings in the operator terminal.

```powershell
python fallback_policy.py outage SYN-FACILITY-1 --minutes 10 --reason "On-call approver unavailable during the drill"
```

1. In **Request and retrieve**, open the original pending case. For a drill
   where allergies and active medications were both requested, open
   **Time-critical fallback**, choose one of those categories, select the
   urgency criterion and document why waiting would cause harm.
2. Select **Activate emergency fallback**, then **Retrieve fallback evidence**.
   The API grants one originally requested category, either allergies or active
   medications, strictly narrowing the case scope. A case requesting only one
   category uses the independent approval path. Scope extensions also require
   independent approval.
3. In **Review and approve**, a separate approver at the same facility can
   refresh **Fallback reviews**, open the high-priority alert and record a
   finding of **Justified** or **Needs follow-up** with a reason. The alert
   remains in the SQLite queue through expiry, revocation, and API restarts
   until a reviewer records the outcome. The review shows how often the requester
   used fallback in the preceding 24 hours. Alerts are delivered in the dashboard.

The prototype caps fallback access at 60 seconds, half the normal token
lifetime, and ends it earlier if the recorded coverage window expires. A new
token cannot extend the original deadline. The API and each HIP verify the
signed authorization mode and scope. Recording the review, revoking the case,
or restoring facility coverage also closes access. To end a drill early, run

```powershell
python fallback_policy.py restore SYN-FACILITY-1
```

API clients activate fallback with `POST /cases/{case_id}/fallback`, read the
facility queue with `GET /fallback-reviews` and complete review with
`POST /cases/{case_id}/fallback-review`. Token issuance and evidence retrieval
use the same endpoints as the independently approved workflow.

Run `python benchmark_authorization.py --samples 5` to check the five labeled
authorization scenarios in an isolated SQLite database. The report covers
decision accuracy, unauthorized grants, fallback use, review completion and
in-process decision and token issuance times. Each scenario has equal weight.
Timings exclude human response time and provider retrieval.

## Module 4 progressive retrieval

The dashboard streams cumulative evidence from
`GET /cases/{case_id}/critical/stream` using the same credentials as
`GET /cases/{case_id}/critical`. The stream sends newline-delimited JSON
(`application/x-ndjson`). Each `progress` event carries an `in_progress`
snapshot. A `complete` event carries the final outcome, such as `complete`,
`partial`, `unavailable`, or a discovery failure. A terminal `error` stops the stream when authorization
or storage prevents further disclosure. The single-response route still
returns the final snapshot and uses HTTP 503 when all linked sources fail.

Approved lookups share a cap of four concurrent HIP calls per API worker.
The retrieval deadline is five seconds and each active provider has up to
four seconds for its request and any retry. The API retries only connection
failures before delivery, once per provider. After two transient failures,
the affected provider is skipped for ten seconds, then gets one recovery
probe. Breaker state is local to the API worker. Each snapshot retains source
statuses and evidence already received. An empty category means the source
returned no evidence for it.

Use P4's allergies to see early and late evidence together. Apply a delay to
HIP-2 and retrieve approved allergy evidence. HIP-1 reports an explicit
no-known-allergy entry and HIP-2 reports latex allergy. Both entries retain
their source. To measure a live run, use an approved case ID and the
requester's token in the API server environment.

```powershell
python benchmark_federation.py <case-id> --samples 10
```

The report includes p50, p95 and p99 retrieval time and time to first evidence
in the API, useful availability, completeness, and outbound request counts.
Useful availability is the fraction of lookups returning at least one item
in the approved categories. Timing starts at retrieval discovery and excludes
token issuance and dashboard rendering.

## Module 5 clinical evidence

Emergency retrieval shows an evidence summary alongside the source records.
The API keeps lineage for each item, including the HIP, document and resource
IDs and any available version and timestamp. Identical recorded claims can
share a summary row with separate source references. Disagreements stay
visible as later provider results arrive.

The demo rules flag the planted allergy-status, medication-dose and
medication-route disagreements and the P1 allergy and medication
co-occurrence. The rules use the supplied synthetic scenarios and a small
study-specific code map. Empty, pending, unavailable, invalid and stale
evidence have distinct states. An empty or failed source leaves the relevant
clinical status unknown.

For P4, request allergies and retrieve approved evidence to see the HIP-1
no-known-allergy entry alongside HIP-2's latex allergy. To add another
category, choose **Request additional categories**, provide a reason, and copy
the linked case ID to the approver tab. Issue a new token after that linked
case is approved. The original case keeps its approved categories. Revoking
or letting an ancestor case expire also closes access through its linked
scope requests.

Provider validation checks the FHIR structure and patient references needed
for scoped projection, then validates the evidence shape at the federation
boundary. The [dataset validation report](docs/clinical-validation.md) records the separate R4 schema, declared profile and terminology checks.

Run `python benchmark_clinical_safety.py` to reproduce the labeled fixture
checks for conflicts, repeated evidence, missing-data states, and how many
scoped evidence records are returned relative to raw FHIR entries.

## Module 1 Synthea research dataset

Download the pinned [Synthea 3.4.0 release JAR](https://github.com/synthetichealth/synthea/releases/tag/v3.4.0) and use Java 21 to build the local cohort. The generated corpus includes 100 Synthea patients (`P101` through `P200`) and the five reference scenarios already used in the dashboard.

```powershell
python synthea_dataset.py .echias_datasets/m1-100 --jar path/to/synthea-with-dependencies.jar
python synthea_dataset.py .echias_datasets/m1-faults --jar path/to/synthea-with-dependencies.jar --faults
```

The builder pins the JAR SHA-256, seed 4273, simulation date of 1 October
2026, and versioned export settings. It records the configuration digest and
SHA-256 of every published dataset file in `dataset_manifest.json`. To check
reproducibility, repeat the build into a second directory and compare the
manifests. A repeat into the same directory succeeds only when the generated
manifest and existing data files agree. Use `--export-dir` to import existing
native Synthea R4 transaction exports.

Synthea extracts are assigned by resource type and encounter context.
HIP-1 holds the patient anchor plus conditions and allergies, HIP-2 holds
medications, HIP-3 holds routine supported observations, and HIP-4 holds
supported acute encounter observations. Each HIP owns its own files and local
references. The generated identity directory uses synthetic patient keys and
birth dates and includes no raw source narratives or captured fingerprints.
The builder checks scoped document structure, reference associations and
inventory ownership. Full external FHIR profile validation remains separate.

In every API, HIP and dashboard terminal, set the same dataset selection
before launching the services.

```powershell
$env:ECHIAS_DATASET_ROOT = (Resolve-Path .echias_datasets/m1-100).Path
```

Set `ECHIAS_TEST_ADMIN_TOKEN` in each HIP terminal if you want to change
simulated outages or delays in this dataset. Enter that value in the
dashboard's test-admin field. The API and HIPs default to a state directory
inside the selected dataset. Provision its signing key with
`python emergency_tokens.py`. If you set `ECHIAS_STATE_DIR` explicitly, use
a separate directory for each dataset to keep case IDs and grants isolated.

Use the generated `patient_registry.json` for synthetic birth dates. P101
has lookup identifier `00-0000-0000-0101`. The optional fault dataset includes
an offline `fault_scenarios.json` answer key with 12 labeled cases, including
duplicate and conflicting evidence, stale data, a deliberately wrong-patient
resource, missing evidence, and simulated provider failures. The answer key
and pseudonymous evaluation IDs stay outside the API and dashboard responses.

In the verified mapping v3 run, 100 Synthea patients contributed 314 provider
documents and 3,326 clinical entries. The clean dataset contained 332 documents
including the reference fixtures. All passed offline schema and profile checks.
The fault overlay includes a wrong-patient reference that the live projection
checks quarantine. [Validation details](docs/clinical-validation.md)

## Module 6 audit checkpoints

SQLite guards keep ordinary event writes append-only. A database administrator
can change those guards and recompute the local hashes. The checkpoint operator
signs a digest of the ordered audit events with a dedicated Ed25519 key and
keeps the signed files outside the API state directory. Verification detects
changes to the anchored events, including deletion of an entire case, a
shortened history, or a change in order across cases. Checkpoints contain
digests, sequence numbers, event counts and timestamps.

Open a synthetic case first so the selected dataset has an audit database.
Use the same dataset and state directory settings as the API. The following
PowerShell example uses a separate local directory for the operator.

```powershell
$auditRoot = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo"
$auditPrivate = Join-Path $auditRoot "signer\private.pem"
$auditPublic = Join-Path $auditRoot "trust\public.pem"
$auditArchive = Join-Path $auditRoot "archive"
python audit_checkpoint.py init-keys --private-key $auditPrivate --public-key $auditPublic
python audit_checkpoint.py create --archive $auditArchive --private-key $auditPrivate --public-key $auditPublic
python audit_checkpoint.py verify --archive $auditArchive --public-key $auditPublic --min-sequence 1
```

Give each dataset its own keys and create a separate archive for each stream.
The default stream covers emergency cases. To anchor discovery history, add
`--stream discovery` to both `create` and `verify`, point `--archive` to
a second directory and retain that stream's sequence floor separately.
Give the signer exclusive control
of its private key, protect the archive independently of the API, and give the
verifier a trusted copy of the public key. The local demo relies on the
operator's filesystem permissions for this separation.

The report's `event_count` is the number of signed events. `live_event_count`
also includes valid events appended since the checkpoint. A matching report
covers the history up to the signed count. Retain the latest sequence in a
separately protected operator record and supply it as `--min-sequence` on
subsequent runs. This detects removal of the newest checkpoint files even
when an older signed prefix still verifies.

For periodic signing, start the operator in its own terminal. Set the minimum
sequence to the value you last retained. The example starts after sequence 1.

```powershell
python audit_checkpoint.py watch --interval-seconds 60 --archive $auditArchive --private-key $auditPrivate --public-key $auditPublic --min-sequence 1
```

Each pass verifies prior checkpoints and signs newly appended events. The
operator exits with an error on an integrity failure. Ctrl+C stops it. Events
changed before their first external checkpoint fall outside the signed
coverage.

## Module 6 audit outage recovery

By default the API records each disclosure in the emergency SQLite database.
To enable a second recording path, provision a journal for the same dataset.
Use these environment settings in the API and journal operator terminals.
Keep both settings and the original key available after each restart.

```powershell
$env:ECHIAS_AUDIT_JOURNAL_DIR = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo\journal"
$env:ECHIAS_AUDIT_JOURNAL_KEY = Join-Path $env:LOCALAPPDATA "ECHIAS-audit-demo\keys\outage.key"
python -m audit.journal init --capacity 256
python -m audit.journal status
```

The API still checks the live case, approval and token. If an audit insert
hits a recoverable storage error, the API encrypts its original event and
commits it together with the case or token change. Subsequent events join
the queue in order until an operator reconciles it. This uses on-disk SQLite
rollback journals and FULL or stronger synchronous writes in both databases.
[SQLite multi-database transactions](https://www.sqlite.org/lang_attach.html)

During recovery, run the following commands against the same dataset.

```powershell
python -m audit.journal status
python -m audit.journal reconcile
```

`status` reports the queue depth in `pending` and the age of the first
waiting event in `oldest_pending_seconds`. `reconciled` and `tail` are the last replayed
and last queued sequence numbers. Reconciliation verifies the encrypted
queue and the affected case histories, then appends the original events
in one transaction. A retry after success leaves the counts unchanged.
Case audit history, patient access notices and checkpoint creation wait
for the pending events.

The journal holds 1–1,024 events with a maximum of 16 KiB per event. If
the authority database is unavailable, or an event cannot be recorded in
either permitted location, the API returns HTTP 503 or a terminal stream
error before sending the affected evidence. Reconcile a full journal
before retrying. This is the fail-safe policy for the synthetic testbed.

Use a journal directory outside the emergency state directory and keep the
32-byte key outside both. Restrict the directory and key with filesystem
permissions and retain the key for recovery. Restore the two databases
from a consistent backup. Separately retained signed checkpoints cover
previously anchored history if local state is rolled back.

## Module 6 FHIR audit export

Open **Emergency access** in the dashboard, enter a case ID with a requester
or approver credential that can view it, and select **Prepare FHIR audit export**.
Choose **Download FHIR audit JSON** to save the verified clinician timeline.
The same collection is available from `GET /cases/{case_id}/audit-history/fhir`
with the clinician's bearer credential.

Each visible event becomes an `AuditEvent` with the recorded time, actor,
case and event kind. Its paired `Provenance` links that representation to the
SHA-256 digest of its canonical source and records when the export was created.
The API checks the full case chain before selecting visible events. The export
omits free text, clinical data, patient notices and concern reviews.
Before returning the file, it records the preparing clinician, visible event
count and digest of the canonical JSON bundle in the case audit history.
[FHIR R4 AuditEvent](https://hl7.org/fhir/R4/auditevent.html) and
[FHIR R4 Provenance](https://hl7.org/fhir/R4/provenance.html)

## Module 6 patient portal and institutional review

The patient portal shows which facility obtained an authorized provider
response, when it happened, and which categories were in scope for emergency
care. A source returning an empty category still counts as a response. A
denied or entirely unsuccessful retrieval creates no notice. The audit records
the server's disclosure check before it sends a response. Human viewing and
receipt by a disconnected client cannot be inferred from that record.

For a local demo with synthetic patient P1 and the first facility, set these
two additional, distinct credentials in the API terminal before starting
Uvicorn. Keep the requester and emergency approver credentials from the
emergency access setup above.

```powershell
$env:ECHIAS_PATIENT_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:ECHIAS_REVIEWER_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

1. Run `python -m streamlit run dashboard.py`. Retrieve approved evidence
   for P1 as the requester. Use **Revoke access** when the emergency ends,
   or allow the authorization to expire.
2. In the [institutional review view](http://localhost:8501/?view=reviewer),
   sign in with the facility reviewer credential and open **Patient notices**.
   Check the access summary and the recipient. Document why portal contact
   is safe and release the notice, or defer it and record why. Deferred
   notices stay in the review queue. Release requires ended case authority.
3. In the [patient view](http://localhost:8501/?view=patient), sign in with
   P1's credential. Open the released notice, mark it as read, or send a
   concern about that access. Notifications are delivered inside this portal.
4. Under **Patient concerns**, the facility reviewer can inspect the concern
   alongside the access summary and record an outcome with private findings.
   The patient sees the outcome. A concern or referral does not change the
   clinician's credentials or establish misconduct.

In demo mode, `ECHIAS_PATIENT_<number>_TOKEN` binds a credential to that
patient in the selected dataset. `ECHIAS_REVIEWER_2_TOKEN` configures an
institutional reviewer for the second facility. In OIDC mode, set
`ECHIAS_OIDC_PATIENT_<number>_SUB` and `ECHIAS_OIDC_REVIEWER_<facility number>_SUB`
to distinct issuer subjects. These accounts use the same MFA checks as staff.
The API derives the patient and facility from the verified account.

The existing SQLite database stores notices, acknowledgments and reviews.
Case audit events bind the private decision records to the audit chain.
Older case histories can also be reviewed. For cases created before the
patient portal, the original creation event lacks the new recipient binding,
so the reviewer verifies the stored recipient before release. A released
notice binds that recipient and the patient-visible access summary.

## Module 7 risk monitoring and review

Open **Institutional review**, sign in with a facility reviewer credential and
select **Risk alerts**. The queue reads the facility's verified cases and
discovery history. It shows the account, event times and contributing cases
where applicable. Seven rules apply per facility and account.

| Signal | Synthetic threshold |
| --- | --- |
| Repeated emergency token denials | 3 denied uses within 10 minutes |
| Repeated emergency fallback | 2 distinct cases activated within 24 hours |
| High emergency case volume | 5 distinct original cases opened within 60 minutes |
| Repeated scope expansion | 3 expansion requests within 30 minutes |
| Repeated fingerprint candidate search | 5 distinct captures searched or verified within 10 minutes |
| Outside configured duty hours | First original case opening outside the requester's scheduled UTC hours, grouped within a rolling hour |
| Repeated cross-facility case lookup | 3 denied lookups of another facility's case detail within 10 minutes |

Duty hours are optional. For a synthetic overnight shift, set
`ECHIAS_CLINICIAN_1_DUTY_UTC=22:00-06:00` in the API environment or the Compose
credentials file and restart the API. The opening event records the applicable
window so an operator can review a legitimate call-in after the schedule changes.
Cross-facility observations cover authenticated `GET /cases/{case_id}` requests.
The review stays with the requester's facility and omits the other facility and case ID.
If the observation write fails, the API logs an operational warning and still
returns the same generic case-lookup refusal.

Linked scope requests are excluded from the case count. The first crossing
opens an alert. Continued activity above the threshold keeps that alert's
original evidence. A later crossing can produce a new alert after the count
drops below the threshold. The queue includes existing case histories, so
an operator can inspect alerts after a restart. Pending audit recovery
pauses review until the canonical history is complete.

A facility reviewer who took no part in the contributing clinical cases can
validate an alert for follow-up or dismiss it with a reason. Validations can
be overturned, and dismissed or overturned alerts can be validated on new
information. Each decision retains its author and reason in the private
review history. A case-based decision has a receipt in the source case. A pre-case
fingerprint decision is recorded in the facility discovery chain. Search and
verification on the same capture count once. This chain holds a pseudonymous
capture digest and staff attribution. Patient keys and templates are omitted.
Clinical access continues to use the existing authorization policy.

The reviewer API exposes `GET /review/risk-alerts`, `GET /review/risk-alerts/{id}`
and `POST /review/risk-alerts/{id}/decisions`. A decision includes the
current revision, outcome and reason. Run `python -m risk.evaluate` for
episode-level precision, recall, alert burden and individual results on
eight labeled synthetic scenarios, including justified surges and missed activity.
For the five-rule comparison against a statistical model on 1,000 held-out
synthetic shifts, run `python -m evaluation.risk`.
