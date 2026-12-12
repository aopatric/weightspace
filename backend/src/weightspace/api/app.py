"""fastapi application factory and route handlers for weightspace."""

from __future__ import annotations

import contextlib
import datetime
import functools
import logging
import math
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import fastapi
import httpx2
from fastapi import responses, staticfiles

from weightspace import engine, levels
from weightspace.api import auth, config, metrics, ratelimit, schemas
from weightspace.db import connection, queries

logger = logging.getLogger(__name__)

MAX_LEADERBOARD_LIMIT = 100
MAX_REQUEST_BODY_BYTES = 16_384
SECURITY_CSP = (
    "default-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _client_ip(request: fastapi.Request) -> str:
    # trust CF-Connecting-IP only when Cloudflare's CF-Ray header is present;
    # otherwise use the rightmost X-Forwarded-For entry appended by Render.
    if request.headers.get("CF-Ray"):
        cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
        if cf_ip:
            return cf_ip
    xff = request.headers.get("X-Forwarded-For", "").strip()
    if xff:
        return xff.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


@functools.lru_cache(maxsize=1)
def _cached_level_responses() -> tuple[schemas.LevelResponse, ...]:
    return tuple(
        schemas.LevelResponse.from_level(lvl) for lvl in levels.load_levels()
    )


def _enforce_write_limit(request: fastapi.Request, user_id: int) -> None:
    limiter: ratelimit.SlidingWindowLimiter = request.app.state.write_limiter
    if not limiter.allow(str(user_id)):
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down.",
        )


def _default_clock() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _compute_seconds_left(
    active_run: queries.ActiveRun,
    level: levels.Level,
    now: datetime.datetime,
    grace_seconds: int,
) -> int | None:
    remaining = (active_run.expires_at - now).total_seconds()
    if remaining < -grace_seconds:
        return None
    clamped = min(level.time_limit, math.floor(remaining))
    return max(0, clamped)


def _get_level_or_404(level_id: str) -> levels.Level:
    try:
        return levels.get_level(level_id)
    except KeyError as exc:
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_404_NOT_FOUND,
            detail=f"Unknown level_id: {level_id!r}.",
        ) from exc


def _resolve_current_user(request: fastapi.Request) -> queries.User | None:
    raw_token = request.cookies.get(auth.SESSION_COOKIE_NAME)
    if not raw_token:
        return None
    token_hash = queries.hash_session_token(raw_token)
    now = request.app.state.clock()
    with request.app.state.pool.connection() as conn:
        return queries.get_user_by_session(conn, token_hash, now=now)


def _require_user(request: fastapi.Request) -> queries.User:
    user = _resolve_current_user(request)
    if user is None:
        raise fastapi.HTTPException(
            status_code=fastapi.status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to perform this action.",
        )
    return user


