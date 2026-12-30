#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# K1 (task) and K2 (batch). Output: the tail of failed steps' logs, then one summary line per step in step order.
# Components that do not exist yet are skipped with a SKIP line; later phases add their steps here
# (backend: ruff/mypy/pytest, panel: eslint/tsc/vitest, product gates) — see docs/development/verification.md.
# K1 and K2 queue their steps and run them in parallel lanes (owner decisions 2026-12-11 K1, 2026-12-12 K2):
# steps that share state (the docker daemon, panel/node_modules and builds) share a lane and run in step order,
# every other step is a lane of its own; at most VERIFY_JOBS lanes run at once (default nproc/2, 2 to 6).
# K2's `pytest perf` (perf:bench timings) needs a quiet machine: it runs alone after every lane has finished.
# Bash 3.2 (macOS's system Bash) runs it: no associative arrays, no `wait -n` (gates:test checks both).
set -uo pipefail
cd "$(dirname "$0")/../.."
mode=${1:-task}
shift || true
fail=0
summary=()
logdir=$(mktemp -d)
trap 'rm -rf "$logdir"' EXIT
G=infra/scripts/gate

run_now() {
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
run() { run_now "$@"; }
skip() { summary+=("SKIP $1"); }

# K1 lanes. `run` and `skip` queue the step instead; run_queue runs the lanes and collects the results in step order.
q_name=(); q_cmd=(); q_lane=()
lane_of() {
  case $1 in
    lang:check|spdx:check|docs:check|blueprint:check|invariants:check|metrics:guard|catalog:check|instructions:lint|\
    deprecations:check|container:check|media:check|readme:truth) echo static ;;  # cheap read-only checks: one lane
    secrets:test|image:size) echo docker ;;            # gitleaks may run as a container; image:size builds one
    "panel "*|deps:check) echo panel ;;                # panel/node_modules (installed first) and panel/dist
    *) echo "${1//[^a-zA-Z0-9]/_}" ;;
  esac
}
# Rough seconds per step (K1 and K2 runs, 2026-12): the longest lanes start first so they do not end the run alone.
cost_of() {
  case $1 in
    pytest) echo 900 ;; pytest*) echo 90 ;; warehouse:rebuild) echo 78 ;; mypy) echo 60 ;; "panel lint") echo 45 ;;
    eval_agent_pack|mcp:conformance) echo 40 ;; oauth:test) echo 35 ;; scn_*|writes:guard|site:check) echo 30 ;;
    isolation:test) echo 24 ;; panel:security|"panel "*) echo 19 ;; *) echo 5 ;;
  esac
}
queue() {  # queue LANE NAME [CMD...]; no command = a SKIP line
  q_lane+=("$1"); q_name+=("$2"); shift 2
  if [ $# -gt 0 ]; then q_cmd+=("$(printf '%q ' "$@")"); else q_cmd+=(""); fi
}
run_lane() {
  local lane=$1 i t0 log
  for i in "${!q_name[@]}"; do
    [ "${q_lane[$i]}" = "$lane" ] && [ -n "${q_cmd[$i]}" ] || continue
    t0=$SECONDS log="$logdir/$i.log"
    if eval "${q_cmd[$i]}" >"$log" 2>&1; then echo "PASS ${q_name[$i]} ($((SECONDS - t0))s)" >"$logdir/$i.res"
    else echo "FAIL ${q_name[$i]} ($((SECONDS - t0))s)" >"$logdir/$i.res"; fi
  done
}
run_queue() {  # bash 3.2 (macOS): no associative arrays and no `wait -n`, so lanes are indexed and polled
  local jobs=${VERIFY_JOBS:-} cpus i k lane c running started=0 res
  local lanes=() costs=() order=() pids=()
  cpus=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
  [[ $jobs =~ ^[1-9][0-9]*$ ]] || jobs=$(( cpus / 2 > 2 ? cpus / 2 : 2 ))
  [ "$jobs" -le 6 ] || jobs=6
  for i in "${!q_name[@]}"; do
    [ -n "${q_cmd[$i]}" ] || continue
    k=0
    while [ "$k" -lt "${#lanes[@]}" ] && [ "${lanes[$k]}" != "${q_lane[$i]}" ]; do k=$((k + 1)); done
    [ "$k" -lt "${#lanes[@]}" ] || { lanes[$k]=${q_lane[$i]}; costs[$k]=0; }
    costs[$k]=$(( costs[k] + $(cost_of "${q_name[$i]}") ))
  done
  [ "${#lanes[@]}" -eq 0 ] || order=($(for k in "${!lanes[@]}"; do echo "${costs[$k]} ${lanes[$k]}"; done \
    | sort -k1,1nr -k2,2 | cut -d' ' -f2))
  for lane in ${order[@]+"${order[@]}"}; do
    while :; do  # a free slot: fewer lanes running than VERIFY_JOBS
      running=0
      for c in ${pids[@]+"${!pids[@]}"}; do
        # a lane runs until it writes its end marker; one whose shell died without it (killed) ended too
        [ -e "$logdir/lane-$c.end" ] || ! kill -0 "${pids[$c]}" 2>/dev/null || running=$((running + 1))
      done
      [ "$running" -ge "$jobs" ] || break
      sleep 0.1
    done
    started=$((started + 1))
    c=$started
    { run_lane "$lane"; : >"$logdir/lane-$c.end"; } &
    pids[$c]=$!
  done
  wait
  for i in "${!q_name[@]}"; do
    if [ -z "${q_cmd[$i]}" ]; then summary+=("SKIP ${q_name[$i]}"); continue; fi
    # A missing, empty or cut result line (the lane was killed while it wrote it) is a step that did not finish.
    res=$(cat "$logdir/$i.res" 2>/dev/null) || res=
    [[ $res == "PASS ${q_name[$i]} ("*")" || $res == "FAIL ${q_name[$i]} ("*")" ]] \
      || res="FAIL ${q_name[$i]} (did not finish)"
    summary+=("$res")
    if [[ $res == FAIL* ]]; then
      fail=1
      echo "── ${q_name[$i]} (last 40 lines) ──"
      tail -40 "$logdir/$i.log" 2>/dev/null
    fi
  done
}

# pnpm comes from PATH, else from corepack with the version pinned in panel/package.json.
if command -v pnpm >/dev/null 2>&1; then PNPM="pnpm"; else PNPM="corepack pnpm"; fi
export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
panel_install() {  # once per run: K1 queues it before any install has run
  [ ! -f panel/package.json ] || [ -d panel/node_modules ] || [ -n "${panel_queued:-}" ] \
    || { panel_queued=1; run "panel install" bash -c "cd panel && $PNPM install --frozen-lockfile"; }
}
panel_steps() {
  panel_install
  run "panel lint" bash -c "cd panel && $PNPM -s lint"
  run "panel typecheck" bash -c "cd panel && $PNPM -s typecheck"
  run "panel test" bash -c "cd panel && $PNPM -s test"
  run "panel budget" bash -c "cd panel && $PNPM -s budget"
}

# K2 parts: CI runs each on a machine of its own (VERIFY_PART=<part>); without VERIFY_PART every step runs here.
# A step no line names lands in gates-3, so a new step is never left out.
VERIFY_PARTS="static gates-1 gates-2 gates-3 pytest-1 pytest-2 pytest-3 pytest-4 pytest-5 pytest-6 panel docker perf"
PYTEST_SHARDS=6
part_of() {
  case $1 in
    docs:check|blueprint:check|invariants:check|gates:test|catalog:check|instructions:lint|deprecations:check|\
    media:check|readme:truth|ruff|mypy|import-linter|site:check) echo static ;;
    oauth:test|warehouse:rebuild|repo:test|mcp:*) echo gates-1 ;;
    egress:test|sandbox:test|erasure:test) echo gates-2 ;;
    "pytest perf") echo perf ;; pytest) echo pytest ;;
    "panel "*|deps:check) echo panel ;;
    image:size|secrets:test) echo docker ;;
    *) echo gates-3 ;;
  esac
}
in_part() {
  case ${VERIFY_PART:-} in
    '') return 0 ;;
    pytest-*) [ "$(part_of "$1")" = pytest ] ;;
    *) [ "$(part_of "$1")" = "$VERIFY_PART" ] ;;
  esac
}

