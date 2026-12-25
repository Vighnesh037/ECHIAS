# Reproducing the ECHIAS longitudinal study

Read the [inventory and crosswalk contract](CONTRACT.md) and
[capability map](TRACEABILITY.md) before using the data. The entire export is
synthetic. It provides offline study inputs and no access rights.

## Setup and Stage A

Use the repository root in PowerShell with Docker Desktop in Linux-container
mode, Java and a Python environment satisfying requirements.txt. The reference
run used Python 3.14.7 and Java 26.0.2.1. The repository recommends Python 3.12
and Java 21. Use a fresh environment if one is not already available.

```powershell
if (!(Test-Path .venv)) { python -m venv .venv }
$env:Path = "$PWD\.venv\Scripts;$env:Path"
$env:PYTHONUTF8 = '1'
python -m pip install -r requirements.txt
python standards/check.py --fetch
python standards/check.py
python -m government.registry
python -m patient_generation.pilot --cohort
docker pull postgres:17-alpine
```

The standards command restores missing pinned public reference files. Never
substitute a different release for a failed checksum. Install the
[HL7 validator 7.0.1](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/7.0.1)
under the existing ignored path. The first validation needs FHIR dependency
downloads. These commands never send clinical documents to a terminology server.

```powershell
$dir = '.echias_datasets'
[IO.Directory]::CreateDirectory((Join-Path $PWD $dir)) | Out-Null
$jar = "$dir/validator_cli-7.0.1.jar"
if (!(Test-Path $jar)) {
  curl.exe -fL https://github.com/hapifhir/org.hl7.fhir.core/releases/download/7.0.1/validator_cli.jar -o $jar
}
if ((Get-FileHash $jar).Hash -ne '1178b6a3a3fe98d9cd9545cadee505274967332466001d857e4d8bed7138a5bc') { throw 'Validator pin mismatch' }
python -m patient_generation.pilot --cohort --hl7
python -m database.setup --pilot
python -m pytest -q -p no:cacheprovider tests/test_longitudinal.py tests/test_registry_pilot.py tests/test_pilot_scanner.py tests/test_pilot_providers.py tests/test_pilot_consultations.py tests/test_clinical_cohort.py tests/test_synthea_import.py tests/test_synthea_dataset.py tests/test_patient_generation.py tests/test_dataset_faults.py tests/test_dataset_validation.py tests/test_dataset_runtime.py tests/test_fingerprint_matching.py tests/test_fingerprint_images.py tests/test_clinical_summary.py tests/test_evidence_projection.py standards/test_references.py tests/pilot_postgres.py --tb=short
```

Pilot setup retains its own local volume and private enrollment. The integration
tests create synthetic cases and events in that test project. Run only with
the isolated test pilot. Keep the original pilot, foundation and legacy stores
separate. Inspect exit status after each command and stop if a gate fails.
Do not run Stage B until Stage A passes. The builder also rechecks the pinned
V3 inputs and validated document inventory via providers.pilot.load_pilot.

## Stages B and C

Choose new siblings under the ignored directory. Each --out requires a fresh
path. Protect the whole working directory like a test environment. These are
local test vectors stored in plaintext. Never publish, deploy or mount the
whole export. Plan for the validator's 2 GB Java heap and temporary files.

```powershell
$b = '.echias_datasets/v4-B'
$c = '.echias_datasets/v4-C'
python -m patient_generation.longitudinal --stage B --out $b
python -m patient_generation.longitudinal --stage B --check $b
python -m research.longitudinal "$b/dataset"
# After all B checks pass
python -m patient_generation.longitudinal --stage C --previous $b --out $c
python -m patient_generation.longitudinal --stage C --check $c
python -m research.longitudinal "$c/dataset"
```

The check commands are read-only. To keep a separate aggregate research
receipt add --report NEW_FILENAME to the research command. For a new run on
the same document bytes, a locally trusted prior profiles directory may be
passed as --reuse-profiles PATH. This rechecks the input inventory, pinned
versions, outcome digest, issue counts and fatal/error status. It does not
run Java again. Omit this option to perform a fresh validation. Neither local
hashes nor receipts protect against replacement of all files by an administrator.

Generation stages files in a new temporary directory and publishes only after
checks succeed. A valid C export must retain every B source, patient answer key
and FHIR document byte-for-byte. Both stages include all 100 professionals and
10 sites. Stage B takes the ten original patients and nine additional patients
per home district using seed 42. Stage C uses every V2 patient. The count at C
includes the B patients and the original pilot. Never add the stage counts.

