# Query sandbox

> Last updated: 2026-10-30 — P0.16 · Source: blueprint §11.4 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Where it runs:** The query worker process, on the published generation ([§7.3](../architecture/overview.md)). Only the `raw`, `core`, `hist`, `link` and `meta` schemas exist. `state.sqlite` is never ATTACHed.
- **DuckDB settings** (applied once when the worker instance is opened, then `lock_configuration = true`):
  - `enable_external_access = false`, `allowed_directories` = the lake root only
  - `autoinstall_known_extensions = false`, `autoload_known_extensions = false`, `allow_community_extensions = false`
  - `memory_limit`, `threads` ([§17](../operations/performance.md)), `max_temp_directory_size`, `max_execution_time` (query timeout)
  - Order verified by SP-01 on DuckDB 2.0.0 ([ADR-0025](../architecture/adr/0025-sp01-generation-publish-and-worker-settings.md)): open the generation `READ_ONLY` with `memory_limit`, `threads`, `max_execution_time`, `temp_directory` and the extension flags in the connect config; then `SET max_temp_directory_size` (the connect-config value is not enforced), `SET allowed_directories` (refused before the database starts), `SET enable_external_access = false`, `SET lock_configuration = true`. DuckDB adds `temp_directory` to `allowed_directories` by itself, so the spill directory is private to the worker and never under the lake root.
- **Project scope (U-09):** A filtered view alone is not a security boundary (catalog-qualified names, table functions, statistics). Therefore:
  - **Permission-aware SQL compiler:** The query is parsed (sqlglot, DuckDB dialect). Each relation and function is resolved against the allowlist. The agent can use only project-scoped logical names (`core.ad_campaigns` etc.); the compiler rewrites them into physical expressions filtered by `project_id = <project>`. Catalog-qualified names, `information_schema`/`duckdb_*` system views, dynamic SQL and functions outside the allowlist are rejected.
  - **Mixed pulls:** Account-level pulls (`raw`) that contain multiple projects are filtered **at row level** in project scope; raw streams that cannot be filtered are not visible in project scope (only in the portfolio).
  - **Cache and handles:** `query_id` and cached results are bound to the token + project + permission version; they cannot be opened with another token or project.
  - **Out-of-scope surfaces:** `catalog_describe` sample rows, `meta.*`, MCP resources, proposal evidence and error messages also pass through the project filter.
  - `scope: "portfolio"` is possible only with a token that has portfolio permission.
- **`as_of`:** With `as_of`, the compiler rewrites each `core.<table>` reference into `core_as_of.<table>(TIMESTAMPTZ '<as_of>')`, a table macro persisted in the generation that filters the `hist` versions on their validity interval ([hist layer](../data/hist-layer.md), [ADR-0026](../architecture/adr/0026-sp07-as-of-validity-intervals-and-table-macros.md)). The macros are allowlisted only through this rewrite; agents do not call them by name. No session variable is used (a forgotten variable returns an empty result silently).
- **SQL pre-check:** Single-statement check with the parser. Only `SELECT`/`WITH`/`DESCRIBE`/`SUMMARIZE`/`EXPLAIN` are allowed. `COPY`, `ATTACH`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`, `CREATE`, `INSERT`, `UPDATE`, `DELETE`, `EXPORT`, `CALL` are forbidden. File reading functions (`read_*`, `glob`) are rejected.
- **Limits:**
  - Timeout: default 30 s, maximum 120 s. The locked `max_execution_time` is the instance-wide ceiling (120 s); a shorter per-query timeout uses `interrupt()` from the worker (the setting cannot change after the lock).
  - **Token budget** (clients truncate large output; the Claude Code default is 25,000 tokens): the row count is adjusted so that the response fits in ~8,000 tokens by default and in ~20,000 tokens at most; the remainder is paginated by tokens with `query_id`, and a "filter/aggregate in SQL" warning is returned.
  - A short form of the provenance information is **at the start of the response**; truncation does not drop it.
  - The result is returned as text, as a compact table (CSV-like); a full text copy of the JSON is not repeated. For clients that support `structuredContent`, a structured result is also provided.
- **Provenance footer:** Each result adds the tables it touches (from plan analysis), the `meta.streams` freshness of those tables and the related `meta.caveats` records (U-03).
- **Evidence:** In the `sandbox:test` gate, more than 40 malicious queries (file reads, extension loading, multiple statements, infinite-loop CTE, memory blowup) must be rejected.
