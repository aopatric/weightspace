"""tests for the /api/demo router, the get_app factory and demo data rules."""

from __future__ import annotations

import datetime
import pathlib
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi import testclient

from weightspace import engine, levels
from weightspace.api import app as api_app
from weightspace.api import config
from weightspace.db import queries
from weightspace_demo import app as demo_app
from weightspace_demo import guard, router

BASE_URL = "http://localhost:8000"
DEMO_HEADERS = {"Content-Type": "application/json", "X-Demo-Request": "1"}
INDEX_HTML = "<!doctype html><title>weightspace-dist</title>"
DEMO_PATHS = ("/api/demo/users", "/api/demo/scores", "/api/demo/reset")


def _dist(tmp_path: pathlib.Path) -> pathlib.Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    return dist


def _settings(database_url: str, dist: pathlib.Path) -> config.Settings:
    return config.Settings(
        database_url=database_url,
        app_base_url=BASE_URL,
        session_cookie_secure=False,
        frontend_dist_dir=dist,
    )


@pytest.fixture
def demo_client(
    clean_db: str, tmp_path: pathlib.Path
) -> Iterator[testclient.TestClient]:
    application = api_app.create_app(
        settings=_settings(clean_db, _dist(tmp_path)),
        extra_routers=[router.create_demo_router()],
    )
    with testclient.TestClient(application, base_url=BASE_URL) as client:
        yield client


def _post(
    client: testclient.TestClient,
    path: str,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        path, json=body, headers=DEMO_HEADERS if headers is None else headers
    )


def _count(conninfo: str, query: str) -> int:
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        cur.execute(query)
        row = cur.fetchone()
    assert row is not None
    return int(row[0])


def _user_count(conninfo: str) -> int:
    return _count(conninfo, "SELECT COUNT(*) FROM users;")


# --- routing ---


def test_status_resolves_ahead_of_static_mount(
    demo_client: testclient.TestClient,
) -> None:
    resp = demo_client.get("/api/demo/status")
    assert resp.status_code == 200
    assert resp.json() == {"enabled": True}
    assert resp.headers["content-type"].startswith("application/json")
    # the static mount still serves the frontend.
    root = demo_client.get("/")
    assert root.status_code == 200
    assert "weightspace-dist" in root.text


def test_demo_routes_absent_from_plain_app(
    clean_db: str, tmp_path: pathlib.Path
) -> None:
    application = api_app.create_app(
        settings=_settings(clean_db, _dist(tmp_path))
    )
    with testclient.TestClient(application, base_url=BASE_URL) as client:
        assert client.get("/api/demo/status").status_code == 404
        for path in DEMO_PATHS:
            resp = _post(client, path, {"count": 1, "runs": 1})
            # the static mount answers non-GET with 405; nothing is served.
            assert resp.status_code in {404, 405}
    assert _user_count(clean_db) == 0


@pytest.fixture
def staging_env(
    clean_db: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> str:
    for var in ("SESSION_COOKIE_SECURE", "DEMO_MODE", "METRICS_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATABASE_URL", clean_db)
    monkeypatch.setenv("APP_BASE_URL", BASE_URL)
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(_dist(tmp_path)))
    return clean_db


