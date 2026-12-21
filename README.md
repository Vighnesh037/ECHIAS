# ECHIAS

Emergency Critical Health Information Access System is a local prototype for testing emergency access to **synthetic records** across independent healthcare providers. The bundled dataset contains five patients and 18 FHIR documents across four providers.

## Revised workflow foundation

With Docker Compose v2 running and a Python 3.12 virtual environment active, run
these commands from the repository root.

```shell
python -m pip install -r requirements.txt
python -m database.setup
python -m pytest -q tests/foundation_postgres.py
```

Setup starts a separate PostgreSQL 17 container on loopback port 55432 and
applies versioned migrations. Set ECHIAS_PG_PORT consistently for setup and
tests if the default port is busy. Repeating setup preserves existing data.
Keep the generated, ignored .env.foundation file private and retain it alongside
the Docker volume. Only provisioning and integration tests need the owner
password. Supply ECHIAS_APP_PASSWORD to the backend. Only Super Admin
verification also needs ECHIAS_OTP_KEY.

The registry holds 1,000 synthetic patients with two simulated fingerprints
each, 100 doctors and 10 hospitals. DR10001 has two affiliations, DR10099 is
suspended and DR10100 is expired. Patient contacts use simulated addresses.
The operations database holds doctor, hospital and admin accounts, 56 test scenarios
and tables for cases, events and notifications.
These scenarios are registry references. The existing FHIR demo still uses
its separate five-patient dataset.

To stop the foundation while retaining its volume, run
`docker compose --env-file .env.foundation -f compose.foundation.yaml down`.

New service code lives in backend/, synthetic registry generation in government/
and migrations and seeds in database/. Research programs live in research/.
The evaluation/ package keeps existing commands and archived results available.
Run `python -m research.check` for the isolated four-provider regression suite.

### Doctor and hospital review demo

After database setup, build the React screens with Node 22.19 or a compatible version.

```shell
cd frontend
npm ci
npm run build
cd ..
```

