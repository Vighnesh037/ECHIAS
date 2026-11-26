# ECHIAS

ECHIAS is a local synthetic testbed for retrieving emergency records across four independent healthcare providers.

## Repository layout

```text
main.py                Federation API
emergency_cases.py     Case creation, approval and emergency access
emergency_store.py     SQLite storage and audit history
emergency_tokens.py    Token signing, verification and key rotation
care_contexts.json     Generated patient, provider and document links
dashboard.py           Streamlit dashboard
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

Each HIP exposes `/docs`, `/health`, `/patients` and `/documents`.
For a local demo, POST to `/simulation/latency/2000` to add two seconds of
delay or to `/simulation/outage/true` to simulate an outage. Reset with
`/simulation/latency/0` and `/simulation/outage/false`. Settings reset on restart.

## Care-context discovery

Emergency retrieval uses the synthetic patient key to look up provider and
document IDs in `care_contexts.json`. The raw Bundle demo route
`GET /federated/patients/{patient_key}/records` also uses these links when enabled. The federation API
reads the directory for each lookup and resolves provider IDs using configured
HIP URLs. A returned Bundle must match the linked document ID.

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
synthetic key are ignored. Each successful provider lookup normally makes a
record request and a metadata request. HIP-local patient IDs can still be used
at the individual provider endpoints.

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
checks. For the full live suite, start all five APIs with `ECHIAS_ENABLE_RAW_DEMO=1`
set in the federation API terminal, then run `python -m pytest`. Use synthetic data and loopback-only simulator endpoints.

## Synthetic identity lookup

With a demo clinician bearer token, POST to `/identity/candidates` with `{"identifier":"00-0000-0000-0005","birth_date":"1988-01-15"}` to look up P5. The optional birth date filters identifier matches and marks an exact match as corroborated. The endpoint returns candidate keys and a match status. Record retrieval remains a separate request.

### Synthetic fingerprint lab

Run `python fingerprint_lab.py --seed 42 --trials 100` to reproduce the
offline experiment. The lab uses generated 16-value feature vectors for five
synthetic identities. It exercises 1:N candidate search and 1:1 verification
and reports identification and verification error rates on the generated probes.

The matcher abstains when scores are too close, the sample fails its quality
check, or the probe has a simulated tamper flag. The thresholds are fixed lab
parameters and the tamper flag is an injected test input. Accuracy on these
vectors only describes the simulation. The lab runs locally and only returns
candidate evidence. Scanner capture integration is pending.


### Demo clinician authentication

Set `ECHIAS_CLINICIAN_1_TOKEN` in the API server terminal before starting
Uvicorn. To generate a token in PowerShell, run the following command.

```powershell
$env:ECHIAS_CLINICIAN_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Send the configured value in the `Authorization: Bearer <token>` header.
`GET /identity/clinician` returns the authenticated clinician and facility IDs.
`POST /identity/candidates` requires that both registry entries be active.
An optional `ECHIAS_CLINICIAN_2_TOKEN` configures a second clinician at a
second facility. Use a distinct token per clinician.

These are preconfigured synthetic demo credentials for the identity routes.
OIDC and MFA are pending.

## Emergency access in the dashboard

In the API server terminal, configure the two demo credentials and provision
a signing key before starting Uvicorn.

```powershell
$env:ECHIAS_CLINICIAN_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:ECHIAS_APPROVER_1_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python emergency_tokens.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Use the clinician and approver tokens from that terminal in their respective
dashboard tabs. Both accounts belong to the first synthetic facility.
Provision the signing key once per state directory. `python emergency_tokens.py
--rotate` replaces the signing key and retains previous public verification keys.
Public keys are available at `/.well-known/jwks.json`. The database and key files
live under `.echias_state/` by default. Set `ECHIAS_STATE_DIR` before provisioning
and starting the API to use a different directory.

1. In **Request and retrieve**, open a case with a synthetic identifier,
   matching birth date, reason, and requested categories. P1 uses identifier
   `00-0000-0000-0001` and birth date `1974-03-15`.
2. Copy the case ID into **Review and approve**. Submit an independent decision.
3. Return to **Request and retrieve** and enter the case ID. Select **Retrieve
   approved evidence** to obtain a one-use token and retrieve the approved
   categories. You can also view audit history or revoke the case.

For API testing, the steps use `POST /emergency-cases`,
`POST /cases/{case_id}/approval`, `POST /cases/{case_id}/eot`, and
`GET /cases/{case_id}/critical`. The final request sends the requester bearer
credential and the signed token in `X-ECHIAS-EOT`. Approvals last 15 minutes.
Tokens last up to two minutes, are consumed when retrieval starts, and can
be reissued while approval is active. Revoking the case blocks further use.
The case endpoints persist state and record a per-case hash-chained history.
The audit can verify the stored links and digests. Signed external checkpoints
and patient-facing notification remain pending.

The API projects evidence at the federation boundary from the synthetic HIP
Bundles. It includes source identifiers and coded fields, with a study
allowlist for conditions and a rolling 90-day window for findings. The HIP
simulators serve their local fixtures on loopback for this prototype. The
default dashboard uses the emergency workflow. The optional raw synthetic
Bundle demo is enabled by setting `ECHIAS_ENABLE_RAW_DEMO=1` before starting the
federation API. Fallback authorization and provider-side scope enforcement
remain pending.
