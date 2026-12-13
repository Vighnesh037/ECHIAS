"""Exercise a synthetic emergency case against the running local Compose stack."""
import argparse
from pathlib import Path

import httpx


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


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
        case = client.post("/emergency-cases", headers=requester, json={
            "identifier": "00-0000-0000-0001", "birth_date": "1974-03-15", "categories": ["allergies"],
            "reason": "Synthetic deployment verification",
        }).raise_for_status().json()
        path = "/cases/" + case["case_id"]
        require(case["status"] == "pending_approval", "New case must await independent review")
        require(client.post(path + "/eot", headers=requester).status_code == 409, "Pending case issued a grant")
        client.post(path + "/approval", headers=auth("APPROVER_1"), json={
            "decision": "approved", "reason": "Independent synthetic deployment review",
        }).raise_for_status()
        grant = client.post(path + "/eot", headers=requester).raise_for_status().json()["token"]
        result = client.get(path + "/critical", headers={**requester, "X-ECHIAS-EOT": grant}).raise_for_status().json()
        expected = {"HIP-1", "HIP-2", "HIP-3", "HIP-4"}
        observed = {source["hip_id"] for source in result["sources"] if source["status"] == "success"}
        require(result["status"] == "complete" and observed == expected, "Four successful provider replies required")
        require(any(source["evidence"].get("allergies") for source in result["sources"]), "Expected allergy evidence")
        history = client.get(path + "/audit-history", headers=requester).raise_for_status().json()
        require(history["chain_valid"] and any(event["event"] == "retrieval_finished" for event in history["events"]),
                "Missing verified retrieval audit")
        metrics = client.get("/ops/metrics", headers=auth("METRICS")).raise_for_status().json()
        require(metrics["service"] == "api" and metrics["responses"].get("2xx", 0) > 0, "API metrics missing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".echias_state/compose.env"))
    check(parser.parse_args().env_file)
    print("Passed dashboard readiness, independent approval, four-provider retrieval, audit and metrics checks.")
