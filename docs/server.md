# Server API

Component doc for `backend/src/weightspace/api/` and `backend/tests/test_api.py`.

## Purpose
Expose a minimal, server-authoritative FastAPI HTTP API under `/api` that handles GitHub OAuth login and cookie sessions, the server-owned puzzle clock (`/start`, `/submit`, `/abandon`), authoritative scoring via `engine.evaluate()`, paginated leaderboards, and basic v0.1 request/p95 scoring latency monitoring.

## Endpoints

| Method | Path | Auth | Behavior |
|---|---|---|---|
| `GET` | `/api/health` | Public | Pure in-process liveness check returning `{"status": "ok"}` (no DB query, so Render health checks let Neon auto-suspend). |
| `GET` | `/api/metrics` | Bearer (`METRICS_TOKEN`) | Verifies Postgres connectivity (`SELECT 1`) and returns `{"db": "ok", "scoring_latency_ms": ...}`. Disabled (`404`) when `METRICS_TOKEN` is unset; returns `401` on invalid/missing bearer token. |
| `GET` | `/api/auth/github` | Public | Sets a short-lived `HttpOnly` CSRF `ws_oauth_state` cookie and redirects (`302`) to GitHub's authorize page. |
| `GET` | `/api/auth/github/callback` | Public | Verifies `state` in constant time, exchanges `code` server-to-server for GitHub's `id` and `login` (discarding the GitHub access token), upserts `users`, stores the SHA-256 session hash in `sessions`, sets `HttpOnly; SameSite=Lax` `ws_session`, and redirects to `/`. |
| `GET` | `/api/me` | Public | Returns `{"user": {"user_id", "display_name", "solved_level_ids", "best_scores"}}` or `{"user": null}` for guests. |
| `POST` | `/api/auth/logout` | Public | Deletes the current session hash from `sessions` and clears `ws_session`. |
| `DELETE` | `/api/me` | Required (`401`) | Deletes the user account (cascading sessions, active runs, runs, and `best_runs`) and clears `ws_session`. |
| `GET` | `/api/levels` | Public | Returns all 43 static level definitions from `levels.load_levels()`. |
| `POST` | `/api/levels/{level_id}/start` | Required (`401`) | Replaces any prior active run for the user (`queries.start_run`) and returns `run_id`, `started_at`, `expires_at`, and `time_limit`. |
| `POST` | `/api/runs/{run_id}/submit` | Required (`401`) | Verifies active run ownership and timer (`SUBMIT_GRACE_SECONDS`, default `1s`), scores with `engine.evaluate()`, commits atomically via `queries.complete_run()`, records scoring latency, and returns the score breakdown plus `my_rank`, `prev_rank`, and `prev_best_score`. |
| `POST` | `/api/runs/abandon` | Required (`401`) | Deletes the user's active run without recording a score. |
| `GET` | `/api/levels/{level_id}/leaderboard` | Public | Returns paginated `best_runs` entries (`limit` 1–100, `offset` >= 0), `total_players`, and `my_rank` (when signed in). |

## Timer & grace-window rules
- `remaining = (active_run.expires_at - now).total_seconds()`.
- `remaining >= 0`: accepted with `seconds_left = min(time_limit, floor(remaining))`.
- `-SUBMIT_GRACE_SECONDS <= remaining < 0`: accepted with `seconds_left = 0` (absorbs minor network latency without allowing post-expiry stalling).
- `remaining < -SUBMIT_GRACE_SECONDS`: rejected with `409 Conflict` (`"Run has expired."`) and the stale `active_runs` row is removed.
- Invalid weights/biases return `422 Unprocessable Content` without consuming the active run.

## Security & abuse controls
- `/docs`, `/redoc`, and `/openapi.json` are disabled.
- Every response includes `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and a strict `Content-Security-Policy`.
- Request bodies larger than 16 KB return `413 Content Too Large`.
- In-memory sliding-window rate limits (`ratelimit.py`): 120 req/min per IP on `/api/*` (exempting `/api/health`), and 30 req/min per signed-in user on `/start` and `/submit`.
- Expired `sessions` rows are purged automatically during GitHub OAuth login.

## Running locally
Start `docker compose up -d postgres` first (needs `POSTGRES_PASSWORD` in the gitignored root `.env`); `<password>` below is that value.
```bash
export DATABASE_URL=postgresql://weightspace:<password>@127.0.0.1:5432/weightspace
export GITHUB_CLIENT_ID=...
export GITHUB_CLIENT_SECRET=...
uv --directory backend run uvicorn weightspace.api.app:get_app --factory --reload --port 8000
```

## Files
- `backend/src/weightspace/api/config.py`: `Settings` dataclass loaded from environment variables (including `SUBMIT_GRACE_SECONDS`, default `1`).
- `backend/src/weightspace/api/auth.py`: GitHub OAuth URL builder, constant-time `state` check, and server-to-server code exchange via `httpx2`.
- `backend/src/weightspace/api/metrics.py`: thread-safe `LatencyTracker` ring buffer (last 1,000 scoring calls) reporting `p50_ms` and `p95_ms`.
- `backend/src/weightspace/api/schemas.py`: Pydantic request/response models.
- `backend/src/weightspace/api/app.py`: `create_app()` factory (injectable `settings`, `http_client`, and `clock` for deterministic tests), lifespan pool management, request logging middleware, and route handlers.
- `backend/tests/test_api.py`: unit tests + FastAPI `TestClient` integration tests against `weightspace_test` with mocked GitHub HTTP responses.

## Verification
- `uv --directory backend run ruff check src tests`
- `uv --directory backend run sqlfluff lint --config .sqlfluff migrations ../infra/postgres`
- `uv --directory backend run pytest -v` (68 tests total across levels, engine, database, and API)
