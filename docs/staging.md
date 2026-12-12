# Local staging & tests

Component doc for `backend/tests/conftest.py`, `backend/tests/dbsafety.py`, `backend/demo/weightspace_demo/`, the `staging` Dockerfile target, `scripts/start-staging.sh`, the compose `staging` profile, `.env.staging.example`, and the frontend demo build (`frontend/src/demo-api.ts`, `frontend/src/ui/demo.ts`).

Everything here is local-only. `staging` is never deployed; production is built from `main` with the default Docker target (see `docs/deploy.md`).

## Running tests
DB-backed tests need no Docker and no network. For each pytest session `conftest.py` starts a throwaway Postgres cluster on a private unix socket and removes it afterwards:

```bash
cd backend && uv run pytest
```

- **Requirements:** PostgreSQL 17 server binaries (`initdb`, `pg_ctl`, `postgres`; Debian/Ubuntu: `sudo apt install postgresql-17`). They are found via `$PG_BIN`, else `pg_config --bindir`, else `/usr/lib/postgresql/17/bin`. Refuses to run as root.
- **Throwaway cluster:** fresh `0700` temp dir under `$TMPDIR` (socket path must be under 100 bytes), `listen_addresses=''`, `fsync=off`, trust auth for the OS user only, database `weightspace_test`. Stopped (`-m immediate`) and deleted at session end, also on failure or interrupt. One dir per session, so parallel worktrees don't collide.
- **`TEST_DATABASE_URL` override:** when set (CI uses this for its service container) the throwaway cluster is skipped and that database is used instead. Example: `TEST_DATABASE_URL=postgresql://<user>@127.0.0.1:5432/weightspace_test`.
- **Safety (`dbsafety.py`):** every fixture connection passes `check_url` before connecting and `check_connection` after. Rules:
  - none of `PGHOST`, `PGHOSTADDR`, `PGSERVICE`, `PGSERVICEFILE`, `PGDATABASE` set; no `service`/`hostaddr` keys;
  - exactly one explicit host: an absolute socket dir, `localhost`, `127.0.0.1` or `::1` (remote hosts get a "remote database" refusal);
  - `dbname` ends in `_test`, confirmed after connecting via `current_database()`, and `inet_server_addr()` is NULL (socket), loopback, or in Docker's bridge range `172.16.0.0/12` (a published container port such as CI's service or the compose `postgres` service is reached via `127.0.0.1` but reports its bridge address). Other private ranges are rejected.
  - `DATABASE_URL` is unset for the session, so the app under test only sees the approved URL.
  - Refusals name the rule, host and database name only, never the URL or password.
- With neither binaries nor `TEST_DATABASE_URL`, the DB fixtures **error** with install instructions; they never skip.
- Shared fixtures: `test_db_conninfo` (session, migrated), `clean_db` (truncates every table), `db_conn` (open checked connection).

## Local staging run
1. Root `.env` must set `POSTGRES_PASSWORD=<any value>` for **every** compose command, the staging profile included: compose interpolates the whole file, and the dev `postgres` service requires it.
2. Copy `.env.staging.example` to `.env.staging` (gitignored) and replace every `<...>` placeholder: staging DB user/password (also used in its `DATABASE_URL`, host `postgres-staging`, DB `weightspace_staging`) and your **dev** GitHub OAuth app.
3. Dev OAuth app: create one on GitHub with callback `http://localhost:8000/api/auth/github/callback`. Never use the production app's credentials.
4. Start it with one command:
   ```bash
   scripts/launch-staging.sh           # check config, build, start, verify
   scripts/launch-staging.sh --check   # re-run the checks on a running stack
   scripts/launch-staging.sh --logs    # follow app logs
   scripts/launch-staging.sh --down    # stop (keeps the staging DB volume)
   ```
   The checks confirm that this container answers on `:8000`, that `DEMO_MODE`
   reaches it, that the demo routes and the demo build are served, and that the
   OAuth `redirect_uri` is `http://localhost:8000/api/auth/github/callback`.
   Secret values are never printed. Underneath it is
   `docker compose --profile staging up --build -d`. Open `http://localhost:8000`
   (published on `127.0.0.1` only).

Services: `postgres-staging` (own volume `weightspace_staging_pgdata`, no published port, `pg_isready` healthcheck) and `app-staging` (Dockerfile target `staging`, starts once the DB is healthy). The dev `postgres` service and its data are untouched. Both `env_file`s are optional, so other compose commands work without `.env.staging`; `start-staging.sh` fails fast if `DATABASE_URL` is missing.

