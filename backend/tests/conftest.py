"""shared postgres fixtures for the backend test suite.

the session database is ``TEST_DATABASE_URL`` when set (CI's service), else a
throwaway postgres cluster started for this pytest session on a private unix
socket. both paths go through ``dbsafety`` before and after connecting; with
neither available the fixtures error (never skip).

fixtures for reuse:
- ``test_db_conninfo`` (session): checked, migrated conninfo string.
- ``clean_db`` (function): truncates every application table, returns the
  conninfo.
- ``db_conn`` (function): open, checked connection on a clean database.
"""

from __future__ import annotations

import atexit
import getpass
import os
import pathlib
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from typing import Any

import dbsafety
import psycopg
import pytest
from psycopg import conninfo as pg_conninfo
from psycopg import sql

from weightspace.db import migrate

THROWAWAY_DBNAME = "weightspace_test"
THROWAWAY_PORT = "5432"
PG_START_TIMEOUT_S = 60
FALLBACK_PG_BIN = "/usr/lib/postgresql/17/bin"
MAX_SOCKET_PATH_BYTES = 100
INSTALL_HINT = (
    "Install PostgreSQL 17 server binaries (Debian/Ubuntu: "
    "`sudo apt install postgresql-17`; or set PG_BIN to the directory "
    "holding initdb/pg_ctl), or set TEST_DATABASE_URL to a local *_test "
    "database."
)


class TestDatabaseUnavailableError(RuntimeError):
    """no test database could be provided for this session."""

    __test__ = False


