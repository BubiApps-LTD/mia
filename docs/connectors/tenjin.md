# C-16 Tenjin

> Last updated: 2026-10-31 — P6.08 · Source: blueprint §10.18 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

## Implementation (P6.07)

`backend/mia/connectors/tenjin/` (`connector.py`, `reports.py`, `fake.py`, `connector.yaml`). Built from the official OpenAPI description (`https://api-docs.tenjin.com/openapi/reporting-metrics-api.json`, version 2.1.0) and the Metric Definitions page; the fixture `tests/fixtures/connectors/tenjin/2026-01-05_2026-01-07.json` (golden rows `tests/fixtures/golden/tenjin/raw_spend_daily.json`) carries `fixture_origin: docs` until a real account re-records it (P6.10).

- **Credential (project level):** the access token (`Authorization: Bearer`, secret) and the Tenjin app ids (UUIDs) of the project's apps; each app id is an `mmp_app` binding part and a pull account (U-09: other apps of the organization are never asked, and rows of another app are dropped).
- **Requests:** one app per request (`app_ids`), `start_date`/`end_date`, `granularity=daily`, `per_page=1000`, every `links.next` page read before the pull is written (V-02); windows of at most 31 days. 401 and 498 (expired token) are `AuthError`, 429 waits for `X-Retry-After`, 400 is `RequestRejected`.
- **`spend_daily`:** `/v2/reports/spend` by `campaign,country` (each row names its app and channel) with `spend`, `impressions`, `clicks`, `installs` (ad network counts) and `tracked_impressions`, `tracked_clicks`, `tracked_installs` (Tenjin's attribution); `cohort_strategy=RELATIVE` explicit. Ratios (`cpi`, `ctr`, `cvr`, `tcpi`) are not asked (U-01); unasked attributes go to `extra_columns`, icons and store ids are dropped. 7 days re-read every 3 hours, `replace_scope` by app day.
- **`ad_revenue_daily`:** `/v2/reports/ad_revenue` by `channel,app,country` with `ad_revenue`, `impressions`, `clicks` (no `ecpm`/`ecpc`); 7 days re-read.
- **`cohort_daily`:** the spend report by `campaign,country` with Tenjin's cohort metrics `users`, `sessions`, `revenues`, `pubrev`, `total_rev`, `retention` and `roas` at 0, 1, 3, 7, 14 and 30 days (`<metric>_<N>d`, `cohort_strategy=RELATIVE`); one raw row per reported metric with `vendor_computed = true` (ADR-0010); 37 days re-read every 6 hours.
- **Plan detection (ADR-0030):** one one-day request per app and data stream; 200 `available`, 403 `plan_or_permission` in the append stream `plan_access` (labels `spend_daily`, `cohort_daily` and their `:denied` forms in `meta.capabilities`); a data pull refused with 403 is recorded and that app and stream skipped until a test call answers 200. The connection test fails only when every stream of every app is refused.
- **`history_start`:** tracked installs per month since 2014-01-01 with `omit_blank_rows`, then per day of the earliest month, record the earliest day with data; `pull_stream_to_lake(..., history_floor=…)` never asks before it.
- **Core:** `core.mmp_aggregate_daily` (`mmp` tenjin, `report` spend, `media_source` = channel, installs/clicks/impressions = Tenjin's tracked counts, `total_cost` = spend, `total_revenue` NULL), `core.ad_revenue_daily` (`report` tenjin, `network_id` = channel id, no ad unit) and `core.vendor_charts` (`provider` tenjin, `chart_name` spend_cohort, measures = cohort metrics, segments = channel × campaign × country). Capabilities: `mmp_campaign_attribution` and `campaign_cohort_ad_revenue` (`vendor_modeled`) per detected plan, `user_level_attribution` unavailable (DataVault deferred), iOS `aak_attribution` unavailable. SKAN reports (`skan_ad_network`, `sk_ad_network`, `skan_apple` → `core.ad_apple_attribution_daily`): P6.11.
- **Open (P6.10, M17):** Tenjin documents neither the reporting time zone nor the currency; MIA labels days UTC and money USD (the Metric Definitions show `$`) until a real answer confirms them, together with the cohort metric names and per-plan 403 answers.
