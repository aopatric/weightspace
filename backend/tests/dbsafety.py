"""single safety gate for every test database connection.

the test fixtures call check_url before connecting and check_connection right
after, so tests only ever touch a local postgres database named ``*_test``.
error messages name the broken rule, the host and the database name only:
never the URL, conninfo, user or password.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any

import psycopg
from psycopg import conninfo as pg_conninfo

FORBIDDEN_ENV_VARS: tuple[str, ...] = (
    "PGHOST",
    "PGHOSTADDR",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGDATABASE",
)
FORBIDDEN_KEYS: tuple[str, ...] = ("service", "hostaddr")
LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
TEST_DB_SUFFIX = "_test"


class UnsafeTestDatabase(RuntimeError):  # noqa: N818 (name fixed by the spec)
    """the test database target is not a local ``*_test`` database."""

    def __init__(
        self,
        rule: str,
        *,
        host: str | None = None,
        dbname: str | None = None,
    ) -> None:
        """builds a message from the broken rule, host and dbname only."""
        self.rule = rule
        self.host = host
        self.dbname = dbname
        parts = [f"unsafe test database: {rule}"]
        if host is not None:
            parts.append(f"host={host!r}")
        if dbname is not None:
            parts.append(f"dbname={dbname!r}")
        super().__init__("; ".join(parts))


def _is_local_host(host: str) -> bool:
    return host.startswith("/") or host in LOCAL_HOSTS


def check_url(url: str, env: Mapping[str, str]) -> str:
    """validates a test database URL and returns its normalized conninfo.

    Args:
        url: postgres URL or key=value conninfo string.
        env: environment the connection will be made from (libpq reads
            ``PG*`` variables from it).

    Returns:
        the normalized conninfo string.

    Raises:
        UnsafeTestDatabase: naming the first rule the target breaks.
    """
    for var in FORBIDDEN_ENV_VARS:
        if env.get(var):
            raise UnsafeTestDatabase(
                f"environment variable {var} must not be set for tests"
            )

    try:
        params: dict[str, Any] = pg_conninfo.conninfo_to_dict(url)
    except (psycopg.ProgrammingError, TypeError, ValueError):
        # the parser's message may echo parts of the URL: drop it.
        raise UnsafeTestDatabase("connection string does not parse") from None

    raw_host = params.get("host")
    raw_dbname = params.get("dbname")
    dbname = str(raw_dbname) if raw_dbname is not None else None

    for key in FORBIDDEN_KEYS:
        if params.get(key) is not None:
            raise UnsafeTestDatabase(
                f"connection key {key!r} is not allowed", dbname=dbname
            )

    if raw_host is None or str(raw_host).strip() == "":
        raise UnsafeTestDatabase(
            "host must be given explicitly (local socket dir or loopback)",
            dbname=dbname,
        )
    host = str(raw_host)
    if "," in host:
        raise UnsafeTestDatabase(
            "exactly one host is allowed, got a host list", dbname=dbname
        )
    port = params.get("port")
    if port is not None and "," in str(port):
        raise UnsafeTestDatabase(
            "exactly one port is allowed, got a port list",
            host=host,
            dbname=dbname,
        )
    if not _is_local_host(host):
        raise UnsafeTestDatabase(
            "remote database: host must be a local socket dir, localhost, "
            "127.0.0.1 or ::1",
            host=host,
            dbname=dbname,
        )

    if not dbname:
        raise UnsafeTestDatabase("dbname must be set explicitly", host=host)
    if not dbname.endswith(TEST_DB_SUFFIX):
        raise UnsafeTestDatabase(
            f"dbname must end with {TEST_DB_SUFFIX!r}", host=host, dbname=dbname
        )

    return pg_conninfo.make_conninfo("", **params)


# a published docker port (CI service containers, the compose postgres
# service) is reached via 127.0.0.1, but the server reports its bridge address.
# check_url already pins the client side to loopback or a socket.
DOCKER_BRIDGE_NETWORK = ipaddress.ip_network("172.16.0.0/12")


def check_connection(conn: psycopg.Connection[Any]) -> None:
    """verifies an open connection really reached a local ``*_test`` DB.

    catches targets that check_url cannot see, such as ``localhost``
    resolving to a remote machine.

    Args:
        conn: open psycopg connection.

    Raises:
        UnsafeTestDatabase: if the server-side database name or address is
            not allowed.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), host(inet_server_addr());")
        row = cur.fetchone()
    if conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS:
        conn.rollback()
    if row is None:
        raise UnsafeTestDatabase("server did not report its database")
    dbname, server_addr = str(row[0]), row[1]

    if server_addr is not None:
        try:
            addr = ipaddress.ip_address(str(server_addr))
        except ValueError:
            addr = None
        if addr is None or not (
            addr.is_loopback or addr in DOCKER_BRIDGE_NETWORK
        ):
            raise UnsafeTestDatabase(
                "remote database: server address is not loopback"
                " or a local docker bridge",
                host=str(server_addr),
                dbname=dbname,
            )

    if not dbname.endswith(TEST_DB_SUFFIX):
        raise UnsafeTestDatabase(
            f"connected database name must end with {TEST_DB_SUFFIX!r}",
            dbname=dbname,
        )
