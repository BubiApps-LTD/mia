# C-11 TikTok Ads

> Last updated: 2026-10-31 — P7.01

- **Version:** API for Business v1.3 (`business-api.tiktok.com/open_api/v1.3/`).
- **Important constraint (R-03):** TikTok does not accept individual developers. A verified company-domain email address and a company website are required. Each MIA user opens their own developer app; review takes 2-3 business days. The panel states this clearly on the source card. SP-11 for BubiApps.
- **Credential:** Advertiser authorization → `auth_code` (1 hour, single-use) → permanent access token (does not expire; the advertiser can revoke it).
- **Report:** `GET /report/integrated/get/`
  - `data_level`: AUCTION_CAMPAIGN, AUCTION_ADGROUP, AUCTION_AD.
  - 30 days per request with `stat_time_day`; a `country_code` dimension is available. At most 1,000 rows per page. Async task endpoint for large jobs.
  - Real-time data is restated the next day; some metrics lag by ~16 hours. Publication restatement: 2 days; for attribution maturity, a separate, longer window for engagement-dated reports (SP-11) and a monthly deep reconciliation.
- **Rate limit:** Per app, Basic 10 QPS / 600 QPM / 864,000 QPD. Error 40100: a 5-minute wait at the per-minute limit, a wait until 00:00 UTC at the daily limit.
- **Write ([§12.2](../writes/action-catalog.md)):**
  - Status: `/campaign|adgroup|ad/status/update/`.
  - Budget: `/campaign/update/` and `/adgroup/budget/update/`. If CBO is on, the set budget cannot be changed.
  - Bid: `/adgroup/update/` → `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` (0.01-10).
  - Location: `location_ids` (at most 3,000).

## Implementation (P6.04)

`backend/mia/connectors/tiktok_ads/` (`connector.py`, `reports.py`, `entities.py`, `fake.py`, `connector.yaml`). Built from the official v1.3 documentation; the fixture `tests/fixtures/connectors/tiktok_ads/2026-01-05_2026-01-07.json` carries `fixture_origin: docs` until P6.09 (SP-11, manual task M05) re-records it from a real advertiser.

- **Credential (`oauth2_user`):** the user's own developer app (app ID, secret) and the advertiser ID. After saving, "Sign in with TikTok" opens `https://business-api.tiktok.com/portal/auth?app_id&state&redirect_uri`; TikTok redirects to the panel's `/oauth/callback` with `auth_code` (the callback page also takes `code`). `complete_authorization` posts `{app_id, secret, auth_code}` as JSON to `oauth2/access_token/` (the secret never in a URL) and stores the permanent `access_token`; a sign-in that did not authorize the configured advertiser is `PermissionMissing`. TikTok has no PKCE; the panel's one-time `state` binds the sign-in. When TikTok cannot redirect to MIA's address, the long-term token can be pasted into the optional `access_token` field. The token travels in the `Access-Token` header, which the base client drops on a cross-origin redirect.
- **Source card:** the `notice` states the company-only requirement (R-03) before anything is entered; `test_connection` reads `advertiser/info/` and the campaigns; `discover` offers the advertiser (`ad_account`) and its campaigns (`campaign`).
- **Streams:** `campaign_country_daily`, `adgroup_country_daily`, `ad_country_daily`: `report/integrated/get/` with `report_type=AUDIENCE`, `data_level` `AUCTION_CAMPAIGN|AUCTION_ADGROUP|AUCTION_AD`, dimensions `<id>`, `stat_time_day`, `country_code`, metrics spend, impressions, clicks, `app_install` (→ `installs_reported`) and `conversion` (→ `conversions_reported`), parent ids as attribute metrics. Windows of at most 30 days, pages of 1,000 rows; a report over 20 pages runs as an asynchronous report task (`report/task/create/` → `report/task/check/` until `SUCCESS` with growing pauses → `report/task/download/`, a CSV file); a task still running after 30 minutes is `NotPublished` (retry in 15 minutes). `replace_scope` by advertiser day, 2 restatement days, attribution lookback 28 days (monthly deep re-read); history depth 365 days assumed until SP-11. A `country_code` that is not ISO (`None`, `OTHERS`) is a NULL `country` with the reported value in `country_reported`; a metric reported as `-` is NULL.
- **Apps (P7.01):** `apps` daily full snapshot of `app/list/` (`keyed_upsert` by `tiktok_app_id`; rows under `apps`, paged like the lists): TikTok's `app_id`, `app_name`, `platform`, `package_name` and `download_url` as reported, `config_json`. `link.campaign_app` resolves a campaign's `app_id` to a registered app through them (V-07). It needs the App Management read scope; the response shape is from the documentation until P6.09 re-records it.
- **Entities:** `campaigns` and `adgroups` daily full snapshots (`keyed_upsert`): budget by `budget_mode` (daily, lifetime, none), `budget_optimize_on`, bids (`bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid`), optimization goal and event, `location_ids`, `config_json`. A campaign's `promoted_app_ref` is its own `app_id`, else the one `app_id` of its ad groups (NULL when they differ; V-07). `live_get` reads `campaign/<id>`, `adgroup/<id>` or `ad/<id>` through the list endpoints filtered by id (writes: P9.09).
- **Errors:** HTTP 200 with `code`: 40100 → `RateLimited` (bucket paused 5 minutes, or until 00:00 UTC when the message names the daily limit), 40001 → `PermissionMissing`, other 401xx → `AuthError` (revoked token: sign in again), 5xxxx → `TransientError`, anything else `RequestRejected`. The recorder keeps the integer envelope `code` (a status) and still redacts a string `code`.
- **Core:** `core.ad_perf_campaign_country_daily`, `core.ad_campaigns` (objective, budgets, `budget_level`), `core.ad_sets` (ad groups: bid type as `bid_strategy`, `bid_price` as `bid_amount`); project from campaign bindings (U-09).
