"""Measure the three risk rules on fixed, labeled synthetic review scenarios."""
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from risk.rules import find_signals


# Each label describes the investigator's ground truth for a separate episode.
# Identical event patterns can have different legitimate operational explanations.
SCENARIOS = (
    ("ordinary_shift", False, "case_created", (0, 20, 40)),
    ("planned_surge", False, "case_created", (0, 5, 10, 15, 20)),
    ("unjustified_case_opening", True, "case_created", (0, 5, 10, 15, 20)),
    ("credential_typo", False, "token_use_denied", (0,)),
    ("repeated_unapproved_use", True, "token_use_denied", (0, 1, 3)),
    ("documented_coverage_outage", False, "fallback_activated", (0, 180)),
    ("avoidable_fallback_use", True, "fallback_activated", (0, 180)),
    ("single_unjustified_case", True, "case_created", (0,)),
)


def evaluate():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    counts = {"true_positive": 0, "false_positive": 0, "true_negative": 0, "false_negative": 0}
    scenarios = []
    for name, needs_review, kind, minutes in SCENARIOS:
        events = []
        for index, minute in enumerate(minutes, 1):
            events.append({"event_id": index, "event": kind, "actor_id": "synthetic-subject", "case_id": f"case-{index}",
                           "timestamp": (start + timedelta(minutes=minute)).isoformat(),
                           "digest": sha256(f"{name}/{index}".encode()).hexdigest()})
        rules = [signal["rule"] for signal in find_signals("synthetic-facility", events).values()]
        matched = bool(rules) == needs_review
        classification = ("true_" if matched else "false_") + ("positive" if rules else "negative")
        counts[classification] += 1
        scenarios.append({"scenario": name, "needs_follow_up": needs_review, "rules": rules, "result": classification})
    true, false, missed = counts["true_positive"], counts["false_positive"], counts["false_negative"]
    return {"unit": "synthetic episode", "counts": counts,
            "precision": true / (true + false) if true + false else None,
            "recall": true / (true + missed) if true + missed else None,
            "alerts_per_episode": sum(len(s["rules"]) for s in scenarios) / len(scenarios), "scenarios": scenarios}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
