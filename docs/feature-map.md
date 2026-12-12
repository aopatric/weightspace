# Feature Map

Concise map of the repo so workers find the right module without scanning it.

## Paths
- `shared/` — source of truth for game data: `levels.json` (43 static levels) and `engine-test-vectors.json` (cross-language engine parity vectors). See `docs/engine.md`.
- `backend/src/weightspace/engine.py` — exact `int64` NumPy forward pass and scoring (margin bonus).
- `backend/src/weightspace/levels.py` — loads and validates `shared/levels.json`.
- `backend/src/weightspace/api/` — FastAPI app (`app.py` factory `get_app`), GitHub OAuth + session cookies (`auth.py`), env config (`config.py`), request/response models (`schemas.py`), rate limiting (`ratelimit.py`), `/api/metrics` (`metrics.py`). See `docs/server.md`.
- `backend/src/weightspace/db/` — psycopg v3 connection pool (`connection.py`), raw parameterized SQL (`queries.py`), forward-only migration runner (`migrate.py`). See `docs/database.md`.
- `backend/migrations/` — numbered forward-only SQL migrations.
- `backend/tests/` — pytest: engine, levels, API, DB (API/DB tests need Postgres from `docker compose up -d`).
- `frontend/src/engine.ts` — bit-for-bit TypeScript mirror of the backend engine.
- `frontend/src/levels.ts` — typed loader for `shared/levels.json`.
- `frontend/src/api.ts` — typed client for the backend API.
- `frontend/src/main.ts` — app shell, routing and state; `frontend/src/ui/` holds the SVG network editor (`network.ts`), decision-boundary plots (`plot.ts`), leaderboard (`leaderboard.ts`) and formatting helpers (`format.ts`). See `docs/frontend.md`.
- `frontend/tests/` — vitest: engine parity, API client, formatting.
- `infra/postgres/` — local Postgres init (creates the test database).
- `Dockerfile`, `docker-compose.yml`, `scripts/start.sh` — container build, local Postgres, production entrypoint. See `docs/deploy.md`.
- `scripts/verify.*` — hand-maintained verifier: `verify.toml` lists the checks, `verify.sh` runs them; keep the two in sync and mirror `.github/workflows/ci.yml`.
