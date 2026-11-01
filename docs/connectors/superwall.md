# C-03 Superwall

> Last updated: 2026-10-31 — P6.01 · Source: blueprint §10.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
