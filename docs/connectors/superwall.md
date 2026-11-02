# C-03 Superwall

> Last updated: 2026-10-31 — P6.03 · Source: blueprint §10.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Query API:** Read-only ClickHouse SQL is sent to `POST https://api.superwall.com/v2/organizations/{org}/query`.
  - Available on all plans. Per query: 300 s, 20 GB read, 8 GB memory, 4 threads (SP-14).
  - Tables: `sw.events_rep` (raw SDK events), `open_revenue.attributed_events_by_ts_rep` (transactions), `sw.subscription_status_rep`, `sw.user_attributes_rep`, `sw.device_attributes_rep`, `sw.user_aliases_rep`, `sw.applications_rep`; aggregates `sw.events_hr_agg`, `open_revenue.paywall_open_events_agg`, `open_revenue.sdk_events_agg`.
  - `FINAL` is needed on the deduplicated tables: `sw.device_attributes_rep`, `sw.user_aliases_rep`, `sw.user_attributes_rep` and the `_rep` revenue tables.
- **Strategy:** Hourly incremental pull. Timestamp watermark + 48-hour overlap; deduplication by event ID. History is pulled in date chunks that stay under the 20 GB limit.
- **Webhooks v2:** Through Svix, optional, and only if there is a public URL.
- **Note:** Superwall's hourly summary tables are the source's own aggregation; they carry the `vendor_computed` label.

## Spike outcome (SP-14, P6.01)

Source: the Query API guide, https://superwall.com/docs/dashboard/guides/query-clickhouse (read 2026-10-31). Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **Documented:** endpoint `POST https://api.superwall.com/v2/organizations/{organization_id}/query` (GET with `query` also accepted), raw ClickHouse HTTP answer; organization API key with `data:read`; a read-only user per organization with row-level policies; the per-query ceilings above; errors 401 (token), 403 (no `data:read`), 404 (organization), 429 (no published rate, retry later), 500. Schema endpoints can be up to 5 minutes old. The guide recommends `SHOW TABLES` / `DESCRIBE TABLE` before production queries.
- **Not documented:** a retention period and any promise of schema stability or versioning. Tables also include `sw.demand_score_events_rep` and `open_revenue.attributed_events_by_experiment_rep_next`, which MIA does not pull (a vendor score and a table named as unstable).
- **Consequence for C-03 (P6.03):** the connector records each table's earliest available timestamp as the history start (`meta.caveats`), checks `DESCRIBE TABLE` against the pinned columns before each pull (missing or retyped column stops the stream; new columns stay in raw), and backs off on 429. The webhook fallback is not built; retention is measured on a real account in P6.10 (M17).

## Implementation (P6.03)

Code: `backend/mia/connectors/superwall/` (`connector.yaml`, `query.py`, `connector.py`, `fake.py`). Tests: `backend/tests/unit/test_superwall.py`.

- **Connection:** project level. Credential: `organization_id`, the organization API key (`data:read`) and `application_ids` (the project's Superwall applications, comma separated). The key sees the whole organization; MIA reads only the named applications. Each pull reads one application: the application id is the pull's account and the `superwall_app` binding (new selector type) that gives rows their project (U-09). The connection test runs `DESCRIBE TABLE` on every table read (key, scope, organization and pinned columns in one go).
- **Statements:** only `DESCRIBE TABLE` and `SELECT … FORMAT JSON` built from fixed table names, a validated application id (numeric ids unquoted for an integer column) and UTC day bounds. Time columns come back as UTC text, aggregate states finalized by ClickHouse (`finalizeAggregation`). `FINAL` on `open_revenue.attributed_events_by_ts_rep` and `sw.events_hr_agg`, not on `sw.events_rep`. One UTC day per statement (far under the 20 GB read ceiling), pages of 50,000 rows under a fixed order until a short page. `FORMAT JSON` (one object) lets the recorder pseudonymize `appUserId` in fixtures.
- **Streams** (all `replace_scope` by application day, hourly, `restatement_days: 2` = the 48-hour overlap, `max_window_days: 1`):
  - `events` (`sw.events_rep`): pinned `applicationId`, `name`, `ts`, `appUserId`, `isSandbox`, `props`; unknown columns in `extra_columns`; `event_key` = hash of application, user, name, time and properties (the guide names no event id column) → `core.paywall_events` (`paywall_open` → `paywall_view`, `paywall_close`, `paywall_decline`; placement from `$presented_by_event_name`; sandbox events and replica copies stay in raw).
  - `transactions` (`open_revenue.attributed_events_by_ts_rep FINAL`): pinned `applicationId`, `ts`, `price` (exact `DECIMAL(38,9)`), `store`, `source` (raw `revenue_source`), `integration`, `isSandbox`. Kept in raw only: the guide shows no event type or currency column, so the `core.revenue_events` mapping waits for a real answer (P6.10).
  - `hourly_summary` (`sw.events_hr_agg FINAL`): Superwall's own aggregation, kept long (hour, dimension JSON, value column, value) → `core.vendor_charts` (`chart_name` `events_hr_agg`, `resolution` `hour`, `vendor_computed`).
  - `history_start`: per application, the earliest row of each table (`ORDER BY ts LIMIT 1`) with the caveat "Superwall publishes no retention period; the earliest available row … is …" (raw `superwall__history_start` until `meta.caveats` exists). `backfill_to_lake` writes it first, then pulls day by day newest first down to that day; older days are never asked.
- **Assumption checked on every pull:** the guide does not name the time column of the revenue and hourly tables; MIA pins `ts` there too. `DESCRIBE TABLE` before each pull: a missing pinned column or a type outside its family raises `SchemaDrift` (stream stopped, `StopJob`), a new column is logged and kept.
- **Errors:** 401 `AuthError`, 403 `PermissionMissing` naming `data:read`, 404 `RequestRejected`, 429 `RateLimited` (no published rate; pace 1 request/s, 1,200/h), 500 `TransientError` after retries.
- **Not read:** `sw.subscription_status_rep`, `sw.user_attributes_rep`, `sw.device_attributes_rep`, `sw.user_aliases_rep`, `sw.applications_rep` (no documented columns; P6.10), `sw.demand_score_events_rep`, `open_revenue.attributed_events_by_experiment_rep_next`.
- **Fixture:** `tests/fixtures/connectors/superwall/2026-01-08_2026-01-10.json` (`fixture_origin: docs`, the recorder's output of the fake API) and golden `tests/fixtures/golden/superwall/raw_events.json`.
