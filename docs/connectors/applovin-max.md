# C-13 AppLovin MAX

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.15 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Revenue Reporting API:** `GET https://r.applovin.com/maxReport?api_key=…`
  - Columns: `day`, `hour`, `application`, `package_name`, `platform`, `country`, `ad_format`, `network`, `max_ad_unit_id`, `impressions`, `estimated_revenue`, `ecpm`…
  - Dates must be **within a 45-day window**; hourly data 30 days. UTC.
- **User-Level Ad Revenue API:** `GET https://r.applovin.com/max/userAdRevenueReport` → CSV link.
  - Columns: ad unit, IDFA/GAID, IDFV, User Id, impressions, revenue (USD).
  - Ready the next day at 08:00 UTC, retained for **45 days**.
  - Default `aggregated=true` (one row per user); impression level is optional (volume).
- **Strategy (V-06):** Pulled every day after ~09:00 UTC; a missed day is filled in before the 45 days run out. `ecpm` is the source's own value (`vendor_reported`).
