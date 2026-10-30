# C-16 Tenjin

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.18 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Reporting Metrics API:** The token is created with the "Reporting Metrics API" permission. Tables: `app_report`, `campaign_report`, `ad_revenue_report`, `sk_ad_network_report`, `campaign_cohort_report`, `campaign_country_report`, `ad_placement_report`.
  - Endpoint details: SP-15. API access on the free plan is unclear.
  - Restatement: 7 days, cohort tables 37 days.
- **DataVault (paid SQL access):** Deferred connector.
- **Note:** Cohort tables are Tenjin's own computation (`vendor_computed`).
