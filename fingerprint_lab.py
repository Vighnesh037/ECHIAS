"""Evaluate the Module 2 matcher with generated, non-biometric reference vectors."""
import argparse
import json
from collections import Counter
from math import ceil
from pathlib import Path
from random import Random
from time import perf_counter_ns

from fingerprints.matching import (
    FEATURE_COUNT,
    MAX_DISTANCE,
    MIN_MARGIN,
    MIN_QUALITY,
    Matcher,
    Probe,
    Vector,
    distance,
    valid_vector,
)

GALLERY_SIZES = (5, 100, 500, 1000)
JITTER = {"nominal": 0.035, "degraded": 0.20}


def synthetic_vector(random: Random) -> Vector:
    return tuple(random.uniform(0.18, 0.82) for _ in range(FEATURE_COUNT))


def build_gallery(seed: int, partition: str, size: int) -> dict[str, Vector]:
    random = Random(f"echias:references:{seed}:{partition}")
    return {f"{partition}-{index:04d}": synthetic_vector(random) for index in range(1, size + 1)}


def jitter(reference: Vector, random: Random, amplitude: float) -> Probe:
    features = tuple(min(1.0, max(0.0, value + random.uniform(-amplitude, amplitude))) for value in reference)
    return Probe(features)


def percentile_latency(samples: list[int]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        f"p{percentile}_ms": round(ordered[ceil(percentile / 100 * len(ordered)) - 1] / 1_000_000, 6)
        for percentile in (50, 95)
    }


