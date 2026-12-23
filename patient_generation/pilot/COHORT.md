# ECHIAS clinical pilot

The [manifest](cohort/manifest.json) links 10 synthetic patients to 50 standalone FHIR R4 document bundles. The [V2 registry](../../government/registry/README.md) supplies all patient, clinician, facility and visit identifiers. The V3 histories supply the findings recorded on each date. There are 25 consultations and 25 reviews of outside results.

## Open a visit

Choose any date to open the complete JSON for manual validation. HIP3 is SIM Coimbatore Hospital, HIP4 is SIM Ernakulam Hospital and HIP5 is SIM Chennai Hospital. Match on ID, especially for the two patients named Aditi Das.

| Patient and V2 key | V3 history | Visit 1 | Visit 2 | Visit 3 | Visit 4 | Visit 5 |
| --- | --- | --- | --- | --- | --- | --- |
| Anil Thomas [`SIM-P000063`](histories/SIM-P000063.json) | Recurrent UTI and return to sport | [2025-01-08 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000311.json) | [2025-06-10 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000312.json) | [2025-10-13 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000313.json) | [2026-01-12 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000314.json) | [2026-05-28 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000315.json) |
| Sara Reddy [`SIM-P000103`](histories/SIM-P000103.json) | Lymphoma treatment and recovery | [2025-01-21 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000511.json) | [2025-06-12 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000512.json) | [2025-10-07 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000513.json) | [2026-03-21 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000514.json) | [2026-07-01 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000515.json) |
| Aditi Das [`SIM-P000114`](case.json) | Asthma and left knee osteoarthritis | [2025-01-05 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000566.json) | [2025-06-25 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000567.json) | [2025-11-24 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000568.json) | [2026-02-07 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000569.json) | [2026-04-06 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000570.json) |
| Ajay Singh [`SIM-P000124`](histories/SIM-P000124.json) | Shoulder weakness after neck surgery | [2025-01-14 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000616.json) | [2025-06-06 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000617.json) | [2025-09-27 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000618.json) | [2026-02-27 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000619.json) | [2026-04-27 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000620.json) |
| Sameer Roy [`SIM-P000153`](histories/SIM-P000153.json) | Postoperative PSA surveillance | [2025-03-03 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000761.json) | [2025-07-06 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000762.json) | [2025-09-24 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000763.json) | [2026-02-23 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0000764.json) | [2026-05-24 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000765.json) |
| Aditi Das [`SIM-P000154`](histories/SIM-P000154.json) | Right hand numbness and decompression | [2025-01-06 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000766.json) | [2025-07-26 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000767.json) | [2025-10-02 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000768.json) | [2026-03-05 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0000769.json) | [2026-07-10 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0000770.json) |
| Meera Khan [`SIM-P000284`](histories/SIM-P000284.json) | Walking-related heel pain and a short cough | [2025-01-19 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0001416.json) | [2025-07-10 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0001417.json) | [2025-11-24 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0001418.json) | [2025-12-25 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0001419.json) | [2026-07-14 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0001420.json) |
| Asha Khan [`SIM-P000683`](histories/SIM-P000683.json) | Exertional fatigue and iron deficiency | [2025-03-09 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0003411.json) | [2025-06-13 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0003412.json) | [2025-08-30 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0003413.json) | [2025-12-24 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0003414.json) | [2026-04-27 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0003415.json) |
| Sneha Shah [`SIM-P000744`](histories/SIM-P000744.json) | Breast cancer survivorship and COPD | [2025-01-03 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0003716.json) | [2025-05-08 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0003717.json) | [2025-09-25 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0003718.json) | [2026-02-18 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0003719.json) | [2026-04-27 HIP5](cohort/providers/hip5/data/Bundle-SIM-C0003720.json) |
| Sneha Iyer [`SIM-P000973`](histories/SIM-P000973.json) | Hyperthyroidism and later rehabilitation | [2025-02-04 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0004861.json) | [2025-07-24 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0004862.json) | [2025-10-22 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0004863.json) | [2025-12-18 HIP3](cohort/providers/hip3/data/Bundle-SIM-C0004864.json) | [2026-05-28 HIP4](cohort/providers/hip4/data/Bundle-SIM-C0004865.json) |

