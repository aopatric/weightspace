"""unit and fastapi integration tests for weightspace.api."""

from __future__ import annotations

import datetime
import os
import pathlib
import uuid
from collections.abc import Iterator
from typing import Any
from urllib import parse as urllib_parse

import httpx2
import psycopg
import pytest
from fastapi import testclient

from weightspace.api import app as api_app
from weightspace.api import auth, config, metrics, ratelimit
from weightspace.db import migrate

DEFAULT_TEST_DB_URL = (
    "postgresql://weightspace:weightspace_dev_password"
    "@127.0.0.1:5432/weightspace_test"
)


class _MutableClock:
    """controllable UTC clock for deterministic timer and grace-window tests."""

    def __init__(self, initial: datetime.datetime) -> None:
        self.now = initial

    def __call__(self) -> datetime.datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + datetime.timedelta(seconds=seconds)


def _make_github_mock_client(
    users_by_code: dict[str, tuple[int, str]],
) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url == httpx2.URL(auth.GITHUB_OAUTH_EXCHANGE_URL):
            body = urllib_parse.parse_qs(request.content.decode("utf-8"))
            code = body.get("code", [""])[0]
            if code not in users_by_code:
                return httpx2.Response(
                    200, json={"error": "bad_verification_code"}
                )
            return httpx2.Response(200, json={"access_token": f"tok-{code}"})

        if request.url == httpx2.URL(auth.GITHUB_USER_URL):
            header = request.headers.get("Authorization", "")
            code = header.removeprefix("Bearer tok-")
            if code not in users_by_code:
                return httpx2.Response(401, json={"message": "Bad credentials"})
            gh_id, login = users_by_code[code]
            return httpx2.Response(200, json={"id": gh_id, "login": login})

        return httpx2.Response(404)

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def _login_via_oauth(client: testclient.TestClient, code: str) -> None:
    start_resp = client.get("/api/auth/github", follow_redirects=False)
    assert start_resp.status_code == 302
    location = urllib_parse.urlparse(start_resp.headers["location"])
    state = urllib_parse.parse_qs(location.query)["state"][0]
    cb_resp = client.get(
        f"/api/auth/github/callback?code={code}&state={state}",
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert cb_resp.headers["location"] == "/"


@pytest.fixture(scope="session")
def migrated_api_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB_URL)
    try:
        with psycopg.connect(url, connect_timeout=3) as conn:
            migrate.apply_migrations(conn)
    except psycopg.OperationalError as exc:
        pytest.skip(
            f"Postgres test DB unavailable at {url}: {exc}. "
            "Start it with `docker compose up -d`."
        )
    return url


@pytest.fixture
def api_env(
    migrated_api_db_url: str,
) -> Iterator[tuple[testclient.TestClient, _MutableClock]]:
    with (
        psycopg.connect(migrated_api_db_url) as conn,
        conn.transaction(),
        conn.cursor() as cur,
    ):
        cur.execute(
            "TRUNCATE best_runs, runs, active_runs, sessions, users "
            "RESTART IDENTITY CASCADE;"
        )

    clock = _MutableClock(
        datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)
    )
    settings = config.Settings(
        database_url=migrated_api_db_url,
        github_client_id="test-client-id",
        github_client_secret="test-client-secret",
        app_base_url="http://localhost:8000",
        session_cookie_secure=False,
        session_ttl_days=14,
        submit_grace_seconds=1,
        metrics_token="test-metrics-token",
    )
    mock_http = _make_github_mock_client(
        {"code-alice": (101, "alice"), "code-bob": (102, "bob")}
    )
    application = api_app.create_app(
        settings=settings, http_client=mock_http, clock=clock
    )
    with (
        mock_http,
        testclient.TestClient(application) as client,
    ):
        yield client, clock


# --- pure unit tests (no postgres required) ---


