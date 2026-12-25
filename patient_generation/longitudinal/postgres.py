"""Exercise actual PostgreSQL 17 constraints in a new, short-lived loopback test container."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import fields
from datetime import date
import json
import os
from pathlib import Path
import secrets
import subprocess
import time

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from database.pilot import project_rows
from providers.pilot import PilotCatalog, PilotVisit
from .registry import require


def catalog(routes):
    return PilotCatalog(tuple(PilotVisit(**{f.name: r[f.name] for f in fields(PilotVisit)}) for r in routes))


def projected(registry, routes, vectors):
    seed = project_rows(registry, catalog(routes))
    biometrics = {(row[0], row[1]): row[2] for name, row in seed.registry if name == "biometrics"}
    require(biometrics == vectors, "Enrollment disagrees with the V2 PostgreSQL loader")
    require(Counter(t for t, _ in seed.operations)["provider_documents"] == len(routes), "Missing routes")
    return seed


@contextmanager
def disposable():
    password = secrets.token_hex(32)
    container = subprocess.check_output([
        "docker", "run", "--rm", "-d", "--publish", "127.0.0.1::5432",
        "--env", "POSTGRES_PASSWORD", "postgres:17-alpine"],
        env=dict(os.environ, POSTGRES_PASSWORD=password), text=True).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip()
        require(port.startswith("127.0.0.1:"), "Postgres was not bound to loopback")
        params = dict(host="127.0.0.1", port=int(port.split(":")[-1]), user="postgres", password=password)
        for _ in range(60):
            try:
                connection = psycopg.connect(**params, dbname="postgres", autocommit=True, connect_timeout=2)
                break
            except psycopg.OperationalError:
                time.sleep(1)
        else:
            raise RuntimeError("Test PostgreSQL did not become ready")
        with connection as db:
            db.execute("CREATE ROLE echias_app")
            db.execute("CREATE DATABASE registry")
            db.execute("CREATE DATABASE operations")
        yield params
    finally:
        subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


def check(seed):
    result = {}
    with disposable() as params:
        for name, rows in (("registry", seed.registry), ("operations", seed.operations)):
            with psycopg.connect(**params, dbname=name) as db:
                result["server_version"] = db.info.server_version
                for path in sorted(Path("database/migrations").glob(f"*_{name}.sql")):
                    db.execute(path.read_text(encoding="utf-8"))
                groups = defaultdict(list)
                for table, row in rows:
                    groups[table].append(row)
                for table, records in groups.items():
                    ident = sql.Identifier(table)
                    with db.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(ident)) as stream:
                        for record in records:
                            stream.write_row(tuple(Jsonb(v) if isinstance(v, dict) else v for v in record))
                    actual = db.execute(sql.SQL("SELECT * FROM {}").format(ident)).fetchall()
                    expected = sorted(records, key=lambda r: r[:2])
                    require(sorted(actual, key=lambda r: r[:2]) == expected, f"Postgres round trip failed for {table}")
                result[name] = {table: len(group) for table, group in groups.items()}
                if name == "operations":
                    require(not db.execute("SELECT 1 FROM events UNION ALL SELECT 1 FROM cases").fetchone(),
                            "Fixture leakage into runtime")
    return result
