#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# K1 (task) and K2 (batch). Output: a summary plus the tail of failed steps only.
# Components that do not exist yet are skipped with a SKIP line; later phases add their steps here
# (backend: ruff/mypy/pytest, panel: eslint/tsc/vitest, product gates) — see docs/development/verification.md.
set -uo pipefail
cd "$(dirname "$0")/../.."
mode=${1:-task}
shift || true
fail=0
summary=()
logdir=$(mktemp -d)
trap 'rm -rf "$logdir"' EXIT
G=infra/scripts/gate

run() {
  local name=$1; shift
  local t0=$SECONDS log="$logdir/${name//[^a-zA-Z0-9]/_}.log"
  if "$@" >"$log" 2>&1; then
    summary+=("PASS $name ($((SECONDS - t0))s)")
  else
    summary+=("FAIL $name ($((SECONDS - t0))s)")
    fail=1
    echo "── $name (last 40 lines) ──"
    tail -40 "$log"
  fi
}
skip() { summary+=("SKIP $1"); }

# pnpm comes from PATH, else from corepack with the version pinned in panel/package.json.
if command -v pnpm >/dev/null 2>&1; then PNPM="pnpm"; else PNPM="corepack pnpm"; fi
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
panel_install() {
  [ ! -f panel/package.json ] || [ -d panel/node_modules ] \
    || run "panel install" bash -c "cd panel && $PNPM install --frozen-lockfile"
}
panel_steps() {
  panel_install
  run "panel lint" bash -c "cd panel && $PNPM -s lint"
  run "panel typecheck" bash -c "cd panel && $PNPM -s typecheck"
  run "panel test" bash -c "cd panel && $PNPM -s test"
  run "panel budget" bash -c "cd panel && $PNPM -s budget"
}

