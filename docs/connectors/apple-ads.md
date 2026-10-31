# C-10 Apple Ads

> Last updated: 2026-10-31 — P4.12 · Source: blueprint §10.12 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Version: Apple Ads Platform API 1.0** (`https://api.ads.apple.com/v1/`). Released in August 2026. It replaces Campaign Management API v5; **v5 shuts down on 2027-01-26. MIA uses only the Platform API (D-14).**
- **Credential:**
  - OAuth2 client credentials. The user generates an ES256 (prime256v1) key pair and uploads the public key to Account Settings > API.
  - The client secret is a JWT: `aud = https://appleid.apple.com`, lifetime shorter than 180 days. MIA renews it and shows it in the panel when it nears expiry.
  - Token: `appleid.apple.com/auth/oauth2/token`, `scope=searchadsorg`, valid for 1 hour.
  - `X-AP-Context: adAccountId=…` header on every request.
  - Roles: "API Account Read Only" or "Limited Access: API Read Only" for reading; "API Read & Write" for writing. There is no App Review.
- **Reports:** `POST /v1/reports/apps/{campaigns|adgroups|ads|keywords|searchterms}/query`
  - Daily: 90 days per request. Hourly: 7-day range, within the last 365 days; not available at the ad and search term level.
  - `groupBy`: `countryOrRegion`, `deviceClass`, `ageRange`, `gender`, `adminArea`, `locality`. 5,000 rows per page.
  - Search terms arrive only in the organization time zone (ORTZ).
- **Search term popularity:** The Platform API's search term popularity and ranking endpoint by country and type → `core.asa_search_term_popularity` (weekly/monthly; retention per the schema). For keyword discovery (Q-05).
- **Change history:** Audit/change history endpoints (6 months) → `core.ad_change_events` (V-06).
- **Impression share:** `POST /v1/insights/apps/impression-share/query`. Synchronous; daily 30 days or weekly 4 weeks, UTC. Low/high share, `rank`, `searchPopularity1to5`.
- **Rate limit:** No number is published. `RateLimit-*` headers and `Retry-After` on 429.
- **Write ([§12.2](../writes/action-catalog.md)):**
  - `PUT /v1/campaigns/{id}`: `status`, `dailyBudget`, `targeting.countryOrRegion`.
  - `PUT /v1/adgroups/{id}`: `status`, `bidStrategy` (`MANUAL_CPT` + `bid`). With `MAX_CONVERSIONS`, keyword bids are ignored; MIA warns about this during validation.
  - Keyword: add, status, bid. Negative keyword: `/v1/negative-keywords`.
- **AdServices:** The app sends the token to Apple through RevenueCat. The returned fields (`campaignId`, `adGroupId`, `keywordId`, `adId`, `countryOrRegion`, `conversionType`, `claimType`…) reach MIA as RevenueCat attributes (C-01).

## Implementation (P4.12)

`backend/mia/connectors/apple_ads/` (`connector.py`, `token.py`, `reports.py`, `entities.py`, `live.py`, `fake.py`, `connector.yaml`); account-level connection (account = the ad account ID, digits), card category `ads`, auth `jwt_es256`, egress only `api.ads.apple.com` and `appleid.apple.com` (the token endpoint), 2 requests/second, quota headers `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset`. `API_VERSION` = `v1` in every URL ([deprecations](../deprecations.yaml)); there is no Campaign Management API v5 code path (D-14).

