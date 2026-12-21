# Validating the synthetic FHIR datasets

Each HIP keeps a document inventory. The checker compares the inventory with the files on disk, validates each distinct bundle against the published FHIR R4 4.0.1 JSON schema, and checks the profile declarations promised by the nine reference consultations from HIP-1 and HIP-2. HIP-3, HIP-4 and imported Synthea extracts use base R4 documents. The checker uses the dataset selected by `ECHIAS_DATASET_ROOT` by default. An explicit `.` selects the checked-in fixtures.

Download the R4 JSON schema archive and, for the profile pass, the HL7 Validator CLI 7.0.1 JAR. The checker verifies both SHA-256 hashes. Java 21 and the `ndhm.in#7.0.0` study package with its dependencies were used for the reference run. The first package installation requires registry access. [FHIR R4 schema archive](https://hl7.org/fhir/R4/fhir.schema.json.zip) · [HL7 Validator CLI release](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/7.0.1) · [ABDM implementation guide and publication history](https://nrces.in/ndhm/fhir/r4/history.html)

```powershell
python -m clinical.validate_dataset . --schema .echias_datasets/fhir-r4.schema.zip
python -m clinical.validate_dataset . .echias_datasets/m1-100 .echias_datasets/m1-faults --schema .echias_datasets/fhir-r4.schema.zip
python -m clinical.validate_dataset . --schema .echias_datasets/fhir-r4.schema.zip --validator-jar .echias_datasets/validator_cli-7.0.1.jar --outcomes .echias_datasets/reference-outcomes.json
```

The command prints aggregate JSON to standard output. Exit code 0 means the selected checks completed without errors, 1 means they found validation errors, and 2 means validation could not complete. The optional `--outcomes` path must be new. It retains detailed validator results locally. The validator runs with remote terminology disabled by default. Supply `--tx` and an approved terminology service URL to check external code systems. [FHIR R4 validation scope](https://hl7.org/fhir/R4/validation.html)

## Recorded checks

| Final dataset | Documents | Schema or declaration errors | HL7 errors or fatal issues | HL7 warnings | Informational issues |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference, five patients | 18 | 0 | 0 | 49 | 27 |
| Clean expanded, 105 patients including the references | 332 | 0 | 0 | 3,770 | 7,036 |

The clean expanded cohort produced 3,265 fewer warnings than mapping version 2, which had 7,035. The 3,770 remaining warnings include 27 narrative recommendations in the reference documents, 1,336 recommendations to name an observation performer, and 2,407 terminology warnings. The aggregate includes both inventory hashes and counts by HL7 diagnostic code. [Machine-readable validation results](../evaluation/results/fhir-validation.json)

The schema pass covered 18 repository documents, 332 documents in the generated clean dataset and 332 in its fault overlay. The original inventories contained 334 distinct document versions with zero schema or declaration errors. A wrong-patient reference planted in the fault overlay is structurally valid JSON. The application checks patient identity before projecting evidence and quarantines that resource.

The HL7 engine initially found 18 errors in the nine reference heart-rate and temperature observations. Each observation lacked its required vital-sign category. The generator now supplies that category and identifies the source organization as the performer. All 18 corrected repository documents passed the offline profile run with zero errors. The 49 warnings comprised 27 narrative recommendations and 22 unresolved terminology checks. The corrected inventory SHA-256 was `fdeeb5cfb3c3da95e1c441de3d1e81d3b5019ec327cdda2ee972c4a6bf658b72`.

The full-cohort run then found 2,992 errors in mapping version 1. The import discarded source observation categories and split blood-pressure panels into standalone quantities. Mapping version 2 keeps the authored categories, panel code and measured components in one FHIR resource. An approved retrieval returns each component as a distinct reading, with the patient association, observation ID and timestamp of the panel. The API and new imports display the UCUM rate `/min` as “per minute”, which covers both heart rate and respiratory rate. [FHIR R4 blood pressure profile](https://hl7.org/fhir/R4/bp.html)

Mapping version 3 generates an XHTML summary for each imported resource from the retained structured fields. The summaries include measurement units, panel components, medication quantities and statuses where present. The importer escapes special characters and discards the source narrative. It leaves missing observation performers unspecified because record ownership alone cannot establish who performed a measurement. After normalizing the generated resource IDs, mapping version and narratives, all 332 document payloads matched version 2.

Rebuild into a new directory to reproduce the corrected cohort. Older datasets keep their original inventories and can still be read. Seed 4273 produced 100 Synthea patients plus the five reference patients and 332 documents. Nine of the 18 reference bundles declare the ABDM consultation profiles. The others and the Synthea extracts receive applicable base R4 checks. The cached study guide identifies itself as `ndhm.in#7.0.0` and marks its package as `notForPublication`. Validation here establishes behavior against that package version. External terminology validation and independent ABDM certification remain open.

```powershell
python -m patient_generation.synthea .echias_datasets/study-v3 --jar .echias_datasets/synthea-3.4.0.jar
python -m clinical.validate_dataset .echias_datasets/study-v3 --schema .echias_datasets/fhir-r4.schema.zip --validator-jar .echias_datasets/validator_cli-7.0.1.jar
```
