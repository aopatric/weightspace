#!/usr/bin/env bash
# mirrors scripts/verify.toml; maintained by hand, keep the two in sync.
# deterministic verifier (--full, --compact, --scope <paths...>, --only <name>).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly REPO_ROOT

# the main checkout, so worktrees can share build output folders.
DH_MAIN_ROOT="${REPO_ROOT}"
if common="$(git -C "${REPO_ROOT}" rev-parse --git-common-dir \
  2>/dev/null)"; then
  DH_MAIN_ROOT="$(cd "${REPO_ROOT}" && cd "${common}/.." && pwd)"
fi
export DH_MAIN_ROOT
MAX_LINES=45
readonly CHECK_COUNT=13
export PATH="${REPO_ROOT}/.venv/bin:${REPO_ROOT}/node_modules/.bin:${PATH}"
export PYTEST_ADDOPTS="${PYTEST_ADDOPTS:+${PYTEST_ADDOPTS} }-rsxfE"

CHECK_NAME=""
CHECK_COMMAND=""
CHECK_FIX=""
CHECK_MODE="scoped"
CHECK_PATTERNS=()
CHECK_FULL_PATHS=()
SCOPE_PATHS=()
TARGETS=()

# load the check at the given index into the CHECK_* globals.
load_check() {
  CHECK_REPORT=""
  CHECK_OPTIONAL=0
  CHECK_PATTERNS=()
  CHECK_FULL_PATHS=()
  CHECK_FIX=""
  CHECK_CWD=""
  CHECK_ENV=()
  case "$1" in
    0)
      CHECK_NAME='vitest (frontend)'
      CHECK_COMMAND='vitest run --reporter=default --reporter=junit --outputFile.junit=.dev-harness/junit/vitest.xml'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*.ts' '*.tsx' '*.js' '*.jsx')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      CHECK_REPORT=frontend/.dev-harness/junit/vitest.xml
      ;;
    1)
      CHECK_NAME='ruff check (backend)'
      CHECK_COMMAND='ruff check {paths}'
      CHECK_MODE=scoped
      CHECK_FIX='ruff format --quiet {paths}; ruff check --fix --quiet {paths}'
      CHECK_PATTERNS=('*.py')
      CHECK_CWD=backend
      CHECK_REQUIRES=()
      ;;
    2)
      CHECK_NAME='pytest (backend)'
      CHECK_COMMAND='pytest {paths} --junitxml=.dev-harness/junit/pytest.xml'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*.py')
      CHECK_CWD=backend
      CHECK_REQUIRES=()
      CHECK_REPORT=backend/.dev-harness/junit/pytest.xml
      ;;
    3)
      CHECK_NAME='sqlfluff (backend, infra)'
      CHECK_COMMAND='backend/.venv/bin/sqlfluff lint --config backend/.sqlfluff backend/migrations infra/postgres'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*.sql' '.sqlfluff')
      CHECK_REQUIRES=()
      ;;
    4)
      CHECK_NAME=shellcheck
      CHECK_COMMAND='find {paths} \( -name node_modules -o -name .venv -o -name .git \) -prune -o -type f -name '"'"'*.sh'"'"' -exec shellcheck {} +'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*.sh')
      CHECK_REQUIRES=(shellcheck)
      ;;
    5)
      CHECK_NAME='ci: npm run typecheck (frontend)'
      CHECK_COMMAND='npm run typecheck'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      ;;
    6)
      CHECK_NAME='ci: npm run format:check (frontend)'
      CHECK_COMMAND='npm run format:check'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      ;;
    7)
      CHECK_NAME='ci: npm run build (frontend)'
      CHECK_COMMAND='npm run build && ! grep -rqF /api/demo dist'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      ;;
    8)
      CHECK_NAME='ci: shellcheck start scripts'
      CHECK_COMMAND='shellcheck scripts/start.sh scripts/start-staging.sh'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_REQUIRES=()
      ;;
    9)
      CHECK_NAME='ruff format (backend)'
      CHECK_COMMAND='ruff format --check {paths}'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*.py' 'pyproject.toml')
      CHECK_CWD=backend
      CHECK_REQUIRES=()
      ;;
    10)
      CHECK_NAME='ci: npm run lint (frontend)'
      CHECK_COMMAND='npm run lint'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      ;;
    11)
      CHECK_NAME='node version matches ci'
      CHECK_COMMAND='node --version | grep -q "^v20\." || { node --version; echo "CI uses node 20 (frontend/.nvmrc)"; exit 1; }'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_CWD=frontend
      CHECK_REQUIRES=()
      ;;
    12)
      CHECK_NAME=gitleaks
      CHECK_COMMAND='gitleaks detect --redact --no-banner --source . && gitleaks protect --redact --no-banner --source .'
      CHECK_MODE=scoped
      CHECK_PATTERNS=('*')
      CHECK_REQUIRES=(gitleaks)
      ;;
    *)
      return 1
      ;;
  esac
}

