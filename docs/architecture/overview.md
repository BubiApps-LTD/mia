# System architecture

> Last updated: 2026-12-13 — P17 review r1 (warehouse.lock); 2026-12-09 — P16.08 (human links in state.sqlite); 2026-11-02 — P10 review rx · Source: blueprint §7.1, §7.2, §7.3, §7.4, §7.5, §7.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Overview

```
                      ┌───────────────────────── MIA container (single process) ──────────────────────────┐
 Ad networks    ───►  │  Scheduler ─► Connectors ─► Lake writer ─► /data/lake (Parquet, append-only)      │
 Stores         ───►  │                                     │                                             │
 Revenue/paywall ──►  │                                     ▼                                             │
 GA4 / BigQuery ───►  │                         Warehouse builder (SQL models)                            │
 Ad revenue     ───►  │                                     ▼                                             │
 MMP / FX       ───►  │                     /data/mia.duckdb  (core · hist · link · meta)                 │
                      │                                     ▲                                             │
 GitHub repos   ───►  │  Repo sync ─► /data/repos (shallow clone)                                         │
                      │                                     │                                             │
                      │  MCP server (/mcp) ◄────────────────┼──── Agents (Claude, ChatGPT, Cursor…)       │
                      │  Panel API + React panel (/)  ◄─────┘──── User (browser)                          │
                      │  Action engine ─► (approved) write ─► Ad networks                                 │
                      │  State: /data/state.sqlite (settings, encrypted secrets, jobs, proposals, audit)  │
                      └───────────────────────────────────────────────────────────────────────────────────┘
```

## Components