def test_latency_tracker_percentiles() -> None:
    tracker = metrics.LatencyTracker(max_samples=100)
    assert tracker.snapshot() == {
        "count": 0,
        "window_count": 0,
        "p50_ms": None,
        "p95_ms": None,
    }
    for value in range(1, 21):
        tracker.record(float(value))
    snap = tracker.snapshot()
    assert snap["count"] == 20
    assert snap["window_count"] == 20
    assert snap["p50_ms"] == 10.0
    assert snap["p95_ms"] == 19.0


def test_latency_tracker_rejects_non_positive_window() -> None:
    with pytest.raises(ValueError, match="max_samples"):
        metrics.LatencyTracker(max_samples=0)


def test_verify_oauth_state_and_authorize_url() -> None:
    assert auth.verify_oauth_state("abc", "abc") is True
    assert auth.verify_oauth_state("abc", "xyz") is False
    assert auth.verify_oauth_state(None, "abc") is False
    assert auth.verify_oauth_state("", "") is False

    settings = config.Settings(
        database_url="postgresql://localhost/db",
        github_client_id="cid",
        github_client_secret="csec",
        app_base_url="https://weightspace.example.com/",
    )
    url = auth.build_github_authorize_url(settings, "st123")
    parsed = urllib_parse.urlparse(url)
    params = urllib_parse.parse_qs(parsed.query)
    assert params["client_id"] == ["cid"]
    assert params["state"] == ["st123"]
    assert params["redirect_uri"] == [
        "https://weightspace.example.com/api/auth/github/callback"
    ]


# --- fastapi + postgres integration tests ---


