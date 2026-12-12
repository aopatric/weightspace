# Database

Component doc for `docker-compose.yml`, `infra/postgres/init-test-db.sql`, `backend/migrations/001_init.sql`, `backend/src/weightspace/db/`, and `backend/tests/test_db.py`.

## Purpose
Persist privacy-minimal GitHub OAuth accounts, hashed browser sessions, server-owned active run clocks, immutable scored run history, and a transactional per-level `best_runs` leaderboard in PostgreSQL using raw parameterized SQL via `psycopg` v3 and forward-only plain SQL migrations.

## Schema (`backend/migrations/001_init.sql`)
Five application tables (plus `schema_migrations`, created automatically by `migrate.py`):

- **`users`**: `user_id` (`BIGINT GENERATED ALWAYS AS IDENTITY PK`), `github_id` (`BIGINT UNIQUE`), `display_name` (`TEXT`, 1–64 chars), `created_at` / `updated_at` (`TIMESTAMPTZ`).
- **`sessions`**: `token_hash` (`TEXT PK`, 64-char SHA-256 hex digest of the cookie token—raw tokens are never stored), `user_id` (`FK -> users ON DELETE CASCADE`), `created_at`, `expires_at` (`> created_at`). Indexed on `(user_id)` and `(expires_at)`.
- **`active_runs`**: `user_id` (`PK`, `FK -> users ON DELETE CASCADE`), `run_id` (`UUID UNIQUE DEFAULT GEN_RANDOM_UUID()`), `level_id`, `started_at`, `expires_at` (`> started_at`). Using `user_id` as the primary key enforces at most one active run per player; starting a new level atomically replaces any prior active run with a fresh `run_id`.
- **`runs`**: immutable history of every submitted run (`run_id UUID PK`, `user_id FK`, `level_id`, `score`, `rows_correct`, `total_rows`, `worst_margin_units`, `margin_bonus`, `seconds_left`, `weights_json JSONB`, `started_at`, `submitted_at`). Indexed on `(user_id, level_id, submitted_at DESC)`.
- **`best_runs`**: one best entry per `(level_id, user_id)` (`PK`), referencing `runs.run_id` (`ON DELETE CASCADE`). Indexed on `(level_id, score DESC, submitted_at ASC, user_id ASC)` for fast paginated leaderboard reads and rank lookups.

## Transaction invariants
- **Migrations (`db/migrate.py`):** scans `backend/migrations/*.sql` in sorted filename order. Each unapplied migration runs in a single transaction along with its `INSERT INTO schema_migrations (filename)`. Re-running is a no-op.
- **Run submission (`queries.complete_run`):** executes three statements inside one `with conn.transaction():` block:
  1. `DELETE FROM active_runs WHERE run_id = %s AND user_id = %s RETURNING level_id, started_at` (raises `ActiveRunNotFoundError` if already submitted, abandoned, or owned by another user—preventing double submits).
  2. `INSERT INTO runs (...)` with the official `engine.EvalResult` and `JSONB` weights payload.
  3. `INSERT INTO best_runs (...) ON CONFLICT (level_id, user_id) DO UPDATE ... WHERE EXCLUDED.score > best_runs.score` (strict `>` keeps the earlier `submitted_at` on ties, so `runs` and `best_runs` never drift out of sync).
- **Account deletion (`queries.delete_user`):** deletes the `users` row and cascades to `sessions`, `active_runs`, `runs`, and `best_runs`.

## Local development & migrations
1. Set `POSTGRES_PASSWORD=<password>` in the gitignored root `.env` (compose refuses to start without it; an existing `weightspace_pgdata` volume keeps the password it was created with), then start local Postgres 17 (creates both `weightspace` dev DB and `weightspace_test` test DB, backed by the named Docker volume `weightspace_pgdata`):
   ```bash
   docker compose up -d postgres
   ```
2. Copy `.env.example` to `.env` (or export `DATABASE_URL`), using the `<password>` from your root `.env`:
   ```bash
   export DATABASE_URL=postgresql://weightspace:<password>@127.0.0.1:5432/weightspace
   ```
3. Apply pending migrations:
   ```bash
   uv --directory backend run python -m weightspace.db.migrate
   ```
4. Open an interactive `psql` shell inside the container when needed:
   ```bash
   docker compose exec postgres psql -U weightspace -d weightspace
   ```

## Files
- `docker-compose.yml`: local Postgres 17 service with named volume and healthcheck.
- `infra/postgres/init-test-db.sql`: creates `weightspace_test` on first container startup.
- `.env.example`: template for `DATABASE_URL` and `TEST_DATABASE_URL`.
- `backend/.sqlfluff`: `sqlfluff` linter config (`dialect = postgres`, 80-char lines, uppercase keywords, lowercase identifiers).
- `backend/migrations/001_init.sql`: initial 5-table schema, constraints, and indexes.
- `backend/src/weightspace/db/connection.py`: `get_database_url` and `create_pool` (`psycopg_pool.ConnectionPool`).
- `backend/src/weightspace/db/migrate.py`: forward-only SQL migration runner (`apply_migrations`, CLI entry point).
- `backend/src/weightspace/db/queries.py`: typed dataclasses (`User`, `ActiveRun`, `Run`, `LeaderboardEntry`, `LeaderboardPage`) and raw parameterized SQL functions for users, sessions, run lifecycle, personal bests/solved levels, and leaderboards.
- `backend/tests/test_db.py`: unit tests + real Postgres integration tests against `weightspace_test`.

## Verification
- `uv --directory backend run ruff check src tests`
- `uv --directory backend run sqlfluff lint --config .sqlfluff migrations ../infra/postgres`
- `uv --directory backend run pytest` (runs unit tests always, plus 8 Postgres integration tests when `TEST_DATABASE_URL` is reachable)
