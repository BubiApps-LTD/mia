# AGENTS.md — MIA binding working contract

> System: blueprint-system v3 · Last updated: 2026-12-31 — P12.10 (hosted CI, ADR-0066); 2026-12-21 — P16.01 (U-02 wording, ADR-0044); 2026-12-10 — P16.18 (`mcp:parity`); 2026-12-09 — P16 plan (R-MCP parity rule); 2026-10-30 — P0.01

**Product in one sentence:** MIA is a self-hosted, open source data layer that pulls a mobile developer's ad, revenue, store, analytics and code data into one versioned DuckDB + Parquet store on their own server, serves it to any AI agent through one MCP server, and applies agent-proposed ad changes only after per-action human approval. **MIA does not compute metrics.**

## Reading order
1. Task slice: `infra/scripts/gate next` or `gate next --phase P<n> --json`. Do not read all of `TODO.md` or `RUNLOG.md`.
2. The doc or ADR the slice points to. Map: [docs/README.md](docs/README.md). Architecture rules: [ARCHITECTURE.md](ARCHITECTURE.md).
3. Touching a critical path? Read its rule file (table below) first.

## Invariants
Full text and enforcement: [docs/architecture/invariants.md](docs/architecture/invariants.md). Product gates are built in P0; until then the rule is enforced by review.

| # | Invariant (one line) | Enforcement | ADR |
|---|---|---|---|
| U-01 | No business metric, score, signal or forecast anywhere; source-computed values only raw with `vendor_computed` | `metrics:guard` | [0002](docs/architecture/adr/0002-mia-does-not-compute.md) |
| U-02 | No ad-account write without a per-action, re-authenticated human approval in the panel; no MCP tool approves or executes, one may only open a per-action approval channel bound to the panel credentials | `writes:guard` | [0044](docs/architecture/adr/0044-human-approval-over-mcp.md) |
| U-03 | Every result served to an agent carries provenance | `mcp:conformance` | [0042](docs/architecture/adr/0042-targeted-caveat-footer.md) |
| U-04 | Raw data is never changed or deleted (retention/erasure excepted); core is rebuildable from raw | `warehouse:rebuild` | [0003](docs/architecture/adr/0003-duckdb-parquet-sqlite-storage.md) |
| U-05 | No telemetry; every outbound call goes through the connector's domain allowlist | `egress:test` | — |
| U-06 | One container, one data folder; no extra service | `verify:smoke` | [0004](docs/architecture/adr/0004-in-process-scheduler.md) |
| U-07 | Every text in the repo is English (tracking-file exemptions in ADR-0024) | `lang:check` | [0024](docs/architecture/adr/0024-blueprint-system-setup.md) |
| U-08 | A saved credential is never shown again in panel or MCP | `secrets:test` | — |
| U-09 | Project isolation: data, metadata, caches, errors and proposals stay inside the selected project | `isolation:test` | [0021](docs/architecture/adr/0021-project-as-main-unit.md) |
| T-01 | Only the writer process writes `mia.duckdb`; agent SQL runs only in the query worker | `sandbox:test` | [0022](docs/architecture/adr/0022-writer-worker-published-generations.md) |
| T-02/T-04 | Connectors are idempotent; models are deterministic and rebuildable | `connector:contract`, `warehouse:rebuild` | — |
| T-07/T-08 | External HTTP only from connectors via `connectors/base`; one API version constant per connector | import-linter, `connector:contract` | — |
| V-01/V-02 | Raw pull files are write-once; every fact row has provenance columns and a declared replacement rule | `replacement:test`, `erasure:test` | — |
| V-03/V-04 | Time is UTC `TIMESTAMPTZ` + `source_date`/`source_tz`; money is `DECIMAL(38,9)` + currency, never `float` | model template tests | — |
| V-07 | Identity links only from source-reported keys; no probabilistic matching | test (P7.03) | — |
| S-01/S-02 | Secrets envelope-encrypted, never logged; agent SQL only through the sandbox | `secrets:test`, `sandbox:test` | — |
| S-03/S-09 | MCP and panel always authenticated; remote access only over HTTPS | `mcp:conformance`, config test | [0018](docs/architecture/adr/0018-mcp-auth-bearer-then-oauth.md) |
| S-05 | Writes pass guardrails, staleness check and read-back before "applied"; master switch off by default | `writes:guard`, `writes:recovery` | — |
| S-08/S-10 | Source and repo free text is untrusted data; per-column `mcp_exposure` | `mcp:conformance`, `isolation:test` | [0023](docs/architecture/adr/0023-honest-privacy-promise.md) |
| R-MCP | MCP ⇄ panel parity: a panel route, setup step or system change merges only with its MCP tool (or a documented human-page exception), [panel-parity](docs/mcp/panel-parity.md) row, MCP docs and instructions | `mcp:parity` | [0046](docs/architecture/adr/0046-agent-first-setup-and-mcp-parity-rule.md) |
| D-16 | CI only on GitHub's free standard hosted runner (`ubuntu-24.04`, literal), actions pinned by SHA, triggers only `workflow_dispatch`/`workflow_call` | `ci:guard`, `invariants:check` | [0066](docs/architecture/adr/0066-github-hosted-runners-for-the-public-repo.md) |

