# C-16 Tenjin

> Last updated: 2026-10-31 — P6.01 · Source: blueprint §10.18 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Reporting Metrics API:** The token is created with the "Reporting Metrics API" permission. Endpoints (SP-15): `GET https://api.tenjin.com/v2/reports/{spend,ad_revenue,skan_ad_network,sk_ad_network,skan_apple}`; saved reports under `/v2/saved_reports`. The blueprint's table names (`app_report`, `campaign_report`…) are not the current API.
  - API access on the free plan is not stated per plan; detected with a test call.
  - Restatement: 7 days, cohort tables 37 days.
- **DataVault (paid SQL access):** Deferred connector.
- **Note:** Cohort tables are Tenjin's own computation (`vendor_computed`).

## Spike outcome (SP-15, SP-17, P6.01)

Sources (read 2026-10-31): https://api-docs.tenjin.com/reporting-metrics-api , https://tenjin.com/?p=15507 (Tenjin Automation APIs) , https://tenjin.com/pricing . Decision: [ADR-0030](../architecture/adr/0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md).

- **Access (SP-15):** bearer access token from the dashboard's Access Tokens page; 100 report requests per minute per token under `/v2/reports`, 429 with `X-Retry-After` (seconds). Data refreshes every few hours (spend and ad revenue every 2–3 hours, installs near real time); Tenjin recommends pulling every 2–3 hours. Plans: a free plan (2,000 conversions a month) and paid plans; the price page lists "Unlimited Reporting Metrics API Access", but per-plan availability is not stated in text, and older help pages call the automation APIs a paid feature. Plan access is detected with a test call (403 → disabled). History depth and maximum date range are not published.
- **SKAN (SP-17):** `skan_ad_network` and `sk_ad_network` (reports from ad network postbacks) and `skan_apple`; the SKAdNetwork suite is available to all customers. Metric names come from Tenjin's metric definitions; AAK is not documented.
- **Consequence for C-16 (P6.07):** the connector uses the `/v2/reports/*` endpoints; cohort metrics stay `vendor_computed`. Open: per-plan answers and history (P6.10, M17).
