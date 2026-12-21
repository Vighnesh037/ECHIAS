"""Read-only HPR and HFR checks for each authentication boundary."""
from backend.storage import connect


def affiliations(account):
    with connect("registry") as registry:
        rows = registry.execute("""
            SELECT h.id,h.name,d.name,d.specialty FROM doctors d
            JOIN affiliations a ON d.id=a.doctor
            JOIN hospitals h ON h.id=a.hospital
            WHERE d.id=%s AND NOT d.suspended AND d.valid_until >= current_date
              AND h.valid_until >= current_date ORDER BY h.id
        """, (account,))
        return {hid: dict(hospital=name, doctor=doctor, specialty=specialty)
                for hid, name, doctor, specialty in rows}


def permitted(role, account, hospital):
    if role == "super_admin":
        return hospital is None
    return role == "doctor" and hospital in affiliations(account)
