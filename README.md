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
checks. For the full live suite, start all five APIs with `ECHIAS_ENABLE_RAW_DEMO=1`
set in each server terminal, then run `python -m pytest`. Use synthetic data and loopback-only simulator endpoints.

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

Each emergency lookup delegates one signed grant to each linked HIP. The grants
are valid for at most 30 seconds and bind the requester, case, facility, patient,
document and approved categories to a single provider. Each HIP verifies its
grant and filters its local Bundle before responding. The federation API checks
the source and response schema before presenting approved evidence. HIP replay
tracking lasts for the lifetime of the grant within each simulator process.

The local simulators read public verification keys from the default state
directory. To run a HIP with a separate public-key directory, set
`ECHIAS_PROVIDER_PUBLIC_KEYS_DIR` in its terminal and copy only the
`*.pub.pem` files there, including after each rotation.

Conditions use a study allowlist and recent findings use a rolling 90-day
window. Raw synthetic Bundle routes are disabled by default in the federation
API and the HIPs. Set `ECHIAS_ENABLE_RAW_DEMO=1` in all five server terminals
to enable the raw demo. Fallback authorization remains pending.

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
boundary. Full conformance against the external FHIR profiles and terminology
catalogues remains pending.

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

In the verified 100-patient run, two independent builds produced identical
manifests. Synthea contributed 314 provider documents and 3,336 clinical
entries. The clean and fault datasets each contained 332 documents with the
reference fixtures included. Both passed the official [FHIR R4 JSON Schema
checks](https://hl7.org/fhir/R4/downloads.html#downloads). The intentionally
wrong-patient reference in the fault dataset was quarantined by the live
projection checks.
