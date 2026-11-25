"""Select the SQLite or PostgreSQL backend for the pipeline."""

import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class Postgres:
    def __init__(self, dsn):
        import psycopg

        self.connection = psycopg.connect(dsn, autocommit=True, connect_timeout=10)

    def execute(self, statement, parameters=None):
        if parameters is None:
            return self.connection.execute(statement)
        return self.connection.execute(statement.replace("?", "%s"), parameters)

    def executemany(self, statement, parameters):
        with self.connection.cursor() as cursor:
            cursor.executemany(statement.replace("?", "%s"), parameters)

    def close(self):
        self.connection.close()

    def __enter__(self):
        self.transaction = self.connection.transaction()
        self.transaction.__enter__()
        return self

    def __exit__(self, *exception):
        return self.transaction.__exit__(*exception)


def connect(path, *, initialize=True):
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        db = sqlite3.connect(path, timeout=30)
        if initialize:
            db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
        return db

    db = Postgres(dsn)
    if not initialize:
        return db
    try:
        with db:
            # Serialize database initialization across the worker and manual CLI runs.
            db.execute("SELECT pg_advisory_xact_lock(719241)")
            db.execute((ROOT / "schema_postgres.sql").read_text(encoding="utf-8"))
    except Exception:
        db.close()
        raise
    return db