@pytest.mark.parametrize("value", ["1", "true"])
def test_get_app_demo_on_serves_demo_routes(
    staging_env: str, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("DEMO_MODE", value)
    with testclient.TestClient(demo_app.get_app(), base_url=BASE_URL) as c:
        assert c.get("/api/demo/status").json() == {"enabled": True}
        assert "weightspace-dist" in c.get("/").text


@pytest.mark.parametrize("value", [None, "", "0", "false"])
def test_get_app_demo_off_returns_404(
    staging_env: str, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is not None:
        monkeypatch.setenv("DEMO_MODE", value)
    with testclient.TestClient(demo_app.get_app(), base_url=BASE_URL) as c:
        assert c.get("/api/demo/status").status_code == 404
        assert c.get("/api/health").status_code == 200
        for path in DEMO_PATHS:
            assert _post(c, path, {}).status_code in {404, 405}
    assert _user_count(staging_env) == 0


@pytest.mark.parametrize(
    ("extra", "rule"),
    [
        ({"DEMO_MODE": "yes"}, "DEMO_MODE"),
        ({"DEMO_MODE": "1", "SESSION_COOKIE_SECURE": "1"}, "SESSION_COOKIE"),
    ],
)
def test_get_app_refuses_bad_config(
    staging_env: str,
    monkeypatch: pytest.MonkeyPatch,
    extra: dict[str, str],
    rule: str,
) -> None:
    for key, value in extra.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(guard.GuardError, match=rule):
        demo_app.get_app()


def test_get_app_refuses_wrongly_named_db_with_demo_off(
    staging_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", staging_env.replace("weightspace_test", "weightspace")
    )
    monkeypatch.setenv("DEMO_MODE", "0")
    with pytest.raises(guard.GuardError, match="must end with"):
        demo_app.get_app()


# --- Host check ---


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "evil.example:8000",
        "localhost.evil.example",
        "127.0.0.1.nip.io",
        "[::1]:8000",
        "",
    ],
)
def test_foreign_host_is_403(
    demo_client: testclient.TestClient, clean_db: str, host: str
) -> None:
    assert (
        demo_client.get("/api/demo/status", headers={"Host": host}).status_code
        == 403
    )
    resp = _post(
        demo_client,
        "/api/demo/users",
        {"count": 1},
        headers={**DEMO_HEADERS, "Host": host},
    )
    assert resp.status_code == 403
    assert _user_count(clean_db) == 0


@pytest.mark.parametrize(
    "host", ["localhost", "localhost:5173", "127.0.0.1:8000", "LOCALHOST"]
)
def test_local_host_any_port_is_allowed(
    demo_client: testclient.TestClient, host: str
) -> None:
    resp = demo_client.get("/api/demo/status", headers={"Host": host})
    assert resp.status_code == 200


# --- CSRF rules ---


@pytest.mark.parametrize("path", DEMO_PATHS)
@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Content-Type": "application/json"}, 403),
        ({"Content-Type": "application/json", "X-Demo-Request": "0"}, 403),
        ({"Content-Type": "application/json", "X-Demo-Request": "true"}, 403),
        ({"Content-Type": "text/plain", "X-Demo-Request": "1"}, 415),
        (
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Demo-Request": "1",
            },
            415,
        ),
        ({"Content-Type": "multipart/form-data", "X-Demo-Request": "1"}, 415),
        ({"X-Demo-Request": "1"}, 415),
    ],
)
def test_post_csrf_rules(
    demo_client: testclient.TestClient,
    clean_db: str,
    path: str,
    headers: dict[str, str],
    status: int,
) -> None:
    resp = demo_client.post(path, content=b'{"count": 1}', headers=headers)
    assert resp.status_code == status
    assert _user_count(clean_db) == 0


def test_json_with_charset_is_accepted(
    demo_client: testclient.TestClient,
) -> None:
    resp = demo_client.post(
        "/api/demo/users",
        content=b'{"count": 1}',
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Demo-Request": "1",
        },
    )
    assert resp.status_code == 200


def test_csrf_checked_before_body(demo_client: testclient.TestClient) -> None:
    resp = demo_client.post(
        "/api/demo/users",
        content=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 403


# --- body validation ---


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/demo/users", {"count": 0}),
        ("/api/demo/users", {"count": 51}),
        ("/api/demo/users", {"count": "3"}),
        ("/api/demo/users", {"count": True}),
        ("/api/demo/users", {"count": 2.0}),
        ("/api/demo/users", {"count": 1, "admin": True}),
        ("/api/demo/users", {}),
        ("/api/demo/scores", {"runs": 0}),
        ("/api/demo/scores", {"runs": 501}),
        ("/api/demo/scores", {"runs": 1, "level_id": "xor"}),
        ("/api/demo/reset", {"all": True}),
    ],
)
def test_invalid_bodies_are_422(
    demo_client: testclient.TestClient,
    clean_db: str,
    path: str,
    body: dict[str, Any],
) -> None:
    assert _post(demo_client, path, body).status_code == 422
    assert _user_count(clean_db) == 0


