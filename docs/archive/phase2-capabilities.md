# Archived Phase 2 capability matrix

This matrix describes the earlier prototype at `705de25`. The 63-capability plan is on hold. Source links follow the current repository layout.

The 20 November 2026 fingerprint-integrated architecture (v3, section 18) supplies the [nine module assignments](../evaluation.md#nine-modules). The 17 December 2026 Phase 2 handbook (v1.0, Appendix A) supplies the test IDs and chapters. Both retain the same 63 capability names. Chapter numbers and module numbers use different numbering systems.

**Read a row** by opening the capability name for the implementation or the ID for its test file. Each ID link has a title containing the full pytest selector, also visible in the Markdown source. The test is a representative check. Linked reports provide the recorded measurements.

- **Covered** means the synthetic behavior has a test or recorded experiment. Differences from the handbook's proposed fixtures and HTTP responses are shown inline.
- **Partial** identifies a missing check, implementation or measurement. Its linked test covers only the existing behavior.
- **Deferred** records the rationale for leaving an optional experiment open.

This review started from `98a8aa0` on 20 December 2026. The [Phase 2 decisions](phase-2.md) record how the handbook applies to the existing implementation. Release review is pending for every row. Preserve the tested commit SHA, run date, result, fixture or seed, redacted log or report and reviewer decision for each ID before sign-off.

**Step 1 verification on 21 December 2026** · Code revision `742b337` · [Isolated regression suite](../../evaluation/check.py) passed 345 tests with one Starlette deprecation warning. The [Compose smoke test](../../deployment/smoke.py) checked P1 against four HIPs, including retry-safe closure. The [dashboard evaluation](../../evaluation/dashboard.py) passed 50 checks over ten scripted sessions. A separate Chrome session selected an approved P5 case, retrieved evidence from both linked HIPs, closed the case and signed out. Earlier experiment reports retain their original cohorts and results.

**Fingerprint scope.** November ADR-001 keeps T23 mandatory. The dashboard uses generated vectors and the offline study uses procedural images. The [five-person gallery](../../evaluation/results/fingerprints.json) yielded two wrong links in 200 simulated encounters. Independent corroboration and authorization remain required. Live detection with an IoT scanner is the final deferred hardware step, separate from the synthetic study. This prototype accepts synthetic inputs only.

**Coverage across 63 capabilities** · 45 covered · 17 partial · 1 deferred

## Case initiation, authentication and authorization

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [01 / T01](../../tests/test_case_lifecycle.py "tests/test_case_lifecycle.py::test_case_opening_retries_share_one_case") | [Emergency case initiation](../../emergency_cases.py) | M3 | 7 | Covered | A corroborated patient gets a pending case ID and one `case_created` event. Concurrent requests with the same idempotency key share one case. A changed request with that key returns 409. |
| [02 / T02](../../tests/test_case_lifecycle.py "tests/test_case_lifecycle.py::test_reason_is_required") | [Emergency reason/purpose capture](../../emergency_cases.py) | M3 | 7 | Covered | Missing or blank justification returns 422 without creating a case or grant. The API fixes the purpose to emergency care. |
| [03 / T03](../../tests/test_clinician_auth.py "tests/test_clinician_auth.py::test_lookup_requires_clinician_credentials") | [Strong clinician authentication](../../clinician_auth.py) | M2 | 4 | Covered | Missing and invalid credentials return 401. [OIDC tests](../../tests/test_oidc_auth.py) check the issuer, audience and registered subject. Demo credentials are synthetic. |
| [04 / T04](../../tests/test_oidc_auth.py "tests/test_oidc_auth.py::test_oidc_requires_recent_mfa") | [MFA/step-up authentication](../../oidc/auth.py) | M2 | 4 | Partial | OIDC challenges missing or stale MFA with 401. The handbook proposes a separate step-up action and 403 for insufficient assurance. |
| [05 / T05](../../tests/test_staff_registry.py "tests/test_staff_registry.py::test_inactive_staff_denied") | [Healthcare-professional verification](../../staff_registry.py) | M2 | 4 | Covered | A suspended or expired professional receives 403. The operator sets the registry status. |
| [06 / T06](../../tests/test_staff_registry.py "tests/test_staff_registry.py::test_inactive_facility_denied") | [Health-facility verification](../../staff_registry.py) | M2 | 4 | Covered | A facility marked suspended or expired blocks its clinician with 403. |
| [07 / T07](../../tests/test_case_lifecycle.py "tests/test_case_lifecycle.py::test_patient_cannot_approve") | [RBAC](../../clinician_auth.py) | M3 | 8 | Covered | A patient attempting approval receives 403. The case stays pending and the requester cannot obtain a grant. |
| [08 / T08](../../tests/test_risk_review.py "tests/test_risk_review.py::test_facility_mismatch_alert_retains_no_foreign_case_or_facility_reference") | [ABAC](../../emergency_cases.py) | M3 | 8 | Covered | A foreign facility receives the same 404 as for an unknown case. The handbook proposes 403. The identical response hides case existence. |
| [09 / T09](../../tests/test_emergency_cases.py "tests/test_emergency_cases.py::test_case_requires_corroborated_identity_and_allowed_categories") | [Least privilege/deny by default](../../emergency_cases.py) | M3 | 8 | Covered | Unknown categories fail request validation with 422. The [HIP](../../tests/test_provider_scope.py) rejects malformed grants with 401. Appendix A proposes 403. |
| [10 / T10](../../tests/test_emergency_cases.py "tests/test_emergency_cases.py::test_independent_approval_and_retry") | [Dual-control authorization](../../emergency_cases.py) | M3 | 7 | Covered | Self-approval returns 403. An independent decision can be retried, and a conflicting retry returns 409. |
| [11 / T11](../../tests/test_emergency_fallback.py "tests/test_emergency_fallback.py::test_requires_time_critical_reason_and_strictly_smaller_permitted_scope") | [Safe emergency fallback](../../emergency_cases.py) | M3 | 7 | Partial | A recorded outage, urgency, narrower scope and review are required. [Five fallbacks](../../evaluation/results/authorization.json) received review. A separate fallback step-up is open. |

## Emergency override tokens

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [12 / T12](../../tests/test_scope_escalation.py "tests/test_scope_escalation.py::test_additional_scope_requires_its_own_independent_approval") | [Scoped EOT](../../emergency_cases.py) | M3 | 8 | Covered | A token from the original case cannot retrieve the expanded scope. The API returns 403. |
| [13 / T13](../../tests/test_emergency_access.py "tests/test_emergency_access.py::test_token_revocation_reissue_expiry_and_rotation") | [Short token lifetime](../../emergency_tokens.py) | M3 | 8 | Covered | Emergency override tokens last at most 120 seconds and HIP grants at most 30. Expired tokens return 401. Appendix A proposes 403. |
| [14 / T14](../../tests/test_emergency_access.py "tests/test_emergency_access.py::test_token_revocation_reissue_expiry_and_rotation") | [Signed JWT/JWS token](../../emergency_tokens.py) | M3 | 8 | Covered | The RS256 verifier rejects a changed signature and a signed token with an incorrect audience. |
| [15 / T15](../../tests/test_oidc_auth.py "tests/test_oidc_auth.py::test_oidc_rejects_wrong_token_context") | [JWKS verification](../../emergency_tokens.py) | M3 | 8 | Partial | OIDC rejects an unknown key. The [EOT test](../../tests/test_emergency_access.py) verifies a published key. Add an unknown-key case for the EOT verifier. |
| [16 / T16](../../tests/test_emergency_access.py "tests/test_emergency_access.py::test_token_revocation_reissue_expiry_and_rotation") | [Key rotation/key IDs](../../emergency_tokens.py) | M3 | 8 | Partial | Rotation publishes both key IDs during overlap. Verify rejection after retiring a key at the issuer and all HIPs. |
| [17 / T17](../../tests/test_provider_scope.py "tests/test_provider_scope.py::test_one_grant_across_competing_hip_processes_and_restart") | [Replay resistance/jti](../../providers/replay.py) | M3 | 8 | Covered | Two HIP processes on one host compete for a grant. One returns 200 and one returns 409. Replay after restart returns 409. |
| [18 / T18](../../tests/test_case_lifecycle.py "tests/test_case_lifecycle.py::test_version_and_grant_binding") | [Context/token binding](../../emergency_cases.py) | M3 | 8 | Covered | A changed grant ID, case revision or policy version fails before provider calls. Both token types carry the same grant binding. [HIP tests](../../tests/test_provider_scope.py) cover patient, document and audience. |
| [19 / T19](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_revocation_after_first_snapshot_blocks_late_disclosure") | [Revocation/kill switch](../../emergency_cases.py) | M3 | 8 | Covered | Revocation stops late streamed disclosures. [Routine closure](../../tests/test_case_lifecycle.py) also blocks in-flight disclosure, new grants and approval of pending scope expansions. |

## Patient identification

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [20 / T20](../../tests/test_identity.py "tests/test_identity.py::test_synthetic_identity_lookup") | [Synthetic ABHA/ABHA Address mapping](../../identity.py) | M2 | 5 | Partial | Formatted and compact numeric identifiers resolve to P5. Synthetic address aliases and UUID mapping remain open. |
| [21 / T21](../../tests/test_identity.py "tests/test_identity.py::test_synthetic_identity_lookup") | [Multi-signal patient identification](../../identity.py) | M2 | 5 | Covered | A conflicting birth date yields no candidate. [Fingerprint handoff](../../tests/test_fingerprint_handoff.py) also requires independent corroboration. |
| [22 / T22](../../tests/test_fingerprint_matching.py "tests/test_fingerprint_matching.py::test_search_abstains_for_close_candidates") | [Identity confidence score](../../fingerprints/matching.py) | M2 | 5 | Partial | The matcher uses distance and a tie margin. The identity response lacks a calibrated score and margin across signals. |
| [23 / T23](../../tests/test_fingerprint_images.py "tests/test_fingerprint_images.py::test_image_study_keeps_partitions_separate_and_accounts_for_unknowns") | [Synthetic biometric experiment](../../fingerprints/images.py) | M2 / M1 / M9 | 5 | Partial | Required [image study](../fingerprint-research.md) and [vector tests](../../tests/test_fingerprint_matching.py) cover search and verification. Report false negative identification separately from verification failures. |
| [24 / T24](../../tests/test_fingerprint_api.py "tests/test_fingerprint_api.py::test_ambiguous_probe_cannot_be_promoted_by_verification") | [Ambiguous-match safety](../../fingerprints/api.py) | M2 | 5 | Covered | A near tie cannot become a verified patient. Unreliable probes cannot produce a case handoff. |

## Provider discovery and synthetic data

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [25 / T25](../../tests/test_discovery_routing.py "tests/test_discovery_routing.py::test_p5_outbound_requests_match_directory") | [Care-context/provider discovery](../../main.py) | M4 | 3 | Covered | The P5 directory routes requests only to HIP-1 and HIP-3. This sparse fixture uses two links. Appendix A proposes three. |
| [26 / T26](../../tests/test_testbed.py "tests/test_testbed.py::test_sparse_patient_is_only_held_by_linked_providers") | [Federated architecture](../../compose.yaml) | M1 / M4 | 6 | Covered | Each HIP serves its own documents. The [API mount](../platform.md) holds the routing and patient registry separately from clinical bundles. |
| [27 / T27](../../tests/test_federated_integration.py "tests/test_federated_integration.py::test_hip1_outage_preserves_hip2_data") | [Multiple independent synthetic HIPs](../../providers/app.py) | M1 / M4 | 6 | Covered | One offline HIP leaves three answering. The [four-HIP trials](../../evaluation/results/federation.json) include a HIP-2 outage. |
| [28 / T28](../../tests/test_dataset_validation.py "tests/test_dataset_validation.py::test_reference_consultation_requires_each_declared_profile") | [FHIR R4 interoperability](../../clinical/validate_dataset.py) | M1 / M4 | 6 | Partial | [Offline R4 validation](../clinical-validation.md) found zero errors and 3,770 warnings in 332 documents. Separate published 6.5.0 checks from the 7.0.0 preview. |
| [29 / T29](../../tests/test_synthea_dataset.py "tests/test_synthea_dataset.py::test_generation_publishes_reproducible_isolated_cohorts") | [Synthea generation](../../patient_generation/synthea.py) | M1 / M4 | 6 | Covered | Rebuilding a fixed export with the same seed reproduces the manifest. The [expanded cohort](../clinical-validation.md) used seed 4273 for 100 generated patients. |
| [30 / T30](../../tests/test_synthea_import.py "tests/test_synthea_import.py::test_import_produces_independent_projectable_documents") | [Controlled fragmentation](../../patient_generation/synthea_import.py) | M1 / M4 | 6 | Covered | Split records project into four HIP documents with distinct patient IDs and preserved panel links. |
| [31 / T31](../../tests/test_dataset_faults.py "tests/test_dataset_faults.py::test_fault_overlay_is_deterministic_and_keeps_canonical_bundles") | [Noise/duplicate/conflict/stale/missing/malformed injection](../../patient_generation/faults.py) | M1 / M4 | 6 | Covered | A deterministic overlay records 12 labelled scenarios, including stale, conflicting, duplicate, missing and wrong-patient evidence. Originals remain unchanged. |

## Retrieval and availability

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [32 / T32](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_provider_concurrency_limit_is_shared_by_parallel_lookups") | [Parallel retrieval](../../main.py) | M4 | 9 | Covered | Concurrent cases share a provider concurrency limit. A delayed HIP leaves other tasks free to return evidence. |
| [33 / T33](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_progress_emits_early_and_preserves_delayed_contradictory_evidence") | [Progressive rendering](../../main.py) | M4 | 9 | Covered | The first fact reaches the stream before HIP-2 responds. The late response adds a disagreement to the [dashboard](../../ui/emergency.py). |
| [34 / T34](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_one_connect_retry_and_aggregate_deadline") | [Timeout budgets](../../main.py) | M4 | 9 | Covered | A slow call is cancelled and marked `timeout`. Defaults allow four seconds per HIP including retries and five seconds overall. |
| [35 / T35](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_circuit_open_skips_failed_provider_until_recovery") | [Circuit breakers/retry discipline](../../federation_policy.py) | M4 | 9 | Covered | Two failures open the affected circuit. Recovery admits a probe. T34 checks a single connection retry. |
| [36 / T36](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_stream_preserves_usable_source_when_other_providers_fail") | [Partial-failure semantics](../../main.py) | M4 | 9 | Covered | The stream keeps a usable allergy result when the other sources are invalid, unavailable or late. The result is partial. |

## Disclosure and clinical evidence

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [37 / T37](../../tests/test_provider_scope.py "tests/test_provider_scope.py::test_hip_returns_only_scoped_evidence_and_consumes_grant") | [Minimum-necessary initial disclosure](../../providers/app.py) | M5 | 9 | Covered | An allergy grant returns only scoped allergy evidence. Raw records and unrelated categories are absent. |
| [38 / T38](../../tests/test_scope_escalation.py "tests/test_scope_escalation.py::test_additional_scope_requires_its_own_independent_approval") | [Progressive scope escalation](../../emergency_cases.py) | M5 | 7 | Covered | A broader request needs independent approval on a linked child case. The parent retains its original scope. |
| [39 / T39](../../tests/test_evidence_projection.py "tests/test_evidence_projection.py::test_mismatched_resource_is_quarantined_without_exposing_unapproved_evidence") | [FHIR validation/normalization](../../clinical/evidence.py) | M5 | 9 | Covered | The HIP quarantines mismatched and unlinked resources. [Projection tests](../../tests/test_evidence_projection.py) also exercise malformed documents and unit normalization. |
| [40 / T40](../../tests/test_evidence_projection.py "tests/test_evidence_projection.py::test_dose_and_provenance_preserve_only_safe_fields") | [Provenance preservation](../../clinical/summary.py) | M5 | 9 | Covered | Projected facts keep source IDs, versions and dates when available. [Grouping](../../tests/test_clinical_summary.py) preserves separate citations. |
| [41 / T41](../../tests/test_evidence_projection.py "tests/test_evidence_projection.py::test_stale_findings_are_retained_and_unknown_future_findings_quarantined") | [Recency/staleness indicators](../../clinical/evidence.py) | M5 | 9 | Covered | An old observation keeps its date and stale flag. A future observation is quarantined. |
| [42 / T42](../../tests/test_clinical_summary.py "tests/test_clinical_summary.py::test_duplicate_groups_keep_distinct_provenance") | [True-duplicate detection](../../clinical/summary.py) | M5 | 9 | Covered | Equal claims retain both citations. The [comparison](../../evaluation/results/clinical.json) records eight correct duplicate groups, with disagreements kept distinct. |
| [43 / T43](../../tests/test_clinical_summary.py "tests/test_clinical_summary.py::test_fixture_alerts_include_both_source_records") | [Conflict detection/preservation](../../clinical/summary.py) | M5 | 9 | Covered | P4 retains both contradictory allergy reports. Medication dose and route disagreements retain their source references. |
| [44 / T44](../../tests/test_clinical_summary.py "tests/test_clinical_summary.py::test_pending_empty_offline_and_invalid_are_distinct") | [Safe missing-data semantics](../../clinical/summary.py) | M5 | 9 | Covered | Empty, pending, unavailable and invalid results remain distinct. [Four scenarios](../../evaluation/results/clinical.json) produced zero unsupported absence assertions. |
| [45 / T45](../../tests/test_clinical_summary.py "tests/test_clinical_summary.py::test_fixture_alerts_include_both_source_records") | [Critical emergency summary](../../clinical/summary.py) | M5 | 9 | Covered | The [summary comparison](../../evaluation/results/clinical.json) detected all four labelled critical cases. This measures fixture recall only. |
| [46 / T46](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_stream_preserves_usable_source_when_other_providers_fail") | [Source/completeness status](../../clinical/summary.py) | M5 | 9 | Covered | Each of four sources has a final status. The summary also counts outstanding responses and identifies empty sources. |

## Risk and review

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [47 / T47](../../tests/test_risk_review.py "tests/test_risk_review.py::test_fallback_and_volume_use_distinct_root_cases") | [Rule-based risk engine](../../risk/rules.py) | M7 | 10 | Covered | Two distinct fallback cases trigger `repeated_fallback`. The high-volume rule counts root cases separately. |
| [48 / T48](../../tests/test_risk_review.py "tests/test_risk_review.py::test_denials_review_retry_correction_and_authorized_access") | [Requester/doctor trust history](../../risk/history.py) | M7 | 10 | Partial | An alert retains versioned decisions and corrections. A governed, versioned trust history per requester remains open. |
| [49 / T49](../../tests/test_risk_review.py "tests/test_risk_review.py::test_denials_review_retry_correction_and_authorized_access") | [Trust-aware adaptive controls](../../risk/api.py) | M7 | 10 | Partial | Reviewers can validate or overturn alerts. Extra scrutiny following confirmed misuse still needs a policy and regression test. |
| [50 / T50](../../tests/test_risk_review.py "tests/test_risk_review.py::test_labeled_follow_up_benchmark_counts_benign_alerts_and_missed_activity") | [ML anomaly experiment](../../evaluation/risk.py) | M7 | 10 | Covered | The optional [offline study](../../evaluation/results/risk.json) measured 75.8% precision and 69.3% recall on 1,000 held-out shifts. The linked test checks the rule baseline only. |
| [51 / T51](../../tests/test_risk_review.py "tests/test_risk_review.py::test_window_boundaries_suppression_and_repeatability") | [Hybrid risk decisioning](../../evaluation/risk.py) | M7 | 10 | Partial | [Rules or model](../../evaluation/results/risk.json) reached 76.7% recall offline. Runtime rules are independent of ML. A hybrid outage test remains open. |
| [52 / T52](../../tests/test_emergency_fallback.py "tests/test_emergency_fallback.py::test_repeated_activations_remain_reviewable_and_retries_do_not_raise_the_count") | [Real-time security alerts](../../risk/api.py) | M7 | 10 | Partial | Repeat activations appear in the review queue. Measure time from an individual fallback to an alert visible to a reviewer. |

## Audit and patient accountability

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [53 / T53](../../tests/test_audit_fhir.py "tests/test_audit_fhir.py::test_bundle_preserves_visible_events_and_links_each_projection_to_its_source") | [FHIR AuditEvent](../../audit/fhir.py) | M6 | 11 | Partial | An export maps visible case events to AuditEvent resources. Validate the exported collection against R4 separately from the clinical dataset. |
| [54 / T54](../../tests/test_audit_fhir.py "tests/test_audit_fhir.py::test_bundle_preserves_visible_events_and_links_each_projection_to_its_source") | [FHIR Provenance](../../audit/fhir.py) | M6 | 11 | Partial | Provenance targets each exported AuditEvent and references its source digest. Add the derived clinical summary and its source references. |
| [55 / T55](../../tests/test_audit_checkpoints.py "tests/test_audit_checkpoints.py::test_store_blocks_update_delete_and_replacement_of_audit_events") | [Append-only audit](../../emergency_store.py) | M6 | 11 | Covered | SQLite guards reject updates, deletes and replacements of existing audit events. T57 covers database-owner changes. |
| [56 / T56](../../tests/test_emergency_access.py "tests/test_emergency_access.py::test_revocation_during_retrieval_blocks_disclosure") | [Hash-chained audit integrity](../../emergency_store.py) | M6 | 11 | Covered | A changed event digest invalidates the chain. The API withholds unverified history. |
| [57 / T57](../../tests/test_audit_checkpoints.py "tests/test_audit_checkpoints.py::test_external_checkpoint_detects_database_rewrite_despite_intact_local_chains") | [Signed audit checkpoints](../../audit/checkpoint.py) | M6 | 11 | Covered | An external signed checkpoint detects tail deletion, whole-case loss, rewritten history and changed order up to the retained checkpoint. |
| [58 / T58](../../tests/test_audit_checkpoints.py "tests/test_audit_checkpoints.py::test_old_checkpoint_accepts_new_events_and_verification_needs_only_public_key") | [Optional ledger comparison](../../audit/checkpoint.py) | M6 | 11 | Deferred | The optional ledger would require independently operated nodes for a meaningful comparison. The linked test covers the current signed checkpoint baseline only. |
| [59 / T59](../../tests/test_case_lifecycle.py "tests/test_case_lifecycle.py::test_close_ends_access_and_preserves_review") | [Patient post-event notification](../../patients/history.py) | M6 | 11 | Partial | After successful disclosure, closing a case makes one notice eligible for safety review. Repeated closure and release keep a single notice. A delivery outbox and failure retries remain open. |
| [60 / T60](../../tests/test_patient_concerns.py "tests/test_patient_concerns.py::test_patient_concern_idempotence_isolation_and_review") | [Patient/institutional review](../../patients/concerns.py) | M6 | 11 | Covered | Concerns start pending. An independent reviewer records an outcome. Repeated submissions keep one ticket and leave clinical authority unchanged. |

## Evaluation and operations

| ID / Test | Capability | Module | Ch. | Coverage | Evidence and remaining work |
| --- | --- | --- | --- | --- | --- |
| [61 / T61](../../tests/test_federation_evaluation.py "tests/test_federation_evaluation.py::test_simulated_outage_requires_the_correct_provider") | [Chaos engineering](../../evaluation/federation.py) | M9 | 11 | Covered | [135 local retrievals](../../evaluation/results/federation.json) measured visible evidence and audit coverage across healthy, delayed and HIP-2 outage conditions. |
| [62 / T62](../../tests/test_progressive_federation.py "tests/test_progressive_federation.py::test_stream_authorization_and_token_replay") | [Attack/threat simulation](../../evaluation/authorization.py) | M9 | 11 | Partial | [Authorization trials](../../evaluation/results/authorization.json) issued zero tokens in 15 ineligible cases. Aggregate disclosure outcomes across all negative scenarios separately. |
| [63 / T63](../../tests/test_deployment.py "tests/test_deployment.py::test_metrics_limit_history_and_omit_request_contents") | [High-stress UX + observability/deployment envelope](../../deployment/smoke.py) | M8 / M9 | 11 | Partial | [Compose smoke checks](../platform.md), redacted metrics and [50 scripted checks](../../evaluation/results/dashboard.json) cover the demo. Human task times, errors and accessibility remain unmeasured. |

## Reproduce the evidence

From the repository root, activate the project environment and run the [isolated launcher](../../evaluation/check.py). The first command runs the full suite with temporary state and four local providers. The second selects T10.

```shell
python -m evaluation.check
python -m evaluation.check tests/test_emergency_cases.py::test_independent_approval_and_retry
```

Use the [experiment commands](../evaluation.md#reproduce), [FHIR validation procedure](../clinical-validation.md) and [Compose smoke test](../platform.md#verify-the-running-stack) for separate measurements. Keep archived experiment results associated with their original runs. The handbook's three-HIP latency target requires a matching experiment. The [four-HIP timing study](../evaluation.md#time-to-first-visible-evidence) measures time to visible evidence and does not establish clinical sufficiency.
