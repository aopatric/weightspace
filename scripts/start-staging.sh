#!/usr/bin/env bash
#
# staging container entrypoint: refuses any non-local database, applies
# pending SQL migrations, then starts uvicorn with the demo app factory.

set -euo pipefail

#######################################
# checks locality, runs database migrations and execs the ASGI server as PID 1.
# the locality guard runs before migrate whether or not DEMO_MODE is on.
# Globals:
#   DATABASE_URL
#   DEMO_MODE
#   PORT
# Arguments:
#   None
#######################################

main() {
  local port="${PORT:-8000}"

  if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "start-staging: DATABASE_URL is not set (see .env.staging.example)" >&2
    exit 1
  fi

  python -m weightspace_demo.guard
  python -m weightspace.db.migrate
  exec uvicorn weightspace_demo.app:get_app \
    --factory \
    --host 0.0.0.0 \
    --port "${port}" \
    --proxy-headers \
    --forwarded-allow-ips="*"
}

main "$@"
