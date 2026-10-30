# C-12 AdMob

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §10.14 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- **Credential:** OAuth2 only. Service accounts are not supported (officially: SP-13). Scopes `admob.readonly` and `admob.report`. If the OAuth client is in "Testing" mode, the refresh token can expire in 7 days; the guide recommends the "In production" publishing status.
- **Reports:**
  - `networkReport:generate`: dimensions DATE, APP, AD_UNIT, AD_TYPE, COUNTRY, FORMAT, PLATFORM, APP_VERSION_NAME…; metrics ESTIMATED_EARNINGS (micros), IMPRESSIONS, IMPRESSION_RPM, CLICKS, AD_REQUESTS, MATCHED_REQUESTS.
  - `mediationReport:generate`: additional dimensions AD_SOURCE, AD_SOURCE_INSTANCE, MEDIATION_GROUP.
  - 100,000 rows per request, streamed response. Time zone America/Los_Angeles.
- **Restatement:** Estimated earnings are finalized later → 30-day window. Quota and backfill depth: SP-13.
- **Capability limit:** AdMob reports have no user, campaign or install cohort dimension; ad revenue by campaign **does not come from this source** (`meta.capabilities`). In deep mode, Firebase `ad_impression` events (impression-level revenue) or MAX user-level data and MMP ad revenue streams can fill this gap.
