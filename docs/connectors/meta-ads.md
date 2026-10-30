# C-09 Meta Ads

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.11 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