@pytest.mark.parametrize("raw", [b"not json", b"[1]", b"", b"null"])
def test_malformed_json_is_422(
    demo_client: testclient.TestClient, raw: bytes
) -> None:
    resp = demo_client.post(
        "/api/demo/reset", content=raw, headers=DEMO_HEADERS
    )
    assert resp.status_code == 422


def test_scores_without_demo_users_is_409(
    demo_client: testclient.TestClient,
) -> None:
    resp = _post(demo_client, "/api/demo/scores", {"runs": 5})
    assert resp.status_code == 409
    assert "demo users" in resp.json()["detail"]


# --- seed / scores / reset round-trip ---


def _assert_leaderboards_consistent(
    client: testclient.TestClient, conninfo: str
) -> int:
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        # every best run is the user's max score on that level, and is a run.
        cur.execute(
            """
            SELECT b.level_id, b.user_id, b.score, r.score, m.max_score
              FROM best_runs AS b
              JOIN runs AS r ON r.run_id = b.run_id
              JOIN (
                  SELECT level_id, user_id, MAX(score) AS max_score
                    FROM runs GROUP BY level_id, user_id
              ) AS m ON m.level_id = b.level_id AND m.user_id = b.user_id;
            """
        )
        best = cur.fetchall()
        cur.execute("SELECT COUNT(DISTINCT (level_id, user_id)) FROM runs;")
        pairs_row = cur.fetchone()
        cur.execute(
            "SELECT level_id, COUNT(DISTINCT user_id) FROM runs "
            "GROUP BY level_id;"
        )
        players_by_level = dict(cur.fetchall())
        cur.execute("SELECT COUNT(*) FROM active_runs;")
        active_row = cur.fetchone()
    assert pairs_row is not None
    assert active_row is not None
    assert len(best) == pairs_row[0]
    for _level, _user, best_score, run_score, max_score in best:
        assert best_score == run_score == max_score
    assert active_row[0] == 0

    for level_id, players in players_by_level.items():
        resp = client.get(
            f"/api/levels/{level_id}/leaderboard", params={"limit": 100}
        )
        assert resp.status_code == 200
        board = resp.json()
        assert board["total_players"] == players
        scores = [entry["score"] for entry in board["entries"]]
        assert scores == sorted(scores, reverse=True)
    return len(best)


def _assert_runs_are_real_scores(conninfo: str) -> None:
    with psycopg.connect(conninfo) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT level_id, score, rows_correct, total_rows, seconds_left, "
            "weights_json, started_at, submitted_at FROM runs;"
        )
        rows = cur.fetchall()
    assert rows
    for level_id, score, correct, total, seconds_left, payload, s, t in rows:
        level = levels.get_level(level_id)
        result = engine.evaluate(
            level, payload["weights"], payload["biases"], seconds_left
        )
        assert (score, correct, total) == (
            result.score,
            result.rows_correct,
            result.total_rows,
        )
        assert 0 <= seconds_left <= level.time_limit
        assert s <= t <= s + datetime.timedelta(seconds=level.time_limit)


