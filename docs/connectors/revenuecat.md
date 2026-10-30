# C-01 RevenueCat

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.3 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** REST API v2 secret key, project-scoped. Required permissions (read): `customer_information:customers:read`, `…:subscriptions:read`, `…:purchases:read`, `project_configuration:*:read`; optional `charts_metrics:charts:read`.
- **Rate limits:** Customer Information 480/min, Charts & Metrics 25/min, Project Configuration 60/min.
- **Fact (verified on 2026-10-30):** Scheduled Data Exports provide only the **Transactions** (and In-App Currency) feed; customer and subscription status is not a separate feed. Transaction rows include the `refunded_at`, `reserved_subscriber_attributes` and `custom_subscriber_attributes` (JSON) columns; whether attribution attributes arrive complete in this JSON is verified in SP-03. That is why **both are used together**: transactions from the export, customer/subscription status and missing attributes from REST.
- **Transaction path: Scheduled Data Exports**
  - Daily CSV.gz or Parquet files arrive in the user's own S3, GCS or Azure bucket. MIA scans the bucket with a read-only credential.
  - Plan requirement: sign-ups after September 2023, legacy Grow/Pro and Enterprise. Not available on the old Free/Starter plan.
  - The Transactions feed can be incremental ("new and updated"). MIA keeps row versions by `updated_at`; the stream's rule is `keyed_upsert` (newest revision per transaction ID).
  - Columns: `renewal_number`, gross and net price in USD and local currency, tax, commission, `refunded_at`, subscriber attributes.
- **Status path: REST** (on every install; if there is no export plan, transactions also come from here)
  - The customer list does not support an `updated_since` filter. MIA runs a full nightly customer scan: subscriptions, transactions and attributes, within the 480/min limit.
  - This is slow for a large user base. The panel shows the estimated duration and recommends the export path (SP-03).
- **Webhook path (optional):** Only if MIA has a public URL. At-least-once delivery, 5 attempts, HMAC. Events are written to `raw.revenuecat__webhook_events` and deduplicated against export/REST.
- **Charts (optional):** `GET /charts/{name}` (41 charts) → `core.vendor_charts`, `vendor_computed = true`.
- **Attribution fields:** `$mediaSource`, `$campaign`, `$adGroup`, `$ad`, `$keyword`, `$creative`, `$appleAdsCampaignId`, `$appleAdsAdGroupId`, `$appleAdsKeywordId`, `$appleAdsAdId`, `$appleAdsOrgId`, `$appleAdsCountryOrRegion`, `$claimType`, `$conversionType`, `$supplyPlacement`. Attribution values do not change once written. All of them are processed into `link.attribution_claims` and `core.customer_attributes`.
- **Known limits (`meta.caveats`):**
  - Apple Ads names (campaign, ad group, keyword) arrive only if the "Advanced" integration is enabled in RevenueCat. With Basic they appear as "Unspecified".
  - Starting September 2026, installs from age- or gender-targeted ad groups return `attribution:false`.
