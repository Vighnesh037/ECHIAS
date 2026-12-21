"""Exercise a synthetic emergency case against the running local Compose stack."""
import argparse
from pathlib import Path

import httpx


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def open_fingerprint_case(client, requester):
    base = "/identity/fingerprint"
    capture = client.post(base + "/captures", headers=requester, json={
        "scenario": "enrolled", "patient_key": "P1",
    }).raise_for_status().json()
    query = {"capture_id": capture["capture_id"]}
    matches = client.post(base + "/candidates", headers=requester, json=query).raise_for_status().json()
    require(matches["status"] == "candidate_found" and matches["candidates"] == [{"patient_key": "P1"}],
            "Expected one synthetic P1 fingerprint candidate")
    verification = client.post(base + "/verify", headers=requester, json={
        **query, "patient_key": matches["candidates"][0]["patient_key"], "birth_date": "1974-03-15",
        "purpose": "emergency_care",
    }).raise_for_status().json()
    require(verification["status"] == "candidate_supported" and verification["birth_date_corroborated"]
            and verification.get("case_handoff"), "Corroboration did not produce a case handoff")
    return client.post("/emergency-cases/from-fingerprint", headers=requester, json={
        "case_handoff": verification["case_handoff"], "categories": ["allergies"],
        "reason": "Synthetic deployment verification",
    }).raise_for_status().json()


def check(credentials):
    config = dict(line.split("=", 1) for line in credentials.read_text(encoding="ascii").splitlines()
                  if line and not line.startswith("#"))

    def auth(role):
        return {"Authorization": "Bearer " + config[f"ECHIAS_{role}_TOKEN"]}

    api = int(config.get("ECHIAS_API_PORT", 8000))
    dashboard = int(config.get("ECHIAS_DASHBOARD_PORT", 8501))
    requester = auth("CLINICIAN_1")
    with httpx.Client(base_url=f"http://127.0.0.1:{api}", timeout=20, trust_env=False) as client:
        health = client.get(f"http://127.0.0.1:{dashboard}/_stcore/health").raise_for_status()
        require(health.text.strip() == "ok", "Dashboard readiness failed")
        require(client.get("/federated/patients/P1/records").status_code == 404, "Raw demo must be disabled")
        require(client.get("/ops/metrics").status_code == 403, "Metrics require an operator token")
        staff = client.get("/v1/me", headers=requester).raise_for_status().json()
        require(staff["role"] == "clinician", "Requester role missing from the staff registry")
        facility = client.get("/v1/registry/facilities/" + staff["facility_id"], headers=requester).raise_for_status()
        require(facility.json()["status"] == "active", "Requester's facility is inactive")
        case = open_fingerprint_case(client, requester)
        path = "/v1/cases/" + case["case_id"]
        require(case["patient_key"] == "P1" and case["status"] == "pending_approval",
                "Expected the corroborated P1 case to await independent review")
        queue = client.get("/pending-approvals", headers=auth("APPROVER_1")).raise_for_status().json()
        require(any(item["case_id"] == case["case_id"] for item in queue["requests"]),
                "Pending case missing from the facility approval queue")
        require(client.get("/pending-approvals", headers=requester).status_code == 403,
                "Requester could read the facility approval queue")
        require(client.post(path + "/eot", headers=requester).status_code == 409, "Pending case issued a grant")
        approved = client.post(path + "/approval", headers=auth("APPROVER_1"), json={
            "decision": "approved", "reason": "Independent synthetic deployment review",
            "expected_version": case["case_version"],
        }).raise_for_status().json()
        queue = client.get("/pending-approvals", headers=auth("APPROVER_1")).raise_for_status().json()
        require(all(item["case_id"] != case["case_id"] for item in queue["requests"]),
                "Approved case remained in the pending queue")
        grant = client.post(path + "/eot", headers=requester).raise_for_status().json()["token"]
        result = client.get(path + "/critical", headers={**requester, "X-ECHIAS-EOT": grant}).raise_for_status().json()
        expected = {"HIP-1", "HIP-2", "HIP-3", "HIP-4"}
        observed = {source["hip_id"] for source in result["sources"] if source["status"] == "success"}
        require(result["status"] == "complete" and observed == expected, "Four successful provider replies required")
        require(any(source["evidence"].get("allergies") for source in result["sources"]), "Expected allergy evidence")
        closure = {"reason": "Synthetic deployment check completed", "expected_version": approved["case_version"]}
        closed = client.post(path + "/close", headers=requester, json=closure).raise_for_status().json()
        require(closed["status"] == "closed", "Case did not close")
        require(client.post(path + "/close", headers=requester, json=closure).raise_for_status().json() == closed,
                "Closure was not retry-safe")
        require(client.post(path + "/eot", headers=requester).status_code == 409, "Closed case issued a token")
        history = client.get(path + "/audit-history", headers=requester).raise_for_status().json()
        require(any(event["event"] == "case_created"
                    and event["details"].get("identity_method") == "synthetic_fingerprint_and_birth_date"
                    for event in history["events"]), "Case creation audit is missing the fingerprint identity method")
        require(history["chain_valid"] and any(event["event"] == "retrieval_finished" for event in history["events"]),
                "Missing verified retrieval audit")
        require(sum(event["event"] == "case_closed" for event in history["events"]) == 1,
                "Expected a single case closure event")
        metrics = client.get("/ops/metrics", headers=auth("METRICS")).raise_for_status().json()
        require(metrics["service"] == "api" and metrics["responses"].get("2xx", 0) > 0, "API metrics missing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".echias_state/compose.env"))
    check(parser.parse_args().env_file)
    print("Passed dashboard, registry, synthetic fingerprint, approval, four-provider retrieval, closure, audit and metrics checks.")
