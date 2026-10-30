# Glossary

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §0.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Term | Meaning |
|---|---|
| **Agent** | The user's own AI client: Claude Code, Claude Desktop/claude.ai, ChatGPT, Cursor, Codex, Gemini CLI… It connects to MIA over MCP. All analysis and computation happen in the agent. |
| **Project** | The user's product; the unit of isolation. Example: "Twitter Video Downloader". A project has one or more apps (iOS, Android) and its own data sources, repos and campaigns. It has aliases ("tw", "twitter indirici"). |
| **App** | The project's release on a single platform: an iOS app or an Android app. |
| **Connection** | A stored credential for a source. Either **account-level** (sees many projects: App Store Connect, Google Play, Meta, Google Ads…) or **project-level** (sees only one project: RevenueCat project key, Adapty app key…). |
| **Binding** | **Which part** of a connection a project uses: which store app, which ad account and campaigns, which RevenueCat project, which GA4 property. Project isolation works through bindings. |
| **Source (connector)** | The external system that data is pulled from: RevenueCat, Meta Ads… In code: `connector`. |
| **Stream** | A single data type of a source. Example: `meta.insights_daily_country`. |
| **Pull** | A one-time read of a stream for one time window. Every pull has a `pulled_at` timestamp. |
| **Raw layer (raw)** | An unmodified Parquet copy of the data that comes from the source. The source's own data; append-only. |
| **Normalized layer (core)** | A common schema derived from raw data: types, units, time, IDs. **It contains no computation** ([§3.2](../product/philosophy.md)). |
| **History layer (hist)** | A versioned copy of every pull (facts) and the change history of entities (SCD2). |
| **Link layer (link)** | Cross-source matching tables: campaign → app, user IDs, attribution claims. |
| **Restatement** | The source changing the figures for past days after the fact. Example: Meta changes them for 28 days. |
| **Restatement window** | The number of days that a stream re-reads backward on every pull. |
| **SCD2** | "Slowly changing dimension type 2": storing every state change of an entity with `valid_from`/`valid_to`. |
| **Provenance** | Information about which source a piece of data came from, through which pull, and with which warnings. |
| **Proposal** | A write action that the agent creates over MCP and that awaits human approval. |
| **Guardrail** | A write limit set by the user. Example: a budget may increase by at most 30% at a time. |
| **Standard mode / deep mode** | Whether Firebase data comes from the GA4 Data API (aggregated) or from the BigQuery bridge (event-level). |
| **Demo mode** | An installation that runs on synthetic data without credentials. It serves both showcasing and testing. |
| **tROAS / ROAS / LTV / CPI** | Metrics that the agent computes. MIA does not compute them; it only provides the raw data they need. |
| **SKAN** | Apple SKAdNetwork: aggregated attribution on iOS that is not user-level. |
| **MMP** | Mobile measurement partner: AppsFlyer, Adjust, Tenjin. |
