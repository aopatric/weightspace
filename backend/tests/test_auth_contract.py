"""auth contract for the production api: who may call which route.

``ROUTE_POLICY`` is the single table of every (method, path) the production
``create_app()`` serves, with its auth policy:

- ``public``: callable without credentials.
- ``session``: requires a valid, unexpired, unrevoked ``ws_session`` cookie;
  anything else is 401.
- ``metrics_token``: requires ``Authorization: Bearer <METRICS_TOKEN>``; 401
  without it or with a wrong one, 404 when ``METRICS_TOKEN`` is unset.

a route added to the app without a table entry, or a table entry the app no
longer serves, fails ``test_route_policy_table_matches_production_app``.
demo routes are covered in ``tests/demo/``.
"""

from __future__ import annotations

import dataclasses
import datetime
import uuid
from collections.abc import Iterator
from http import cookies as http_cookies
from typing import Any
from urllib import parse as urllib_parse

import httpx2
import pytest
from fastapi import routing as fastapi_routing
from fastapi import testclient
from starlette import routing as starlette_routing

from weightspace.api import app as api_app
from weightspace.api import auth, config
from weightspace.db import queries

PUBLIC = "public"
SESSION = "session"
METRICS_BEARER = "metrics_token"

FAKE_METRICS_BEARER = "test-metrics-token"
SESSION_TTL_DAYS = 14
SOLVE_NOT = {"weights": {"x1-y": -20}, "biases": {"y": 10}}


@dataclasses.dataclass(frozen=True)
class RoutePolicy:
    """one served route, its auth policy and a concrete request to probe it."""

    method: str
    path: str
    policy: str
    example_path: str
    json_body: dict[str, Any] | None = None


ROUTE_POLICY: tuple[RoutePolicy, ...] = (
    RoutePolicy("GET", "/api/health", PUBLIC, "/api/health"),
    RoutePolicy("GET", "/api/metrics", METRICS_BEARER, "/api/metrics"),
    RoutePolicy("GET", "/api/auth/github", PUBLIC, "/api/auth/github"),
    RoutePolicy(
        "GET",
        "/api/auth/github/callback",
        PUBLIC,
        "/api/auth/github/callback",
    ),
    RoutePolicy("GET", "/api/me", PUBLIC, "/api/me"),
    RoutePolicy("POST", "/api/auth/logout", PUBLIC, "/api/auth/logout"),
    RoutePolicy("DELETE", "/api/me", SESSION, "/api/me"),
    RoutePolicy("GET", "/api/levels", PUBLIC, "/api/levels"),
    RoutePolicy(
        "POST",
        "/api/levels/{level_id}/start",
        SESSION,
        "/api/levels/not/start",
    ),
    RoutePolicy("POST", "/api/runs/abandon", SESSION, "/api/runs/abandon"),
    RoutePolicy(
        "POST",
        "/api/runs/{run_id}/submit",
        SESSION,
        f"/api/runs/{uuid.UUID(int=1)}/submit",
        json_body=SOLVE_NOT,
    ),
    RoutePolicy(
        "GET",
        "/api/levels/{level_id}/leaderboard",
        PUBLIC,
        "/api/levels/not/leaderboard",
    ),
)

SESSION_ROUTES = tuple(r for r in ROUTE_POLICY if r.policy == SESSION)
PUBLIC_ROUTES = tuple(r for r in ROUTE_POLICY if r.policy == PUBLIC)


def _route_id(route: RoutePolicy) -> str:
    return f"{route.method} {route.path}"


class _MutableClock:
    """controllable UTC clock injected into the app under test."""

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


def _settings(database_url: str, **overrides: Any) -> config.Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "github_client_id": "test-client-id",
        "github_client_secret": "test-client-secret",
        "app_base_url": "http://localhost:8000",
        "session_cookie_secure": False,
        "session_ttl_days": SESSION_TTL_DAYS,
        "submit_grace_seconds": 1,
        "metrics_token": FAKE_METRICS_BEARER,
        "frontend_dist_dir": None,
    }
    values.update(overrides)
    return config.Settings(**values)


def _make_env(
    database_url: str, **overrides: Any
) -> Iterator[tuple[testclient.TestClient, _MutableClock]]:
    clock = _MutableClock(
        datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)
    )
    mock_http = _make_github_mock_client(
        {"code-alice": (101, "alice"), "code-bob": (102, "bob")}
    )
    application = api_app.create_app(
        settings=_settings(database_url, **overrides),
        http_client=mock_http,
        clock=clock,
    )
    base_url = (
        "https://testserver"
        if overrides.get("session_cookie_secure")
        else "http://testserver"
    )
    with (
        mock_http,
        testclient.TestClient(application, base_url=base_url) as client,
    ):
        yield client, clock


@pytest.fixture
def env(clean_db: str) -> Iterator[tuple[testclient.TestClient, _MutableClock]]:
    yield from _make_env(clean_db)


def _oauth_state(client: testclient.TestClient) -> str:
    start = client.get("/api/auth/github", follow_redirects=False)
    assert start.status_code == 302
    location = urllib_parse.urlparse(start.headers["location"])
    return urllib_parse.parse_qs(location.query)["state"][0]


