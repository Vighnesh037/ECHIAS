"""Check offline projections against the pinned NHA operations, including field spelling."""
import json
from functools import lru_cache
from hashlib import sha256

from jsonschema import Draft202012Validator

from standards.check import ABHA, NHPR, ROOT, body_schema

OPERATIONS = {
    "abha": (ABHA, "/abha/api/v3/profile/account", "get", "200"),
    "hpr": (NHPR, "/v1/account/information", "get", "200"),
    "registration": (NHPR, "/apis/v1/doctors/register-professional-new", "post", "request"),
    "hfr": (NHPR, "/FacilityManagement/v1.5/facility/search", "post", "200"),
}


def _close_objects(schema):
    # The API allows extensions. For fixtures, reject typos and local metadata in API fields.
    if "properties" in schema:
        schema["additionalProperties"] = False
        for child in schema["properties"].values():
            _close_objects(child)
    if "items" in schema:
        _close_objects(schema["items"])


@lru_cache
def _spec(path):
    data = (ROOT / path).read_bytes()
    pins = json.loads((ROOT / "sources.json").read_bytes())["files"]
    expected = next(file["sha256"] for file in pins if file["path"] == path)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Changed OpenAPI source: {path}")
    spec = json.loads(data)
    for schema in spec.get("components", {}).get("schemas", {}).values():
        _close_objects(schema)
    return spec


@lru_cache
def validator(name):
    path, route, method, part = OPERATIONS[name]
    spec = _spec(path)
    op = spec["paths"][route][method]
    body = op["requestBody"] if part == "request" else op["responses"][part]
    schema = body_schema(body)
    _close_objects(schema)
    return Draft202012Validator(dict(schema, components=spec.get("components", {})))


def validate_profiles(profiles):
    for name in OPERATIONS:
        check = validator(name)
        # Account and registration files collect individual payloads. HFR has its own envelope.
        records = [profiles[name]] if name == "hfr" else profiles[name]
        for record in records:
            check.validate(record)
