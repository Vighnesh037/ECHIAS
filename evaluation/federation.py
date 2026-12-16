"""Compare authorized sequential, wait-for-all and progressive retrieval over loopback HTTP."""
import argparse
import json
import platform
import random
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from statistics import fmean, median
from tempfile import TemporaryDirectory
from time import perf_counter

import httpx

from benchmark_federation import percentiles
from evaluation.local import environment, providers, service


ARMS = ("sequential", "parallel_wait", "parallel_progressive")
SCENARIOS = {"healthy": ((0, 0, 0, 0), ()), "staggered": ((20, 220, 100, 160), ()),
             "partial_outage": ((20, 220, 100, 160), (2,))}
CASE = {"identifier": "00-0000-0000-0001", "birth_date": "1974-03-15",
        "categories": ["allergies"], "reason": "Controlled synthetic retrieval evaluation"}
P1_ALLERGY_HIPS = {"HIP-1", "HIP-2"}


def prepare(client, requester, approver):
    started = perf_counter()
    case = client.post("/emergency-cases", headers=requester, json=CASE).raise_for_status().json()
    path = "/cases/" + case["case_id"]
    opened = perf_counter()
    client.post(path + "/approval", headers=approver,
                json={"decision": "approved", "reason": "Independent synthetic study approval"}).raise_for_status()
    approved = perf_counter()
    token = client.post(path + "/eot", headers=requester).raise_for_status().json()["token"]
    return path, token, {"case_ms": (opened - started) * 1000, "approval_ms": (approved - opened) * 1000,
                         "issuance_ms": (perf_counter() - approved) * 1000}


def allergy_hips(payload):
    return {source["hip_id"] for source in payload["sources"] if source["evidence"].get("allergies")}


def matches_scenario(terminal, scenario):
    delays, offline = SCENARIOS[scenario]
    expected = {f"HIP-{n}" for n in range(1, len(delays) + 1)}
    unavailable = {f"HIP-{n}" for n in offline}
    sources = terminal["sources"]
    successful = {s["hip_id"] for s in sources if s["status"] == "success"}
    failed = {s["hip_id"] for s in sources if s["status"] in {"unavailable", "circuit_open"}}
    return (
        terminal["status"] == ("partial" if offline else "complete")
        and terminal["total_sources"] == len(sources) == len(expected)
        and terminal["successful_sources"] == len(successful)
        and successful == expected - unavailable
        and failed == unavailable
        and allergy_hips(terminal) == P1_ALLERGY_HIPS - unavailable
    )


def retrieval(client, requester, trial, arm, scenario):
    path, token, timings = trial
    headers = {**requester, "X-ECHIAS-EOT": token}
    started = perf_counter()
    first = None
    if arm == "parallel_progressive":
        terminal = None
        with client.stream("GET", path + "/critical/stream", headers=headers) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                frame = json.loads(line)
                if frame["event"] == "error":
                    raise RuntimeError("The measured stream ended with an error")
                payload = frame["data"]
                if first is None and allergy_hips(payload):
                    first = (perf_counter() - started) * 1000
                if frame["event"] == "complete":
                    terminal = payload
        if terminal is None:
            raise RuntimeError("The measured stream ended without a terminal frame")
    else:
        response = client.get(path + "/critical", headers=headers)
        if response.status_code == 503 and isinstance(response.json().get("detail"), dict):
            terminal = response.json()["detail"]
        else:
            terminal = response.raise_for_status().json()
        if allergy_hips(terminal):
            first = (perf_counter() - started) * 1000
    elapsed = (perf_counter() - started) * 1000
    history = client.get(path + "/audit-history", headers=requester).raise_for_status().json()
    events = history["events"]
    finished = [e for e in events if e["event"] == "retrieval_finished"]
    observed = sorted((s["hip_id"], s["status"]) for s in terminal["sources"])
    covered = (history["chain_valid"] and len(finished) == 1
               and any(e["event"] == "retrieval_started" and e["event_id"] < finished[0]["event_id"] for e in events)
               and observed == sorted((s["hip_id"], s["status"]) for s in finished[0]["details"]["sources"]))
    return {**{k: round(v, 2) for k, v in timings.items()}, "first_visible_ms": round(first, 2) if first is not None else None,
            "completion_ms": round(elapsed, 2), "successes": terminal["successful_sources"],
            "total_sources": terminal["total_sources"], "requests": terminal["provider_requests"],
            "audit_covered": covered, "status": terminal["status"],
            "scenario_matched": matches_scenario(terminal, scenario)}


