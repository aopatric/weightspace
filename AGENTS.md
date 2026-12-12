# Agent Guide

- Read `docs/feature-map.md` to locate code before searching the repo.
- Verify: run `./scripts/verify.sh --scope <paths> --compact` after each edit
  and `./scripts/verify.sh --full` before handoff. DB tests start their own
  throwaway Postgres (no Docker); they need PostgreSQL 17 server binaries
  (`$PG_BIN` or `pg_config`). If those are missing or the cluster can't
  start, report it; never add a skip. See `docs/staging.md`.

## Branches
- `staging` is the base: branch off it and open draft PRs into it.
- `main` deploys to production. Only the human changes it, by promoting
  `staging`; never push, merge or open a PR against it.

## Safety
- Tests and local runs use only local Postgres databases named `*_test` (or
  the dev compose DB). Never point any database URL at Neon or another
  remote host.
- Commit no credentials of any kind, local dev and CI passwords included.
  Real values live in gitignored `.env` files or the production host's
  environment; tests, fixtures and docs use obvious placeholders.
- The frontend bundle is public and reads no environment variables; config
  and secrets stay in the backend.