def _login(client: testclient.TestClient, code: str) -> str:
    """logs in through the mocked oauth flow; returns the raw session token."""
    state = _oauth_state(client)
    callback = client.get(
        f"/api/auth/github/callback?code={code}&state={state}",
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/"
    token = client.cookies.get(auth.SESSION_COOKIE_NAME)
    assert token
    return token


def _use_session(client: testclient.TestClient, token: str | None) -> None:
    client.cookies.clear()
    if token is not None:
        client.cookies.set(auth.SESSION_COOKIE_NAME, token)


def _call(client: testclient.TestClient, route: RoutePolicy) -> httpx2.Response:
    return client.request(
        route.method,
        route.example_path,
        json=route.json_body,
        follow_redirects=False,
    )


def _set_cookies(response: httpx2.Response) -> dict[str, http_cookies.Morsel]:
    parsed: dict[str, http_cookies.Morsel] = {}
    for header in response.headers.get_list("set-cookie"):
        jar = http_cookies.SimpleCookie()
        jar.load(header)
        parsed.update(jar)
    return parsed


# --- route-policy table ---


def _served_routes(application: Any) -> set[tuple[str, str]]:
    # fastapi >= 0.165 wraps included routers; iter_route_contexts flattens
    # them into full paths. older releases list APIRoutes directly.
    iter_contexts = getattr(fastapi_routing, "iter_route_contexts", None)
    contexts = (
        list(iter_contexts(application.routes))
        if iter_contexts is not None
        else list(application.routes)
    )
    served: set[tuple[str, str]] = set()
    for ctx in contexts:
        original = getattr(ctx, "original_route", ctx)
        if isinstance(original, fastapi_routing.APIRoute):
            for method in ctx.methods or ():
                served.add((method, ctx.path))
        elif (
            isinstance(original, starlette_routing.Mount)
            and original.name == "frontend"
        ):
            continue  # static frontend files, no api surface.
        else:
            served.add(("?", repr(original)))
    return served


@pytest.mark.parametrize("with_frontend", [False, True])
def test_route_policy_table_matches_production_app(
    with_frontend: bool, tmp_path: Any
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    application = api_app.create_app(
        settings=_settings(
            "postgresql://localhost/unused_test",
            frontend_dist_dir=dist if with_frontend else None,
        )
    )
    served = _served_routes(application)
    table = {(r.method, r.path) for r in ROUTE_POLICY}
    assert len(table) == len(ROUTE_POLICY), "duplicate table entry"
    assert served - table == set(), "routes missing from ROUTE_POLICY"
    assert table - served == set(), "stale ROUTE_POLICY entries"
    assert {r.policy for r in ROUTE_POLICY} <= {PUBLIC, SESSION, METRICS_BEARER}


# --- session policy ---


@pytest.mark.parametrize("route", SESSION_ROUTES, ids=_route_id)
def test_session_route_without_cookie_is_401(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    client, _ = env
    _use_session(client, None)
    assert _call(client, route).status_code == 401


@pytest.mark.parametrize("route", SESSION_ROUTES, ids=_route_id)
def test_session_route_with_forged_token_is_401(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    client, _ = env
    _login(client, "code-alice")  # a real session exists, but isn't sent.
    for forged in (auth.generate_token(), "", "x" * 4096):
        _use_session(client, forged)
        assert _call(client, route).status_code == 401, forged[:16]


@pytest.mark.parametrize("route", SESSION_ROUTES, ids=_route_id)
def test_session_route_with_stored_hash_as_token_is_401(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    # a leaked sessions.token_hash must not work as a cookie value.
    client, _ = env
    token = _login(client, "code-alice")
    _use_session(client, queries.hash_session_token(token))
    assert _call(client, route).status_code == 401


@pytest.mark.parametrize("route", SESSION_ROUTES, ids=_route_id)
def test_session_route_with_expired_session_is_401(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    client, clock = env
    token = _login(client, "code-alice")
    clock.advance(datetime.timedelta(days=SESSION_TTL_DAYS).total_seconds())
    _use_session(client, token)
    assert _call(client, route).status_code == 401
    assert client.get("/api/me").json() == {"user": None}


@pytest.mark.parametrize("route", SESSION_ROUTES, ids=_route_id)
def test_session_route_with_logged_out_session_is_401(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    client, _ = env
    token = _login(client, "code-alice")
    assert client.post("/api/auth/logout").status_code == 200
    _use_session(client, token)  # replay the revoked token.
    assert _call(client, route).status_code == 401
    assert client.get("/api/me").json() == {"user": None}


def test_valid_session_is_accepted_just_before_expiry(
    env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    # control case: the 401s above come from the policy, not a broken login.
    client, clock = env
    token = _login(client, "code-alice")
    clock.advance(datetime.timedelta(days=SESSION_TTL_DAYS).total_seconds() - 1)
    _use_session(client, token)
    assert client.get("/api/me").json()["user"]["display_name"] == "alice"
    assert client.post("/api/runs/abandon").status_code == 200
    assert client.post("/api/levels/not/start").status_code == 200


@pytest.mark.parametrize("route", PUBLIC_ROUTES, ids=_route_id)
def test_public_route_never_demands_a_session(
    env: tuple[testclient.TestClient, _MutableClock], route: RoutePolicy
) -> None:
    client, _ = env
    for token in (None, auth.generate_token()):
        _use_session(client, token)
        assert _call(client, route).status_code != 401


def test_submit_with_another_users_run_id_is_rejected(
    env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = env
    alice = _login(client, "code-alice")
    run = client.post("/api/levels/not/start").json()
    bob = _login(client, "code-bob")
    client.post("/api/levels/not/start")  # bob has his own active run too.

    _use_session(client, bob)
    stolen = client.post(f"/api/runs/{run['run_id']}/submit", json=SOLVE_NOT)
    assert stolen.status_code in {403, 404, 409}
    lb = client.get("/api/levels/not/leaderboard").json()
    assert lb["total_players"] == 0

    # alice's run is untouched and still hers to submit.
    _use_session(client, alice)
    own = client.post(f"/api/runs/{run['run_id']}/submit", json=SOLVE_NOT)
    assert own.status_code == 200
    entries = client.get("/api/levels/not/leaderboard").json()["entries"]
    assert [e["display_name"] for e in entries] == ["alice"]


# --- oauth callback state ---


@pytest.mark.parametrize(
    "case",
    [
        "missing_state_param",
        "missing_state_cookie",
        "mismatched_state",
        "empty_state_both",
        "missing_code",
    ],
)
def test_oauth_callback_rejects_bad_state(
    env: tuple[testclient.TestClient, _MutableClock], case: str
) -> None:
    client, _ = env
    state = _oauth_state(client)
    query: dict[str, str] = {"code": "code-alice", "state": state}
    if case == "missing_state_param":
        del query["state"]
    elif case == "missing_state_cookie":
        client.cookies.clear()
    elif case == "mismatched_state":
        query["state"] = auth.generate_token()
    elif case == "empty_state_both":
        client.cookies.clear()
        client.cookies.set(auth.OAUTH_STATE_COOKIE_NAME, "")
        query["state"] = ""
    elif case == "missing_code":
        del query["code"]
    resp = client.get(
        "/api/auth/github/callback?" + urllib_parse.urlencode(query),
        follow_redirects=False,
    )
    assert resp.status_code == 400
    assert auth.SESSION_COOKIE_NAME not in _set_cookies(resp)
    assert client.get("/api/me").json() == {"user": None}


# --- metrics token ---


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer ",
        "Bearer wrong-token",
        f"Bearer {FAKE_METRICS_BEARER}x",
        f"bearer {FAKE_METRICS_BEARER}",
        f"Basic {FAKE_METRICS_BEARER}",
        FAKE_METRICS_BEARER,
    ],
    ids=lambda v: repr(v),
)
def test_metrics_without_or_with_wrong_token_is_401(
    env: tuple[testclient.TestClient, _MutableClock],
    authorization: str | None,
) -> None:
    client, _ = env
    headers = {} if authorization is None else {"Authorization": authorization}
    assert client.get("/api/metrics", headers=headers).status_code == 401


def test_metrics_with_valid_session_but_no_token_is_401(
    env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = env
    _login(client, "code-alice")
    assert client.get("/api/metrics").status_code == 401


def test_metrics_with_correct_token_is_200(
    env: tuple[testclient.TestClient, _MutableClock],
) -> None:
    client, _ = env
    resp = client.get(
        "/api/metrics",
        headers={"Authorization": f"Bearer {FAKE_METRICS_BEARER}"},
    )
    assert resp.status_code == 200
    assert resp.json()["db"] == "ok"


@pytest.mark.parametrize(
    "authorization", [None, "Bearer ", f"Bearer {FAKE_METRICS_BEARER}"]
)
def test_metrics_is_404_when_token_unset(
    clean_db: str, authorization: str | None
) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    for client, _ in _make_env(clean_db, metrics_token=""):
        assert client.get("/api/metrics", headers=headers).status_code == 404


# --- cookie attributes ---


@pytest.mark.parametrize("secure", [False, True])
def test_session_and_state_cookie_attributes(
    clean_db: str, secure: bool
) -> None:
    for client, _ in _make_env(clean_db, session_cookie_secure=secure):
        start = client.get("/api/auth/github", follow_redirects=False)
        state_cookie = _set_cookies(start)[auth.OAUTH_STATE_COOKIE_NAME]
        state = state_cookie.value
        callback = client.get(
            f"/api/auth/github/callback?code=code-alice&state={state}",
            follow_redirects=False,
        )
        assert callback.status_code == 302
        session_cookie = _set_cookies(callback)[auth.SESSION_COOKIE_NAME]
        for morsel in (state_cookie, session_cookie):
            assert morsel["httponly"] is True
            assert morsel["samesite"].lower() == "lax"
            assert morsel["path"] == "/"
            assert bool(morsel["secure"]) is secure
        assert int(session_cookie["max-age"]) == (SESSION_TTL_DAYS * 24 * 3600)
