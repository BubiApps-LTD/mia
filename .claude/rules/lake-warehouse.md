---
paths:
  - "backend/mia/lake/**"
  - "backend/migrations/**"
  - "warehouse/sql/**"
  - "warehouse/catalog/**"
---
# Lake, migrations and warehouse SQL — critical path

- Extra K1 gate: `warehouse:rebuild` + `migrations:test` + `metrics:guard` + `catalog:check` (+ `replacement:test` for lake changes).
- Invariants: U-01 (no business metrics), U-04/V-01 (raw is write-once; erasure and retention are the only exceptions), V-02 (provenance columns + declared replacement rule; truncated pulls never published), V-03 (UTC + `source_date`/`source_tz`), V-04 (`DECIMAL(38,9)` + currency; no FX conversion), V-08 (one file per pull, month partitions, no file for unchanged content), T-04 (deterministic), T-05 (forward-only migrations tested from the previous version's fixtures).
- Lake writes are tmp → rename; a file is visible only when complete and listed in the manifest.
- `project_id` is never written to raw; models derive it from bindings.
- Every model: one file, CTEs, `-- grain:` and `-- keys:` header; every table and column documented in `warehouse/catalog/<table>.yaml`.
- Never `SUM/AVG/ratio` into a derived column; never a `daily_roas`-style table. Source-computed values only with `vendor_computed` in the catalog.
- Details: [storage](../../docs/data/storage.md), [core tables](../../docs/data/core-tables.md), [catalog](../../docs/data/catalog.md), [invariants](../../docs/architecture/invariants.md).
