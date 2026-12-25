"""Reproducible offline export and byte-for-byte verification."""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from clinical.validate_dataset import file_hash
from government.registry.__main__ import csv_bytes
from government.registry.cohort import SOURCE
from patient_generation.pilot.dataset import ROOT, encode
from patient_generation.synthea import REFERENCE_DAY, SYNTHEA_VERSION
from . import postgres, scenarios, probes
from .documents import check_bundle, patients
from .registry import CUTOFF, prepare, require
from .validation import check_r4, inventory_hash, GUIDE_DIGEST, SCHEMA_SHA256

VERSION = "echias-longitudinal-4.0"
BASE = Path(__file__).resolve().parent


def lines(rows):
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows).encode()


def source_hashes():
    return dict(kit=json.loads((SOURCE / "sha256.json").read_bytes()),
                pilot=json.loads((ROOT / "source_hashes.json").read_bytes())["files"],
                pilot_receipt=file_hash(ROOT / "cohort-validation-6.5.0.json"),
                standards=file_hash(BASE.parents[1] / "standards/sources.json"),
                schema=SCHEMA_SHA256, guide=GUIDE_DIGEST)


def build(root, stage, *, write=False, schema=True):
    digests = {}

    def emit(name, data):
        path = root / name
        require(name not in digests and path.resolve().is_relative_to(root.resolve()), "Invalid path")
        if write:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        else:
            require(path.is_file() and not path.is_symlink() and path.read_bytes() == data, f"Changed {name}")
        digests[name] = sha256(data).hexdigest()

    tables, profiles, grouped = prepare(stage)
    registry = {key + ".csv": csv_bytes(rows) for key, rows in tables.items()}
    registry.update({key + ".json": encode(rows) for key, rows in profiles.items()})
    for name, data in registry.items():
        emit("registry/" + name, data)
    enrollments = probes.enroll(tables["patients"])
    emit("biometrics/enrollment.jsonl", lines(enrollments))
    stimuli, answers = probes.probes(enrollments)
    emit("evaluation/probes.jsonl", lines(stimuli))
    emit("truth/probes.jsonl", lines(answers))
    docs = {d["doctor_id"]: d for d in tables["doctors"]}
    sites = {h["hospital_id"]: h for h in tables["hospitals"]}
    roles = {a["role_id"]: a for a in tables["affiliations"]}
    routes, indexes, seen, slots = [], defaultdict(list), set(), set()
    types, counts, courses = Counter(), Counter(), Counter()
    hashes = {}
    for patient, case, pairs in patients(tables, profiles, grouped):
        key = patient["kit_patient_id"]
        rows = [row for row, _ in pairs]
        require(len(rows) == 5 and len({r["hip_id"] for r in rows}) == 2, "Fragmentation failure")
        require(all(a["available_at"] < b["start"] for a,b in zip(rows, rows[1:])), "Visit order")
        courses[case.get("course", "V3")] += 1
        emit(f"source/{key}.json", encode(case))
        oracle = scenarios.ground_truth(patient, case, rows)
        emit(f"truth/patients/{key}.json", encode(oracle))
        medication = {}
        for (row, raw), event in zip(pairs, case["visits"], strict=True):
            doctor, site = docs[row["doctor_id"]], sites[row["hospital_id"]]
            role = roles[row["role_id"]]
            require((role["doctor_id"], role["hospital_id"]) == (row["doctor_id"], row["hospital_id"])
                    and role["status"] == "ACTIVE" and all(
                        x["simulated_from"] <= row["visit_date"] <= x["simulated_until"]
                        for x in (site, doctor, role)), "Invalid clinical affiliation")
            if row["source"] == "V4":
                slot = (row["doctor_id"], row["start"])
                require(slot not in slots, "Overlapping consultations")
                slots.add(slot)
                require(doctor["specialty_label"] in ("Family Medicine",
                        "Paediatrics" if event["age_years"] < 18 else "General Medicine"), "Unsafe rotation")
                for f in event["history_updates"]:
                    if f["kind"] == "medication":
                        if f["status"] in ("completed", "stopped"):
                            require(medication.get(f["label"]) == "active", "Missing prior course")
                        medication[f["label"]] = f["status"]
                    if f["kind"] == "obstetric_history":
                        require(patient["gender"] == "female" and 23 <= event["age_years"] <= 40,
                                "Inconsistent obstetric history")
            bundle = json.loads(raw)
            if schema:
                check_r4(bundle, row["context_id"])
            urls = check_bundle(bundle, row, patient, doctor, site, event)
            require(seen.isdisjoint(urls), "Repeated document-local resource id")
            seen.update(urls)
            require(not any(k in raw for k in (b'"features"', b'"template_ref"', b'"private_key"',
                    b'"password"', b'Bearer ', b'"expect_latest"', b'"retrospective_summary"')), "Forbidden content")
            types.update(e["resource"]["resourceType"] for e in bundle["entry"])
            counts.update(measurements=len(event["observations"]), history_updates=len(event["history_updates"]))
            emit(row["file"], raw)
            hashes[row["file"]] = row["sha256"]
            indexes[row["hip_id"]].append({k:row[k] for k in (
                "document_id","context_id","local_patient_ref","version","available_at","file","sha256")})
            routes.append(row)
    for field in ("context_id", "document_id", "file"):
        require(len({r[field] for r in routes}) == len(routes), f"Nonunique {field}")
    require(len(indexes) == 10 and len(routes) == len(grouped)*5, "Incomplete HIP coverage")
    for hip, items in indexes.items():
        emit(f"providers/{hip.lower()}/inventory.json", encode(items))
    emit("encounters.csv", csv_bytes(routes))
    emit("care_contexts.json", encode([{k:r[k] for k in (
        "context_id","patient_id","hospital_id","hip_id","local_patient_ref","document_id",
        "version","available_at","file","sha256")} for r in routes]))
    emit("truth/v3-queries.json", (ROOT / "queries.json").read_bytes())
    for name, factory in (("faults", scenarios.overlays), ("controls", scenarios.controls)):
        stimuli, answers = factory(routes)
        require([s["id"] for s in stimuli] == [s["id"] for s in answers], "Fixture mismatch")
        emit(f"evaluation/{name}.jsonl", lines(stimuli))
        emit(f"truth/{name}.jsonl", lines(answers))
        counts[name] = len(stimuli)
    vectors = {(r["patient_id"], r["finger"]): r["features"] for r in enrollments}
    seed = postgres.projected(registry, routes, vectors)
    counts.update({name: len(rows) for name, rows in tables.items()})
    counts.update(templates=len(enrollments), encounters=len(routes), documents=len(hashes),
                  hips=len(indexes), probes=11, v3_queries=14)
    manifest = dict(dataset=VERSION, schema_version=1, stage=stage, synthetic=True, seed=42,
                    reference_date=CUTOFF, history_model="V3 + V4 programmatic outpatient scenarios",
                    synthea=dict(reference_pipeline=SYNTHEA_VERSION, reference_day=REFERENCE_DAY, native_output=False),
                    fhir="4.0.1", profiles="ndhm.in#6.5.0", terminology="offline -tx n/a",
                    sources=source_hashes(), counts=dict(counts), courses=dict(courses),
                    assignments=dict(Counter(r["assignment"] for r in routes)), resources=dict(types),
                    providers={hip:len(items) for hip, items in indexes.items()},
                    inventory_sha256=inventory_hash(hashes), files=dict(sorted(digests.items())))
    emit("manifest.json", encode(manifest))
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    require(actual == digests.keys(), "Missing or extra files")
    return manifest, seed
