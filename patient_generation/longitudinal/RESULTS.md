# Offline dataset validation record, 25 December 2026

Base checkout dev2 at c301eccb6d2ab4274652f9a8df78698d47d5db89, plus the
uncommitted dataset changes. See [reproduction](README.md), [identity
contract](CONTRACT.md) and [capability coverage](TRACEABILITY.md). Large
outputs and local receipts live under the ignored .echias_datasets directory.
The cohorts overlap. Counts apply to each complete stage.

| Metric | A, existing pilot | B, intermediate | C, full |
| --- | ---: | ---: | ---: |
| Patients | 10 | 100 | 1,000 |
| Professionals registered | 10 | 100 | 100 |
| Distinct document authors | 10 | 18 | 18 |
| Facilities and HIPs | 3 | 10 | 10 |
| Affiliations | 10 | 147 | 147 |
| Enrolled index-finger vectors | 20 | 200 | 2,000 |
| Encounters and consultation documents | 50 | 500 | 5,000 |
| Source measurements | 224 | 1,393 | 13,023 |
| History updates, including orders | 126 | 616 | 5,631 |
| HL7 fatal/error | 0 | 0 | 0 |
| HL7 warning | 480 | 2,691 | 24,478 |
| HL7 informational | 456 | 4,506 | 44,441 |

## Evidence

* Verified all ten reference pins, selected OpenAPI fields, Postman coverage,
  34 utility operations, 12 examples, and both guide archives. Known upstream
  differences remain in 11 of 243 M1 examples, zero of 70 M4 examples.
  The generated M1/M4 projections passed the repository's selected schema
  checks. Geographic consistency is internal to the kit. No authoritative
  live location, professional standing or specialty code lookup occurred.
* Stage A reproduced the V3 export, matching inventory and historical
  validation report. A separate CLI run reproduced the same aggregate result.
  The isolated pilot application tests exercised approval before identification,
  rejection, wrong-site denial, namesakes and separate corroboration methods.
  One known independent PNG impression, sample 124 right index, is expected
  to abstain. Vector enrollments are separate from the PNG study.
* B and C passed structural, profile declaration, reference graph, owner,
  temporal, affiliation, identifier and deterministic regeneration checks.
  Stage B used a fresh run of the validator against the candidate byte stream
  and reused the resulting hash-matched receipt at publication. Stage C ran
  the validator as part of publication. The profile is outpatient consultation,
  not a generic declaration of conformity for other document types.
* HL7 CLI 7.0.1, R4 4.0.1, ndhm.in 6.5.0 and -tx n/a were used. Stage C warning
  groups include 12,247 offline terminology-service findings, 9,976 terminology
  warnings, 910 code-invalid warnings, 724 missing performer findings, 619
  missing observation times and two UCUM annotation differences. Inspect the
  actual outcomes before interpreting codes. Do not invent collection times
  or replace unknown performing sites with the reviewing hospital.
* Each stage C HIP owns 500 documents. Each patient has three visits at one
  provider and two at another. There are 43,199 FHIR entries and 18,654 source
  measurements and history items. These units differ because blood pressure
  panels contain two measurements and each document has administrative entries.
  The offline checker reconciled 5,000 time snapshots, 14 original queries,
  measurement units and values, evidence identifiers and selected clinical
  states. This is not clinical or population validation.
* The V2 planned rotation was retained alongside actual author assignment.
  C preserves 50 V3 authorships, uses 257 compatible primary assignments,
  reassigns 1,521 visits locally and uses 3,172 simulated remote assignments.
  The 47 extra role links model coverage beyond the 100 kit primary pairs.
  Only eight suitable primary-care or paediatric authors were used for new
  histories. Seven scripted courses and repeated visit schedules limit
  diversity. Do not infer staff behavior, case prevalence or capacity.
* The B and C exports each contain 20 independent fault scenarios, 11 synthetic
  probe challenges and 25 policy/control sequences. The matcher reproduced the
  expected challenge results. Five in-memory document mutations failed checks
  as intended. Transport failures and control events are fixtures for future
  application testing. The outcomes do not establish real-world security.
* Disposable PostgreSQL 17.12 databases accepted the original migrations and
  the projected registry and operations rows. All rows were compared after
  loading. No case events were inserted into the research import. The B/C
  catalogs use the existing PilotVisit shape without changing the strict A
  loader. No new provider services were deployed.

## Receipt locations and digests

| Stage | Local receipt | FHIR document inventory SHA-256 |
| --- | --- | --- |
| A | A-check.json | 40303732f385763e2712a1f387cdf8415d8567ebaa7e8d6aaf3b81b0a902ebbf |
| B | v4-B/validation.json | f121c5c3ea7bd8a76ef6937adde86c214edcc59ce4bcfaa4911c1e41cbb541b9 |
| C | v4-C/validation.json | 3f5ddbcab4ac24b2ad18df0efd0191d5499a368a91f36b4a7388606558307a89 |

The v4-B-projection.json and v4-C-projection.json reports hold independent
aggregate checks. The v4-regression.txt dataset and PostgreSQL run passed
130 tests with one Starlette test-client deprecation warning and no skips.
The separate `python -m research.check --tb=short` run passed 409 tests
in 134.43 seconds with the same warning and no skips. Its log is
v4-isolated-regression.txt. The runs overlap. Both independent --check
commands succeeded against the published B and C directories.
No external terminology server, production credentials, real biometric inputs
or actual clinical data were used.
