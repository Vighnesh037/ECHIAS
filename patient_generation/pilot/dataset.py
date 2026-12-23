"""Join fictional clinical events to frozen V2 registration and visit data."""
import json
from datetime import date
from hashlib import sha256
from pathlib import Path

from government.registry.cohort import index, read_source, select
from government.registry.mapping import check_review, project
from .consultation import RegistryConsultation

ROOT = Path(__file__).resolve().parent
RECORDS = ROOT / "records"
COHORT = ROOT / "cohort"


def encode(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def clinical_record(event, source, dob):
    key = source["context_id"]
    if event["synthetic"] is not True or event["source_v2"] != source:
        raise ValueError(f"Clinical source differs from the frozen registry for {key}")
    day = date.fromisoformat(source["visit_date"])
    age = day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
    if event["age_years"] != age:
        raise ValueError(f"Wrong age at {key}")
    roles = {"reviewing_specialist": "DiagnosticReportRecord", "consulting_specialist": "OPConsultRecord"}
    if (event["performing_diagnostic_site"] is not None
            or roles.get(event["clinician_role"]) != event["suggested_document"]):
        raise ValueError(f"Unexpected report provenance at {key}")
    index(event["observations"], "observation_id", key + "-O[0-9]{2}")
    index(event["history_updates"], "fact_id", key + "-F[0-9]{2}")
    for item in event["history_updates"]:
        start = item["event_date"] or ""
        end = item.get("discharge_date", start)
        if item["recorded_on"] != source["visit_date"] or not start <= end <= item["recorded_on"]:
            raise ValueError(f"Invalid chronology for {item['fact_id']}")
    # Only the visit can supply clinical data. A retrospective summary would leak later facts.
    return dict(event, date=source["visit_date"])


def registry():
    inputs = read_source()
    cohort = select(inputs)
    tables, _ = project(cohort)
    check_review(cohort, tables["visits"], inputs["ECHIAS_Pilot_Visits"])
    return cohort, tables, {r["context_id"]: r for r in inputs["ECHIAS_Pilot_Visits"]}


def _build_case(case, cohort, tables, source):
    key = case["patient"]["patient_id"]
    if case["synthetic"] is not True or key not in cohort.patients:
        raise ValueError("Expected a synthetic V2 patient")
    expected = dict(cohort.patients[key], ABHANumber=cohort.identifiers[key]["number"],
                    preferredAbhaAddress=cohort.identifiers[key]["address"])
    if case["patient"] != expected:
        raise ValueError(f"Demographics differ from the frozen registry for {key}")
    patient, = (row for row in tables["patients"] if row["kit_patient_id"] == key)
    patient = dict(patient, gender={"F": "female", "M": "male"}[cohort.patients[key]["gender"]])
    visits = [row for row in tables["visits"] if row["patient_id"] == patient["patient_id"]]
    events = {e["source_v2"]["context_id"]: e for e in case["visits"]}
    if (len(events) != len(case["visits"]) or {v["context_id"] for v in visits} != events.keys()):
        raise ValueError(f"Case must match all and only the visits of {key}")
    doctors = {d["doctor_id"]: d for d in tables["doctors"]}
    sites = {h["hospital_id"]: h for h in tables["hospitals"]}
    files, documents = {}, []
    for visit in visits:
        doctor, hospital = doctors[visit["doctor_id"]], sites[visit["hospital_id"]]
        context = visit["context_id"]
        record = clinical_record(events[context], source[context], date.fromisoformat(patient["birth_date"]))
        bundle = RegistryConsultation(record, patient, hospital, doctor, visit).build()
        filename = visit["planned_file"]
        if filename in files or filename != f"providers/{hospital['hip_id'].lower()}/data/Bundle-{bundle['id']}.json":
            raise ValueError(f"Unexpected document destination: {filename}")
        data = files[filename] = encode(bundle)
        documents.append({
            "date": visit["visit_date"], "context_id": visit["context_id"],
            "title": record["title"], "profile": "OPConsultRecord",
            "measurements": len(record["observations"]), "history_updates": len(record["history_updates"]),
            "document_id": visit["planned_document_id"], "hip_id": hospital["hip_id"],
            "hospital": hospital["hospital_name"], "facility_id": hospital["facility_id"],
            "doctor": doctor["doctor_name"], "hpid": doctor["hpid"], "specialty": doctor["specialty_label"],
            "local_patient_ref": visit["local_patient_ref"], "file": filename,
            "sha256": sha256(data).hexdigest(),
        })
    return files, {
        "kit_patient_id": key,
        "patient_id": patient["patient_id"], "abha_number": patient["abha_number"],
        "name": patient["name"], "birth_date": patient["birth_date"], "documents": documents,
    }


SOURCE_INFO = {"synthetic": True, "dataset": "echias-kit-42-v2", "history_source": "ECHIAS_Clinical_History_v3"}


def build(case=None):
    """Retain the original, independently reproducible five-document example."""
    if case is None:
        case = json.loads((ROOT / "case.json").read_bytes())
    files, patient = _build_case(case, *registry())
    files["manifest.json"] = encode({**SOURCE_INFO, **patient})
    return files


def read_pilot(root=ROOT):
    pins = json.loads((root / "source_hashes.json").read_bytes())["files"]
    paths = [root / "case.json", *sorted((root / "histories").glob("*.json")), root / "queries.json"]
    if {p.relative_to(root).as_posix() for p in paths} != pins.keys():
        raise ValueError("Missing or unexpected V3 source file")
    cases = {}
    for path in paths:
        data = path.read_bytes()
        if sha256(data).hexdigest() != pins[path.relative_to(root).as_posix()]:
            raise ValueError(f"V3 checksum mismatch for {path.name}")
        if path.name == "queries.json":
            continue
        case = json.loads(data)
        key = case["patient"]["patient_id"]
        if key in cases or key != ("SIM-P000114" if path.name == "case.json" else path.stem):
            raise ValueError(f"Duplicate or misplaced V3 history for {key}")
        cases[key] = case
    return cases


def build_cohort():
    """Produce one self-contained document per frozen visit, keyed by context and HIP."""
    cohort, tables, source = registry()
    cases = read_pilot()
    if cases.keys() != cohort.patients.keys():
        raise ValueError("V3 patients differ from the V2 pilot")
    files, patients = {}, []
    visits = {row["context_id"]: row for row in tables["visits"]}
    for key, case in sorted(cases.items()):
        documents, patient = _build_case(case, cohort, tables, source)
        if files.keys() & documents.keys():
            raise ValueError(f"Duplicate document path for {key}")
        events = {event["source_v2"]["context_id"]: event for event in case["visits"]}
        for doc in patient["documents"]:
            visit, event = visits[doc["context_id"]], events[doc["context_id"]]
            doc.update(doctor_id=visit["doctor_id"], hospital_id=visit["hospital_id"],
                       visit_kind=event["visit_kind"], clinician_role=event["clinician_role"],
                       suggested_document=event["suggested_document"])
        patients.append(patient)
        files.update(documents)
    if len(files) != len(source) or files.keys() != {row["planned_file"] for row in source.values()}:
        raise ValueError("V3 documents differ from the planned V2 visits")
    files["manifest.json"] = encode({**SOURCE_INFO, "patients": patients})
    return files
    return files


def verify(root, files):
    """Reject stale files and identity swaps before handing the inventory to the validator."""
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != files.keys():
        raise ValueError(f"Unexpected or missing files in {root}: {sorted(actual ^ files.keys())}")
    paths = []
    for name, data in files.items():
        path = root / name
        if path.read_bytes() != data:
            raise ValueError(f"Document differs from the expected registry or clinical data: {name}")
        if name != "manifest.json":
            paths.append(path)
    return paths


def export(root, files):
    """Write a fresh standalone export. Never replace edited clinical documents."""
    if not root.exists():
        root.mkdir(parents=True)
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as stream:
                stream.write(data)
    return verify(root, files)
