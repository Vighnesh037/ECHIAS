# Offline ECHIAS registry pilot

Start with the [50 named visits](pilot/visits.csv). Each row links one synthetic patient, doctor, hospital and visit. The [manifest](pilot/manifest.json) records the checks, missing master data and file hashes. The [integrated pilot](../../README.md#run-the-integrated-pilot) uses this export in its own PostgreSQL project. The original foundation has a separate seed.

| Hospital | Local ID | Primary doctors | Patients seen | Visits |
| --- | --- | ---: | ---: | ---: |
| SIM Coimbatore Hospital | HFR9003 | 3 | 5 | 15 |
| SIM Ernakulam Hospital | HFR9004 | 5 | 10 | 25 |
| SIM Chennai Hospital | HFR9005 | 2 | 5 | 10 |

Ten people each visit two hospitals. The two Aditi Das patients have different dates of birth, identifiers and histories. Filter visits by `patient_id` to see five visits for `ABHA900114` separately from the five for `ABHA900154`. A provider-local reference is unique within its HIP. Use `context_id` to distinguish repeat visits. The V2 sheet preserves the original planned paths. Each of the 50 pilot paths now resolves under the [V3 clinical export](../../patient_generation/pilot/COHORT.md). Fingerprints and live routes remain separate.

## Reproduce

Run from the project root with the repository Python dependencies installed.

```sh
python -m government.registry
python -m government.registry --full --out .echias_datasets/registry-full
python -m government.registry --full
python -m pytest -q tests/test_registry_pilot.py standards/test_references.py
```

The default command rebuilds in memory and checks the committed pilot byte for byte. Use `--out NEW_DIRECTORY` for a fresh export or `--check DIRECTORY` to verify an existing one. Existing output must match exactly. The full export includes 1,000 patients, 100 doctors, 10 facilities and 5,000 visits. Each pilot record is preserved.

## How to follow the links

Import identifiers as text to retain leading zeros and separators. The CSVs are local mappings. Only the JSON payloads use [the pinned ABDM fields](../../standards/README.md).

| Local mapping | Registry projection | Lookup |
| --- | --- | --- |
| [Patients](pilot/patients.csv) | [M1 account profiles](pilot/abha.json) | `abha_number` matches `ABHANumber` |
| [Doctors](pilot/doctors.csv) | [M4 professional accounts](pilot/hpr.json) | `hpid` matches `hprIdNumber` |
| [Doctors](pilot/doctors.csv) | [M4 registration examples](pilot/registration.json) | `registration` matches `practitioner.registrationAcademic.registrationData[].registrationNumber` |
| [Hospitals](pilot/hospitals.csv) | [M4 facility search](pilot/hfr.json) | `facility_id` matches `facilities[].facilityId` |
| [Affiliations](pilot/affiliations.csv) | Local test relationships | Join on both `doctor_id` and `hospital_id`. A separate test exercises a second assignment. |

Local IDs use a separate number range from the demo. The synthetic external IDs have no verified allocation. The pilot scanner resolves `scan_index` through the registry's `scan_indices` table. Provider labels such as `HIP3` identify routes. The pilot indexes each context, local patient reference, logical document ID and provider path independently, including repeated visits at a single hospital.

The generator checks JSON field names and types using the pinned OpenAPI schemas. These are partial examples. Unverified council, specialty and qualification labels stay in the local CSV. Registration validity and facility standing remain unresolved. No account is eligible for access from these files. Geographic codes are reference data pending registry confirmation. See [master data gaps](../../standards/master_data/README.md).

## Provenance

The six underlying CSVs come from the supplied ECHIAS Registry Kit's full generated cohort, seed 42. They match the corresponding v2 full tables. The [external identifier mapping](source/crosswalk.csv) comes from `ECHIAS_Registry_Pilot_v2.zip`. The [supplied visit sheet](source/ECHIAS_Pilot_Visits.csv) matches the ZIP copy. The generator checks all 20 columns for each of its 50 contexts. [Source hashes](source/sha256.json) use LF line endings. The older independently generated ten-person cohort has conflicting identities and is excluded.

The kit attributes locations to the [PMAY Urban list](https://www.pmay-urban.gov.in/list-ulb.pdf) and [state codes](https://docs.ewaybillgst.gov.in/apidocs/state-code.html), councils to the [NMC directory](https://nmc.org.in/list-of-state-medical-councils), and training labels to [NMC education regulations](https://www.nmc.org.in/MCIRest/open/getDocument?path=%2FDocuments%2FPublic%2FPortal%2FLatestNews%2FMER.pdf#page=25). Hospital names, people and visits are fictional. Doctor assignments follow the kit's rotation and need review before clinical content is generated.
