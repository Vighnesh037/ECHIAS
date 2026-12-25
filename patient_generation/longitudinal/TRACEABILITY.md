# Dataset evidence against canonical v2

This maps all 63 capabilities to evidence and remaining evaluation work. The
[archived application matrix](../../docs/archive/phase2-capabilities.md)
describes previous application revisions. A generated policy example is a
test input, never evidence of an access decision. Preserve separate evidence
for the revised workflow and legacy application.

In this table **controls** means the matched evaluation/controls.jsonl and
truth/controls.jsonl files. **Faults** and **probes** use the same pairing.
**Snapshots** are in truth/patients. The [dataset tests](../../tests/test_longitudinal.py)
and [independent offline checks](../../research/longitudinal.py) cover data
integrity. Live controls, availability timings and human outcomes require the
corresponding application or experiment.

| IDs | Component and chapter | Data, expected behavior and evaluation |
| --- | --- | --- |
| 1–2 | M3 case and purpose | Controls approved/rejected supply request, case and purpose. Exercise missing reason and idempotency in case lifecycle tests. Count valid initiations and unauthorized grants. |
| 3–4 | M2 authentication | Controls failed_login supplies four failures. Strong caller authentication and step-up need separate OIDC tests. The pilot ID pair cannot prove identity. |
| 5–6 | M2 HPR and HFR | registry tables and exchange projections, affiliation period and simulation eligibility. Check all joins and denial of invalid standing separately. |
| 7–9 | M3 RBAC, ABAC and least privilege | Controls wrong_site, wrong_patient and scope. Measure unauthorized field count. Role and facility IDs are local simulation data. |
| 10–11 | M3 approval and fallback | Controls approved, rejected, self_approval, expired_approval, fallback and abuse. Verify independent decisions, narrow scope and review completion. |
| 12–14 | M3 scoped short-lived signed grant | Controls scope, expired and presented claims. No signed tokens provided. Use emergency access tests for signature and timing decisions. |
| 15–16 | M3 JWKS and key rotation | Use the repository OIDC and emergency access tests with transient test keys. Unknown and retired key behavior require separate measurements. |
| 17–19 | M3 replay, bindings and revocation | Controls replay, wrong_patient, wrong_site, wrong_case, wrong_audience and revoked. Measure denials and zero late disclosures. |
| 20 | M2 ABHA aliases | patients.csv and abha.json joined through the exact synthetic number. Count collisions and mapping completeness. |
| 21–24 | M2 identity, confidence, biometric study and ambiguity | Probes include mismatch, wrong finger, synthetic near tie, noisy, partial, unenrolled and forced errors. Require abstention and separate corroboration. No calibrated clinical identity probability or sensor error estimate. |
| 25–27 | M1/M4 discovery and federation | care_contexts.json, per-HIP inventory and provider_documents. Measure exact route membership, multiple visits, isolation and retained evidence on outage. |
| 28 | M1/M5 R4 | validation.json and profiles/outcomes.json. Report R4, profile, terminology and semantic findings separately. |
| 29 | M1 Synthea | Existing patient_generation.synthea and test_synthea_import remain the native-export lane. This cohort exercises the compatible V3 scenario transformation. |
| 30–31 | M1 fragmentation and noise | Two providers per patient and the fault overlay plan. Compare counts, labels, context digests and rejection outcomes. |
| 32–36 | M4 fan-out, progressive display, deadlines, breakers and partial results | Faults timeout, outage, network_duplicate, late and partial. Measure first critical evidence, completeness, retries and useful availability in federation experiments. |
| 37–38 | M3/M5 initial scope and escalation | Snapshot allergy_scope_ids and controls scope/expanded. Check leakage, approval and audit on expansion. |
| 39–40 | M5 validation and provenance | Five document faults, source-to-resource IDs and per-HIP hashes. Measure quarantine and fraction of displayed facts traceable. |
| 41 | M5 recency | Fault stale and source occurrence times. Use the fixed reference date, distinguish an unknown collection date from the review date. |
| 42–43 | M5 duplicates and conflicts | Faults identical, equivalent, allergy_conflict, dose_conflict, blood_conflict and late. Compare grouped pairs with oracle pairs for precision and recall. |
| 44–46 | M5 unknowns, summary and completeness | Faults negative, unknown and category_unavailable plus snapshots and V3 queries. Measure unsupported negatives, recall and explicit source states. |
| 47 | M7 rules | Controls volume, overrides, suspicious and failed_login. Count expected alerts separately from confirmed misconduct. |
| 48–49 | M7 trust and adaptive controls | Controls complaint, validated and corrected. Review evidence, correction and subsequent scrutiny need integration tests. |
| 50–51 | M7 optional model and hybrid comparison | Retain research/risk.py and its separate experimental splits. These challenge cases are intentionally selected, unsuitable for model training or prevalence estimates. |
| 52 | M7 security alerts | Controls abuse and suspicious. Measure reviewer alert delay in the application. |
| 53–54 | M6 AuditEvent and Provenance | Preserve audit/fhir.py exports and audit tests. Clinical source pointers support lineage. Do not manufacture runtime audit resources in consultation documents. |
| 55–57 | M6 append-only chain and signed checkpoints | Controls audit_edit and rollback. Exercise mutation detection on a disposable audit copy, measure coverage against retained checkpoints. |
| 58 | M6 optional ledger | Deferred. Keep independent checkpoint comparison as the baseline. |
| 59–60 | M6 notification and institutional review | Controls complaint, deferred_notice, validated and corrected. Check notification uniqueness, deferral and independent outcomes. |
| 61–62 | M9 chaos and negative testing | Faults include a 20-second delay, outage and invalid owner. Use control claim mismatches for local defensive tests. Count safe partial outcomes and rejected requests. |
| 63 | M8/M9 interface and deployment | Two namesakes, sparse histories, partial evidence, multiple sites and repeat visits support future task and latency trials. PostgreSQL round trip checks import compatibility only. |
