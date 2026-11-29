"""forward-only plain SQL migration runner for weightspace."""

from __future__ import annotations

import logging
import os
import pathlib
from typing import Any

import psycopg

logger = logging.getLogger(__name__)

# repo layout: backend/src/weightspace/db/migrate.py -> backend/migrations/
DEFAULT_MIGRATIONS_DIR: pathlib.Path = (
    pathlib.Path(__file__).resolve().parents[3] / "migrations"
)

_CREATE_MIGRATIONS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ DEFAULT NOW() NOT NULL
);
"""


def _ensure_migrations_table(conn: psycopg.Connection[Any]) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(_CREATE_MIGRATIONS_TABLE_SQL)


def _fetch_applied_filenames(conn: psycopg.Connection[Any]) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM schema_migrations;")
        return {row[0] for row in cur.fetchall()}


def _list_migration_files(migrations_dir: pathlib.Path) -> list[pathlib.Path]:
    if not migrations_dir.is_dir():
        raise FileNotFoundError(
            f"Migrations directory does not exist: {migrations_dir}"
        )
    return sorted(migrations_dir.glob("*.sql"))


def apply_migrations(
    conn: psycopg.Connection[Any],
    migrations_dir: pathlib.Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """applies all pending SQL migration files in sorted filename order.

    each unapplied migration runs inside its own transaction along with the
    corresponding insert into schema_migrations, so a failure leaves no
    partial schema changes behind.

    Args:
        conn: open psycopg connection to the target database.
        migrations_dir: directory containing numbered .sql migration files.

    Returns:
        list of migration filenames newly applied during this call.

    Raises:
        FileNotFoundError: if migrations_dir does not exist.
    """
    _ensure_migrations_table(conn)
    applied = _fetch_applied_filenames(conn)
    newly_applied: list[str] = []

    for path in _list_migration_files(migrations_dir):
        if path.name in applied:
            continue
        sql = path.read_text(encoding="utf-8")
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(sql)
            cur.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s);",
                (path.name,),
            )
        logger.info("Applied migration %s", path.name)
        newly_applied.append(path.name)

    return newly_applied


def main() -> None:
    """connects to DATABASE_URL and applies all pending migrations."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL environment variable must be set to run migrations."
        )

    with psycopg.connect(database_url) as conn:
        applied = apply_migrations(conn)

    if applied:
        logger.info("Applied %d migration(s): %s", len(applied), applied)
    else:
        logger.info("Database is already up to date.")


if __name__ == "__main__":
    main()
