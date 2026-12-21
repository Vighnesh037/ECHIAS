# Healthcare Professionals Registry

Read the [NHA professional registry guide](https://docs.abdm.gov.in/docs/hiecm/v3/registries/nhpr/hpr) alongside the [M4 specification](../nhpr/upstream/hiecm-m4.json) and [field index](fields.csv).

The numeric HPID contains 14 digits. Preserve its string representation and keep the address under `@hpr.abdm` separate. The council registration number is a third identifier. An HPID may also identify a facility manager. Confirm the professional role and registration before interpreting an HPID as a doctor.

| Operation | What the contract shows |
| --- | --- |
| `GET /v1/search/searchByHprId/{hprId}` | The [search response](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-searched/02-m4-get-v1-search-searchbyhprid-hprid) includes `hprIdNumber`, `hprId`, `name`, `authMethods`, `categoryId` and `subCategoryId`. The two category fields here are strings. |
| `GET /v1/account/information` | `UserProfileResponseDto` uses integer `categoryId`, `categorySubId` and `role`. The key differs from the search response. |
| `POST /apis/v1/doctors/register-professional-new` | The [registration request](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-enrollment/01-m4-post-v1-doctors-register-professional-new) places practitioner details under `practitioner`. `registrationAcademic.registrationData[]` carries council details, `registrationNumber`, renewal information and `qualifications[]`. `specialities[]` is separate. |
| `POST /apis/v1/doctors/fetch-professional-info` | The [lookup](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-enrollment/05-m4-post-v1-doctors-fetch-professional-info) can use `practitioner.id`. Its response defines `practitioners` only as an object. It does not declare the nested fields. |

### Affiliation and eligibility

The registration request uses `practitioner.currentWorkDetails.facilityDeclarationData.facilityId`. The declaration is a single object in this contract. Treat the ECHIAS many-to-many affiliation table as a local feature pending a confirmed lookup response for a doctor working at two hospitals. Do not infer current eligibility from a matching name, a successful search or the HPID alone.

The [role values](../master_data/hpid_roles.csv) and the category, subcategory and degree identifiers serve different purposes. Facility manager roles 2 and 3 are relevant to facility onboarding. The ECHIAS hospital reviewer login is a local account. The demo's ID-only sign-in does not implement official HPR authentication.

For the pilot, confirm the subcategory for the exact operation and obtain real code-table responses for modern medicine, eligible degrees, medical councils, colleges and universities. The guide warns that the HPID creation and professional registration tables differ.
