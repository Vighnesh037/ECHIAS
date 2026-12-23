"""Bootstrap a dedicated local Compose cluster. Run from the project root."""
import argparse
import os
import secrets
import subprocess
from collections import defaultdict
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from database.seeds import operations
from database.enroll import DIRECTORY, enroll
from government.fixtures import registry

CONFIG = Path(".env.foundation")


def owner(name):
    return psycopg.connect(host="127.0.0.1", port=int(os.getenv("ECHIAS_PG_PORT", "55432")),
                           user="postgres", password=os.environ["ECHIAS_OWNER_PASSWORD"],
                           dbname=name, autocommit=True)


def migrate(name, fixtures, seed="seed1"):
    with owner(name) as db, db.transaction():
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("CREATE TABLE IF NOT EXISTS migrations (version text PRIMARY KEY)")
        existing = db.execute("SELECT version FROM migrations WHERE version IN ('seed1','pilot-v2-v3')").fetchall()
        if existing and existing != [(seed,)]:
            raise RuntimeError("Refusing to mix pilot and foundation data")
        for path in sorted(Path("database/migrations").glob(f"*_{name}.sql")):
            if db.execute("SELECT 1 FROM migrations WHERE version=%s", (path.name,)).fetchone():
                continue
            db.execute(path.read_text(encoding="utf8"))
            db.execute("INSERT INTO migrations VALUES (%s)", (path.name,))
        if not existing:
            batches = defaultdict(list)
            for table, values in fixtures:
                batches[table].append(values)
            with db.cursor() as cur:
                for table, rows in batches.items():
                    with cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as stream:
                        for values in rows:
                            stream.write_row(tuple(Jsonb(x) if isinstance(x, dict) else x for x in values))
            db.execute("INSERT INTO migrations VALUES (%s)", (seed,))


def main(*, pilot=False):
    config, directory = CONFIG, DIRECTORY
    compose = ["docker", "compose"]
    if pilot:
        from database import pilot as dataset
        data = dataset.load()
        config, directory = dataset.CONFIG, dataset.ENROLLMENT
        compose.extend(["-p", "echias-pilot"])
    if not config.exists():
        with config.open("x") as env:
            if pilot:
                env.write("ECHIAS_PG_PORT=55434\n")
            for role in ("OWNER", "APP"):
                env.write(f"ECHIAS_{role}_PASSWORD={secrets.token_hex(32)}\n")
    for line in config.read_text().splitlines():
        key, value = line.split("=", 1)
        os.environ[key] = value
    subprocess.run([*compose, "--env-file", str(config), "-f",
                    "compose.foundation.yaml", "up", "-d", "--wait"], check=True)
    with owner("postgres") as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='echias_app'").fetchone():
            db.execute(sql.SQL("CREATE ROLE echias_app LOGIN PASSWORD {}").format(
                sql.Literal(os.environ["ECHIAS_APP_PASSWORD"])))
        for name in ("registry", "operations"):
            if not db.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            db.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
            db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO echias_app").format(sql.Identifier(name)))
    if pilot:
        migrate("registry", data.registry, "pilot-v2-v3")
        migrate("operations", data.operations, "pilot-v2-v3")
    else:
        migrate("registry", registry())
        migrate("operations", operations())
    with owner("registry") as registry_db:
        hospitals = registry_db.execute("SELECT id FROM hospitals").fetchall()
    with owner("operations") as db, db.transaction():
        for hospital, in hospitals:
            db.execute("INSERT INTO accounts(id,role) VALUES (%s,'hospital') ON CONFLICT DO NOTHING",
                       (hospital,))
            db.execute("""INSERT INTO login_state(account)
                          SELECT id FROM accounts WHERE id=%s AND role='hospital'
                          ON CONFLICT DO NOTHING""", (hospital,))
        enroll(db, directory)
    if pilot:
        data.verify_loaded()
        print("Verified pilot registry, accounts, scan mappings and all 50 provider documents.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="Use an isolated V2 registry and V3 document pilot")
    main(pilot=parser.parse_args().pilot)
