# Synthetic ABDM FHIR bundles - data notes

All patients, doctors, facilities and IDs are fictitious (ABHA `00-0000-0000-000N`; bundles carry the HL7 `HTEST` security label).
The synthetic fixtures use ABDM FHIR IG **ndhm.in 7.0.0** on FHIR **R4 4.0.1** and the `OPConsultNote-example-05` template. Run `python -m patient_generation.generate` to regenerate them deterministically.

| Patient | HIP1 | HIP2 | Planted case |
|---|---|---|---|
| P1 Suresh Pillai, M, 1974 | T2DM, penicillin allergy, metformin | pharyngitis, **duplicate** penicillin allergy (other code/criticality), **amoxicillin** | duplicate + drug/allergy conflict |
| P2 Meena Nair, F, 1965 | hypertension, amlodipine 5 mg | same disease coded differently, amlodipine **10 mg**, no allergy section | duplicate condition + dose conflict |
| P3 Aarav Menon, M, 2018 | asthma, peanut allergy, salbutamol | identical content | negative control |
| P4 Fathima Beevi, F, 1997 | pregnancy, "No known allergy" | pregnancy, **latex allergy** | allergy-status conflict |

Name variants at HIP2 (P1 "S. Pillai", P2 "Meena K. Nair") simulate record-linkage noise; ABHA number is identical.

## Validation status (be honest in the report)
- **P1-HIP1:** HL7 FHIR Validator 7.0.1 against R4 + ABDM IG 7.0.0 -> 0 errors, 1 warning (narrative language tag; fixed in the generator, re-run to confirm).
- **Other 7 bundles:** same generator and structure, passed only my partial structural check (required elements, references, profile URLs). **Not HL7-validated yet.**
- **Codes not taken from official examples (21):** listed per bundle in `manifest.json`. They come from memory; the validator's terminology server is the check.
- **Simulation / research extension:** the duplicate and conflict cases, name variants, and the P4 "No known allergy" entry are our test constructs, not ABDM-published examples.
- Medication codes use SNOMED *substance* concepts (e.g. amoxicillin), not product-level codes, to keep the data simple.

## Batch validation (one 2-minute load)
    java -Djava.net.preferIPv4Stack=true -jar validator_cli.jar bundles -version 4.0.1 -ig package.tgz
If the folder form isn't accepted, list the 8 files after the jar name instead.
