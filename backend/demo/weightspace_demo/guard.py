"""startup guard for the local staging image.

refuses to start unless the database is local and named for staging or
tests, and, with demo mode on, the app config is local too. the database
rules apply whether or not demo mode is on: ``DEMO_MODE`` decides which
routes are served, never whether the locality check runs.

refusal messages name the broken rule, host and database name only: never
the URL, conninfo, user or password.

run ``python -m weightspace_demo.guard`` before migrations; it exits 0 when
every rule holds and 1 otherwise.
"""

from __future__ import annotations

import dataclasses
import ipaddress
import os
import sys
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any

import psycopg
from psycopg import conninfo as pg_conninfo

from weightspace.api import config

DEMO_MODE_ON: frozenset[str] = frozenset({"1", "true"})
DEMO_MODE_OFF: frozenset[str] = frozenset({"", "0", "false"})
LOCAL_DB_HOSTS: frozenset[str] = frozenset(
    {"localhost", "127.0.0.1", "::1", "postgres-staging"}
)
LOCAL_APP_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1"})
DB_NAME_SUFFIXES: tuple[str, ...] = ("_staging", "_test")
FORBIDDEN_ENV_VARS: tuple[str, ...] = (
    "PGHOST",
    "PGHOSTADDR",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGDATABASE",
)
FORBIDDEN_KEYS: tuple[str, ...] = ("service", "hostaddr")
CONNECT_TIMEOUT_S = 5

Connect = Callable[..., psycopg.Connection[Any]]


class GuardError(RuntimeError):
    """the staging app refuses to start; carries rule, host and dbname only."""

    def __init__(
        self,
        rule: str,
        *,
        host: str | None = None,
        dbname: str | None = None,
    ) -> None:
        """builds the message from the broken rule, host and dbname only."""
        self.rule = rule
        self.host = host
        self.dbname = dbname
        parts = [f"refusing to start: {rule}"]
        if host is not None:
            parts.append(f"host={host!r}")
        if dbname is not None:
            parts.append(f"dbname={dbname!r}")
        super().__init__("; ".join(parts))


@dataclasses.dataclass(frozen=True)
class GuardResult:
    """outcome of a passed guard run."""

    demo_mode: bool
    host: str
    dbname: str


def parse_demo_mode(raw: str | None) -> bool:
    """strict ``DEMO_MODE`` parser (not ``config._parse_bool``).

    Args:
        raw: the raw environment value, or None when unset.

    Returns:
        True for ``1``/``true``; False for unset, empty, ``0`` or ``false``
        (case and surrounding whitespace ignored).

    Raises:
        GuardError: for any other value.
    """
    value = (raw or "").strip().lower()
    if value in DEMO_MODE_ON:
        return True
    if value in DEMO_MODE_OFF:
        return False
    raise GuardError("DEMO_MODE must be unset, empty, 0, false, 1 or true")


def _is_local_db_host(host: str) -> bool:
    if host.startswith("/") or host in LOCAL_DB_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_db_url(url: str, env: Mapping[str, str]) -> tuple[str, str]:
    """checks that a database URL names a local staging or test database.

    Args:
        url: postgres URL or key=value conninfo string.
        env: environment the connection is made from (libpq reads ``PG*``).

    Returns:
        the (host, dbname) pair the URL targets.

    Raises:
        GuardError: naming the first rule the URL breaks.
    """
    for var in FORBIDDEN_ENV_VARS:
        if env.get(var):
            raise GuardError(f"environment variable {var} must not be set")
    if not url.strip():
        raise GuardError("DATABASE_URL must be set")
    try:
        params: dict[str, Any] = pg_conninfo.conninfo_to_dict(url)
    except (psycopg.ProgrammingError, TypeError, ValueError):
        # the parser's message may echo parts of the URL: drop it.
        raise GuardError("DATABASE_URL does not parse") from None

    raw_dbname = params.get("dbname")
    dbname = str(raw_dbname) if raw_dbname else None
    for key in FORBIDDEN_KEYS:
        if params.get(key) is not None:
            raise GuardError(
                f"connection key {key!r} is not allowed", dbname=dbname
            )

    raw_host = params.get("host")
    if raw_host is None or not str(raw_host).strip():
        raise GuardError(
            "database host must be given explicitly (unix socket dir, "
            "loopback or postgres-staging)",
            dbname=dbname,
        )
    host = str(raw_host)
    if "," in host:
        raise GuardError("exactly one database host is allowed", dbname=dbname)
    if not _is_local_db_host(host):
        raise GuardError(
            "remote database: host must be a unix socket dir, loopback or "
            "postgres-staging",
            host=host,
            dbname=dbname,
        )
    if dbname is None:
        raise GuardError("database name must be set explicitly", host=host)
    if not dbname.endswith(DB_NAME_SUFFIXES):
        raise GuardError(
            "database name must end with '_staging' or '_test'",
            host=host,
            dbname=dbname,
        )
    return host, dbname