def evaluate_partition(
    gallery: dict[str, Vector], seed: int, partition: str, trials: int, measure_latency: bool,
) -> dict:
    matcher = Matcher(gallery)
    enrolled = tuple(gallery)
    random = Random(f"echias:probes:{seed}:{partition}")
    metrics: Counter[str] = Counter()
    conditions = {condition: Counter() for condition in JITTER}
    timing: dict[str, list[int]] = {"search": [], "verification": []}

    def execute(operation, kind, *args):
        if not measure_latency:
            return operation(*args)
        started = perf_counter_ns()
        match = operation(*args)
        timing[kind].append(perf_counter_ns() - started)
        return match

    for index in range(trials):
        condition = "degraded" if index % 3 == 2 else "nominal"
        # Offset the selected patient each cycle so both conditions sample the gallery.
        position = (index + index // len(enrolled)) % len(enrolled)
        genuine_key = enrolled[position]
        wrong_key = enrolled[(position + random.randrange(1, len(enrolled))) % len(enrolled)]
        genuine = jitter(gallery[genuine_key], random, JITTER[condition])
        unknown = jitter(synthetic_vector(random), random, JITTER[condition])

        matched = execute(matcher.search, "search", genuine)
        open_set = execute(matcher.search, "search", unknown)
        verified = execute(matcher.verify, "verification", genuine, genuine_key)
        wrong = execute(matcher.verify, "verification", genuine, wrong_key)
        best = (distance(genuine.features, gallery[genuine_key]), genuine_key)
        rank = 1 + sum((distance(genuine.features, reference), key) < best for key, reference in gallery.items())

        unique_correct = matched.status == "candidate_found" and matched.candidates == (genuine_key,)
        any_candidate = bool(open_set.candidates)
        verified_genuine = verified.status == "candidate_supported"
        metrics["true_identifications"] += unique_correct
        metrics["candidate_coverage"] += genuine_key in matched.candidates
        metrics["rank_1"] += rank == 1 and best[0] <= MAX_DISTANCE
        metrics["rank_5"] += rank <= 5 and best[0] <= MAX_DISTANCE
        metrics["genuine_ambiguity"] += matched.status == "match_ambiguous"
        metrics["false_identifications"] += any_candidate
        metrics["unique_false_identifications"] += open_set.status == "candidate_found"
        metrics["false_non_matches"] += not verified_genuine
        metrics["false_matches"] += wrong.status == "candidate_supported"
        conditions[condition]["trials"] += 1
        conditions[condition]["true_identifications"] += unique_correct
        conditions[condition]["false_non_matches"] += not verified_genuine

    report = {
        "search": {
            "true_positive_identification_rate": metrics["true_identifications"] / trials,
            "false_positive_identification_rate": metrics["false_identifications"] / trials,
            "unique_false_identification_rate": metrics["unique_false_identifications"] / trials,
            "genuine_candidate_coverage": metrics["candidate_coverage"] / trials,
            "thresholded_rank_1_recall": metrics["rank_1"] / trials,
            "thresholded_rank_5_recall": metrics["rank_5"] / trials,
            "genuine_ambiguity_rate": metrics["genuine_ambiguity"] / trials,
        },
        "verification": {
            "false_non_match_rate": metrics["false_non_matches"] / trials,
            "false_match_rate": metrics["false_matches"] / trials,
        },
        "capture_conditions": {
            condition: {
                "trials": counts["trials"],
                "true_positive_identification_rate": counts["true_identifications"] / counts["trials"],
                "false_non_match_rate": counts["false_non_matches"] / counts["trials"],
            }
            for condition, counts in conditions.items() if counts["trials"]
        },
    }
    if measure_latency:
        report["matcher_latency"] = {kind: percentile_latency(samples) for kind, samples in timing.items()}
    return report


def controlled_scenarios(gallery_size: int) -> tuple[dict, dict]:
    first = (0.30,) * FEATURE_COUNT
    second = (0.44,) * FEATURE_COUNT
    midpoint = Probe(tuple((a + b) / 2 for a, b in zip(first, second, strict=True)))
    matcher = Matcher({"CONTROL-A": first, "CONTROL-B": second})
    probes = {
        "nominal": Probe(first),
        "midpoint": midpoint,
        "low_quality": Probe(first, quality=0.2),
        "missing": Probe(()),
        "suspected_tamper": Probe(first, integrity_ok=False),
    }
    outcomes = {name: matcher.search(probe) for name, probe in probes.items()}
    scenario_results = {name: match.status for name, match in outcomes.items()}
    scenario_results["unenrolled"] = matcher.verify(Probe(first), "UNKNOWN").status
    failed_acquisitions = sum(match.status == "capture_failed" for match in outcomes.values())
    rejected_enrollments = sum(not valid_vector(features) for features in ((), (float("nan"),) * FEATURE_COUNT))
    failures = {
        # Deliberately injected controls are counted separately from recognition trials.
        "capture_control_attempts": len(probes),
        "capture_control_failures": failed_acquisitions,
        "failure_to_acquire_rate": failed_acquisitions / len(probes),
        "enrollment_attempts": gallery_size + 2,
        "enrollment_failures": rejected_enrollments,
        "failure_to_enroll_rate": rejected_enrollments / (gallery_size + 2),
        "unsafe_unique_control_candidates": sum(
            outcomes[name].status == "candidate_found" for name in probes if name != "nominal"
        ),
    }
    return scenario_results, failures


def evaluate(seed: int, trials: int, gallery_size: int = 5, *, measure_latency: bool = False) -> dict:
    if trials < 1:
        raise ValueError("At least one trial is required")
    if gallery_size not in GALLERY_SIZES:
        raise ValueError(f"Gallery size must be one of {GALLERY_SIZES}")
    tuning = build_gallery(seed, "TUNING", gallery_size)
    test = build_gallery(seed, "TEST", gallery_size)
    scenarios, failures = controlled_scenarios(gallery_size)
    return {
        "seed": seed,
        "data": "deterministic generated vectors",
        "gallery_size": gallery_size,
        "trials_per_metric": trials,
        "partition_inventory": {
            "tuning_enrolled": len(tuning),
            "test_enrolled": len(test),
            "shared_enrolled_identities": len(tuning.keys() & test.keys()),
        },
        "operating_point": {
            "max_distance": MAX_DISTANCE, "min_margin": MIN_MARGIN, "min_capture_quality": MIN_QUALITY,
        },
        "metric_definitions": {
            "true_positive_identification_rate": "Correct unique candidates among enrolled searches",
            "false_positive_identification_rate": "Any candidate at threshold among unenrolled searches",
            "failure_to_acquire_rate": "Missing or low-quality results among deliberate capture controls",
            "failure_to_enroll_rate": "Invalid vectors among generated references and two deliberate malformed controls",
        },
        **evaluate_partition(test, seed, "TEST", trials, measure_latency),
        "tuning": evaluate_partition(tuning, seed, "TUNING", trials, measure_latency),
        "scenario_results": scenarios,
        "controlled_failures": failures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--trials", type=int, default=100)
    parser.add_argument("--gallery-sizes", type=int, nargs="+", choices=GALLERY_SIZES, default=[5])
    parser.add_argument("--no-timing", action="store_true", help="Reproduce the report without local wall-clock measurements")
    parser.add_argument("--images", action="store_true", help="Run the synthetic grayscale ridge-image study")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    if options.trials < 1:
        parser.error("--trials must be positive")
    experiment = evaluate
    if options.images:
        from fingerprints.images import evaluate_images
        experiment = evaluate_images
    reports = [experiment(options.seed, options.trials, size, measure_latency=not options.no_timing)
               for size in options.gallery_sizes]
    result = json.dumps(reports[0] if len(reports) == 1 else reports, indent=2) + "\n"
    if options.output:
        options.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")
