"""Versioned review signals derived from the canonical emergency event order."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from operator import itemgetter
from uuid import NAMESPACE_URL, uuid5


@dataclass(frozen=True)
class Rule:
    code: str
    label: str
    threshold: int
    minutes: int


# These operating points are for the synthetic testbed.
RULES = {
    "token_use_denied": Rule("repeated_token_denials", "Repeated emergency token denials", 3, 10),
    "fallback_activated": Rule("repeated_fallback", "Repeated emergency fallback", 2, 1440),
    "case_created": Rule("high_case_volume", "High emergency case volume", 5, 60),
}


def find_signals(facility_id, events):
    windows = {}
    signals = {}
    for event in sorted(events, key=itemgetter("event_id")):
        rule = RULES[event["event"]]
        actor = event["actor_id"]
        when = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            raise ValueError("A risk observation requires a zoned timestamp")
        window = windows.setdefault((rule.code, actor), deque(maxlen=rule.threshold))
        # A backwards clock starts a fresh window. Later appends cannot move
        # an already reviewed signal to a different set of source events.
        if window and when < window[-1][0]:
            window.clear()
        while window and when - window[0][0] > timedelta(minutes=rule.minutes):
            window.popleft()
        already_flagged = len(window) == rule.threshold
        window.append((when, event))
        if already_flagged or len(window) < rule.threshold:
            continue
        digests = "/".join(item["digest"] for _, item in window)
        alert_id = str(uuid5(NAMESPACE_URL, f"https://echias.example/risk/v1/{facility_id}/{rule.code}/{digests}"))
        signals[alert_id] = {
            "alert_id": alert_id, "facility_id": facility_id, "actor_id": actor, "rule": rule.code,
            "label": rule.label, "threshold": rule.threshold, "window_minutes": rule.minutes,
            "detected_at": event["timestamp"], "anchor_case_id": event["case_id"],
            "evidence": [{"case_id": item["case_id"], "recorded_at": item["timestamp"]} for _, item in window],
            "status": "pending", "decisions": [],
        }
    return signals