- **Credential:** client ID, team ID, key ID, the ES256 private key (`writeOnly`) and the ad account ID. MIA signs the client secret JWT itself (`alg=ES256`, `kid`, `sub` = client ID, `iss` = team ID, `aud` = `https://appleid.apple.com`), valid for one day and signed anew one hour before it expires, so it never nears Apple's 180-day limit; the card message names its current expiry. The secret is traded for a one-hour access token (`scope=searchadsorg`), cached until 5 minutes before expiry; an access token Apple refuses (HTTP 401) is traded anew once, a second refusal is `AuthError`. `invalid_client` → `AuthError` naming the IDs and the uploaded public key; HTTP 403 → `PermissionMissing` (the API Account Read Only role). `mia dev record apple_ads` reads `MIA_APPLE_ADS_CLIENT_ID`, `_TEAM_ID`, `_KEY_ID`, `_PRIVATE_KEY`, `_AD_ACCOUNT_ID`.
- **Card:** `test_connection` trades a token, reads `GET /v1/acls` (the ad account's name, currency, time zone and the API user's roles; an account without a role → `PermissionMissing`) and the campaigns. `discover` offers the ad account (`ad_account`) and each campaign (`campaign`, label with the Adam ID).
- **Every call** carries `X-AP-Context: adAccountId=<id>`. Lists and queries page with `offset`/`limit` (1,000) until `pagination.totalResults`. `RateLimit-Remaining: 0` holds the next request for `RateLimit-Reset` seconds (longer than the inline wait → `RateLimited` back to the scheduler); `Retry-After` on HTTP 429 is obeyed by the base client.
- **Streams** (`replace_scope` by account × `source_date`; an empty window is still a pull that replaces its days):
  - `campaign_country_daily`: `reports/apps/campaigns/query`, `DAILY`, `timeZone: ORTZ`, `groupBy: countryOrRegion`, at most 90 days per request, 7 restatement days, history 730 days (assumed), every 6 hours. Spend = `localSpend`, `clicks` = taps, `installs_reported` = `totalInstalls`; `tap_installs`, `view_installs`, `new_downloads`, `redownloads` as reported (a metric Apple leaves out is NULL, never 0). → `core.ad_perf_campaign_country_daily`.
  - `search_terms_daily`: `reports/apps/searchterms/query` (ORTZ only), per ad group, keyword, search term and country; Apple's low volume bucket has no `search_term_text`. → `core.asa_search_terms_daily`.
  - `impression_share`: `insights/apps/impression-share/query`, daily, at most 30 days, UTC days (`source_tz` = UTC). → `core.asa_impression_share` (`vendor_computed`; project from `core.apps.apple_adam_id` and the bound campaigns promoting the app, NULL when they disagree).
  - `search_term_popularity`: `insights/search-terms/popularity/query`, `WEEKLY`, one query per country the account's campaigns target, 28-day windows; `source_date` = the week's first day. → `core.asa_search_term_popularity` (`vendor_computed`; no `project_id`, so a project sees it only when the ad account serves it alone, U-09).
  - `campaigns`, `adgroups`, `keywords` (`full_snapshot`, `keyed_upsert`, daily and after every write): status, budgets, countries or regions, Adam ID (`promoted_app_ref`), bid strategy, default bid, CPA goal, Search Match, keyword text, match type and bid; amounts are Apple's `{amount, currency}` as `DECIMAL(38,9)`; `config_json` keeps every field. → `core.ad_campaigns` (`budget_level` campaign, `countries`), `core.ad_sets`, `core.asa_keywords`.
  - `audit_history`: `audit/changes/query` between the ad account's time zone midnights (UTC instants), 30-day windows, history 180 days, daily with the previous day read again; one row per change and changed field (a value that is not a string as compact JSON). → `core.ad_change_events` (`actor_type` from Apple's source: UI ui, API api, SYSTEM automation; `actor` = the user's e-mail, hashed for agents).
- **Backfill:** `backfill_plan(stream, today)` cuts the history newest first (the last 90 days first); `pull_backfill_to_lake` writes in that order.
- **`live_get`** (`campaign/<id>`, `adgroup/<id>`, `keyword/<id>`): `GET /v1/<type>/<id>` in the ad account context; status, daily budget and countries (campaign, `budget_level` campaign), bid strategy, default bid, CPA goal, Search Match and `keyword_bids_ignored` (true under `MAX_CONVERSIONS`; ad group), bid and match type (keyword). HTTP 404/400 or another account's object → `EntityNotFoundError`.
- **Not verified yet (SP-10, P4.14):** the exact paths and field names of the Platform API's ACL, list, audit and search term popularity endpoints (built from the documentation summary above), how far back daily reports go, and Apple's rate limit numbers.
- **Tests:** `tests/unit/test_apple_ads.py`, `scn_connect_source_fixture`; fixture `apple_ads/2026-01-05_2026-01-07.json` (`fixture_origin: docs`), golden `apple_ads/raw_campaign_country_daily.json`.
