"""Run the Module 2 synthetic fingerprint matching experiment."""
import argparse
import json
from random import Random

from fingerprint_matching import FEATURE_COUNT, Matcher, Probe, Vector


def synthetic_vector(random: Random) -> Vector:
    return tuple(random.uniform(0.18, 0.82) for _ in range(FEATURE_COUNT))


def evaluate(seed: int, trials: int) -> dict:
    if trials < 1:
        raise ValueError("At least one trial is required")
    random = Random(seed)
    gallery = {f"P{number}": synthetic_vector(random) for number in range(1, 6)}
    # Include a deliberately close pair for the explicit ambiguity probe.
    gallery["P2"] = tuple(value + (0.14 if i % 2 else -0.14) for i, value in enumerate(gallery["P1"]))
    matcher = Matcher(gallery)
    correct = false_identification = genuine_rejection = false_match = 0
    keys = list(gallery)
    for index in range(trials):
        key = keys[index % len(keys)]
        wrong_key = keys[(index + 1) % len(keys)]
        probe = Probe(tuple(value + random.uniform(-0.035, 0.035) for value in gallery[key]))
        unknown = Probe(synthetic_vector(random))

        result = matcher.search(probe)
        correct += result.status == "candidate_found" and result.candidates == (key,)
        false_identification += matcher.search(unknown).status == "candidate_found"
        genuine_rejection += matcher.verify(probe, key).status != "candidate_supported"
        false_match += matcher.verify(probe, wrong_key).status == "candidate_supported"

    first, second = gallery["P1"], gallery["P2"]
    midpoint = Probe(tuple((a + b) / 2 for a, b in zip(first, second, strict=True)))
    return {
        "seed": seed,
        "gallery_size": len(gallery),
        "trials_per_metric": trials,
        "search": {
            "true_positive_identification_rate": correct / trials,
            "false_positive_identification_rate": false_identification / trials,
        },
        "verification": {
            "false_non_match_rate": genuine_rejection / trials,
            "false_match_rate": false_match / trials,
        },
        "scenario_results": {
            "midpoint": matcher.search(midpoint).status,
            "low_quality": matcher.search(Probe(first, quality=0.2)).status,
            "suspected_tamper": matcher.search(Probe(first, integrity_ok=False)).status,
            "unenrolled": matcher.verify(Probe(first), "UNKNOWN").status,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--trials", type=int, default=100)
    options = parser.parse_args()
    if options.trials < 1:
        parser.error("--trials must be positive")
    print(json.dumps(evaluate(options.seed, options.trials), indent=2))
