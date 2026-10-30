# Core question set and data coverage matrix

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The questions that the product owner expects from MIA are below. MIA does **not answer** them; it provides, in full, the data the agent needs to answer them. Acceptance of the P11 pilot is based on this matrix.

| # | Question (answered by the agent) | Required MIA data | Sources |
|---|---|---|---|
| Q-01 | What is my current tROAS (by app, platform, country)? | `core.ad_perf_*_daily` (spend), `core.revenue_events` (revenue), `link.attribution_claims`, `core.ad_revenue_*`, `core.fx_rates` | Ad networks, RevenueCat/Adapty/Superwall, AdMob/MAX, MMP |
| Q-02 | Which of my ad sets have growing ROAS, and which have falling ROAS? | Q-01 + daily series + `hist.ad_entity_changes` and `core.ad_change_events` (when budget and bid changes happened and who made them) | Same |
| Q-03 | Which ads should I turn off, turn on, or scale? | Q-02 + `core.creatives`, `core.ad_creative_map`, asset performance, `core.ad_sets` configuration (learning stage, optimization event) + current live state (`live_entity_get`) | Ad networks |
| Q-04 | Based on the existing data, which country should I advertise in? | Store data broken down by country (views, downloads, conversion), revenue by country, organic vs. paid split, countries with ad spend | ASC Analytics, Play bucket, RevenueCat, GA4, ad networks |
| Q-05 | Which keywords should I target? | Apple Ads keyword and search term reports, impression share, **search term popularity outside campaigns** (`core.asa_search_term_popularity`), attributed revenue by keyword (RevenueCat `$appleAds*` fields) | Apple Ads, RevenueCat |
| Q-06 | Where is my funnel breaking? | GA4 funnel and event reports (standard mode) or `core.firebase_events` (deep mode); RevenueCat trial → payment → renewal events; paywall events (Superwall/Adapty) | GA4/BigQuery, RevenueCat/Adapty/Superwall |
| Q-07 | If we change this (price, paywall, onboarding), will conversion improve? | Q-06 + `hist.product_prices`, `hist.offerings`, `hist.paywall_config`, `core.experiment_enrollments`, `hist.app_builds` (version ↔ commit) + **repo code** | RevenueCat, Superwall/Adapty, GitHub |
| Q-08 | Is my attribution healthy, and which users are not matching? | `link.user_identity`, `link.attribution_claims`, the sources' attribution fields + repo code | All + GitHub |

**Known data limits** (what the agent must know through `instructions`):

- On iOS, user-level attribution for Meta and TikTok is **mostly** unavailable; but this is not absolute: Meta's Advanced Mobile Measurement (AMM) program can provide device/event-level data through an MMP, subject to approval and contract. MIA keeps this as a per-source **availability table** (`meta.capabilities`: unavailable / restricted / observed / vendor-modeled; with effective date and measurement method).
- GA4 standard mode cannot do user-level joins; AdMob reports do not give ad revenue by campaign or cohort (this needs Firebase `ad_impression` events in deep mode or MAX user-level data). These limits are recorded in `meta.capabilities` by question type.
- Apple Analytics data drops rows with fewer than 5 users and adds noise, because of a privacy threshold.
- The GA4 Data API carries thresholding and "(other)" row warnings.
- App Store keyword ranking (ASO) is not available through an API; MIA does not have it.
