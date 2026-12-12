"""tests for weightspace_demo.guard: strict DEMO_MODE and the locality rules.

rejected sample URLs are assembled from parts at runtime, so neither the
credentials scan nor gitleaks sees a literal remote URL or password.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from collections.abc import Mapping
from typing import Any

import psycopg
import pytest

from weightspace_demo import guard

SCHEME = "postgresql"
SECRET_USER = "sampleuser" + "qx"
SECRET_PASSWORD = "samplepw" + "qx47"
REMOTE_HOST = ".".join(["ep-sample-456", "eu-central-1", "aws", "neon", "tech"])
REMOTE_IP = ".".join(["10", "9", "8", "7"])
LOCAL_APP = "http://localhost:8000"
DEMO_DIR = pathlib.Path(__file__).resolve().parents[2] / "demo"


def _url(host: str, dbname: str, *, query: str = "") -> str:
    suffix = f"?{query}" if query else ""
    return f"{SCHEME}://{SECRET_USER}:{SECRET_PASSWORD}@{host}/{dbname}{suffix}"


def _kv(**params: str) -> str:
    return " ".join(f"{key}={value}" for key, value in params.items())


def _assert_no_secrets(message: str, url: str) -> None:
    if url:
        assert url not in message
    assert SECRET_USER not in message
    assert SECRET_PASSWORD not in message
    assert "://" not in message


class _FakeCursor:
    def __init__(self, dbname: str) -> None:
        self._dbname = dbname

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query: str, *args: Any) -> None:
        assert "current_database()" in query

    def fetchone(self) -> tuple[str]:
        return (self._dbname,)


class _FakeConn:
    def __init__(self, dbname: str) -> None:
        self.dbname = dbname
        self.closed = False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.dbname)

    def close(self) -> None:
        self.closed = True


class _Connector:
    """records connect calls and hands out a fake connection."""

    def __init__(self, server_dbname: str) -> None:
        self.server_dbname = server_dbname
        self.calls = 0
        self.conn: _FakeConn | None = None

    def __call__(self, url: str, **kwargs: Any) -> Any:
        self.calls += 1
        self.conn = _FakeConn(self.server_dbname)
        return self.conn


def _env(url: str, **extra: str) -> dict[str, str]:
    return {"DATABASE_URL": url, "APP_BASE_URL": LOCAL_APP, **extra}


# --- DEMO_MODE parsing ---


@pytest.mark.parametrize(
    "raw", [None, "", "  ", "0", "false", "FALSE", " False "]
)
def test_demo_mode_off_values(raw: str | None) -> None:
    assert guard.parse_demo_mode(raw) is False


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " true "])
def test_demo_mode_on_values(raw: str) -> None:
    assert guard.parse_demo_mode(raw) is True


@pytest.mark.parametrize(
    "raw", ["yes", "no", "on", "off", "2", "-1", "t", "truee", "1 1"]
)
def test_demo_mode_other_values_refuse(raw: str) -> None:
    with pytest.raises(guard.GuardError, match="DEMO_MODE"):
        guard.parse_demo_mode(raw)


# --- database URL rules ---

ACCEPTED_URLS: list[tuple[str, str]] = [
    ("loopback v4", _url("127.0.0.1:5432", "weightspace_staging")),
    ("loopback v4 range", _url("127.0.0.2:5432", "weightspace_staging")),
    ("localhost", _url("localhost", "weightspace_test")),
    ("loopback v6", _url("[::1]:5432", "weightspace_staging")),
    ("compose service", _url("postgres-staging:5432", "weightspace_staging")),
    (
        "unix socket",
        _kv(host="/var/run/postgresql", dbname="weightspace_staging"),
    ),
]


@pytest.mark.parametrize(("label", "url"), ACCEPTED_URLS)
def test_check_db_url_accepts_local(label: str, url: str) -> None:
    host, dbname = guard.check_db_url(url, {})
    assert dbname.endswith(("_staging", "_test")), label
    assert host


REJECTED_URLS: list[tuple[str, str, Mapping[str, str], str]] = [
    ("neon host", _url(REMOTE_HOST, "app_staging"), {}, "remote database"),
    ("remote ip", _url(REMOTE_IP, "app_staging"), {}, "remote database"),
    (
        "query host override",
        _url("localhost", "app_staging", query=f"host={REMOTE_HOST}"),
        {},
        "remote database",
    ),
    (
        "other compose service",
        _url("postgres:5432", "weightspace_staging"),
        {},
        "remote database",
    ),
    (
        "host list",
        _url("localhost,127.0.0.1", "app_staging"),
        {},
        "exactly one",
    ),
    (
        "no host",
        _kv(dbname="weightspace_staging", user=SECRET_USER),
        {},
        "explicitly",
    ),
    ("prod name", _url("localhost", "weightspace"), {}, "must end with"),
    ("near name", _url("localhost", "staging_prod"), {}, "must end with"),
    ("no dbname", _url("localhost", ""), {}, "name must be set"),
    (
        "service key",
        _kv(service="prod", host="localhost", dbname="app_staging"),
        {},
        "'service'",
    ),
    (
        "hostaddr key",
        _kv(host="localhost", hostaddr=REMOTE_IP, dbname="app_staging"),
        {},
        "'hostaddr'",
    ),
    (
        "PGHOST env",
        _url("localhost", "app_staging"),
        {"PGHOST": REMOTE_HOST},
        "PGHOST",
    ),
    (
        "PGDATABASE env",
        _url("localhost", "app_staging"),
        {"PGDATABASE": "weightspace"},
        "PGDATABASE",
    ),
    ("empty", "", {}, "must be set"),
    ("garbage", "not a = conninfo = string", {}, "does not parse"),
]


@pytest.mark.parametrize(("label", "url", "env", "rule"), REJECTED_URLS)
def test_check_db_url_rejects(
    label: str, url: str, env: Mapping[str, str], rule: str
) -> None:
    with pytest.raises(guard.GuardError) as excinfo:
        guard.check_db_url(url, env)
    message = str(excinfo.value)
    assert rule in message, label
    _assert_no_secrets(message, url)


def test_remote_message_names_host_and_dbname_only() -> None:
    url = _url(REMOTE_HOST, "app_staging")
    with pytest.raises(guard.GuardError) as excinfo:
        guard.check_db_url(url, {})
    assert excinfo.value.host == REMOTE_HOST
    assert excinfo.value.dbname == "app_staging"
    assert REMOTE_HOST in str(excinfo.value)


# --- run_guard: demo off still enforces DB locality ---


@pytest.mark.parametrize("demo", ["", "0", "false", "1"])
def test_guard_refuses_remote_db_in_every_mode(demo: str) -> None:
    connector = _Connector("app_staging")
    url = _url(REMOTE_HOST, "app_staging")
    with pytest.raises(guard.GuardError, match="remote database") as excinfo:
        guard.run_guard(_env(url, DEMO_MODE=demo), connect=connector)
    assert connector.calls == 0
    _assert_no_secrets(str(excinfo.value), url)


@pytest.mark.parametrize("demo", ["", "0", "1"])
def test_guard_refuses_wrongly_named_db_in_every_mode(demo: str) -> None:
    connector = _Connector("weightspace")
    url = _url("localhost", "weightspace")
    with pytest.raises(guard.GuardError, match="must end with"):
        guard.run_guard(_env(url, DEMO_MODE=demo), connect=connector)
    assert connector.calls == 0


@pytest.mark.parametrize("demo", ["", "1"])
def test_guard_post_connect_name_check(demo: str) -> None:
    # the URL looks fine but the server reports another database.
    connector = _Connector("weightspace")
    url = _url("localhost", "weightspace_staging")
    with pytest.raises(guard.GuardError, match="connected database") as exc:
        guard.run_guard(_env(url, DEMO_MODE=demo), connect=connector)
    assert connector.conn is not None
    assert connector.conn.closed
    _assert_no_secrets(str(exc.value), url)


def test_guard_accepts_local_config() -> None:
    connector = _Connector("weightspace_staging")
    url = _url("postgres-staging:5432", "weightspace_staging")
    result = guard.run_guard(_env(url, DEMO_MODE="1"), connect=connector)
    assert result.demo_mode is True
    assert result.dbname == "weightspace_staging"
    assert connector.calls == 1
    assert connector.conn is not None
    assert connector.conn.closed


def test_guard_refuses_bad_demo_mode_before_anything() -> None:
    connector = _Connector("weightspace_staging")
    url = _url("localhost", "weightspace_staging")
    with pytest.raises(guard.GuardError, match="DEMO_MODE"):
        guard.run_guard(_env(url, DEMO_MODE="yes"), connect=connector)
    assert connector.calls == 0


def test_guard_connect_failure_hides_driver_message() -> None:
    url = _url("localhost", "weightspace_staging")

    def failing_connect(conninfo: str, **kwargs: Any) -> Any:
        raise psycopg.OperationalError(f"auth failed for {SECRET_USER} {url}")

    with pytest.raises(guard.GuardError, match="cannot connect") as excinfo:
        guard.run_guard(_env(url), connect=failing_connect)
    _assert_no_secrets(str(excinfo.value), url)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


# --- demo-only app config rules ---

DEMO_CONFIG_REJECTS: list[tuple[str, dict[str, str], str]] = [
    ("secure cookie", {"SESSION_COOKIE_SECURE": "true"}, "SESSION_COOKIE"),
    (
        "https base url implies secure",
        {"APP_BASE_URL": "https://localhost:8000"},
        "SESSION_COOKIE",
    ),
    (
        "remote base url",
        {"APP_BASE_URL": "http://" + ".".join(["weightspace", "example"])},
        "APP_BASE_URL",
    ),
    (
        "lookalike base url",
        {"APP_BASE_URL": "http://localhost.example:8000"},
        "APP_BASE_URL",
    ),
    ("bad cookie value", {"SESSION_COOKIE_SECURE": "maybe"}, "true/false"),
]


@pytest.mark.parametrize(("label", "extra", "rule"), DEMO_CONFIG_REJECTS)
def test_demo_mode_refuses_production_like_app_config(
    label: str, extra: dict[str, str], rule: str
) -> None:
    url = _url("localhost", "weightspace_staging")
    connector = _Connector("weightspace_staging")
    with pytest.raises(guard.GuardError, match=rule):
        guard.run_guard(
            {**_env(url, DEMO_MODE="1"), **extra}, connect=connector
        )
    assert connector.calls == 0, label


@pytest.mark.parametrize(("label", "extra", "rule"), DEMO_CONFIG_REJECTS[:4])
def test_demo_off_ignores_app_config_rules(
    label: str, extra: dict[str, str], rule: str
) -> None:
    url = _url("localhost", "weightspace_staging")
    connector = _Connector("weightspace_staging")
    result = guard.run_guard(
        {**_env(url, DEMO_MODE="0"), **extra}, connect=connector
    )
    assert result.demo_mode is False, label


def test_demo_app_base_url_default_and_loopback_ok() -> None:
    url = _url("localhost", "weightspace_staging")
    for extra in ({}, {"APP_BASE_URL": "http://127.0.0.1:9000"}):
        env = {"DATABASE_URL": url, "DEMO_MODE": "1", **extra}
        result = guard.run_guard(env, connect=_Connector("weightspace_staging"))
        assert result.demo_mode is True


# --- against the real throwaway test database ---


@pytest.mark.parametrize("demo", ["0", "1"])
def test_guard_passes_on_the_test_database(
    test_db_conninfo: str, demo: str
) -> None:
    result = guard.run_guard(_env(test_db_conninfo, DEMO_MODE=demo))
    assert result.dbname == "weightspace_test"
    assert result.demo_mode is (demo == "1")


# --- CLI ---


def test_main_refuses_with_safe_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = _url(REMOTE_HOST, "app_staging")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    assert guard.main() == 1
    captured = capsys.readouterr()
    assert "remote database" in captured.err
    _assert_no_secrets(captured.err + captured.out, url)


def test_main_ok_on_test_database(
    test_db_conninfo: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_db_conninfo)
    monkeypatch.setenv("DEMO_MODE", "0")
    assert guard.main() == 0
    assert "ok" in capsys.readouterr().out


def test_python_dash_m_guard_exits_nonzero() -> None:
    url = _url(REMOTE_HOST, "app_staging")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PG") and k not in {"DEMO_MODE", "PYTHONPATH"}
    }
    env["DATABASE_URL"] = url
    env["PYTHONPATH"] = str(DEMO_DIR)
    proc = subprocess.run(
        [sys.executable, "-m", "weightspace_demo.guard"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 1
    assert "remote database" in proc.stderr
    _assert_no_secrets(proc.stderr + proc.stdout, url)
