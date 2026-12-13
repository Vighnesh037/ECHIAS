"""Rebuild facility signals and verify their private review records."""
from hashlib import sha256

from fastapi import HTTPException

import clinician_auth
from audit.spool import require_reconciled
from emergency_store import canonical, case_binding, case_history
from patients.history import accountability_case
from risk.discovery import discovery_signals
from risk.rules import RULES, find_signals, on_duty


REVIEW_EVENT = "risk_review_decision"
OUTCOMES = {"pending": ("validated", "dismissed"), "validated": ("overturned",),
            "dismissed": ("validated",), "overturned": ("validated",)}
DECISION_FIELDS = ("alert_id", "revision", "case_id", "reviewer_id", "outcome", "reason", "recorded_at")


def integrity_failure():
    return HTTPException(503, detail="Facility risk history could not be verified")


def decision_digest(row):
    return sha256(canonical([row[key] for key in DECISION_FIELDS]).encode()).hexdigest()


def checked_events(db, case):
    history = case_history(db, case["case_id"])
    if not history["chain_valid"]:
        raise integrity_failure()
    events = history["events"]
    created = events[0]
    if created["event"] != "case_created" or created["actor_id"] != case["requester_id"]:
        raise integrity_failure()
    if "case_binding" in created["details"]:
        if created["details"]["case_binding"] != case_binding(case):
            raise integrity_failure()
    elif not any(staff.clinician_id == created["actor_id"] and staff.facility_id == case["facility_id"]
                 for staff in clinician_auth.CLINICIANS):
        # Older creation events predate the binding. Check their recorded
        # requester against the local facility registry before attributing them.
        raise integrity_failure()
    return events


def facility_signals(db, facility_id):
    require_reconciled(db)
    observations, participants, receipts = [], {}, {}
    cases = db.execute("SELECT id FROM cases WHERE json_extract(body, '$.facility_id')=?", (facility_id,))
    for row in cases:
        case_id = row["id"]
        case = accountability_case(db, case_id)
        events = checked_events(db, case)
        participants[case_id] = set()
        counted_case_events = set()
        for entry in events:
            name, actor, details = entry["event"], entry["actor_id"], entry["details"]
            if name == REVIEW_EVENT:
                alert_id, revision = details.get("alert_id"), details.get("revision")
                if (not isinstance(alert_id, str) or type(revision) is not int or revision < 1
                        or (alert_id, revision) in receipts):
                    raise integrity_failure()
                receipts[alert_id, revision] = (case_id, actor, details.get("decision_digest"))
            elif not name.startswith(("risk_review_", "patient_notification_", "patient_concern_")):
                participants[case_id].add(actor)
            if name in RULES:
                if name in {"case_created", "fallback_activated"}:
                    if actor != case["requester_id"]:
                        raise integrity_failure()
                    if name in counted_case_events or (name == "case_created" and "parent_case_id" in details):
                        continue
                    counted_case_events.add(name)
                observation = {k: entry[k] for k in ("event_id", "event", "actor_id", "case_id", "timestamp", "digest")}
                if name == "risk_review_outside_duty":
                    if (actor != case["requester_id"] or name in counted_case_events
                            or set(details) != {"opened_at", "duty_window_utc"} or details["opened_at"] != case.get("created_at")):
                        raise integrity_failure()
                    try:
                        if on_duty(details["duty_window_utc"], details["opened_at"]):
                            raise integrity_failure()
                    except (TypeError, ValueError, OverflowError) as exc:
                        raise integrity_failure() from exc
                    counted_case_events.add(name)
                    observation.update(timestamp=details["opened_at"], duty_window_utc=details["duty_window_utc"])
                observations.append(observation)
    try:
        signals = find_signals(facility_id, observations)
    except (ValueError, OverflowError) as exc:
        raise integrity_failure() from exc

    rows = db.execute("SELECT d.* FROM risk_decisions d JOIN cases c ON c.id=d.case_id "
                      "WHERE json_extract(c.body, '$.facility_id')=? ORDER BY d.alert_id, d.revision", (facility_id,))
    for row in rows:
        signal = signals.get(row["alert_id"])
        if (signal is None or signal["anchor_case_id"] != row["case_id"]
                or type(row["revision"]) is not int or row["revision"] != len(signal["decisions"]) + 1
                or not all(isinstance(row[k], str) and row[k] for k in DECISION_FIELDS if k != "revision")
                or row["outcome"] not in OUTCOMES[signal["status"]]
                or receipts.pop((row["alert_id"], row["revision"]), None) !=
                (row["case_id"], row["reviewer_id"], decision_digest(row))):
            raise integrity_failure()
        signal["status"] = row["outcome"]
        signal["decisions"].append({k: row[k] for k in ("revision", "reviewer_id", "outcome", "reason", "recorded_at")})
    if receipts:
        raise integrity_failure()
    signals.update(discovery_signals(db, facility_id, OUTCOMES))
    return signals, participants
