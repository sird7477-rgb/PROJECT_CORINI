#!/usr/bin/env bash
# Project verification for the automatic crypto trading system.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

failures=0
PYTHON_BIN=""

detect_python() {
  local candidate
  for candidate in python3 python py; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys' >/dev/null 2>&1; then
      PYTHON_BIN="$candidate"
      return 0
    fi
  done

  echo "no usable Python executable found"
  return 1
}

run_check() {
  local name="$1"
  shift
  echo "[verify] $name"
  if "$@"; then
    echo "[pass] $name"
  else
    echo "[fail] $name"
    failures=$((failures + 1))
  fi
}

check_no_secret_files() {
  local found
  found="$(find . \
    -path ./.git -prune -o \
    -path ./.omx -prune -o \
    -path ./node_modules -prune -o \
    -path ./.venv -prune -o \
    -path ./venv -prune -o \
    -type f \( \
      -name '.env' -o \
      -name '.env.*' -o \
      -name '*secret*' -o \
      -name '*secrets*' -o \
      -name '*credential*' -o \
      -name '*credentials*' -o \
      -name '*apikey*' -o \
      -name '*api-key*' \
    \) ! -name '.env.example' \
       ! -name 'credentials-inventory.md' \
       ! -name '*.sample' \
       ! -name '*.template' -print)"

  if [ -n "$found" ]; then
    echo "$found"
    return 1
  fi
}

check_python_syntax() {
  mapfile -t py_files < <(find . \
    -path ./.git -prune -o \
    -path ./.omx -prune -o \
    -path ./.venv -prune -o \
    -path ./venv -prune -o \
    -path ./node_modules -prune -o \
    -type f -name '*.py' -print | sort)

  if [ "${#py_files[@]}" -eq 0 ]; then
    echo "[skip] no Python files"
    return 0
  fi

  if [ -z "$PYTHON_BIN" ]; then
    detect_python || return 1
  fi

  "$PYTHON_BIN" - "${py_files[@]}" <<'PY'
import pathlib
import sys

failed = False
for raw_path in sys.argv[1:]:
    path = pathlib.Path(raw_path)
    try:
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
    except Exception as exc:  # noqa: BLE001 - verification should show any syntax failure.
        failed = True
        print(f"{path}: {exc}", file=sys.stderr)

if failed:
    raise SystemExit(1)
PY
}

check_pytest_if_present() {
  if [ ! -d tests ]; then
    echo "[skip] no tests directory"
    return 0
  fi
  if command -v pytest >/dev/null 2>&1; then
    pytest
    return 0
  fi
  echo "[verify] pytest is not installed; using unittest discovery"
  if [ -z "$PYTHON_BIN" ]; then
    detect_python || return 1
  fi
  "$PYTHON_BIN" -m unittest discover -s tests
}

check_node_if_present() {
  if [ ! -f package.json ]; then
    echo "[skip] no package.json"
    return 0
  fi
  if ! command -v npm >/dev/null 2>&1; then
    echo "[skip] npm is not installed"
    return 0
  fi

  npm run lint --if-present
  npm test --if-present
  npm run build --if-present
}

check_docker_compose_if_present() {
  if [ ! -f docker-compose.yml ] && [ ! -f docker-compose.yaml ] && [ ! -f compose.yml ] && [ ! -f compose.yaml ]; then
    echo "[skip] no Docker Compose file"
    return 0
  fi
  docker compose config >/dev/null
}

require_file() {
  local path="$1"
  [ -f "$path" ] || {
    echo "missing required file: $path"
    return 1
  }
}

require_text() {
  local path="$1"
  local pattern="$2"
  grep -Fq "$pattern" "$path" || {
    echo "missing expected text in $path: $pattern"
    return 1
  }
}

check_phase1_guidance() {
  require_file AGENTS.md
  require_file docs/WORKFLOW.md
  require_file docs/phase-1-development.md
  require_file docs/phase-1-prd.md
  require_file docs/phase-1-test-spec.md
  require_file docs/phase-1-baseline.md
  require_file references/api/README.md
  require_file references/api/credentials-inventory.md

  require_text AGENTS.md "Phase 1의 도착지는 실거래가 아니라"
  require_text AGENTS.md "Required Operating Input Contract"
  require_text docs/WORKFLOW.md "Phase 1의 도착지는"
  require_text docs/WORKFLOW.md "필수 운영 입력 원칙"
  require_text docs/phase-1-prd.md "Local Crypto Backtest Foundation"
  require_text docs/phase-1-test-spec.md "no live-trading/API/secret behavior"
  require_text docs/phase-1-baseline.md "Real orders, account actions, and secrets are out of scope"
  require_text references/api/README.md "not executable authority"
}

check_review_summary_fixtures() {
  if [ ! -x ./scripts/test-review-summary.sh ]; then
    echo "[skip] review summary fixture script missing"
    return 0
  fi
  ./scripts/test-review-summary.sh
}

check_guidance_budget() {
  if [ ! -x ./scripts/doc-budget.sh ]; then
    echo "[skip] doc budget script missing"
    return 0
  fi

  if git rev-parse --verify HEAD >/dev/null 2>&1; then
    ./scripts/doc-budget.sh
  else
    DOC_BUDGET_TEMPLATE_PATCH=1 \
      DOC_BUDGET_TEMPLATE_PATCH_REASON="initial aiinit onboarding baseline" \
      ./scripts/doc-budget.sh
  fi
}

check_automation_doctor() {
  if [ ! -x ./scripts/automation-doctor.sh ]; then
    echo "[skip] automation doctor missing"
    return 0
  fi
  DOCTOR_SKIP_DIRTY_CHECK=1 ./scripts/automation-doctor.sh
}

run_check "secret-like file guard" check_no_secret_files
run_check "Python syntax" check_python_syntax
run_check "pytest when tests exist" check_pytest_if_present
run_check "Node scripts when package.json exists" check_node_if_present
run_check "Docker Compose config when present" check_docker_compose_if_present
run_check "Phase 1 guidance anchors" check_phase1_guidance
run_check "review summary fixture logic" check_review_summary_fixtures
run_check "guidance document budget" check_guidance_budget
run_check "automation files" check_automation_doctor

if [ "$failures" -ne 0 ]; then
  echo "[verify] failed checks: $failures"
  exit 1
fi

echo "[verify] success"
