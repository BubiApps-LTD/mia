# Review by Claude Sonnet 5.5

Method: I read the whole blueprint, then checked platform and API claims against official docs where they were reachable. A few vendor pages did not return their full text (Apple changelog, RevenueCat column catalog, Meta Platform Terms, Google Ads API terms). I mark claims that rest on secondary sources or on my own engineering judgement as such. Several of the blueprint's dated claims (developer-token sunset, Meta windows, Apple Ads v5 sunset, MCP 2026-07-28) checked out. The findings below are what remains after those checks.

## Findings

### F-01 Sandbox settings are DuckDB-instance-global, so the "connection pool with its own limits" design cannot work as written
- Section: §7.3, §11.4, §17, T-01, S-02, SP-01
- Type: design-risk
- Severity: blocker
- Finding: §11.4 applies `enable_external_access=false`, `disabled_filesystems`, `memory_limit`, `threads` and `lock_configuration` "when a connection opens" for the agent pool. §7.3 and §17 then claim agent queries get 50% of `memory_limit` and half of `threads`. In DuckDB these are GLOBAL options (database-instance scope), not per-connection. Locking them for the agent pool also locks and restricts the ingestion and warehouse-builder connections that share the instance. They then could not write Parquet or run `COPY`. §11.4 also contradicts itself: raw views read the lake through LocalFileSystem, and a view is evaluated with the querying connection's settings. So "disable LocalFileSystem, but raw views are defined in the admin connection" does not work. Per-connection `operator_memory_limit` exists, but the instance-wide `memory_limit` is the real guard against an OOM that kills ingestion. SP-01 only tests stability and `interrupt()`. It does not test isolation.
- Evidence:
  - https://duckdb.org/docs/2.0/configuration/overview.html lists `memory_limit`, `threads`, `enable_external_access` and `lock_configuration` under GLOBAL options. Only a few options, such as `operator_memory_limit`, are per connection.
  - https://duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview.html describes `lock_configuration` and startup-only options as instance state. It does not describe per-connection hardening.
  - https://duckdb.org/docs/2.0/connect/concurrency.html says read-only mode lets many processes read but none write while a writer holds the file. Multi-process writing needs Quack.
- Suggested fix: Make the agent sandbox a separate DuckDB instance with its own `memory_limit`, `threads` and locked config. Options to test in SP-01:
  - (a) A publish step: after each warehouse run, atomically write a read-only snapshot of `core/hist/link/meta` (a DuckDB file, or Parquet exports) that the sandbox instance attaches read-only.
  - (b) A sandbox worker process inside the same container that reads only that snapshot or Parquet.
  Then drop the "admin connection defines raw views" idea. Add to SP-01 a test where the sandbox OOMs and spills while ingestion keeps running. Also test the "same file, different config, same process" error, which DuckDB is known to raise.
- Conflicts with a locked decision?: no. #10 is still met: one container, DuckDB, Parquet and SQLite.

### F-02 Row-key "latest-wins" leaves phantom rows when a restated pull drops or zeroes a row
- Section: V-02, §3.2, §8.2, T-02
- Type: design-risk
- Severity: blocker
- Finding: `core` is defined as "for the same natural key, pick the latest `pulled_at`". Sources restate by replacing a whole window or partition, not by updating keys. Examples: a Meta country × action row that disappears after a restatement, a Google Play monthly CSV that is regenerated, an ASC Analytics instance that "replaces" the older instance for the same `Date`, and AppsFlyer and MAX re-pulls. Under row-level latest-wins, the old row from an earlier pull stays in `core` forever as a ghost. Spend, revenue and conversion totals then drift upward. Since MIA calculates nothing and the agent sums `core`, this error is silent. `warehouse:rebuild` equivalence would not catch it, because both paths share the same flaw.
- Evidence:
  - https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections, cited in §29, itself says a newer instance replaces older ones for the same date.
  - The blueprint's own §10.7 says the Play monthly file "changes entirely".
- Suggested fix:
  - Define latest-wins at the `(source, stream, account, date-or-window-key)` level: `core` takes all rows from the newest successful pull that covered that key.
  - Rows missing from the newest covering pull are absent from `core`. They are kept in `hist` with a `retracted_at`.
  - Declare `replacement_grain` per stream in the connector contract (T-03), and add a golden test where a row vanishes on re-pull.