| Component | Responsibility | Note |
|---|---|---|
| **Scheduler** | Runs streams on schedule while respecting per-source rate limits; advances backfill chunk by chunk; runs gap scans | In-process asyncio; job queue in `state.sqlite` (D-04) |
| **Connectors** | Source-specific authentication, discovery, pull and (where available) write | Common contract [§9](../connectors/framework.md) |
| **Lake writer** | Atomically writes pull results as Arrow → Parquet (ZSTD) into a hive-partitioned folder; records a pull manifest | A file is not visible until the write completes (tmp → rename) |
| **Warehouse builder** | Incrementally updates the `core`, `hist` and `link` layers by running the models under `warehouse/sql/` | Per-model dependency graph; only changed partitions are rebuilt |
| **Catalog** | Data dictionary: for each table and column, its description, grain, keys, sources, restatement window, caveats | `warehouse/catalog/*.yaml` → `meta.*` |
| **MCP server** | Agent interface; MCP spec 2026-07-28 (+ 2025-11-25 compatibility), streamable HTTP | [§11](../mcp/server.md) |
| **Query worker** (separate process) | Runs agent SQL on the read-only **data generation** that the writer publishes, with its own DuckDB instance and its own limits | [§11.4](../mcp/sandbox.md), S-02, D-22 |
| **Action engine** | Proposal → validation → approval → execution → read-back → audit | [§12](../writes/approval-engine.md) |
| **Repo sync** | Updates shallow clones of GitHub repos; search and read | [§13](../integrations/github.md) |
| **Panel** | React SPA; static files served by FastAPI | [§14](../panel/panel.md) |
| **Vault** | Stores credentials with envelope encryption | [§15.3](../security/secrets.md) |
| **CLI (`mia`)** | `init`, `backup`, `restore`, `rotate-key`, `reset-password`, `rebuild-warehouse`, `doctor`, `demo` | Run inside the container: `docker exec mia mia …`. Built: `init`, `doctor` ([diagnostics](../operations/upgrade-diagnostics.md#diagnostics)), `rotate-key`, `reset-password` ([panel](../panel/panel.md#password-reset)), `rebuild-warehouse` ([storage](../data/storage.md#warehouse-builder)), `demo` ([testing](../connectors/testing.md)), `mcp-token` ([MCP server](../mcp/server.md#authentication)), `mcp-calls` ([MCP audit](../mcp/server.md#audit-and-observability)), `mcp-stdio` and `mcp-bundle` ([local bridge](../mcp/server.md#protocol-and-connection)) |

## Process model

- **Two processes, one container (T-01, D-22).** DuckDB settings (`memory_limit`, `threads`, `enable_external_access`, `allowed_directories`, `lock_configuration`, `max_execution_time`) are **global** for a DuckDB instance; separate limits and sandboxing per connection are not possible (verified on 2026-10-30). Therefore:
  - The **writer process** (API, scheduler, connectors, lake writer, warehouse builder) is the sole owner of `mia.duckdb`.
  - After each successful warehouse run, the writer publishes a consistent **published generation** of `core/hist/link/meta` (`/data/published/gen-<n>.duckdb`: `ATTACH` of a hidden partial file + `COPY FROM DATABASE` from a transaction snapshot, so warehouse writes continue during the copy; then fsync and rename; [ADR-0025](adr/0025-sp01-generation-publish-and-worker-settings.md)) and atomically switches the "current generation" pointer in `state.sqlite`. A worker cannot open `mia.duckdb` itself, not even `READ_ONLY`, while the writer holds it (file lock), which is why generations exist.
  - The **query worker process** (under a supervisor, in the same container) opens the current generation `READ_ONLY`; it runs with its own `memory_limit`, `threads`, `max_execution_time` values and locked security settings. Access to raw Parquet is possible only through `allowed_directories = lake root`.
  - Old generations are deleted once no query is using them (by default, the last 2 generations are kept).
  - If the worker crashes (OOM), the writer and ingestion are not affected; the supervisor restarts it.
  - Code (P1.09): `mia.warehouse.generations` (publish, retention), `mia.state.generations` (pointer), `mia.warehouse.worker` (the worker process: JSON lines on stdin/stdout, settings in the ADR-0025 order) and `mia.supervisor.QueryWorkerSupervisor` (one query at a time, reopen when the pointer moves, restart after a crash or a missed deadline, scrubbed environment without `MIA_*` variables). The sandbox pre-check and timeout (`mia.mcp.sandbox`, P3.04) and the project scope of the compiler (P3.05) sit in front of the worker; the admission limit of 2 arrives with the MCP server.
- **Resource budget:** Within the container limits (cgroup), the writer and the worker each get their own `memory_limit`/`threads` (default for the worker: 40% of RAM and half of the cores). The worker has a concurrent query admission limit in front of it (default 2) ([§17](../operations/performance.md)).
- **Asynchronous I/O:** Connectors use `httpx` (async). CPU-heavy transformations run inside DuckDB.
- **Scale escape hatch:** DuckDB 2.0's "Quack" client/server protocol and a ClickHouse adapter are deferred decisions ([§23.2](../../ARCHITECTURE.md)).

## Main data flows

1. **Pull:** Scheduler → connector `fetch(stream, window)` → Arrow batches + metadata → lake writer → `meta.pulls` record.
2. **Modeling:** New pull → the warehouse builder incrementally runs the relevant models → `core` (views and tables with the V-02 replacement rule applied), `hist` (versions), `link`.
3. **Query:** Agent → MCP `sql_query` → sandbox → DuckDB → result + provenance.
4. **Live read:** Agent → `live_entity_get` → connector → source API → result (also recorded into `hist`).
5. **Write:** Agent → `actions_propose` → action engine (live state + guardrails) → panel approval → execution → read-back → audit → targeted re-pull of the relevant stream.

## Network, ports and access

- The container exposes a single port: `8790` (panel, panel API and `/mcp`).
- **Default bind:** `127.0.0.1:8790`. Local clients (Claude Code, Cursor, Codex, Gemini CLI) connect directly.
- **Remote access** (claude.ai, ChatGPT, another machine) is the user's choice. Documented options ([remote access](../operations/remote-access.md)):
  - Automatic HTTPS with Caddy (compose profile `public`)
  - Cloudflare Tunnel
  - Tailscale Funnel
- For remote access, S-03, S-06 and S-09 are mandatory.
- The MCP SDK's host validation (`transport_security` allowed host list) is filled automatically from the "public URL" set in the panel. Otherwise the SDK returns 421 on real hostnames.

## Directory layout (data volume)

```
/data
├── lake/                         # Raw layer (V-01): append-only Parquet
│   └── source=<connector>/stream=<stream>/account=<acct>/month=<YYYY-MM>/pull=<pulled_at>-<uuid>.parquet
│       # one file per pull; source_date as a column (no per-day folders → no small-file explosion)
├── mia.duckdb                    # core · hist · link · meta (+ WAL); optionally encrypted (D-12)
├── published/gen-<n>.duckdb      # Read-only generations for the query worker (newest 2 + in use)
├── tmp/query-worker/             # The worker's private spill folder (never under lake/)
├── state.sqlite                  # Settings, encrypted secrets, job queue, proposals, audit log, single-use human links
├── service.lock                  # Empty; the running service holds a shared flock on it (mia restore refuses)
├── warehouse.lock                # Empty; every rebuild + publish of mia.duckdb holds an exclusive flock (one build at a time)
├── repos/<owner>/<repo>/         # Shallow git clones
├── exports/                      # Local staging copy of the sources' bucket files (temporary; cleaned up)
├── backups/                      # Local automatic backups (retention count is configurable)
└── logs/                         # Rotating logs (secrets redacted)
/run/secrets/mia_master_key       # Master key: separate file, 0400 (S-01)
```
