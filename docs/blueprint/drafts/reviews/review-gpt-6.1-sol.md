# Review by GPT-6 (Codex)

Reviewed all 1,855 lines. Research checked against documentation available on **2026-10-30**. Findings below distinguish documented platform behavior from architectural consequences inferred from the blueprint.

## Findings

### F-01 Project-filtered views do not establish a security boundary

- **Section:** §3.4, §11.4–11.6, §19.3
- **Type:** design-risk
- **Severity:** blocker
- **Finding:** Shadowing tables with filtered views does not prevent SQL from addressing the underlying catalog through qualified names or other relation-producing functions. Filtering raw data by *pull* is also insufficient when one account-level report contains several projects. Isolation is underspecified outside SQL: catalog example rows, operational metadata, resources, action evidence and cached `query_id` results can expose another project.
- **Evidence:** [DuckDB schema resolution](https://duckdb.org/docs/2.0/configuration/overview) distinguishes catalog-qualified references from search-path resolution. [DuckDB secure views](https://duckdb.org/docs/2.0/sql/statements/create_view) explicitly address information leakage through statistics and query plans. [MCP security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) requires authorization checks on state handles.
- **Suggested fix:** Specify an authorization-aware SQL compiler that resolves and allowlists every relation and function, rejects access to backing catalogs and dynamic SQL, and applies row-level filtering inside mixed-project pulls. Bind cached results to token, project and authorization revision. Extend isolation tests to every tool/resource, metadata, error messages and fully qualified SQL.
- **Conflicts with a locked decision?:** no — implements #11.

### F-02 Row-level latest-wins cannot implement whole-report corrections

- **Section:** §8.3 V-02, §8.6, §9.1–9.2, §10.6–10.7
- **Type:** design-risk
- **Severity:** blocker
- **Finding:** The generic rule selects the latest version of each natural key, but some sources replace an entire reporting scope. If a corrected Apple date batch removes a previously present country row, latest-wins leaves that old row alive. An older source revision downloaded later can also overwrite newer information when `pulled_at` alone determines precedence.
- **Evidence:** [Apple’s completeness rules](https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections?changes=_1_4_3) require replacing the record set for a date using the newest `processingDate`, rather than merging records across instances.
- **Suggested fix:** Add stream semantics such as `append`, `keyed_upsert`, and `replace_scope`. Define replacement boundaries, source revision ordering, explicit empty snapshots, completeness manifests and tombstones. Publish replacement scopes atomically; test disappearing rows, interrupted pagination and out-of-order downloads, including `as_of`.
- **Conflicts with a locked decision?:** no — this is storage normalization.

### F-03 Approved writes lack a durable recovery protocol

- **Section:** §9.3, §12.1–12.4, P9
- **Type:** design-risk
- **Severity:** blocker
- **Finding:** The action state machine has no explicit state for “request sent, outcome unknown.” A platform can apply a change before the response is lost, or MIA can crash after application but before recording success. Human approval and subsequent read-back do not themselves prevent duplicate dispatch, concurrent execution or unsafe retries of keyword additions.
- **Evidence:** [AWS’s idempotency guidance](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) explains why a timeout leaves side effects uncertain. [Google Ads partial failures](https://developers.google.com/google-ads/api/docs/best-practices/partial-failures) documents that individual operations can commit independently.
- **Suggested fix:** Add durable dispatch intents, atomic approval consumption, payload-digest binding, per-entity serialization, operation-level outcomes and `unknown/reconciling` states. Reconcile before retrying; use provider idempotency mechanisms where available. Test crashes before dispatch, after remote application and before local acknowledgment.
- **Conflicts with a locked decision?:** no — strengthens #8.

### F-04 Standard GA4 mode cannot perform the promised customer joins

- **Section:** J-06, Q-06/Q-08, §8.7, §10.8
- **Type:** factual-error
- **Severity:** major
- **Finding:** J-06 implies that a GA4 funnel report can be joined to RevenueCat purchase events. Standard `runReport`/`runFunnelReport` outputs are aggregate reports, without the event-level user identifiers needed for that join. A RevenueCat Firebase app-instance attribute cannot recover the missing GA4 rows.
- **Evidence:** [Google’s User-ID guidance](https://support.google.com/analytics/answer/12675187) directs user-level analysis and first-party joins to BigQuery Export and discourages registering user IDs as custom dimensions. [Funnel API documentation](https://developers.google.com/analytics/devguides/reporting/data/v1/funnels) describes aggregate funnel tables and breakdowns.
- **Suggested fix:** Introduce question-level capability metadata: aggregate funnel analysis, user-level cross-source analysis, or unavailable. Rewrite J-06 so standard mode compares compatible aggregates; individual joins require an already available event-level source. Test the unsupported path explicitly.
- **Conflicts with a locked decision?:** no — BigQuery remains optional under #5.

### F-05 AdMob reporting does not supply campaign-cohort ad revenue

- **Section:** Q-01/Q-02, §8.5, §10.14–10.15
- **Type:** gap
- **Severity:** major
- **Finding:** AdMob’s daily reporting grain cannot connect revenue to an acquisition campaign, install cohort or individual user. Consequently, AdMob plus subscription transactions is insufficient for campaign-level total ROAS on an ad-supported app. MAX can provide a different capability, but only when its returned identifiers can actually be linked.
- **Evidence:** [AdMob’s reporting dimensions](https://developers.google.com/admob/api/v1/report-metrics-dimensions) contain no user or acquisition-cohort dimension. [Google’s impression-level revenue documentation](https://support.google.com/admob/answer/11322405?hl=en-GB) identifies SDK/integration prerequisites and revenue precision. [MAX’s API](https://support.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api) makes its application user ID optional.
- **Suggested fix:** Declare ad-revenue attribution capabilities separately from revenue availability. Preserve existing Firebase/MMP impression-revenue streams, identifiers and precision where supplied. When absent, expose aggregate revenue and explicitly mark campaign-cohort ad revenue unavailable.
- **Conflicts with a locked decision?:** no — requires neither a MIA SDK nor mandatory BigQuery.

### F-06 The blanket prohibition on iOS user-level attribution is outdated

- **Section:** §5 known limitations, §11.3 item 6
- **Type:** sector-correction
- **Severity:** major
- **Finding:** “There is no user-level attribution for Meta and TikTok on iOS” is too absolute. Availability depends on network agreements, consent, MMP settings and the specific reporting product; Meta’s reintroduced Advanced Mobile Measurement is a concrete counterexample. Encoding the blanket statement in agent instructions would cause the agent to disregard usable data.
- **Evidence:** [AppsFlyer’s Meta integration documentation](https://support.appsflyer.com/hc/en-us/articles/207033826-Meta-Ads-integration-setup) documents AMM device/event-level exports and prospective eligibility after accepting terms. [AppsFlyer’s privacy framework](https://support.appsflyer.com/hc/en-us/articles/360018515798-Apply-Aggregated-Advanced-Privacy-framework) describes consent-dependent restrictions.
- **Suggested fix:** Replace the statement with a source-specific availability matrix. Preserve restriction status, measurement method and effective dates; distinguish unavailable, restricted, observed and vendor-modeled data. Do not interpret AMM as universal deterministic coverage.
- **Conflicts with a locked decision?:** no.

### F-07 The SKAN schema cannot represent modern privacy attribution

- **Section:** §8.5 `core.ad_skan_daily`, §10.10–10.11, P6/P7
- **Type:** gap
- **Severity:** major
- **Finding:** Campaign × day × fine conversion value is insufficient for SKAN 4 and AdAttributionKit. The model omits postback sequence, coarse values, hierarchical source identifiers, winning/nonwinning status and download versus re-engagement context. It also lacks versioned conversion-value definitions, without which a value such as `24` has no reliable business meaning.
- **Evidence:** [Apple’s postback parameters](https://developer.apple.com/la/documentation/adattributionkit/identifying-the-parameters-in-a-postback) define these fields and privacy-dependent omissions. [GA4 Admin API](https://developers.google.com/analytics/devguides/config/admin/v1/rest) exposes SKAdNetwork conversion-value schemas.
- **Suggested fix:** Add provider-specific postback/report streams and a normalized privacy-attribution schema with nullable supported fields, date basis and source-ID mappings. Archive conversion schemas with effective dates. Ingest through existing networks/MMPs; explicitly record unavailable fields rather than manufacturing user joins.
- **Conflicts with a locked decision?:** no — no attribution engine or collector is required.

### F-08 Transaction snapshots and lifecycle events need different contracts

- **Section:** §8.5 revenue tables, §10.3–10.5
- **Type:** design-risk
- **Severity:** major
- **Finding:** `core.revenue_events` combines lifecycle events and mutable transaction observations without defining their different monetary semantics. RevenueCat exports can revise an original transaction after a refund, while webhook cancellation semantics differ; summing both representations can double-subtract revenue. The same purchase may also appear in RevenueCat, Superwall and store reporting.
- **Evidence:** [RevenueCat exports](https://www.revenuecat.com/docs/integrations/scheduled-data-exports) describe changing receipt snapshots and refund-adjusted transaction amounts. [RevenueCat event definitions](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields) distinguish cancellation/refund behavior. [Superwall integrations](https://superwall.com/docs/integrations) explicitly support RevenueCat as a revenue source.
- **Suggested fix:** Separate transaction observations from lifecycle events. Preserve purchase, refund and notification timestamps; refund amounts/types; cancellation reasons; and amount semantics. Add deterministic links between representations of the same store transaction, with provenance and unresolved cases, so the agent can select a basis without double counting.
- **Conflicts with a locked decision?:** no — linking and source semantics are permitted.

### F-09 Attribution claims need acquisition episodes and temporal identity

- **Section:** §8.5 customers, §8.7, P7
- **Type:** gap
- **Severity:** major
- **Finding:** A claim attached only to a user does not identify which install, reinstall or re-engagement generated it, nor which subsequent events it covers. Joining all user revenue to all claims creates fan-out. Identity edges also need provider namespaces and temporal provenance: aliases, account transfers and device identifiers do not describe an immutable person.
- **Evidence:** [AppsFlyer’s retargeting documentation](https://support.appsflyer.com/hc/en-us/articles/360016371077-Resolve-retargeting-double-attribution) documents intentional duplicate attribution and primary/secondary records. [RevenueCat’s customer API](https://www.revenuecat.com/docs/api-v2/customer) exposes aliases and transaction transfers.
- **Suggested fix:** Add acquisition/conversion episode identifiers, install/touch timestamps, conversion type, re-engagement window and vendor primary-attribution flags. Namespace identity nodes by provider and source scope; retain observed/effective times and transfer evidence. Leave attribution selection to the agent.
- **Conflicts with a locked decision?:** no.

### F-10 Conversion numbers lack the configuration that defines them

- **Section:** §8.5 advertising tables, §10.10–10.13
- **Type:** gap
- **Severity:** major
- **Finding:** An `action_type`, attribution window and value do not fully explain what a platform counts or optimizes. The warehouse lacks explicit conversion-action configuration, value rules and campaign goal selection. It also does not consistently distinguish vendor-modeled Google results, SKAN observations and MMP ICM reporting, which are overlapping measurement products rather than additive revenue streams.
- **Evidence:** [Google’s ConversionAction schema](https://developers.google.com/google-ads/api/reference/rpc/v26/ConversionAction) includes counting, lookback, attribution and value settings. [App campaign documentation](https://developers.google.com/google-ads/api/docs/app-campaigns/create-campaign) specifies `selective_optimization.conversion_actions`. [Google’s iOS measurement comparison](https://support.google.com/google-ads/answer/16771743?hl=en) distinguishes modeled, ICM and SKAN reporting.
- **Suggested fix:** Ingest configuration and history as read-only entities. Attach report definition, measurement product, attribution/date basis and relevant settings to observations. Document overlapping metrics and retain provider IDs rather than relying on action names.
- **Conflicts with a locked decision?:** no — these are inputs, not MIA calculations.

### F-11 Restatement windows confuse reporting latency with attribution maturity

- **Section:** §9.1–9.2, §10.10, §10.13, SP-09/SP-11
- **Type:** sector-correction
- **Severity:** major
- **Finding:** Google’s fixed 30-day and TikTok’s two-day rereads can freeze historical conversions before they finish accumulating. A report becoming available tomorrow does not mean yesterday’s interaction-date conversions are final. The generic gap scanner detects missing days, not previously populated days that later changed.
- **Evidence:** [Google conversion windows](https://support.google.com/google-ads/answer/3123169) can extend to 90 days depending on conversion source. [TikTok’s app reporting guidance](https://ads.tiktok.com/help/article/about-reporting-discrepancies-between-tiktok-ads-manager-and-mmps?lang=en) documents interaction-date reporting and longer post-install attribution. [Apple](https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections?changes=_1_4_3) also allows rare corrections beyond normal completeness thresholds.
- **Suggested fix:** Separate publication delay, attribution lookback, correction policy and source retention. Derive reread scopes from actual stream/settings semantics, with periodic older-period reconciliation. Do not declare data immutable merely because a configured polling window elapsed.
- **Conflicts with a locked decision?:** no.

### F-12 Apple campaign linking still uses the legacy object shape

- **Section:** §3.4, §8.7 `link.campaign_app`, §10.12
- **Type:** factual-error
- **Severity:** major
- **Finding:** The blueprint selects the new Platform API but defines campaign-to-app linking using `campaign.adamId`. Platform API campaigns identify the promoted object using `promotedObjectType` and `promotedObjectId`; the same API also handles Apple Maps brands. Following the stated mapping can leave valid campaigns unassigned or misinterpret another promoted-object type.
- **Evidence:** [Apple’s campaign documentation](https://developer.apple.com/documentation/apple-ads-platform-api/campaigns-endpoints?changes=_5_9%2C_5_9) defines the immutable promoted-object pair. [Apple’s destination schema](https://developer.apple.com/documentation/apple-ads-platform-api/destinationparameter?changes=latest_3_5) explicitly identifies the app’s Adam ID as the campaign’s `promotedObjectId`.
- **Suggested fix:** Map only `APPSTORE_APP` campaigns through `promotedObjectId`, scoped by ad account. Preserve unsupported promoted-object types explicitly. Add real Platform API discovery, linking and mutation fixtures to SP-10 before generating connector contracts.
- **Conflicts with a locked decision?:** no.

### F-13 Creative-level analysis has no adequate normalized model

- **Section:** Q-03, §8.5 `core.ads`, §10.10, P4
- **Type:** gap
- **Severity:** major
- **Finding:** A single `creative_ref` and format cannot represent an app ad containing multiple text, image and video assets. Although the Google connector mentions asset reporting, the “complete” core table list has no asset-association or combination grain. The agent therefore lacks a dependable route from performance to the actual creative components it should inspect.
- **Evidence:** [Google App campaign reporting](https://developers.google.com/google-ads/api/docs/app-campaigns/reporting) exposes asset associations and top asset combinations as distinct resources.
- **Suggested fix:** Add creative/asset entities, versioned ad-to-asset associations and provider-specific performance tables. Preserve copy, media identifiers, destinations, language and source-reported performance labels. Expose readable media references where permitted, and state when asset results cannot support causal or independently additive conclusions.
- **Conflicts with a locked decision?:** no — creative reading is compatible with #8.

### F-14 Price and experiment history cannot be reconstructed from purchases and Git

- **Section:** Q-07, §8.5 products/experiments, §13, P8/P11
- **Type:** gap
- **Severity:** major
- **Finding:** Purchased prices describe buyers, not the prices and offers shown to everyone who declined. An experiment × variant table cannot represent individual enrollment or exposure, and remote paywall changes may never appear in Git. Repository HEAD also does not establish which commit/configuration a released app version used.
- **Evidence:** [Apple subscription prices](https://developer.apple.com/documentation/appstoreconnectapi/get-v1-subscriptions-_id_-prices?changes=_2) include territory, effective start and preserved pricing. [RevenueCat events](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields) include experiment enrollment. [Superwall Query API](https://superwall.com/docs/dashboard/guides/query-clickhouse) exposes SDK events and campaign analytics.
- **Suggested fix:** Specify separate enrollment/exposure tables, versioned offerings/paywalls and territory-specific price/offer observations. Link app builds to repository commits and observed configuration versions. Mark unavailable store-test results explicitly; require Q-07 answers to distinguish observations from causal evidence.
- **Conflicts with a locked decision?:** no.

### F-15 Snapshot polling cannot establish who changed an ad entity and when

- **Section:** §8.6, §10.11, J-11
- **Type:** gap
- **Severity:** major
- **Finding:** Daily snapshots establish when MIA *observed* a difference. They cannot recover multiple intervening edits, the exact change time or the actor, despite §8.6 promising those answers. Native change-history streams are omitted even where available.
- **Evidence:** [Google Change Event](https://developers.google.com/google-ads/api/docs/change-event?hl=en) supplies old/new fields, actor/client information and a 30-day retrieval window, with documented coverage limitations. [Apple AuditSummary](https://developer.apple.com/documentation/apple-ads-platform-api/auditsummary?changes=l_1_3) provides event time, actor category and change-detail references.
- **Suggested fix:** Ingest available native audit streams promptly. Distinguish `effective_at`, `observed_at`, actor and evidence method; represent polling-only changes as intervals with unknown actor. Never present snapshot observation time as exact platform change time.
- **Conflicts with a locked decision?:** no.

### F-16 Guardrails need execution-time reservations and budget semantics

- **Section:** §12.1–12.4
- **Type:** design-risk
- **Severity:** major
- **Finding:** Guardrails are checked before approval, but the execution flow explicitly rechecks only entity staleness. Several pending actions against different campaigns can collectively exceed an account limit, and a kill switch or project binding can change while approvals wait. Enabling a paused campaign can activate substantial existing budget without a budget-increase operation; a Google average daily budget is also not a hard daily spending cap.
- **Evidence:** [Google spending limits](https://support.google.com/google-ads/answer/10486637/about-spending-limits) distinguish average budgets from daily charges. [Budget-change behavior](https://support.google.com/google-ads/answer/10487143?hl=en-CG) retains the day’s highest budget when determining its daily spending limit.
- **Suggested fix:** Atomically revalidate and reserve account limits immediately before dispatch, including pending/unknown actions, current binding and kill switches. Apply activation limits to status changes. Label budget-setting ceilings accurately; disclose that inverse operations cannot reverse accrued spend or restore learning state.
- **Conflicts with a locked decision?:** no.

### F-17 DuckDB connection pools do not provide the promised resource isolation

- **Section:** §7.3, §11.4, §17, SP-01
- **Type:** factual-error
- **Severity:** major
- **Finding:** Separate connections to one DuckDB instance do not receive independent `memory_limit` and `threads` allocations; these settings are global. Locking configuration or disabling a filesystem through the proposed sandbox can consequently affect ingestion and raw-view execution too. The “half the resources for queries” guarantee has no implementable scheduling contract.
- **Evidence:** [DuckDB configuration](https://duckdb.org/docs/2.0/configuration/overview) lists these as global settings and now includes `max_execution_time`. [DuckDB security guidance](https://www.duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview) describes settings as defense in depth rather than complete sandboxing.
- **Suggested fix:** Define one instance-wide configuration, bounded query admission, ingestion scheduling and container resource limits. Prove raw Parquet reads and concurrent ingestion under the exact hardened settings. Replace the per-pool guarantee with measured limits and explicitly bound Arrow/result-buffer memory.
- **Conflicts with a locked decision?:** no — preserves #10 and the single container.

### F-18 Append-only storage needs an explicit erasure exception

- **Section:** U-04, V-01, §8.9, §11.7, §16.2
- **Type:** design-risk
- **Severity:** major
- **Finding:** The warehouse deliberately stores customer identifiers, attributes, device IDs and linked histories indefinitely, but deletion is allowed only through retention policy. There is no subject-erasure workflow covering raw files, derived tables, query caches, action evidence, logs and backups. Deleting the customer upstream does not delete MIA’s copies.
- **Evidence:** [ICO erasure guidance](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/individual-rights/individual-rights/right-to-erasure/) addresses both live systems and backups, subject to applicable exemptions.
- **Suggested fix:** Add a controlled erasure/policy-purge exception to immutability, with an audit record containing no erased payload. Support identity-linked deletion, Parquet rewriting or suitable encryption boundaries, backup expiry/beyond-use handling and suppression on restore/reingestion. Preserve financial records only under explicitly applicable retention grounds.
- **Conflicts with a locked decision?:** no — append-only retention is not one of the locked decisions.

### F-19 Self-hosting does not make every MCP export a first-party use

- **Section:** §1.2, §8.7, §10.16–10.18, §11
- **Type:** design-risk
- **Severity:** major
- **Finding:** “No data goes to a third party” is incompatible with sending tool results to a cloud-hosted agent. More significantly, some ingested attribution data has restrictions on onward sharing: Tenjin explicitly documents first-party-only delivery for Meta AMM data. The blueprint has no mechanism to distinguish data that may be ingested from data that may be forwarded to a particular agent.
- **Evidence:** [Tenjin’s Meta AMM documentation](https://tenjin.com/docs/meta-amm-tenjin/) says the row-level data should go only to the advertiser’s own servers, rather than third-party servers. [AppsFlyer restrictions](https://support.appsflyer.com/hc/en-us/articles/360006868017-About-raw-data-identifier-restrictions) demonstrate network-specific field restrictions.
- **Suggested fix:** Add source/field export-policy metadata and enforce permitted MCP exposure paths. Default restricted feeds to permitted aggregates or restricted access until their applicable terms are established. Rewrite the privacy promise to distinguish local storage, platform communication and user-selected AI recipients.
- **Conflicts with a locked decision?:** no — MCP remains the only chat interface; this constrains eligible payloads.

### F-20 Backups lack a consistent boundary across the three storage systems

- **Section:** J-10, §7.4, §16.2–16.3, P12
- **Type:** design-risk
- **Severity:** major
- **Finding:** Independently backing up SQLite, checkpointing DuckDB and listing Parquet files does not produce one application-consistent restore point. Concurrent ingestion can leave cursors, manifests and warehouse contents describing different committed pulls. The automatic backup includes only a lake manifest, so it cannot recover lost lake bytes after volume failure; rebuilding also requires preserved manual bindings and model versions.
- **Evidence:** [SQLite’s backup API](https://www.sqlite.org/backup.html) provides a snapshot of one database. [DuckDB CHECKPOINT](https://duckdb.org/docs/2.0/sql/statements/checkpoint) synchronizes its own WAL, not the application’s other stores.
- **Suggested fix:** Introduce committed ingestion generations and a backup barrier spanning state, manifests and warehouse publication. Pin lake files against deletion during backup; distinguish metadata recovery from complete recovery. Test restoration after destroying the original volume, plus crashes between each ingestion commit step. Move this acceptance before P11.
- **Conflicts with a locked decision?:** no.

### F-21 The egress invariant does not cover the planned network clients

- **Section:** U-05, T-07, §9.4, §11.2, §13, P10
- **Type:** design-risk
- **Severity:** major
- **Finding:** An `httpx` wrapper cannot govern Git subprocess traffic, cloud SDK/gRPC calls and OAuth-library metadata fetching automatically. CIMD specifically introduces fetching client-controlled URLs, while signed report-download URLs introduce redirects and additional storage hosts. A connector-domain declaration alone neither covers these paths nor prevents requests to private infrastructure.
- **Evidence:** [MCP security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) explicitly identifies SSRF against CIMD-enabled authorization servers. [OWASP SSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) covers redirects, DNS resolution and network-layer enforcement.
- **Suggested fix:** Inventory every network path and assign an enforceable policy, including Git and cloud transports. Validate each redirect, resolved address and credential-forwarding boundary; block private/link-local destinations where inappropriate. Give CIMD its own constrained fetcher and tests, rather than treating it as an ordinary connector request.
- **Conflicts with a locked decision?:** no.

### F-22 Pilot acceptance can pass with analytically wrong answers

- **Section:** §19.2, P4–P11, §26
- **Type:** phase/acceptance
- **Severity:** major
- **Finding:** The tROAS scenario proves that an agent can find tables and return provenance, while P11 relies on the owner judging the answer correct. Neither establishes protection against duplicated transactions, retargeting fan-out, unequal cohort ages, unsupported joins or overlapping modeled conversions. Connector fixture success and one reversible live write also leave much of the mutation matrix unverified.
- **Evidence:** [AppsFlyer](https://support.appsflyer.com/hc/en-us/articles/360016371077-Resolve-retargeting-double-attribution) documents duplicate attribution records. [Google](https://support.google.com/google-ads/answer/16771743?hl=en) documents distinct iOS measurement products. These provide concrete counterexamples for acceptance fixtures.
- **Suggested fix:** Add an external evaluation pack with independently established expected answers and expected refusals. Include delayed refunds, missing identities, privacy suppression, reinstalls, mixed timezones and corrected-empty reports. Before P9, require documented validation/read-back semantics for every supported platform-operation combination; require postback/cohort/identity feasibility spikes before finalizing schemas.
- **Conflicts with a locked decision?:** no — reference calculations run in the external evaluation harness or user’s agent, not MIA.

### F-23 Keyword discovery omits Apple’s new market-wide popularity stream

- **Section:** Q-05, §8.5, §10.12
- **Type:** gap
- **Severity:** minor
- **Finding:** Existing keyword/search-term performance and impression share mostly describe activity MIA already observes. Apple’s Platform API separately exposes search-term popularity by country and genre, which directly helps discover candidate keywords outside current campaigns. That stream is absent despite keyword opportunity discovery being an explicit owner question.
- **Evidence:** [Apple’s Search Term Popularity endpoint](https://developer.apple.com/documentation/apple-ads-platform-api/query-app-search-term-popularity-data?changes=la_9_1) supplies market/genre rankings and popularity fields. [Its time-range schema](https://developer.apple.com/documentation/apple-ads-platform-api/searchtermpopularitytimerange) defines weekly/monthly retention.
- **Suggested fix:** Add the read-only popularity stream with country, genre, period, ranking and clearly distinguished 1–5/1–100 scales. Keep Apple’s values vendor-computed; distinguish popularity and impression-share rank from organic ASO ranking.
- **Conflicts with a locked decision?:** no.

### F-24 The required stable DuckDB version has not been released

- **Section:** T-06, §18.1, `deps:check`, SP-01
- **Type:** factual-error
- **Severity:** minor
- **Finding:** As of the review date, the latest stable release is DuckDB 2.0.0; 2.0.1 builds listed on PyPI are development prereleases. Requiring stable `duckdb >= 2.0.1` while explicitly rejecting 2.0.0 makes the initial dependency contract unsatisfiable. SP-01’s fallback also conflicts with the unconditional version gate.
- **Evidence:** [DuckDB’s release calendar](https://duckdb.org/release_calendar) lists 2.0.0 as the released 2.0 version. [PyPI release history](https://pypi.org/project/duckdb/#history) distinguishes 2.0.1 development builds from stable releases.
- **Suggested fix:** Choose and lock a currently published, tested stable version. Make the dependency gate follow that ADR; adopt a later patch only after it exists and passes the concurrency/security checks.
- **Conflicts with a locked decision?:** no — #10 does not lock an engine version.

## Things the blueprint got right that you verified

- Google Ads developer tokens were sunset on September 9, 2026; access now follows the OAuth credential’s Cloud project. [Google documentation](https://developers.google.com/google-ads/api/docs/api-policy/developer-token)
- MCP 2026-07-28 discovery and the Python SDK’s `MCPServer` are real; these claims should not be rejected using older MCP knowledge. [Protocol discovery](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/server/discover.mdx), [Python SDK](https://pypi.org/project/mcp/)
- Selecting Apple’s new Platform API is correct. Its actual object contracts still need the corrections above. [Apple Platform API](https://developer.apple.com/documentation/apple-ads-platform-api)
- RevenueCat’s export-plan eligibility and incremental updated-transaction support match the blueprint. [RevenueCat exports](https://www.revenuecat.com/docs/integrations/scheduled-data-exports)
- MAX user-level revenue has a 45-day request window and becomes available eight hours after UTC day end, supporting the proposed prompt ingestion. [MAX documentation](https://support.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api)