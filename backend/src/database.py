"""Shared connection pool and transactional, versioned schema installation.

psycopg_pool is a production dependency; the in-memory backend used by tests
imports this module lazily so the pool package is not required there.
"""
from pathlib import Path

from src.config import settings


def _build_pool():
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    return ConnectionPool(
        settings.database_url, min_size=1, max_size=6, timeout=8,
        kwargs={"row_factory": dict_row}, open=False,
    )


class _LazyPool:
    def __init__(self):
        self._pool = None

    def open(self, wait=True):
        self._pool = _build_pool()
        self._pool.open(wait=wait)

    def close(self):
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    def connection(self):
        if self._pool is None:
            self.open()
        return self._pool.connection()


pool = _LazyPool()


def migrate() -> None:
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(71928)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (filename text PRIMARY KEY)")
        completed = {row["filename"] for row in conn.execute("SELECT filename FROM schema_version")}
        for migration in sorted(migrations.glob("*.sql")):
            if migration.name not in completed:
                conn.execute(migration.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_version VALUES (%s)", (migration.name,))