def test_seed_scores_reset_round_trip(
    demo_client: testclient.TestClient, clean_db: str
) -> None:
    resp = _post(demo_client, "/api/demo/users", {"count": 3})
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] == 3
    assert [u["display_name"] for u in body["users"]] == [
        "demo-1",
        "demo-2",
        "demo-3",
    ]
    assert all(isinstance(u["user_id"], int) for u in body["users"])

    again = _post(demo_client, "/api/demo/users", {"count": 2}).json()
    assert [u["display_name"] for u in again["users"]] == ["demo-4", "demo-5"]
    with psycopg.connect(clean_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT github_id FROM users ORDER BY github_id DESC;")
        assert [r[0] for r in cur.fetchall()] == [-1, -2, -3, -4, -5]

    resp = _post(demo_client, "/api/demo/scores", {"runs": 60})
    assert resp.status_code == 200
    scores = resp.json()
    assert scores["created"] == 60
    assert 0 <= scores["solved"] <= 60
    assert _count(clean_db, "SELECT COUNT(*) FROM runs;") == 60
    _assert_runs_are_real_scores(clean_db)
    assert _assert_leaderboards_consistent(demo_client, clean_db) > 0

    # a second batch keeps best runs consistent.
    _post(demo_client, "/api/demo/scores", {"runs": 40})
    assert _count(clean_db, "SELECT COUNT(*) FROM runs;") == 100
    _assert_leaderboards_consistent(demo_client, clean_db)

    resp = _post(demo_client, "/api/demo/reset", {})
    assert resp.status_code == 200
    assert resp.json() == {"deleted": 5}
    for table in ("users", "runs", "best_runs", "active_runs"):
        assert _count(clean_db, f"SELECT COUNT(*) FROM {table};") == 0  # noqa: S608

    assert _post(demo_client, "/api/demo/reset", {}).json() == {"deleted": 0}
    assert (
        _post(demo_client, "/api/demo/scores", {"runs": 1}).status_code == 409
    )


def test_max_batches(demo_client: testclient.TestClient, clean_db: str) -> None:
    assert (
        _post(demo_client, "/api/demo/users", {"count": 50}).status_code == 200
    )
    resp = _post(demo_client, "/api/demo/scores", {"runs": 500})
    assert resp.status_code == 200
    assert resp.json()["created"] == 500
    _assert_leaderboards_consistent(demo_client, clean_db)


def _make_real_user(conn: psycopg.Connection[Any]) -> tuple[int, str]:
    # a real player whose login happens to start with "demo-".
    user = queries.upsert_github_user(conn, 4242, "demo-real")
    queries.create_session(
        conn,
        user.user_id,
        "a" * 64,
        datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1),
    )
    level = levels.load_levels()[0]
    weights = dict.fromkeys(level.weight_keys, 1)
    biases = dict.fromkeys(level.bias_keys, 0)
    active = queries.start_run(conn, user.user_id, level.id, level.time_limit)
    queries.complete_run(
        conn,
        run_id=active.run_id,
        user_id=user.user_id,
        eval_result=engine.evaluate(level, weights, biases, 0),
        weights_payload={"weights": weights, "biases": biases},
    )
    return user.user_id, level.id


def test_reset_leaves_real_users_and_runs_intact(
    demo_client: testclient.TestClient, db_conn: psycopg.Connection[Any]
) -> None:
    real_id, real_level = _make_real_user(db_conn)

    created = _post(demo_client, "/api/demo/users", {"count": 4}).json()
    assert created["users"][0]["display_name"] == "demo-1"
    assert (
        _post(demo_client, "/api/demo/scores", {"runs": 80}).status_code == 200
    )

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM runs WHERE user_id = %s;", (real_id,))
        assert cur.fetchone() == (1,)
    db_conn.commit()

    assert _post(demo_client, "/api/demo/reset", {}).json() == {"deleted": 4}

    with db_conn.cursor() as cur:
        cur.execute("SELECT user_id, github_id, display_name FROM users;")
        assert cur.fetchall() == [(real_id, 4242, "demo-real")]
        cur.execute("SELECT user_id FROM runs;")
        assert cur.fetchall() == [(real_id,)]
        cur.execute("SELECT user_id, level_id FROM best_runs;")
        assert cur.fetchall() == [(real_id, real_level)]
        cur.execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id = %s;", (real_id,)
        )
        assert cur.fetchone() == (1,)
    db_conn.commit()

    board = demo_client.get(f"/api/levels/{real_level}/leaderboard").json()
    assert board["total_players"] == 1
    assert board["entries"][0]["display_name"] == "demo-real"


# --- write-time database re-check ---


class _WrongDbConn:
    def cursor(self) -> Any:
        conn = self

        class _Cur:
            def __enter__(self) -> Any:
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def execute(self, query: str, *args: Any) -> None:
                assert conn is not None

            def fetchone(self) -> tuple[str]:
                return ("weightspace",)

        return _Cur()


def test_write_target_recheck_refuses_other_database() -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        router._check_write_target(_WrongDbConn())  # type: ignore[arg-type]
    assert excinfo.value.status_code == 503
