# ECHIAS V3 synthetic FHIR pilot

Open the [full 10-patient index](COHORT.md) for all 50 visits, the [provider manifest](cohort/manifest.json) and the [validation results](cohort-validation-6.5.0.json). Run `python -m patient_generation.pilot --cohort` to verify the complete set. The original five records below remain available separately and are byte-identical to their copies in the full export.

## First example · Aditi Das

The five JSON files below are standalone FHIR R4 document Bundles. For manual validation, open a visit and submit the complete JSON to a validator configured for the [ABDM 6.5.0 outpatient consultation profile](https://nrces.in/ndhm/fhir/r4/6.5.0/StructureDefinition-OPConsultRecord.html). The [manifest](records/manifest.json) lists document hashes and registry links.

| Visit | Hospital | Clinician | Recorded history |
| --- | --- | --- | --- |
| [5 Jan 2025](records/providers/hip4/data/Bundle-SIM-C0000566.json) | SIM Ernakulam Hospital | Kiran Rao | Review of outside spirometry, asthma, hypertension, diabetes and reported diclofenac hives |
| [25 Jun 2025](records/providers/hip4/data/Bundle-SIM-C0000567.json) | SIM Ernakulam Hospital | Neha Jain | Medication reconciliation records amlodipine as stopped and losartan as active. Ankle swelling is a suspected adverse effect. |
| [24 Nov 2025](records/providers/hip5/data/Bundle-SIM-C0000568.json) | SIM Chennai Hospital | Aditi Pillai | Left knee osteoarthritis, flexion of 112 degrees and pain of 6/10 on stairs |
| [7 Feb 2026](records/providers/hip4/data/Bundle-SIM-C0000569.json) | SIM Ernakulam Hospital | Pranav Shah | Rehabilitation review records flexion of 122 degrees and pain of 3/10 |
| [6 Apr 2026](records/providers/hip5/data/Bundle-SIM-C0000570.json) | SIM Chennai Hospital | Sameer Kumar | Asthma symptoms, continuing inhaler use and repeat outside spirometry |

## Source and scope

The [clinical input](case.json) is the supplied V3 archive's `patients/SIM-P000114.json`. It contains the same five encounters as its provider files. The generator uses one copy and checks every embedded visit against the [V2 registry](../../government/registry/README.md). The other Aditi Das, `SIM-P000154`, has a different history. No records are joined by name.

| Identifier | Value |
| --- | --- |
| V2 patient key | `SIM-P000114` |
| ECHIAS local key | `ABHA900114` |
| Synthetic ABHA | `00-0000-0000-0114` |
| Provider references | `HIP4-P000114` and `HIP5-P000114` |

The visit context identifies the encounter and the file. The distinct `DOC-SIM-…` identifier identifies the document. Each self-contained bundle has its own resource UUIDs and carries the HTEST flag. The original builder supplies fictional 10:00–10:30 IST encounter times because the source gives dates only.

Only facts recorded during that visit appear in the output. The January review describes an outside test with no original diagnostic report or identified performing laboratory. It is an outpatient review by the clinician. Six outside measurements have no known collection dates or performers. The export preserves those omissions. Medication lists become MedicationStatement resources. The case contains no new medication orders. Reported diclofenac allergy remains unconfirmed.

There are 30 source measurements and 19 history updates. Blood pressure readings use paired components with the original measurement IDs. A reported implant and a suspected adverse effect are patient-reported observations. Knee flexion, pain scores and prior surgery retain text when a precise code cannot be established. The [V3 cases Q04 and Q13](retrieval_cases.json) exercise the latest recorded facts across both hospitals and within Chennai alone. These are offline data checks. The active clinical services and the original 18-document demo are unchanged.

## Reproduce

Run these commands from the project root with the repository dependencies installed.

```sh
python -m patient_generation.pilot
python -m patient_generation.pilot --out .echias_datasets/aditi-v3
python -m pytest -q tests/test_pilot_consultations.py tests/test_patient_generation.py
```

The default check rebuilds the records in memory and compares the entire export. The output command creates a separate copy and refuses to overwrite edits. For the [saved validation run](validation-6.5.0.json), use Java 21, the pinned HL7 Validator CLI 7.0.1 and the archives described in [the FHIR setup notes](../../standards/fhir/README.md).

```sh
python -m patient_generation.pilot --hl7
```

All five documents passed the schema and profile checks with zero errors. Of 57 warnings, 45 concern offline unit or language terminology and 12 concern missing dates and performers for the six outside results. The run used `-tx n/a`. Clinical interpretation and full terminology validation remain outside this test.
