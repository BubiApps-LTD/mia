# Scenario registry and gates

> Last updated: 2026-10-30 — P0.09 · Source: blueprint §19.2, §19.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Scenario registry

| Scenario | Journey | Phase where it is a gate |
|---|---|---|
| `scn_install_demo` | J-01 | P3 |
| `scn_connect_source_fixture` (with a fixture server for each connector) | J-02 | P4 |
| `scn_app_registry_mapping` | J-03 | P2 |
| `scn_project_isolation` | J-12 | P3 (query), P9 (write) |
| `scn_agent_troas_data_path` (the MCP client finds the tables needed for Q-01 in the demo data, queries them and gets provenance) | J-04 | P7 |
| `scn_propose_approve_execute` (fake ad API; staleness, guardrail, read-back, rollback) | J-05 | P9 |
| `scn_funnel_with_repo` (GA4 fixture + repo fixture) | J-06 | P8 |
| `scn_expired_credential_recovery` | J-09 | P4 |
| `scn_backup_restore_upgrade` (restore after the original volume is destroyed; crash between ingestion steps) | J-10 | P10 (before P11) |
| `scn_as_of_query` | J-11 | P7 |
| `scn_oauth_remote_client` (write tools cannot be reached with a read-only token) | — | P10 |
| `eval_agent_pack` (a fixed agent answers questions Q-01…Q-08 over MCP on the demo data; an external evaluator compares the numbers with the known truths; expected refusal on unsupported questions) | J-04, J-06, J-07 | P11 |

## Gates and their evidence

When each gate is created, it is proven **once** that it turns red on a deliberate violation (RUNLOG entry).