def test_health_and_levels(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    lvls = client.get("/api/levels")
    assert lvls.status_code == 200
    assert len(lvls.json()) == 43


def test_guest_access_boundaries(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    assert client.get("/api/me").json() == {"user": None}
    assert client.post("/api/levels/not/start").status_code == 401
    assert (
        client.post(
            f"/api/runs/{uuid.uuid4()}/submit",
            json={"weights": {}, "biases": {}},
        ).status_code
        == 401
    )
    assert client.post("/api/runs/abandon").status_code == 401
    assert client.delete("/api/me").status_code == 401

    lb = client.get("/api/levels/not/leaderboard")
    assert lb.status_code == 200
    assert lb.json() == {
        "level_id": "not",
        "entries": [],
        "total_players": 0,
        "my_rank": None,
    }


def test_oauth_login_logout_and_account_deletion(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env

    # bad state is rejected.
    bad_cb = client.get(
        "/api/auth/github/callback?code=code-alice&state=wrong",
        follow_redirects=False,
    )
    assert bad_cb.status_code == 400

    # valid login sets session cookie and resolves /api/me.
    _login_via_oauth(client, "code-alice")
    me = client.get("/api/me").json()
    assert me["user"]["display_name"] == "alice"

    # logout revokes session.
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/me").json() == {"user": None}

    # log back in, submit a run, then delete account and verify cascade.
    _login_via_oauth(client, "code-alice")
    started = client.post("/api/levels/not/start").json()
    submit = client.post(
        f"/api/runs/{started['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert submit.status_code == 200
    me_after = client.get("/api/me").json()["user"]
    assert me_after["solved_level_ids"] == ["not"]
    assert me_after["best_scores"]["not"] == submit.json()["score"]
    assert submit.json()["prev_rank"] is None
    assert submit.json()["prev_best_score"] is None
    lb_before = client.get("/api/levels/not/leaderboard").json()
    assert lb_before["total_players"] == 1

    assert client.delete("/api/me").status_code == 200
    assert client.get("/api/me").json() == {"user": None}
    lb_after = client.get("/api/levels/not/leaderboard").json()
    assert lb_after["total_players"] == 0


def test_run_scoring_double_submit_and_grace_window(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, clock = api_env
    _login_via_oauth(client, "code-alice")

    # 1. normal solve on "not" (90s time limit) after 10s -> 80s left.
    started = client.post("/api/levels/not/start").json()
    assert started["time_limit"] == 90
    clock.advance(10.0)

    # invalid weights return 422 without consuming the active run.
    bad = client.post(
        f"/api/runs/{started['run_id']}/submit",
        json={"weights": {"x1-y": 999}, "biases": {"y": 0}},
    )
    assert bad.status_code == 422

    ok = client.post(
        f"/api/runs/{started['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert ok.status_code == 200
    result = ok.json()
    assert result["rows_correct"] == 2
    assert result["total_rows"] == 2
    assert result["seconds_left"] == 80
    assert result["margin_bonus"] == 500
    assert result["score"] == 2580
    assert result["my_rank"] == 1

    # metrics endpoint now records 1 scoring latency sample.
    metrics_resp = client.get(
        "/api/metrics", headers={"Authorization": "Bearer test-metrics-token"}
    )
    assert metrics_resp.status_code == 200
    assert metrics_resp.json()["scoring_latency_ms"]["count"] == 1

    # double submit returns 409.
    dup = client.post(
        f"/api/runs/{started['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert dup.status_code == 409

    # 2. within 1s grace window (90.8s elapsed on 90s limit) -> accepted, 0s.
    grace_run = client.post("/api/levels/not/start").json()
    clock.advance(90.8)
    grace_resp = client.post(
        f"/api/runs/{grace_run['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert grace_resp.status_code == 200
    assert grace_resp.json()["seconds_left"] == 0
    assert grace_resp.json()["score"] == 2500

    # 3. past 1s grace window (91.5s elapsed) -> rejected with 409.
    expired_run = client.post("/api/levels/not/start").json()
    clock.advance(91.5)
    exp_resp = client.post(
        f"/api/runs/{expired_run['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert exp_resp.status_code == 409
    assert "expired" in exp_resp.json()["detail"].lower()

    # 4. abandon clears active run.
    abandoned_run = client.post("/api/levels/not/start").json()
    assert client.post("/api/runs/abandon").json() == {"abandoned": True}
    after_abandon = client.post(
        f"/api/runs/{abandoned_run['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert after_abandon.status_code == 409


def test_leaderboard_pagination_and_my_rank(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, clock = api_env

    # alice submits with 80s left -> 2580.
    _login_via_oauth(client, "code-alice")
    r_alice = client.post("/api/levels/not/start").json()
    clock.advance(10.0)
    client.post(
        f"/api/runs/{r_alice['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    client.post("/api/auth/logout")

    # bob submits with 50s left -> 2550 (ranks #2 behind alice).
    _login_via_oauth(client, "code-bob")
    r_bob = client.post("/api/levels/not/start").json()
    clock.advance(40.0)
    bob_submit: dict[str, Any] = client.post(
        f"/api/runs/{r_bob['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    ).json()
    assert bob_submit["my_rank"] == 2

    page = client.get("/api/levels/not/leaderboard?limit=1&offset=0").json()
    assert page["total_players"] == 2
    assert page["my_rank"] == 2
    assert len(page["entries"]) == 1
    assert page["entries"][0]["display_name"] == "alice"
    assert page["entries"][0]["rank"] == 1


def test_unknown_level_returns_404(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    lb_resp = client.get("/api/levels/no-such-level/leaderboard")
    assert lb_resp.status_code == 404
    _login_via_oauth(client, "code-alice")
    assert client.post("/api/levels/no-such-level/start").status_code == 404


def test_oauth_upstream_failure_returns_502(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    start_resp = client.get("/api/auth/github", follow_redirects=False)
    location = urllib_parse.urlparse(start_resp.headers["location"])
    state = urllib_parse.parse_qs(location.query)["state"][0]
    cb_resp = client.get(
        f"/api/auth/github/callback?code=invalid-code&state={state}",
        follow_redirects=False,
    )
    assert cb_resp.status_code == 502


def test_expired_session_cookie_is_rejected(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, clock = api_env
    _login_via_oauth(client, "code-alice")
    assert client.get("/api/me").json()["user"]["display_name"] == "alice"

    # advance past the 14-day session TTL.
    clock.advance(14 * 24 * 3600 + 1)
    assert client.get("/api/me").json() == {"user": None}
    assert client.post("/api/levels/not/start").status_code == 401


def test_switching_levels_mid_run_invalidates_previous_run(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    _login_via_oauth(client, "code-alice")

    first = client.post("/api/levels/not/start").json()
    second = client.post("/api/levels/and/start").json()
    assert second["run_id"] != first["run_id"]

    stale_submit = client.post(
        f"/api/runs/{first['run_id']}/submit",
        json={"weights": {"x1-y": -20}, "biases": {"y": 10}},
    )
    assert stale_submit.status_code == 409


def test_serves_built_frontend_when_dist_dir_exists(
    migrated_api_db_url: str, tmp_path: pathlib.Path
) -> None:
    (tmp_path / "index.html").write_text(
        "<!doctype html><title>weightspace</title>", encoding="utf-8"
    )
    settings = config.Settings(
        database_url=migrated_api_db_url,
        frontend_dist_dir=tmp_path,
    )
    application = api_app.create_app(settings=settings)
    with testclient.TestClient(application) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "<title>weightspace</title>" in root.text
        assert client.get("/api/health").status_code == 200
        # metrics is disabled (404) when metrics_token is unset.
        assert client.get("/api/metrics").status_code == 404


def test_metrics_requires_bearer_token(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    assert client.get("/api/metrics").status_code == 401
    assert (
        client.get(
            "/api/metrics", headers={"Authorization": "Bearer wrong-token"}
        ).status_code
        == 401
    )
    ok = client.get(
        "/api/metrics", headers={"Authorization": "Bearer test-metrics-token"}
    )
    assert ok.status_code == 200
    assert ok.json()["db"] == "ok"
    assert ok.json()["scoring_latency_ms"]["count"] == 0


def test_security_headers_disabled_docs_and_body_cap(
    api_env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = api_env
    health = client.get("/api/health")
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert (
        health.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    )
    assert "default-src 'self'" in health.headers["content-security-policy"]

    # swagger/openapi endpoints are disabled in production.
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    # oversized request bodies are rejected with 413.
    oversized = client.post(
        f"/api/runs/{uuid.uuid4()}/submit",
        content=b"x" * (api_app.MAX_REQUEST_BODY_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 413

    # chunked bodies without Content-Length are rejected with 411.
    chunked = client.post(
        f"/api/runs/{uuid.uuid4()}/submit",
        headers={"Transfer-Encoding": "chunked"},
    )
    assert chunked.status_code == 411

    # cross-origin state-changing requests are rejected with 403.
    cross_origin = client.post(
        "/api/auth/logout",
        headers={"Origin": "https://evil.example.com"},
    )
    assert cross_origin.status_code == 403


def test_sliding_window_limiter_unit() -> None:
    limiter = ratelimit.SlidingWindowLimiter(
        max_requests=2, window_seconds=10.0
    )
    assert limiter.allow("ip1", now=0.0) is True
    assert limiter.allow("ip1", now=5.0) is True
    assert limiter.allow("ip1", now=9.0) is False
    assert limiter.allow("ip1", now=10.5) is True
    assert limiter.allow("ip2", now=9.0) is True


def test_api_rate_limit_enforced_and_health_exempt(
    migrated_api_db_url: str,
) -> None:
    settings = config.Settings(
        database_url=migrated_api_db_url,
        api_rate_limit_per_min=2,
        frontend_dist_dir=None,
    )
    application = api_app.create_app(settings=settings)
    with testclient.TestClient(application) as client:
        assert client.get("/api/levels").status_code == 200
        assert client.get("/api/levels").status_code == 200
        assert client.get("/api/levels").status_code == 429
        # /api/health stays exempt so Render health checks never fail.
        assert client.get("/api/health").status_code == 200
