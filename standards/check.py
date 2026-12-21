"""Verify pinned public references and derive field indexes without calling registry APIs."""
import argparse
import csv
import hashlib
import io
import json
import re
import tarfile
import zipfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft4Validator, Draft202012Validator

ROOT = Path(__file__).resolve().parent
ABHA = "abha/upstream/hiecm-m1.json"
NHPR = "nhpr/upstream/hiecm-m4.json"
ENV = "postman/upstream/hiecm-sandbox.postman_environment.json"
SCHEMA = "fhir/upstream/fhir.schema.json.zip"
GUIDES = {"6.5.0": "fhir/upstream/ndhm.in-6.5.0.tgz",
          "7.0.0": "fhir/upstream/ndhm.in-7.0.0-preview.tgz"}

# Select use cases, not fields. Every field and its spelling comes from the NHA file.
ENDPOINTS = {
    "abha": ["/abha/api/v3/profile/account"],
    "hpr": [
        "/v2/registration/aadhaar/createHprIdWithPreVerified",
        "/v1/search/searchByHprId/{hprId}",
        "/v1/account/information",
        "/apis/v1/doctors/register-professional-new",
        "/apis/v1/doctors/fetch-professional-info",
    ],
    "hfr": [
        "/FacilityManagement/v1.5/facility/search",
        "/search/address/filter/deduplicate",
        "/v1.5/facility/basic-information",
        "/v1.5/facility/additional-information",
        "/v1.5/facility/detailed-information",
        "/v1.5/facility/submit-facility",
    ],
}
PROFILES = ("Patient", "Practitioner", "PractitionerRole", "Organization", "Encounter",
            "DocumentBundle", "OPConsultRecord", "PrescriptionRecord", "DiagnosticReportRecord",
            "DischargeSummaryRecord", "ImmunizationRecord", "HealthDocumentRecord", "WellnessRecord")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned_files(root, fetch, core):
    entries = json.loads((root / "sources.json").read_bytes())["files"]
    result = {}
    for entry in entries:
        name, url = entry["path"], entry["url"]
        if core and name in (SCHEMA, ENV, *GUIDES.values()):
            continue
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()) and path.parent.name == "upstream",
                f"Bad download destination {name}")
        if path.exists():
            data = path.read_bytes()
        elif fetch:
            import requests
            target = urlsplit(url)
            require(target.scheme == "https" and target.hostname in
                    {"docs.abdm.gov.in", "nrces.in", "hl7.org", "spec.openapis.org",
                     "schema.postman.com"}, f"Unexpected source {url}")
            response = requests.get(url, timeout=45, allow_redirects=False)
            require(response.status_code == 200, f"{url} returned HTTP {response.status_code}")
            data = response.content
        else:
            raise FileNotFoundError(f"Missing {name}. Run python standards/check.py --fetch")
        require(len(data) == entry["bytes"] and hashlib.sha256(data).hexdigest() == entry["sha256"],
                f"Source changed: {name}. Review the upstream version before replacing the pin.")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(data)
        result[name] = data
    return result


def postman_requests(group):
    for item in group["item"]:
        if "request" in item:
            yield item["request"]
        else:
            yield from postman_requests(item)


def route(path):
    # M1 path keys distinguish several workflows on one URL using #suffixes.
    return re.sub(r"\{[^}]+\}|:[^/]+", "{}", path.split("#")[0])


def compare_routes(spec, collection, module):
    require(spec["openapi"] == "3.1.1" and spec["info"]["x-abdm-module"] == module,
            f"Unexpected {module} specification")
    require(collection["info"]["schema"].endswith("/v2.1.0/collection.json"), "Postman version")
    expected = Counter((method.upper(), route(path)) for path, methods in spec["paths"].items()
                       for method in methods)
    found = Counter()
    for request in postman_requests(collection):
        url = request["url"]["raw"].split("?")[0]
        prefix = "{{abhaUrl}}" if module == "M1" else "{{hprUrl}}"
        if module == "M1" and url.startswith("{{gatewayUrl}}"):
            prefix = "{{gatewayUrl}}"
        require(url.startswith(prefix + "/"), f"Unexpected {module} Postman base")
        found[(request["method"], route(url[len(prefix):]))] += 1
    if module == "M1":
        expected[("POST", "/api/hiecm/gateway/v3/sessions")] += 1
    require(found == expected, f"{module} route mismatch: missing {expected-found}, extra {found-expected}")
    print(f"{module}: {len(spec['paths'])} OpenAPI paths, {found.total()} Postman requests checked")