1. Run `python -m deployment.review` and open [Doctor](http://127.0.0.1:8181/) in Chrome.
2. In another terminal run `python -m deployment.review --hospital` and open
   [Hospital](http://127.0.0.1:8182/hospital) in a separate browser profile.
3. Sign in to Hospital with HFR002 and its generated password in
   `.echias_state/enrollment/HFR002.json`. Keep this credential private.
4. Sign in to Doctor with DR10001 and HFR002. Choose an emergency type,
   enter a short synthetic reason without patient identifiers and submit.
5. Match the case reference with the requesting department independently.
   Approve or reject the request in Hospital. Both screens refresh automatically.
   An approval unlocks the identification step only in the originating session.
   Continue to identification and select **Start fingerprint scan**.

### Synthetic fingerprint capture

Run `python -m deployment.review --scanner` separately and open the
[scanner simulator](http://127.0.0.1:8183/scanner). Enter the pairing code
from the approved case. This code expires in three minutes. Try patient 1.

* Choose **Simulate scan** and send the left index sample to search the
  synthetic registry using the vector matcher.
* Alternatively, download the generated left index PNG, choose **Upload PNG**
  and send the file unmodified. Only simulator-generated samples are accepted.
  The image matcher compares gradient templates against a separate enrollment
  impression. Ambiguous or low-confidence images can fail even for a known fixture.
* Confirm with a right index scan for the same patient, the fixture's DOB on
  the doctor screen, or **Request hospital check**. For the latter, the hospital
  reviewer must independently check a record and enter its ABHA reference.
  For patient 1 the synthetic reference is ABHA000001. This check relies on
  the reviewer's attestation. There is no external identity service.

Failed attempts clear the candidate. Three failures leave the case unidentified.
Verification alone does not release medical records. Keep the simulator private.
It exposes synthetic fixtures and has no hardware liveness or device authentication.
To disable synthetic capture, stop the scanner process and omit `--scanner`.
The doctor and hospital APIs have no sample generation or upload routes.
When hardware is available, replace the research scanner with a trusted adapter
calling `backend.identification.receive` and validate it separately.

The hospital server uses a shared PostgreSQL queue filtered by the signed-in
hospital. Set ECHIAS_HOSPITAL_ID on the hospital process to restrict the server
to one HFR ID. The default simulates all ten hospitals on one server. These
services share a database role in the prototype. Use only on local loopback.
The demo has one reviewer account per hospital, so its audit records identify
the institution. Individual reviewer identities would be needed for staff accountability.

The prototype treats all cases as critical. Pending requests expire in five
minutes and approvals in fifteen. Rejection, expiry, closure or loss of the
original session prevents identification. There is no automatic approval.
The queue refreshes every 2.5 seconds without extending session idle time.
Stop the servers with Ctrl+C.

### Authentication API

Serve backend.api:app behind same-origin HTTPS for Secure cookies. Send
`X-ECHIAS: 1` on POST requests.

**Doctors** enter a doctor ID and hospital ID only. Send this JSON to
`POST /auth/login` to start a session immediately.

```json
{"account": "DR10001", "hospital": "HFR002"}
```

ECHIAS checks active HPR and HFR registrations and the affiliation on login
and on subsequent authenticated requests. DR10001 can also use HFR001.
No doctor password or OTP is issued. The migration disables previously
generated doctor credentials. Old DR*.json files are ignored.

**Synthetic demo only.** Anyone who knows a valid pair of IDs can sign in.
Registry checks establish eligibility but cannot verify the caller's identity.
Keep this service private and use only synthetic data.

**Super Admin** uses the account ADMIN01 and password from
`.echias_state/enrollment/ADMIN01.json` at `POST /auth/login`. Import the otp
value into an authenticator. Supply the contents of enrollment/otp.key as
ECHIAS_OTP_KEY. Keep enrollment files private. Send the returned three-minute
challenge and the six-digit code to `POST /auth/verify`.

Sessions expire after 15 idle minutes or eight hours. POST /auth/logout
revokes the session. GET /doctor/profile shows the selected HFR affiliation.
GET /admin/hpr and /admin/hfr expose the simulated directories to admins.

Run integration tests in a separate PowerShell session. These tests change
registration status and authentication state in the test project.

```powershell
$env:COMPOSE_PROJECT_NAME = 'echias-test'
$env:ECHIAS_PG_PORT = '55433'
python -m database.setup
python -m pytest -q tests/auth_postgres.py tests/foundation_postgres.py tests/review_postgres.py tests/identity_postgres.py
python tests/review_browser.py
docker compose --env-file .env.foundation -f compose.foundation.yaml down
```

## Run the existing demo

Start Docker and run these commands from the repository root with Python 3.12 and Docker Compose v2.

```shell
python -m deployment.setup
docker compose --env-file .echias_state/compose.env up -d --build --wait
```

Open the [clinician dashboard](http://127.0.0.1:8501) and the [API documentation](http://127.0.0.1:8000/docs). Setup creates local credentials in `.echias_state/compose.env`. Each developer generates their own. Keep that file, keys, databases and Docker volumes private.

1. In **Request and retrieve**, enter your local `ECHIAS_CLINICIAN_1_TOKEN`. Use identifier `00-0000-0000-0001` and birth date `1974-03-15`. Enter a synthetic emergency reason, request allergies and open the case.
2. In a separate browser session, open **Review and approve** with `ECHIAS_APPROVER_1_TOKEN`. Select the pending request, check its scope and submit a decision with a reason.
3. In the original session, refresh the case status. After approval, retrieve the evidence, inspect the audit history and close the case.

The [fingerprint demo](docs/fingerprint-research.md) uses synthetic samples. No scanner or real biometric data is required.

## Branch scope

This branch keeps the working Streamlit clinician workflow and independent approval during the redesign. The patient and reviewer screens, raw Bundle display and simulator controls have been removed from the dashboard. The existing accountability and risk APIs remain available for regression testing.

The separate React demo covers doctor login through hospital review and synthetic patient verification. The Super Admin interface, rule decisions, clinical retrieval and SMS delivery remain pending in that workflow. This prototype has no government connection or clinical authorization.

## Development

See [fresh-clone instructions](docs/contributing.md) for Git, environment setup and contribution steps. For local tests, run the following commands after activating a Python virtual environment.

```shell
python -m pip install -r requirements.txt
python -m evaluation.check
```

The regression runner starts temporary providers and an API with isolated state. The [deployment smoke test](docs/platform.md#verify-the-running-stack) checks the running Compose stack.

| Area | Source | Guide |
| --- | --- | --- |
| API and clinician interface | [main.py](main.py), [dashboard.py](dashboard.py), [ui](ui/) | [Native setup](docs/native.md) |
| Authentication and access | [oidc](oidc/), [clinician_auth.py](clinician_auth.py), [emergency_cases.py](emergency_cases.py), [emergency_tokens.py](emergency_tokens.py) | [Registry](docs/registry.md) |
| Synthetic data and provider services | [patient_generation](patient_generation/), [providers](providers/) | [Fixtures and topology](docs/providers.md) |
| Identity and evidence | [fingerprints](fingerprints/), [clinical](clinical/) | [FHIR validation](docs/clinical-validation.md) |
| Audit and review | [audit](audit/), [patients](patients/), [risk](risk/) | [Operator guide](docs/operations.md) |
| Deployment | [deployment](deployment/), [compose.yaml](compose.yaml) | [Docker Compose](docs/platform.md) |
| Tests and research | [tests](tests/), [evaluation](evaluation/) | [Experiments and results](docs/evaluation.md) |