def _pg_bin_dir() -> pathlib.Path:
    explicit = os.environ.get("PG_BIN", "").strip()
    if explicit:
        return pathlib.Path(explicit)
    pg_config = shutil.which("pg_config")
    if pg_config:
        out = subprocess.run(  # noqa: S603
            [pg_config, "--bindir"],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return pathlib.Path(out.stdout.strip())
    return pathlib.Path(FALLBACK_PG_BIN)


def _run(args: list[str], what: str, log: pathlib.Path | None = None) -> None:
    # PG* variables could point the tools elsewhere; pass everything
    # explicitly instead.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    try:
        result = subprocess.run(  # noqa: S603
            args,
            capture_output=True,
            text=True,
            env=env,
            timeout=PG_START_TIMEOUT_S + 30,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TestDatabaseUnavailableError(f"{what} timed out") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        if log is not None and log.is_file():
            detail += "\n--- server log ---\n" + log.read_text()[-2000:]
        raise TestDatabaseUnavailableError(f"{what} failed:\n{detail}")


class _ThrowawayCluster:
    """a private postgres cluster in a fresh 0700 temp dir."""

    def __init__(self) -> None:
        self.root: pathlib.Path | None = None
        self.data: pathlib.Path | None = None
        self.bindir = _pg_bin_dir()
        self._started = False

    def start(self) -> str:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            raise TestDatabaseUnavailableError(
                "refusing to start a throwaway postgres as root; run the "
                "tests as an unprivileged user"
            )
        for tool in ("initdb", "pg_ctl", "createdb"):
            if not (self.bindir / tool).is_file():
                raise TestDatabaseUnavailableError(
                    f"postgres tool {tool!r} not found in {self.bindir}. "
                    + INSTALL_HINT
                )

        # mkdtemp creates the directory with mode 0700.
        self.root = pathlib.Path(
            tempfile.mkdtemp(prefix="wspg-", dir=os.environ.get("TMPDIR"))
        )
        os.chmod(self.root, 0o700)
        socket_path = self.root / f".s.PGSQL.{THROWAWAY_PORT}"
        if len(os.fsencode(socket_path)) >= MAX_SOCKET_PATH_BYTES:
            raise TestDatabaseUnavailableError(
                f"socket path would be {len(os.fsencode(socket_path))} "
                f"bytes (limit {MAX_SOCKET_PATH_BYTES}); set TMPDIR to a "
                "shorter directory"
            )
        self.data = self.root / "data"
        log = self.root / "postgres.log"
        user = getpass.getuser()

        _run(
            [
                str(self.bindir / "initdb"),
                "-D",
                str(self.data),
                "-U",
                user,
                "--auth=trust",
                "--encoding=UTF8",
                "--no-locale",
                "--no-sync",
                "--no-instructions",
                "-c",
                "dynamic_shared_memory_type=mmap",
            ],
            "initdb",
        )
        # socket only, owner only, no durability needed.
        with (self.data / "postgresql.conf").open("a") as conf:
            conf.write(
                "\n# throwaway test cluster\n"
                "listen_addresses = ''\n"
                f"port = {THROWAWAY_PORT}\n"
                f"unix_socket_directories = '{self.root}'\n"
                "unix_socket_permissions = 0700\n"
                "fsync = off\n"
                "synchronous_commit = off\n"
                "full_page_writes = off\n"
                "dynamic_shared_memory_type = mmap\n"
            )
        # trust only the OS user, only over the socket.
        (self.data / "pg_hba.conf").write_text(f"local all {user} trust\n")

        self._started = True
        _run(
            [
                str(self.bindir / "pg_ctl"),
                "-D",
                str(self.data),
                "-l",
                str(log),
                "-w",
                "-t",
                str(PG_START_TIMEOUT_S),
                "start",
            ],
            "pg_ctl start",
            log=log,
        )
        _run(
            [
                str(self.bindir / "createdb"),
                "-h",
                str(self.root),
                "-p",
                THROWAWAY_PORT,
                "-U",
                user,
                THROWAWAY_DBNAME,
            ],
            "createdb",
        )
        return pg_conninfo.make_conninfo(
            host=str(self.root),
            port=THROWAWAY_PORT,
            dbname=THROWAWAY_DBNAME,
            user=user,
        )

    def stop(self) -> None:
        """stops the server and removes its directory; idempotent."""
        if self._started and self.data is not None:
            self._started = False
            subprocess.run(  # noqa: S603
                [
                    str(self.bindir / "pg_ctl"),
                    "-D",
                    str(self.data),
                    "-m",
                    "immediate",
                    "-w",
                    "-t",
                    "30",
                    "stop",
                ],
                capture_output=True,
                check=False,
                timeout=60,
            )
        if self.root is not None:
            shutil.rmtree(self.root, ignore_errors=True)
            self.root = None


def _connect_checked(conninfo: str) -> psycopg.Connection[Any]:
    """connects through the safety gate; errors never echo the conninfo."""
    checked = dbsafety.check_url(conninfo, os.environ)
    params = pg_conninfo.conninfo_to_dict(checked)
    try:
        conn = psycopg.connect(checked, connect_timeout=5)
    except psycopg.OperationalError:
        # the driver's message can name the user: report host/dbname only.
        raise TestDatabaseUnavailableError(
            f"cannot connect to test database host={params.get('host')!r} "
            f"dbname={params.get('dbname')!r}. " + INSTALL_HINT
        ) from None
    try:
        dbsafety.check_connection(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@pytest.fixture(scope="session", autouse=True)
def _no_app_database_url() -> Iterator[None]:
    """the app under test only ever sees the approved test conninfo."""
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("DATABASE_URL", raising=False)
        yield


@pytest.fixture(scope="session")
def test_db_conninfo(
    request: pytest.FixtureRequest, _no_app_database_url: None
) -> str:
    """checked, migrated conninfo for the session's test database."""
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    try:
        if url:
            conninfo = dbsafety.check_url(url, os.environ)
        else:
            cluster = _ThrowawayCluster()
            stop: Callable[[], None] = cluster.stop
            atexit.register(stop)
            request.addfinalizer(stop)
            try:
                conninfo = cluster.start()
            except BaseException:
                stop()
                raise
        with _connect_checked(conninfo) as conn:
            migrate.apply_migrations(conn)
    except TestDatabaseUnavailableError as exc:
        if url:
            # an inherited TEST_DATABASE_URL silently replaces the throwaway
            # cluster, so say so instead of suggesting a Postgres install.
            pytest.fail(
                "test database unavailable: TEST_DATABASE_URL is set in your "
                "environment, so the throwaway Postgres was not started, and "
                f"its server is not reachable ({exc.args[0].split('. ')[0]}). "
                "Run `unset TEST_DATABASE_URL` to use the throwaway Postgres, "
                "or start that server.",
                pytrace=False,
            )
        pytest.fail(f"test database unavailable: {exc}", pytrace=False)
    return conninfo


@pytest.fixture
def clean_db(test_db_conninfo: str) -> str:
    """truncates every application table; returns the test conninfo."""
    with _connect_checked(test_db_conninfo) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename <> 'schema_migrations';"
            )
            tables = [row[0] for row in cur.fetchall()]
        if tables:
            with conn.transaction(), conn.cursor() as cur:
                cur.execute(
                    sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE;").format(
                        sql.SQL(", ").join(map(sql.Identifier, tables))
                    )
                )
        conn.commit()
    return test_db_conninfo


@pytest.fixture
def db_conn(clean_db: str) -> Iterator[psycopg.Connection[Any]]:
    """open, checked connection to a freshly truncated test database."""
    with _connect_checked(clean_db) as conn:
        yield conn
