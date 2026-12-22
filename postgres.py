"""PostgreSQL backend for Tomato's shared SQL statements."""

import psycopg


def row_factory(cursor):
    names = [col.name for col in cursor.description or []]

    class Record(tuple):
        def keys(self):
            return names

        def __getitem__(self, key):
            return super().__getitem__(
                names.index(key) if isinstance(key, str) else key
            )

    return Record


class Postgres:
    def __init__(self, dsn):
        self.conn = psycopg.connect(dsn, connect_timeout=8, row_factory=row_factory)

    def execute(self, statement, params=()):
        return self.conn.execute(statement.replace("?", "%s"), params)

    def executemany(self, statement, values):
        with self.conn.cursor() as cur:
            cur.executemany(statement.replace("?", "%s"), values)

    def executescript(self, ddl):
        # This handles only internal static DDL. Serialize startup across processes.
        self.execute("select pg_advisory_xact_lock(76100)")
        ddl = (
            ddl.replace("pragma journal_mode=wal;", "")
            .replace("teams(id integer primary key", "teams(id serial primary key")
            .replace("jobs(id integer primary key", "jobs(id serial primary key")
            .replace(" real", " double precision")
            .replace("vector blob", "vector bytea")
        )
        self.conn.execute(ddl)

    def begin_write(self):
        # Match SQLite BEGIN IMMEDIATE for read-modify-write reservations and job claims.
        self.execute("select pg_advisory_xact_lock(76101)")

    def commit(self):
        self.conn.commit()

    def rollback(self):
        if not self.conn.closed:
            self.conn.rollback()

    def close(self):
        self.conn.close()
