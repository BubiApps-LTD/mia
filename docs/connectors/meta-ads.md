# C-09 Meta Ads

> Last updated: 2026-10-31 — P4.10 · Source: blueprint §10.11 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Version:** Graph/Marketing API v26.0 (2026-07-29). Versions live ~12-13 months. Version pin T-08; migration is a maintenance task outside the P phases (R-01).
- **Credential:**
  - A system user token in the user's own Business Manager.
  - For the user's own ad accounts only, `ads_read` / `ads_management` Standard access is enough; **no App Review is needed**.
  - The default "Limited Access" tier has strict rate limits. "Full Access" requires App Review, 500+ calls in 15 days and an error rate below 15%. Whether the Limited tier is sufficient is measured with SP-02.
  - 1 system user + 1 admin system user in the Limited tier.
- **Insights:**
  - Account, campaign, set and ad level. Async job: POST → `report_run_id` → poll until "Job Completed" (the job can take up to 1 hour, the ID is valid for 30 days).
  - Breakdowns: `country` (can be combined with `action_type`), `skan_conversion_id`/`skan_campaign_id` for SKAN.
  - Attribution windows: `1d_click`, `7d_click`, `28d_click`, `1d_ev`, `1d_view`. `7d_view` and `28d_view` were removed on 2026-01-12.
  - Data is in the account's time zone. It refreshes every 15 minutes and **does not change after 28 days** → restatement window 28 days.
  - If a breakdown is used with a start date older than 13 months, reach/frequency is dropped. At most 37 months back.
- **Entities:** Campaign, set and ad fields (status, budget, bid, targeting summary, `promoted_object`) are read daily and after every write action → `hist.ad_entity_changes`.
- **Rate limit (Business Use Case):**
  - Hourly `ads_management` score per ad account = (300 on Limited / 100,000 on Full) + 40 × active ads. A read costs 1 point, a write 3 points.
  - **A set's budget can change at most 4 times per hour** (error 613/1487632); the action engine enforces this itself.
  - For Insights, the `X-FB-Ads-Insights-Throttle` header is monitored.
- **Write ([§12.2](../writes/action-catalog.md)):**
  - Status.
  - `daily_budget`: on the campaign if Advantage campaign budget is on, otherwise on the set.
  - `bid_strategy` + `bid_amount` / `roas_average_floor`. In iOS 14.5 campaigns, these limits must run for at least 3 days.
  - Set `targeting.geo_locations`. Whether the entire targeting object changes is verified in SP-02; MIA always reads the entire object and writes it back with only the country field changed.
- **Advantage+ fact (verified on 2026-10-30):** Starting with v25.0 (in all versions after 2026-05-19), Meta closed **creation and updates** of legacy Advantage+ Shopping/App campaigns (ASC/AAC) through the Marketing API; those with ECBC can be edited until v26.0, and the rest are stopped in v26.0. In Advantage+ app campaigns with the new structure, budget, audience and placement are automatic.
  - Read: `core.ad_campaigns`/`core.ad_sets` carry these fields: `smart_promotion_type`, `advantage_state`, budget level, targeting mode.
  - Write: `actions_capabilities` reports, for each campaign type, which actions are possible through the API, based on the SP-02 results. If the API rejects an action, it falls back to `manual_required` ([§12.1](../writes/approval-engine.md)).
  - In the Advantage+ structure, country targeting and set-level bidding may not always be possible; MIA reads the entire targeting object and writes it with only the country field changed, and rejects the action if it is not supported.
- **Insights quota and historical data:** The Limited tier also has an hourly Insights quota (600 + 400 × active ads) and an app-level Insights limit (error 4, subcodes 1504022/1504039). Backfill is split into day and campaign chunks; on a "request less data" error, the chunk is made smaller. Metric sets are separated by retention period (totals 37 months; unique counts and hourly breakdowns 13 months; frequency 6 months). First the last 30 days, then backward.
- **Meta Install Referrer:** MIA does not resolve this in the app (no SDK). If the app resolves it and writes the values as a RevenueCat attribute or a Firebase user property, those values are carried into `link.attribution_claims` as `meta_install_referrer`.

## Implementation (P4.10, insights)

`backend/mia/connectors/meta_ads/` (`connector.py`, `insights.py`, `throttle.py`, `fake.py`, `connector.yaml`); account-level connection (account = the ad account ID, digits only), card category `ads`, auth `api_key`, egress only `graph.facebook.com`, 2 requests/second and 250/hour (Limited Access tier), quota headers `X-Business-Use-Case-Usage`, `X-FB-Ads-Insights-Throttle`, `X-Ad-Account-Usage`. `API_VERSION` = `v26.0` in every URL ([deprecations](../deprecations.yaml)).

