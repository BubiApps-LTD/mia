# C-13 AppLovin MAX

> Last updated: 2026-10-31 — P5.06 · Source: blueprint §10.15 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Revenue Reporting API:** `GET https://r.applovin.com/maxReport?api_key=…`
  - Columns: `day`, `hour`, `application`, `package_name`, `platform`, `country`, `ad_format`, `network`, `max_ad_unit_id`, `impressions`, `estimated_revenue`, `ecpm`…
  - Dates must be **within a 45-day window**; hourly data 30 days. UTC.
- **User-Level Ad Revenue API:** `GET https://r.applovin.com/max/userAdRevenueReport` → CSV link.
  - Columns: ad unit, IDFA/GAID, IDFV, User Id, impressions, revenue (USD).
  - Ready the next day at 08:00 UTC, retained for **45 days**.
  - Default `aggregated=true` (one row per user); impression level is optional (volume).
- **Strategy (V-06):** Pulled every day after ~09:00 UTC; a missed day is filled in before the 45 days run out. `ecpm` is the source's own value (`vendor_reported`).

## Implementation (P5.05)

- **Code:** `backend/mia/connectors/applovin_max/` (`connector.yaml`, `connector.py`, `reports.py`, fake API `fake.py`). AppLovin's reporting APIs carry no version number: `API_VERSION = "max"` pins the MAX endpoint family (`/maxReport`, `/max/userAdRevenueReport`) whose path carries it (T-08, `docs/deprecations.yaml`).
- **Credential:** the account's Report Key (`auth.type: api_key`; AppLovin accepts it only as the `api_key` query parameter, which the recorder redacts and no error message carries) and an optional account name (default `max`) that is the lake `account_id` and keeps two AppLovin accounts apart. Egress: `r.applovin.com` and `applovin-externalreports.s3.amazonaws.com` (the presigned CSV links; the key is never sent there). Rate limit 1 request/s, 600/hour (AppLovin publishes no quota).
- **`revenue_daily`:** `maxReport` with `format=json`, columns `day, application, package_name, platform, country, ad_format, network, max_ad_unit_id, max_ad_unit, impressions, estimated_revenue, ecpm` (`hour` is not read), a total `sort_…=ASC` order and `limit`/`offset` pages (10,000 rows) to the last short page. At most 45 days a request; UTC days; revenue and `ecpm` in USD as `DECIMAL(38,9)`. `ecpm` is AppLovin's own value (`vendor_computed` in the catalog). Restatement 7 days; `replace_scope` by account day.
- **`user_revenue_daily`:** one `maxReport` request (`day, package_name, platform`) names the apps with revenue on each day of the window; per app and day `userAdRevenueReport` (`aggregated=true`) answers `ad_revenue_report_url`, whose CSV (Ad Unit ID, Placement, IDFA, IDFV, User Id, Impressions, Revenue; columns matched by name) is read in full. One pull per UTC day holding every app's rows; a day without an app is an explicit empty pull. A day whose report fails is not written and does not stop the other days; the job then fails and the gap scan re-queues the day.
- **Retention (V-06):** both streams declare `retention_window_days: 45` and `backfill_depth_days: 45`, scheduled every 6 h (publication 09:00 / 08:00 UTC, lag 1 day). The daily gap scan re-queues a missing day while AppLovin still serves it and records an older one as a permanent gap in `meta.gaps`; the connector refuses a window older than 45 days before any request. The missed-day recovery test (`backend/tests/unit/test_applovin_max.py::test_missed_day_recovery`) drives the real scheduler, lake coverage and fake API through a source incident and a 60-day MIA outage.
- **Model:** `core.ad_revenue_daily` (report `max`; country upper case; clicks, requests and warnings NULL) and `core.user_ad_revenue` (`advertising_id` and `idfv` are `ad_id`, hashed for agents; `user_id` `pseudonymous_id`). `project_id` comes from the `applovin_max` `ad_unit` bindings (manual over automatic; a conflict has none); discovery offers every MAX ad unit with revenue in the last 7 days, labelled with its app. A MAX network row (e.g. `ADMOB_BIDDING`) can be the same revenue an AdMob report holds: sources are never added.
- **Capability entries** (`CAPABILITIES`, P5.06): `user_level_join` and `campaign_cohort_ad_revenue` available (per-user ad revenue; by campaign or cohort only joined with an attribution source); see [meta layer](../data/meta-layer.md#metacapabilities-as-built-p506).
