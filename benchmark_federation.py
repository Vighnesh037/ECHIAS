"""Measure Module 4 retrieval against a local approved synthetic case."""
import argparse
import json
import os
from statistics import fmean, quantiles
from uuid import UUID

import httpx

API = "http://127.0.0.1:8000"


def percentiles(values):
    if not values:
        return None
    cuts = quantiles(values, n=100, method="inclusive") if len(values) > 1 else [values[0]] * 99
    return {f"p{p}": round(cuts[p - 1], 2) for p in (50, 95, 99)}


def measure(case_id, samples, credential):
    results = []
    path = f"/cases/{case_id}"
    with httpx.Client(base_url=API, timeout=15, trust_env=False,
                      headers={"Authorization": f"Bearer {credential}"}) as client:
        for _ in range(samples):
            issued = client.post(path + "/eot")
            issued.raise_for_status()
            response = client.get(path + "/critical", headers={"X-ECHIAS-EOT": issued.json()["token"]})
            if response.status_code == 503 and isinstance(response.json().get("detail"), dict):
                results.append(response.json()["detail"])
            else:
                response.raise_for_status()
                results.append(response.json())

    useful = sum(any(items for source in result["sources"] for items in source["evidence"].values())
                 for result in results)
    requests = [result["provider_requests"] for result in results]
    return {
        "samples": samples,
        "first_evidence_ms": percentiles([result["first_evidence_ms"] for result in results
                                         if result["first_evidence_ms"] is not None]),
        "elapsed_ms": percentiles([result["elapsed_ms"] for result in results if result["elapsed_ms"] is not None]),
        "useful_availability": useful / samples,
        "complete_fraction": sum(result["status"] == "complete" for result in results) / samples,
        "mean_provider_completeness": fmean(result["successful_sources"] / result["total_sources"]
                                            if result["total_sources"] else 0 for result in results),
        "provider_requests": {"mean": fmean(requests), "max": max(requests)},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_id", type=UUID)
    parser.add_argument("--samples", type=int, choices=range(2, 51), metavar="2-50", default=10)
    args = parser.parse_args()
    token = os.getenv("ECHIAS_CLINICIAN_1_TOKEN")
    if not token:
        parser.error("Set ECHIAS_CLINICIAN_1_TOKEN to the approved case requester's demo credential")
    try:
        print(json.dumps(measure(args.case_id, args.samples, token), indent=2))
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"API returned HTTP {exc.response.status_code}. Check the case and its approval.\n")
    except httpx.RequestError:
        parser.exit(1, "The local ECHIAS API was unreachable.\n")
