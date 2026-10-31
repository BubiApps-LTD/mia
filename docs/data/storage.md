# Storage, layers and retention

> Last updated: 2026-10-31 — P3.14 · Source: blueprint §8.1, §8.2, §8.9 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Why DuckDB + Parquet + SQLite (D-03)

| Requirement | How it is met |
|---|---|
| Analytical workload: funnel, cohort, campaign × day × country | DuckDB is columnar and vectorized. For these queries it is 10-100 times faster than row-based Postgres, and it stores data much more compactly. |
| Easy self-hosting | No separate server; one file and one folder |
| Dated, orderly raw archive | Hive-partitioned Parquet: source/stream/account/date. The folder structure is readable on its own. It can also be opened with other tools (Python, Spark, ClickHouse). |
| Historical versions | Each pull is a separate file; `hist` views |
| Application state (OLTP) | SQLite: small and frequent writes, WAL |
| Large deep mode data | Parquet partition pruning + DuckDB's out-of-core execution |

**Rejected:**

- **Postgres:** Requires an additional service; slow for analytical queries.
- **ClickHouse:** Additional service, high RAM requirement; unnecessary at single-user scale.
- **NoSQL:** Does not fit the need for relational joins and analytical SQL.
- **DuckLake:** Time travel is nice, but it takes ownership of the files and does not work with an encrypted catalog. v1 uses plain hive Parquet; DuckLake is a deferred decision.

## Layers

| Schema | Contents | Agent access |
|---|---|---|
| `raw` | Views over lake files (one `raw.<source>__<stream>` per stream), all pulls, raw columns | Read (for debugging and special needs) |
| `core` | Normalized, replacement rule applied (V-02), common schema; **the agent's main workspace** | Read |
| `hist` | All pull versions of facts (`*_versions`) and SCD2 history of entities | Read |
| `link` | Cross-source matches and attribution claims | Read |
| `meta` | Catalog, column dictionary, pull records, stream status, source caveats, coverage | Read |
| `state` (SQLite, not ATTACHed) | Secrets, proposals, settings | **None** (S-02) |

## Lake writer

Implementation: `backend/mia/lake/writer.py` (P1.04, PyArrow per [ADR-0028](../architecture/adr/0028-pyarrow-and-600-mb-image-limit.md)); only the writer process calls it (T-01).

- `LakeWriter(<data dir>/lake).write_pull(meta, schema, batches)` streams Arrow batches into ZSTD Parquet at `source=<source>/stream=<stream>/account=<account>/month=<YYYY-MM>/pull=<pulled_at>-<uuid>.parquet`: one file per pull and month partition. The month comes from the `source_date` column (a date, never null), or from `pulled_at` for streams without one. Source and stream names match `[a-z][a-z0-9_]*`; the account id is percent-encoded.
- Every row gets `source`, `stream`, `account_id`, `pulled_at` (UTC), `pull_id` and `source_revision` (the source's own column if present, else the pull's); these names and `project_id` are rejected in a connector schema (V-02, U-09).
- Files are written as `.<name>.tmp`, fsynced, made read-only (`0440`) and renamed; the pull manifest entry (`_manifest/source=…/stream=…/account=…/pull=….json`: window, revision, `complete`, API version, content hash, rows, status, files with size and SHA-256) is committed last the same way. Only files listed in the manifest are visible; a failed pull removes its own files and `sweep()` removes crash leftovers (temporary and unlisted files). Committed files are never rewritten (V-01).
- **No file for unchanged content (V-08):** a complete pull whose content hash (SHA-256 of the Arrow schema and the IPC serialization of the batches as delivered) equals the newest earlier complete pull of the same source, stream, account and window is recorded as `unchanged` with `same_as` and writes no file. An empty complete pull is an explicit `empty` record. An incomplete pull (`complete = false`, truncated pagination) is written but is never a baseline and never published (P1.05).

## Replacement rules (V-02)

Implementation: `backend/mia/lake/replacement.py` (P1.05); `replacement:test` runs its cases against it.