def check_connected_db(conn: psycopg.Connection[Any]) -> str:
    """post-connect check: ``current_database()`` ends in an allowed suffix.

    Args:
        conn: open psycopg connection.

    Returns:
        the server-reported database name.

    Raises:
        GuardError: if the server reports another database.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT current_database();")
        row = cur.fetchone()
    if row is None:
        raise GuardError("server did not report its database")
    dbname = str(row[0])
    if not dbname.endswith(DB_NAME_SUFFIXES):
        raise GuardError(
            "connected database name must end with '_staging' or '_test'",
            dbname=dbname,
        )
    return dbname


def check_app_config(app_base_url: str, session_cookie_secure: bool) -> None:
    """demo-mode-only rules: local base URL and non-Secure cookies.

    Args:
        app_base_url: the resolved ``APP_BASE_URL``.
        session_cookie_secure: the resolved ``SESSION_COOKIE_SECURE``.

    Raises:
        GuardError: if either rule is broken.
    """
    if session_cookie_secure:
        raise GuardError("demo mode requires SESSION_COOKIE_SECURE=false")
    try:
        hostname = urllib.parse.urlsplit(app_base_url).hostname
    except ValueError:
        hostname = None
    if hostname not in LOCAL_APP_HOSTS:
        raise GuardError(
            "demo mode requires the APP_BASE_URL host to be localhost or "
            "127.0.0.1",
            host=hostname,
        )


def _app_config_from_env(env: Mapping[str, str]) -> tuple[str, bool]:
    # mirrors config.Settings.from_env so the guard checks what the app uses.
    app_base_url = (
        env.get("APP_BASE_URL", config.DEFAULT_APP_BASE_URL).strip()
        or config.DEFAULT_APP_BASE_URL
    )
    try:
        secure = config._parse_bool(
            env.get("SESSION_COOKIE_SECURE"),
            default=app_base_url.startswith("https://"),
        )
    except ValueError:
        raise GuardError(
            "SESSION_COOKIE_SECURE must be true/false/1/0"
        ) from None
    return app_base_url, secure


def run_guard(
    env: Mapping[str, str] | None = None,
    *,
    connect: Connect = psycopg.connect,
) -> GuardResult:
    """runs every startup rule, including one direct post-connect check.

    Args:
        env: environment to read; defaults to ``os.environ``.
        connect: connection factory (injectable for tests).

    Returns:
        GuardResult with the parsed demo mode and the checked target.

    Raises:
        GuardError: naming the first broken rule.
    """
    resolved_env: Mapping[str, str] = os.environ if env is None else env
    demo_mode = parse_demo_mode(resolved_env.get("DEMO_MODE"))
    url = resolved_env.get("DATABASE_URL", "")
    host, dbname = check_db_url(url, resolved_env)
    if demo_mode:
        check_app_config(*_app_config_from_env(resolved_env))

    try:
        conn = connect(url, connect_timeout=CONNECT_TIMEOUT_S)
    except psycopg.Error:
        # the driver's message can name the user: report host/dbname only.
        raise GuardError(
            "cannot connect to the database", host=host, dbname=dbname
        ) from None
    try:
        check_connected_db(conn)
    finally:
        conn.close()
    return GuardResult(demo_mode=demo_mode, host=host, dbname=dbname)


def main() -> int:
    """CLI entry point; prints only rule, host and dbname on refusal.

    Returns:
        process exit code (0 when every rule holds, else 1).
    """
    try:
        result = run_guard()
    except GuardError as exc:
        print(f"weightspace_demo.guard: {exc}", file=sys.stderr)
        return 1
    mode = "on" if result.demo_mode else "off"
    print(
        f"weightspace_demo.guard: ok (demo mode {mode}, "
        f"dbname={result.dbname!r})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
