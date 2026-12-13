"""Independent institutional review of explained emergency access signals."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from clinician_auth import Reviewer, require_reviewer
from emergency_cases import CaseReason
from emergency_store import record_event, timestamp, transaction
from risk.discovery import append as append_discovery
from risk.history import DECISION_FIELDS, OUTCOMES, REVIEW_EVENT, decision_digest, facility_signals


router = APIRouter(prefix="/review/risk-alerts", tags=["institutional risk review"])


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    outcome: Literal["validated", "dismissed", "overturned"]
    reason: CaseReason


def independent(signal, participants, reviewer):
    return signal["actor_id"] != reviewer.reviewer_id and all(
        reviewer.reviewer_id not in participants[item["case_id"]] for item in signal["evidence"] if item["case_id"])


def summary(signal):
    keys = ("alert_id", "facility_id", "actor_id", "rule", "label", "threshold", "window_minutes", "detected_at", "status")
    return {**{key: signal[key] for key in keys}, "revision": len(signal["decisions"])}


def detail(signal):
    return {**summary(signal), "evidence": signal["evidence"], "decisions": signal["decisions"],
            "allowed_outcomes": OUTCOMES[signal["status"]]}


def reviewable(db, alert_id, reviewer):
    signals, participants = facility_signals(db, reviewer.facility_id)
    signal = signals.get(str(alert_id))
    if signal is None:
        raise HTTPException(404, detail="Risk alert not found")
    if not independent(signal, participants, reviewer):
        raise HTTPException(403, detail="An independent facility reviewer is required")
    return signal


@router.get("")
def list_alerts(response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        signals, participants = facility_signals(db, reviewer.facility_id)
        alerts = [summary(signal) for signal in signals.values() if independent(signal, participants, reviewer)]
    return {"alerts": sorted(reversed(alerts), key=lambda item: item["detected_at"], reverse=True)}


@router.get("/{alert_id}")
def inspect_alert(alert_id: UUID, response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction() as db:
        return detail(reviewable(db, alert_id, reviewer))


@router.post("/{alert_id}/decisions")
def decide_alert(alert_id: UUID, request: Decision, response: Response, reviewer: Reviewer = Depends(require_reviewer)):
    response.headers["Cache-Control"] = "no-store"
    with transaction(write=True) as db:
        signal = reviewable(db, alert_id, reviewer)
        decisions = signal["decisions"]
        expected = request.expected_revision
        if expected < len(decisions):
            prior = decisions[expected]
            if (prior["reviewer_id"], prior["outcome"], prior["reason"]) == (
                    reviewer.reviewer_id, request.outcome, request.reason):
                return detail(signal)
        if expected != len(decisions):
            raise HTTPException(409, detail="The alert was updated. Refresh its review history.")
        if request.outcome not in OUTCOMES[signal["status"]]:
            raise HTTPException(409, detail="This outcome is unavailable for the current alert status")
        decision = {"revision": expected + 1, "reviewer_id": reviewer.reviewer_id, "outcome": request.outcome,
                    "reason": request.reason, "recorded_at": timestamp()}
        if signal["anchor_case_id"] is None:
            append_discovery(db, reviewer.facility_id, reviewer.reviewer_id, "review",
                             {"alert_id": str(alert_id), "decision": decision})
        else:
            row = {**decision, "alert_id": str(alert_id), "case_id": signal["anchor_case_id"]}
            db.execute("INSERT INTO risk_decisions (alert_id, revision, case_id, reviewer_id, outcome, reason, recorded_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", tuple(row[k] for k in DECISION_FIELDS))
            record_event(db, row["case_id"], reviewer.reviewer_id, REVIEW_EVENT,
                         alert_id=str(alert_id), revision=decision["revision"], decision_digest=decision_digest(row))
        decisions.append(decision)
        signal["status"] = request.outcome
        return detail(signal)
