# syntax=docker/dockerfile:1
#
# stage order matters: production (`runtime`) stays the LAST stage, so a plain
# `docker build .` (Render) builds it. `docker build --target staging .` builds
# the local-only staging image; BuildKit skips the demo stages for the default
# target.

# stage 1: build the static Vite + TypeScript frontend bundle.
FROM node:20-slim AS frontend-builder

WORKDIR /app/frontend
COPY shared /app/shared
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

# stage 1b (staging only): rebuild the bundle with the demo panel compiled in.
FROM frontend-builder AS frontend-builder-demo
RUN npm run build:demo

# stage 2: install locked runtime Python dependencies with uv.
FROM python:3.12-slim-bookworm AS backend-builder
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /uvx /bin/

WORKDIR /app/backend
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
COPY backend/src ./src
RUN uv sync --frozen --no-dev

# stage 3: shared non-root runtime base (no frontend bundle, no demo code).
FROM python:3.12-slim-bookworm AS runtime-base

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:${PATH}" \
    FRONTEND_DIST_DIR="/app/frontend/dist"

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --no-create-home app

COPY --from=backend-builder /app/backend/.venv /app/backend/.venv
COPY backend/src /app/backend/src
COPY backend/migrations /app/backend/migrations
COPY shared /app/shared
COPY scripts/start.sh /app/scripts/start.sh

# stage 4 (local only): staging image with the demo package and demo bundle.
# start-staging.sh refuses any non-local database before migrating.
FROM runtime-base AS staging

ENV PYTHONPATH="/app/backend/demo"

COPY backend/demo /app/backend/demo
COPY --from=frontend-builder-demo /app/frontend/dist /app/frontend/dist
COPY scripts/start-staging.sh /app/scripts/start-staging.sh

RUN chmod 0755 /app/scripts/start.sh /app/scripts/start-staging.sh \
    && chown -R app:app /app

USER app
EXPOSE 8000

CMD ["/app/scripts/start-staging.sh"]

# stage 5 (default, production): FastAPI + static frontend, nothing else.
FROM runtime-base AS runtime

COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

RUN chmod 0755 /app/scripts/start.sh \
    && chown -R app:app /app

USER app
EXPOSE 8000

CMD ["/app/scripts/start.sh"]