### F-03 Meta write family (and read semantics) ignores the legacy AAC/ASC API deprecation and the Advantage+ structure
- Section: §10.11, §12.2, SP-02, R-01
- Type: sector-correction
- Severity: major
- Finding: The Meta section never mentions the Advantage+ restructure. Meta blocks create and update on legacy Advantage App/Shopping Campaigns (AAC/ASC) through the Marketing API. This applies from v25.0 and was extended to all versions after 2026-05-19. Editing is explicitly blocked on `POST /{campaign-id}`. Meta's post says that in v26.0 (estimated September 2026) the remaining legacy ASC/AAC campaigns are paused. It does not say whether status, budget, bid or geo edits remain allowed on non-ECBC legacy campaigns after v25. Most mobile UA on Meta runs through these campaign types. Migrated campaigns show `smart_promotion_type=GUIDED_CREATION`. `APP_INSTALLS` reaches state `ADVANTAGE_PLUS_APP` only with budget, audience and placement all automated. The requirement is Advantage+ audience or geo-only targeting and no placement controls. This breaks the §10.11 and §12.2 plan to "read the whole targeting object and write back only countries". The plan to set `bid_amount`/`roas_average_floor` at the ad set may also not apply to Advantage+ campaign budget structure. `core.ad_campaigns` has no field for `smart_promotion_type` or the Advantage+ state.
- Evidence:
  - https://developers.facebook.com/blog/post/2026/02/13/asc-and-aac-deprecation-mapi-v25/ says ASC/AAC can no longer be created or updated from v25.0 and all versions after 2026-05-19. ECBC campaigns stay editable until v26.0, and remaining legacy campaigns are paused in v26.0.
  - https://ppc.land/meta-deprecates-legacy-campaign-apis-for-advantage-structure/ says migrated campaigns show `GUIDED_CREATION`, and that `ADVANTAGE_PLUS_APP` needs no placement controls and geo-only or Advantage+ audience targeting.
- Suggested fix:
  - Add `smart_promotion_type`, `advantage_state_info` (campaign, ad set) and whether budget is campaign-level to `core.ad_campaigns/ad_sets`.
  - Make a P4 spike (extend SP-02) that tests status, budget, bid and geo writes on three campaign states: a legacy-migrated campaign, a new Advantage+ app campaign, and a manual app campaign. Record the results in `actions_capabilities`.
  - Define a fallback for Meta in §12.2: if the API refuses the write, the proposal shows an "apply manually in Ads Manager" step. MIA still reads the result back.

### F-04 The tall performance and conversion tables invite silent double-counting by the agent
- Section: §8.5 (`core.ad_performance_daily`, `core.ad_conversions_daily`), §3.2, §8.10
- Type: design-risk
- Severity: major
- Finding: `ad_performance_daily` mixes account, campaign, ad set, ad and keyword levels in one table (`level`, `entity_id`). It also mixes country-grain and `country = NULL` rows. `ad_conversions_daily` stores several attribution windows and `action_type`s per entity-day. These rows are nested or overlapping. A naive agent `SUM(spend)` over the table can count the same spend 4 to 5 times. A sum over `1d_click`, `7d_click` and `28d_click` counts the same conversion up to three times. Meta's `actions` also carries overlapping action types for the same event. Meta unique metrics (reach, frequency) are non-additive. MIA may not compute metrics (locked #1), but nothing in the data model or catalog stops these mistakes, and the owner's tROAS question depends on spend and conversion totals.
- Evidence:
  - https://developers.facebook.com/blog/post/2025/10/16/ads-insights-api-metric-availability-updates/ says unique-count fields have different retention. They are separate non-additive metric families.
  - The blueprint itself describes `action_type × attribution_window` grain in §8.5.
- Suggested fix:
  - One physical table per level and country grain (`ad_perf_campaign_daily`, `_adset_`, `_ad_`, `_keyword_`, `_country_`), each with a non-overlapping grain. Alternatively keep the table but put non-overlapping variants behind views and hide the mixed table from `catalog_list`.
  - Add `additivity` (`sum_safe` / `not_additive` / `overlaps_with:<col>`) to `meta.columns`. This is a documentation attribute, not a metric.
  - Make `catalog_describe` surface it, and add an `instructions:lint` rule that it appears in the instructions.

### F-05 `sql_query` output limits (10,000 rows, 4 MB) far exceed what MCP clients will accept
- Section: §11.4, §11.5
- Type: design-risk
- Severity: major
- Finding: Claude Code limits MCP tool output to 25,000 tokens by default and warns at 10,000. The blueprint's default of 1,000 rows and 4 MB, with a maximum of 10,000 rows, is roughly 1M tokens at the upper bound. Responses return both `structuredContent` and an identical JSON text copy, which doubles the token cost. In practice results get truncated or saved to a file the agent cannot see, and the provenance block (U-03) may be cut off.
- Evidence: https://code.claude.com/docs/en/mcp: default `MAX_MCP_OUTPUT_TOKENS` is 25,000, with a fixed warning at 10,000. Text results over 50,000 characters are saved to a file.
- Suggested fix:
  - Cap by estimated tokens. The default should be at most about 8,000 tokens including provenance, with a hard maximum near 20,000.
  - Put provenance first, in a compact form, so truncation never drops it.
  - Return a compact text table or CSV rather than duplicating JSON as text. Keep `structuredContent` for clients that use it.
  - `sql_page` should paginate by tokens. Add a `mcp:conformance` test that a 10,000-row query returns under the budget.

