# `core` tables and common columns

> Last updated: 2026-10-31 — P8.01 · Source: blueprint §8.4, §8.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Common columns (in every fact table)

| Column | Type | Meaning |
|---|---|---|
| `project_id` | VARCHAR | The project's ID (`core.projects`). **Only in `core`/`hist`/`link`**; derived from bindings during modeling; not present in the raw layer. NULL if unassigned; NULL rows appear only in portfolio scope, as "unassigned". |
| `app_id` | VARCHAR | MIA's internal app ID (`core.apps`); NULL if unmatched |
| `source` | VARCHAR | Connector ID (`meta_ads`, `revenuecat`…) |
| `stream` | VARCHAR | Stream name |
| `account_id` | VARCHAR | Account, project or property ID in the source |
| `source_date` | DATE | The day the source reports (in the source's time zone) |
| `source_tz` | VARCHAR | IANA time zone |
| `pulled_at` | TIMESTAMPTZ | Pull time |
| `pull_id` | UUID | Reference to `meta.pulls` |
| `vendor_computed` | BOOLEAN | Whether the value is the source's own computation (D-10) |

## `core` tables

Built so far (P1.13, fed by the demo generator until the connectors arrive; column subsets of the rows below, documented in `warehouse/catalog/core/`): `core.ad_campaigns`, `core.ad_perf_campaign_country_daily`, `core.ad_conversions_daily`, `core.store_installs_daily`, `core.revenue_events`; from the RevenueCat REST scan (P4.03, [revenuecat](../connectors/revenuecat.md)): `core.customers`, `core.subscriptions`, `core.customer_attributes` (contact details and device ids in `personal_value`, hashed for agents), `core.products`; from the RevenueCat export, webhook and Charts paths (P4.04): `core.transactions` (newest revision per store transaction; REST purchases for a project without export files), `core.revenue_events` (now also export purchase/refund events and webhook events, with `amount_semantics` and `observation_source`), `core.vendor_charts`; from Google Ads (P4.08, [google-ads](../connectors/google-ads.md)): Google rows of `core.ad_campaigns`, `core.ad_perf_campaign_country_daily` and `core.ad_conversions_daily` (now also `action_name`, `action_category`, `value_amount` and `currency`; `value_count` is `DECIMAL(38,9)` because Google's counts can be fractional), `core.conversion_actions` (newest snapshot with `optimized_by_campaign_ids`) and `core.google_asset_perf_daily`; from Meta Ads insights (P4.10, [meta-ads](../connectors/meta-ads.md)): Meta rows of `core.ad_perf_campaign_country_daily` (`installs_reported` = Meta's `mobile_app_install` under the account's attribution setting) and `core.ad_conversions_daily` (one `measurement_product` per attribution window plus `default`, `value_count` NULL where Meta reports only a value); from Meta Ads entities (P4.11): `core.ad_campaigns` now also carries `objective`, `bid_strategy`, `daily_budget`, `lifetime_budget`, `currency`, `budget_level`, `smart_promotion_type` and `advantage_state` (Google rows: bidding strategy type and campaign budget), `core.ad_sets` (Meta ad sets: budgets and bid as amounts, `bid_constraints`, `countries`, `advantage_audience`, optimization goal and event, `attribution_setting`, `learning_stage`, `targeting`, `config`), and Meta rows of `core.ad_change_events` (`activities`); from Apple Ads (P4.12, [apple-ads](../connectors/apple-ads.md)): Apple rows of `core.ad_perf_campaign_country_daily` (`clicks` = taps, `installs_reported` = `totalInstalls`), `core.ad_campaigns` (daily and total budget, new column `countries`), `core.ad_sets` (ad groups: default bid as `bid_amount`, bid strategy, new column `search_match`; the acquisition goal stays in `config`) and `core.ad_change_events` (audit history), plus `core.asa_keywords`, `core.asa_search_terms_daily`, `core.asa_impression_share` (project from the app registry or the bound campaigns promoting the app) and `core.asa_search_term_popularity` (no `project_id`: account scope). From GA4 (P5.01, [ga4](../connectors/ga4.md)): `core.ga4_report_rows`, one row per report row and metric (long format: `dimensions` JSON, `metric`, `value` DECIMAL, `currency` for currency metrics, `cohort_nth_day` for the cohort report) with the V-05 flags `thresholded`, `sampled` (+ sample sizes), `other_row_loss`, `other_row`; project from the `ga4_property` binding. Since P5.02 it also holds the agent-defined reports and funnels of `source_query_ga4` (`report_def_id` `agent_*`, stream `ga4/agent_reports`) with their answered range `range_start`/`range_end` (NULL for the default reports). From the Adapty cloud export and Analytics Export (P6.02, [adapty](../connectors/adapty.md)): Adapty rows of `core.revenue_events` (one per `profile_event_id` or hashed profile/type/time/transaction key across overlapping daily and manual exports, Adapty event types mapped to the common enum, `amount_semantics` `as_reported`), `core.paywall_events` (one `paywall_view` per visit with placement, paywall and A/B test revision) and Adapty rows of `core.vendor_charts`; project from the `adapty_app` binding. From the Superwall Query API (P6.03, [superwall](../connectors/superwall.md)): Superwall rows of `core.paywall_events` (paywall open/close/decline SDK events, one per hashed event key in the newest pull of the application day, sandbox left in raw, placement only) and of `core.vendor_charts` (`sw.events_hr_agg` at resolution `hour`); project from the `superwall_app` binding. From TikTok Ads (P6.04, [tiktok-ads](../connectors/tiktok-ads.md)): TikTok rows of `core.ad_perf_campaign_country_daily` (`installs_reported` = `app_install`), `core.ad_campaigns` (objective, budget by `budget_mode`, `budget_level`, `promoted_app_ref` = TikTok `app_id`) and `core.ad_sets` (ad groups: `bid_type` as `bid_strategy`, `bid_price` as `bid_amount`; other bids and location ids in `config`).

The grain and natural key of each table are defined in the catalog. The list below is the complete list for v1.

**Entities and mapping**

`core.projects`, `core.connections`, `core.project_bindings`, `core.apps` (P2.04) and `core.project_repos` (P8.01) are written from `state.sqlite` on every warehouse run (`mia.warehouse.projects`, P1.08); `core.project_bindings` also carries the connection's `source`. A campaign binding exists at most once per connection; fact models take `project_id` from `link.campaign_app`, which also assigns campaigns automatically through the app registry (P7.01, [link layer](link-layer.md)).

| Table | Grain | Important columns |
|---|---|---|
| `core.projects` | Project | `project_id`, `name`, `aliases` (list), `description`, `reporting_currency_hint`, `created_at` |
| `core.connections` | Connection (view without secrets) | `connection_id`, `source`, `level` (account/project), `owner_project_id` (if project-level), `display_name`, `status`, `expires_at` |
| `core.project_bindings` | Project × connection × part | `project_id`, `connection_id`, `source`, `selector_type` (store_app / ad_account / campaign / rc_project / adapty_app / ga4_property / bq_dataset / ad_unit / mmp_app / repo), `selector_value`, `method` (auto/manual) |
| `core.apps` | App | `app_id`, `project_id`, `name`, `platform` (ios/android), `bundle_id`/`package_name`, `apple_adam_id`, `play_package`, `revenuecat_app_id`, `adapty_app_id`, `superwall_app_id`, `ga4_property_id`, `ga4_stream_id`, `bq_dataset`, `admob_app_id`, `max_package`, `appsflyer_app_id`, `adjust_app_token`, `tenjin_app_id`, `reporting_tz` (informational). Built since P2.04 from the panel's app registry: `app_id`, `project_id`, `name`, `platform`, `bundle_id`, `package_name`, `apple_adam_id`, `created_at`; the other source IDs arrive with their sources (P7.02) |
| `core.project_repos` | Project × repo | `project_id`, `repo`, `default_branch`, `paths` (monorepo subpath), `role` (app/backend/shared). Built since P8.01 from the panel's repo binding, plus `connection_id` (the GitHub token it is read through) and `created_at`; `paths` is a `VARCHAR[]` (empty = the whole repository) |
| `core.ad_accounts` | Ad account | `platform`, `account_id`, `name`, `currency`, `timezone`, `status` |
| `core.ad_campaigns` | Campaign (current state) | `platform`, `campaign_id`, `name`, `status`, `objective`, `bid_strategy`, `target_roas`, `target_cpa`, `daily_budget`, `budget_level` (campaign/adset), `countries`, `promoted_app_ref`, `app_id`, `smart_promotion_type`, `advantage_state` (Meta), `cpa_goal`, `search_match` (Apple Ads), `config` (JSON) |
| `core.ad_sets` | Ad set / ad group | `platform`, `adset_id`, `campaign_id`, `status`, `effective_status`, `daily_budget`, `bid_amount`, `bid_strategy`, `countries`, `optimization_goal`, `optimization_event`, `attribution_setting`, `learning_stage`, `config` (JSON; the platform's full configuration) |
| `core.ads` | Ad / creative | `platform`, `ad_id`, `adset_id`, `status`, `creative_ref`, `format` |
| `core.creatives` | Creative / asset | `platform`, `creative_id`, `name`, `type` (video/image/text/playable), text fields (headline, body, CTA), media hashes and URLs, duration, thumbnail, language; free text is untrusted data under S-08 |
| `core.ad_creative_map` | ad × creative/asset (versioned) | Which ad uses which creatives and assets; the ad group × asset relationship in Google App campaigns |
| `core.google_asset_perf_daily` | ad group × asset × day | `ad_group_ad_asset_view` metrics and `performance_label` (`vendor_reported`); the catalog states that asset results cannot be summed independently |
| `core.conversion_actions` | conversion action (versioned) | Google `ConversionAction` settings (counting, lookback window, attribution model, value rule, primary/secondary), the App campaign's `selective_optimization` list; Meta ad set `promoted_object.custom_event_type` and `attribution_spec` |
| `core.asa_keywords` | Apple Ads keyword | `keyword_id`, `adgroup_id`, `text`, `match_type`, `status`, `bid` |
| `core.asa_negative_keywords` | Negative keyword | Campaign or ad group level |
| `core.products` | Subscription and product | `provider`, `store`, `product_id`, `period`, `type`, `price` + `currency` (from the store catalog; if available) |

**Ad performance (values reported by sources)**

| Table | Grain | Important columns |
|---|---|---|
| `core.ad_perf_{campaign,adset,ad,keyword}_daily` | A **separate table** per level: platform × entity × `source_date` (country breakdown in separate tables: `core.ad_perf_*_country_daily`). This way, levels and rows with and without country are not mixed in the same table; summing does not double count. | `entity_id`, `spend`, `currency`, `impressions`, `clicks`, `installs_reported`, `taps` (ASA); unique counts (reach, frequency) are marked `not_additive` |
| `core.ad_conversions_daily` | platform × level × entity × day × country × `action_type` × `attribution_window` × `measurement_product` (e.g. Google modeled / ICM / SKAN; **not summed** with each other) | `value_count`, `value_amount`, `currency`, `conversion_date_basis` (click/conversion) |
| `core.ad_apple_attribution_daily` | source (network/MMP) × campaign × day × postback | `framework` (`skan` / `aak`), `version`, `postback_sequence`, `coarse_value`, `fine_value`, `source_identifier` (hierarchical), `winning`, `conversion_type` (download / re-engagement), `date_basis`; unsupported fields are NULL and stated explicitly in the catalog. Since P6.08: Google Ads and Meta Ads `skan_daily`, the AppsFlyer SKAN aggregated performance report (`date_basis` install) and Adjust SKAN activity lines of the upload files (`date_basis` arrival, one row per postback, `line_ref`), long by `measure` (the source's own count name) with `value_count`; `source_kind` ad_network/mmp; sources overlap and are never added; `framework` is `skan` for every row (no source documents AAK fields, ADR-0030); project from `link.campaign_app` or the `mmp_app` binding |
| `hist.conversion_value_schemas` | app × schema version × validity range | SKAN/AAK conversion value schema (from the GA4 Admin API, the MMP or entered by the user); what a value such as `24` meant on that date. Since P6.08: GA4 Admin API `v1alpha` schemas of every iOS data stream (C-06 `skan_cv_schemas`, one snapshot a day); a version per run of equal snapshots with `valid_from`/`valid_to` (`infinity` while current; a change is dated at the first snapshot that showed it); MMP and user-entered schemas: P6.11 |
| `core.asa_search_terms_daily` | ad group × search term × day × country | `impressions`, `taps`, `installs_reported`, `spend` |
| `core.asa_impression_share` | app × search term × week/day × country | `share_low`, `share_high`, `rank`, `search_popularity` (as Apple provides it) |
| `core.asa_search_term_popularity` | search term × country × genre × period | Apple Ads Platform API search term popularity: rank and popularity (1-5 and 1-100 scales in separate columns); for seeing keyword candidates **outside** the existing campaigns; `vendor_computed` |
| `core.ad_change_events` | platform × event | The platforms' own change history: Google Ads `change_event` (last 30 days), Apple Ads audit/change history (6 months), Meta account `activities`. Columns: `effective_at`, `actor_type` (ui/api/automation), `actor`, `entity`, `field`, `old_value`, `new_value`, `client_type`. Google Ads since P4.09: one row per change event and changed field (`change_event_id`, `entity_type`, `operation`, `campaign_id`, `ad_group_id`, `source_date`/`source_tz`), the newest pull of an account day wins; `actor_type` groups `client_type`; `actor` is the user's e-mail (hashed for agents). Meta Ads since P4.11: one row per activity, `field` = Meta's `event_type`, `change_event_id` = a hash of the activity, the campaign and ad set of an ad set or ad from the entity snapshots, `actor` = `actor_name` (hashed for agents) |

**Store**

| Table | Grain | Source |
|---|---|---|
| `core.store_engagement_daily` | app × day × country × source type (`source_type`) | ASC Analytics (impressions, page views, taps), Play `store_performance` (visitors, acquisitions). ASC since P4.06: one row per line of the newest DAILY instance of each app day (Apple's dimensions, `counts`, `unique_counts`, `processing_date`, `privacy_note`) |
| `core.store_installs_daily` | app × day × country × dimension (device, version, source; whichever the store provides) | ASC Analytics Downloads, Play `installs`. ASC Analytics since P4.06: first-time downloads and redownloads per line of the newest instance of each app day, with download type, version, device, source and `privacy_note`; updates and restores stay in raw. Play since P4.07: the country lines of the newest generation of each `stats/installs` file |
| `core.store_sales` | sales row (ASC Sales & Trends / Play sales/earnings) | Units, `proceeds`, `currency`, country, SKU. ASC since P4.05: one row per SALES line of the newest file of each vendor day, Apple's per-unit `developer_proceeds_per_unit` and `customer_price_per_unit` as reported (never multiplied or converted) |
| `core.store_reviews` | review | Rating, text, country, version, date, reply. ASC since P4.05 (`keyed_upsert` on the review id; text untrusted, nickname hashed for agents); Play since P4.07 (Reviews API + bucket review files, newest review update wins, `reviewer_language`, `updated_at`) |
| `core.store_vitals_daily` | app × day × metric | Play Vitals, ASC Crashes (opt-in). Play since P4.07: Reporting API crash, ANR and slow start metric sets per Pacific day, one row per metric and dimension combination, `value` `vendor_computed` |

**Revenue and subscriptions (provider-independent unified schema + provider-specific tables)**

| Table | Grain | Note |
|---|---|---|
| `core.transactions` | store transaction × observation revision | A **mutable** observation of the transaction (e.g. a RevenueCat export row is updated after a refund): `provider`, `store_transaction_id`, `original_store_transaction_id`, `purchased_at`, `refunded_at`, `price` and `purchase_price` (with their post-refund distinction), tax/commission percentages, `is_trial_period`, `is_trial_conversion`, `renewal_number`, `presented_offering`, `offer`, `rc_original_app_user_id`, `rc_last_seen_app_user_id_alias`; `keyed_upsert` |
| `link.transaction_xref` | records of the same store transaction in different sources | Links the copies in RevenueCat, Superwall, Adapty and the store report through `store_transaction_id`; unresolved ones are explicitly marked. The agent chooses which basis to use; double counting is prevented |
| `core.revenue_events` | lifecycle event (immutable) | `provider` (revenuecat/adapty/superwall/store), `user_key`, `event_type` (common enum: `trial_start`, `trial_convert`, `initial_purchase`, `renewal`, `cancellation`, `uncancellation`, `expiration`, `billing_issue`, `refund`, `product_change`, `non_renewing_purchase`), `raw_event_type`, `product_id`, `store`, `environment`, `price` + `currency`, `proceeds`, `tax`, `commission` (as the provider gives them), `*_usd` (`vendor_reported`), `country`, `renewal_number`, `period_type`, `occurred_at`, `transaction_id`, `original_transaction_id`, `amount_semantics` (e.g. whether the amount is negative in a refund event, whether it is net in a transaction observation). **Not summed** with transaction observations (in the catalog: `overlaps_with:core.transactions`) |
| `core.subscriptions` | subscription (current state) | Status, period dates, auto-renewal |
| `core.customers` | provider customer | `first_seen_at`, `last_seen_at`, country, platform, app version |
| `core.customer_attributes` | customer × key | `key`, `value`, `updated_at`. RevenueCat `$mediaSource`, `$campaign`, `$adGroup`, `$keyword`, `$appleAds*`, `$firebaseAppInstanceId`… |
| `core.paywall_events` | event | Superwall/Adapty paywall view, close and conversion events; placement, paywall, experiment |
| `core.experiments` | experiment × variant | RevenueCat/Superwall/Adapty experiment definitions (if the provider supplies them) |
| `core.experiment_enrollments` | user × experiment × variant | Enrollment and exposure records are separate; RevenueCat `enrolled_experiments_by_layer`, Superwall and Adapty events |
| `core.vendor_charts` | provider chart × day × segment | RevenueCat Charts, Adapty analytics export, Superwall hourly summaries; **always `vendor_computed = true`**; Tenjin since P6.07: cohort metrics of the spend report (`spend_cohort`, install day × channel × campaign × country) |

**Analytics (Firebase / GA4)**

| Table | Grain | Note |
|---|---|---|
| `core.ga4_report_rows` | report definition × row × metric | `report_def_id`, `range_start`/`range_end` (agent reports), `dimensions` (JSON object), `metric`, `value`, `thresholded`, `sampled`, `other_row_loss`; default definitions in `meta.ga4_report_defs`, agent ones saved per project in `state.sqlite` |
| `core.firebase_events` | event (deep mode) | `event_ts` (UTC), `source_date`/`source_tz` (the property's day), `event_name`, `user_pseudo_id`, `user_id`, `platform`, `app_store_id`, `app_version`, `country`, `traffic_source_*`, `params` (MAP), `user_props` (MAP); the lake partitions by dataset and month (P5.03) |

**Ad revenue**

| Table | Grain | Source |
|---|---|---|
| `core.ad_revenue_daily` | app × day × country × format × network × ad unit | AdMob (network/mediation), MAX Revenue Reporting; AdMob since P5.04: `report` (`network`/`mediation`, overlapping, never added), `revenue` (estimated earnings) + `currency`, `impressions`, `clicks`, `ad_requests`, `matched_requests`, `warnings`; project from the `ad_unit` binding; MAX since P5.05: `report` `max`, UTC days, USD, AppLovin's `ecpm` (`vendor_computed`); Tenjin since P6.07: `report` `tenjin`, ad revenue per channel and country in USD, project from the `mmp_app` binding |
| `core.user_ad_revenue` | user × day × ad unit | MAX User-Level (IDFA/GAID, IDFV, `user_id`, impressions, revenue); since P5.05: `advertising_id` and `idfv` hashed for agents, `placement`, project from the `applovin_max` `ad_unit` binding |

**MMP**

| Table | Grain | Source |
|---|---|---|
| `core.mmp_aggregate_daily` | MMP × app × day × media source × campaign × country | AppsFlyer aggregate, Adjust Report Service, Tenjin; AppsFlyer since P6.05: `geo_by_date_report` and `partners_by_date_report` (`report`, overlapping, never added), counts, `total_revenue`/`total_cost` in USD, ratios left in raw; project from the `mmp_app` binding; Adjust since P6.06: `parquet_report` per network (`media_source`), campaign and country with `attribution_source`/`cohort_maturity` as asked, cost and all revenue in USD; Tenjin since P6.07: the spend report (`report` spend) per channel (`media_source`), campaign and country, Tenjin's tracked installs/clicks/impressions, `total_cost` = spend in USD, no revenue |
| `core.mmp_installs` | attributed install (raw) | AppsFlyer raw, Adjust bucket; AppsFlyer since P6.05: `installs_report` and `organic_installs_report` with touch, `conversion_type`, `is_primary_attribution`, `reengagement_window` (P7.04), cost, device IDs (hashed for agents) and Meta-attributed campaign fields only in hidden `meta_amm_fields`; Adjust since P6.06: install, reinstall and reattribution lines of the cloud storage upload (`report` `cloud_storage_upload`, `adid`) |
| `core.mmp_events` | in-app event (raw) | Same; AppsFlyer since P6.05: in-app events (organic too), uninstalls and `ad_revenue_raw`, revenue as the SDK sent it with its currency; Adjust since P6.06: event, uninstall and ad revenue lines of the upload |

**Other**

| Table | Note |
|---|---|
| `core.fx_rates` | ECB daily reference rates (`source_date`, `source_tz`, `base`, `quote`, `rate` as `DECIMAL(38,9)`; the day is `source_date` per V-03). One row per business day and currency, units of `quote` per one EUR. A source that requires no credentials (C-17, [ecb-fx](../connectors/ecb-fx.md)); public reference data with no `project_id`, readable from every project scope. |
