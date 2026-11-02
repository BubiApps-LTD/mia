# TODO arşivi — kapanmış fazlar

> Taşıyan: `doc_budget.py --archive-phases`. İş kimlikleri burada yaşar; `next` arşivdeki işleri kapalı sayar.

## P1 — Core platform

- **Durum:** DONE
- **Bağımlılık:** P0
- **Amaç:** The skeleton in which data is written, modeled and read safely: vault, state, lake, warehouse, project model, writer/worker processes, scheduler, connector base, demo data and CLI.

### Tasks
- [x] **P1.01 — Vault (S-01).** Envelope encryption: per-record data key, AES-256-GCM, wrapped by the master key with `key_id`; master key file `0400`, generated on first start; secrets never logged. `secrets:test` covers redaction. Kritik yol.
- [x] ⛓P1.01 **P1.02 — mia rotate-key.** Re-wrap every data key with a new master key; optionally keep the old key for old backups; test that rotated secrets decrypt and old ones do not with a wrong key. Kritik yol.
- [x] **P1.03 — State schema and migrations.** `state.sqlite` (WAL) with SQLAlchemy Core + Alembic, forward-only; `migrations:test` upgrades a fixture of the previous version. Kritik yol.
- [x] **P1.04 — Lake writer.** Arrow → Parquet (ZSTD), hive layout of [overview](../architecture/overview.md#directory-layout-data-volume), tmp → rename, pull manifest, one file per pull, no file for unchanged content (V-01, V-08). Kritik yol.
- [x] ⛓P1.04 **P1.05 — Replacement rules (V-02).** `append` / `keyed_upsert` / `replace_scope` by source revision, explicit empty scope, truncated pagination never published, `retracted_at` in hist; `replacement:test` real. Kritik yol.
- [x] ⛓P1.05 **P1.06 — Warehouse builder.** Model graph from `warehouse/sql`, incremental runs of changed partitions, deterministic models (T-04); `warehouse:rebuild` proves full = incremental. Kritik yol.
- [x] ⛓P1.06 **P1.07 — Catalog loader.** `warehouse/catalog/*.yaml` → `meta.datasets`/`meta.columns` (additivity, `pii_class`, `mcp_exposure`); `catalog:check` real: no undocumented table or column.
- [x] ⛓P1.06 **P1.08 — Project model (U-09).** `core.projects`, `core.connections`, `core.project_bindings`, minimal `link.campaign_app`; `project_id` derived in models, never in raw; re-binding moves history to the new project (test). Kritik yol.
- [x] ⛓P1.06 **P1.09 — Writer and query worker processes (D-22, T-01).** Supervisor, published generations with atomic pointer in `state.sqlite`, keep the last 2, worker opens READ_ONLY with its own locked limits; test that a worker OOM does not stop ingestion. Kritik yol.
- [x] ⛓P1.03 **P1.10 — Scheduler.** In-process asyncio queue in `state.sqlite`: priorities, per-source buckets, backfill newest → oldest at low priority, daily gap scan into `meta.gaps` (V-06).
- [x] **P1.11 — Connector contract and base.** `connector.yaml` schema ([framework](../connectors/framework.md)), stream declaration validation (T-03), httpx allowlist wrapper (U-05) enforced by import-linter (T-07), window splitting, retry/backoff table, rate-limit buckets; `egress:test` real.
- [x] ⛓P1.11 **P1.12 — Fixture recorder and contract suite.** `mia dev record` with mandatory redaction; `connector:contract` runs against a fake connector (pagination, window split, idempotency T-02, error mapping, egress refusal).
- [x] ⛓P0.14,P1.04 **P1.13 — Demo generator v1.** 3 projects, 4 ad networks, 12 months in raw lake format, consistent IDs and claims, the deliberate traps of [testing](../connectors/testing.md), known-truths file (seeded, never computed by MIA).
- [x] **P1.14 — CLI skeleton.** `mia init`, `doctor` (redacted report of [diagnostics](../operations/upgrade-diagnostics.md)), `demo`, `rebuild-warehouse`, runnable as `docker exec mia mia …`.
- [x] ⛓P1.04 **P1.15 — Compaction and retention.** Closed months merged into one file per month with manifest (V-08), unchanged pulls recorded by content hash, `mia compact --versions`, deep-mode retention setting (default 25 months) logged per V-01. Kritik yol.

### Kabul kriterleri
- Demo data flows lake → core → catalog end to end.
- `warehouse:rebuild` equality holds; `egress:test` is green.

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```

## P3 — MCP core

- **Durum:** IN_PROGRESS
- **Bağımlılık:** P1
- **Amaç:** An agent can query the demo data through one authenticated, sandboxed, project-scoped MCP endpoint ([server](../mcp/server.md), [tools](../mcp/tools.md), [sandbox](../mcp/sandbox.md)).

### Tasks
- [x] **P3.01 — MCP mount.** `MCPServer` on FastAPI (`/mcp`, streamable HTTP, lifespan session manager), `server/discover`, deterministic `tools/list` with `ttlMs`, host validation filled from the public URL. Kritik yol.
- [x] ⛓P3.01 **P3.02 — Bearer tokens (S-03).** Panel MCP tab: create/revoke, scopes `read`/`propose`, project restriction, hash-only storage, client config snippets; unauthenticated request → 401 in every configuration. Kritik yol.
- [x] ⛓P3.01 **P3.03 — Server instructions.** `mia/mcp/instructions.md` (English, ≤ 2,500 tokens, the ten headings of [instructions](../mcp/instructions.md)); `instructions:lint` real. Kritik yol.
- [x] **P3.04 — Query sandbox (S-02).** Worker-side DuckDB settings locked, single-statement pre-check, allowed statement list, rejected file functions, timeout 30 s default / 120 s max; `sandbox:test` with 40+ hostile queries. Kritik yol.
- [x] ⛓P3.04 **P3.05 — Permission-aware SQL compiler (U-09).** sqlglot (DuckDB dialect) rewrites project-scoped logical names to filtered physical ones; rejects catalog-qualified names, system views, dynamic SQL, non-allowlisted functions; filters mixed raw pulls row-level; portfolio only with permission. Kritik yol.
- [x] ⛓P3.05 **P3.06 — Provenance and token budget (U-03).** Provenance footer first in every result, compact table text + `structuredContent`, ~8k default / ~20k max tokens, `query_id` paging bound to token + project + permission version; `mcp:budget` real. Kritik yol.
- [x] ⛓P3.06 **P3.07 — Read tools.** `mia_overview`, `projects_list`, `project_resolve` (fuzzy, returns candidates when ambiguous), `project_overview`, `catalog_list`, `catalog_describe`, `sql_query`, `sql_page`, `sync_status`, `entity_history` with schemas and annotations. Kritik yol.
- [x] ⛓P3.07 **P3.08 — Resources and prompts.** `mia://catalog`, `mia://caveats`, `mia://projects/{project_id}`; the six method prompts of [instructions](../mcp/instructions.md) passing `instructions:lint` (D-11). Kritik yol.
- [x] ⛓P3.07 **P3.09 — Exposure policy (S-10).** `pii_class`/`mcp_exposure` applied by the compiler (consistent hash, hide), per-token table allowlist, "disable user-level tables" switch. Kritik yol.
- [x] ⛓P3.07 **P3.10 — Untrusted data and conformance (S-08).** Free text from sources and repos marked as untrusted data; `mcp:conformance` (deterministic list, valid schemas, annotations, 401, provenance, injection set). Kritik yol.
- [x] ⛓P3.09 **P3.11 — isolation:test and scn_project_isolation (query side).** Two projects sharing one account connection; escape attempts, cross-token `query_id`, leaks in samples/meta/resources/errors, restricted token asking for portfolio. Kritik yol.
- [x] ⛓P3.02 **P3.12 — MCP audit.** `mcp_calls` table (no secrets) and the recent-calls view in the panel MCP tab.
- [x] ⛓P3.02 **P3.13 — mia mcp-stdio.** Local stdio bridge to the HTTP endpoint with the same bearer token, then a `.mcpb` package for Claude Desktop.
- [x] ⛓P3.07 **P3.14 — scn_install_demo (J-01).** Clean machine, demo mode → first MCP answer in < 5 min; `verify:smoke` calls every read tool.
- [x] ⛓P3.07 **P3.15 — perf:bench.** Benchmarks for the [performance targets](../operations/performance.md) on synthetic data (20 apps × 2 years): `sql_query` p95, boot time, idle memory, lake file count and open time.
- [x] ⛓P3.13 **P3.16 — Real client check (K4).** Connect Claude Code, Cursor and Codex CLI to a local demo install; add an MV row with screenshots.
- [x] ⛓P3.07 **P3.17 — Keep the EXPLAIN, DESCRIBE or SUMMARIZE prefix when `sql_query` binds params.** `bind_params` (`backend/mia/mcp/reader.py:1040`) re-renders only `precheck(sql).tree`, so `EXPLAIN SELECT ... WHERE project_id = $1` with `params=['x']` runs as a plain SELECT and returns rows instead of a plan; `DESCRIBE`/`SUMMARIZE` and `EXPLAIN ANALYZE` lose their keyword too. Keep the statement keyword when binding; test each statement with and without params gives the same kind of result. Kritik yol. Kaynak: P3 faz review.
- [x] ⛓P3.07 **P3.18 — `Caller.of` fails closed for an unknown token type (U-09).** `Caller.of` (`backend/mia/mcp/reader.py:123`) returns `projects=None` for any token that is not a `MiaAccessToken`, which `resolve_scope` reads as all projects plus the portfolio; a custom `token_verifier` passed to `create_app` that returns a plain SDK `AccessToken` can read every project. Map an unknown token type to no projects (or refuse it); test a plain `AccessToken` is refused for project and portfolio queries. Kritik yol. Kaynak: P3 faz review.

### Kabul kriterleri
- `scn_install_demo` passes.
- Real connection with Claude Code, Cursor and Codex CLI (K4, screenshot evidence).

### Doğrulama
```bash
infra/scripts/gate verify:batch
infra/scripts/gate verify:smoke
```
