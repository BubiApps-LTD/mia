# C-11 TikTok Ads

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.13 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
