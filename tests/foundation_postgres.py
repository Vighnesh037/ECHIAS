"""Run explicitly after database.setup against the local synthetic cluster."""
from uuid import uuid4

import psycopg
import pytest

from backend.storage import connect
from database.setup import CONFIG, owner
from fingerprints.matching import Matcher, Probe
from database.seeds import SCENARIOS


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    for line in CONFIG.read_text().splitlines():
        key, value = line.split("=", 1)
        monkeypatch.setenv(key, value)


def test_registry():
    with connect("registry") as db:
        for table, count in dict(patients=1000, doctors=100, hospitals=10,
                                 affiliations=134, biometrics=2000).items():
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (count,)
            for action in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not db.execute("SELECT has_table_privilege(%s,%s)", (table, action)).fetchone()[0]
        gallery = dict(db.execute("SELECT patient,features FROM biometrics WHERE finger='left_index'"))
        assert len(gallery) == 1000
        assert Matcher(gallery).search(Probe(gallery["ABHA000001"])).candidates == ("ABHA000001",)
        assert db.execute("SELECT count(*) FROM doctors WHERE suspended OR valid_until < current_date").fetchone() == (2,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE doctors SET suspended=false WHERE false")


def test_scenarios():
    with owner("operations") as db, connect("registry") as registry:
        rows = db.execute("SELECT scenario,patient,doctor,hospital FROM test_scenarios").fetchall()
        assert len(rows) == 56
        assert {row[0] for row in rows} == set(SCENARIOS)
        patients = {row[0] for row in registry.execute("SELECT id FROM patients")}
        affiliations = set(registry.execute("SELECT doctor,hospital FROM affiliations"))
        for _, patient, doctor, hospital in rows:
            assert patient in patients and (doctor, hospital) in affiliations


def test_operations():
    with connect() as db, db.transaction(force_rollback=True):
        assert dict(db.execute("SELECT role,count(*) FROM accounts GROUP BY role")) == {
            "super_admin": 1, "doctor": 100, "hospital": 10}
        case = uuid4()
        db.execute("""INSERT INTO cases(id,doctor,hospital,scenario,justification,urgency)
                      VALUES (%s,'DR10001','HFR001','accident','simulation','high')""", (case,))
        event, = db.execute("""INSERT INTO events(case_id,actor,action,details)
                               VALUES (%s,'DR10001','test','{}') RETURNING id""", (case,)).fetchone()
        for query in ("DELETE FROM events", "UPDATE events SET action='changed'",
                      "UPDATE accounts SET role='doctor'", "SELECT * FROM test_scenarios"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(query + " WHERE false")
        insert = "INSERT INTO notifications(id,case_id,disclosure,recipient) VALUES (%s,%s,%s,'sim:000001')"
        db.execute(insert, (uuid4(), case, event))
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(insert, (uuid4(), case, event))
