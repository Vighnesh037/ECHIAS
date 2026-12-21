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
python testbed_manifest.py
```

Use the existing native authentication and signing-key setup. Run `python run_hip.py 1` through `python run_hip.py 5`, each in its own terminal, then start the API and dashboard. The API's `GET /` lists its configured providers. The dashboard shows their health and simulator controls. [Native launch instructions](../README.md)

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