def _register_auth_routes(router: fastapi.APIRouter) -> None:
    @router.get("/auth/github")
    def github_login(request: fastapi.Request) -> responses.RedirectResponse:
        settings: config.Settings = request.app.state.settings
        if not settings.github_oauth_configured:
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="GitHub OAuth is not configured on this server.",
            )
        state = auth.generate_token()
        url = auth.build_github_authorize_url(settings, state)
        resp = responses.RedirectResponse(
            url=url, status_code=fastapi.status.HTTP_302_FOUND
        )
        resp.set_cookie(
            key=auth.OAUTH_STATE_COOKIE_NAME,
            value=state,
            max_age=auth.OAUTH_STATE_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=settings.session_cookie_secure,
            path="/",
        )
        return resp

    @router.get("/auth/github/callback")
    def github_callback(
        request: fastapi.Request,
        code: str = "",
        state: str = "",
    ) -> responses.RedirectResponse:
        settings: config.Settings = request.app.state.settings
        if not settings.github_oauth_configured:
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="GitHub OAuth is not configured on this server.",
            )
        expected_state = request.cookies.get(auth.OAUTH_STATE_COOKIE_NAME)
        if not code or not auth.verify_oauth_state(expected_state, state):
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_400_BAD_REQUEST,
                detail="Invalid or missing OAuth state or code.",
            )
        try:
            gh_user = auth.exchange_github_code(
                settings, code, request.app.state.http_client
            )
        except auth.OAuthError as exc:
            logger.warning("GitHub OAuth exchange failed: %s", exc)
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_502_BAD_GATEWAY,
                detail="GitHub authentication failed.",
            ) from exc

        now = request.app.state.clock()
        ttl = datetime.timedelta(days=settings.session_ttl_days)
        raw_token = auth.generate_token()
        token_hash = queries.hash_session_token(raw_token)
        with request.app.state.pool.connection() as conn:
            queries.purge_expired_sessions(conn, now=now)
            user = queries.upsert_github_user(
                conn, gh_user.github_id, gh_user.display_name
            )
            queries.create_session(
                conn,
                user.user_id,
                token_hash,
                now + ttl,
                created_at=now,
            )

        resp = responses.RedirectResponse(
            url="/", status_code=fastapi.status.HTTP_302_FOUND
        )
        resp.delete_cookie(auth.OAUTH_STATE_COOKIE_NAME, path="/")
        resp.set_cookie(
            key=auth.SESSION_COOKIE_NAME,
            value=raw_token,
            max_age=int(ttl.total_seconds()),
            httponly=True,
            samesite="lax",
            secure=settings.session_cookie_secure,
            path="/",
        )
        return resp

    @router.get("/me", response_model=schemas.MeResponse)
    def get_me(request: fastapi.Request) -> schemas.MeResponse:
        user = _resolve_current_user(request)
        if user is None:
            return schemas.MeResponse(user=None)
        with request.app.state.pool.connection() as conn:
            solved = queries.get_solved_level_ids(conn, user.user_id)
            best_scores = queries.get_user_best_scores(conn, user.user_id)
        return schemas.MeResponse(
            user=schemas.UserResponse.from_user(user, solved, best_scores)
        )

    @router.post("/auth/logout")
    def logout(request: fastapi.Request) -> responses.JSONResponse:
        raw_token = request.cookies.get(auth.SESSION_COOKIE_NAME)
        if raw_token:
            token_hash = queries.hash_session_token(raw_token)
            with request.app.state.pool.connection() as conn:
                queries.delete_session(conn, token_hash)
        resp = responses.JSONResponse({"ok": True})
        resp.delete_cookie(auth.SESSION_COOKIE_NAME, path="/")
        return resp

    @router.delete("/me")
    def delete_me(request: fastapi.Request) -> responses.JSONResponse:
        user = _require_user(request)
        with request.app.state.pool.connection() as conn:
            queries.delete_user(conn, user.user_id)
        resp = responses.JSONResponse({"ok": True})
        resp.delete_cookie(auth.SESSION_COOKIE_NAME, path="/")
        return resp


