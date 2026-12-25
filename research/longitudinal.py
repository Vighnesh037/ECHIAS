"""Independent checks of the exported study data. No application imports this oracle."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path

from fingerprints.matching import Matcher, Probe
from government.registry.cohort import read_source
from patient_generation.longitudinal.documents import check_bundle
from patient_generation.longitudinal.registry import require


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def read_json(path):
    return json.loads(path.read_bytes())


def fixtures(root, name):
    def load(area):
        rows = [json.loads(s) for s in (root / area / (name + ".jsonl")).read_bytes().splitlines()]
        by_id = {r["id"]: r for r in rows}
        require(len(rows) == len(by_id), "Duplicate fixture")
        return by_id

    stimuli, answers = load("evaluation"), load("truth")
    require(stimuli.keys() == answers.keys(), "Missing expected outcome")
    return stimuli, answers


def as_of(rows, when, hips=None):
    """Compare instants with offsets. A provider's visit date alone is insufficient."""
    return [r for r in rows if datetime.fromisoformat(r["available_at"]) <= when
            and (hips is None or r["hip_id"] in hips)]


def latest(rows, facts):
    result = {}
    for r in sorted(rows, key=lambda v: v["recorded_at"]):
        for f in facts[r["context_id"]]:
            if "fact_id" in f:
                result[f["kind"], f["label"]] = f
    return result


def recorded_items(bundle, event):
    """Reconcile source statements with the actual HIP projection, without using the mapper."""
    observations, facts = {}, {}
    for entry in bundle["entry"]:
        resource = entry["resource"]
        if "component" in resource:
            observations.update((p["id"], p) for p in resource["component"])
        elif resource["resourceType"] in ("Observation", "Condition", "Procedure", "MedicationStatement",
                                          "MedicationRequest", "AllergyIntolerance"):
            identifier, = resource["identifier"]
            target = facts if identifier["system"].endswith("/history") else observations
            target[identifier["value"]] = resource
    require(set(observations) == {o["observation_id"] for o in event["observations"]} and
            set(facts) == {f["fact_id"] for f in event["history_updates"]}, "Evidence outside encounter")
    for fact in event["history_updates"]:
        item = facts[fact["fact_id"]]
        kind, label = fact["kind"], fact["label"]
        if kind == "medication":
            require(item["resourceType"] == "MedicationStatement" and item["status"] == fact["status"]
                    and item["dateAsserted"] == fact["recorded_on"]
                    and item["medicationCodeableConcept"]["text"] == label, "Medication disagreement")
        elif kind == "order":
            require(item["resourceType"] == "MedicationRequest" and item["intent"] == "order"
                    and item["authoredOn"] == fact["recorded_on"], "Order projected as usage")
        elif kind == "allergy":
            require(item["resourceType"] == "AllergyIntolerance" and item["code"]["text"] == label
                    and item["verificationStatus"]["coding"][0]["code"] == "unconfirmed", "Allergy certainty")
        elif kind == "condition":
            require(item["resourceType"] == "Condition" and item["code"]["text"] == label
                    and item["recordedDate"] == fact["recorded_on"], "Condition disagreement")
        elif kind == "blood_group":
            require(item["valueString"] == fact["ABO"] + " " + fact["RhD"], "Blood group disagreement")
        if fact["status"] in {"unknown", "none_reported"}:
            require(("dataAbsentReason" in item) == (fact["status"] == "unknown")
                    and ("valueString" in item) == (fact["status"] == "none_reported"), "False negative history")
    for reading in event["observations"]:
        item = observations[reading["observation_id"]]
        q = item.get("valueQuantity", {})
        require((q.get("value", item.get("valueString")), q.get("unit")) == (reading["value"], reading["unit"]),
                "Observation disagreement")
    return len(observations) + len(facts)


