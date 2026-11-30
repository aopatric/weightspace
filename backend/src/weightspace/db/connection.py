"""postgresql connection pool setup for weightspace."""

from __future__ import annotations

import os
from typing import Any

import psycopg_pool


class DatabaseConfigError(ValueError):
    """missing or invalid database connection configuration."""


def get_database_url(env_var: str = "DATABASE_URL") -> str:
    """returns the postgres connection URL from the environment.

    Args:
        env_var: name of the environment variable holding the connection URL.

    Returns:
        non-empty postgres connection string.

    Raises:
        DatabaseConfigError: if the environment variable is unset or blank.
    """
    value = os.environ.get(env_var, "").strip()
    if not value:
        raise DatabaseConfigError(
            f"Environment variable {env_var} must be set and non-empty."
        )
    return value


def create_pool(
    conninfo: str | None = None,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> psycopg_pool.ConnectionPool[Any]:
    """creates an open psycopg connection pool for the target database.

    callers should manage the returned pool as a context manager or call
    pool.close() on shutdown.

    Args:
        conninfo: postgres connection string; defaults to DATABASE_URL.
        min_size: minimum number of warm connections kept in the pool.
        max_size: maximum number of concurrent connections allowed.

    Returns:
        an open psycopg_pool.ConnectionPool instance.

    Raises:
        DatabaseConfigError: if conninfo is omitted and DATABASE_URL is unset,
            or if pool size bounds are invalid.
    """
    if min_size < 1:
        raise DatabaseConfigError(
            f"min_size must be at least 1, got {min_size}."
        )
    if max_size < min_size:
        raise DatabaseConfigError(
            f"max_size ({max_size}) must be >= min_size ({min_size})."
        )
    resolved_conninfo = conninfo if conninfo is not None else get_database_url()
    return psycopg_pool.ConnectionPool(
        conninfo=resolved_conninfo,
        min_size=min_size,
        max_size=max_size,
        kwargs={"connect_timeout": 5},
        open=True,
    )
