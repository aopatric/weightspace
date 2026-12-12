# Feature Map

Concise map of the repo so workers find the right module without scanning it.

## Paths
- `shared/` — source of truth for game data: `levels.json` (43 static levels) and `engine-test-vectors.json` (cross-language engine parity vectors). See `docs/engine.md`.
- `backend/src/weightspace/engine.py` — exact `int64` NumPy forward pass and scoring (margin bonus).
- `backend/src/weightspace/levels.py` — loads and validates `shared/levels.json`.
- `backend/src/weightspace/api/` — FastAPI app (`app.py` factory `get_app`), GitHub OAuth + session cookies (`auth.py`), env config (`config.py`), request/response models (`schemas.py`), rate limiting (`ratelimit.py`), `/api/metrics` (`metrics.py`). See `docs/server.md`.
- `backend/src/weightspace/db/` — psycopg v3 connection pool (`connection.py`), raw parameterized SQL (`queries.py`), forward-only migration runner (`migrate.py`). See `docs/database.md`.
- `backend/migrations/` — numbered forward-only SQL migrations.
- `backend/tests/` — pytest: engine, levels, API, DB, auth contract (`test_auth_contract.py`), credentials scan (`test_no_committed_db_credentials.py`). `conftest.py` starts a throwaway Postgres per session (or uses `TEST_DATABASE_URL`); `dbsafety.py` is the single gate allowing only local `*_test` DBs. `tests/demo/` covers the demo package. See `docs/staging.md`.
- `backend/demo/weightspace_demo/` — staging-only demo package, outside `backend/src` so production never ships it: startup locality guard and strict `DEMO_MODE` parser (`guard.py`), Host/CSRF-checked `/api/demo` routes and seeding (`router.py`), uvicorn factory (`app.py`). See `docs/staging.md`.
- `frontend/src/engine.ts` — bit-for-bit TypeScript mirror of the backend engine.
- `frontend/src/levels.ts` — typed loader for `shared/levels.json`.
- `frontend/src/api.ts` — typed client for the backend API.
- `frontend/src/main.ts` — app shell, routing and state; `frontend/src/ui/` holds the SVG network editor (`network.ts`), decision-boundary plots (`plot.ts`), leaderboard (`leaderboard.ts`) and formatting helpers (`format.ts`). See `docs/frontend.md`.
- `frontend/src/demo-api.ts`, `frontend/src/ui/demo.ts`, `frontend/src/globals.d.ts` — demo client and panel, compiled in only when `__DEMO_BUILD__` is true (`npm run build:demo`). See `docs/staging.md`.
- `frontend/tests/` — vitest: engine parity, API client, formatting, demo client/panel.
- `infra/postgres/` — local dev Postgres init (creates the test database in the compose volume).
- `Dockerfile`, `docker-compose.yml`, `scripts/start.sh` — container build (production `runtime` is the last, default target), local Postgres, production entrypoint. See `docs/deploy.md`.
- `scripts/start-staging.sh`, compose profile `staging`, `.env.staging.example` — local staging image entrypoint (locality guard, migrate, demo app factory). See `docs/staging.md`.
- `docs/staging.md` — running tests, local staging run, demo mode and its guards, demo build switch, CI/gitleaks.
- `scripts/verify.*` — hand-maintained verifier: `verify.toml` lists the checks, `verify.sh` runs them; keep the two in sync and mirror `.github/workflows/ci.yml`.