- `resolve(rule, pulls, as_of)` takes the scoped pulls of one stream (`pull_id`, `scope`, `source_revision`, `pulled_at`, `complete`, rows as (key, value)) and returns `core`, the retracted rows with `retracted_at`, and every version with its validity interval ([hist layer](hist-layer.md)).
- `append`: every row of every complete pull. `keyed_upsert`: per (scope, key) the row of the winning pull; absent keys keep their older row. `replace_scope`: the winning pull replaces the scope in full; a complete pull without rows is an explicit empty scope.
- Winner precedence is (`source_revision`, `pulled_at`, `pull_id`), so a stale out-of-order download never wins; a pull without a revision ranks by `pulled_at`. Incomplete pulls are dropped before anything else and never reach `hist`. `as_of` keeps only pulls with `pulled_at <= as_of`, which equals the versions whose interval is open at that instant.
- `retracted_at` (`replace_scope` only) is the `pulled_at` since which the row's (scope, key) has been absent from `core`, never earlier than the row's own pull; a key that comes back is not retracted.
- Manifest helpers: `publishable(records)` keeps complete pulls only; `data_pull_id(record)` points an `unchanged` pull at the `same_as` pull holding its rows, while the `unchanged` pull keeps its own `pulled_at` and revision for precedence.

## Warehouse builder

Implementation: `backend/mia/warehouse/` (P1.06): `graph.py` (model graph), `builder.py` (runs), `raw.py` (`raw` views, rebuild). `warehouse:rebuild` runs against it.