case "$mode" in
  task)
    changed=$( { git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
    run "lang:check" $G lang:check $changed
    run "spdx:check" $G spdx:check $changed
    echo "$changed" | grep -qE '\.md$' && run "docs:check" $G docs:check
    echo "$changed" | grep -qE '^docs/blueprint/' && run "blueprint:check" $G blueprint:check
    echo "$changed" | grep -qE '^\.github/' && run "invariants:check" $G invariants:check
    echo "$changed" | grep -qE '^(warehouse/|infra/scripts/metrics_guard)' && run "metrics:guard" $G metrics:guard
    echo "$changed" | grep -qE '^infra/(scripts|smoke)/' && run "gates:test" $G gates:test
    echo "$changed" | grep -qE '^(warehouse/|infra/scripts/(catalog_check|metrics_guard))' \
      && run "catalog:check" $G catalog:check
    echo "$changed" | grep -qE '^(backend/mia/mcp/(instructions\.md|prompts/)|infra/scripts/instructions_lint)' \
      && run "instructions:lint" $G instructions:lint
    echo "$changed" | grep -qE '^(docs/deprecations\.yaml|backend/mia/connectors/|infra/scripts/deprecations_check)' \
      && run "deprecations:check" $G deprecations:check
    echo "$changed" | grep -qE '^(backend/(pyproject\.toml|uv\.lock)|panel/(package\.json|pnpm-lock\.yaml)|Dockerfile|docs/architecture/adr/0003-|infra/scripts/deps_check)' \
      && { panel_install; run "deps:check" $G deps:check; }
    echo "$changed" | grep -qE '^backend/(mia/(actions|mcp)/|mia/connectors/[^/]+/writes\.py|tests/gates/test_writes_guard|pyproject\.toml)' \
      && run "writes:guard" $G writes:guard
    if [ -f backend/pyproject.toml ]; then
      echo "$changed" | grep -qE '^backend/(mia/|tests/gates/(_imports|test_egress))' && run "egress:test" $G egress:test
      echo "$changed" | grep -qE '^backend/(mia/(lake|warehouse|mcp/sandbox)/|tests/gates/(_imports|test_sandbox))' \
        && run "sandbox:test" $G sandbox:test
      echo "$changed" | grep -qE '^(backend/(mia/(vault|app)|tests/gates/test_secrets)|infra/scripts/gitleaks_scan)' \
        && run "secrets:test" $G secrets:test
      echo "$changed" | grep -qE '^backend/(mia/(net|oauth|connectors/base)/|tests/gates/test_ssrf)' \
        && run "ssrf:test" $G ssrf:test
      echo "$changed" | grep -qE '^backend/(mia/(oauth/|app|state/schema)|migrations/|tests/gates/test_oauth)' \
        && run "oauth:test" $G oauth:test
      # P0.10 data and write suites: each on its own area, its suite or the shared _real.py hook.
      R='tests/gates/_real'
      echo "$changed" | grep -qE "^backend/(mia/lake/|$R|tests/gates/test_replacement)" \
        && run "replacement:test" $G replacement:test
      echo "$changed" | grep -qE "^backend/(mia/lake/|$R|tests/gates/test_erasure)" && run "erasure:test" $G erasure:test
      echo "$changed" | grep -qE "^backend/(mia/actions/|mia/connectors/[^/]+/writes\.py|$R|tests/gates/test_writes_recovery)" \
        && run "writes:recovery" $G writes:recovery
      echo "$changed" | grep -qE "^backend/(mia/actions/|mia/connectors/[^/]+/(writes|live|fake)\.py|tests/scenarios/test_scn_propose_approve_execute)" \
        && run "scn_propose_approve_execute" bash -c "cd backend && uv run pytest -q tests/scenarios/test_scn_propose_approve_execute.py"
      echo "$changed" | grep -qE "^backend/(mia/(oauth/|mcp/|app)|tests/scenarios/test_scn_oauth_remote_client)" \
        && run "scn_oauth_remote_client" bash -c "cd backend && uv run pytest -q tests/scenarios/test_scn_oauth_remote_client.py"
      echo "$changed" | grep -qE "^(warehouse/|backend/(mia/(mcp|demo|warehouse)/|tests/eval/|tests/scenarios/test_eval_agent_pack))" \
        && run "eval_agent_pack" bash -c "cd backend && uv run pytest -q tests/scenarios/test_eval_agent_pack.py"
      echo "$changed" | grep -qE "^backend/(mia/mcp/|$R|tests/gates/test_mcp_budget)" && run "mcp:budget" $G mcp:budget
      echo "$changed" | grep -qE "^backend/(mia/(mcp|app|state/projects)|tests/gates/test_mcp_conformance)" \
        && run "mcp:conformance" $G mcp:conformance
      echo "$changed" | grep -qE "^backend/(mia/(mcp|panel_api|app|cli|state/setup)|tests/gates/test_mcp_parity)|^docs/mcp/(panel-parity|tools|tool-schemas)\.md|^docs/panel/panel\.md|^panel/openapi\.json|^TODO\.md" \
        && run "mcp:parity" $G mcp:parity
      echo "$changed" | grep -qE "^backend/(mia/(mcp|actions)/|$R|tests/gates/test_isolation)" \
        && run "isolation:test" $G isolation:test
      echo "$changed" | grep -qE "^backend/(mia/(repos|mcp/repo_tools)|tests/gates/test_repo\.py)" && run "repo:test" $G repo:test
      echo "$changed" | grep -qE "^backend/(mia/(panel_api/|app|state/schema)|tests/gates/test_panel_security)" \
        && run "panel:security" $G panel:security
      echo "$changed" | grep -qE "^backend/(mia/(mcp|warehouse|lake|demo)/|mia/app|tests/perf/)" \
        && run "perf:bench" $G perf:bench
      echo "$changed" | grep -qE "^backend/(mia/connectors/|$R|tests/gates/test_connector_contract)" \
        && run "connector:contract" $G connector:contract
      echo "$changed" | grep -qE "^(warehouse/|backend/(mia/warehouse/|$R|tests/gates/test_warehouse_rebuild))" \
        && run "warehouse:rebuild" $G warehouse:rebuild
      echo "$changed" | grep -qE "^backend/(migrations/|mia/state/|$R|tests/gates/test_migrations)" \
        && run "migrations:test" $G migrations:test
    fi
    if echo "$changed" | grep -qE '^(Dockerfile|\.dockerignore|deploy/)'; then
      run "container:check" $G container:check
      if docker info >/dev/null 2>&1; then run "image:size" $G image:size
      else skip "image:size (docker daemon not reachable)"; fi
    fi
    # P12.05: the site's generated pages follow the catalog, the MCP tools and connector.yaml; P12.06: brand copies.
    echo "$changed" | grep -qE '^(site/|docs/assets/brand/|warehouse/catalog/|deploy/install\.sh|backend/mia/(sitegen|cli|mcp/|connectors/[^/]+/connector\.yaml|connectors/registry|warehouse/catalog))' \
      && run "site:check" $G site:check
    if [ -f backend/pyproject.toml ] && echo "$changed" | grep -qE '^backend/'; then
      run "ruff" bash -c "cd backend && uv run ruff check . && uv run ruff format --check ."
      run "mypy" bash -c "cd backend && uv run mypy"
      run "import-linter" bash -c "cd backend && uv run lint-imports"
    fi
    if [ -f panel/package.json ] && echo "$changed" | grep -qE '^panel/'; then panel_steps; fi
    if [ $# -gt 0 ]; then
      if [ -f backend/pyproject.toml ]; then run "pytest $*" bash -c "cd backend && uv run pytest -q ${*#backend/}"
      else skip "pytest $* (backend/ not present yet)"; fi
    fi
    ;;
  batch)
    run "docs:check" $G docs:check
    run "blueprint:check" $G blueprint:check
    run "invariants:check" $G invariants:check
    run "gates:test" $G gates:test
    run "catalog:check" $G catalog:check
    run "instructions:lint" $G instructions:lint
    run "deprecations:check" $G deprecations:check
    if [ -f Dockerfile ]; then
      if docker info >/dev/null 2>&1; then run "image:size" $G image:size
      else skip "image:size (docker daemon not reachable)"; fi
    fi
    if [ -f backend/pyproject.toml ]; then
      run "ruff" bash -c "cd backend && uv run ruff check . && uv run ruff format --check ."
      run "mypy" bash -c "cd backend && uv run mypy"
      run "import-linter" bash -c "cd backend && uv run lint-imports"
      run "writes:guard" $G writes:guard
      run "sandbox:test" $G sandbox:test
      run "secrets:test" $G secrets:test
      run "egress:test" $G egress:test
      run "ssrf:test" $G ssrf:test
      run "oauth:test" $G oauth:test
      for g in replacement:test erasure:test writes:recovery mcp:budget mcp:conformance mcp:parity isolation:test connector:contract \
        warehouse:rebuild migrations:test panel:security repo:test; do run "$g" $G "$g"; done
      # One worker per core (P0.18): the serial suite took ~17 min; perf:bench timings run alone afterwards.
      run "pytest" bash -c "cd backend && uv run pytest -q -n \"${MIA_PYTEST_WORKERS:-auto}\" --dist loadfile --ignore=tests/perf"
      run "pytest perf" bash -c "cd backend && uv run pytest -q tests/perf"
    else skip "backend (not present yet)"; fi
    if [ -f panel/package.json ]; then panel_steps
    else skip "panel (not present yet)"; fi
    run "site:check" $G site:check
    run "deps:check" $G deps:check
    ;;
  *) echo "usage: verify.sh task|batch [pytest targets]" >&2; exit 2 ;;
esac
printf '%s\n' "${summary[@]}"
exit $fail
