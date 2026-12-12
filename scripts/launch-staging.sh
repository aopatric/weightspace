#!/usr/bin/env bash
#
# one command for the local staging stack (docker compose profile `staging`):
# checks config, builds and starts it, then verifies the demo panel and OAuth
# wiring and says what is wrong. never prints secret values.
#
# usage: scripts/launch-staging.sh          build, start, check
#        scripts/launch-staging.sh --check  check a running stack only
#        scripts/launch-staging.sh --logs   follow app logs
#        scripts/launch-staging.sh --down   stop (keeps the staging DB volume)

set -euo pipefail

readonly BASE_URL="http://localhost:8000"
readonly CALLBACK="${BASE_URL}/api/auth/github/callback"
readonly ENV_FILE=".env.staging"

ok() { printf '  ok    %s\n' "$*"; }
bad() { printf '  FAIL  %s\n' "$*"; FAILED=1; }
die() { echo "error: $*" >&2; exit 1; }
compose() { docker compose --profile staging "$@"; }
FAILED=0

cd "$(git rev-parse --show-toplevel)"

#######################################
# reads KEY from .env.staging without printing it.
# Arguments: key name. Outputs: the value (callers never echo it).
#######################################
env_value() {
  sed -n "s/^${1}=//p" "${ENV_FILE}" | tail -n 1 | sed -e 's/^"//' -e 's/"$//'
}

#######################################
# 1. config: files exist, required keys are filled in, values are local.
#######################################
preflight() {
  echo "==> config"
  command -v docker >/dev/null || die "docker is not installed"
  command -v curl >/dev/null || die "curl is not installed"
  docker info >/dev/null 2>&1 || die "docker daemon is not running"
  grep -qs '^POSTGRES_PASSWORD=.' .env \
    || die "root .env needs POSTGRES_PASSWORD (every docker compose command reads it)"
  [[ -f "${ENV_FILE}" ]] || die "missing ${ENV_FILE}; copy .env.staging.example and fill it in"

  local key
  for key in DEMO_MODE POSTGRES_USER POSTGRES_PASSWORD DATABASE_URL \
    GITHUB_CLIENT_ID GITHUB_CLIENT_SECRET APP_BASE_URL; do
    local value
    value="$(env_value "${key}")"
    if [[ -z "${value}" || "${value}" == *"<"* ]]; then
      bad "${key} is empty or still a <placeholder> in ${ENV_FILE}"
    fi
  done
  [[ "$(env_value DEMO_MODE)" =~ ^(1|true)$ ]] || bad "DEMO_MODE must be 1 or true for the demo panel"
  [[ "$(env_value APP_BASE_URL)" == "${BASE_URL}" ]] \
    || bad "APP_BASE_URL must be exactly ${BASE_URL} (OAuth builds its callback from it)"
  [[ "$(env_value SESSION_COOKIE_SECURE)" =~ ^(|0|false)$ ]] \
    || bad "SESSION_COOKIE_SECURE must be false over plain http"
  local db_url
  db_url="$(env_value DATABASE_URL)"
  [[ "${db_url}" == *"@postgres-staging:5432/weightspace_staging" ]] \
    || bad "DATABASE_URL must end with @postgres-staging:5432/weightspace_staging"
  # warn only: a password with special characters is percent-encoded in the URL.
  [[ "${db_url}" == *"$(env_value POSTGRES_USER):$(env_value POSTGRES_PASSWORD)@"* ]] \
    || echo "  warn  DATABASE_URL user/password differ from POSTGRES_USER/POSTGRES_PASSWORD (fine only if percent-encoded)"
  [[ "${FAILED}" == 0 ]] || die "fix ${ENV_FILE} first"
  ok "${ENV_FILE} looks complete (values not shown)"

  # something else on :8000 (e.g. a dev server) would answer instead.
  if curl -fsS -o /dev/null "${BASE_URL}/api/health" 2>/dev/null \
    && [[ -z "$(compose ps -q app-staging 2>/dev/null)" ]]; then
    die "something that is not app-staging already answers on ${BASE_URL}; stop it first"
  fi
}