| Gate | What it enforces |
|---|---|
| `metrics:guard` | U-01: forbidden column names (`roas`, `ltv`, `arpu`, `cpi`, `cpa`, `ctr`, `cvr`, `retention`, `churn`, `score`, `signal`, `forecast`, `predicted`…) and division/ratio expressions between columns in `warehouse/sql` and `catalog`. Exception: a `vendor_computed` source field that is explicitly marked in the catalog. Implementation (`infra/scripts/metrics_guard.py`): identifiers are split into word tokens (`d7_ROAS`, `churnScore`, `daily_roas` all fail); comments and string literals are ignored; a division passes only when the divisor is a numeric literal (unit conversion such as `amount_micros / 1000000`); the exception is per table: model `warehouse/sql/<layer>/<model>.sql` is table `<layer>.<model>`, and its catalog file (`table:` key, else the file path) must list the column with `vendor_computed: true`. Ratio expressions have no exception; catalog `expression`/`formula`/`sql`/`derivation` values are scanned too. Data-retention names (`retention_days`, `retention_policy`, `retention_until`) are operational and allowed. |
| `writes:guard` | U-02/S-05: executor call graph; no approval/execution tool in the MCP tool list. Implementation (`infra/scripts/gate writes:guard`): two import-linter contracts in `backend/pyproject.toml` — `writes-executor-only-from-approval` (protected: only `mia.actions.approval`, home of `ApprovalService`, may import `mia.actions.executor`) and `writes-mcp-no-approval` (forbidden: `mia.mcp` may not import the approval service or the executor, not even indirectly) — then `backend/tests/gates/test_writes_guard.py`: the tool names of the `mia.mcp.tools` registry contain no approve/approval/apply/execute/execution/executor/dispatch word token (snake_case or camelCase), and both contracts are re-run against a throwaway package tree with a planted import and must fail. Scenario tests (`scn_propose_approve_execute`) join in P9.03. |
| `sandbox:test` | S-02/T-01 malicious query set. Implementation (`backend/tests/gates/test_sandbox.py`, P0.09): only `mia.lake`, `mia.warehouse` and `mia.mcp.sandbox` may import `duckdb` (AST scan, `importlib`/`__import__` included); a corpus of 58 hostile queries in 7 categories (file reads, extensions, multiple statements, configuration, writes, system catalog/catalog-qualified/dynamic SQL, runaway CTEs and memory blowups) must be rejected by `mia.mcp.sandbox.precheck` once the package exists (P3.04), and is proven to catch a permissive and a keyword-blocklist pre-check. |
| `secrets:test` | S-01: log redaction; secret scanning in API and MCP responses; gitleaks. Implementation (P0.09): `infra/scripts/gitleaks_scan.py` scans the git history and a snapshot of the working tree (tracked plus untracked, non-ignored files) with gitleaks v8.28.0 (binary on PATH, else the pinned container image with `--network none`; exit 3 = NOT RUN fails the gate), then `backend/tests/gates/test_secrets.py` plants canary secrets in the environment, starts the app, calls every parameterless GET route and scans response bodies and headers, log records (DEBUG and up), tracebacks, stdout/stderr and the MCP tool list for each canary in plain, URL-encoded, hex and base64 (any alignment) form. Probes: an echo route, a base64 log line and an exception message are caught; gitleaks fails on a planted token. P1.01 adds vault redaction, P3 MCP responses. |
| `egress:test` | U-05/S-11: no outbound connections in demo mode; calls and redirects outside the allowlist are rejected on the connector, git, gRPC and OAuth paths. Implementation (`backend/tests/gates/test_egress.py`, P0.09): network path inventory — no `mia` module imports `socket`, `ssl`, `http.client`, `urllib.request`, `urllib3`, `httpx`, `requests`, `aiohttp`, `grpc`, `websockets`, `smtplib`, `ftplib`, `xmlrpc.client` or `subprocess` unless its package is listed in `NETWORK_PATHS` (empty until P1.11/P8/P10); a socket guard blocks and records every connect and DNS lookup while the app starts and every parameterless GET route is called (must be none). Probes: planted imports and three planted outbound routes are caught. P1.11 adds the connector `egress_domains` cases. |
| `ssrf:test` | S-11: private address, redirect and DNS rebinding attempts in CIMD and download URLs are rejected. Implementation (`backend/tests/gates/test_ssrf.py`, P0.09): 43 hostile URLs and 6 hostile redirect hops against the policy in `mia/net/ssrf.py` (https only, no user info, no non-canonical numeric hosts, every resolved address public including IPv4 embedded in IPv6, one resolution with pinned addresses, credentials forwarded only to the same host and port); public URLs must pass; the corpus is proven to catch a naive prefix checker. P10.02 runs it against the CIMD fetcher and download URLs. |
| `erasure:test` | V-01 exception: after erasure, no record remains in the lake, core, cache, evidence or logs; it does not come back after a restore or a re-pull |
| `replacement:test` | V-02: missing row, truncated pagination, out-of-order download, empty scope, `as_of` |
| `writes:recovery` | [§12.4](../writes/approval-engine.md) crash and ambiguous outcome scenarios; no double application |
| `mcp:budget` | [§11.4](../mcp/sandbox.md): a large query result stays under the token budget; provenance information is always at the start of the response |
| `catalog:check` | No undocumented table or column; `grain`/`keys` headers are consistent |
| `connector:contract` | [§9.5](../connectors/testing.md) |
| `warehouse:rebuild` | Build from raw from scratch = incremental build (same result) |
| `migrations:test` | Upgrade from the previous version's fixture data |
| `mcp:conformance` | Deterministic tool list, valid schemas, correct annotations, unauthenticated request gets 401, provenance attachment present |
| `instructions:lint` | Forbidden patterns in `instructions.md` and prompts (threshold numbers, "turn off/scale" decisions, formulas) |
| `repo:test` | S-04 path escape, rejected files |
| `isolation:test` | U-09: a project-scoped query does not return another project's rows (two projects in the fixture, a shared account connection); escape attempts through catalog-qualified names, system views and table functions are rejected; a `query_id` cannot be opened with another token/project; no leaks in sample rows, meta, sources or error messages; a proposal on another project's entity is rejected; a project-restricted token cannot request the portfolio; after reassignment, historical rows move to the new project |
| `lang:check` | U-07; panel UI files reject every accented Latin letter (P0.04) |
| `spdx:check` | ADR-0017: AGPL-3.0-only SPDX identifier in every source file (P0.04) |
| `image:size` | < 400 MB unpacked: builds `Dockerfile` as `mia:dev` and takes the larger of the inspected and the listed size (P0.05) |
| `container:check` | S-07: `deploy/compose.yaml` service `mia` runs as user 10001, `read_only`, tmpfs `/tmp`, `no-new-privileges`, not privileged, ports bound to 127.0.0.1, `mia_master_key` secret mounted, no writable mount but `/data`; `Dockerfile` is multi-stage, ends with `USER 10001`, exposes 8790 (P0.05) |
| `deps:check` | Lock files, the DuckDB version in the ADR, license compatibility (no dependency incompatible with AGPL) |
| `docs:check`, `blueprint:check`, `invariants:check` | blueprint-system standard gates |
| `ci_guard.py` | Only self-hosted runners and `workflow_dispatch` |