- **Credential:** the system user token (sent only as `Authorization: Bearer`, never in a URL MIA builds) and the ad account ID (`act_<digits>` or digits). `mia dev record meta_ads` reads `MIA_META_ADS_ACCESS_TOKEN` and `MIA_META_ADS_AD_ACCOUNT_ID`.
- **Card:** `test_connection` reads `me/permissions` (no `ads_read`/`ads_management` granted → `PermissionMissing` naming `ads_read` and how to assign the account to the system user), the ad account (name, currency, time zone, `account_status`) and its campaigns; the message names the Marketing API access tier from the usage headers. `discover` offers the ad account (`ad_account`) and each campaign (`campaign`, label with the objective).
- **Asynchronous reports:** one report per stream and window: `POST act_<id>/insights` with `level=campaign`, `time_increment=1`, `time_range` → `report_run_id`; `GET <run>` until `Job Completed` at 100 % (pauses 2 s doubling to 60 s; still running after `poll_timeout`, default one hour → `NotPublished`, retried in 15 minutes); `GET <run>/insights?limit=500` following `paging.next` to the last page (a page that fails is no pull, V-02). `Job Failed`/`Job Skipped` and error 1 ("reduce the amount of data", subcode 99) or subcode 1487534 cut the report: the days in halves, then one day by the campaigns with delivery that day (a `campaign_id`-only report), in halves; the parts are merged into the one pull of the window, so an ad account day is always replaced in full. One campaign day still refused → `TransientError`.
- **Streams** (`date_window`, 30-day windows, 28 restatement days, history 1125 days = 37 months, `replace_scope` by account × `source_date` in the ad account's time zone): `campaign_country_daily` (`country` breakdown: spend in the account currency, impressions, clicks, `installs_reported` = `mobile_app_install` under the account's attribution setting; Meta's `unknown` country is NULL, the reported value stays in `country_reported`), `conversions_daily` (`action_breakdowns=action_type`, `action_attribution_windows` `1d_click`, `7d_click`, `28d_click`, `1d_ev`, `1d_view`: one row per action type and window, plus `default` for the action's `value`; `action_values` give `value_amount` and `currency`; a window Meta leaves out is no row), `skan_daily` (`skan_campaign_id` × `skan_conversion_id` breakdowns, one row per action type; raw only). Counts are `DECIMAL(38,9)`.
- **Backfill:** `backfill_windows()` / `backfill_plan(stream, today)` cut the history newest first, aligned to today: the last 30 days, then 30-day chunks backward to 37 months; `pull_backfill_to_lake` writes them in that order, so a rate limit stops it with the newest days kept.
- **Rate limits** (`throttle.py`): every answer's usage headers are read into one usage (highest `call_count`/`total_cputime`/`total_time`/`*_util_pct`, `estimated_time_to_regain_access`, `reset_time_duration`, access tier). While Meta blocks (regain time > 0) or at 90 % of any budget (pause = reset time, else 5 minutes) the connection's request bucket holds the next request; a hold longer than the inline wait (60 s) ends the job with `RateLimited`, so the scheduler retries later instead of Meta blocking the app. Errors 4, 17, 32, 613 and 80000–80014 (subcodes 1504022/1504039 = app-level Insights limit) → `RateLimited` with Meta's regain time (else 15 minutes); 102/190 → `AuthError` (generate a new system user token); 10, 200–299 and 100/33 → `PermissionMissing` (`ads_read`).
- **Models:** Meta rows of `core.ad_perf_campaign_country_daily` and `core.ad_conversions_daily` ([core tables](../data/core-tables.md)); `skan_daily` stays in `raw`. Campaign/set/ad entities, `activities`, Advantage+ fields and `live_get` come with P4.11.
- **Not verified yet (SP-02, P4.14):** the exact subcodes of the too-much-data and Insights-limit errors, whether SKAN breakdowns combine with `time_increment=1`, Meta's number format of fractional actions, and whether the Limited tier is enough for the restatement window of 28 days every 6 hours.
- **Tests:** `tests/unit/test_meta_ads.py`, `scn_connect_source_fixture`; fixture `meta_ads/2026-01-05_2026-01-07.json` (`fixture_origin: docs`).
