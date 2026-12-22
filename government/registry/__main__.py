"""Reproduce or check the offline registry fixtures without overwriting an export."""
import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from .cohort import ROOT, SOURCE, read_source, select
from .contracts import OPERATIONS
from .mapping import check_review, project


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def csv_bytes(rows):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def build(*, full=False, source=SOURCE):
    inputs = read_source(source)
    cohort = select(inputs, full=full)
    tables, profiles = project(cohort)
    check_review(cohort, tables["visits"], inputs["ECHIAS_Pilot_Visits"])
    files = {name + ".csv": csv_bytes(rows) for name, rows in tables.items()}
    files.update({name + ".json": json_bytes(value) for name, value in profiles.items()})
    names = {x["hospital_id"]: x["hospital_name"] for x in tables["hospitals"]}
    visits = Counter(v["hospital_id"] for v in tables["visits"])
    doctors = Counter(d["primary_hospital_id"] for d in tables["doctors"])
    files["manifest.json"] = json_bytes({
        "dataset": "echias-kit-42-v2", "selection": "full" if full else "pilot",
        "synthetic": True, "live_registry_verified": False, "contains_fhir_documents": False,
        "counts": {name: len(rows) for name, rows in tables.items()},
        "hospitals": [{"hospital_name": name, "hospital_id": key, "primary_doctors": doctors[key],
                       "visits": visits[key]} for key, name in names.items()],
        "openapi_checks": {name + ".json": f"{method.upper()} {route} {part}"
                           for name, (_, route, method, part) in OPERATIONS.items()},
        "unresolved": {
            "abha": ["location master codes", "mobile verification"],
            "hpr": ["registration validity", "categories", "medicine systems", "councils",
                    "courses", "institutions", "specialties"],
            "hfr": ["facility managers", "LGD reconfirmation", "facility types",
                    "services", "operational and registry status"],
        },
        "sha256": {name: sha256(data).hexdigest() for name, data in files.items()},
    })
    return files


def verify(directory, files):
    if not directory.is_dir() or {p.name for p in directory.iterdir()} != files.keys():
        raise ValueError(f"Missing or unexpected files in {directory}")
    for name, data in files.items():
        path = directory / name
        if not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"Export mismatch: {path}")


def export(directory, files):
    if directory.exists():
        verify(directory, files)
        return
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as temp:
        staging = Path(temp) / "registry"
        staging.mkdir()
        for name, data in files.items():
            (staging / name).write_bytes(data)
        verify(staging, files)
        staging.rename(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Select all 1,000 patients")
    parser.add_argument("--source", type=Path, default=SOURCE, help="Matching generated CSV directory")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--out", type=Path, help="Write into a new directory, or verify an identical one")
    action.add_argument("--check", type=Path, help="Verify an existing export without writing")
    args = parser.parse_args()
    default = ROOT.parents[1] / ".echias_datasets" / "registry-full" if args.full else ROOT / "pilot"
    target = args.out or args.check or default
    try:
        files = build(full=args.full, source=args.source)
        if args.out:
            export(target, files)
        verify(target, files)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    report = json.loads(files["manifest.json"])
    print(f"Verified synthetic {report['selection']} in {target}")
    print(report["counts"])
    for row in report["hospitals"]:
        print(f"{row['hospital_name']} ({row['hospital_id']})  "
              f"{row['primary_doctors']} primary doctors, {row['visits']} visits")


if __name__ == "__main__":
    main()
