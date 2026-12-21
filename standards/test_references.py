"""Offline regression tests for the pinned public files and their interpretation."""
import csv
import json
from collections import Counter

import pytest
from jsonschema import Draft202012Validator

from standards import check


def table(path):
    with (check.ROOT / path).open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_committed_contracts():
    check.verify(core=True)


def test_catalog_integrity():
    data = table("master_data/operations.csv")
    assert Counter(row["registry"] for row in data) == {"HPR": 24, "HFR": 10}
    assert sum(row["has_example"] == "yes" for row in data) == 12
    assert {row["role"] for row in table("master_data/hpid_roles.csv")} == {"1", "2", "3"}
    districts = table("master_data/kerala_districts.csv")
    by_code = {d["districtLGDCode"]: d["districtName"] for d in districts}
    assert {d["stateLGDCode"] for d in districts} == {"32"}
    assert len(districts) == len(by_code) == 14
    assert by_code["561"] == "Kozhikode" and "591" not in by_code
    children = table("master_data/kerala_subdistricts.csv")
    assert len({d["subDistrictLGDCode"] for d in children}) == len(children) == 8
    assert all(d["districtLGDCode"] in by_code for d in children)


def test_preserve_contract_differences():
    def response_fields(registry, endpoint):
        return {r["field"]: r["type_or_component"] for r in table(f"{registry}/fields.csv")
                if r["body"] == "200" and r["endpoint"] == endpoint}

    assert response_fields("abha", "/abha/api/v3/profile/account")["ABHANumber"] == "string"
    assert response_fields("hpr", "/v1/account/information")["categorySubId"] == "integer"
    assert response_fields("hpr", "/v1/search/searchByHprId/{hprId}")["subCategoryId"] == "string"
    lookup = response_fields("hpr", "/apis/v1/doctors/fetch-professional-info")
    assert lookup["practitioners"] == "object"
    assert not any(k.startswith("practitioners.") for k in lookup)
    request = {r["field"]: r["type_or_component"] for r in table("hpr/fields.csv")
               if r["endpoint"].endswith("/register-professional-new") and r["body"] == "request"}
    key = "practitioner.currentWorkDetails.facilityDeclarationData"
    assert request[key] == "FacilityDeclarationDataDTO"
    assert request[key + ".facilityId"] == "string"
    search = response_fields("hfr", "/FacilityManagement/v1.5/facility/search")
    assert search["facilities[].facilityId"] == "string"


def test_registration_descriptions_are_stricter_than_some_schemas():
    schemas = json.loads((check.ROOT / check.NHPR).read_bytes())["components"]["schemas"]
    bridge = schemas["BridgeAddUpdateRequestDTO"]["properties"]["facilityId"]
    # The upstream pattern alone accepts a too-short value. Never infer issuance from this.
    assert Draft202012Validator(bridge).is_valid("IN1")
    assert "12 characters" in bridge["description"]
    assert "6-digit" in schemas["AddressFilterRequest"]["properties"]["facilityId"]["description"]
    assert not Draft202012Validator(schemas["SearchFacilityRequestDTO"]).is_valid({"page": 1})


def test_count_known_discrepancies_by_example():
    rows = table("example_issues.csv")
    assert {r["module"] for r in rows} == {"M1"}
    assert len({(r["path_key"], r["example"], r["body"]) for r in rows}) == 11
    assert len(rows) == 15


def test_changed_file_is_never_replaced(tmp_path):
    (tmp_path / "sources.json").write_bytes((check.ROOT / "sources.json").read_bytes())
    path = tmp_path / check.ABHA
    path.parent.mkdir(parents=True)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Source changed"):
        check.pinned_files(tmp_path, fetch=True, core=True)
    assert path.read_bytes() == b"changed"


def test_collection_with_one_missing_request_fails():
    doc = json.loads((check.ROOT / check.NHPR).read_bytes())
    collection = json.loads((check.ROOT / "postman/upstream/hiecm-m4.postman_collection.json").read_bytes())
    collection["item"][0]["item"].pop()
    with pytest.raises(ValueError, match="route mismatch"):
        check.compare_routes(doc, collection, "M4")
