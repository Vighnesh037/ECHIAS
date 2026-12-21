# ABHA account profile

The [ABDM ABHA registry guide](https://docs.abdm.gov.in/docs/hiecm/v3/registries/abha) distinguishes the 14-digit number from an address such as `user@abdm`. Preserve the identifier as text. Keep the synthetic registry key separate, including any leading zeros. The profile schema does not supply a checksum rule or a reserved test range.

[OpenAPI M1](upstream/hiecm-m1.json) defines the account profile at `GET /abha/api/v3/profile/account`. The [field index](fields.csv) covers the HTTP 200 response for that exact operation. It requires bearer authentication and a user `X-token` for a live call. It is not an anonymous person lookup.

| Profile fields | Implication for the pilot |
| --- | --- |
| `ABHANumber`, `preferredAbhaAddress` | Preserve the capitalization and distinguish number from address. |
| `firstName`, `middleName`, `lastName`, `name`, `gender` | Keep the display name tied to the same person across visits. |
| `yearOfBirth`, `monthOfBirth`, `dayOfBirth` | The GET profile uses strings. Only form a full FHIR birth date from a complete, valid date. |
| `stateCode`, `districtCode`, `pincode`, `address`, `mobile` | Preserve strings. Check the code system before joining an HFR location. Use synthetic contact routes. |
| `status`, `kycVerified`, `verificationStatus`, `verificationType` | A simulated verification flag does not represent a real identity check. |

### Source discrepancies

The explicit profile GET is distinct from the child PATCH variants. The child examples use strings where the PATCH schemas specify integers for date parts. Other M1 differences concern missing `authData`, object versus array search results and a null message. See [all findings](../example_issues.csv). The `#` suffix in the OpenAPI keys disambiguates workflows sharing a route. Preserve the full key when choosing a schema.

The synthetic fingerprint templates belong to ECHIAS test infrastructure. No ABHA profile field is used as a fingerprint gallery.
