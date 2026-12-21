# Official Postman collections

| NHA collection | Requests | Coverage check |
| --- | ---: | --- |
| [M1 Identity](upstream/hiecm-m1.postman_collection.json) · [source](https://docs.abdm.gov.in/postman/hiecm-m1.postman_collection.json) | 120 | 119 M1 operations plus the gateway session request |
| [M4 Registry Integration](upstream/hiecm-m4.postman_collection.json) · [source](https://docs.abdm.gov.in/postman/hiecm-m4.postman_collection.json) | 87 | 87 M4 operations |

The [blank sandbox environment](https://docs.abdm.gov.in/postman/hiecm-sandbox.postman_environment.json) downloads to `standards/postman/upstream/hiecm-sandbox.postman_environment.json` via `python standards/check.py --fetch`. Leave this copy blank. Use a private Postman environment for any later authorized sandbox work. The collections contain scripts and write operations. The offline checker only reads the JSON.

The checker compares the occurrence count for each HTTP method and route after accounting for the service base variable, path variables and M1 variant suffixes. Matching routes do not prove that headers, bodies or responses will work in the sandbox. The [OpenAPI schema](https://spec.openapis.org/oas/3.1/schema/2026-11-05) and [Postman collection schema](https://schema.postman.com/json/collection/v2.1.0/collection.json) validate the document structures separately. The checker also examines request and HTTP 200 bodies using JSON Schema Draft 2020-12 without format enforcement. This does not check business rules expressed only in prose.
