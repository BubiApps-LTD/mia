# C-10 Apple Ads

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.12 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
