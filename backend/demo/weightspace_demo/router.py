"""the ``/api/demo`` router: seed demo users and scores, reset demo data.

request guards, on every route:
- Host check: the ``Host`` hostname (port ignored) must be ``localhost`` or
  ``127.0.0.1``, else 403. this blocks DNS-rebinding pages.
- POSTs: ``Content-Type: application/json`` (else 415) and
  ``X-Demo-Request: 1`` (else 403), checked before the body is read.
- each write re-checks ``current_database()`` inside its own transaction.

demo users carry negative ``github_id`` values and ``demo-<n>`` names; reset
deletes ``github_id < 0`` only. response shapes are listed in the package
docstring (``weightspace_demo``).
"""

from __future__ import annotations

import datetime
import json
import urllib.parse
from typing import Annotated, Any

import fastapi
import numpy as np
import psycopg
import pydantic
from fastapi import exceptions as fastapi_exceptions

from weightspace import engine, levels
from weightspace.db import queries
from weightspace_demo import guard

ALLOWED_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1"})
DEMO_HEADER = "X-Demo-Request"
MAX_USERS_PER_REQUEST = 50
MAX_RUNS_PER_REQUEST = 500
DEMO_NAME_PREFIX = "demo-"
# serializes demo github_id allocation across concurrent requests.
DEMO_ALLOC_LOCK_KEY = 7_206_590_001


class _StrictBody(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", strict=True)


class UsersRequest(_StrictBody):
    """body of POST /api/demo/users."""

    count: int = pydantic.Field(ge=1, le=MAX_USERS_PER_REQUEST)


class ScoresRequest(_StrictBody):
    """body of POST /api/demo/scores."""

    runs: int = pydantic.Field(ge=1, le=MAX_RUNS_PER_REQUEST)


class ResetRequest(_StrictBody):
    """body of POST /api/demo/reset (must be ``{}``)."""


def _forbidden(detail: str) -> fastapi.HTTPException:
    return fastapi.HTTPException(
        status_code=fastapi.status.HTTP_403_FORBIDDEN, detail=detail
    )


def require_local_host(request: fastapi.Request) -> None:
    """403 unless the request Host hostname is localhost or 127.0.0.1."""
    raw = request.headers.get("host", "").strip()
    try:
        hostname = urllib.parse.urlsplit(f"//{raw}").hostname
    except ValueError:
        hostname = None
    if not raw or hostname not in ALLOWED_HOSTS:
        raise _forbidden("Demo routes only answer on localhost.")


def require_demo_post(request: fastapi.Request) -> None:
    """415 unless JSON content type; 403 unless ``X-Demo-Request: 1``."""
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Demo requests must be application/json.",
        )
    if request.headers.get(DEMO_HEADER) != "1":
        raise _forbidden(f"Demo requests need the {DEMO_HEADER}: 1 header.")


def _body_parser(model: type[pydantic.BaseModel]) -> Any:
    """dependency: CSRF rules first, then the strict JSON body as ``model``."""

    async def parse(
        request: fastapi.Request,
        _guard: Annotated[None, fastapi.Depends(require_demo_post)],
    ) -> pydantic.BaseModel:
        raw = await request.body()
        try:
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise fastapi_exceptions.RequestValidationError(
                [{"type": "json_invalid", "loc": ("body",), "msg": "bad JSON"}]
            ) from None
        try:
            return model.model_validate(data)
        except pydantic.ValidationError as exc:
            raise fastapi_exceptions.RequestValidationError(
                exc.errors(include_url=False, include_context=False)
            ) from None

    return parse


def _check_write_target(conn: psycopg.Connection[Any]) -> None:
    """write-time re-check, run inside the caller's open transaction."""
    try:
        guard.check_connected_db(conn)
    except guard.GuardError as exc:
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Demo writes refused: not a staging or test database.",
        ) from exc


