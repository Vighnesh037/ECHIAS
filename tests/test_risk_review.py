"""Exercise facility risk signals through the ordinary case, audit and review APIs."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

import clinician_auth
from audit.journal import initialize, reconcile
from emergency_store import case_history, load_case, record_event, save_case, transaction
from risk.evaluate import evaluate
from risk.rules import find_signals
from tests.test_audit_journal import journal, offline_sink
from tests.test_emergency_access import critical, issue, new_case
from tests.test_emergency_cases import CASE, DECISION, auth, client
from tests.test_emergency_fallback import activate, start_fallback
from tests.test_progressive_federation import federation
from tests.test_scope_escalation import escalate


QUEUE = "/review/risk-alerts"
VALIDATE = {"expected_revision": 0, "outcome": "validated", "reason": "The pattern merits a facility investigation."}
OVERTURN = {"expected_revision": 1, "outcome": "overturned", "reason": "The operator confirmed a scheduled training drill."}


@pytest.fixture(autouse=True)
def reviewers(monkeypatch):
    monkeypatch.setenv("ECHIAS_REVIEWER_1_TOKEN", "reviewer")
    monkeypatch.setenv("ECHIAS_REVIEWER_2_TOKEN", "other-reviewer")
    monkeypatch.setenv("ECHIAS_PATIENT_5_TOKEN", "patient")


def alerts(client, actor="reviewer"):
    response = client.get(QUEUE, headers=auth(actor))
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    return response.json()["alerts"]


def denials(client, case, count=3, actor="requester"):
    for _ in range(count):
        response = client.get(case + "/critical", headers=auth(actor))
        assert response.status_code in (401, 403)


def test_window_boundaries_suppression_and_repeatability():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    def event(index, seconds, who="a"):
        return {"event_id": index, "event": "token_use_denied", "case_id": "c", "actor_id": who,
                "timestamp": (start + timedelta(seconds=seconds)).isoformat(), "digest": f"{index:064x}"}
    first = [event(1, 0), event(2, 330), event(3, 600)]
    assert not find_signals("f", first[:2] + [event(3, 601)])
    assert not find_signals("f", first[:2] + [event(3, 500, "b")])
    initial = find_signals("f", first)
    assert len(initial) == 1
    more = first + [event(4, 600), event(5, 1800), event(6, 1801), event(7, 1802)]
    later = find_signals("f", reversed(more))
    assert len(later) == 2 and next(iter(initial)) == next(iter(later))
    assert next(iter(initial)) != next(iter(find_signals("another-facility", first)))
    assert not find_signals("f", first[:2] + [event(3, 100)])


def test_labeled_follow_up_benchmark_counts_benign_alerts_and_missed_activity():
    report = evaluate()
    assert report["counts"] == {"true_positive": 3, "false_positive": 2, "true_negative": 2, "false_negative": 1}
    assert (report["precision"], report["recall"], report["alerts_per_episode"]) == (3 / 5, 3 / 4, 5 / 8)


def test_denials_review_retry_correction_and_authorized_access(client, federation):
    federation()
    first, second = new_case(client, decision=None), new_case(client, decision=None)
    denials(client, first, 2)
    assert alerts(client) == []
    denials(client, second, 2)
    signal, = alerts(client)
    assert (signal["rule"], signal["threshold"], signal["revision"]) == ("repeated_token_denials", 3, 0)
    path = QUEUE + "/" + signal["alert_id"]
    detail = client.get(path, headers=auth("reviewer")).json()
    cases = [row["case_id"] for row in detail["evidence"]]
    assert cases == [first.split("/")[-1], first.split("/")[-1], second.split("/")[-1]]
    assert set(detail["evidence"][0]) == {"case_id", "recorded_at"}
    assert CASE["identifier"] not in str(detail) and CASE["reason"] not in str(detail)
    for token in ("requester", "approver", "patient"):
        assert client.get(QUEUE, headers=auth(token)).status_code == 403
        assert client.post(path + "/decisions", headers=auth(token), json=VALIDATE).status_code == 403
    assert client.get(QUEUE).status_code == 401
    assert alerts(client, "other-reviewer") == []
    assert client.get(path, headers=auth("other-reviewer")).status_code == 404
    assert client.post(path + "/decisions", headers=auth("other-reviewer"), json=VALIDATE).status_code == 404

    def decide(request):
        return client.post(path + "/decisions", headers=auth("reviewer"), json=request)

    assert decide({**VALIDATE, "outcome": "overturned"}).status_code == 409
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(decide, (VALIDATE, VALIDATE)))
    assert [r.status_code for r in attempts] == [200, 200]
    assert attempts[0].json() == attempts[1].json()
    assert decide({**VALIDATE, "outcome": "dismissed"}).status_code == 409
    # A validated signal still permits the independently approved clinical workflow.
    assert client.post(second + "/approval", headers=auth("approver"), json=DECISION).is_success
    assert critical(client, second, issue(client, second)).is_success
    corrected = decide(OVERTURN).json()
    assert (corrected["revision"], corrected["status"]) == (2, "overturned")
    assert [d["outcome"] for d in corrected["decisions"]] == ["validated", "overturned"]
    assert decide(VALIDATE).json() == corrected
    for suffix in ("/audit-history", "/audit-history/fhir"):
        public = client.get(second + suffix, headers=auth("approver"))
        assert public.is_success and "risk_review_" not in public.text and OVERTURN["reason"] not in public.text
    with transaction() as db:
        audit = case_history(db, cases[-1])
        receipts = [row for row in audit["events"] if row["event"] == "risk_review_decision"]
        assert audit["chain_valid"] and [r["details"]["revision"] for r in receipts] == [1, 2]
        assert VALIDATE["reason"] not in str(receipts) and OVERTURN["reason"] not in str(receipts)


def test_fallback_and_volume_use_distinct_root_cases(client):
    one, _ = start_fallback(client)
    assert activate(client, one).is_success and alerts(client) == []
    start_fallback(client)
    assert [row["rule"] for row in alerts(client)] == ["repeated_fallback"]
    parent = new_case(client)
    assert escalate(client, parent).is_success
    new_case(client, decision=None)
    assert [row["rule"] for row in alerts(client)] == ["repeated_fallback"]
    new_case(client, decision=None)
    assert [row["rule"] for row in alerts(client)] == ["high_case_volume", "repeated_fallback"]


def test_denied_actor_and_reviewer_independence(client, monkeypatch):
    case = new_case(client)
    denials(client, case, actor="approver")
    signal, = alerts(client)
    assert signal["actor_id"] == "SYN-APPROVER-1"
    path = QUEUE + "/" + signal["alert_id"]
    first, second = clinician_auth.REVIEWERS
    for actor_id in ("SYN-APPROVER-1", "SYN-CLINICIAN-1"):
        monkeypatch.setattr(clinician_auth, "REVIEWERS", (replace(first, reviewer_id=actor_id), second))
        assert alerts(client) == []
        assert client.get(path, headers=auth("reviewer")).status_code == 403
        assert client.post(path + "/decisions", headers=auth("reviewer"), json=VALIDATE).status_code == 403


@pytest.mark.parametrize("change", ["source", "decision", "missing_decision", "case_binding"])
def test_damaged_history_blocks_review(client, change):
    case = new_case(client)
    denials(client, case)
    path = QUEUE + "/" + alerts(client)[0]["alert_id"]
    assert client.post(path + "/decisions", headers=auth("reviewer"), json=VALIDATE).is_success
    with transaction(write=True) as db:
        if change == "source":
            db.execute("DROP TRIGGER audit_no_update")
            db.execute("UPDATE audit SET body='{}' WHERE json_extract(body, '$.event')='token_use_denied'")
        elif change == "decision":
            db.execute("UPDATE risk_decisions SET reason='Different unrecorded justification'")
        elif change == "missing_decision":
            db.execute("DELETE FROM risk_decisions")
        else:
            record = load_case(db, case.split("/")[-1])
            save_case(db, {**record, "patient_key": "P4"})
    assert client.get(path, headers=auth("reviewer")).status_code == 503
    assert client.post(path + "/decisions", headers=auth("reviewer"), json=OVERTURN).status_code == 503


def test_pending_audit_blocks_incomplete_signals_and_review_receipts_recover(client, journal, offline_sink):
    initialize(8)
    case = new_case(client)
    denials(client, case, count=2)
    offline_sink()
    denials(client, case, count=1)
    assert client.get(QUEUE, headers=auth("reviewer")).status_code == 503
    offline_sink(False)
    reconcile()
    path = QUEUE + "/" + alerts(client)[0]["alert_id"]
    offline_sink()
    assert client.post(path + "/decisions", headers=auth("reviewer"), json=VALIDATE).is_success
    assert client.get(path, headers=auth("reviewer")).status_code == 503
    offline_sink(False)
    reconcile()
    restored = client.get(path, headers=auth("reviewer")).json()
    assert restored["revision"] == 1 and restored["decisions"][0]["reason"] == VALIDATE["reason"]


def test_legacy_cases_are_attributed_to_the_recorded_requesters_facility(client):
    case_id = str(uuid4())
    case = {"case_id": case_id, "patient_key": "P5", "facility_id": "SYN-FACILITY-1",
            "requester_id": "SYN-CLINICIAN-1", "purpose": "emergency_care"}
    with transaction(write=True) as db:
        save_case(db, case)
        record_event(db, case_id, case["requester_id"], "case_created")
        for _ in range(3):
            record_event(db, case_id, case["requester_id"], "token_use_denied", reason="replay")
    assert len(alerts(client)) == 1
    with transaction(write=True) as db:
        save_case(db, {**case, "facility_id": "SYN-FACILITY-2"})
    assert client.get(QUEUE, headers=auth("other-reviewer")).status_code == 503


def test_failure_to_record_review_receipt_rolls_back_private_decision(client):
    case = new_case(client)
    denials(client, case)
    path = QUEUE + "/" + alerts(client)[0]["alert_id"]
    with transaction(write=True) as db:
        db.execute("CREATE TRIGGER reject_risk_receipt BEFORE INSERT ON audit "
                   "WHEN json_extract(NEW.body, '$.event')='risk_review_decision' "
                   "BEGIN SELECT RAISE(ABORT, 'unavailable'); END")
    assert client.post(path + "/decisions", headers=auth("reviewer"), json=VALIDATE).status_code == 503
    with transaction() as db:
        assert db.execute("SELECT count(*) FROM risk_decisions").fetchone()[0] == 0
    assert client.get(path, headers=auth("reviewer")).json()["status"] == "pending"
