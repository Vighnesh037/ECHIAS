"""Select whole patient histories from the frozen full-size registry kit."""
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source"
PILOT = frozenset({
    "SIM-P000063", "SIM-P000103", "SIM-P000153", "SIM-P000683", "SIM-P000973",
    "SIM-P000114", "SIM-P000124", "SIM-P000154", "SIM-P000284", "SIM-P000744",
})


@dataclass(frozen=True)
class Cohort:
    patients: dict
    doctors: dict
    facilities: dict
    hips: dict  # HIP -> kit facility ID
    primary: dict  # doctor -> kit facility ID
    visits: list
    identifiers: dict  # kit ID -> v2 external number and address


def read_source(directory=SOURCE):
    pins = json.loads((SOURCE / "sha256.json").read_bytes())
    tables = {}
    for filename, digest in pins.items():
        name = Path(filename).stem
        path = directory / filename
        # The original generated folder only contains the six underlying tables.
        if name in ("crosswalk", "ECHIAS_Pilot_Visits") and not path.exists():
            path = SOURCE / filename
        data = path.read_bytes().replace(b"\r\n", b"\n")
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Source mismatch in {filename}. Use the frozen generated cohort.")
        tables[name] = list(csv.DictReader(StringIO(data.decode("utf-8"))))
    return tables


def index(rows, key, pattern):
    result = {}
    for row in rows:
        value = row[key]
        if not re.fullmatch(pattern, value) or value in result:
            raise ValueError(f"Invalid or duplicate {key}: {value}")
        result[value] = row
    return result


def external_ids(rows, patients, doctors, facilities):
    ids = index(rows, "local_id", r"SIM-[PDF][0-9]+")
    if ids.keys() != patients.keys() | doctors.keys() | facilities.keys():
        raise ValueError("Incomplete v2 crosswalk")
    numbers, addresses = set(), set()
    for key, row in ids.items():
        number, address = row["number"], row["address"]
        expected = "HFR" if key in facilities else "HPR" if key in doctors else "ABHA"
        if row["kind"] != expected or number in numbers:
            raise ValueError(f"Wrong registry or duplicate external ID for {key}")
        numbers.add(number)
        if expected == "HFR":
            if not re.fullmatch(r"IN[0-9]{10}", number):
                raise ValueError(f"Invalid facility ID for {key}")
        else:
            domain = "@hpr.abdm" if expected == "HPR" else "@abdm"
            if (not re.fullmatch(r"[0-9]{2}(-[0-9]{4}){3}", number)
                    or not address.endswith(domain) or address in addresses):
                raise ValueError(f"Invalid or duplicate identity for {key}")
            addresses.add(address)
    return ids


def select(tables, *, full=False):
    patients = index(tables["abha"], "patient_id", r"SIM-P[0-9]{6}")
    doctors = index(tables["hpr"], "doctor_id", r"SIM-D[0-9]{4}")
    index(tables["hpr"], "registration", r"SIM-REG-[0-9]+")
    facilities = index(tables["hfr"], "facility_id", r"SIM-F[0-9]{3}")
    ids = external_ids(tables["crosswalk"], patients, doctors, facilities)
    hips = {k: v["facility_id"] for k, v in index(tables["hip"], "hip_id", r"HIP[0-9]+").items()}
    if Counter(hips.values()) != Counter(facilities.keys()):
        raise ValueError("Expected exactly one provider per hospital")
    valid = {"G": {"C", "S"}, "P": {"P", "NP"}, "PP": {"P", "NP"}}
    for f in facilities.values():
        if f["ownershipSubTypeCode"] not in valid.get(f["ownershipCode"], set()):
            raise ValueError("Invalid facility ownership pair")
        if not f["facilityName"].strip() or int(f["beds"]) < 1:
            raise ValueError("Missing hospital name or capacity")
    links = index(tables["affiliations"], "doctor_id", r"SIM-D[0-9]{4}")
    primary = {k: v["facility_id"] for k, v in links.items() if v["status"] == "ACTIVE"}
    if primary.keys() != doctors.keys() or not set(primary.values()) <= facilities.keys():
        raise ValueError("Incomplete primary affiliations")

    contexts = index(tables["care_contexts"], "context_id", r"SIM-C[0-9]{7}")
    counts = defaultdict(Counter)
    owners, references = {}, {}
    for v in contexts.values():
        patient, hip, ref = v["patient_id"], v["hip_id"], v["local_patient_ref"]
        if patient not in patients or hip not in hips or primary.get(v["doctor_id"]) != hips[hip]:
            raise ValueError(f"Unknown patient or invalid provider assignment: {v['context_id']}")
        if date.fromisoformat(v["visit_date"]) <= date.fromisoformat(patients[patient]["birth_date"]):
            raise ValueError("Visit must follow birth")
        if (not ref or owners.setdefault((hip, ref), patient) != patient
                or references.setdefault((hip, patient), ref) != ref):
            raise ValueError("Conflicting provider-local patient reference")
        counts[patient][hip] += 1
    for key, patient in patients.items():
        sites = counts[key]
        if sorted(sites.values()) != [2, 3]:
            raise ValueError(f"Expected five visits across two providers for {key}")
        home, = (hip for hip in sites if sites[hip] == 3)
        if patient["home_district_code"] != facilities[hips[home]]["district_code"]:
            raise ValueError(f"Home location mismatch for {key}")

    chosen = patients.keys() if full else PILOT
    visits = sorted((v for v in contexts.values() if v["patient_id"] in chosen),
                    key=lambda v: (v["patient_id"], v["visit_date"], v["context_id"]))
    staff = doctors.keys() if full else {v["doctor_id"] for v in visits}
    sites = hips.keys() if full else {v["hip_id"] for v in visits}
    hospitals = {hips[key] for key in sites}
    sizes = (len(chosen), len(staff), len(hospitals), len(visits))
    if sizes != ((1000, 100, 10, 5000) if full else (10, 10, 3, 50)):
        raise ValueError(f"Unexpected cohort size: {sizes}")

    def subset(rows, keys):
        return {k: rows[k] for k in sorted(keys)}

    return Cohort(subset(patients, chosen), subset(doctors, staff), subset(facilities, hospitals),
                  subset(hips, sites), subset(primary, staff), visits,
                  subset(ids, chosen | staff | hospitals))
