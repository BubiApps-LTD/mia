---
paths:
  - "backend/mia/mcp/sandbox/**"
---
# Query sandbox — critical path

- Extra K1 gate: `sandbox:test` (40+ hostile queries) + `isolation:test`.
- Invariants: S-02 (agent SQL only through this sandbox), T-01 (worker reads a published generation READ_ONLY), U-09 (project scope), S-10 (`mcp_exposure`), U-03 (provenance first in every result).
- DuckDB settings are applied once when the worker instance opens, then `lock_configuration = true`: external access off, `allowed_directories` = lake root only, no extension autoload/autoinstall/community extensions.
- Pre-check with the parser: one statement; only `SELECT`/`WITH`/`DESCRIBE`/`SUMMARIZE`/`EXPLAIN`; file-reading functions rejected.
- A filtered view is not a security boundary. The permission-aware compiler rewrites logical names; catalog-qualified names, `information_schema`/`duckdb_*`, dynamic SQL and non-allowlisted functions are rejected.
- `query_id` and cached results are bound to token + project + permission version.
- `state.sqlite` is never attached.
- Details: [sandbox](../../docs/mcp/sandbox.md), [ADR-0022](../../docs/architecture/adr/0022-writer-worker-published-generations.md).
