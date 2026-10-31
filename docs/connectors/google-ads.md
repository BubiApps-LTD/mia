# C-08 Google Ads

> Last updated: 2026-10-31 — P4.09 · Source: blueprint §10.10 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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

## Implementation (P4.08, read)

`backend/mia/connectors/google_ads/` (`connector.py`, `oauth.py`, `gaql.py`, `fake.py`, `connector.yaml`); account-level connection (account = the Google Ads customer ID, digits only), card category `ads`, auth `oauth2_user`, egress only `googleads.googleapis.com` and `oauth2.googleapis.com`, 2 requests/second and 100/hour (Explorer access). `API_VERSION` = `v26` (v26.1 is served under the major version's path; [deprecations](../deprecations.yaml)).

- **Credential:** the user's OAuth client ID and secret, the customer ID (`123-456-7890` or digits) and, for an account reached through a manager account, the manager's ID (sent as `login-customer-id`). No developer token is sent. The refresh token comes from the panel's sign-in ([panel](../panel/panel.md#source-cards)): consent URL with PKCE S256, `access_type=offline`, `prompt=consent` and the `adwords` scope; the code is traded once with the verifier and the same redirect URI (the panel's `/oauth/callback` on a loopback host, or under the public URL). Each run trades the refresh token for an access token, cached until 5 minutes before expiry. HTTP 400 on the refresh is `invalid_grant` and its `AuthError` names the "Testing" consent screen (7-day refresh tokens) first; HTTP 401 names the OAuth client. A pasted refresh token is accepted for a browser that cannot reach MIA. `mia dev record google_ads` reads `MIA_GOOGLE_ADS_CLIENT_ID`, `_CLIENT_SECRET`, `_REFRESH_TOKEN`, `_CUSTOMER_ID` and optional `_LOGIN_CUSTOMER_ID` and records the campaign-country days.
- **Card:** `test_connection` trades the token and reads the account (`FROM customer`; a manager account as customer ID is refused with the fix), its App campaigns and conversion actions; 403 names the access the signed-in user needs. `discover` offers the account (`ad_account`) and each App campaign (`campaign`, label with the app ID).
- **Reads** (`gaql.py`): one `googleAds:searchStream` request per stream and window (the answer is a JSON array of batches), every campaign query filtered to App campaigns. The REST encoding omits zero metrics, so a missing selected metric reads 0. Money in micros → `DECIMAL(38,9)` in the account currency; doubles → exact decimals (9 digits).
  - Snapshots (`full_snapshot`, `keyed_upsert`): `campaigns` (app ID and store, subtype, bidding strategy and goal type, budget, selective optimization actions, `config_json` with every selected field), `ad_groups`, `conversion_actions` (every action of the account and its settings).
  - Day streams (`date_window`, 31-day requests, 3 restatement days, `replace_scope` by account × `source_date`, the account's time zone): `campaign_country_daily` (cost, impressions, clicks by `segments.geo_target_country`, mapped to ISO with one `geo_target_constant` query per run; `installs_reported` NULL because Google reports installs as conversions), `conversions_daily` (per `segments.conversion_action`: products `conversions` and `all_conversions` with count and value), `conversion_lag_daily` (`segments.conversion_lag_bucket`), `skan_daily` (`metrics.sk_ad_network_installs` and total conversions by fine and coarse value, postback sequence, user type, ad event type, attribution credit, source app), `asset_perf_daily` (`ad_group_ad_asset_view` with `performance_label`).
- **Models:** `core.ad_campaigns`, `core.ad_perf_campaign_country_daily`, `core.ad_conversions_daily` (now with `action_name`, `action_category`, `value_amount`, `currency`; `value_count` decimal), `core.conversion_actions` (newest snapshot, with the App campaigns whose selective optimization names the action) and `core.google_asset_perf_daily`; ad groups, lag and SKAN stay in `raw`. `app_top_combination_view` is not read yet; the field set is checked against a real account in P4.14/SP-09.
- **Tests:** `tests/unit/test_google_ads.py`, `tests/unit/test_user_oauth_api.py`, `scn_connect_source_fixture`; fixture `google_ads/2026-01-05_2026-01-07.json` (`fixture_origin: docs`).

## Implementation (P4.09, history)

`history.py` and `live.py` next to the read connector.

- **Change history** (`change_events`, `date_window`, every day, 1 restatement day, history 29 days, retention 30, `replace_scope` by account × `source_date`; V-06): `FROM change_event` with `change_event.change_date_time >= '<first day> 00:00:00' AND < '<day after the last> 00:00:00'` (account time), `ORDER BY change_event.change_date_time LIMIT 10000`. A full page is continued from its last change time (inclusive; a change seen twice is kept once by its resource name); more than a page of changes at one moment is `BadResponse`, never a truncated pull. The account's time zone comes from one `FROM customer` read per run: `source_date` is the local day, `effective_at` the UTC moment. One raw row per change and `changed_fields` path (snake_case) with the old and new value from `old_resource`/`new_resource` (strings as is, other values as compact JSON, NULL when absent); a change without changed fields is one row with a NULL field. Changes of campaigns outside the App campaign list (one `campaigns` read per run) are dropped; account-level changes (an asset) are kept. → `core.ad_change_events` ([core tables](../data/core-tables.md)); `user_email` is the `actor` (`pii_class: direct`, hashed for agents).
- **Attribution lookback** (`attribution_lookback_days: 90` on `conversions_daily`, `conversion_lag_daily`, `asset_perf_daily`): `attribution_lookback()` is the longest `click_through_lookback_window_days` of the account's conversion actions that are not removed (at most 90; the declared 90 when none reports one). `pull_attribution_to_lake(today)` re-reads those streams for `[today − lookback, today − restatement − 1]` (`attribution_window`, [framework](framework.md#base-implementation)); the restatement window keeps the newest 3 days. Meant to run once a day.
- **Deep reconciliation** (`deep_reconcile: {every_days: 30, depth_days: 90}` on every day stream): `pull_deep_reconcile_to_lake(today, last_reconciled)` re-reads the last 90 days of each day stream when 30 days passed (`deep_reconcile_window`); the newest pull of an account day replaces it, an unchanged one writes no file (V-08). The change history is not part of it.
- **`live_get(entity)`:** `campaign/<id>` (App campaigns only): name, status, app ID, bidding strategy type, tCPA (`target_cpa` or `maximize_conversions`) and tROAS as amounts, budget resource, daily budget, whether the budget is shared, currency, and the LOCATION criteria not removed (geo target constant, ISO country, negative); `ad_group/<id>` (ad groups of App campaigns): campaign, name, status. Returns `LiveEntity(entity, fields, read_at)`; another entity is `EntityNotFoundError`, a malformed one `ValueError`. The approval engine (P9) reads it at proposal and before execution.
