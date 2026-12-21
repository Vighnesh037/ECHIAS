# ECHIAS synthetic prototype evaluation

The integrated path starts with identity corroboration, opens a pending case, obtains independent approval, and retrieves only the authorized evidence categories. The dashboard can show evidence as providers respond. The accountability and facility review APIs remain covered by regression tests. The [archived Phase 2 matrix](archive/phase2-capabilities.md) records the earlier scope.

## Nine modules

| Module | Working surface | How to verify it |
| --- | --- | --- |
| 1 · Providers and fixtures | Four bundled HIPs, configurable native topology, reproducible patient generation, sparse links and fault overlays | [Provider setup](providers.md) · [FHIR validation](clinical-validation.md) |
| 2 · Identity | Identifier and birth date, synthetic fingerprint search, corroborated case handoff and ambiguity handling | [Dashboard walkthrough and image study](fingerprint-research.md) |
| 3 · Authorization | Independent decisions, scoped emergency tokens, expiry, replay checks, revocation and reviewed emergency fallback | [Authorization comparison](../evaluation/results/authorization.json) |
| 4 · Federation | Scoped requests, concurrent providers and progressive evidence with per-source status | [Retrieval trials](../evaluation/results/federation.json) |
| 5 · Clinical evidence | Source attribution, record freshness, duplicate grouping, conflicts and distinct missing-data states | [Clinical comparison](../evaluation/results/clinical.json) |
| 6 · Audit and patient accountability | Verifiable case and discovery histories, separately signed checkpoints, outage recovery, patient notices and concern review | [Audit operator commands](operations.md#audit-checkpoints) |
| 7 · Facility review | Audited observations, facility-scoped reviewer queues and reasoned decisions that can be overturned | [Review workflow](operations.md#risk-monitoring-and-review) · [Risk comparison](../evaluation/results/risk.json) |
| 8 · Dashboard and deployment | Requester and approval workflow, Compose startup and protected metrics | [Deployment smoke test](platform.md) · [Scripted interface checks](../evaluation/results/dashboard.json) |
| 9 · Evaluation | An isolated full-suite launcher and repeatable comparisons with aggregate results and redacted retrieval trials | [Experiment code](../evaluation/) |

## Identity and authorization

With 100 enrolled procedural ridge patterns and 100 held-out trials per metric, 90 enrolled searches returned the correct unique candidate. Twenty unenrolled probes reached candidate distance. One of 100 wrong-identity verifications matched. Across 200 simulated encounters at this gallery size, adding fingerprint support increased correct links from 27 to 70 with zero observed wrong links. The five-identity gallery produced two wrong links. The online demo uses generated vectors, and recognition from a physical scanner has not been measured. [Image study and limitations](fingerprint-research.md)

The real authorization API produced the expected decision and token outcome in 25 of 25 fixture runs. It issued zero tokens in the 15 policy-ineligible cases. Five eligible fallbacks activated and all five received independent review. A hypothetical policy that granted every requester would also have granted those 15 ineligible requests. Median API time was 16 ms for an independent approval and 53 ms for subsequent token issuance. These timings exclude the time a person needs to decide. [Authorization results](../evaluation/results/authorization.json)

## Time to first visible evidence

The federation command writes the report and exits with a failure if any trial lacks visible allergy evidence, expected provider outcomes or audit coverage. P1 has allergy evidence at HIP-1 and HIP-2. During the HIP-2 outage, HIP-1 must still supply evidence and the other two providers must respond successfully.

Each arm used the same synthetic P1 allergy request, four live HTTP providers, five batches and three concurrent cases per batch. The measured interval starts at the authorized retrieval request and ends when a nonempty approved category reaches the client. Case creation, approval and token issuance have separate timings. The sequential service allowed one active provider request across concurrent cases. The other two allowed four. Arm order was randomized within batches.

| Provider condition | Sequential median | Parallel wait-for-all median | Progressive median | Answering providers |
| --- | ---: | ---: | ---: | ---: |
| All healthy, no extra delay | 1,599 ms | 1,703 ms | 1,723 ms | 4 of 4 |
| Added delays of 20, 220, 100 and 160 ms | 2,673 ms | 1,847 ms | 1,833 ms | 4 of 4 |
| Same delays, HIP-2 offline | 1,968 ms | 1,528 ms | 1,397 ms | 3 of 4 |

All 135 retrievals returned evidence and had a matching start, finish and provider outcome in a verified case audit chain. The paired-batch estimate for progressive delivery versus parallel wait-for-all was a 212 ms saving during the outage, with a bootstrap 95% interval of 79–329 ms. The corresponding intervals crossed zero in both other conditions. Five loopback batches give limited precision. The experiment measures first visible evidence, and clinical sufficiency still requires human judgment. [Trials, percentiles and paired estimates](../evaluation/results/federation.json)

### Eight concurrent cases

Run `python -m evaluation.federation --batches 2 --concurrency 8 --seed 42` to repeat this load test. Each run used 144 authorized requests across three delivery modes and three provider conditions. At revision `bda5901`, 120 requests returned visible allergy evidence and 111 matched all expected provider outcomes. After reusing the validated signing key and the scoped clients' TLS trust context, all 144 returned evidence and matched their expected outcomes. Both runs verified 144 audit histories.

| Progressive retrieval | Earlier cases with evidence | Earlier median | Updated cases with evidence | Updated median |
| --- | ---: | ---: | ---: | ---: |
| Healthy | 16/16 | 3,841 ms | 16/16 | 402 ms |
| Staggered | 13/16 | 3,883 ms | 16/16 | 596 ms |
| HIP-2 offline | 16/16 | 4,861 ms | 16/16 | 493 ms |

Medians count only requests that returned evidence. These two loopback batches per condition describe one Windows host. Host load can affect both timing and how many providers answer within the five-second deadline.

## Clinical safety, audit and review burden

The latest-document comparator retained one provider document per category, interpreted empty as absence and used the same conflict logic on the retained evidence. It found two of four labelled conflicts and zero of eight cross-source duplicate groups. It made an unsupported absence assertion in each of four missing-evidence scenarios. The evidence-state pipeline found all four conflicts and eight duplicate groups, with zero such assertions. Across the five labelled patients the scoped response contained 26 evidence records from 122 raw FHIR entries. This counts records, not bytes or clinical value. [Clinical results](../evaluation/results/clinical.json)

Audit tests compare ordinary reading of a mutable event log, per-case chain verification and independently retained signed checkpoints. After each of four simulated history changes, the remaining rows were still readable and the local chains still verified. External checkpoint verification detected all four changes. The tests cover tail loss, whole-case loss, altered history and changed order across cases. Separate discovery checkpoint tests cover rollback of fingerprint-search history. The latest externally retained sequence determines rollback coverage. [Case and discovery checkpoint tests](../tests/test_audit_checkpoints.py)

The statistical risk study generated training, development and test shifts independently. Its five count features represented denials, fallback, case openings, scope requests and fingerprint searches in their respective rule windows. It sampled workload and ground truth before generating counts. The logistic model fitted the training data, and development F1 set the operating thresholds. The held-out set contained 176 positive labels across 1,000 shifts.

| Offline arm | Precision | Recall | Average precision | Flagged shifts |
| --- | ---: | ---: | ---: | ---: |
| Five count rules | 61.2% | 65.3% | 0.461 | 188 |
| Logistic model | 75.8% | 69.3% | 0.810 | 161 |
| Rules or model | 60.5% | 76.7% | 0.591 | 223 |

The count rules flagged 27.75% of benign busy shifts and 1.68% of benign ordinary shifts. A higher count can reflect legitimate workload. The synthetic model stays offline. The separate duty-window and cross-facility rules have API regression coverage and were outside this five-feature statistical comparison. Only independent facility reviewers can record or overturn a disposition. These results do not measure misconduct prevalence in a real institution. [Risk study results](../evaluation/results/risk.json)

## Dashboard checks and remaining validation

Ten scripted Streamlit sessions presented the P4 allergy disagreement with one provider unavailable and a fixed date that made the records stale. All 50 checks passed for the conflict warning, missing provider, older evidence, both source citations and refusal to submit an empty expansion request. Median time for two scripted renders was 253 ms, with p95 of 983 ms. [Scripted results](../evaluation/results/dashboard.json)

Two isolated headless Chrome sessions exercised a P5 identifier request against the Compose stack. The reviewer selected the pending request, submitted an empty decision to verify rejection, and approved the case with a justification. The requester refreshed the status, retrieved records from both linked providers, revoked access and signed out. Both sessions cleared their case IDs. The requester form also cleared the identifier, birth date and reason. A keyboard check reached the approver credential after tab selection. The signed-out form fit a 1,440-pixel desktop viewport and a 390-pixel emulated phone viewport without horizontal scrolling. Human recognition time, assistive technology access and decision error rates still require participant evaluation.

The Compose smoke test corroborated a fingerprint candidate by birth date, opened the pending case, verified the pre-approval refusal, and retrieved approved evidence from all four providers. A separate native integration test used HIP-12 as the only linked provider for a patient. [Deployment smoke test](platform.md) · [Native topology tests](../tests/test_native_topology.py)

The offline HL7 validator returned zero errors and 3,770 warnings on the 332-document cohort of 105 synthetic patients. Generating resource narratives resolved 3,265 warnings. The remaining checks concern reference narratives, missing observation performers and terminology. Remote terminology validation, institutional deployment, sensor performance and real clinical use remain unverified. [FHIR validation scope](clinical-validation.md) · [Validator results](../evaluation/results/fhir-validation.json)

## Reproduce

Install the repository requirements in a Python virtual environment. The regression launcher and timing comparison start their own API and HIP processes on dynamically allocated loopback ports with temporary SQLite state. The dashboard can keep running while the tests exercise their own providers.

The cleanup run passed 337 tests in 219 seconds with one Starlette test-client deprecation warning. The earlier run at `742b337` passed 345 tests. We removed placeholder checks and tests for retired portal workflows. A new test verifies that retired dashboard links clear the session without requesting data.

```shell
python -m evaluation.check
python -m evaluation.fingerprints --images --seed 42 --trials 100 --gallery-sizes 5 100 500 1000 --no-timing
python -m evaluation.authorization --samples 5
python -m evaluation.federation --batches 5 --concurrency 3 --seed 42
python -m evaluation.clinical
python -m evaluation.risk --seed 42
python -m evaluation.dashboard --repetitions 10
```

Each comparison accepts `--output PATH` for a fresh JSON report. Timing measurements vary with host load. The stored federation measurements used Python 3.12.6 on Windows AMD64.
