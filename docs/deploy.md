# Deployment

Component doc for `Dockerfile`, `.dockerignore`, `scripts/start.sh`, and production hosting on Render + Neon + Cloudflare (`playweightspace.com`).

## Architecture
A single multi-stage Docker container serves both the FastAPI `/api/*` backend and the compiled `frontend/dist` static bundle on port `8000` (or Render's `$PORT`), connecting over TLS to Neon Postgres:

```text
Browser -> Cloudflare (HTTPS + DDoS/rate limits) -> Render Docker container -> Neon Postgres
```

## Container layout (`Dockerfile`)
Stage order matters: production (`runtime`) is the **last** stage, so a plain `docker build .` builds it. Render builds `main` with this default target. The `staging` target is local-only and never deployed (see `docs/staging.md`); BuildKit skips its extra stages for the default target.

1. **`frontend-builder` (`node:20-slim`):** installs `frontend/package-lock.json` via `npm ci` and builds `/app/frontend/dist` with Vite (`npm run build`).
2. **`frontend-builder-demo` (staging only):** rebuilds the bundle with `npm run build:demo`.
3. **`backend-builder` (`python:3.12-slim-bookworm` + `ghcr.io/astral-sh/uv:0.12.13`):** installs locked runtime dependencies (`uv sync --frozen --no-dev`) into `/app/backend/.venv`.
4. **`runtime-base` (`python:3.12-slim-bookworm`):** copies only `.venv`, `backend/src`, `backend/migrations`, `shared`, and `scripts/start.sh`; creates non-root user `app`.
5. **`staging` (local only, `--target staging`):** `runtime-base` plus `backend/demo` (on `PYTHONPATH`), the demo `dist`, and `scripts/start-staging.sh` as entrypoint.
6. **`runtime` (default, production):** `runtime-base` plus the normal `frontend/dist`; drops privileges to `app`. No tests, demo code or dev dependencies.
7. **Entrypoint (`scripts/start.sh`):** runs `python -m weightspace.db.migrate` to apply any pending SQL migrations idempotently, then `exec`s `uvicorn` as PID 1 with `--proxy-headers --forwarded-allow-ips="*"`.

## Required production environment variables (Render)
| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon Postgres connection string (`postgresql://...?sslmode=require`) |
| `GITHUB_CLIENT_ID` | Production GitHub OAuth App Client ID |
| `GITHUB_CLIENT_SECRET` | Production GitHub OAuth App Client Secret |
| `APP_BASE_URL` | `https://playweightspace.com` |
| `SESSION_COOKIE_SECURE` | `true` |
| `METRICS_TOKEN` | Random bearer secret for `GET /api/metrics` (optional; leave blank to disable) |

## Verification
- CI runs `shellcheck scripts/start.sh`, `hadolint Dockerfile`, and `docker build --tag weightspace:ci .` on every push/PR to `main` or `staging`.
- CI also shellchecks `scripts/start-staging.sh`, checks the default-target image has no tests, demo code, `pytest` or `/api/demo` in its bundle, and builds `--target staging`.
- Local container build check: `sudo docker build --tag weightspace:local .`
- Local compose: every `docker compose` command needs `POSTGRES_PASSWORD=<any value>` in the gitignored root `.env` (compose interpolates the whole file); an existing dev volume keeps its original password, so reuse that value. Local staging: `scripts/launch-staging.sh` (see `docs/staging.md`).