def check_truth(root, person, visits, case, queries):
    truth = read_json(root / "truth/patients" / (person["kit_patient_id"] + ".json"))
    require(truth["patient_id"] == person["patient_id"], "Identity mismatch")
    facts = {}
    expected = {item["id"]: item for item in truth["facts"]}
    for event in case["visits"]:
        key = event.get("context_id") or event["source_v2"]["context_id"]
        facts[key] = event["history_updates"] + event["observations"]
    require(set(facts) == {v["context_id"] for v in visits}, "Wrong history")
    count = 0
    for snap, row in zip(truth["snapshots"], visits, strict=True):
        key = row["context_id"]
        when = datetime.fromisoformat(row["available_at"])
        require(key not in {r["context_id"] for r in as_of(visits, when - timedelta(microseconds=1))}
                and snap["as_of"] == row["available_at"] and snap["context"] == key and
                snap["hip"] == row["hip_id"] and snap["document"] == row["document_id"], "Cutoff mismatch")
        visible = as_of(visits, when)
        known = latest(visible, facts)
        require({f["fact_id"] for f in known.values()} == set(snap["latest_by_label"]), "Future or missing fact")
        meds = {label:f["status"] for (kind,label),f in known.items() if kind == "medication"}
        require(meds == snap["medication_states"], "Incorrect medication history")
        allergy = {f["fact_id"] for v in visible for f in facts[v["context_id"]]
                   if f.get("kind") in {"allergy", "allergy_history"}}
        require(allergy == set(snap["allergy_scope_ids"]), "Scope leakage")
        for fact in facts[key]:
            fid = fact.get("fact_id") or fact["observation_id"]
            target = expected[fid]
            require(fid in snap["new_ids"] and target["context"] == key and target["available"] == row["available_at"],
                    "Fact provenance lost")
            if "fact_id" in fact:
                require((target["label"], target["state"]) == (fact["label"], fact["status"]), "Changed fact")
            else:
                require((target["value"], target["unit"]) == (fact["value"], fact["unit"]), "Changed value")
            count += 1
    require(count == len(expected) == len(truth["facts"]), "Incorrect fact count")
    for q in queries:
        rows = as_of(visits, datetime.fromisoformat(q["as_of"] + "T23:59:59+05:30"), q["hip_filter"])
        ids = {f["fact_id"] for f in latest(rows, facts).values()}
        require(set(q["expect_latest"]) <= ids and ids.isdisjoint(q["exclude_from_latest"]), q["case_id"])
    return count


def document_fault(raw, row, stimulus):
    """Apply one controlled fault to an in-memory copy. Never modify provider files."""
    require(sha256(raw).hexdigest() == stimulus["baseline_sha256"], "Wrong overlay source")
    operation = stimulus["operation"]
    if operation == "route_as":
        return raw, dict(row, hip_id=stimulus["hip_id"])
    if operation == "truncate_bytes":
        return raw[:stimulus["length"]], row
    bundle = json.loads(raw)
    path = stimulus["path"].split("/")[1:]
    node = bundle
    for part in path[:-1]:
        node = node[int(part) if isinstance(node, list) else part]
    require(path[-1] in node, "Stale overlay path")
    if operation == "remove":
        del node[path[-1]]
    elif operation == "replace":
        node[path[-1]] = stimulus["value"]
    else:
        raise ValueError("Unknown overlay")
    return json.dumps(bundle).encode(), row


def check_cases(root, examples, fact_index):
    faults, expected = fixtures(root, "faults")
    rejected = []
    for key, f in faults.items():
        raw, row, patient, author, site, event = examples[f["context"]]
        require((row["hip_id"], row["patient_id"], row["sha256"]) ==
                (f["hip"], f["patient"], f["baseline_sha256"]), "Unbound fault")
        if f["layer"] == "document":
            payload, route = document_fault(raw, row, f)
            try:
                check_bundle(json.loads(payload), route, patient, author, site, event)
            except (ValueError, KeyError):
                rejected.append(key)
            else:
                raise ValueError("Undetected fault " + key)
            require(expected[key]["disclose"] is False, "Unsafe rejection")
        elif f["layer"] == "evidence":
            for fid in f.get("facts", []) + ([f["fact"]] if "fact" in f else []):
                require(fact_index[fid][0] == f["patient"], "Fault mixes patients")
        else:
            require(f["layer"] == "transport" and f.get("delay_ms", 0) >= 0, "Invalid transport fixture")
    require(len(rejected) == 5, "Missing rejection")
    drug = [fact_index[k][1]["status"] for k in faults["superseded"]["facts"]]
    require(drug == ["active", "stopped"], "No supersession")
    for key in ("allergy_conflict", "blood_conflict"):
        original, injected = expected[key]["conflicts"][0]
        person, source = fact_index[original]
        item = faults[key]["item"]
        require(person == faults[key]["patient"] and item["id"] == injected and source["label"] == item["label"],
                "Fault has no comparable clinical evidence")
        if key == "blood_conflict":
            require(item["value"] != source["ABO"] + " " + source["RhD"], "Expected disagreement")
    require(faults["negative"]["state"] != faults["unknown"]["state"], "Unsafe missing-data semantics")
    require(faults["equivalent"]["changes"]["label"].casefold() ==
            fact_index[faults["equivalent"]["fact"]][1]["label"].casefold(), "Non-equivalent copy")
    require(faults["late"]["overlay"] == "allergy_conflict" and not expected["late"]["overwrite"], "Late overwrite")
    return rejected