## Where to look

| Relative to the selected output | Content and intended reader |
| --- | --- |
| validation.json | Gate results, input inventory, tool versions and Python generator hashes |
| profiles/ | Offline HL7 OperationOutcomes and summary for this inventory |
| dataset/manifest.json | Every exported data file digest, scope, versions and distributions |
| dataset/registry/ | V2 crosswalks and schema-checked M1/M4 payload projections |
| dataset/biometrics/ | Enrollment JSONL keyed by local patient and finger |
| dataset/encounters.csv | Planned and actual authors, role, basis, event times, FHIR UUIDs and inventory columns |
| dataset/care_contexts.json | Routing metadata only. Filter by availability before disclosure |
| dataset/providers/hipN/ | One provider's private inventory and document files under data/ |
| dataset/source/ | Original pilot cases or seeded V4 histories retained for offline inspection |
| dataset/evaluation/ | Separate probe inputs, fault overlays and security/control event sequences |
| dataset/truth/ | Source-derived answer keys, original V3 queries and expected outcomes |

The registry CSVs, projected profiles and encounter rows supply seed material
for database.pilot.project_rows. The isolated PostgreSQL check applies the
current migrations to two empty databases in one disposable PostgreSQL 17
container, loads the seed and reads the rows back. No application passwords,
grant keys, live cases, review outcomes, trust updates or audit trails are
seeded. The rehearsal compares routing metadata with provider files. It does
not enable login or deploy the large cohort. The exact V3 loader continues to
reject other inventories. Keep the P-series one-document-per-HIP API separate.
No runtime extraction or authorization paths were changed.

## Interpretation and limits

* Seven deliberately small courses cover child health, prevention, injury,
  asthma, hypertension, diabetes and iron deficiency. The ten richer V3
  histories remain unchanged. Case mix, observation ranges and schedule are
  experimental inputs. They are not estimates of prevalence or medical advice.
  The pinned V2 visit dates and demographics control generation. No Synthea
  transaction records were joined by name or reassigned to another identity.
* Secondary outpatient coverage is a local simulation across sites. Primary
  doctors are preferred where appropriate. Local staff may record observations
  for a remote consultation. The department in the encounter crosswalk is the
  responsible doctor's specialty. All simulated role periods are independent
  of unresolved government standing. The legacy pilot's specialty review
  choices and placeholder times are preserved. No staff-capacity or travel study
  should use this cohort.
* Each visit generates one consultation. A prior admission, outside result,
  vaccination or device history is evidence recorded at the review, not an
  original discharge summary, diagnostic report, vaccination certificate or
  device registration. An order is separate from reported medication use.
  Keep text where codes are unavailable. No synthetic severe outcome is forced.
  The reported history can include uncertainty or explicit negative findings.
* The availability model adds 15 minutes after documentation. Scope,
  observation age and provider failure matter. Snapshots carry newly recorded
  evidence and latest recorded labels, not a clinical truth ranking. The
  90-day heuristic applies to dated visit measurements. Collection recency of
  outside results stays unknown. Later information cannot appear earlier.
* The R4 pass dispatches mutually exclusive resource branches by resourceType
  under the pinned Draft 6 schema. Graph checks also require a final Composition,
  correct patient, encounter, owner and reachable resources. A missing primitive
  can pass the JSON schema alone. The CLI separately checks declared profiles
  against 6.5.0 with -tx n/a. Offline warnings and unknown code mappings demand
  review before any stronger conformance claim.
* Fault cases are independent patches or event descriptions against a baseline
  digest. Never apply them to the original files. Document mutations are
  exercised in memory by research.longitudinal. Evidence and transport cases
  are challenge inputs, not measured production outcomes. Deliberate dose
  conflicts use artificial test quantities and must never guide treatment.
  Probe controls can add a temporary near-neighbor without changing enrollment.
  Forced errors are test constructions, not measured population error rates.
  Control actors and grant claims are symbolic counterfactuals. They are never
  signed or written to an operational audit or trust table.
* The source kit and upstream master-code limitations are documented in the
  [registry notes](../../government/registry/README.md) and
  [standards inventory](../../standards/README.md). No production ABDM,
  enrollment, regulatory compliance, clinical accuracy or hardware recognition
  is asserted.
