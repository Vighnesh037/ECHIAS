# Master data coverage

[Operations](operations.csv) lists all 34 utility operations under the `Util`, `Utility` and `Utilities` tags in [M4](../nhpr/upstream/hiecm-m4.json). These operations inherit the document's bearer authentication requirement. No live NHPR lookup was made. The 12 [example responses](examples.json) come from the corresponding HTTP 200 examples, including their original spelling and placeholders. Do not use them as complete lookup tables.

| Domain | Confirmed public material | What remains to verify for the pilot |
| --- | --- | --- |
| HPID role | [Three role codes](hpid_roles.csv) from the [HPR guide](https://docs.abdm.gov.in/docs/hiecm/v3/registries/nhpr/hpr) | Which role applies to each synthetic professional or facility manager |
| Doctor category and subcategory | `/hpid/get/categories` and `/hpid/get/subCategories` have examples | Resolve the category for the role and the subcategory for that category and operation |
| Medical registration | M4 defines `/apis/v1/masters/medical-councils`, `/apis/v1/masters/system-of-medicines` and `/apis/v1/masters/courses` | Obtain current council, system, degree, college and university identifiers. A nurse council sample cannot stand in for a medical council. |
| Facility ownership | `FacilityBasicInformation` lists G, P and PP. Its subtype rules distinguish G → C or S and P or PP → P or NP. | Resolve applicable subtype details from the ownership masters. Check PP for the facility type lookup. |
| Facility status, medicine, service, specialty type and days | Master type names include `FACSTATUS`, `MEDICINE`, `TYPE-SERVICE`, `SPECIALITY-TYPE` and `DAYS-OF-OPERATION` | Read `get-master-types` then `get-master-data` for each relevant type. Confirm codes and labels before seeding. |
| Facility type and specialties | `fetch-facility-type`, `fetch-facility-Sub-type`, `get-specialities` have partial examples | Resolve types by ownership and medicine, subtypes by facility type and specialties by medicine. The example specialties focus on dentistry. |
| Location | Kerala subset below | Confirm the state → district → subdistrict relationship against HFR LGD lookups, and obtain applicable village or town codes from LGD. HPR master IDs need separate checks. |

## Kerala location evidence

The [Local Government Directory](https://lgdirectory.gov.in/) is the source specified for HFR location codes. The public [state](https://data.gov.in/resource/local-government-directory-lgd-states), [district](https://www.data.gov.in/resource/local-government-directory-lgd-districts) and [subdistrict](https://www.data.gov.in/resource/local-government-directory-lgd-sub-districts) catalog pages identify the national exports. The direct CSV downloads returned access errors or timed out during collection, and LGD's interactive export requires a CAPTCHA.

For planning only, these small tables were transcribed from indexed public government reports on 21 December 2026. The columns use the names in the M4 search response. They do not represent a current HFR response.

* [Kerala districts](kerala_districts.csv) contains 14 district codes. The [Ministry of New and Renewable Energy state table](https://cdnbbsr.s3waas.gov.in/s3716e1b8c6cd17b771da77391355749f3/uploads/2026/04/20260408192373680.pdf) identifies Kerala's LGD state code as 32. District names and codes come from the Department of Land Resources [district report](https://dilrmp.gov.in/dilrmpold/dashboard/district-list-dashboard).
* [Selected subdistricts](kerala_subdistricts.csv) contains eight entries in Ernakulam, Kozhikode and Thrissur from the department's [tehsil report](https://dilrmp.gov.in/dilrmpold/dashboard/tehsil-list-dashboard). The legacy report URLs can redirect. Reconfirm each parent and code with the current directory before use.
* A code with the same district name in another administrative dataset can differ. For example, the [DAHD district table](https://www.dahd.gov.in/static/uploads/2025/07/b82bb67baad691b65b010855ecd1d896.pdf#page=11) lists Kozhikode as 591, while the LGD district code is 561. The DAHD table is excluded.

## Closing the gaps

Use only authorized, read-only sandbox master responses or an official export. Preserve the endpoint, relevant query parameters, date, pagination completeness and response hash. Omit tokens, secrets, individual registration records and patient details. Retain the response's identifier types. Do not silently use the first example as a default or turn a missing list into an empty list of valid values.

Contract strings are case sensitive. For instance, `fetch-facility-Sub-type` and `universites` appear exactly that way in M4. The [HFR guide](https://docs.abdm.gov.in/docs/hiecm/v3/registries/nhpr/hfr) explains when to use master data and LGD codes.