### F-06 Append-only per-pull Parquet files in date partitions will explode into millions of small files
- Section: §7.6, V-01, V-02, §8.9, §9.2
- Type: design-risk
- Severity: major
- Finding: Each pull writes `date=<d>/pull=<ts>-<uuid>.parquet`. A 28-day restatement window re-pulled every 6 hours writes 28 date partitions × 4 pulls = 112 new files per stream per account per day. Over a year with 10 streams and 5 accounts this is about 2 million files. DuckDB `read_parquet` with hive globbing, `raw.*` views and the `hist.*_versions` scans slow down sharply. Backups and the `mia backup` archive balloon, because mostly unchanged rows are re-stored every time. `mia compact` is off by default and only covers `hist`.
- Evidence: Engineering judgement from the blueprint's own §9.2 and §10 cadences (Meta 28 days, GA4 14 days, Google Ads 30 days). SP-12 does not measure file count.
- Suggested fix:
  - Write one file per pull (or per pull and month) with `source_date` as a column, not a date partition per pull. Or write a version only when a row's content hash changed since the last pull, and record "unchanged" in `meta.pulls`.
  - Make background compaction of closed windows default-on for `raw` while preserving V-01 semantics (a rewritten file is a new object with a manifest entry).
  - Add file count and open time to SP-12 and `perf:bench`.

### F-07 No ingestion of platform change history; SCD2 from daily snapshots misses intraday changes and the actor
- Section: §8.6 (`hist.ad_entity_changes`), V-06, §10.8-§10.13, Q-02
- Type: gap
- Severity: major
- Finding: The history of bids, budgets and status comes only from MIA's own snapshots (daily, plus after MIA writes). Meta allows 4 budget changes per ad set per hour, and many changes happen intraday. Snapshots cannot reconstruct that. They also cannot say whether a change was made by a human, by the API or by platform automation. That matters for judging "this ad set improved after I changed X". All four networks expose a change log, and these have limited lookback, so they belong on the V-06 short-retention list: Google Ads `change_event` is limited to the last 30 days, Apple Ads change history to 6 months, and Meta has the account `activities` edge (third-party docs report 7 to 30 days; verify).
- Evidence:
  - https://developers.google.com/google-ads/api/docs/change-event: queries must be within the past 30 days. Records are old/new values plus client type. It can take 3 minutes to appear, and Editor changes are not covered.
  - https://developer.apple.com/documentation/apple-ads-platform-api/change-history-endpoints.md: query + detail endpoints with who/what/when and field-level old/new values. Maximum lookback is 6 months.
  - https://docs.zernio.com/ad-accounts/get-ads-activity-log (secondary): Meta `/act_X/activities`.
- Suggested fix: Add a `core.ad_change_events` stream per network (actor type, actor, time, entity, field, old, new, source `ui|api|automation`). Add them to V-06, with a daily pull and the Google 30-day window treated as short retention. Join `hist.ad_entity_changes` to it. Add `entity_history` output columns for actor and source.

### F-08 RevenueCat Scheduled Exports only provide a Transactions feed; customers, subscriptions and attributes need REST
- Section: §10.3, C-01, SP-03, Q-05, Q-08
- Type: factual-error
- Severity: major
- Finding: §10.3 calls the export the "preferred path" and says it covers customers, subscriptions, attributes and `refunded_at`. The documentation lists two feeds: Transactions and In-App Currency. It does not describe a customers, subscriptions or subscriber-attributes dataset. Sub-daily incremental delivery is Enterprise-only, and the default is once per day. The Apple Ads and other attribution fields feeding `core.customer_attributes` and `link.attribution_claims` are not described as export columns. I could not fetch the column catalog, so confirm it. The identity columns I could confirm (`rc_original_app_user_id`, `rc_last_seen_app_user_id_alias`) differ from the names the blueprint implies. Refunds: I found no `refunded_at` column in the search results (price remains set for refunded transactions). If the attribution fields are missing, the "preferred path" cannot fill the tables that Q-05 and Q-08 depend on, and the full-customer REST crawl is not a fallback but a requirement.
- Evidence:
  - https://www.revenuecat.com/docs/integrations/scheduled-data-exports: plan gating (post-Sept-2023, legacy Grow/Pro, Enterprise). Feeds are Transactions and In-App Currency. Daily by default. Incremental delivery every 4 to 24 hours is Enterprise.
  - https://www.revenuecat.com/docs/integrations/scheduled-data-exports/selecting-columns: column catalog is in the dashboard. Mentions `enrolled_experiments_by_layer`.
