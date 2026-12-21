# Native provider topology

The native API, HIP launcher, manifest checker, clinical validator and dashboard read `ECHIAS_HIP_COUNT` at process startup. The default is four. An operator can configure 1 through 32 consecutive providers. HIP number N defaults to loopback port `8000 + N`, for example port 8005 for HIP-5. Set `HIP5_BASE_URL` in the API and dashboard environments to point them to a different address. The scoped retrieval API runs up to four provider requests concurrently. Each provider verifies grants for its own HIP audience.

The fixture generator, Synthea study cohort, Compose deployment and published benchmarks use four providers. Create a separate synthetic dataset for a different topology. Each configured HIP needs its own `providers/hipN/data/documents.json` containing its document IDs, or an empty array for a provider with no records. For each listed ID, provide a corresponding FHIR R4 document Bundle named `Bundle-<document_id>.json`. The Bundle ID, provider number and synthetic patient key must match the inventory. A patient with an assigned document at HIP-5 could have this link in the dataset's `care_contexts.json`.

```json
{
  "schema_version": 1,
  "patients": {
    "P5": [
      {"hip_id": "HIP-5", "document_id": "SYN-P5-HIP5-OPConsultRecord-01"}
    ]
  }
}
```

List a patient's linked providers in ascending provider-number order. Provide a version 1 `patient_registry.json` under the dataset root with a `patients` object keyed by the numeric patient ID and a `birth_date` string for each patient. The care-context directory determines which providers receive a request.

For a five-provider dataset, set the following environment in each native terminal and validate the inventories.

```powershell
$env:ECHIAS_HIP_COUNT = "5"
$env:ECHIAS_DATASET_ROOT = "C:\path\to\synthetic-dataset"
python -m patient_generation.inventory
```

Use the existing native authentication and signing-key setup. Run `python -m deployment.service hip1` through `python -m deployment.service hip5`, each in its own terminal, then start the API and dashboard. The API's `GET /` lists its configured providers. The dashboard shows their health. [Native launch instructions](native.md)

## One-use grants

Each HIP verifies the signed grant, checks its audience, document and patient, then records the grant in SQLite before preparing the response. The unique key combines issuer, audience and a SHA-256 digest of the grant ID (`jti`). The only other field is the expiry time. The HIP checks expiry again after waiting for the database lock and before returning evidence.

All workers for the same HIP must share one writable local state directory. Each HIP stores its own `hipN-grants.sqlite3` under `ECHIAS_STATE_DIR`, which defaults to `.echias_state` in the selected dataset. Compose gives each HIP a separate persistent volume. With read-only datasets, choose a writable state location and set `ECHIAS_PROVIDER_PUBLIC_KEYS_DIR` to a directory containing only the public verification keys.

| Result | Meaning |
| --- | --- |
| `200` | This request consumed its grant and returned scoped evidence. |
| `401` | The grant is missing, invalid or expired. |
| `409` | A worker has already consumed this grant. A failed response or server restart does not restore it. |
| `503` | The HIP cannot safely record the grant, so it withholds evidence. |

The next successful consumption removes markers that expired at least 30 seconds ago. That retention interval never extends grant validity. For a retry, the federation API must issue a fresh grant. Preserve the state directory across worker restarts. Deleting or restoring an old copy of the store loses replay history. Before resetting a test environment, stop issuance and let outstanding grants expire. The current design covers processes sharing a local SQLite file on one host. Multi-host replicas require a shared transactional store.

Run the replay test with `python -m pytest -q tests/test_provider_scope.py`. It races two independent HIP processes on loopback, verifies a single successful disclosure and checks the same grant again after both processes have stopped and a replacement starts.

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

From the repository root, run `python -m patient_generation.generate` to regenerate the 18
provider documents and their care-context links. To build a separate copy, pass an output
root, for example `python -m patient_generation.generate .echias_datasets/demo-output`. Both commands use the same
provider directory layout. Restart any running HIP after changing its files
because each simulator loads its records at startup.

| File | Purpose |
| --- | --- |
| `patient_generation/scenarios.json` | Synthetic patient profiles, consultations and provider assignments |
| `patient_generation/consultation.py` | Builds the HIP-1 and HIP-2 consultation documents with deterministic IDs |
| `patient_generation/observations.py` | Builds the HIP-3 and HIP-4 vital-sign documents for those patients |
| `patient_generation/manifest.json` | Case descriptions, expected retrieval evidence, terminology notes and historical validation status for the eight original consultation fixtures |
| `patient_generation/DATA_NOTES.md` | Source notes on synthetic data and validation limits |
| `python -m patient_generation.inventory` | Prints the inventory and SHA-256 hashes of the files currently installed in all four HIPs |

The live federation tests read each consultation's `expected_evidence` from the manifest. They check the returned source file, Bundle ID and scenario-specific allergy or prescription fields. The P2 outage case verifies that HIP-2 still returns its recorded dose when HIP-1 is unavailable.

The supplied scenarios deliberately include annotations inside clinical text.
P3 also carries an oral route code alongside an inhaled dosage description in
the supplied consultation data. These fixture details matter when evaluating
conflict detection. The generation checks compare fixtures and resolve local
references. Formal FHIR profile and terminology validation is separate.

Run `python -m pytest tests/test_patient_generation.py tests/test_testbed.py` for the generation and local HIP
checks. For the full live suite, run `python -m evaluation.check`.
It starts its own local API and four HIPs, runs pytest and cleans up their temporary state.

## Synthea research dataset

Download the pinned [Synthea 3.4.0 release JAR](https://github.com/synthetichealth/synthea/releases/tag/v3.4.0) and use Java 21 to build the local cohort. The generated corpus includes 100 Synthea patients (`P101` through `P200`) and the five reference scenarios already used in the dashboard.

```powershell
python -m patient_generation.synthea .echias_datasets/m1-100 --jar path/to/synthea-with-dependencies.jar
python -m patient_generation.synthea .echias_datasets/m1-faults --jar path/to/synthea-with-dependencies.jar --faults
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
simulated outages or delays in this dataset. Pass the value as a bearer credential on simulation API requests. The API and HIPs default to a state directory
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
checks quarantine. [Validation details](clinical-validation.md)