`scripts/start-staging.sh` runs `python -m weightspace_demo.guard`, then `python -m weightspace.db.migrate`, then uvicorn with `weightspace_demo.app:get_app`. A failing guard stops the container before any migration.

## Demo mode
`DEMO_MODE` (strict): unset, empty, `0`, `false` → off; `1`, `true` → on; anything else → refuse to start. With demo mode off the staging image serves exactly the production app and `/api/demo/*` is 404.

### Startup guard (`weightspace_demo.guard`)
- **Always**, demo mode or not: DB host is loopback, a unix socket or `postgres-staging`; DB name ends in `_staging` or `_test`; a direct connection before `create_app` confirms `current_database()`. This keeps a staging image from ever migrating a remote database.
- **Demo mode only:** `SESSION_COOKIE_SECURE` is false and the `APP_BASE_URL` host is `localhost` or `127.0.0.1`.
- Refusals carry rule, host and DB name only.

### API (`/api/demo`, demo mode only)
| Route | Body | Response |
|---|---|---|
| `GET /status` | — | `{"enabled": true}` |
| `POST /users` | `{"count": 1..50}` | `{"created": n, "users": [{"user_id", "display_name"}]}` |
| `POST /scores` | `{"runs": 1..500}` | `{"created": n, "solved": n}`; 409 if no demo users exist |
| `POST /reset` | `{}` | `{"deleted": n}` |

Request guards on every demo route:
- **Host check:** the `Host` hostname (port ignored) must be `localhost` or `127.0.0.1`, else 403. Blocks DNS-rebinding pages.
- **CSRF (POSTs):** `Content-Type: application/json` (else 415) and `X-Demo-Request: 1` (else 403). A cross-site page can't send these without a CORS preflight, and the app has no CORS middleware.
- Extra or out-of-range fields → 422; the usual body limit and `/api` rate limit apply.
- **Write-time check:** each write re-checks `current_database()` in its own transaction (503 if it isn't `_staging`/`_test`).

### Demo data
- Demo users get negative `github_id`s and display names `demo-<n>`. They have no sessions and can't log in; login stays real GitHub OAuth.
- Scores are real: random weights in a static level's shape, scored with `engine.evaluate`, written through `queries.start_run` → `complete_run`, so leaderboards and best runs stay consistent.
- Reset runs `DELETE FROM users WHERE github_id < 0` (cascading to their sessions, runs and best runs). Real users are never touched, even ones named `demo-*`.

## Frontend demo build
- `vite.config.ts` defines `__DEMO_BUILD__` as `mode === 'demo'` (declared in `src/globals.d.ts`). It is a build flag, not an env read.
- `npm run build:demo` / `npm run dev:demo` build or serve with `--mode demo`; `npm run build` stays the production build and drops the demo code entirely.
- Two gates: the panel code exists only in a demo build (`main.ts` dynamically imports `./ui/demo` inside `if (__DEMO_BUILD__)`), and it renders only after `GET /api/demo/status` returns 200 with `enabled: true`.
- `src/demo-api.ts` holds the typed demo calls (JSON content type + `X-Demo-Request: 1`); `src/ui/demo.ts` renders the panel with element APIs, never `innerHTML` with server data.

## CI, verify and gitleaks
Applied via the human-applied `.dev-harness/local-staging-ci.patch`:
- **Backend job:** Postgres service with `POSTGRES_HOST_AUTH_METHOD: trust` and a password-free `TEST_DATABASE_URL`; ruff over `src tests demo`.
- **Frontend job / verify build check:** `npm run build && ! grep -rqF /api/demo dist`.
- **Docker job:** shellcheck both start scripts; the default-target image must have no `/app/backend/tests`, no `/app/backend/demo`, no importable `weightspace_demo` or `pytest`, and no `/api/demo` in `frontend/dist`; the `staging` target must build.
- **Secrets:** CI's `secrets` job runs a pinned, checksum-verified gitleaks 8.18.x `detect` over full history. Verify's `gitleaks` check runs `detect` + `protect` (history and uncommitted changes), never a raw folder scan (`.venv` false positives, real `.env`).
- `backend/tests/test_no_committed_db_credentials.py` scans tracked files for Postgres URLs, key=value conninfo passwords and `POSTGRES_PASSWORD` literals; only `<...>`, `${...}` or elided `...` passwords and local/compose hosts pass.