## Critical paths
A task touching these paths reads the rule file first and runs the area's extra gate in K1.

| Area | Paths | Rule file |
|---|---|---|
| Write and approval engine | `backend/mia/actions/**`, `backend/mia/connectors/*/writes.py` | [.claude/rules/writes.md](.claude/rules/writes.md) |
| Query sandbox | `backend/mia/mcp/sandbox/**` | [.claude/rules/sandbox.md](.claude/rules/sandbox.md) |
| Secrets | `backend/mia/vault/**` | [.claude/rules/vault.md](.claude/rules/vault.md) |
| Lake, migrations, warehouse SQL | `backend/mia/lake/**`, `backend/migrations/**`, `warehouse/sql/**` | [.claude/rules/lake-warehouse.md](.claude/rules/lake-warehouse.md) |
| MCP contract and panel parity | `backend/mia/mcp/**`, `backend/mia/panel_api/**`, `panel/openapi.json` | [.claude/rules/mcp.md](.claude/rules/mcp.md) |
| Repo reading | `backend/mia/repos/**` | [.claude/rules/repos.md](.claude/rules/repos.md) |
| OAuth | `backend/mia/oauth/**` | [.claude/rules/oauth.md](.claude/rules/oauth.md) |
| Project memory | `backend/mia/memory/**` | [.claude/rules/memory.md](.claude/rules/memory.md) |

## Commands
All through `infra/scripts/gate <command>` ([commands](docs/development/commands.md)): `next` · `next --list` · `verify:task [targets]` (K1) · `verify:batch` (K2) · `verify:smoke` (phase end) · `docs:check` · `blueprint:check` · `invariants:check`.

CI runs only on GitHub's standard hosted runner (never a self-hosted one) and only by manual dispatch; the merge gate is local K2.

## Execution
Session start: `/isler` (chain plan). Execution: `/faz zincir` or `/faz <P..>` — contract in [docs/development/workflow.md](docs/development/workflow.md). Verification layers: [verification.md](docs/development/verification.md).

## Definition of Done
- **Task:** acceptance test written and passing (K1 PASS; on a critical path also the area gate) · docs updated per [doc-protocol](docs/development/doc-protocol.md) · a panel or system change carries its MCP tool, [panel-parity](docs/mcp/panel-parity.md) row, `docs/mcp/tools.md` and instructions update (R-MCP) · checkbox `[x]` + one `RUNLOG.md` row · local commit `<type>(<scope>): <summary> (P<n>.<nn>)`, English, no AI attribution.
- **Phase:** K2 (`verify:batch` + `verify:smoke`) PASS · no open in-scope blocker/major review finding · TODO status summary + RUNLOG phase row · git flow.

## Source precedence
The owner's explicit instruction > security (S), product (U) and data (V) invariants > ADRs > `TODO.md` > this file > `docs/` > the frozen blueprint. On a conflict, do not choose silently: open an ADR or a TODO task.

## Prohibitions (not machine-enforced)
- A checkbox without evidence; a verification that could not run without `NOT RUN` + reason.
- Skipping tests, lowering thresholds, deleting invariant tests.
- Editing the frozen blueprint or its drafts (deviation = ADR); editing the vendored scripts `next_task.py`, `doc_budget.py` (re-copy from the skill instead).
- Doing work that needs external authority (accounts, payments, domains, public posts, repo visibility, real ad-account writes) — add it to the manual table in `TODO.md`.
- Adding metrics, dashboards, chat, notifications or an SDK "just this once" (U-01, D-07, D-20).
- Using real credentials or customer data in fixtures, logs or commits; fixtures are redacted by `mia dev record`.
- Writing to a real ad account outside the approved flow, even for testing (use fake APIs; K4 rows for real accounts).
