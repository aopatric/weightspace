#!/usr/bin/env bash
#
# container entrypoint: applies pending SQL migrations, then starts uvicorn.

set -euo pipefail

#######################################
# runs database migrations and execs the ASGI server as PID 1.
# Globals:
#   DATABASE_URL
#   PORT
# Arguments:
#   None
#######################################

main() {
  local port="${PORT:-8000}"

  python -m weightspace.db.migrate
  exec uvicorn weightspace.api.app:get_app \
    --factory \
    --host 0.0.0.0 \
    --port "${port}" \
    --proxy-headers \
    --forwarded-allow-ips="*"
}

main "$@"