## Reading the records

- Each document uses the [ABDM 6.5.0 OPConsultRecord profile](https://nrces.in/ndhm/fhir/r4/6.5.0/StructureDefinition-OPConsultRecord.html). For 25 reviews V3 suggests a [DiagnosticReportRecord](https://nrces.in/ndhm/fhir/r4/6.5.0/StructureDefinition-DiagnosticReportRecord.html). The pilot records the reviewing specialist's consultation because the original report and performing site were unavailable. The manifest retains the V3 suggestion, clinician role and visit kind. The author and custodian identify the reviewer and reviewing hospital.
- The 10:00 to 10:30 IST visit times are simulated. Only the calendar dates come from V3. The 70 reviewed measurements omit the unknown performing clinician and collection date. Blood pressure pairs retain both measurement IDs as Observation component IDs.
- Each visit contains its own evidence. The generator never copies the retrospective summary. Historical dates keep the precision in the source. A fact first reported in May stays outside a February search even if the event occurred in January.
- The 126 history updates include prior admissions, procedures, devices, vaccinations and blood groups. Proposed therapies stay in observation notes. MedicationStatement records keep stopped and completed courses distinct from active entries. Unknown history, a negative history reported by the patient, suspected adverse effects and unconfirmed allergies stay separate. Text labels preserve observations and clinical terms where precise codes were unavailable.
- The manifest includes synthetic ABHA, HPID and facility IDs alongside local application IDs and document hashes. The original V2 planning sheet remains frozen. This export does not enable access, register a scanner, load the database or switch the live demo.

For the integrated application, [start the isolated pilot](../../README.md#run-the-integrated-pilot). Its setup verifies this inventory before seeding the PostgreSQL document index and scanner mappings.

## Reproduce and verify

Run from the repository root. The first command verifies the pinned [inputs](source_hashes.json), joins them to the registry and reproduces the committed records in memory. The second writes a new directory or verifies an identical export. It rejects missing, changed and extra files.

```sh
python -m patient_generation.pilot --cohort
python -m patient_generation.pilot --cohort --out .echias_datasets/pilot-v3
python -m pytest -q tests/test_clinical_cohort.py tests/test_pilot_consultations.py tests/test_registry_pilot.py
```

The [14 V3 retrieval cases](queries.json) test identity, record dates, hospital scope and superseded entries using the exported documents. The tests use the source fact IDs to look up the V3 grouping keys. Application authorization and scanner matching require separate integration tests.

For a fresh run of the [saved validation](cohort-validation-6.5.0.json), use the [local FHIR setup](../../standards/fhir/README.md) and a new outcomes path. Only the 50 files named `Bundle-*.json` are FHIR documents.

```sh
python -m patient_generation.pilot --cohort --hl7 --outcomes .echias_datasets/pilot-v3-outcomes.json
```

HL7 Validator 7.0.1 checked 50 unique documents against the FHIR 4.0.1 schema and the pinned ABDM 6.5.0 guide. The run returned zero errors and 480 warnings. The inventory hash in the report covers every document path and its exact contents.

| Warnings | Reason |
| ---: | --- |
| 319 | The offline run used `-tx n/a`. It could not verify some unit and language codes. |
| 89 | Outside measurements or historical findings lack a known performer. |
| 70 | Outside measurements lack a collection date. The date of review appears separately. |
| 2 | The source displays eGFR as `mL/min/1.73m2`. The [UCUM example for eGFR](https://loinc.org/62238-1) uses `mL/min/{1.73_m2}`. The validator flags the difference in annotation spelling. |

These checks support synthetic application testing. They do not verify clinical accuracy, full terminology conformance or live ABDM registration.
