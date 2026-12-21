"""Bootstrap a dedicated local Compose cluster. Run from the project root."""
import os
import secrets
import subprocess
from collections import defaultdict
from pathlib import Path

import psycopg
from psycopg import sql

from database.seeds import operations
from database.enroll import enroll
from government.fixtures import registry

CONFIG = Path(".env.foundation")


def owner(name):
    return psycopg.connect(host="127.0.0.1", port=int(os.getenv("ECHIAS_PG_PORT", "55432")),
                           user="postgres", password=os.environ["ECHIAS_OWNER_PASSWORD"],
                           dbname=name, autocommit=True)


def migrate(name, fixtures):
    with owner(name) as db, db.transaction():
        db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        db.execute("CREATE TABLE IF NOT EXISTS migrations (version text PRIMARY KEY)")
        for path in sorted(Path("database/migrations").glob(f"*_{name}.sql")):
            if db.execute("SELECT 1 FROM migrations WHERE version=%s", (path.name,)).fetchone():
                continue
            db.execute(path.read_text(encoding="utf8"))
            db.execute("INSERT INTO migrations VALUES (%s)", (path.name,))
        if not db.execute("SELECT 1 FROM migrations WHERE version='seed1'").fetchone():
            batches = defaultdict(list)
            for table, values in fixtures():
                batches[table].append(values)
            with db.cursor() as cur:
                for table, rows in batches.items():
                    with cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as stream:
                        for values in rows:
                            stream.write_row(values)
            db.execute("INSERT INTO migrations VALUES ('seed1')")


def main():
    if not CONFIG.exists():
        with CONFIG.open("x") as env:
            for role in ("OWNER", "APP"):
                env.write(f"ECHIAS_{role}_PASSWORD={secrets.token_hex(32)}\n")
    for line in CONFIG.read_text().splitlines():
        key, value = line.split("=", 1)
        os.environ[key] = value
    subprocess.run(["docker", "compose", "--env-file", str(CONFIG), "-f",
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
    migrate("registry", registry)
    migrate("operations", operations)
    with owner("registry") as registry_db:
        hospitals = registry_db.execute("SELECT id FROM hospitals").fetchall()
    with owner("operations") as db, db.transaction():
        for hospital, in hospitals:
            db.execute("INSERT INTO accounts(id,role) VALUES (%s,'hospital') ON CONFLICT DO NOTHING",
                       (hospital,))
            db.execute("""INSERT INTO login_state(account)
                          SELECT id FROM accounts WHERE id=%s AND role='hospital'
                          ON CONFLICT DO NOTHING""", (hospital,))
        enroll(db)


if __name__ == "__main__":
    main()
