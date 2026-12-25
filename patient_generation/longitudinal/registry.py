"""Project the pinned kit, retaining both planned and encounter-time assignments."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from random import Random

from government.registry.cohort import PILOT, read_source, select
from government.registry.mapping import check_review, project
from patient_generation.pilot.dataset import read_pilot

START = "2025-01-01"
CUTOFF = "2026-10-01"
END = "2099-12-31"
FINGERS = ("left_index", "right_index")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def age(dob, day):
    birth, visit = map(date.fromisoformat, (dob, day))
    return visit.year - birth.year - ((visit.month, visit.day) < (birth.month, birth.day))


def enrollment(patient, finger):
    rng = Random(f"echias-kit-42-v2/{patient}/{finger}")
    return [rng.random() for _ in range(16)]


def prepare(stage):
    require(stage in ("B", "C"), "Unknown cohort")
    source = read_source()
    kit = select(source, full=True)
    require(set(read_pilot()) == PILOT, "Pilot mismatch")
    require(len({r["district_code"] for r in kit.facilities.values()}) == len(kit.facilities),
            "Ambiguous district")
    for p in kit.patients.values():
        require(p["gender"] in ("F", "M") and p["birth_date"] < START, "Invalid demographics")

    # Assign on the entire plan before sampling. A person's documents must be stable at scale.
    cover = defaultdict(list)
    for key, doctor in kit.doctors.items():
        specialty = doctor["specialty"]
        require(specialty and doctor["qualification"], "Missing specialty or training")
        if specialty in ("Family Medicine", "General Medicine", "Paediatrics"):
            cover[specialty].append(key)
    slots, secondary, assignments = Counter(), set(), {}
    for row in kit.visits:
        key, day, planned = row["patient_id"], row["visit_date"], row["doctor_id"]
        site = kit.hips[row["hip_id"]]
        require(START <= day <= CUTOFF, "Visit outside simulation")
        if key in PILOT:
            author, start = planned, "10:00"
            basis = "frozen_v3"
        else:
            child = age(kit.patients[key]["birth_date"], day) < 18
            candidates = (cover["Paediatrics"] if child else cover["General Medicine"]) + cover["Family Medicine"]
            # Prefer the original author if appropriate, then the site's own doctors.
            author = min(candidates, key=lambda d: (d != planned, kit.primary[d] != site, slots[day, d], d))
            if kit.primary[author] != site:
                secondary.add((author, site))
            basis = ("compatible_primary" if author == planned else
                     "outpatient_reassignment" if kit.primary[author] == site else "remote_outpatient_cover")
            slot = slots[day, author]
            require(slot < 24, "Simulated outpatient capacity exceeded")
            start = (datetime.fromisoformat(day + "T08:00") + timedelta(minutes=30 * slot)).strftime("%H:%M")
            slots[day, author] += 1
        assignments[row["context_id"]] = (author, start, basis)

    tables, profiles = project(kit, secondary=sorted(secondary))
    check_review(kit, tables["visits"], source["ECHIAS_Pilot_Visits"])
    chosen = set(PILOT)
    by_home = defaultdict(list)
    for key, person in kit.patients.items():
        if key not in PILOT:
            by_home[person["home_district_code"]].append(key)
    rng = Random(42)
    for district in sorted(by_home):
        group = by_home[district]
        chosen.update(rng.sample(group, 9) if stage == "B" else group)
    patients = [p for p in tables["patients"] if p["kit_patient_id"] in chosen]
    tables["patients"] = patients
    ids = {p["patient_id"] for p in patients}
    numbers = {p["abha_number"] for p in patients}
    profiles["abha"] = [p for p in profiles["abha"] if p["ABHANumber"] in numbers]
    require(len(ids) == len(numbers) == len({p["scan_index"] for p in patients}) ==
            len(profiles["abha"]) == (100 if stage == "B" else 1000), "Identity collision")
    doctors = {d["kit_doctor_id"]: d for d in tables["doctors"]}
    roles = {}
    for link in tables["affiliations"]:
        doctor, site = link["doctor_id"], link["hospital_id"]
        roles[doctor, site] = f"ROLE-{doctor}-{site}"
        link.update(role_id=roles[doctor, site], simulated_from=START, simulated_until=END)
    for site in tables["hospitals"]:
        site.update(simulated_type="hospital", simulated_services="outpatient and remote review")
    for person in tables["doctors"] + tables["hospitals"]:
        require(person["validity"] == "UNRESOLVED" and not person["eligible_for_access"], "Standing drift")
        person.update(simulated_from=START, simulated_until=END)
    plans = [v for v in tables.pop("visits") if v["patient_id"] in ids]
    grouped = defaultdict(list)
    for plan in plans:
        author, time, basis = assignments[plan["context_id"]]
        doctor = doctors[author]
        grouped[plan["patient_id"]].append(dict(
            plan, planned_doctor_id=plan["doctor_id"], doctor_id=doctor["doctor_id"],
            doctor_name=doctor["doctor_name"], department=doctor["specialty_label"],
            role_id=roles[doctor["doctor_id"], plan["hospital_id"]], assignment=basis,
            start=plan["visit_date"] + "T" + time + ":00+05:30"))
    return tables, profiles, grouped