case "$mode" in
  task)
    run() { local name=$1; shift; queue "$(lane_of "$name")" "$name" "$@"; }
    skip() { queue "$(lane_of "$1")" "$1"; }
    # The pytest steps run as separate processes side by side, as K2's xdist workers do: drop the hypothesis
    # deadline there too (backend/tests/conftest.py).
    export MIA_PYTEST_PARALLEL=1
    changed=$( { git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
    # A here-string, not `echo | grep -q`: under pipefail grep's early exit on a match can kill the echo with
    # SIGPIPE and fail the test, so the step would silently not be queued (P15 review r2).
    changed_has() { grep -qE "$1" <<<"$changed"; }
    run "lang:check" $G lang:check $changed
    run "spdx:check" $G spdx:check $changed
    changed_has '\.md$' && run "docs:check" $G docs:check
    changed_has '^docs/blueprint/' && run "blueprint:check" $G blueprint:check
    changed_has '^\.github/' && run "invariants:check" $G invariants:check
    changed_has '^(warehouse/|infra/scripts/metrics_guard)' && run "metrics:guard" $G metrics:guard
    changed_has '^infra/(scripts|smoke)/' && run "gates:test" $G gates:test
    changed_has '^(warehouse/|infra/scripts/(catalog_check|metrics_guard))' \
      && run "catalog:check" $G catalog:check
    changed_has '^(backend/mia/(mcp/(instructions\.md|prompts/)|memory/rules\.md)|infra/scripts/instructions_lint)' \
      && run "instructions:lint" $G instructions:lint
    changed_has '^(docs/deprecations\.yaml|backend/mia/connectors/|infra/scripts/deprecations_check)' \
      && run "deprecations:check" $G deprecations:check
    changed_has '^(backend/(pyproject\.toml|uv\.lock)|panel/(package\.json|pnpm-lock\.yaml)|Dockerfile|docs/architecture/adr/0003-|infra/scripts/deps_check)' \
      && { panel_install; run "deps:check" $G deps:check; }
    changed_has '^backend/(mia/(actions|mcp)/|mia/connectors/[^/]+/writes\.py|tests/gates/test_writes_guard|pyproject\.toml)' \
      && run "writes:guard" $G writes:guard
    if [ -f backend/pyproject.toml ]; then
      changed_has '^backend/(mia/|tests/gates/(_imports|test_egress))' && run "egress:test" $G egress:test
      changed_has '^backend/(mia/(lake|warehouse|mcp/sandbox)/|tests/gates/(_imports|test_sandbox))' \
        && run "sandbox:test" $G sandbox:test
      changed_has '^(backend/(mia/(vault|app)|tests/gates/test_secrets)|infra/scripts/gitleaks_scan)' \
        && run "secrets:test" $G secrets:test
      changed_has '^backend/(mia/(net|oauth|connectors/base)/|tests/gates/test_ssrf)' \
        && run "ssrf:test" $G ssrf:test
      changed_has '^backend/(mia/(oauth/|app|state/schema)|migrations/|tests/gates/test_oauth)' \
        && run "oauth:test" $G oauth:test
      # P0.10 data and write suites: each on its own area, its suite or the shared _real.py hook.
      R='tests/gates/_real'
      changed_has "^backend/(mia/lake/|$R|tests/gates/test_replacement)" \
        && run "replacement:test" $G replacement:test
      changed_has "^backend/(mia/lake/|$R|tests/gates/test_erasure)" && run "erasure:test" $G erasure:test
      changed_has "^backend/(mia/actions/|mia/connectors/[^/]+/writes\.py|$R|tests/gates/test_writes_recovery)" \
        && run "writes:recovery" $G writes:recovery
      changed_has "^backend/(mia/actions/|mia/connectors/[^/]+/(writes|live|fake)\.py|tests/scenarios/test_scn_propose_approve_execute)" \
        && run "scn_propose_approve_execute" bash -c "cd backend && uv run pytest -q tests/scenarios/test_scn_propose_approve_execute.py"
      changed_has "^backend/(mia/(oauth/|mcp/|app)|tests/scenarios/test_scn_oauth_remote_client)" \
        && run "scn_oauth_remote_client" bash -c "cd backend && uv run pytest -q tests/scenarios/test_scn_oauth_remote_client.py"
      changed_has "^backend/(mia/(memory/|mcp/memory_(write_)?tools|panel_api/memory)|tests/scenarios/test_scn_project_memory)" \
        && run "scn_project_memory" bash -c "cd backend && uv run pytest -q tests/scenarios/test_scn_project_memory.py"
      changed_has "^(warehouse/|backend/(mia/(mcp|demo|warehouse)/|tests/eval/|tests/scenarios/test_eval_agent_pack))" \
        && run "eval_agent_pack" bash -c "cd backend && uv run pytest -q tests/scenarios/test_eval_agent_pack.py"
      changed_has "^backend/(mia/mcp/|$R|tests/gates/test_mcp_budget)" && run "mcp:budget" $G mcp:budget
      changed_has "^backend/(mia/(mcp|app|state/projects)|tests/gates/test_mcp_conformance)" \
        && run "mcp:conformance" $G mcp:conformance
      changed_has "^backend/(mia/(mcp|panel_api|app|cli|state/setup)|tests/gates/test_mcp_parity)|^docs/mcp/(panel-parity|tools|tool-schemas)\.md|^docs/panel/panel\.md|^panel/openapi\.json|^TODO\.md" \
        && run "mcp:parity" $G mcp:parity
      changed_has "^backend/(mia/(mcp|actions|memory)/|$R|tests/gates/test_isolation)" \
        && run "isolation:test" $G isolation:test
      changed_has "^backend/(mia/memory/|tests/gates/test_memory_budget)|^docs/product/project-memory\.md" \
        && run "memory:budget" $G memory:budget
      changed_has "^backend/(mia/(repos|mcp/repo_tools)|tests/gates/test_repo\.py)" && run "repo:test" $G repo:test
      changed_has "^backend/(mia/(panel_api/|app|state/schema)|tests/gates/test_panel_security)" \
        && run "panel:security" $G panel:security
      # perf:bench runs in K2 only (owner decision 2026-12-11): its timings need a quiet machine and ~2 minutes.
      changed_has "^backend/(mia/connectors/|$R|tests/gates/test_connector_contract)" \
        && run "connector:contract" $G connector:contract
      changed_has "^(warehouse/|backend/(mia/warehouse/|$R|tests/gates/test_warehouse_rebuild))" \
        && run "warehouse:rebuild" $G warehouse:rebuild
      changed_has "^backend/(migrations/|mia/(state|memory)/|$R|tests/gates/test_migrations)" \
        && run "migrations:test" $G migrations:test
    fi
    if changed_has '^(Dockerfile|\.dockerignore|deploy/|server\.json$|infra/scripts/server_json\.py)'; then
      run "container:check" $G container:check
      if docker info >/dev/null 2>&1; then run "image:size" $G image:size
      else skip "image:size (docker daemon not reachable)"; fi
    fi
    # P12.05: the site's generated pages follow the catalog, the MCP tools and connector.yaml; P12.06: brand copies.
    # P25.08: the comparison page, llms.txt and the media copies (site_pages.py) follow their sources.
    changed_has '^(site/|docs/assets/brand/|docs/assets/media\.json|docs/alternatives\.md|docs/assets/readme/hero|infra/scripts/(site_check|site_pages)\.py|warehouse/catalog/|deploy/install\.sh|backend/mia/(sitegen|cli|mcp/|connectors/[^/]+/connector\.yaml|connectors/registry|warehouse/catalog))' \
      && run "site:check" $G site:check
    # P25.01 (ADR-0061): README and landing media, their generators, the brand tokens, the panel and the demo.
    changed_has '^(docs/assets/|README\.md|site/src/content/docs/index\.mdx|site/(public/)?recordings/|infra/scripts/(session_recording|readme_hero|readme_figures|video|media|brand_build|forbidden_names)\.py|infra/scripts/forbidden-names|panel/src/|backend/mia/demo/)' \
      && run "media:check" $G media:check
    # P25.06 (ADR-0061 G-TRUTH): the README, its claims file and the sources its rules count or read; P25.23: the
    # pages that say which sources connect today, the `schedulable` mark of a connector module, the soon flags.
    changed_has '^(README\.md|CHANGELOG\.md|docs/assets/(readme-claims|media)\.json|docs/assets/brand/trademarks\.md|docs/assets/recordings/REC-[0-9]+\.json|docs/assets/readme/hero\.json|docs/mcp/tool-schemas\.md|docs/research/public-readiness-2026-12/readme-draft\.md|docs/connectors/|docs/(quickstart|questions|faq|alternatives)\.md|docs/product/launch-kit\.md|site/src/content/docs/|site/src/data/source-grid\.json|site/public/llms\.txt|backend/pyproject\.toml|backend/mia/memory/budget\.py|backend/mia/connectors/(registry\.py|[^/]+/[^/]+\.(py|yaml))|infra/scripts/(readme_truth|doc_claims|source_status|test_install_paths)\.py)' \
      && run "readme:truth" $G readme:truth
    # P22 root cause: a test or fixture that spells a demo app name passed K1 (the task's own tests only) and turned
    # K2 red; a change under the name guard's caller roots, or to the name constants, runs that guard in K1.
    [ -f backend/pyproject.toml ] && changed_has '^(backend/(tests/|mia/demo/identity\.py)|panel/(src|e2e)/|infra/smoke/)' \
      && run "demo:names" bash -c "cd backend && uv run pytest -q tests/unit/test_demo_identity.py -k 'name_constants or name_goldens or working_names'"
    if [ -f backend/pyproject.toml ] && changed_has '^backend/'; then
      run "ruff" bash -c "cd backend && uv run ruff check . && uv run ruff format --check ."
      run "mypy" bash -c "cd backend && uv run mypy"
      run "import-linter" bash -c "cd backend && uv run lint-imports"
    fi
    # P24.76: the target `panel` (or `panel/`) runs the panel steps even when no panel file changed (the panel
    # K1 receipt); it is not a pytest target.
    want_panel=; targets=()
    for t in "$@"; do case $t in panel|panel/) want_panel=1 ;; *) targets+=("$t") ;; esac; done
    set -- ${targets[@]+"${targets[@]}"}
    if [ -f panel/package.json ] && { [ -n "$want_panel" ] || changed_has '^panel/'; }; then panel_steps
    elif [ -n "$want_panel" ]; then skip "panel (not present yet)"; fi
    if [ $# -gt 0 ]; then
      if [ -f backend/pyproject.toml ]; then run "pytest $*" bash -c "cd backend && uv run pytest -q ${*#backend/}"
      else skip "pytest $* (backend/ not present yet)"; fi
    fi
    run_queue
    ;;
  batch)
    if [ -n "${VERIFY_PART:-}" ]; then
      case " $VERIFY_PARTS " in *" $VERIFY_PART "*) ;; *) echo "verify.sh: unknown VERIFY_PART" >&2; exit 2 ;; esac
      # backend/tests/conftest.py keeps the files of one shard; tests/unit/test_xdist_groups.py checks the union
      case $VERIFY_PART in pytest-*) export MIA_PYTEST_SHARD="${VERIFY_PART#pytest-}/$PYTEST_SHARDS" ;; esac
    fi
    run() { in_part "$1" || return 0; local name=$1; shift; queue "$(lane_of "$name")" "$name" "$@"; }
    skip() { in_part "$1" || return 0; queue "$(lane_of "$1")" "$1"; }
    export MIA_PYTEST_PARALLEL=1  # steps run side by side: no hypothesis deadline (backend/tests/conftest.py)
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
      for g in replacement:test erasure:test writes:recovery mcp:budget mcp:conformance mcp:parity isolation:test memory:budget connector:contract \
        warehouse:rebuild migrations:test panel:security repo:test; do run "$g" $G "$g"; done
      # One worker per core (P0.18): the serial suite took ~17 min. Tests go to workers one by one (loadgroup;
      # a file sharing a module-scoped fixture stays together, backend/tests/conftest.py): under loadfile the
      # slowest file held the run. tests/gates runs once, in the named gate steps above; perf:bench timings run
      # alone after the lanes (below).
      run "pytest" bash -c "cd backend && uv run pytest -q -n \"${MIA_PYTEST_WORKERS:-auto}\" --dist loadgroup --ignore=tests/perf --ignore=tests/gates"
    else skip "backend (not present yet)"; fi
    if [ -f panel/package.json ]; then panel_steps
    else skip "panel (not present yet)"; fi
    run "site:check" $G site:check
    run "media:check" $G media:check --strict
    run "readme:truth" $G readme:truth
    run "deps:check" $G deps:check
    run_queue
    if [ -f backend/pyproject.toml ] && in_part "pytest perf"; then
      run_now "pytest perf" env -u MIA_PYTEST_PARALLEL bash -c "cd backend && uv run pytest -q tests/perf"
    fi
    ;;
  *) echo "usage: verify.sh task|batch [pytest targets]" >&2; exit 2 ;;
esac
printf '%s\n' "${summary[@]}"
exit $fail
