"""Compare review rules and a statistical baseline on generated shift counts."""
import argparse
import json
from pathlib import Path

import numpy as np

from risk.rules import RULES


# Each column counts one event type in its own production rule window.
# The label and the workload are sampled before the observations. Busy,
# legitimate shifts overlap with shifts scripted to need independent review.
EVENTS = ("token_use_denied", "fallback_activated", "case_created", "scope_requested", "fingerprint_search")
ORDINARY_RATES = np.array([0.25, 0.12, 1.0, 0.35, 0.8])
REVIEW_INCREASE = np.array([1.45, 0.55, 1.3, 1.2, 1.4])


def shifts(rng, size):
    label = rng.random(size) < 0.18
    busy = rng.random(size) < 0.25
    rates = ORDINARY_RATES * (1 + 1.5 * busy[:, None]) + REVIEW_INCREASE * label[:, None]
    return rng.poisson(rates), label, busy


def model_scores(train, labels, observations):
    mean, scale = train.mean(axis=0), np.maximum(train.std(axis=0), 0.01)

    def features(values):
        return np.column_stack((np.ones(len(values)), (values - mean) / scale))

    def probability(value):
        return 1 / (1 + np.exp(-np.clip(value, -40, 40)))

    design = features(train)
    weights = np.zeros(design.shape[1])
    for _ in range(500):
        residual = probability(design @ weights) - labels
        weights -= 0.15 * (design.T @ residual) / len(labels)
    return probability(features(observations) @ weights)


def rule_alerts(counts):
    thresholds = [RULES[event].threshold for event in EVENTS]
    return np.any(counts >= thresholds, axis=1)


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def average_precision(labels, scores):
    if not labels.any():
        return None
    order = np.argsort(-scores, kind="stable")
    ordered = scores[order]
    # Take each distinct score as a group so ties cannot favor either label.
    ends = np.r_[np.flatnonzero(np.diff(ordered)), len(ordered) - 1]
    positives = np.cumsum(labels[order])[ends]
    added = np.diff(np.r_[0, positives])
    return round(float(np.sum(added * positives / (ends + 1)) / positives[-1]), 4)


def metrics(labels, alerts, busy, scores):
    tp = int(np.count_nonzero(alerts & labels))
    fp = int(np.count_nonzero(alerts & ~labels))
    fn = int(np.count_nonzero(~alerts & labels))
    tn = int(np.count_nonzero(~alerts & ~labels))
    false_alerts = {}
    for name, group in (("ordinary", ~busy), ("busy", busy)):
        benign = group & ~labels
        false_alerts[name] = ratio(int(np.count_nonzero(alerts & benign)), int(np.count_nonzero(benign)))
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn), "average_precision": average_precision(labels, scores),
            "alerts_per_shift": ratio(tp + fp, len(labels)),
            "false_positive_rate_by_workload": false_alerts}


def tune(scores, labels, fixed_alerts):
    best_f1, threshold = -1, 1.0
    for point in np.linspace(0.05, 1, 96):
        alerts = fixed_alerts | (scores >= point)
        tp = np.count_nonzero(labels & alerts)
        f1 = 2 * tp / max(1, labels.sum() + alerts.sum())
        if f1 >= best_f1:
            best_f1, threshold = f1, float(point)
    return round(threshold, 2)


def evaluate(seed):
    rng = np.random.default_rng(seed)
    train, train_labels, _ = shifts(rng, 1200)
    dev, dev_labels, _ = shifts(rng, 400)
    test, labels, busy = shifts(rng, 1000)
    scores = model_scores(train, train_labels, np.vstack((dev, test)))
    dev_scores, test_scores = np.split(scores, [len(dev)])
    model_threshold = tune(dev_scores, dev_labels, False)
    hybrid_threshold = tune(dev_scores, dev_labels, rule_alerts(dev))
    rules = rule_alerts(test)
    return {
        "seed": seed, "unit": "independently generated synthetic shift",
        "size": {"training": len(train), "development": len(dev), "held_out": len(test)},
        "events": list(EVENTS), "held_out_positive_labels": int(labels.sum()),
        "held_out_busy_shifts": int(busy.sum()), "model_threshold": model_threshold,
        "hybrid_threshold": hybrid_threshold,
        "held_out_model_brier_score": round(float(np.mean((test_scores - labels) ** 2)), 4),
        "rules": metrics(labels, rules, busy, rules.astype(float)),
        "model": metrics(labels, test_scores >= model_threshold, busy, test_scores),
        "rules_or_model": metrics(labels, rules | (test_scores >= hybrid_threshold), busy, np.maximum(rules, test_scores)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(evaluate(args.seed), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