def check_probes(root, patients):
    gallery = {}
    for line in (root / "biometrics/enrollment.jsonl").read_bytes().splitlines():
        record = json.loads(line)
        person = patients[record["patient_id"]]
        reference = record["template_ref"]
        require(int(person["scan_index"]) == record["scan_index"] and reference not in gallery
                and reference == person["patient_id"] + "/" + record["finger"], "Wrong template association")
        gallery[reference] = tuple(record["features"])
    cases, answers = fixtures(root, "probes")
    for name, case in cases.items():
        data = dict(gallery)
        if case["control_enrollment"]:
            data["control/left_index"] = tuple(case["control_enrollment"])
        result = Matcher(data).search(Probe(tuple(case["probe"]), case["quality"]))
        require(result.status == answers[name]["expected"] and list(result.candidates) == answers[name]["candidates"]
                and not answers[name]["authorizes_access"], "Unexpected biometric outcome")
    require(len(gallery) == 2 * len(patients), "Incomplete gallery")
    return len(cases)


def audit(root):
    tables = {k:read_csv(root / "registry" / (k + ".csv")) for k in ("patients", "doctors", "hospitals")}
    patients, staff, sites = ({r[field]:r for r in tables[name]} for name,field in
                              (("patients","patient_id"), ("doctors","doctor_id"), ("hospitals","hospital_id")))
    routes = read_csv(root / "encounters.csv")
    context = {r["context_id"]:r for r in read_json(root / "care_contexts.json")}
    kit = read_source()
    planned = {r["context_id"]:r for r in kit["care_contexts"]}
    source = {p["patient_id"]:p for p in kit["abha"]}
    inventory = {}
    for site in sites.values():
        folder = root / "providers" / site["hip_id"].lower()
        for record in read_json(folder / "inventory.json"):
            key = record["context_id"]
            require(key not in inventory and context[key]["hip_id"] == site["hip_id"] and
                    all(context[key][k] == value for k,value in record.items()), "Provider disagreement")
            inventory[key] = record
    require(len(context) == len(routes) == len(inventory), "Incomplete inventory")
    by_patient, queries = defaultdict(list), defaultdict(list)
    for row in routes:
        by_patient[row["patient_id"]].append(row)
    for query in read_json(root / "truth/v3-queries.json"):
        queries[query["patient_id"]].append(query)
    examples, fact_index = {}, {}
    n_facts = n_projected = 0
    used = {f["context"] for f in fixtures(root, "faults")[0].values()}
    for person in patients.values():
        kit = person["kit_patient_id"]
        case = read_json(root / "source" / (kit + ".json"))
        patient = dict(person, gender={"F":"female", "M":"male"}[source[kit]["gender"]])
        visits = by_patient[person["patient_id"]]
        n_facts += check_truth(root, person, visits, case, queries.get(kit, []))
        for row, event in zip(visits, case["visits"], strict=True):
            key = row["context_id"]
            v = planned[key]
            require(v["patient_id"] == kit and staff[row["planned_doctor_id"]]["kit_doctor_id"] == v["doctor_id"]
                    and all(row[k] == v[k] for k in ("visit_date", "local_patient_ref", "hip_id"))
                    and all(row[k] == value for k, value in context[key].items()), "Broken V2 crosswalk")
            expected_path = f"providers/{v['hip_id'].lower()}/data/Bundle-{key}.json"
            require(row["file"] == expected_path, "Unexpected provider path")
            raw = (root / expected_path).read_bytes()
            require(sha256(raw).hexdigest() == row["sha256"], "Clinical drift")
            n_projected += recorded_items(json.loads(raw), event)
            if key in used:
                examples[key] = (raw,row,patient,staff[row["doctor_id"]],sites[row["hospital_id"]],event)
                for fact in event["history_updates"] + event["observations"]:
                    fact_index[fact.get("fact_id") or fact["observation_id"]] = (row["patient_id"], fact)
    controls, answers = fixtures(root, "controls")
    for key, sample in controls.items():
        binding = sample["expected_binding"]
        require(binding["patient"] in patients and binding["sub"] in staff and binding["facility"] in sites and
                sample["independent_reviewer"] != binding["sub"] and answers[key]["outcome"], "Unbound policy fixture")
    require(n_facts == n_projected, "Incomplete FHIR mapping")
    return dict(patients=len(patients), snapshots=len(routes), source_items=n_facts, projected_items=n_projected,
                v3_queries=sum(map(len,queries.values())), rejected_document_overlays=check_cases(root,examples,fact_index),
                matching_cases=check_probes(root,patients), control_fixture_links=len(controls))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = json.dumps(audit(args.dataset), indent=2)
    if args.report:
        with args.report.open("x", encoding="utf-8") as stream:
            stream.write(report + "\n")
    print(report)