def resolve(spec, node):
    if "$ref" in node:
        ref = node["$ref"]
        require(ref.startswith("#/components/schemas/"), f"Unexpected reference {ref}")
        return spec["components"]["schemas"][ref.split("/")[-1]]
    return node


def check_refs(spec, node):
    if isinstance(node, list):
        for item in node:
            check_refs(spec, item)
    elif isinstance(node, dict):
        resolve(spec, node)
        for item in node.values():
            check_refs(spec, item)


def type_name(node):
    if "$ref" in node:
        return node["$ref"].split("/")[-1]
    if node.get("type") == "array":
        return type_name(node["items"]) + "[]"
    return node.get("type", "unspecified")


def fields(spec, schema, parent=""):
    if schema.get("type") == "array":
        yield from fields(spec, schema["items"], parent + "[]")
        return
    schema = resolve(spec, schema)
    for key, field in schema.get("properties", {}).items():
        path = f"{parent}.{key}" if parent else key
        required = "yes" if key in schema.get("required", ()) else ""
        yield path, type_name(field), required
        yield from fields(spec, field, path)


def body_schema(body):
    content = body["content"]
    require(len(content) == 1, "Select the content type before indexing this operation")
    return next(iter(content.values()))["schema"]


def field_rows(spec, paths):
    yield "method", "endpoint", "body", "field", "type_or_component", "required_in_parent"
    for path in paths:
        (method, op), = spec["paths"][path].items()
        for label, body in [("request", op.get("requestBody")), ("200", op["responses"]["200"])]:
            if body:
                for row in fields(spec, body_schema(body)):
                    yield method.upper(), path, label, *row


def master_data(spec):
    rows = [("registry", "method", "endpoint", "path_or_query", "body", "response_200", "has_example")]
    examples = {}
    for path, methods in sorted(spec["paths"].items()):
        for method, op in methods.items():
            tag = op["tags"][0]
            if tag not in ("Utility", "Utilities", "Util"):
                continue
            require(op.get("security", spec["security"]) == [{"bearerAuth": []}],
                    f"Review master-data access conditions for {path}")
            params = [p["name"] for p in op.get("parameters", []) if p["in"] in ("query", "path")]
            request = type_name(body_schema(op["requestBody"])) if "requestBody" in op else ""
            reply = op["responses"]["200"]
            example = next(iter(reply["content"].values())).get("example")
            if example is not None:
                examples[path] = example
            rows.append(("HFR" if tag == "Utilities" else "HPR", method.upper(), path,
                         " ".join(params), request, type_name(body_schema(reply)),
                         "yes" if example is not None else "no"))
    return rows, examples


def csv_text(rows):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue()


def example_issues(module, spec):
    """Compare static examples to their local body schemas. Record no personal data."""
    count = failures = 0
    for schema in spec.get("components", {}).get("schemas", {}).values():
        Draft202012Validator.check_schema(schema)
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            for label, body in [("request", op.get("requestBody")), ("200", op["responses"].get("200"))]:
                for media in (body or {}).get("content", {}).values():
                    if "schema" not in media:
                        continue
                    schema = media["schema"]
                    Draft202012Validator.check_schema(schema)
                    # Preserve the original document root for references to M4 components.
                    validator = Draft202012Validator(dict(schema, components=spec.get("components", {})))
                    samples = {k: v["value"] for k, v in media.get("examples", {}).items() if "value" in v}
                    if "example" in media:
                        samples["example"] = media["example"]
                    for name, sample in samples.items():
                        count += 1
                        errors = list(validator.iter_errors(sample))
                        failures += bool(errors)
                        for error in errors:
                            detail = error.validator_value
                            if error.validator == "required":
                                detail = " ".join(k for k in detail if k not in error.instance)
                            yield module, method.upper(), path, label, name, error.json_path, error.validator, detail
    print(f"{module}: {failures} of {count} inline request or 200 examples disagree with their schema")