def _register_game_routes(router: fastapi.APIRouter) -> None:
    @router.get("/levels", response_model=list[schemas.LevelResponse])
    def list_levels() -> list[schemas.LevelResponse]:
        return list(_cached_level_responses())

    @router.post(
        "/levels/{level_id}/start", response_model=schemas.StartRunResponse
    )
    def start_level_run(
        level_id: str, request: fastapi.Request
    ) -> schemas.StartRunResponse:
        user = _require_user(request)
        _enforce_write_limit(request, user.user_id)
        level = _get_level_or_404(level_id)
        now = request.app.state.clock()
        with request.app.state.pool.connection() as conn:
            active = queries.start_run(
                conn,
                user.user_id,
                level.id,
                level.time_limit,
                started_at=now,
            )
        return schemas.StartRunResponse(
            run_id=active.run_id,
            level_id=active.level_id,
            started_at=active.started_at,
            expires_at=active.expires_at,
            time_limit=level.time_limit,
        )

    @router.post("/runs/abandon")
    def abandon_active_run(request: fastapi.Request) -> dict[str, bool]:
        user = _require_user(request)
        with request.app.state.pool.connection() as conn:
            abandoned = queries.abandon_run(conn, user.user_id)
        return {"abandoned": abandoned}

    @router.post(
        "/runs/{run_id}/submit", response_model=schemas.SubmitRunResponse
    )
    def submit_run(
        run_id: uuid.UUID,
        body: schemas.SubmitRunRequest,
        request: fastapi.Request,
    ) -> schemas.SubmitRunResponse:
        user = _require_user(request)
        _enforce_write_limit(request, user.user_id)
        settings: config.Settings = request.app.state.settings
        now = request.app.state.clock()

        with request.app.state.pool.connection() as conn:
            active = queries.get_active_run(conn, user.user_id)
            if active is None or active.run_id != run_id:
                raise fastapi.HTTPException(
                    status_code=fastapi.status.HTTP_409_CONFLICT,
                    detail="No matching active run found.",
                )
            level = _get_level_or_404(active.level_id)
            seconds_left = _compute_seconds_left(
                active, level, now, settings.submit_grace_seconds
            )
            if seconds_left is None:
                queries.abandon_run(conn, user.user_id)
                raise fastapi.HTTPException(
                    status_code=fastapi.status.HTTP_409_CONFLICT,
                    detail="Run has expired.",
                )

            t0 = time.perf_counter()
            try:
                eval_result = engine.evaluate(
                    level, body.weights, body.biases, seconds_left
                )
            except engine.EngineValidationError as exc:
                raise fastapi.HTTPException(
                    status_code=fastapi.status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc),
                ) from exc
            duration_ms = (time.perf_counter() - t0) * 1000.0
            request.app.state.latency.record(duration_ms)

            prev_rank = queries.get_user_rank(conn, level.id, user.user_id)
            prev_best_score = queries.get_user_best_scores(
                conn, user.user_id
            ).get(level.id)

            try:
                saved = queries.complete_run(
                    conn,
                    run_id=run_id,
                    user_id=user.user_id,
                    eval_result=eval_result,
                    weights_payload={
                        "weights": body.weights,
                        "biases": body.biases,
                    },
                    submitted_at=now,
                )
            except queries.ActiveRunNotFoundError as exc:
                raise fastapi.HTTPException(
                    status_code=fastapi.status.HTTP_409_CONFLICT,
                    detail="Active run was already submitted or replaced.",
                ) from exc

            my_rank = queries.get_user_rank(conn, level.id, user.user_id)

        return schemas.SubmitRunResponse(
            run_id=saved.run_id,
            level_id=saved.level_id,
            score=saved.score,
            rows_correct=saved.rows_correct,
            total_rows=saved.total_rows,
            worst_margin_units=saved.worst_margin_units,
            margin_bonus=saved.margin_bonus,
            seconds_left=saved.seconds_left,
            submitted_at=saved.submitted_at,
            my_rank=my_rank,
            prev_rank=prev_rank,
            prev_best_score=prev_best_score,
        )

    @router.get(
        "/levels/{level_id}/leaderboard",
        response_model=schemas.LeaderboardResponse,
    )
    def get_leaderboard(
        level_id: str,
        request: fastapi.Request,
        limit: int = fastapi.Query(default=20, ge=1, le=MAX_LEADERBOARD_LIMIT),
        offset: int = fastapi.Query(default=0, ge=0),
    ) -> schemas.LeaderboardResponse:
        level = _get_level_or_404(level_id)
        user = _resolve_current_user(request)
        with request.app.state.pool.connection() as conn:
            page = queries.get_leaderboard_page(
                conn, level.id, limit=limit, offset=offset
            )
            my_rank = (
                queries.get_user_rank(conn, level.id, user.user_id)
                if user is not None
                else None
            )
        return schemas.LeaderboardResponse(
            level_id=level.id,
            entries=[
                schemas.LeaderboardEntryResponse.from_entry(entry)
                for entry in page.entries
            ],
            total_players=page.total_players,
            my_rank=my_rank,
        )


