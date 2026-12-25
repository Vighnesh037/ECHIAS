"""An isolated, local-only projection of the frozen V2 registry and V3 history pilot."""
import csv
import json
import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from io import StringIO
from pathlib import Path
from random import Random

from psycopg import sql

from backend.storage import connect
from government.registry.__main__ import build, verify
from government.registry.cohort import ROOT
from providers.pilot import load_pilot

CONFIG = Path(".env.pilot")
ENROLLMENT = Path(".echias_state/pilot/enrollment")
# Only this explicit simulation supplies registration standing. The source remains unresolved.
SIMULATED_EXPIRY = date(2099, 12, 31)


def configure():
    if not CONFIG.is_file():
        raise RuntimeError("Create the isolated pilot first with python -m database.setup --pilot")
    values = dict(line.split("=", 1) for line in CONFIG.read_text().splitlines())
    os.environ["ECHIAS_PG_PORT"] = values["ECHIAS_PG_PORT"]
    os.environ["ECHIAS_APP_PASSWORD"] = values["ECHIAS_APP_PASSWORD"]


@dataclass
class Pilot:
    registry: list
    operations: list

    def verify_loaded(self):
        """Fail closed on a stale seed, swapped sample or mismatched provider link."""
        for name, rows in (("registry", self.registry), ("operations", self.operations)):
            expected = defaultdict(list)
            for table, row in rows:
                if table != "login_state":
                    expected[table].append(row)
            with connect(name) as db:
                for table, values in expected.items():
                    # Expiry, suspension and credentials can change after enrollment.
                    count = {"accounts": 2, "doctors": 3, "hospitals": 2}.get(table, len(values[0]))
                    query = sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))
                    actual = [row[:count] for row in db.execute(query)]
                    if sorted(actual) != sorted(row[:count] for row in values):
                        raise ValueError(f"Pilot mismatch in {name}.{table}")
                if name == "operations" and db.execute("""
                    SELECT 1 FROM accounts a LEFT JOIN login_state s ON a.id=s.account
                    WHERE a.role IN ('hospital','super_admin')
                      AND (a.password_hash IS NULL OR s.account IS NULL)
                    """).fetchone():
                    raise ValueError("Incomplete pilot enrollment")


def load():
    """Validate inputs before writing anything. Only local keys join the two databases."""
    files = build()
    verify(ROOT / "pilot", files)
    catalog = load_pilot()
    return project_rows(files, catalog)


def project_rows(files, catalog):
    """Pure seed projection shared with the isolated, offline dataset compatibility check."""

    def rows(name):
        return list(csv.DictReader(StringIO(files[name + ".csv"].decode("utf-8"))))

    def profiles(name):
        return json.loads(files[name + ".json"])

    sites = {p["facilityId"]: p for p in profiles("hfr")["facilities"]}
    professionals = {p["hprIdNumber"]: p for p in profiles("hpr")}
    registrations = {}
    for registration in profiles("registration"):
        info = registration["practitioner"]["registrationAcademic"]["registrationData"]
        registrations[info[0]["registrationNumber"]] = registration
    identities = {p["ABHANumber"]: p for p in profiles("abha")}

    registry = []
    operations = [("accounts", ("ADMIN01", "super_admin", None, None)),
                  ("login_state", ("ADMIN01", 0, None, -1))]
    for site in rows("hospitals"):
        hospital, facility = site["hospital_id"], site["facility_id"]
        registry.append(("hospitals", (hospital, site["hospital_name"], SIMULATED_EXPIRY)))
        registry.append(("hfr_profiles", (hospital, site["kit_facility_id"], facility, site["hip_id"],
                                           sites[facility])))
        operations.append(("accounts", (hospital, "hospital", None, None)))
        operations.append(("login_state", (hospital, 0, None, -1)))
    for doctor in rows("doctors"):
        account, hpid = doctor["doctor_id"], doctor["hpid"]
        registry.append(("doctors", (account, doctor["doctor_name"], doctor["specialty_label"],
                                     False, SIMULATED_EXPIRY)))
        registry.append(("hpr_profiles", (account, doctor["kit_doctor_id"], hpid, professionals[hpid],
                                          registrations[doctor["registration"]])))
        operations.append(("accounts", (account, "doctor", None, None)))
    for link in rows("affiliations"):
        if link["status"] != "ACTIVE":
            raise ValueError("Unexpected pilot affiliation")
        registry.append(("affiliations", (link["doctor_id"], link["hospital_id"])))

    for person in rows("patients"):
        patient, number = person["patient_id"], person["abha_number"]
        registry.append(("patients", (patient, person["name"], date.fromisoformat(person["birth_date"]),
                                      person["contact"])))
        registry.append(("abha_profiles", (patient, person["kit_patient_id"], number, identities[number])))
        registry.append(("scan_indices", (int(person["scan_index"]), patient)))
        for finger in ("left_index", "right_index"):
            rng = Random(f"echias-kit-42-v2/{patient}/{finger}")
            registry.append(("biometrics", (patient, finger, [rng.random() for _ in range(16)])))

    for v in catalog.visits:
        operations.append(("provider_documents", (v.context_id, v.document_id, v.patient_id, v.hospital_id,
                                                   v.doctor_id, v.hip_id, v.local_patient_ref,
                                                   date.fromisoformat(v.visit_date), v.file, v.sha256)))
    return Pilot(registry, operations)
