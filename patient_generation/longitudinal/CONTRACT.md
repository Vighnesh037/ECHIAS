# Integrated research cohort v4.0

This contract extends the V2 kit and V3 outpatient pilot on dev2 at c301ecc.
All people, registration decisions, encounters and samples are fictional.
Schema version 1 uses UTF-8 JSON and CSV with text identifiers, ISO dates,
offset timestamps and lowercase SHA-256. The simulation cutoff is 2026-10-01 IST.

## Source inventory and gaps

| Source | Verified boundary | Decision |
| --- | --- | --- |
| Legacy providers and patient_generation/synthea.py | Five demo patients, 18 documents. The 3.4.0 Synthea importer groups evidence by category into four HIPs with P-series aliases. | Keep its study separate. Importing its transaction patients by ordinal would misbind demographics and dates. |
| government/fixtures.py | 1,000 patients, 2,000 vectors, 100 doctors, 134 affiliations and 10 sites, stream seed 5492 | No identity join to kit 42, even at the same scanner index. |
| government/registry/source | 1,000 V2 patients, 100 doctors, 10 hospitals, 100 primary affiliations, 5,000 visit plans and a pinned crosswalk | Reuse the verified source, selection, projection and schema checks. Plans carry no findings. |
| patient_generation/pilot | Ten histories, 50 consultations, including 25 outside reviews, 14 retrieval queries, three HIPs | Preserve all files and receipts. Keep authors even where the specialty is a review role. Fixed 10:00 times include a same-author collision on 2026-05-28. They are date placeholders, not scheduling evidence. |
| database/pilot.py, providers/pilot.py | Approval unlocks identification. Only routing metadata is seeded. The loader authenticates exactly the frozen pilot. | Preserve that boundary. Use the same PilotVisit fields in an independent offline catalog, no new clinical access path. |

## Authoritative joins

| Domain | Keys and rules |
| --- | --- |
| Patient | V2 kit_patient_id → patient_id, abha_number → ABHANumber and preferredAbhaAddress. Check name, gender and DOB after joining. Never join by name or suffix. |
| Enrollment | Explicit V2 scan_index → patient_id. Template key is patient_id plus left_index or right_index. Use the database pilot's 16 floats seeded with echias-kit-42-v2/{patient_id}/{finger}. Probes and labels stay separate. No fingerprints in FHIR. |
| Professional | kit_doctor_id → doctor_id → hpid → hprIdNumber. The council registration number links registration details. Practitioner uses HPID. |
| Site | kit_facility_id → hospital_id → facility_id → facilityId. Organization uses facilityId. The kit assigns one explicit hip_id per facility. |
| Role | Local PractitionerRole key is (doctor_id,hospital_id). Keep the primary declaration. Simulated outpatient coverage can add secondary affiliations for family medicine, paediatrics and general medicine. Retain original planned doctor, actual author and assignment basis. No change to V2 or live eligibility. |
| Local patient | (hip_id,local_patient_ref) resolves to exactly one patient. The reverse mapping is unique within the HIP. Patient identifiers include MR and ABHA. |
| Visit | context_id is globally unique and is the Encounter business identifier in its HIP system. Bundle.id uses this context. DOC-{context_id} is the independent logical document ID. One document per encounter, many per patient and HIP. |
| FHIR | Document-local UUIDv5 references for Patient, Organization, Practitioner, Encounter, Composition and evidence. Follow fullUrl references from Composition. The resource snapshot key includes document version, resource type and id. Keep absent native versions absent in V3. |
| Event | Original source fact or measurement ID → document resource identifier or panel component. Occurrence can precede first recording. Unknown dates stay unknown. Review of an outside result establishes no collection date or performing site. |
| Routing | Each HIP owns its data directory and inventory. Common index contains paths, IDs, authorship, version, availability and hashes only. A document becomes eligible at or after its availability timestamp, subject to separate authorization. No retrospective summary in a visit. |

## Model boundaries

Stage B includes the ten pilot histories plus 90 more V2 people. Stage C is a
superset. Each includes complete five-visit sequences. Membership and history
generation must be stable across stages. Validate B before building C. Source
events are generated for V2 demographics and dates and transformed via the
V3 consultation builder. This is a compatible synthetic scenario transformation,
not native Synthea output. Preserve the source JSON outside provider stores.

Use the pinned M1 and M4 operations in government/registry/contracts.py for
exchange projections. Both OpenAPI snapshots declare MIT. The pinned NRCeS
ndhm.in 6.5.0 package declares CC0-1.0 and R4 4.0.1. Use the
[outpatient profile](https://nrces.in/ndhm/fhir/r4/6.5.0/StructureDefinition-OPConsultRecord.html)
for outpatient notes. Keep preview 7.0.0 results separate. Terminology services
are disabled. External code systems retain their own terms. Do not infer
distribution rights for the source kit or upstream terminology.

Specialties, departmental coverage, test standing, local IDs, role keys, visit
plans and scanner indices are simulated. Master data, current geographic codes,
professional validity, manager registrations, official specialties and facility
capabilities remain unresolved as described in standards/master_data/README.md.
Check internal consistency only. Simulated standing covers the observation
window and confers no emergency authority. No live registry calls.

Keep source histories, answer keys, policy fixtures and overlays out of all
runtime mounts and seeds. Reject extra, missing or changed files. Validation
receipts belong outside immutable dataset directories. A schema pass, profile
pass, offline terminology coverage and clinical plausibility are separate results.