def _create_users(
    conn: psycopg.Connection[Any], count: int
) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s);", (DEMO_ALLOC_LOCK_KEY,))
        cur.execute("SELECT LEAST(MIN(github_id), 0) - 1 FROM users;")
        row = cur.fetchone()
    first_id = int(row[0]) if row is not None else -1
    created: list[dict[str, Any]] = []
    for offset in range(count):
        github_id = first_id - offset
        user = queries.upsert_github_user(
            conn, github_id, f"{DEMO_NAME_PREFIX}{-github_id}"
        )
        created.append(
            {"user_id": user.user_id, "display_name": user.display_name}
        )
    return created


def _random_params(
    rng: np.random.Generator, level: levels.Level
) -> tuple[dict[str, int], dict[str, int]]:
    def draw() -> int:
        return int(
            rng.integers(engine.MIN_WEIGHT_UNIT, engine.MAX_WEIGHT_UNIT + 1)
        )

    weights = {key: draw() for key in level.weight_keys}
    biases = {key: draw() for key in level.bias_keys}
    return weights, biases


def _create_runs(
    conn: psycopg.Connection[Any],
    runs: int,
    now: datetime.datetime,
) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM users WHERE github_id < 0 ORDER BY user_id;"
        )
        user_ids = [int(r[0]) for r in cur.fetchall()]
    if not user_ids:
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_409_CONFLICT,
            detail="No demo users exist yet. Create demo users first.",
        )
    all_levels = levels.load_levels()
    rng = np.random.default_rng()
    solved = 0
    for _ in range(runs):
        user_id = user_ids[int(rng.integers(len(user_ids)))]
        level = all_levels[int(rng.integers(len(all_levels)))]
        weights, biases = _random_params(rng, level)
        seconds_left = int(rng.integers(0, level.time_limit + 1))
        elapsed = datetime.timedelta(seconds=level.time_limit - seconds_left)
        result = engine.evaluate(level, weights, biases, seconds_left)
        active = queries.start_run(
            conn, user_id, level.id, level.time_limit, started_at=now - elapsed
        )
        queries.complete_run(
            conn,
            run_id=active.run_id,
            user_id=user_id,
            eval_result=result,
            weights_payload={"weights": weights, "biases": biases},
            submitted_at=now,
        )
        if result.rows_correct == result.total_rows:
            solved += 1
    return {"created": runs, "solved": solved}


def create_demo_router() -> fastapi.APIRouter:
    """builds the ``/api/demo`` router; every route is behind the Host check.

    Returns:
        the router, to pass to ``create_app(extra_routers=[...])``.
    """
    router = fastapi.APIRouter(
        prefix="/api/demo", dependencies=[fastapi.Depends(require_local_host)]
    )

    @router.get("/status")
    def status() -> dict[str, bool]:
        return {"enabled": True}

    @router.post("/users")
    def create_users(
        request: fastapi.Request,
        body: Annotated[
            UsersRequest, fastapi.Depends(_body_parser(UsersRequest))
        ],
    ) -> dict[str, Any]:
        with request.app.state.pool.connection() as conn, conn.transaction():
            _check_write_target(conn)
            users = _create_users(conn, body.count)
        return {"created": len(users), "users": users}

    @router.post("/scores")
    def create_scores(
        request: fastapi.Request,
        body: Annotated[
            ScoresRequest, fastapi.Depends(_body_parser(ScoresRequest))
        ],
    ) -> dict[str, int]:
        now: datetime.datetime = request.app.state.clock()
        with request.app.state.pool.connection() as conn, conn.transaction():
            _check_write_target(conn)
            return _create_runs(conn, body.runs, now)

    @router.post("/reset")
    def reset(
        request: fastapi.Request,
        _body: Annotated[
            ResetRequest, fastapi.Depends(_body_parser(ResetRequest))
        ],
    ) -> dict[str, int]:
        with (
            request.app.state.pool.connection() as conn,
            conn.transaction(),
            conn.cursor() as cur,
        ):
            _check_write_target(conn)
            cur.execute("DELETE FROM users WHERE github_id < 0;")
            deleted = cur.rowcount
        return {"deleted": deleted}

    return router
