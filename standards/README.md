# ABDM references for the ECHIAS pilot

This snapshot, collected on 21 December 2026, covers the public ABHA and NHPR contracts, the associated Postman collections and the FHIR guides used for comparison. It contains no patient history or credentials from the running application. Nothing here provisions a registry, sends an OTP or changes a login.

## Start here

| Question | Reference | What it establishes |
| --- | --- | --- |
| How is an ABHA profile represented? | [M1 fields](abha/fields.csv) · [ABHA notes](abha/README.md) | Exact keys and types for the account profile |
| How is a professional linked to a facility? | [HPR fields](hpr/fields.csv) · [HPR notes](hpr/README.md) | Professional registration, search and the limit of the documented affiliation model |
| Which identifier belongs in a facility search? | [HFR fields](hfr/fields.csv) · [HFR notes](hfr/README.md) | Search, deduplication, tracking and submission have different rules |
| Which code tables are available? | [Master data](master_data/README.md) · [34 operations](master_data/operations.csv) | Official examples, Kerala location references and outstanding lookups |
| How do these appear in clinical documents? | [FHIR notes and test results](fhir/README.md) | R4 identifiers, the published guide and the separate preview |
| Can I inspect the exact requests? | [Postman](postman/README.md) | Local references with the original variable placeholders |

## Source of truth

The National Health Authority publishes [M1 Identity](https://docs.abdm.gov.in/docs/hiecm/v3/api/m1/) and [M4 Registry Integration](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/). The original [M1 OpenAPI file](abha/upstream/hiecm-m1.json) and [shared M4 OpenAPI file](nhpr/upstream/hiecm-m4.json) both declare OpenAPI 3.1.1, version `abdm-v3` and the MIT license. HPR and HFR share M4. The [source manifest](sources.json) pins the exact URLs, sizes and SHA-256 digests. Use the original files for descriptions, parameters, conditions, attachments and error responses.

The field indexes expand referenced objects in selected request bodies and successful responses. An array element is marked `[]`. A blank required column only means that the enclosing schema has no explicit requirement for that property. Some rules occur only in descriptions or in other calls. These CSVs document the exchange format. They make no claim about the internal tables NHA runs.

## Reproduce the checks

Use Python 3.12 with the repository requirements installed. Run from the project root.

```shell
python standards/check.py --core
python standards/check.py --fetch
python standards/check.py
python -m pytest -q standards/test_references.py
```

* `--core` runs offline with the committed contracts and collections. It checks the OpenAPI and Postman documents against their published schemas, resolves local schema references, compares the HTTP method and route counts, and checks the generated indexes.
* `--fetch` restores missing pinned downloads, including the FHIR archives and blank environment template. It checks each digest before writing and refuses to replace altered files. If an upstream file changes, review it as a new version.
* The default is an offline check of all ten files, including guide metadata, 13 profile definitions and the consultation identifier systems in each package. Add `--build` only to regenerate the field indexes, examples, exception report and master-operation inventory from the pins.
* [The exception report](example_issues.csv) lists differences between inline request or HTTP 200 examples and their declared schemas. We found **11 of 243 M1 examples** with discrepancies and **0 of 70 M4 examples**. The 11 M1 examples produce 15 field-level findings. The checker reports these known differences and fails on drift from the saved report. Published examples can contain placeholders. Passing this check does not establish sandbox acceptance.
* The separate [HL7 check](fhir/README.md) uses the existing R4 validator on synthetic clinical documents.

## Decisions before seeding

1. Preserve ECHIAS database keys and keep simulated external identifiers separate. The existing `DR10001`, `HFR002` and `ABHA000001` are internal test labels. A legacy demonstration bundle and a registry row with the same ordinal need not describe the same person.
2. Model a facility manager with the appropriate HPR role before simulating the HFR registration sequence. Only link clinicians to a verified facility. The [registry workflow](https://docs.abdm.gov.in/docs/hiecm/v3/milestones/m4) describes this dependency.
3. Obtain the relevant authoritative master responses and confirm how professional lookup represents active registrations and multiple affiliations. Keep ECHIAS-specific suspension, emergency approval and session rules explicit. The published search response alone cannot prove those properties.
4. Use the confirmed mappings for the proposed pilot of three facilities, ten doctors and ten patients. Verify references and validation outcomes before increasing the population.

The materials here describe a synthetic integration. No government enrollment, sandbox authentication, real biometrics or clinical authorization has been performed.
