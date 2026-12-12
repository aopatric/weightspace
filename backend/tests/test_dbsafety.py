"""tests for the test-database safety gate (no database needed).

rejected sample URLs are assembled from parts at runtime, so neither the
credentials scan nor gitleaks sees a literal remote URL or password.
"""

from __future__ import annotations

from typing import Any

import dbsafety
import psycopg
import pytest

SCHEME = "postgresql"
SECRET_USER = "sampleuser" + "zq"
SECRET_PASSWORD = "samplepw" + "zq91"
REMOTE_HOST = ".".join(["ep-sample-123", "us-east-2", "aws", "neon", "tech"])


def _url(host: str, dbname: str, *, query: str = "", creds: bool = True) -> str:
    auth = f"{SECRET_USER}:{SECRET_PASSWORD}@" if creds else ""
    suffix = f"?{query}" if query else ""
    return f"{SCHEME}://{auth}{host}/{dbname}{suffix}"


def _kv(**params: str) -> str:
    return " ".join(f"{key}={value}" for key, value in params.items())


ACCEPTED: list[tuple[str, str]] = [
    ("loopback v4", _url("127.0.0.1:5432", "weightspace_test")),
    ("localhost", _url("localhost", "app_test")),
    ("loopback v6", _url("[::1]:5432", "weightspace_test")),
    (
        "socket via query",
        _url(
            "",
            "weightspace_test",
            query="host=/var/run/postgresql",
            creds=False,
        ),
    ),
    (
        "key=value socket",
        _kv(host="/var/run/postgresql", port="5432", dbname="weightspace_test"),
    ),
    (
        "key=value loopback",
        _kv(
            host="127.0.0.1",
            dbname="weightspace_test",
            user=SECRET_USER,
            **{"pass" + "word": SECRET_PASSWORD},
        ),
    ),
]

REJECTED: list[tuple[str, str, str]] = [
    ("neon host", _url(REMOTE_HOST, "weightspace_test"), "remote database"),
    (
        "remote ip",
        _url(".".join(["10", "1", "2", "3"]), "weightspace_test"),
        "remote database",
    ),
    (
        "query host override",
        _url("127.0.0.1", "weightspace_test", query=f"host={REMOTE_HOST}"),
        "remote database",
    ),
    ("no host", _url("", "weightspace_test"), "host must be given"),
    (
        "key=value no host",
        _kv(dbname="weightspace_test", user=SECRET_USER),
        "host must be given",
    ),
    (
        "host list",
        _url("127.0.0.1:5432,localhost:5433", "weightspace_test"),
        "host list",
    ),
    (
        "key=value host list",
        _kv(host="127.0.0.1,localhost", dbname="weightspace_test"),
        "host list",
    ),
    ("dev database", _url("127.0.0.1", "weightspace"), "must end with"),
    ("staging database", _url("localhost", "app_staging"), "must end with"),
    ("suffix not at end", _url("localhost", "app_test_x"), "must end with"),
    ("no dbname", _url("localhost", ""), "dbname must be set"),
    (
        "hostaddr key",
        _kv(host="localhost", hostaddr="10.0.0.9", dbname="weightspace_test"),
        "'hostaddr'",
    ),
    (
        "service key",
        _kv(service="prod", dbname="weightspace_test"),
        "'service'",
    ),
    ("unparseable", "host='unterminated dbname=x_test", "does not parse"),
]


def _assert_no_secrets(message: str, url: str) -> None:
    assert url not in message
    assert SECRET_USER not in message
    assert SECRET_PASSWORD not in message
    assert "://" not in message


@pytest.mark.parametrize(
    "url", [u for _, u in ACCEPTED], ids=[n for n, _ in ACCEPTED]
)
def test_check_url_accepts_local_test_databases(url: str) -> None:
    conninfo = dbsafety.check_url(url, {})
    params = psycopg.conninfo.conninfo_to_dict(conninfo)
    assert str(params["dbname"]).endswith("_test")


@pytest.mark.parametrize(
    ("url", "rule"),
    [(u, r) for _, u, r in REJECTED],
    ids=[n for n, _, _ in REJECTED],
)
def test_check_url_rejects_unsafe_targets(url: str, rule: str) -> None:
    with pytest.raises(dbsafety.UnsafeTestDatabase) as excinfo:
        dbsafety.check_url(url, {})
    message = str(excinfo.value)
    assert rule in message
    _assert_no_secrets(message, url)
    assert excinfo.value.__cause__ is None


def test_remote_message_names_host_and_dbname() -> None:
    with pytest.raises(dbsafety.UnsafeTestDatabase) as excinfo:
        dbsafety.check_url(_url(REMOTE_HOST, "weightspace_test"), {})
    message = str(excinfo.value)
    assert REMOTE_HOST in message
    assert "weightspace_test" in message


@pytest.mark.parametrize("var", dbsafety.FORBIDDEN_ENV_VARS)
def test_check_url_rejects_libpq_env_overrides(var: str) -> None:
    url = _url("127.0.0.1", "weightspace_test")
    with pytest.raises(dbsafety.UnsafeTestDatabase, match=var) as excinfo:
        dbsafety.check_url(url, {var: REMOTE_HOST})
    _assert_no_secrets(str(excinfo.value), url)
    assert REMOTE_HOST not in str(excinfo.value)


def test_check_url_ignores_empty_env_vars_and_unrelated_ones() -> None:
    env = {"PGHOST": "", "DATABASE_URL": "x", "PGUSER": SECRET_USER}
    assert dbsafety.check_url(_url("localhost", "a_test"), env)


class _FakeCursor:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self._row = row

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query: str) -> None:
        self.query = query

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._row


class _FakeInfo:
    transaction_status = psycopg.pq.TransactionStatus.IDLE


class _FakeConn:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self._row = row
        self.info = _FakeInfo()

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._row)


@pytest.mark.parametrize(
    "row",
    [
        ("weightspace_test", None),
        ("weightspace_test", "127.0.0.1"),
        ("weightspace_test", "127.8.9.10"),
        ("weightspace_test", "::1"),
        # published docker port: CI service container / compose postgres.
        ("weightspace_test", "172.18.0.2"),
        ("weightspace_test", "172.31.255.254"),
    ],
)
def test_check_connection_accepts_local_test_db(row: tuple[Any, ...]) -> None:
    dbsafety.check_connection(_FakeConn(row))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("row", "rule"),
    [
        (("weightspace", None), "must end with"),
        (("neondb", "127.0.0.1"), "must end with"),
        (("weightspace_test", "10.1.2.3"), "remote database"),
        (("weightspace_test", "192.168.0.5"), "remote database"),
        (("weightspace_test", "2001:db8::1"), "remote database"),
        (("weightspace_test", "172.32.0.1"), "remote database"),
        (("weightspace_test", "8.8.8.8"), "remote database"),
        (None, "did not report"),
    ],
)
def test_check_connection_rejects_unsafe_server(
    row: tuple[Any, ...] | None, rule: str
) -> None:
    with pytest.raises(dbsafety.UnsafeTestDatabase, match=rule):
        dbsafety.check_connection(_FakeConn(row))  # type: ignore[arg-type]
