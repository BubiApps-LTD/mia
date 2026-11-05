# Source catalog

> Last updated: 2026-11-05 — P11.24 · Source: blueprint §10, §10.1, §10.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The information in this section was verified against official documentation on 2026-10-30 (references [§29](../reference/bibliography.md)). The "(SP-xx)" mark indicates a point that could not be verified and will be closed by a spike. Each connector's `connector.yaml` file is generated from this section; changes require an ADR.

## Summary table

| # | Source | Category | Credential | Main streams | History | Restatement | Write | Phase |
|---|---|---|---|---|---|---|---|---|
| C-01 | [RevenueCat](revenuecat.md) | Revenue | v2 secret key (+ bucket) | Export files / customers, subscriptions, transactions, attributes; Charts (vendor); REST path since P4.03, export, webhook and Charts since P4.04; offerings since P7.13 | As much as the export contains; REST: all | Export `updated_at`; REST 7 days | — | P4 |
| C-02 | [Adapty](adapty.md) | Revenue | App ID + bucket (+ optional API key) | S3/GCS daily events → `core.revenue_events`, paywall visits → `core.paywall_events`; analytics export → `core.vendor_charts` (vendor) since P6.02; paywall configuration (server-side API, no placements or A/B tests) since P7.14 | Manual date-range export | 3 days | — | P6 |
| C-03 | [Superwall](superwall.md) | Paywall + revenue | Org API key (`data:read`) + application IDs | Query API (ClickHouse SQL): events → `core.paywall_events`, transactions (raw), hourly summaries → `core.vendor_charts` (vendor) since P6.03; campaign and paywall configuration (REST API V2) since P7.14; subscription status after P6.10 | Earliest available row, measured (retention not published, SP-14) | 48 hours | — | P6 |
| C-04 | [App Store Connect](app-store-connect.md) | Store | ES256 API key | Sales & Trends, Analytics Reports, Finance, reviews; Sales & Trends, Finance, reviews and apps since P4.05; Analytics Reports (engagement, downloads) since P4.06; price schedules and builds (App Manager role) since P7.11; custom product pages and product page experiments (App Manager role) since P4.23 | Daily sales 365 days; Analytics documented from 2024-01-01, unmeasured (SP-06) | Analytics: the newest `processingDate` applies | — | P4 |
| C-05 | [Google Play](google-play.md) | Store | Service account | GCS report bucket, Reporting API (vitals), voided purchases, reviews; all four since P4.07; base plan prices and track releases since P7.12 | Everything in the bucket | The month file changes entirely | — | P4 |
| C-06 | [Firebase / GA4 (standard mode)](ga4.md) | Analytics | Service account / OAuth | runReport (report definitions), runFunnelReport (alpha), cohort; the five default reports with quota tracking since P5.01 | Aggregate reports can also be older than 14 months; funnels are limited by the retention period | 14 days | — | P5 |
| C-07 | [Firebase / BigQuery bridge (deep mode)](bigquery-bridge.md) | Analytics | Service account | `events_YYYYMMDD` → Parquet; Storage Read API (REST) with the extract → GCS fallback since P5.03 | Whatever is in BigQuery | D-1…D-3 | — | P5 |
| C-08 | [Google Ads](google-ads.md) | Ads | OAuth (the user's Cloud project) | GAQL: campaign, ad group, asset, country, conversion action, SKAN; read since P4.08; `change_event` history, attribution lookback, deep reconciliation, `live_get` since P4.09 | Daily 37 months | 30 days | ✓ | P4 |
| C-09 | [Meta Ads](meta-ads.md) | Ads | System user token | Insights (async): account, campaign, set, ad × country × action; entities; insights since P4.10, entities, activities and `live_get` since P4.11 | 37 months | 28 days | ✓ | P4 |
| C-10 | [Apple Ads](apple-ads.md) | Ads | OAuth client credentials (ES256 JWT) | Campaign, ad group, ad, keyword and search term reports; impression share; campaign-country and search term reports, impression share, search term popularity, entities, audit history and `live_get` since P4.12 | Daily chunks 90 days/request; hourly 365 days | 7 days | ✓ | P4 |
| C-11 | [TikTok Ads](tiktok-ads.md) | Ads | Advertiser OAuth → permanent token | Integrated report (campaign, set, ad × country; async report task for large reports), campaign and ad group snapshots, `live_get` since P6.04 | 365 days assumed (SP-11) | 2 days | ✓ | P6 |
| C-12 | [AdMob](admob.md) | Ad revenue | OAuth (the user's Cloud project) | Network and mediation reports; both → `core.ad_revenue_daily` since P5.04 | SP-13 | 30 days | — | P5 |
| C-13 | [AppLovin MAX](applovin-max.md) | Ad revenue | Report key | Revenue Reporting → `core.ad_revenue_daily`, User-Level Ad Revenue → `core.user_ad_revenue` since P5.05 | **45 days** (V-06) | 7 days | — | P5 |
| C-14 | [AppsFlyer](appsflyer.md) | MMP | v2 bearer token | Aggregate (geo-by-date, partners-by-date), raw installs and events (if the plan allows); per-app plan detection, `core.mmp_aggregate_daily`/`mmp_installs`/`mmp_events` since P6.05; SKAN aggregated performance report → `core.ad_apple_attribution_daily` since P6.08; CV schema API → `hist.conversion_value_schemas` since P6.11 | Aggregate 25 months; raw 31-60/90 days | 14 days | — | P6 |
| C-15 | [Adjust](adjust.md) | MMP | API token (+ bucket) | Report Service (Parquet); raw data from the user's bucket; per-app plan detection, `core.mmp_aggregate_daily`/`mmp_installs`/`mmp_events` since P6.06; Report Service `skad_*` counts (names from Filters Data) → `core.ad_apple_attribution_daily` since P6.11 | Earliest answering day, measured (not published, SP-15) | 14 days | — | P6 |
| C-16 | [Tenjin](tenjin.md) | MMP | API token | Reporting Metrics API `/v2/reports/*`; spend, ad revenue and cohort metrics (`vendor_computed`) per app with plan detection, `core.mmp_aggregate_daily`/`ad_revenue_daily`/`vendor_charts` since P6.07; `skan_ad_network`, `sk_ad_network`, `skan_apple` → `core.ad_apple_attribution_daily` since P6.11 | Not published, measured (SP-15) | 7 days (cohort 37) | — | P6 |
| C-17 | [ECB FX](ecb-fx.md) | Reference | — | Daily reference rates (`daily_rates` → `core.fx_rates`, P4.02) | Since 1999 | — | — | P4 |

## Real-account verification

Every connector is tested against fixtures written from the official API documentation. Checked on a real BubiApps account (live-check and re-recorded fixtures): RevenueCat, Google Play, GA4, AppLovin MAX, ECB FX, Apple Ads (reads, P11.19–P11.24; no real write sent yet); App Store Connect and Google Ads follow in the pilot (P4.25, P4.17). The rest ship **docs-verified** because BubiApps has no account for them: AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin and the BigQuery bridge ([ADR-0033](../architecture/adr/0033-internal-pilot-first-and-docs-verified-connectors.md)). User reports from real accounts close the gap after launch (P12.15).

## Common notes

- **Source schedule:** Each stream is scheduled according to the source's data publication time. No unnecessary calls are made; quota is preserved.
- **Priority on first connection:** Short-retention streams and streams that "accumulate from today on" (ASC Analytics ONGOING request, MAX user-level) are started at connection time. The panel states this clearly.
- **App discovery:** Each connector's `discover()` result produces candidates for `link.store_app` and `link.campaign_app`. The user approves them in the panel (J-03).
