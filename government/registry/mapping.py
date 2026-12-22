"""Build named local crosswalks and keep the separate M1/M4 payloads free of local keys."""
from datetime import date

from .cohort import Cohort, index
from .contracts import validate_profiles


def demographics(row):
    first, last = row["name"].split()
    return dict(name=row["name"], firstName=first, lastName=last, gender=row["gender"])


def patient_records(key, row, identity, location):
    n = int(key.removeprefix("SIM-P"))
    dob = date.fromisoformat(row["birth_date"])
    profile = dict(ABHANumber=identity["number"], preferredAbhaAddress=identity["address"],
                   **demographics(row), yearOfBirth=str(dob.year), monthOfBirth=f"{dob.month:02d}",
                   dayOfBirth=f"{dob.day:02d}", stateName=location["stateName"],
                   districtName=location["districtName"], kycVerified=False)
    local = dict(patient_id=f"ABHA{900000+n:06d}", kit_patient_id=key, name=row["name"],
                 birth_date=row["birth_date"], abha_number=profile["ABHANumber"],
                 scan_index=n, contact=f"sim:registry:{n:06d}")
    return local, profile


def hospital_records(key, row, identity, hip):
    n = int(key.removeprefix("SIM-F"))
    profile = dict(facilityId=identity["number"], facilityName=row["facilityName"],
                   stateName=row["state"], stateLGDCode=row["state_code"],
                   districtName=row["district"], districtLGDCode=row["district_code"],
                   ownershipCode=row["ownershipCode"])
    local = dict(hospital_id=f"HFR9{n:03d}", hospital_name=row["facilityName"],
                 kit_facility_id=key, facility_id=profile["facilityId"], hip_id=hip,
                 ownership_subtype=row["ownershipSubTypeCode"], beds=row["beds"],
                 valid_until="", validity="UNRESOLVED", eligible_for_access=False)
    return local, profile


def doctor_records(key, row, identity, hospital):
    n = int(key.removeprefix("SIM-D"))
    person = demographics(row)
    account = dict(hprIdNumber=identity["number"], hprId=identity["address"],
                   **person, role=1, kycVerified=False, email=f"doc{n}@example.invalid")
    # Only the primary declaration is represented by the single M4 declaration object.
    declaration = dict(facilityId=hospital["facility_id"], facilityName=hospital["hospital_name"])
    registration = dict(practitioner=dict(
        personalInformation={k: person[k] for k in ("firstName", "lastName", "gender")},
        contactInformation=dict(publicEmail=account["email"]),
        registrationAcademic=dict(registrationData=[dict(registrationNumber=row["registration"])]),
        currentWorkDetails=dict(facilityDeclarationData=declaration),
    ))
    local = dict(doctor_id=f"DR9{n:04d}", kit_doctor_id=key, doctor_name=row["name"],
                 hpid=account["hprIdNumber"], registration=row["registration"],
                 primary_hospital_id=hospital["hospital_id"], hospital_name=hospital["hospital_name"],
                 council_label=row["council"], qualification_label=row["qualification"],
                 specialty_label=row["specialty"], valid_until="", validity="UNRESOLVED",
                 eligible_for_access=False)
    return local, account, registration


def affiliation_rows(primary, doctors, hospitals, secondary):
    pairs = {(doc, facility): "kit_primary" for doc, facility in primary.items()}
    for doc, facility in secondary:
        if doc not in doctors or facility not in hospitals or (doc, facility) in pairs:
            raise ValueError("Unknown or duplicate secondary assignment")
        pairs[doc, facility] = "simulated_secondary"
    return [dict(doctor_id=doctors[doc]["doctor_id"], doctor_name=doctors[doc]["doctor_name"],
                 hospital_id=hospitals[facility]["hospital_id"], hospital_name=hospitals[facility]["hospital_name"],
                 source=source, status="ACTIVE") for (doc, facility), source in sorted(pairs.items())]


def project(cohort: Cohort, *, secondary=()):
    profiles = dict(abha=[], hpr=[], registration=[], hfr=dict(facilities=[]))
    hospitals, patients, doctors = {}, {}, {}
    visits = []
    by_district = {}
    for hip, key in sorted(cohort.hips.items(), key=lambda item: item[1]):
        hospital, profile = hospital_records(key, cohort.facilities[key], cohort.identifiers[key], hip)
        hospitals[key] = hospital
        profiles["hfr"]["facilities"].append(profile)
        by_district[profile["districtLGDCode"]] = profile
    profiles["hfr"].update(totalFacilities=len(hospitals), numberOfPages=1)

    for key, row in cohort.patients.items():
        patient, profile = patient_records(key, row, cohort.identifiers[key], by_district[row["home_district_code"]])
        patients[key] = patient
        profiles["abha"].append(profile)

    for key, row in cohort.doctors.items():
        primary = cohort.primary[key]
        doctor, account, registration = doctor_records(key, row, cohort.identifiers[key], hospitals[primary])
        doctors[key] = doctor
        profiles["hpr"].append(account)
        profiles["registration"].append(registration)
    affiliations = affiliation_rows(cohort.primary, doctors, hospitals, secondary)

    for row in cohort.visits:
        hospital = hospitals[cohort.hips[row["hip_id"]]]
        doctor, patient = doctors[row["doctor_id"]], patients[row["patient_id"]]
        context, hip = row["context_id"], row["hip_id"]
        visits.append(dict(context_id=context, visit_date=row["visit_date"],
                           patient_id=patient["patient_id"], patient_name=patient["name"],
                           hospital_id=hospital["hospital_id"], hospital_name=hospital["hospital_name"],
                           doctor_id=doctor["doctor_id"], doctor_name=doctor["doctor_name"],
                           hip_id=hip, local_patient_ref=row["local_patient_ref"],
                           planned_document_id=f"DOC-{context}", document_status="PLANNED",
                           planned_file=f"providers/{hip.lower()}/data/Bundle-{context}.json"))
    validate_profiles(profiles)
    tables = dict(patients=list(patients.values()), doctors=list(doctors.values()),
                  hospitals=list(hospitals.values()), affiliations=affiliations, visits=visits)
    return tables, profiles


def check_review(cohort, visits, review):
    """Reconstruct the user's 50-row visit sheet from the selected records and their IDs."""
    expected = index(review, "context_id", r"SIM-C[0-9]{7}")
    actual = {v["context_id"]: v for v in visits}
    if len(expected) != 50 or not expected.keys() <= actual.keys():
        raise ValueError("Missing planned visits from v2")
    for source in cohort.visits:
        key = source["context_id"]
        if key not in expected:
            continue
        visit = actual[key]
        patient, doctor = source["patient_id"], source["doctor_id"]
        site = cohort.hips[source["hip_id"]]
        ids = cohort.identifiers
        reconstructed = dict(
            **source, synthetic_patient=visit["patient_name"], dob=cohort.patients[patient]["birth_date"],
            ABHANumber=ids[patient]["number"], preferredAbhaAddress=ids[patient]["address"],
            synthetic_doctor=visit["doctor_name"], qualification=cohort.doctors[doctor]["qualification"],
            specialty=cohort.doctors[doctor]["specialty"], hprIdNumber=ids[doctor]["number"],
            facility_id=site, facilityId=ids[site]["number"], hospital_district=cohort.facilities[site]["district"],
            planned_document_id=visit["planned_document_id"], document_status=visit["document_status"],
            planned_file=visit["planned_file"])
        if reconstructed != expected[key]:
            raise ValueError(f"Visit differs from v2 review: {key}")
