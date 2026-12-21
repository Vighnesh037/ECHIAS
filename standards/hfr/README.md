# Health Facility Registry

The [NHA facility guide](https://docs.abdm.gov.in/docs/hiecm/v3/registries/nhpr/hfr) describes several identifiers. Match them to their operations in [M4](../nhpr/upstream/hiecm-m4.json). The [field index](fields.csv) expands the search and registration objects.

| Use | Identifier rule |
| --- | --- |
| Facility search and bridge linkage | `facilityId` has 12 characters starting with `IN`. The bridge schema also requires digits after the prefix. Use `IN` and ten digits for a value intended to satisfy both constraints. This says nothing about actual issuance. |
| Deduplication | `AddressFilterRequest.facilityId` is described as a six-digit facility unique ID at `/search/address/filter/deduplicate`. |
| Registration in progress | Keep the `trackingId` returned by the basic information call until submission. Never turn it into a final facility ID by padding or prefixing it. |
| ECHIAS | `HFR002` is a local account and affiliation key. A provider number, a server URL and a government facility identifier have separate meanings. |

### Registration sequence

1. Check for duplicates and identify the person with the HPR facility manager role.
2. [Basic information](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-onboarding-apis/02-m4-post-v1-5-facility-basic-information) includes facility identity, ownership, type, operating status, address, contact information and uploads. The registration schema lists board and building photographs. They are not needed to read an existing facility search result.
3. Submit additional information with the tracking ID, program identifiers and service flags.
4. Supply the applicable detailed sections, including specialties and infrastructure. The guide describes conditional bed-count requirements.
5. Submit for verification. Preserve the returned status separately from `facilityOperationalStatus`. A draft does not establish an active facility.

### Read-only lookup

Use [facility search](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-search/02-m4-post-facilitymanagement-v1-5-facility-search) at `POST /FacilityManagement/v1.5/facility/search`. Its request needs pagination and either the facility identifier or the name, ownership and state combination. The descriptions specify a first page of 1 and a minimum page size of 10. The raw specification defines `FacilitySearchResponse.facilities[]` via `SearchFacilityResponseDTO`, including `facilityId`, `facilityName`, `facilityStatus`, location codes, ownership, type and system of medicine.

Ownership codes in basic information are `G`, `P` and `PP`. The facility-type query has a pattern allowing all three but its description lists only two. Check that combination in the sandbox. Never treat the few [published examples](../master_data/examples.json) as the full hospital or specialty catalog.
