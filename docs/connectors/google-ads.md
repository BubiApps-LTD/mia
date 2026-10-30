# C-08 Google Ads

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.10 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Version:** v26.1 (2026-10-28). Version pin T-08.
- **Credential:**
  - The developer token was removed on 2026-09-09; it is ignored even if sent. It will be rejected entirely in a future version; MIA does not send it.
  - The access level comes from the Google Cloud project that issues the OAuth credential:
    - Test: test accounts only.
    - Explorer: ~2,880 operations/day on production accounts; automatic approval in most cases.
    - Basic: 15,000 operations/day; brand verification required.
    - Standard: unlimited; manual review.
  - For a single user, Explorer + `SearchStream` is enough (each request is one operation; pages are not counted). The panel guide explains this.
  - **Known behavior:** If the OAuth consent screen is in "Testing" status, the refresh token expires in 7 days. The setup guide makes the "In production" status (with the unverified app warning) a mandatory step; when the connection test sees `invalid_grant`, it shows this as the first likely cause.
- **Reading:**
  - Campaign filter: `advertising_channel_type = MULTI_CHANNEL` and the subtypes `APP_CAMPAIGN`, `APP_CAMPAIGN_FOR_ENGAGEMENT`, `APP_CAMPAIGN_FOR_PRE_REGISTRATION`.
  - Resources: `campaign`, `ad_group`, `ad_group_ad_asset_view` (asset level), `app_top_combination_view`.
  - Conversions with the `segments.conversion_action` breakdown. Country: `segments.geo_target_country`. Lag: `segments.conversion_lag_bucket`. iOS: `metrics.sk_ad_network_installs`, `segments.sk_ad_network_fine_conversion_value`.
- **History:** Daily, weekly and hourly segments 37 months; monthly and above 11 years.
- **Restatement and attribution window:** 3 days for publication delay; the attribution maturity window is derived from the `click_through_lookback_window_days` value of the user's conversion actions (up to 90 days). In addition, a monthly deep reconciliation.
- **Change history:** `change_event` (last 30 days; delayed by a few minutes; Editor changes out of scope) → `core.ad_change_events`, daily pull (V-06).
- **Write ([§12.2](../writes/action-catalog.md)):**
  - Campaign, ad group and ad status.
  - Campaign budget (budgets cannot be shared in App campaigns).
  - tCPA/tROAS **value** (the strategy type cannot be changed: in an App campaign, `bidding_strategy_goal_type` is fixed at creation, and portfolio strategies are not allowed).
  - Location targeting (add/remove `CampaignCriterion`).
  - Ad group pausing in App campaigns (SP-09).
  - Legacy App campaigns are managed only through the UI; MIA rejects the write action.
- **Quotas:** A mutate request counts as its number of operations; at most 10,000 per request. Response limit 64 MB.
