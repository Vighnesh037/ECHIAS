"""Versioned review signals derived from the canonical emergency event order."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from operator import itemgetter
import os
import re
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
    "scope_requested": Rule("repeated_scope_expansion", "Repeated requests to expand clinical scope", 3, 30),
    "fingerprint_search": Rule("repeated_candidate_search", "Repeated fingerprint candidate searches", 5, 10),
    "risk_review_outside_duty": Rule("outside_duty_window", "Case opened outside configured duty hours", 1, 60),
    "facility_mismatch": Rule("repeated_facility_mismatch", "Repeated cross-facility case lookups", 3, 10),
}

TIME_OF_DAY = r"(?:[01]\d|2[0-3]):[0-5]\d"
DUTY_WINDOW = re.compile(f"{TIME_OF_DAY}-{TIME_OF_DAY}")


def on_duty(hours, opened_at):
    if not isinstance(hours, str) or not DUTY_WINDOW.fullmatch(hours):
        raise ValueError("Expected UTC duty hours in HH:MM-HH:MM format")
    start, end = hours.split("-")
    observed = datetime.fromisoformat(opened_at)
    if observed.tzinfo is None:
        raise ValueError("Expected a zoned case opening time")
    minute = observed.astimezone(timezone.utc).strftime("%H:%M")
    # Half-open intervals support both overnight and ordinary shifts. Equal
    # endpoints represent a 24-hour shift.
    return start <= minute < end if start < end else minute >= start or minute < end


def outside_duty_window(clinician, opened_at):
    """Return the configured UTC interval if this root case opened outside it."""
    variable = clinician.token_variable.removesuffix("_TOKEN") + "_DUTY_UTC"
    hours = os.getenv(variable, "").strip()
    if hours:
        try:
            return None if on_duty(hours, opened_at) else hours
        except ValueError:
            logging.getLogger(__name__).warning("Skipping duty-window monitoring for invalid %s", variable)
    return None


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
            "evidence": [{"case_id": item["case_id"], "recorded_at": item["timestamp"],
                          **({"duty_window_utc": item["duty_window_utc"]} if "duty_window_utc" in item else {})}
                         for _, item in window],
            "status": "pending", "decisions": [],
        }
    return signals