def summarize(rows):
    available = [r["first_visible_ms"] for r in rows if r["first_visible_ms"] is not None]
    return {"cases": len(rows), "useful_cases": len(available), "first_visible_ms": percentiles(available),
            "completion_ms": percentiles([r["completion_ms"] for r in rows]),
            "mean_source_completeness": fmean(r["successes"] / r["total_sources"] if r["total_sources"] else 0
                                              for r in rows),
            "mean_provider_requests": fmean(r["requests"] for r in rows),
            "scenario_matched_cases": sum(r["scenario_matched"] for r in rows),
            "audit_covered_cases": sum(r["audit_covered"] for r in rows)}


def paired_interval(differences, rng):
    if len(differences) < 2:
        return None
    estimates = sorted(fmean(rng.choices(differences, k=len(differences))) for _ in range(2000))
    return {"mean_ms": round(fmean(differences), 2), "bootstrap_95_ms": [round(estimates[49], 2), round(estimates[1949], 2)]}


def run(batches, concurrency, seed):
    rng = random.Random(seed)
    report = {"seed": seed, "batches_per_arm": batches, "concurrency": concurrency, "python": platform.python_version(),
              "platform": platform.system() + " " + platform.machine(), "scenarios": {}}
    with TemporaryDirectory(prefix="echias-comparison-") as folder, ExitStack() as stack:
        directory = Path(folder)
        env = environment(directory)
        urls = providers(stack, directory, env)
        requester = {"Authorization": "Bearer " + env["ECHIAS_CLINICIAN_1_TOKEN"]}
        approver = {"Authorization": "Bearer " + env["ECHIAS_APPROVER_1_TOKEN"]}
        with httpx.Client(trust_env=False, timeout=20) as controls, ThreadPoolExecutor(max_workers=concurrency) as pool:
            for name, (delays, offline) in SCENARIOS.items():
                for n, url in enumerate(urls, 1):
                    controls.post(f"{url}/simulation/latency/{delays[n-1]}").raise_for_status()
                    controls.post(f"{url}/simulation/outage/{str(n in offline).lower()}").raise_for_status()
                runs = {arm: [] for arm in ARMS}
                with ExitStack() as arms:
                    clients = {}
                    for arm in ARMS:
                        mode = "sequential" if arm == "sequential" else "parallel"
                        url = arms.enter_context(service(mode, directory, env))
                        clients[arm] = arms.enter_context(httpx.Client(base_url=url, trust_env=False, timeout=20))
                    for batch in range(batches):
                        for arm in rng.sample(ARMS, len(ARMS)):
                            client = clients[arm]
                            prepared = [prepare(client, requester, approver) for _ in range(concurrency)]
                            jobs = [pool.submit(retrieval, client, requester, trial, arm, name) for trial in prepared]
                            runs[arm].extend(dict(batch=batch + 1, **j.result()) for j in jobs)
                comparisons = {}
                for baseline in ARMS[:2]:
                    differences = []
                    for batch in range(1, batches + 1):
                        values = [[r["first_visible_ms"] for r in runs[arm] if r["batch"] == batch
                                   and r["first_visible_ms"] is not None] for arm in (baseline, ARMS[-1])]
                        if all(values):
                            differences.append(median(values[0]) - median(values[1]))
                    comparisons[baseline] = paired_interval(differences, rng)
                report["scenarios"][name] = {"delay_ms_by_hip": delays, "offline_hips": offline,
                    "summary": {arm: summarize(rows) for arm, rows in runs.items()},
                    "first_visible_savings_vs_baseline": comparisons, "trials": runs}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batches", type=int, choices=range(2, 51), default=5, metavar="2-50")
    parser.add_argument("--concurrency", type=int, choices=range(1, 17), default=2, metavar="1-16")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run(args.batches, args.concurrency, args.seed)
    result = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")
    expected = args.batches * args.concurrency
    counts = ("cases", "useful_cases", "scenario_matched_cases", "audit_covered_cases")
    for name in SCENARIOS:
        summary = report["scenarios"].get(name, {}).get("summary", {})
        for arm in ARMS:
            results = summary.get(arm, {})
            if any(results.get(key) != expected for key in counts):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
