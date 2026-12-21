import json

import pytest

from patient_generation.generate import DATASET, generate
from patient_generation.inventory import build_manifest
from providers.config import HIP_NUMBERS, ROOT, data_directory


def references(node):
    if isinstance(node, list):
        for item in node:
            yield from references(item)
    elif isinstance(node, dict):
        if "reference" in node:
            yield node["reference"]
        for value in node.values():
            yield from references(value)


def test_regenerate_all_fixtures(tmp_path):
    paths = generate(tmp_path)
    assert len(set(paths)) == 18
    context_path = tmp_path / "care_contexts.json"
    index_paths = [context_path, *(data_directory(n, tmp_path) / "documents.json" for n in HIP_NUMBERS)]
    first = {path: path.read_bytes() for path in [*paths, *index_paths]}
    generate(tmp_path)
    assert all(path.read_bytes() == content for path, content in first.items())
    assert len(build_manifest(tmp_path)["providers"]) == 4

    contexts = json.loads(first[context_path])
    assert contexts == json.loads((ROOT / "care_contexts.json").read_text(encoding="utf-8"))
    assert contexts["patients"]["P5"] == [
        {"hip_id": "HIP-1", "document_id": "SYN-P5-HIP1-OPConsultRecord-01"},
        {"hip_id": "HIP-3", "document_id": "SYN-P5-HIP3-OPConsultRecord-01"},
    ]
    supplied = json.loads((DATASET / "manifest.json").read_text(encoding="utf-8"))
    source_cases = {item["file"]: item for item in supplied["bundles"]}
    for path in paths:
        bundle = json.loads(first[path])
        hip = int(bundle["id"].split("-")[2][3:])
        installed = data_directory(hip) / path.name
        assert bundle == json.loads(installed.read_text(encoding="utf-8-sig"))
        entries = bundle["entry"]
        urls = {entry["fullUrl"] for entry in entries}
        assert len(urls) == len(entries)
        assert set(references(entries)) <= urls
        if path.name in source_cases:
            case = source_cases.pop(path.name)
            assert case["bundle_id"] == bundle["id"]
            assert case["resources"] == len(entries)
    assert not source_cases

def test_manifest_detects_stale_care_context(tmp_path):
    generate(tmp_path)
    path = tmp_path / "care_contexts.json"
    contexts = json.loads(path.read_text(encoding="utf-8"))
    contexts["patients"]["P5"].pop()
    path.write_text(json.dumps(contexts), encoding="utf-8")
    with pytest.raises(ValueError, match="Care-context"):
        build_manifest(tmp_path)
