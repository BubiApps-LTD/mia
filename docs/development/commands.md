# Commands

> Last updated: 2026-10-30 — P0.10

Every workflow command and gate runs through one entry point: `infra/scripts/gate <command> [args]`. The names are fixed; `AGENTS.md`, `/faz` and CI call exactly these. `docs:check` fails when this table and `infra/scripts/gate` disagree.

| Command | Layer | What it does |
|---|---|---|
| `next` | — | `next_task.py`: next ready task with its phase's acceptance and verification blocks; `--list`, `--summary`, `--phase P3`, `--only P3.04`, `--json`, `--check-budget` |
| `verify:task` | K1 | `lang:check` on changed files, `docs:check` if Markdown changed, `blueprint:check` if `docs/blueprint/` changed, `spdx:check` on changed files, `invariants:check` if `.github/` changed, `metrics:guard` if `warehouse/` changed, `writes:guard` if `backend/mia/actions/`, `backend/mia/mcp/`, a connector `writes.py`, the guard test or `backend/pyproject.toml` changed, `egress:test` if `backend/mia/` changed, `sandbox:test` if `backend/mia/lake/`, `warehouse/` or `mcp/sandbox/` changed, `secrets:test` if `backend/mia/vault/`, `backend/mia/app*` or the gitleaks scan changed, `ssrf:test` if `backend/mia/net/`, `oauth/` or `connectors/base/` changed, `replacement:test` + `erasure:test` if `backend/mia/lake/` changed, `writes:recovery` if `backend/mia/actions/` or a connector `writes.py` changed, `mcp:budget` if `backend/mia/mcp/` changed, `isolation:test` if `backend/mia/mcp/` or `actions/` changed, `connector:contract` if `backend/mia/connectors/` changed, `warehouse:rebuild` if `warehouse/` or `backend/mia/warehouse/` changed, `migrations:test` if `backend/migrations/` or `backend/mia/state/` changed (each also when its own suite or `tests/gates/_real.py` changed), `gates:test` if `infra/scripts/` changed, `container:check` + `image:size` if `Dockerfile`, `.dockerignore` or `deploy/` changed, backend ruff + mypy + import-linter if `backend/` changed, panel lint + typecheck + test if `panel/` changed, plus the given pytest targets (paths may start with `backend/`) |
| `verify:batch` | K2 | `docs:check`, `blueprint:check`, `invariants:check`, `gates:test`, `image:size`, then backend (ruff, mypy, import-linter, `writes:guard`, `sandbox:test`, `secrets:test`, `egress:test`, `ssrf:test`, the eight P0.10 data and write suites, pytest) and panel (lint, typecheck, test) once they exist |
| `verify:smoke` | K2 | Phase-end run test (`infra/smoke/run.sh`): per-worktree compose stack, health, checks, always `down -v`; `NOT RUN` (exit 3) without a Docker daemon |
| `docs:check` | K1/K2 | Links, blueprint map, ADR index, this table, doc stamps, root budgets (`doc_budget.py`), `TODO.md` budget |
| `blueprint:check` | K2 | Frozen blueprint and Turkish draft match the SHA-256 pins in `docs/blueprint/README.md` |
| `invariants:check` | K2 | U-01 `metrics:guard`, U-07 `lang:check`, ADR-0017 `spdx:check`, S-07 `container:check`, D-16 `ci:guard` and CI trigger check; product gates join in P0 |
| `lang:check` | K1/K2 | U-07: no Turkish text outside the exempt paths of ADR-0024; panel UI files (`panel/src/`, `panel/e2e/`, `panel/index.html`) may not contain any accented Latin letter |
| `spdx:check` | K1/K2 | ADR-0017: every source file (code extensions and shebang scripts, vendored scripts exempt) has `SPDX-License-Identifier: AGPL-3.0-only` in its first 5 lines |
| `metrics:guard` | K1/K2 | U-01: forbidden metric words (`roas`, `ltv`, `arpu`, `cpi`, `cpa`, `ctr`, `cvr`, `retention`, `churn`, `score`, `signal`, `forecast`, `predicted`…) as word tokens of any identifier in `warehouse/sql/**` and of any table/column name in `warehouse/catalog/**`, plus divisions by a non-literal (`/`, `//`, `divide()`); a name passes only when the catalog marks that table's column `vendor_computed: true` ([gates](gates.md)) |
| `writes:guard` | K1/K2 | U-02/S-05: import-linter contracts `writes-executor-only-from-approval` and `writes-mcp-no-approval`, then `backend/tests/gates/test_writes_guard.py` (no approve/execute tool in the MCP tool list; both contracts fail on a planted import) ([gates](gates.md)) |
| `sandbox:test` | K1/K2 | S-02/T-01: only the writer and `mia.mcp.sandbox` import `duckdb`; 58 hostile queries must be rejected by the sandbox pre-check (proven against weak pre-checks until P3.04) ([gates](gates.md)) |
| `secrets:test` | K1/K2 | S-01/U-08: gitleaks over history and working tree (`infra/scripts/gitleaks_scan.py`, binary or pinned image; NOT RUN fails), then canary scan of API responses, logs, output and the MCP surface ([gates](gates.md)) |
| `egress:test` | K1/K2 | U-05/S-11: network path inventory (no network or subprocess import outside `NETWORK_PATHS`) and no outbound connect or DNS lookup in demo mode ([gates](gates.md)) |
| `ssrf:test` | K1/K2 | S-11: hostile URL and redirect corpus against `mia/net/ssrf.py` ([gates](gates.md)) |
| `replacement:test` | K1/K2 | V-02: replacement rule cases (missing row, truncated pagination, out-of-order download, empty scope, `as_of`) against `mia.lake.replacement.resolve` from P1.05 ([gates](gates.md)) |
| `erasure:test` | K1/K2 | V-01 exception: purge leaves nothing in lake, core, cache, evidence or logs and nothing returns after restore or re-pull; against `mia.lake.erasure.make_store` from P7.09 ([gates](gates.md)) |
| `writes:recovery` | K1/K2 | S-05: crash and ambiguous-outcome scenarios on a fake platform; never applied twice; against `mia.actions.recovery.make_engine` from P9.03 ([gates](gates.md)) |
| `mcp:budget` | K1/K2 | U-03: results within ~8k/~20k tokens, paged by `query_id`, provenance first; against `mia.mcp.budget.render` from P3.06 ([gates](gates.md)) |
| `isolation:test` | K1/K2 | U-09: two projects on one shared account; no cross-project rows, handles, samples, errors, proposals or portfolio; against `mia.mcp.scope.make_service` from P3.11 ([gates](gates.md)) |
| `connector:contract` | K1/K2 | T-02/T-08/U-05: API version, pagination, window split, idempotency, error kinds, egress refusal; against every connector in `mia.connectors.registry` from P1.11/P1.12 ([gates](gates.md)) |
| `warehouse:rebuild` | K1/K2 | U-04/T-04: full build = incremental build for every split, deterministic, raw-order independent; against `mia.warehouse.builder.BUILDER` from P1.06 ([gates](gates.md)) |
| `migrations:test` | K1/K2 | T-05: no working Alembic `downgrade`, unique revisions; the previous version's fixture upgrades to the fresh schema with its data; against `mia.state.migrations.upgrade` from P1.03 ([gates](gates.md)) |
| `ci:guard` | K1/K2 | `.github/workflows`: self-hosted literal labels only, no hosted fallback, no foreign reusable workflow, no mobile builds |
| `container:check` | K1/K2 | S-07: the locked-down settings of `deploy/compose.yaml` and the `Dockerfile` runtime stage ([gates](gates.md)) |
| `image:size` | K1/K2 | Builds the image as `mia:dev` (`--no-build` inspects an existing tag) and fails at 400 MB unpacked or more; skipped with a SKIP line when no Docker daemon is reachable |
| `gates:test` | K1/K2 | Regression tests of the gate scripts (`infra/scripts/test_*.py`) |

Planned gates (built in P0, added here and to `infra/scripts/gate` when they exist): `mcp:conformance`, `catalog:check`, `instructions:lint`, `repo:test`, `oauth:test`, `deprecations:check`, `deps:check`, `perf:bench` ([gates](gates.md)).

Maintenance:
- `python3 infra/scripts/doc_budget.py --archive-phases` — move closed phases from `TODO.md` to `docs/todo/archive.md`.
- `python3 infra/scripts/doc_budget.py --rotate-runlog` — keep the newest ~30 KB of `RUNLOG.md`.
