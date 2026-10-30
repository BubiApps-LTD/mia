# `link` layer

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §8.7 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Table | Contents | How it is built (V-07) |
|---|---|---|
| `link.campaign_app` | platform × campaign → `app_id` → `project_id` | Automatic: Google Ads `app_campaign_setting.app_id`, Meta `promoted_object.application_id`/store URL, Apple Ads `promotedObjectId` (only `APPSTORE_APP`), TikTok `app_id`. Manual correction in the panel. `method` = auto/manual. |
| `link.store_app` | store IDs → `app_id` | Discovery + manual approval |
| `link.user_alias` | provider customer × alias | RevenueCat aliases and transfers (`first_seen`, `last_seen`, `merged_into`, transfer evidence) |
| `link.acquisition_episodes` | user × acquisition episode | Install / reinstall / re-engagement: `touch_at`, `install_at`, `conversion_type`, re-engagement window, the provider's primary attribution flag (e.g. AppsFlyer `is_primary_attribution`). Attribution claims are attached to the episode; this way, all of a user's revenue is not multiplied by all of the claims |
| `link.user_identity` | `app_id` × provider namespace × ID type A × value A ↔ B (with observation and validity times) | Mappings that the sources report themselves. Examples: RevenueCat `$firebaseAppInstanceId`, `$idfv`, `$gpsAdId`, `$appsflyerId`, `$adjustId` attributes; MAX `user_id`/IDFV; Adapty `customer_user_id`; GA4 `user_id` |
| `link.attribution_claims` | user × acquisition episode × attribution claim | **A user can have more than one claim.** Each claim: `claim_source` (revenuecat_attr / asa_adservices / meta_install_referrer / ga4_first_user / appsflyer / adjust / tenjin), `platform`, `campaign_id`, `adset_id`, `ad_id`, `keyword_id`, `claimed_at`, `claim_type` (click/view), raw evidence reference. MIA does not arbitrate. |