- **Models:** `warehouse/sql/<layer>/<table>.sql` builds `<layer>.<table>` (`core`, `hist`, `link`, `meta`): one SELECT with a leading `-- grain:` / `-- keys:` header and an optional `-- partition: <key column>`. Inputs are the `<schema>.<table>` references of the SQL (comments and strings ignored); references to other models are the graph edges, anything else (`raw.<source>__<stream>`, tables written from Python) is an external input. Order is topological with ties by name. Load fails on a cycle, a missing header, a partition column outside the keys, a model reading its own table, and clocks or randomness (`now()`, `current_timestamp`, `random()`, `uuid()`, `nextval()`…; T-04).
- **Partition-local models:** `-- partition: c` promises that the rows with one value of `c` depend only on the input rows with the same value of `c`. Such a model is updated by deleting and re-inserting only the changed values, computed from all of its input rows for those values (never from the new rows alone). Without the header a model is rebuilt in full whenever an input changes.
- **Runs:** `build(conn)` creates every table from scratch. `run(conn, changes)` takes changed relations → changed partition values (or `ALL`) and walks the graph once: untouched models are skipped, recomputed partitions (or a full rebuild = `ALL`) propagate downstream. A model whose input does not exist yet (a stream without a published pull) waits together with its dependents and is created by the first run after it appears. Every run is one transaction; a failing model leaves the previous tables. The builder adds no build metadata to the tables, so full = incremental for every split of the raw data.
- **`raw` views:** `attach_lake` creates `raw.<source>__<stream>` over the Parquet files of the complete pulls (an `unchanged` pull reads its `same_as` pull's file once; truncated pulls are never visible). It also writes `raw.published_pulls`, one row per complete pull with its own `pulled_at`, `source_revision`, window and `data_pull_id` (the pull holding its rows). `replace_scope` models rank these pulls per account day, not the rows: an `empty` pull replaces every day of its window, and an `unchanged` pull ranks with its own revision and time while its rows come from `data_pull_id`.
- **Project model (P1.08, U-09):** `backend/mia/warehouse/projects.py` `publish_projects(conn, snapshot)` copies the project model of `state.sqlite` into `core.projects`, `core.connections` (no credential column) and `core.project_bindings` in one transaction and returns the tables whose content changed as `ALL`; passing that to `run` rebuilds `link.campaign_app` and everything downstream. Fact models derive `project_id` by joining `link.campaign_app` (never from raw), so a re-bound campaign's whole history moves, incrementally and on a rebuild alike ([core tables](core-tables.md), [link layer](link-layer.md)).
- **`mia rebuild-warehouse`:** builds `<data dir>/mia.duckdb` from the lake from scratch into a temporary file and renames it over the old one (a corrupt file is replaced, a failure leaves the old one); it refuses while the writer process holds the file (T-01). It publishes the project model of `state.sqlite` before the models. After a successful build it publishes the warehouse as the next generation (`publish_warehouse`, `published/gen-<n>.duckdb`) and switches the pointer, so the MCP server answers from the rebuilt data without a restart (J-01, P3.14). Models are read from the packaged `mia/_warehouse_sql` when present, else from `warehouse/sql` of the source tree; wheel and image ship them since the first model (`link.campaign_app`, P1.08).

## State database (`state.sqlite`)

- `<data dir>/state.sqlite` (`$MIA_DATA_DIR`, `/data` in the image), created `0600`; SQLite in WAL mode with `synchronous = NORMAL`, foreign keys on and a 5 s busy timeout. Code queries it through SQLAlchemy Core (`backend/mia/state/schema.py`).
- Schema changes are Alembic revisions in `backend/migrations/versions` (shipped in the wheel as `mia/_migrations`), forward-only (T-05): `downgrade` only raises. Each revision runs in one transaction with its `alembic_version` update, so a failed or interrupted upgrade leaves the previous revision intact and the next start resumes.
- The app upgrades the database to the head revision on startup, before serving; `mia` CLI commands that open it do the same. A database written by a newer version (unknown revision) stops startup instead of being downgraded.
- Tables at revision `0001`: `settings` (key, JSON value, `updated_at`) and `vault_records` (sealed credentials, [secrets](../security/secrets.md)). Revision `0002` (P1.10) adds the scheduler's `jobs` (queue; one active job per dedupe key), `stream_schedule` (`next_due` per stream) and `gaps` (the records behind `meta.gaps`), see [connector framework](../connectors/framework.md#scheduler). Revision `0003` (P1.08) adds the project model: `projects` (aliases as a JSON list), `connections` (`level` account/project, `owner_project_id` only for project-level; the credential stays in `vault_records`) and `project_bindings` (project × connection × `selector_type`/`selector_value`, `method` auto/manual; one project per campaign and connection). `mia.state.projects.ProjectStore` refuses a binding of a project-level connection to another project and moves a campaign with `assign_campaign`. Revision `0004` (P1.09) adds `generations` (`n` never reused, file name, size, `published_at`, `pruned_at`) and the single-row `current_generation` pointer; `mia.state.generations.GenerationStore.record_and_switch` writes both in one transaction. Revision `0005` (P3.02) adds `mcp_tokens` (token ID, name, SHA-256 of the token only, scopes as a JSON list, `all_projects`, `created_at`, `revoked_at`) and `mcp_token_projects` (the projects of a restricted token), see [MCP server](../mcp/server.md#authentication). Revision `0006` (P3.09) adds the token's table access to `mcp_tokens`: `tables` (JSON list of `<schema>.<table>`, NULL = every table) and `user_level_tables` (1 by default), and the `settings` key `mcp.hash_key` holds the per-installation key of the consistent MCP hash ([exposure policy](../mcp/sandbox.md), S-10). Revision `0007` (P3.12) adds the MCP audit `mcp_calls` (one row per tool call: `called_at`, `token_id`, `tool`, `arguments` JSON summary with the full SQL text, `duration_ms`, `row_count`, `error`; no secret in any field), see [MCP server](../mcp/server.md#audit-and-observability). Proposals and the action audit log arrive as new revisions with their tasks.
- **Published generations (P1.09, T-01):** `mia.warehouse.generations.GenerationPublisher` publishes `<data dir>/published/gen-<n>.duckdb` from the writer's connection (`ATTACH` of `.gen-<n>.duckdb.partial` + `COPY FROM DATABASE` on its own cursor, fsync, rename, folder fsync, then the pointer switch); one publish at a time, a request during a publish is coalesced into one follow-up; after each publish it deletes generations beyond the newest 2 unless the pointer names them or the query worker has them open. A `gen-<n>` file left by a crash before its switch is never reused or pointed at. The query worker (`python -m mia.warehouse.worker`, started and restarted by `mia.supervisor.QueryWorkerSupervisor`) opens only the generation the pointer names ([process model](../architecture/overview.md#process-model)).
- `migrations:test` upgrades the previous release's fixture ([gates](../development/gates.md)).

## Retention and size

- **Default:** The raw and normalized layers are retained indefinitely.
- **Deep mode Firebase events:** Default 25 months, configurable in the panel (setting `retention.deep_mode_months`, whole number >= 1, in `state.sqlite` `settings`; panel P2.09). Deletion is recorded according to V-01.
- **Compaction (V-08, on by default):** For months whose windows have closed, pull files are merged in the background into one file per month (new object + manifest record; content and version information are preserved). No new file is written for a pull whose content is identical to the previous pull; "unchanged" (content hash) is recorded in `meta.pulls`. Reducing the intermediate versions in `hist.*_versions` is optional (`mia compact --versions`); per ADR-0026 it drops only never-visible versions, so the intervals of kept versions do not change.

Implementation (P1.15): `backend/mia/lake/manifest.py` (records and `LakeIndex`), `compaction.py`, `maintenance.py`; `backend/mia/state/settings.py`; `backend/mia/warehouse/lakemeta.py`.

- **Records:** next to the pull manifest, a compaction record (`_manifest/source=…/stream=…/account=…/compact=<at>-<uuid>.json`: month, the new file with size and SHA-256, the replaced paths, the pull ids, `versions`, `dropped_rows`, `thinned`) and a retention record (`_retention/retention=<at>-<uuid>.json`: setting, months kept, deleted months and paths, row and byte counts, never content). All are write-once (tmp → rename). `LakeIndex` derives the live files: the files of every pull and compaction record minus the ones a later compaction replaced or a retention record removed. `raw` views, `visible_files` and `sweep` follow it; pull records are never rewritten.
- **Compaction** (`Compactor.compact`, `mia compact`): per source, stream, account and month whose last day plus the stream's restatement window (default 31 days) lies before today, the live files of the complete pulls and the month's earlier compaction file are merged into `month=<YYYY-MM>/compact=<at>-<uuid>.parquet` with every row and provenance column. The record is committed first; the replaced files then stop being live but stay on disk, because an existing warehouse and every published generation read them through `raw` views with explicit paths. `release_replaced(lake, in_use)` deletes them once no reader names them: the daily `lake_maintenance` job (`run_maintenance`, after compaction and retention, so the replaced originals of a month retention removed go too), `mia compact` and `mia rebuild-warehouse` call it with `lake_files_in_use(data_dir)` (the files the views of `mia.duckdb` and `published/*` read) and keep everything while one of those files is held open by another process. `sweep` never deletes them. Truncated pulls are never merged. A later pull for a closed month writes its own file and is merged by the next run. `raw`, `core`, `link` and `meta.pulls` are the same before and after.
- **`--versions`:** under the stream's declared rule (`replace_scope` scope or `keyed_upsert` key, revision order as in the `core` model; demo rules in `mia.demo.generator.VERSION_RULES`, connectors from their stream declarations) the rows of versions that never won their unit are dropped, such as a stale out-of-order download. A pull is judged only against the pulls of the same month (a subset can only make a version look visible), `append` streams and holders of an `unchanged` re-pull keep every row, and streams without a declared rule are left alone. Pulls that lost rows are listed as `thinned` and are never an `unchanged` baseline again.
- **Retention** (`apply_retention`): for the deep mode event streams (`DEEP_MODE_STREAMS`, the C-07 BigQuery bridge `events` stream), whole months whose last day is before today minus the setting are deleted after the retention record is committed. A pull whose files were removed is no `unchanged` baseline either.
- **Background run:** the scheduler queues a `lake_maintenance` job once a day (priority 30) when the writer registers `maintenance_handler`; `run_maintenance` compacts unless `lake.compaction` is false, then applies retention.
- **`meta.pulls` / `meta.retention_log`:** published from these records by every warehouse rebuild ([meta layer](meta-layer.md)).
- **Size estimate** (to be validated with SP-12):
  - Ad, revenue and store data: hundreds of MB per app per year.
  - Deep mode: ~60-150 bytes per event in ZSTD Parquet. 1M events per day (the daily export limit of a standard GA4 property) ≈ ~2-4 GB per month; larger volumes only on properties without that limit (GA4 360).
