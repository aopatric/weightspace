# Frontend

Component doc for `frontend/` and FastAPI's static asset mount (`FRONTEND_DIST_DIR`).

## Purpose
Deliver the playable browser puzzle UI (ported from the frozen prototype) in Vite + strict plain TypeScript, sharing an exact integer forward-pass mirror with the Python backend (`shared/levels.json` and `shared/engine-test-vectors.json`) and talking to the real `/api/*` endpoints for GitHub OAuth, server-owned clocks, scoring, and paginated leaderboards.

## Architecture
- **Exact integer mirror (`src/engine.ts`, `src/levels.ts`):** all weights and biases are stored and edited in integer units `[-20, 20]` (1 unit = `0.05`). Forward passes, margins, and integer half-up margin bonuses match `backend/src/weightspace/engine.py` bit-for-bit, verified by Vitest against all 9 shared vectors in `shared/engine-test-vectors.json`.
- **Typed API client (`src/api.ts`):** wraps `/api/me`, `/api/auth/logout`, `DELETE /api/me`, `/api/levels/{id}/start`, `/api/runs/{id}/submit`, `/api/runs/abandon`, and `/api/levels/{id}/leaderboard` with `credentials: 'same-origin'` and structured `ApiError` handling.
- **Modular UI (`src/ui/` + `src/main.ts`):**
  - `src/ui/network.ts`: interactive SVG network with collision-avoiding label placement, knob-drag and arrow-key editing, hover/pin flow contributions, hidden-node ReLU mini-glyphs, and dead-neuron detection.
  - `src/ui/plot.ts`: 1D curve, 2D color map with zero-crossing contour, and rotatable 3D cube with sliced volume shading, marching-tetrahedra zero surface, 3D orientation widget, hover tooltips, and click-to-pin.
  - `src/ui/leaderboard.ts`: real paginated leaderboard (10 per page) with "you" highlighting, "Jump to my score" (`my_rank`), and section/level filtering.
  - `src/ui/format.ts`: number, timer, timestamp, HTML escaping, and `pickSplashLabel()` (`Rank #1! → Top 10! → Top 50! → Top 100! → High score!`) helpers.
  - `src/main.ts`: state machine coordinating auth, server-owned runs, guest practice mode, per-user solved checkmarks and personal bests, shareable `#<level-id>` URL hashes, `Escape`/click-outside overlay dismissal, `beforeunload` guard, two-click mid-run weight reset, dark mode, HELP, and full-screen level select.
- **Demo build switch (`__DEMO_BUILD__`):** `vite.config.ts` defines `__DEMO_BUILD__` as `mode === 'demo'` (declared in `src/globals.d.ts`), a build-time flag rather than an env read. Only inside `if (__DEMO_BUILD__)` does `main.ts` dynamically import `src/ui/demo.ts` (the demo panel), which uses `src/demo-api.ts` (typed `/api/demo` calls with JSON content type and `X-Demo-Request: 1`). `npm run build` drops both modules; `npm run build:demo` / `dev:demo` include them, and the panel still renders only after `GET /api/demo/status` returns 200 with `enabled: true`. See `docs/staging.md`.
- **Single-origin serving:** FastAPI mounts `frontend/dist` at `/` after the `/api` router whenever `FRONTEND_DIST_DIR` (default `frontend/dist`) exists, so production (Render) and local full-stack testing serve the UI and API from the same origin (`http://localhost:8000`) with zero CORS/cookie friction.

## Local playtesting workflows
- **Full-stack (recommended for OAuth + live DB testing):**
  ```bash
  npm --prefix frontend run build
  set -a && source .env && set +a
  uv --directory backend run uvicorn weightspace.api.app:get_app --factory --port 8000
  ```
  Open `http://localhost:8000`.
- **UI hot-reload dev mode (fast CSS/TS iteration):**
  Keep FastAPI running on `:8000`, and in a second terminal run `npm --prefix frontend run dev` (`http://localhost:5173`, which proxies `/api/*` to `:8000`). Against the local staging app with demo mode on, use `npm --prefix frontend run dev:demo` to get the demo panel.

## Verification
- `npm --prefix frontend run typecheck` (`tsc --noEmit`)
- `npm --prefix frontend run lint` (`eslint src tests`)
- `npm --prefix frontend run format:check` (`prettier --check`)
- `npm --prefix frontend run test` (`vitest run`, including all 9 Python/TS parity vectors and the demo client/panel tests)
- `npm --prefix frontend run build` (`vite build`; verify/CI also check `dist` has no `/api/demo`)
- `npm --prefix frontend run build:demo` (`vite build --mode demo`)
- `uv --directory backend run pytest -v` (includes static-mount verification)
