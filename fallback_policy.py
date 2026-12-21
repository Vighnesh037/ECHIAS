"""Local operator controls for synthetic facility approver coverage."""
import argparse
from datetime import datetime, timezone
from time import time

from fastapi import HTTPException

from clinician_auth import FACILITY_ACTIVE, facility_active
from emergency_store import transaction

URGENCY_CRITERIA = ("immediate_threat_to_life", "imminent_serious_harm")
FALLBACK_CATEGORIES = frozenset({"allergies", "active_medications"})
FALLBACK_SECONDS = 60
MAX_OUTAGE_MINUTES = 60


def coverage_outage(db, facility_id, now):
    row = db.execute(
        "SELECT unavailable_until, reason FROM facility_coverage WHERE facility_id = ? AND unavailable_until > ?",
        (facility_id, now),
    ).fetchone()
    return dict(row) if row else None


def record_outage(facility_id, minutes, reason):
    if type(minutes) is not int or not 1 <= minutes <= MAX_OUTAGE_MINUTES:
        raise ValueError(f"Coverage windows must be between 1 and {MAX_OUTAGE_MINUTES} minutes.")
    reason = reason.strip()
    if not 8 <= len(reason) <= 500:
        raise ValueError("Provide a coverage reason between 8 and 500 characters.")
    with transaction(write=True) as db:
        if not facility_active(facility_id, db=db):
            raise ValueError("Choose an active synthetic facility.")
        now = int(time())
        active = coverage_outage(db, facility_id, now)
        if active:
            if active["reason"] == reason:
                return active
            raise ValueError("An outage is already active. Restore coverage before recording a new outage.")
        until = now + minutes * 60
        db.execute(
            "INSERT INTO facility_coverage(facility_id, unavailable_until, reason) VALUES (?, ?, ?) "
            "ON CONFLICT(facility_id) DO UPDATE SET unavailable_until = excluded.unavailable_until, "
            "reason = excluded.reason",
            (facility_id, until, reason),
        )
        return {"unavailable_until": until, "reason": reason}


def restore_coverage(facility_id):
    from emergency_cases import close_facility_fallbacks

    if facility_id not in FACILITY_ACTIVE:
        raise ValueError("Unknown synthetic facility.")
    with transaction(write=True) as db:
        db.execute("DELETE FROM facility_coverage WHERE facility_id = ?", (facility_id,))
        close_facility_fallbacks(db, facility_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="action", required=True)
    outage = command.add_parser("outage", help="Record a confirmed, temporary absence of facility approver coverage")
    outage.add_argument("facility", choices=sorted(FACILITY_ACTIVE))
    outage.add_argument("--minutes", required=True, type=int)
    outage.add_argument("--reason", required=True)
    restore = command.add_parser("restore", help="Restore coverage and close active fallback access at this facility")
    restore.add_argument("facility", choices=sorted(FACILITY_ACTIVE))
    args = parser.parse_args()
    try:
        if args.action == "outage":
            window = record_outage(args.facility, args.minutes, args.reason)
            until = datetime.fromtimestamp(window["unavailable_until"], timezone.utc).isoformat()
            print(f"{args.facility} approver outage recorded until {until}.")
        else:
            restore_coverage(args.facility)
            print(f"{args.facility} approver coverage restored.")
    except ValueError as exc:
        parser.error(str(exc))
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")


if __name__ == "__main__":
    main()