# print output, keeping only its head and tail when over MAX_LINES.
# Arguments:
#   $1 - captured output
cap_output() {
  local lines=()
  mapfile -t lines <<<"$1"
  local total="${#lines[@]}"
  if [[ "${MAX_LINES}" -eq 0 || "${total}" -le "${MAX_LINES}" ]]; then
    printf '%s\n' "$1"
    return 0
  fi
  local tail_count=15
  if [[ "${MAX_LINES}" -lt "${tail_count}" ]]; then
    tail_count="${MAX_LINES}"
  fi
  local head_count=$((MAX_LINES - tail_count))
  if [[ "${head_count}" -gt 0 ]]; then
    printf '%s\n' "${lines[@]:0:head_count}"
  fi
  printf '... (%d lines omitted) ...\n' "$((total - MAX_LINES))"
  printf '%s\n' "${lines[@]:total-tail_count}"
}

# print the skipped-test count reported by test summary lines.
# Arguments:
#   $1 - captured output
count_skips() {
  local outcome='passed|failed|skipped|deselected|xfailed|xpassed'
  outcome+='|warnings?|errors?'
  local pytest_re="^(=+ )?[0-9]+ (${outcome})(,.*)? in [0-9.]+s"
  pytest_re+='( \([^)]*\))?( =+)?$'
  local js_re='^[[:space:]]*Tests:?[[:space:]]+[0-9]+ '
  js_re+='.*(\([0-9]+\)|[0-9]+ total)[[:space:]]*$'
  local cargo_re='^test result: .*; [0-9]+ ignored;'
  local ansi_re=$'\e\\[[0-9;]*m'
  local total=0
  local line
  local count_re
  while IFS= read -r line; do
    while [[ "${line}" =~ ${ansi_re} ]]; do
      line="${line//"${BASH_REMATCH[0]}"/}"
    done
    line="${line%$'\r'}"
    if [[ "${line}" =~ ${pytest_re} ]]; then
      count_re='([0-9]+) (skipped|xfailed)'
    elif [[ "${line}" =~ ${js_re} ]]; then
      count_re='([0-9]+) (skipped|todo)'
    elif [[ "${line}" =~ ${cargo_re} ]]; then
      count_re='([0-9]+) ignored'
    else
      continue
    fi
    while [[ "${line}" =~ ${count_re} ]]; do
      total=$((total + 10#${BASH_REMATCH[1]}))
      line="${line#*"${BASH_REMATCH[0]}"}"
    done
  done <<<"$1"
  printf '%d' "${total}"
}

# run one command string, capping output in compact mode. a command that
# succeeds but reports skipped tests fails.
# Arguments:
#   $1 - label for the check
#   $2 - compact flag ("1" or "0")
#   $3 - command string
run_step() {
  local label="$1"
  local compact="$2"
  local command="$3"

  local output
  local status=0
  if [[ "${compact}" == "1" ]]; then
    output="$(bash -c "${command}" 2>&1)" || status=$?
    if [[ "${status}" -ne 0 ]]; then
      printf 'FAIL [%s]:\n' "${label}" >&2
      cap_output "${output}" >&2
      return "${status}"
    fi
  else
    printf '==> %s\n' "${label}" >&2
    local log
    log="$(mktemp)" || return 1
    bash -c "${command}" 2>&1 | tee "${log}" || status=$?
    output="$(<"${log}")"
    rm -f "${log}"
    if [[ "${status}" -ne 0 ]]; then
      return "${status}"
    fi
  fi
  local skips
  skips="$(count_skips "${output}")"
  if [[ "${skips}" -gt 0 ]]; then
    printf 'FAIL [%s]: skips not allowed (%d)\n' "${label}" "${skips}" >&2
    if [[ "${compact}" == "1" ]]; then
      cap_output "${output}" >&2
    fi
    return 1
  fi
  if [[ "${compact}" == "1" ]]; then
    printf 'PASS [%s]\n' "${label}" >&2
  fi
  return 0
}

# replace every {paths} placeholder with the quoted path list.
# Arguments:
#   $1 - command template
#   $2 - already quoted paths
expand_paths() {
  local template="$1"
  local quoted="$2"
  local out=""
  while [[ "${template}" == *'{paths}'* ]]; do
    out+="${template%%'{paths}'*}${quoted}"
    template="${template#*'{paths}'}"
  done
  printf '%s' "${out}${template}"
}

# pick the scope paths relevant to the loaded check into TARGETS.
select_targets() {
  TARGETS=()
  if [[ "${#CHECK_PATTERNS[@]}" -eq 0 ]]; then
    return 0
  fi
  local path
  local pattern
  local matched
  local rel
  for path in "${SCOPE_PATHS[@]}"; do
    rel="${path}"
    if [[ -n "${CHECK_CWD}" && ! -d "${REPO_ROOT}/${CHECK_CWD}" &&
      ("${path}" == "${CHECK_CWD}" || "${path}" == "${CHECK_CWD}/"*) ]]; then
      TARGETS=(".")
      return 0
    fi
    if [[ -n "${CHECK_CWD}" ]]; then
      if [[ "${path}" == "${CHECK_CWD}" ]]; then
        rel="."
      elif [[ "${path}" == "${CHECK_CWD}/"* ]]; then
        rel="${path#"${CHECK_CWD}/"}"
      else
        continue
      fi
    fi
    matched=0
    if [[ -e "${path}" ]]; then
      for pattern in "${CHECK_PATTERNS[@]}"; do
        if find "${path}" \( -name node_modules -o -name .venv \
          -o -name .git \) -prune -o -type f -name "${pattern}" \
          -print -quit | grep -q .; then
          matched=1
        fi
      done
    fi
    if [[ "${matched}" -eq 1 ]]; then
      TARGETS+=("${rel}")
    fi
  done
}

# run the loaded check (and its fix step) for the given mode.
# Arguments:
#   $1 - run mode (full, scope or only)
#   $2 - compact flag
#   $3 - only name (empty when not set)
run_check() {
  local mode="$1"
  local compact="$2"
  local only="$3"

  TARGETS=()
  if [[ -n "${only}" || "${mode}" == "full" ||
    "${CHECK_MODE}" == "always" ]]; then
    if [[ "${#CHECK_FULL_PATHS[@]}" -gt 0 ]]; then
      TARGETS=("${CHECK_FULL_PATHS[@]}")
    else
      TARGETS=(".")
    fi
  elif [[ "${CHECK_MODE}" == "scoped" ]]; then
    select_targets
  fi
  if [[ "${#TARGETS[@]}" -eq 0 ]]; then
    return 0
  fi

  if [[ "${#CHECK_REQUIRES[@]}" -gt 0 ]]; then
    local tool
    local present=0
    for tool in "${CHECK_REQUIRES[@]}"; do
      if command -v "${tool}" >/dev/null 2>&1 ||
        [[ -x "${REPO_ROOT}/${CHECK_CWD}/.venv/bin/${tool}" ]] ||
        [[ -x "${REPO_ROOT}/${CHECK_CWD}/node_modules/.bin/${tool}" ]]; then
        present=1
      fi
    done
    if [[ "${present}" -eq 0 ]]; then
      if [[ "${CHECK_OPTIONAL}" == "1" ]]; then
        if [[ "${compact}" == "1" ]]; then
          printf 'SKIP [%s]: %s not installed\n' "${CHECK_NAME}" \
            "${CHECK_REQUIRES[*]}" >&2
        else
          printf '==> %s (skipped: %s not installed)\n' "${CHECK_NAME}" \
            "${CHECK_REQUIRES[*]}" >&2
        fi
        return 0
      fi
      if [[ "${compact}" == "1" ]]; then
        printf 'FAIL [%s]: required tool not installed: %s\n' \
          "${CHECK_NAME}" "${CHECK_REQUIRES[*]}" >&2
      else
        printf '==> %s (FAIL: required tool not installed: %s)\n' \
          "${CHECK_NAME}" "${CHECK_REQUIRES[*]}" >&2
      fi
      return 1
    fi
  fi

  local quoted=""
  local item
  local piece
  for item in "${TARGETS[@]}"; do
    printf -v piece '%q' "${item}"
    quoted+="${piece} "
  done
  quoted="${quoted% }"
  if [[ -n "${CHECK_REPORT}" ]]; then
    rm -f "${REPO_ROOT}/${CHECK_REPORT}"
  fi

  (
    if ! cd "${REPO_ROOT}/${CHECK_CWD}" 2>/dev/null; then
      printf 'FAIL [%s]: check folder %s is missing\n' \
        "${CHECK_NAME}" "${CHECK_CWD}" >&2
      exit 2
    fi
    if [[ -n "${CHECK_CWD}" ]]; then
      export PATH="${REPO_ROOT}/${CHECK_CWD}/node_modules/.bin:${PATH}"
      export PATH="${REPO_ROOT}/${CHECK_CWD}/.venv/bin:${PATH}"
    fi
    local entry
    for entry in ${CHECK_ENV[@]+"${CHECK_ENV[@]}"}; do
      export "${entry?}"
    done
    if [[ -n "${CHECK_FIX}" ]]; then
      bash -c "$(expand_paths "${CHECK_FIX}" "${quoted}")" >/dev/null 2>&1 ||
        true
    fi
    run_step "${CHECK_NAME}" "${compact}" \
      "$(expand_paths "${CHECK_COMMAND}" "${quoted}")"
  )
}

main() {
  if [[ -n "${DH_VERIFY_RUNNING:-}" ]]; then
    printf 'FAIL [verify]: %s\n' \
      "verify.sh ran inside a verify check; drop the check that runs it" >&2
    return 1
  fi
  export DH_VERIFY_RUNNING=1
  local mode="full"
  local compact="0"
  local only=""

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --full)
        mode="full"
        shift
        ;;
      --compact)
        compact="1"
        shift
        ;;
      --max-lines)
        if [[ $# -lt 2 || ! "$2" =~ ^[0-9]+$ ]]; then
          printf 'error: --max-lines requires a number\n' >&2
          return 2
        fi
        MAX_LINES=$((10#$2))
        shift 2
        ;;
      --only)
        if [[ $# -lt 2 ]]; then
          printf 'error: --only requires a check name\n' >&2
          return 2
        fi
        only="$2"
        mode="only"
        shift 2
        ;;
      --scope)
        mode="scope"
        shift
        while [[ $# -gt 0 && "$1" != --* ]]; do
          SCOPE_PATHS+=("$1")
          shift
        done
        ;;
      *)
        printf 'unknown argument: %s\n' "$1" >&2
        return 2
        ;;
    esac
  done

  if [[ "${mode}" == "scope" && "${#SCOPE_PATHS[@]}" -eq 0 ]]; then
    printf 'error: --scope requires at least one path\n' >&2
    return 2
  fi

  cd "${REPO_ROOT}"

  local failed=0
  local matched=0
  local index
  for ((index = 0; index < CHECK_COUNT; index++)); do
    load_check "${index}"
    if [[ -n "${only}" && "${CHECK_NAME}" != "${only}" ]]; then
      continue
    fi
    matched=1
    run_check "${mode}" "${compact}" "${only}" || failed=1
  done

  if [[ -n "${only}" && "${matched}" -eq 0 ]]; then
    printf 'error: unknown check: %s\n' "${only}" >&2
    return 2
  fi
  if [[ "${failed}" -ne 0 ]]; then
    return 1
  fi
  printf 'verify (%s): OK\n' "${mode}" >&2
  return 0
}

main "$@"
