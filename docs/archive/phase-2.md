# Archived Phase 2 decisions

These decisions document the earlier prototype. See the [current scope](../../README.md#branch-scope) for the redesign.

Recorded 21 December 2026 for the synthetic prototype. The November 20 architecture determines module ownership and the 63 capability IDs. The December 17 handbook supplies implementation guidance, acceptance tests and proposed experiments. The [capability tracker](phase2-capabilities.md) connects each ID to code and evidence.

| Handbook item | Decision | Implementation or evaluation |
| --- | --- | --- |
| ADR-01 · Federation | Retain the existing topology | Four independent demo HIPs and [1–32 native providers](../providers.md). Clinical records stay with each HIP. Three HIPs remain a separate timing scenario. |
| ADR-02 · Stack | Retain existing services | FastAPI, Streamlit, SQLite, OIDC and Compose. Each developer can run a [fresh checkout](../contributing.md) with independent credentials and volumes. |
| ADR-03 · FHIR | Separate validation results | Keep the [7.0.0 preview study](../clinical-validation.md) distinct from the pending published 6.5.0 profile checks. |
| ADR-04 · Grants | Adopted in the prototype | One signed emergency token per retrieval and a distinct, audience-bound grant per HIP. Replay protection uses a local persistent file per HIP. Multi-host replication remains outside the tested configuration. |
| ADR-05 · Identity | Retain November ADR-001 | T23 requires the synthetic fingerprint experiment. An encounter can use a corroborated identifier. A fingerprint match alone cannot authorize disclosure. Live IoT scanner integration comes last and requires separate clearance before any real biometric collection. |
| ADR-06 · Timing | Evaluate separately | Current limits are 15 minutes for approval, 120 seconds for the emergency token, 30 seconds per HIP grant, 60 seconds for fallback, 4 seconds per HIP attempt and 5 seconds overall. The proposed 5-minute grant and 3/8-second retrieval settings await comparative trials. |
| ADR-07 · Risk | Retain independent review | Runtime rules flag activity for review. The [ML comparison](../evaluation.md#clinical-safety-audit-and-review-burden) stays offline. T58 is deferred pending an independent ledger setup. |
| ADR-08 · Delivery | Proposed | Team assignments and dates await team confirmation. Record tests against each revision and obtain independent review before release sign-off. |

The bundled workflow uses synthetic accounts and records. It has no production credentials, Aadhaar connection or authorization for clinical use.
