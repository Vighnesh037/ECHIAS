# FHIR R4 guide selection and comparison

| Package | Evidence | ECHIAS use |
| --- | --- | --- |
| [HL7 FHIR R4 4.0.1](https://hl7.org/fhir/R4/downloads.html) | The downloaded schema has the same digest as the one pinned in the existing validator. | Base JSON structure |
| [ndhm.in 6.5.0](https://nrces.in/ndhm/fhir/r4/6.5.0/) | The [NRCeS home page](https://nrces.in/ndhm/fhir/r4/) identifies this as the current published guide at the snapshot date. | Proposed pilot baseline and [new reference report](reference-6.5.0.json) |
| [ndhm.in 7.0.0](https://nrces.in/preview/ndhm/fhir/r4/) | NRCeS serves this under its preview path. | Prior study and [recorded results](../../evaluation/results/fhir-validation.json) |

Both packages contain R4 definitions for the patient, practitioner, practitioner role, organization, encounter, document bundle and seven record types. The checker opens those definitions and the published outpatient consultation example in each package without extracting executable files.

## Identifier mapping

The [NRCeS consultation example](https://nrces.in/ndhm/fhir/r4/Bundle-OPConsultNote-example-05.html) and our [synthetic P1 consultation](../../providers/hip1/data/Bundle-SYN-P1-HIP1-OPConsultRecord-01.json) illustrate the three identifier namespaces.

| Resource | Example identifier system | Registry reference to confirm |
| --- | --- | --- |
| Patient | `https://healthid.ndhm.gov.in` | ABHA number |
| Practitioner | `https://doctor.ndhm.gov.in` | HPID, kept separate from a medical council registration number |
| Organization | `https://facility.ndhm.gov.in` | Verified HFR facility identifier |

The example uses MR, MD and PRN as identifier type codes. The guide's [identifier type value set](https://nrces.in/ndhm/fhir/r4/ValueSet-ndhm-identifier-type-code.html) includes ABHA and HPID. An example system is not sufficient proof that an identifier was issued. Use the profile binding and the identifier's actual meaning for the pilot. Preserve resource links through the encounter and composition, and check the registry reference independently. The same ordinal in a synthetic identifier cannot establish a link. For example, the original P1 birth date differs from the current ABHA000001 fixture.

## Reference run

On 21 December 2026 the offline run with the published 6.5.0 package checked all 18 existing bundles. It reported zero errors, 49 warnings and 27 informational issues. Of the warnings, 27 concerned narratives and 22 concerned terminology. Remote terminology was disabled. Nine consultations declare ABDM profiles, while the other nine use base R4. This is consistent with the earlier reference run using 7.0.0 on the same inventory. No new pilot history was generated or validated.

To repeat the comparison from the repository root, use Java 21 and the pinned [HL7 Validator CLI 7.0.1](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/7.0.1) at `.echias_datasets/validator_cli-7.0.1.jar`. A first run may need access to the FHIR dependency registry.

```shell
python standards/check.py --fetch
python -m standards.fhir.validate_reference
```

The standalone command loads the published archive for this process and prints the aggregate report. The [existing validator](../../clinical/validate_dataset.py) retains its original study package. Its profile declaration checks currently target the five original patients and two consultation providers. The future pilot will need a separate expected-profile inventory to cover every new document.
