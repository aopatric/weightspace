# Agent Guide

- Read `docs/feature-map.md` to locate code before searching the repo.
- Verify: run `./scripts/verify.sh --scope <paths> --compact` after each edit
  and `./scripts/verify.sh --full` before handoff. Full verify needs Postgres
  (`docker compose up -d postgres`); where it is unreachable, report the
  skipped DB tests and leave the full run to the human.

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