#######################################
# 2. build and start, then wait for the app to be healthy.
#######################################
start() {
  echo "==> build and start"
  compose up --build -d
  local i
  for i in $(seq 1 60); do
    curl -fsS -o /dev/null "${BASE_URL}/api/health" 2>/dev/null && { ok "app is up"; return; }
    if [[ -z "$(compose ps -q --status running app-staging)" ]]; then
      compose logs --tail 40 app-staging
      die "app-staging exited (the staging guard refuses a non-local DB; see logs above)"
    fi
    sleep 1
    [[ "${i}" == 60 ]] && { compose logs --tail 40 app-staging; die "app not healthy after 60s"; }
  done
}

#######################################
# 3. checks: right server, demo on, demo bundle, OAuth wiring.
#######################################
check() {
  echo "==> checks"
  if [[ -n "$(compose ps -q --status running app-staging)" ]]; then
    ok "app-staging container is running"
  else
    bad "app-staging is not running"
  fi

  local in_container
  in_container="$(compose exec -T app-staging printenv DEMO_MODE 2>/dev/null || true)"
  if [[ "${in_container}" =~ ^(1|true)$ ]]; then
    ok "DEMO_MODE reaches the container"
  else
    bad "DEMO_MODE in the container is '${in_container}' (env_file not loaded? rebuild/restart)"
  fi

  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' "${BASE_URL}/api/demo/status")"
  if [[ "${code}" == 200 ]]; then
    ok "GET /api/demo/status -> 200"
  else
    bad "GET /api/demo/status -> ${code} (expected 200; 404 means demo routes are off)"
  fi

  # the demo build's main bundle imports a separate demo-*.js chunk.
  local main_js
  main_js="$(curl -fsS "${BASE_URL}/" | grep -o '/assets/index-[A-Za-z0-9_-]*\.js' | head -n 1 || true)"
  if [[ -n "${main_js}" ]] && curl -fsS "${BASE_URL}${main_js}" | grep -q 'demo-'; then
    ok "served frontend is the demo build"
  else
    bad "served frontend is not the demo build (rebuild with --build; hard-refresh the browser)"
  fi

  local headers location
  headers="$(curl -s -o /dev/null -D - "${BASE_URL}/api/auth/github")"
  code="$(head -n 1 <<<"${headers}" | awk '{print $2}')"
  location="$(grep -i '^location:' <<<"${headers}" | tr -d '\r' | cut -d' ' -f2- || true)"
  if [[ "${code}" == 503 ]]; then
    bad "OAuth not configured in the container (GITHUB_CLIENT_ID/SECRET not loaded)"
  elif [[ "${code}" != 302 ]]; then
    bad "GET /api/auth/github -> ${code} (expected 302 to GitHub)"
  else
    local redirect
    redirect="$(python3 -c 'import sys,urllib.parse as u;q=u.parse_qs(u.urlsplit(sys.argv[1]).query);print(q.get("redirect_uri",[""])[0])' "${location}")"
    if [[ "${redirect}" == "${CALLBACK}" ]]; then
      ok "OAuth redirect_uri is ${CALLBACK}"
      echo "        -> your dev OAuth app's 'Authorization callback URL' must be exactly that."
    else
      bad "OAuth redirect_uri is '${redirect}', expected ${CALLBACK}"
    fi
  fi

  echo
  if [[ "${FAILED}" == 0 ]]; then
    echo "all checks passed: open ${BASE_URL} (hard-refresh: Ctrl+Shift+R)."
  else
    echo "some checks failed (see FAIL lines). app logs: scripts/launch-staging.sh --logs"
    exit 1
  fi
}

case "${1:-}" in
  --down) compose down ;;
  --logs) compose logs -f app-staging ;;
  --check) check ;;
  "") preflight; start; check ;;
  *) die "unknown option ${1}" ;;
esac
