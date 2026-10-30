# C-03 Superwall

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Query API:** Read-only ClickHouse SQL is sent to `POST https://api.superwall.com/v2/organizations/{org}/query`.
  - Available on all plans. Limit of 300 s and 20 GB read per query.
  - Tables: `sw.events_rep` (raw SDK events), `open_revenue.attributed_events_by_ts_rep` (transactions), `sw.subscription_status_rep`, `sw.user_attributes_rep`, `sw.user_aliases_rep`, `sw.applications_rep`, hourly summaries.
  - Some tables require `FINAL` to get the most current row version.
- **Strategy:** Hourly incremental pull. Timestamp watermark + 48-hour overlap; deduplication by event ID. History is pulled in date chunks that stay under the 20 GB limit.
- **Webhooks v2:** Through Svix, optional, and only if there is a public URL.
- **Note:** Superwall's hourly summary tables are the source's own aggregation; they carry the `vendor_computed` label.