def create_app(
    settings: config.Settings | None = None,
    *,
    http_client: httpx2.Client | None = None,
    clock: Callable[[], datetime.datetime] | None = None,
    extra_routers: Sequence[fastapi.APIRouter] = (),
) -> fastapi.FastAPI:
    """constructs the weightspace FastAPI application.

    Args:
        settings: explicit Settings; defaults to Settings.from_env().
        http_client: optional outbound httpx2.Client (injectable for tests).
        clock: optional UTC clock callable (injectable for timer tests).
        extra_routers: additional routers included after the built-in API
            routes and before the static frontend mount.

    Returns:
        configured FastAPI application instance.
    """
    resolved_settings = (
        settings if settings is not None else config.Settings.from_env()
    )
    resolved_clock = clock if clock is not None else _default_clock

    @contextlib.asynccontextmanager
    async def lifespan(app: fastapi.FastAPI) -> AsyncIterator[None]:
        pool = connection.create_pool(resolved_settings.database_url)
        owns_client = http_client is None
        client = http_client if http_client is not None else httpx2.Client()
        app.state.settings = resolved_settings
        app.state.pool = pool
        app.state.http_client = client
        app.state.clock = resolved_clock
        app.state.latency = metrics.LatencyTracker()
        app.state.api_limiter = ratelimit.SlidingWindowLimiter(
            resolved_settings.api_rate_limit_per_min, 60.0
        )
        app.state.write_limiter = ratelimit.SlidingWindowLimiter(
            resolved_settings.write_rate_limit_per_min, 60.0
        )
        try:
            yield
        finally:
            pool.close()
            if owns_client:
                client.close()

    app = fastapi.FastAPI(
        title="weightspace",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def guard_and_log_requests(
        request: fastapi.Request,
        call_next: Callable[[fastapi.Request], Any],
    ) -> fastapi.Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > MAX_REQUEST_BODY_BYTES:
                    return responses.JSONResponse(
                        status_code=fastapi.status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request body too large."},
                    )
            except ValueError:
                return responses.JSONResponse(
                    status_code=fastapi.status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )
        elif request.method in {"POST", "PUT", "PATCH"} and (
            "chunked" in request.headers.get("transfer-encoding", "").lower()
        ):
            return responses.JSONResponse(
                status_code=fastapi.status.HTTP_411_LENGTH_REQUIRED,
                content={"detail": "Content-Length header is required."},
            )

        path = request.url.path
        if path.startswith("/api/") and request.method in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }:
            origin = request.headers.get("origin", "").rstrip("/")
            allowed_origin = resolved_settings.app_base_url.rstrip("/")
            if origin and origin != allowed_origin:
                return responses.JSONResponse(
                    status_code=fastapi.status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin request rejected."},
                )

        if path.startswith("/api/") and path != "/api/health":
            limiter: ratelimit.SlidingWindowLimiter = (
                request.app.state.api_limiter
            )
            if not limiter.allow(_client_ip(request)):
                return responses.JSONResponse(
                    status_code=fastapi.status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded."},
                )

        t0 = time.perf_counter()
        response: fastapi.Response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault("Content-Security-Policy", SECURITY_CSP)
        logger.info(
            "%s %s -> %d (%.2f ms)",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )
        return response

    router = fastapi.APIRouter(prefix="/api")

    @router.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/metrics")
    def get_metrics(request: fastapi.Request) -> dict[str, Any]:
        expected: str = request.app.state.settings.metrics_token
        if not expected:
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_404_NOT_FOUND,
                detail="Metrics endpoint is disabled.",
            )
        header = request.headers.get("Authorization", "")
        prefix = "Bearer "
        provided = header[len(prefix) :] if header.startswith(prefix) else ""
        if not provided or not secrets.compare_digest(provided, expected):
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing metrics token.",
            )
        with request.app.state.pool.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
        return {
            "db": "ok",
            "scoring_latency_ms": request.app.state.latency.snapshot(),
        }

    _register_auth_routes(router)
    _register_game_routes(router)
    app.include_router(router)
    # include before the static "/" mount, which would otherwise shadow them.
    for extra_router in extra_routers:
        app.include_router(extra_router)

    dist_dir = resolved_settings.frontend_dist_dir
    if dist_dir is not None and dist_dir.is_dir():
        app.mount(
            "/",
            staticfiles.StaticFiles(directory=str(dist_dir), html=True),
            name="frontend",
        )
    return app


def get_app() -> fastapi.FastAPI:
    """uvicorn --factory entry point loading settings from the environment.

    Returns:
        configured FastAPI application instance.
    """
    return create_app()
