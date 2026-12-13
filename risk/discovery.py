"""Restricted per-facility history of searches and denied cross-facility lookups."""
import json
import re
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException

from emergency_store import audit_digest, canonical, timestamp, transaction
from risk.rules import find_signals


def append(db, facility, actor, event, details, capture_hash=None):
    last = db.execute("SELECT digest FROM discovery_audit WHERE facility=? ORDER BY id DESC LIMIT 1",
                      (facility,)).fetchone()
    previous = last[0] if last else ""
    body = canonical({"facility": facility, "actor_id": actor, "event": event, "timestamp": timestamp(), "details": details})
    db.execute("INSERT INTO discovery_audit(facility, capture_hash, body, previous, digest) VALUES(?,?,?,?,?)",
               (facility, capture_hash, body, previous, audit_digest(previous, body)))


def record_search(facility_id, clinician_id, capture_id):
    capture_hash = sha256(capture_id.encode()).hexdigest()
    with transaction(write=True) as db:
        if not db.execute("SELECT 1 FROM discovery_audit WHERE facility=? AND capture_hash=?",
                          (facility_id, capture_hash)).fetchone():
            append(db, facility_id, clinician_id, "fingerprint_search", {"capture_hash": capture_hash}, capture_hash)


def validate_review(details, actor):
    if set(details) != {"alert_id", "decision"} or not isinstance(details["alert_id"], str):
        raise ValueError("Invalid discovery review")
    if str(UUID(details["alert_id"])) != details["alert_id"]:
        raise ValueError("Invalid discovery alert ID")
    decision = details["decision"]
    fields = {"revision", "reviewer_id", "outcome", "reason", "recorded_at"}
    if not isinstance(decision, dict) or set(decision) != fields:
        raise ValueError("Invalid discovery decision fields")
    if (decision["reviewer_id"] != actor or type(decision["revision"]) is not int or decision["revision"] < 1
            or decision["outcome"] not in ("validated", "dismissed", "overturned")
            or not isinstance(decision["reason"], str) or not 8 <= len(decision["reason"].strip()) <= 500
            or not isinstance(decision["recorded_at"], str) or datetime.fromisoformat(decision["recorded_at"]).tzinfo is None):
        raise ValueError("Invalid discovery decision")


def validated_activity(row, previous):
    if row["previous"] != previous or not isinstance(row["body"], str) or row["digest"] != audit_digest(previous, row["body"]):
        raise ValueError("Invalid discovery audit chain")
    item = json.loads(row["body"])
    if (not isinstance(item, dict) or set(item) != {"facility", "actor_id", "event", "timestamp", "details"}
            or item["facility"] != row["facility"] or not isinstance(item["details"], dict)
            or not all(isinstance(item[k], str) and item[k] for k in ("facility", "actor_id", "timestamp"))
            or canonical(item) != row["body"]):
        raise ValueError("Invalid discovery audit body")
    if datetime.fromisoformat(item["timestamp"]).tzinfo is None:
        raise ValueError("Discovery activity requires a zoned timestamp")
    details = item["details"]
    if item["event"] == "facility_mismatch" and row["capture_hash"] is None and details == {}:
        return item
    if item["event"] == "fingerprint_search" and isinstance(row["capture_hash"], str):
        if re.fullmatch("[0-9a-f]{64}", row["capture_hash"]) and details == {"capture_hash": row["capture_hash"]}:
            return item
    if item["event"] == "review" and row["capture_hash"] is None:
        validate_review(details, item["actor_id"])
        return item
    raise ValueError("Invalid discovery activity")


def discovery_signals(db, facility, outcomes):
    previous = ""
    observations, reviews = [], []
    try:
        for row in db.execute("SELECT * FROM discovery_audit WHERE facility=? ORDER BY id", (facility,)):
            item = validated_activity(row, previous)
            previous = row["digest"]
            if item["event"] != "review":
                observations.append({k: item[k] for k in ("actor_id", "event", "timestamp")}
                                    | {"case_id": None, "digest": previous, "event_id": row["id"]})
            else:
                reviews.append(item)
        signals = find_signals(facility, observations)
        for item in reviews:
            details = item["details"]
            signal = signals[details["alert_id"]]
            decision = details["decision"]
            if (decision["reviewer_id"] == signal["actor_id"] or decision["revision"] != len(signal["decisions"]) + 1
                    or decision["outcome"] not in outcomes[signal["status"]]):
                raise ValueError
            signal["decisions"].append(decision)
            signal["status"] = decision["outcome"]
        return signals
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise HTTPException(503, detail="Facility discovery history could not be verified") from exc