def indexes(m1, m4):
    for registry, paths in ENDPOINTS.items():
        spec = m1 if registry == "abha" else m4
        yield f"{registry}/fields.csv", csv_text(field_rows(spec, paths))
    rows, examples = master_data(m4)
    yield "master_data/operations.csv", csv_text(rows)
    yield "master_data/examples.json", json.dumps(examples, indent=2, ensure_ascii=False) + "\n"
    print(f"{len(rows)-1} master operations, {len(examples)} published example responses")
    issues = [("module", "method", "path_key", "body", "example", "field", "rule", "expected")]
    for module, spec in [("M1", m1), ("M4", m4)]:
        issues.extend(example_issues(module, spec))
    yield "example_issues.csv", csv_text(issues)


def check_guide(data, version):
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as guide:
        def read(name):
            return json.load(guide.extractfile("package/" + name + ".json"))

        package = read("package")
        require(package["name"] == "ndhm.in" and package["version"] == version
                and package["fhirVersions"] == ["4.0.1"], "Unexpected guide metadata")
        for profile in PROFILES:
            resource = read("StructureDefinition-" + profile)
            require(resource["url"] == "https://nrces.in/ndhm/fhir/r4/StructureDefinition/" + profile
                    and resource["version"] == version, f"Unexpected profile {profile}")
        codes = read("CodeSystem-ndhm-identifier-type-code")["concept"]
        require({"ABHA", "HPID"} <= {c["code"] for c in codes}, "Review identifier type codes")
        example = read("example/Bundle-OPConsultNote-example-05")
        resources = {item["resource"]["resourceType"]: item["resource"] for item in example["entry"]}
        for kind, system in [("Patient", "healthid"), ("Practitioner", "doctor"), ("Organization", "facility")]:
            require(any(i["system"] == f"https://{system}.ndhm.gov.in" for i in resources[kind]["identifier"]),
                    f"{version}: review example identifier system for {kind}")
    print(f"ndhm.in#{version}: {len(PROFILES)} profiles and consultation example checked")


def verify(root=ROOT, *, fetch=False, core=False, build=False):
    files = pinned_files(root, fetch, core)
    print(f"{len(files)} pinned downloads verified")
    m1, m4 = json.loads(files[ABHA]), json.loads(files[NHPR])
    openapi = Draft202012Validator(json.loads(files["tools/upstream/openapi-3.1.json"]))
    postman = Draft4Validator(json.loads(files["tools/upstream/postman-2.1.json"]))
    for module, spec in [("M1", m1), ("M4", m4)]:
        check_refs(spec, spec)
        collection = json.loads(files[f"postman/upstream/hiecm-{module.lower()}.postman_collection.json"])
        openapi.validate(spec)
        postman.validate(collection)
        compare_routes(spec, collection, module)
    for name, content in indexes(m1, m4):
        path = root / name
        if build:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        require(path.read_text(encoding="utf-8") == content, f"{name} differs from the contract")
    if core:
        print("Core only. Skipped FHIR archives and the Postman environment.")
        return
    env = {e["key"]: e["value"] for e in json.loads(files[ENV])["values"]}
    for field in ("clientId", "clientSecret", "accessToken"):
        require(not env[field], f"Expected an empty {field} in the environment template")
    for key, spec in [("abhaUrl", m1), ("hprUrl", m4)]:
        require(env[key] == spec["servers"][0]["url"], f"Sandbox URL mismatch for {key}")
    with zipfile.ZipFile(io.BytesIO(files[SCHEMA])) as archive:
        require("Bundle" in json.loads(archive.read("fhir.schema.json"))["definitions"], "R4 Bundle missing")
    for version, path in GUIDES.items():
        check_guide(files[path], version)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Restore missing pinned sources over HTTPS")
    parser.add_argument("--core", action="store_true", help="Verify only references committed to Git")
    parser.add_argument("--build", action="store_true", help="Regenerate field and master data indexes")
    verify(**vars(parser.parse_args()))