- Suggested fix:
  - Make SP-03 a hard P0 spike: list the actual export columns against `core.revenue_events`, `core.customers` and `core.customer_attributes`.
  - Rewrite C-01 as export for transactions plus REST (or webhook) for attributes, with an honest size and time estimate for the REST crawl.
  - Add the `presented_offering`, `offer`, `offer_type` and `enrolled_experiments_by_layer` columns to `core.revenue_events`, since the export has them and they feed Q-07.

### F-09 Q-07 (price, paywall, onboarding change) has no price, offering or paywall configuration history
- Section: Q-07, §8.5 (`core.products`, `core.experiments`), §8.6
- Type: gap
- Severity: major
- Finding: Q-07 says "product and price history (from the product and price fields in transactions)". That shows only the price at the moment of each transaction. It cannot show when a price schedule changed, which storefronts got which price points, or which offering or paywall was current for which audience over time. `core.products` stores only the current price. Apple has price schedules and price points per storefront. Google Play base plans carry regional pricing. RevenueCat has offerings, packages and current-offering targeting. Superwall and Adapty have paywall and placement configuration. Without this history the agent cannot separate "conversion fell because we changed the price on date X" from other causes.
- Evidence: Transactions export columns for offering and experiment context exist (https://www.revenuecat.com/docs/integrations/scheduled-data-exports), but no stream covers configuration. Price schedules are separate resources in the ASC and Play APIs (I did not re-fetch them; verify in P4).
- Suggested fix: Add SCD2 tables `hist.product_prices` (store, product, territory, price, effective period), `hist.offerings` / `hist.paywall_config` (RevenueCat offerings via REST, Superwall and Adapty paywall and placement config), populated by snapshot plus diff. Keep them as raw configuration, with no computed lift.

### F-10 Personal data, erasure and platform-terms exposure when user-level data flows to a third-party LLM
- Section: §8.5 (`core.user_ad_revenue`, `core.mmp_installs`, `core.firebase_events`, `link.user_identity`), V-01, U-05, §15
- Type: design-risk
- Severity: major
- Finding: MIA stores IDFA, GAID, IDFV, `user_pseudo_id`, `customer_user_id`, revenue and campaign claims per user. `sql_query` then lets the agent read them, which sends them to the LLM provider. This is personal data under GDPR and similar laws, and ATT/consent rules apply to the IDFA. The blueprint's V-01 treats raw as immutable except for the retention policy, with no handling for erasure requests. Platform terms may also limit moving platform data to third parties or to model training. The Meta Platform Terms summary I found (secondary source) bars using Platform Data to train competing products or moving it to ad networks. The Google Ads API terms say they allow monitoring and audit. I could not find explicit text on LLM use in either. This needs a legal read, not an assumption. The data stays "with the user", but the agent's vendor is a processor the user may not have signed a DPA with, and consumer plans may train on chats.
- Evidence:
  - https://conductatlas.com/platform/meta/meta-platform-policy/platform-data-use-restrictions/ (secondary, unverified wording).
  - https://developers.google.com/google-ads/api/terms: could not be fetched in full.
- Suggested fix:
  - Add `pii_class` (`none|pseudonymous_id|ad_id|direct`) to the catalog.
  - By default expose hashed or truncated identifiers to MCP, with raw IDs available only to the join machinery. Add a per-table "exposed to MCP" switch.
  - Add a `mia purge --user-key` path that rewrites the affected Parquet files, and state in V-01 that erasure is the one allowed exception.
  - Add a legal-review task (new M-item) for Meta, Google, Apple and TikTok API terms regarding LLM processing, and put a short note in `docs/` about which agent plans do not train on data.

### F-11 API drift is the main maintenance risk and the plan to catch it is weak
- Section: R-01, T-08, §9.5, §18.6, K3
- Type: phase/acceptance
- Severity: major
- Finding: In the last 12 months, the networks you target made at least four breaking changes: Meta legacy AAC/ASC API blocking and attribution-window removal (2026-01-12), Google Ads developer-token sunset (2026-09-09), the Apple Ads v5 shutdown (2027-01-26) with the new Platform API, and the Apple age/gender attribution change (2026-09-01). Recorded fixtures (§9.5) pass forever and cannot detect live drift. `mia dev live-check` is manual, and CI is manual (`workflow_dispatch`). Nothing scheduled checks real API behavior, so connectors would break silently for open-source users. R-01's mitigation ("changelog tracking, routines") is unspecified.
- Evidence:
  - https://developers.google.com/google-ads/api/docs/api-policy/developer-token: sunset date and "future major version" rejection.
  - https://developer.apple.com/documentation/apple-ads-platform-api/changelog-apple-ads-platform-api and https://9to5mac.com/2026/04/02/apple-details-plan-to-sunset-ads-campaign-management-api-in-2027/: v5 shutdown.
  - https://developers.facebook.com/blog/post/2025/10/16/ads-insights-api-metric-availability-updates/ and the v25 blog above.
- Suggested fix: Add a P11/P12 deliverable: a scheduled maintainer-side canary (using a routine under the owner's own machine rules) that runs `live-check` for every connector against BubiApps accounts and posts a `connector-health` file or issue. Add a deprecation register (`docs/deprecations.yaml` with date and owner) that a gate checks against T-08 constants. Expose `api_version` and known sunset date in `meta.streams` so users see it.

### F-12 Project assignment is stamped at ingest, but the link layer arrives after the connectors
- Section: U-09, §8.4, §3.4, P1, P4, P7
- Type: phase/acceptance
- Severity: major
- Finding: §8.4 puts `project_id` and `app_id` on every fact row, and P1 says rows get `project_id` at ingestion. The campaign → app → project links (`link.campaign_app`) are only built in P7, after P4 to P6 ingest data. Users also reassign campaigns later (the "Unassigned" list), which must change history retroactively. If `project_id` is written at pull time into Parquet and V-01 forbids rewrite, past rows keep the old project. The result is wrong isolation (U-09) for historical data, and `scn_project_isolation` at P3 can only pass on demo data.
- Evidence: Internal inconsistency in §8.4, V-01, P1, P7.
- Suggested fix: Do not store `project_id` in raw. Compute it in `core` through a join to `core.project_bindings` at model time, so a rebind only needs a warehouse rebuild of affected models. Move the minimal `link.campaign_app` and `project_bindings` model to P1/P2 (before P4), leaving the richer identity and claims tables in P7. Add an acceptance test: rebind a campaign, rebuild, and verify old rows move.

### F-13 Pilot acceptance has no ground truth and no agent-in-the-loop evaluation
- Section: P7, P11, §19, Q-01..Q-08
- Type: phase/acceptance
- Severity: major
- Finding: P11 accepts when the owner finds each answer correct. `scn_agent_troas_data_path` only checks that the agent finds the right tables on demo data. Nothing tests that real MIA numbers match the sources, or that a real agent, run with a fixed question set, reaches the right result from the data. The hardest failure modes are silent: double counting (F-04), ghost rows (F-02), time-zone shifts and mixed currencies. A subjective pilot would not expose them.
- Evidence: Blueprint §19.2 scenario registry and P11 acceptance text.
- Suggested fix:
  - Add reconciliation checks to the pilot: for 30 days, compare MIA totals (spend per network, store proceeds, RevenueCat revenue) with each platform UI or its reported totals, with a tolerance and a documented known-cause list. This is QA of ingestion, not a MIA metric.
  - Give the demo generator known ground truth (true spend, installs, revenue by cohort) and add a gated eval: a fixed agent runs the Q-01..Q-08 prompts against demo data over MCP, and the checker compares final numbers with the known truth.
  - Make "reconciliation within tolerance" a P11 exit criterion.

### F-14 Meta Insights quota and backfill are under-specified for the "Limited" tier
- Section: §10.11, SP-02, J-01
- Type: sector-correction
- Severity: major
- Finding: §10.11 only discusses the `ads_management` score. The development (Limited) tier also has a separate Insights quota of 600/hour plus 400 per active ad. There is an app-level Insights throttle too (error 4, subcodes 1504022/1504039). A first backfill of 37 months at ad level × country × `action_type` is large and often fails with "reduce the amount of data" errors, so chunking by day and by campaign is needed. Since 2026-01-12, unique-count fields and hourly breakdowns are limited to 13 months and frequency to 6 months, so a 37-month backfill must split metric sets by retention. SP-02 only tests "daily sync plus 20 writes/day", not the backfill. That makes J-01's "15 minutes to first answer" unrealistic for Meta.
- Evidence:
  - https://developers.facebook.com/documentation/ads-commerce/marketing-api/overview/rate-limiting.md: Insights quota values, app-level throttle codes, tier names (Limited/Full), requirement for Full (500+ calls in 15 days, under 15% errors).
  - https://developers.facebook.com/blog/post/2025/10/16/ads-insights-api-metric-availability-updates/: retention changes.
- Suggested fix: Add to SP-02 a measured backfill (one real account, 12 months, ad × country × actions) and record job count, wall-clock time and error codes. Define per-stream metric sets by retention (`totals_37m`, `unique_13m`). Make backfill order and chunking explicit in the connector (day-chunked, campaign-chunked). Set J-01's Meta expectation to "newest 30 days first, rest in the background".

### F-15 Remote-only MCP for claude.ai and ChatGPT pushes users to expose an ad-writing server; no local bridge for Claude Desktop
- Section: §7.5, §11.1, §11.2, P10
- Type: design-risk
- Severity: major
- Finding: The only transport is Streamable HTTP, and claude.ai and ChatGPT need a public HTTPS URL with OAuth. Request-header (bearer) auth for custom connectors is a beta for a limited set of organizations. So most users who want Claude Desktop or ChatGPT must publish a service that holds ad-account write capability and user-level data (Caddy, Tunnel or Funnel). The blueprint accepts this. But Claude documents two alternatives: a local desktop extension (MCPB) that runs on the user's computer, and MCP tunnels for private networks. A tiny `mia mcp-stdio` bridge (stdio to the local HTTP endpoint, using the same bearer token) or an MCPB bundle would let the Claude Desktop path work with the default `127.0.0.1` binding.
- Evidence: https://claude.com/docs/connectors/custom: remote connectors need an HTTPS URL; request headers are beta and limited; desktop extensions run locally; MCP tunnels exist for private networks. https://code.claude.com/docs/en/mcp: stdio is the local transport.
- Suggested fix: Add a P3 deliverable: `mia mcp-stdio` proxy (and later an `.mcpb` package) for Claude Desktop and any stdio-only client. Keep P10's OAuth for claude.ai web and ChatGPT, but document that public exposure is optional. Add to `scn_oauth_remote_client` a negative test that write tools are not reachable with a read-only token.

### F-16 iOS tROAS: SKAN and AdAttributionKit coverage is thin and MMP SKAN streams are missing
- Section: §8.5 (`core.ad_skan_daily`), C-14, C-15, C-16, §5 (known limits), Q-01
- Type: gap
- Severity: major
- Finding: iOS Meta, Google and TikTok revenue attribution is aggregate. The owner's tROAS question for these networks therefore depends on (a) the network-reported purchase value (needs the app to send purchase events), and (b) SKAN conversion values that must be decoded with the app's own schema. `core.ad_skan_daily` stores only the platform-reported counts. AppsFlyer and Adjust connectors list no SKAN report streams (only Tenjin has `sk_ad_network_report`), although MMPs return decoded SKAN revenue and cohort data. AdAttributionKit (iOS 17.4+) is not mentioned. Apple Search Ads supports it, and sources disagree on SKAN's timeline, so the table should not be SKAN-specific. Android's Attribution Reporting API was retired by Google (October 2025 announcement), so no Android table is needed there. The blueprint does not claim otherwise.
- Evidence:
  - https://privacysandbox.google.com/blog/update-on-plans-for-privacy-sandbox-technologies: Google retires most Privacy Sandbox technologies, including Attribution Reporting.
  - https://www.singular.net/blog/apple-search-ads-skadnetwork-adattributionkit/ and https://www.revenuecat.com/blog/growth/adattributionkit-what-is-it.md: AdAttributionKit as the successor, running in parallel with SKAN (secondary).
- Suggested fix: Rename to `core.ad_apple_attribution_daily` with `framework` (`skan|aak`), `version`, `postback_sequence`, `coarse_value`, `fine_value`, `source_identifier`, `reengagement`. Add SKAN streams for AppsFlyer, Adjust and Tenjin. Add the app's conversion-value schema location (a repo path hint) to `core.apps` so the agent can find it. In the §5 limits, state which iOS paths yield revenue per campaign: Apple Ads (AdServices claims), MMP, network-reported value.

### F-17 Creative-level data is only a `creative_ref`, which blocks the "which ads to pause / scale" question
- Section: §8.5 (`core.ads`), Q-03, §10.10, §10.11
- Type: gap
- Severity: major
- Finding: `core.ads` has `creative_ref` and `format`. To judge an ad the agent needs the creative's identity and content: Meta creative ID, name, video or image hash and URL, copy text and CTA, video length, and which creative an ad shares; Google App campaign assets (text, image, video) with the `performance_label` that `ad_group_ad_asset_view` returns; TikTok creative ID and material. Without it, two ads with different `ad_id` but the same creative cannot be grouped, and creative fatigue or reuse across ad sets is invisible. The blueprint reads `ad_group_ad_asset_view` for Google but has no table for assets. In Google App campaigns, asset-level metrics are limited, so state that in `meta.caveats`.
- Evidence: The blueprint's own §10.10 lists `ad_group_ad_asset_view` and `app_top_combination_view` with no landing table. (Field-level availability should be confirmed per network in P4.)
- Suggested fix: Add `core.creatives` (platform, creative_id, name, type, asset hashes and URLs, text fields, duration, thumbnail URL) and `core.ad_creative_map` (ad_id to creative_id). Add `core.google_asset_perf` with `performance_label` as the platform reports it (`vendor_reported`). Mark user-generated text as untrusted (S-08).

### F-18 Prompt-injection model covers writes only, not data exfiltration, and the proposal text is attacker-influenced
- Section: §15.1, R-05, S-08, §12.1
- Type: design-risk
- Severity: major
- Finding: The mitigation relies on "injection at worst creates a proposal". But the agent session usually has other tools (web fetch, email, code execution) next to MIA's `sql_query`, `repo_read` and user-level tables. Untrusted text enters through review texts, campaign and ad names, event parameters and the repo content itself (comments, README, issue text), and S-08 only marks source data, not repo content. A successful injection can read private data and send it out through the agent's other tools. Also, the `actions_propose` rationale is agent-written text that the panel renders next to the approve button. It can persuade the user or contain markup.
- Evidence: Engineering judgement, no source needed. It follows from the blueprint's own §11.5 (`repo_read`, `sql_query`) and §12.1 (rationale shown in the panel).
- Suggested fix: Mark repo output as untrusted in tool results. Render proposal rationale as plain text only, below the platform-derived before/after diff, and visually separate it. Add a token-level switch "disable user-level tables" and a per-token table allowlist. Add an injection test set to `mcp:conformance` that includes repo content.

### F-19 Entity configuration needed to interpret performance is missing (optimization event, attribution setting, learning and delivery state)
- Section: §8.5 (`core.ad_campaigns`, `core.ad_sets`), Q-02, Q-03
- Type: gap
- Severity: minor
- Finding: `optimization_goal` is the only interpretive field. The agent cannot tell what a Meta ad set optimizes (`promoted_object.custom_event_type`), its `attribution_spec`, its learning-stage status or effective delivery status, or issues info. For Google it cannot tell which conversion actions are primary and which are secondary (value settings), or the bidding goal. For Apple Ads it lacks `cpaGoal` and Search Match status. Scaling advice depends on learning state, since edits can reset learning, and on the conversion event the platform optimizes toward.
- Evidence: Engineering judgement; field availability should be confirmed per API during P4.
- Suggested fix: Add a JSON `config` column plus promoted typed columns (`optimization_event`, `attribution_setting`, `effective_status`, `learning_stage`, `conversion_action_primary`) to the entity tables, and snapshot them into `hist.ad_entity_changes`.

### F-20 Store listing experiments and custom product pages are not captured
- Section: Q-07, §8.5 (`core.store_*`), §10.6, §10.7
- Type: gap
- Severity: minor
- Finding: "What change would improve conversion" includes the store page. Apple Product Page Optimization results and custom product page performance, and Google Play store listing experiments, are tracked in the store consoles. I could not confirm that either is exposed through the APIs or the analytics reports. Apple Ads ads also reference custom product pages, so the ad-to-page link is missing in the model.
- Evidence: https://developer.apple.com/help/app-store-connect-analytics/acquisition/product-page-optimization/ describes PPO results in the console only, with no API mention. The API question is open.
- Suggested fix: Add a spike (SP-16) to check whether the ASC Analytics reports carry custom-product-page dimensions and whether PPO results are available. Record a `meta.caveats` line "experiment results not available via API" if not. Add `product_page_id` to `core.ads` for Apple Ads if the API returns it.

### F-21 RevenueCat identity merges: `user_key` alone cannot follow anonymous-to-identified aliasing
- Section: §8.5 (`core.revenue_events.user_key`, `core.customers`), §8.7 (`link.user_identity`)
- Type: gap
- Severity: minor
- Finding: RevenueCat users change `app_user_id` when the app logs in, and purchases can be transferred or aliased. The export has both an original user ID and a last-seen alias column. If `user_key` is only one of them, cohorts split or double count. Attribution attributes sit on one profile and revenue on another.
- Evidence: https://www.revenuecat.com/docs/integrations/scheduled-data-exports/selecting-columns (secondary search result) shows `rc_original_app_user_id` and `rc_last_seen_app_user_id_alias`.
- Suggested fix: Keep both IDs on `revenue_events` and add `link.user_alias` (customer, alias, first/last seen, `merged_into`). Document in the catalog which key joins to which table.

### F-22 Google OAuth "Testing" refresh-token expiry is known behavior, not a spike
- Section: SP-09, §10.10, §10.14, R-02
- Type: sector-correction
- Severity: minor
- Finding: SP-09 and §10.14 treat the 7-day expiry as uncertain. It is established behavior for external consent screens in "Testing" status. Setup friction for Google Ads and AdMob users is therefore a known first-run step: move to "In production" (with the unverified-app warning and the 100-user cap) or accept weekly re-consent. The Google Ads developer-token sunset claim and the Explorer 2,880 ops/day claim in §10.10 are correct.
- Evidence: https://groups.google.com/g/adwords-api/c/QTdeilIh_QY/m/eOHg0Q9CAgAJ (Google staff advice, not official docs). https://developers.google.com/google-ads/api/docs/api-policy/developer-token confirms the new access model.
- Suggested fix: Move this out of the spike list into `meta.caveats` and the setup guide checklist. Have the connection test detect `invalid_grant` and show "consent screen in Testing" as the first suspected cause.

### F-23 Tool-level hygiene: `hist` snapshots of live reads, bulk "approve all", and stale-check noise
- Section: §12.1, §12.4
- Type: design-risk
- Severity: minor
- Finding: (1) Stale detection compares the entity's whole live state with the proposal-time state. Platform automation (Advantage+ budget shifts, Google bid learning) changes unrelated fields constantly, so most proposals would become `stale`. Compare only the fields the action touches, plus status. (2) "Approve all" creates per-item approvals but one click, so it undermines U-02's "per-operation human approval" intent for plans with many items. Limit it to items below guardrail thresholds and require the item list to be scrolled or expanded. (3) Add an idempotency key per execution so a retry after a timeout cannot apply a Meta budget change twice (budget changes are rate-limited to 4 per hour per ad set).
- Evidence: https://developers.facebook.com/documentation/ads-commerce/marketing-api/overview/rate-limiting.md: 4 budget changes per ad set per hour, error 613/1487632.
- Suggested fix: Specify the stale comparison fields per action type, an execution idempotency key, and a cap on bulk-approve size, in §12.

### F-24 Connector SDK and licensing: DCO plus AGPL-only blocks later relicensing; decide before the repo opens
- Section: §1.5, D-17, §28 (Q3), R-10
- Type: design-risk
- Severity: minor
- Finding: §1.5 and §28 note that a hosted or dual-licensed MIA would need a CLA, and defer the choice. With DCO and AGPL-3.0-only, every external contribution is irrevocably AGPL. BubiApps cannot later offer a commercial license that includes those contributions. P12 opens the repo, so the decision must be made before the first external PR, not "before P12" in a list of open questions.
- Evidence: Blueprint §1.5, §23.2 (hosted MIA trigger).
- Suggested fix: Make it an explicit ADR and blocking M-item for P12: either CLA now (bot-enforced) or accept AGPL-only forever and remove the "hosted MIA" row from §23.2.

### F-25 NFR and sizing details that contradict or lack evidence
- Section: §8.9, §10.9, §17, SP-12
- Type: factual-error
- Severity: minor
- Finding: §8.9 sizes deep mode at 2.5M events/day, but §10.9 says standard GA4 properties export at most 1M events/day. The 2.5M case applies only to properties without that cap. The NFR "500M events, date-filtered funnel p95 under 8 s on 4 vCPU / 8 GB" is not credible for funnel queries that sort by user and time. Those need window functions or `GROUP BY user` over tens of millions of rows and will spill. The §17 target says nothing about concurrent ingestion, which F-01 shows is the real bottleneck.
- Evidence: Blueprint §8.9 versus §10.9 text; DuckDB spilling behavior is general knowledge (not re-verified).
- Suggested fix: Make SP-12 measure funnel-shaped queries (per-user ordering) with concurrent ingestion, and set the target from that. Fix the 2.5M example or label it "GA4 360 / uncapped".

## Challenges to locked decisions

1. Locked #8 (writes in v1, four networks): not a challenge to the decision, but a fallback. If the Meta spike in F-03 shows the API refuses edits on the campaign types BubiApps actually uses, ship Meta as "propose + deep link to Ads Manager + MIA reads back" and keep API-applied writes for Google Ads and Apple Ads. This stays inside the decision.
2. No other locked decision looks harmful. The fixes above (additivity metadata, `pii_class`, change-history streams, price and offering history, a separate sandbox instance) are normalization and storage, not metrics.

## Things the blueprint got right that you verified

- Google Ads: developer tokens sunset on 2026-09-09 and are ignored by the API. The Explorer tier (2,880 ops/day on production accounts, automated review) exists as described (https://developers.google.com/google-ads/api/docs/api-policy/developer-token).
- Meta: the ads_management formula (300 or 100,000 + 40 per active ad), the 4 budget changes per ad set per hour (error 613/1487632), the Full-access criteria, and the removal of `7d_view`/`28d_view` on 2026-01-12 with `1d_ev` kept (rate-limiting doc and the 2025-10-16 changelog post).
- Apple Ads: the Platform API replaces Campaign Management API v5, which shuts down on 2027-01-26 (https://9to5mac.com/2026/04/02/apple-details-plan-to-sunset-ads-campaign-management-api-in-2027/). The 2026-09-01 end of attribution for age and gender targeted ad groups also matches secondary sources (Singular, AppsFlyer bulletins).
- MCP 2026-07-28: stateless protocol with `server/discover`, deterministic `tools/list`, DCR deprecated in favor of Client ID Metadata Documents, `iss` validation, `ttlMs` caching fields (https://modelcontextprotocol.io/specification/2026-07-28/changelog).
- ASC Analytics Reports: Admin role needed for the first request, ONGOING plus ONE_TIME_SNAPSHOT, a 5-user threshold with noise, and that these reports replace the legacy subscription reports (https://developer.apple.com/help/app-store-connect-analytics/overview/analytics-reports-api).
