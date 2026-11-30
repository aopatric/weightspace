# Deployment

Component doc for `Dockerfile`, `.dockerignore`, `scripts/start.sh`, and production hosting on Render + Neon + Cloudflare (`playweightspace.com`).

## Architecture
A single multi-stage Docker container serves both the FastAPI `/api/*` backend and the compiled `frontend/dist` static bundle on port `8000` (or Render's `$PORT`), connecting over TLS to Neon Postgres:

```text
Browser -> Cloudflare (HTTPS + DDoS/rate limits) -> Render Docker container -> Neon Postgres
```

## Container layout (`Dockerfile`)
1. **`frontend-builder` (`node:20-slim`):** installs `frontend/package-lock.json` via `npm ci` and builds `/app/frontend/dist` with Vite.
2. **`backend-builder` (`python:3.12-slim-bookworm` + `ghcr.io/astral-sh/uv:0.12.13`):** installs locked runtime dependencies (`uv sync --frozen --no-dev`) into `/app/backend/.venv`.
3. **`runtime` (`python:3.12-slim-bookworm`):** copies only `.venv`, `backend/src`, `backend/migrations`, `shared`, `frontend/dist`, and `scripts/start.sh`; drops privileges to non-root user `app`.
4. **Entrypoint (`scripts/start.sh`):** runs `python -m weightspace.db.migrate` to apply any pending SQL migrations idempotently, then `exec`s `uvicorn` as PID 1 with `--proxy-headers --forwarded-allow-ips="*"`.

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
- CI runs `shellcheck scripts/start.sh`, `hadolint Dockerfile`, and `docker build --tag weightspace:ci .` on every push/PR to `main`.
- Local container build check: `sudo docker build --tag weightspace:local .`
