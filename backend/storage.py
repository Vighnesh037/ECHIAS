import os

import psycopg


def connect(database="operations"):
    if database not in ("registry", "operations"):
        raise ValueError("Unknown ECHIAS database")
    return psycopg.connect(host="127.0.0.1", port=int(os.getenv("ECHIAS_PG_PORT", "55432")),
                           dbname=database, user="echias_app",
                           password=os.environ["ECHIAS_APP_PASSWORD"], connect_timeout=5)
