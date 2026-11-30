# weightspace

a puzzle game built around manually tweaking neural network weights to achieve high scores on a variety of classical and unique machine learning tasks.

live at [playweightspace.com](https://playweightspace.com) · built by [Angel Patricio](mailto:aopatric@alum.mit.edu)

## stack
- **engine & API:** Python 3.12, NumPy (`int64` exact integer arithmetic), FastAPI, `uv`
- **database:** PostgreSQL 17, raw parameterized SQL via `psycopg` v3, forward-only SQL migrations
- **frontend:** Vite + strict plain TypeScript with a bit-for-bit integer engine mirror, SVG network editor, and 1D/2D/3D decision-boundary plots
- **auth & deploy:** GitHub OAuth (`HttpOnly` hashed session cookies), multi-stage Docker container on Render + Neon Postgres + Cloudflare, GitHub Actions CI

## local development
```bash
# 1. start local postgres (creates dev + test databases)
docker compose up -d --wait

# 2. configure environment variables (copy .env.example -> .env and add local GitHub OAuth credentials)
cp .env.example .env

# 3. apply migrations, build frontend, and run the server
set -a && source .env && set +a
uv --directory backend run python -m weightspace.db.migrate
npm --prefix frontend run build
uv --directory backend run uvicorn weightspace.api.app:get_app --factory --port 8000
```

## docs
- [docs/engine.md](docs/engine.md) — exact integer forward pass, margin bonus, and 43 static levels
- [docs/database.md](docs/database.md) — 5-table Postgres schema, migrations, and transactional submit invariants
- [docs/server.md](docs/server.md) — FastAPI endpoints, GitHub OAuth, 1s grace window, and `/api/metrics`
- [docs/frontend.md](docs/frontend.md) — TypeScript mirror, UI modules, and playtesting workflows
- [docs/deploy.md](docs/deploy.md) — multi-stage Dockerfile, entrypoint, and production environment variables
