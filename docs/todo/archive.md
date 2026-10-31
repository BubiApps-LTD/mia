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
