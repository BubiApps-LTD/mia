# MIA (Mobile Intelligence Agent): Product and System Blueprint (v1)

> **Version:** v1 (v1.1 content) · **Date:** 2026-10-30 · **Owner:** BUBIAPPS BILGI TEKNOLOJILERI ARGE LTD. STI. (GitHub: `BubiApps-LTD`) · **License:** AGPL-3.0 · **Status:** Approved by the product owner and frozen on 2026-10-30 as the input of the `blueprint-system` setup. This is the English translation of `docs/blueprint/drafts/mia-blueprint-v1.1.tr.md`; the translation changes no content. Deviations are made only through ADRs.
>
> **v1.1 (2026-10-30):** After two independent reviews (GPT-6.1-Sol / Codex and Claude Sonnet 5.5), 29 fixes and the CLA decision were applied. Evaluation record: `docs/blueprint/drafts/reviews/evaluation.tr.md`.
>
> This document was written to be converted losslessly into the `docs/` tree, ADRs, invariants, the phase and task list, and machine gates. Every product decision in it was clarified one by one with the product owner (§0.5). Every technical fact about external APIs was verified against official sources on 2026-10-30 (§29). Items that could not be verified are marked as spikes (§26).

---

## 0. About this document

### 0.1 Purpose

This document contains everything needed to turn MIA into a system that a one-person team (the product owner and AI agents) can develop autonomously: the product definition, philosophy and scope boundary, the data model, the real API behavior of each data source, the MCP contract, the security model for write actions, installation and operation, phases, acceptance criteria, and the rules to be enforced by machine.

**Most important goals:**

1. **MIA is a data layer, not an analyst.** Over time, agents may drift into adding metrics, scores or predictions on their own. We block this with an invariant (U-01) and a gate (`metrics:guard`).
2. **No ad account is touched without human approval.** There is a single approval path; it exists only in the panel and is enforced by machine (U-02, S-05).
3. **The user's data stays with the user.** There is no telemetry; every outbound request is on an allowlist (U-05).
4. **Self-hosting is easy.** One container, one data folder, first data in 15 minutes (J-01).

### 0.2 ID rules

| Prefix | Meaning | Example |
|---|---|---|
| `U-xx` | Product invariant | U-01 |
| `S-xx` | Security invariant | S-02 |
| `T-xx` | Technical invariant | T-03 |
| `V-xx` | Data invariant (retention, versioning, time, money) | V-02 |
| `D-xx` | Decision (each one is an ADR seed) | D-07 |
| `J-xx` | User journey; end-to-end acceptance flow | J-04 |
| `Q-xx` | Core question (a question that must be answerable with MIA data) | Q-03 |
| `C-xx` | Data source (connector) | C-04 |
| `SP-xx` | Spike: an assumption that must be verified before implementation | SP-05 |
| `M-xx` | Manual task (external authorization or work the product owner will do) | M-03 |
| `R-xx` | Risk | R-02 |
| `P0…P12` | Phase | P4 |

### 0.3 Source precedence

When there is a conflict, this order applies:

1. Explicit instruction from the product owner
2. Security (`S`), product (`U`) and data (`V`) invariants
3. ADRs
4. `TODO.md`
5. `AGENTS.md`
6. `docs/`
7. This frozen blueprint

In a conflict, no choice is made silently; either an ADR or a TODO task is opened.

### 0.4 What this document deliberately leaves out

- **No calendar, dates or time estimates.** Phases are ordered only by dependency.
- **No model or account names.** Which agent does which task lives in the `/faz` workflow.
- **No metric formulas.** Definitions such as ROAS, LTV and CPI are not MIA's job (U-01). The document only describes where the raw data lives.
- **No attribution setup recipes.** Ready-made code recipes for Meta Install Referrer, AdServices or identity matching are not provided. MIA provides the data; the agent finds the gaps by inspecting the linked repo and current official sources, and recommends fixes to the user (D-09).

### 0.5 How this document was produced

The following were done, in order, in the conversation thread:

1. Market and tool research: Supermetrics and alternatives, official and community MCP servers, open-source ETL tools.
2. BigQuery cost analysis.
3. Evaluation of the open-source product idea.
4. 4 rounds of questions with the product owner (16 decisions).
5. 4 parallel research tracks: ad networks; store and revenue platforms; analytics, ad revenue and MMPs; MCP, DuckDB and GitHub. More than 230 official documentation calls were made in total.

The product owner's decisions:

| Topic | Decision |
|---|---|
| Name | MIA (Mobile Intelligence Agent). The initials of a national intelligence service are not used (US 50 U.S.C. §3513, trademark registration, platform reviews, trust message). |
| Publishing | Open source, under `BubiApps-LTD`. Private repo first; it becomes public once v1 runs on our own apps. |
| License | AGPL-3.0 + CLA (the door to a future paid hosted/enterprise edition stays open) |
| Data location | A local database in the user's own installation. BigQuery is not required; it is only an optional bridge. |
| Database choice | Left to the agent → DuckDB + Parquet + SQLite (D-03) |
| Firebase | Pulled from each source separately: GA4 Data API (standard mode) and an optional BigQuery bridge (deep mode). There is no MIA SDK. |
| Chat | MCP only. There is no chat and no LLM in the panel. |
| Computation | **MIA does not compute.** There are no metrics, signals, scores, predictions or projections. MIA is a data warehouse and an input/output point. |
| Notifications | None |
| Writes | Approved writes in v1: pause/resume, budget, bid/target, keyword and country |
| Attribution | No ready-made recipes. The agent audits the repo, searches current sources, and recommends to the user. |
| User model | Single person (no roles) |
| Project isolation | The main unit is the **project** (e.g. "Twitter Video Downloader"). Each project has its own apps (iOS/Android), data sources, repos and campaigns. The agent first finds the project, then works only with that project's data (§3.4, U-09). |
| Additional sources (v1) | AdMob, AppLovin MAX, AppsFlyer/Adjust/Tenjin, Adapty/Superwall |
| Language | Everything in the repo is in English. This Turkish draft is translated after approval. |
| Website | getmia.dev (landing and documentation) |

### 0.6 Glossary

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
| **Normalized layer (core)** | A common schema derived from raw data: types, units, time, IDs. **It contains no computation** (§3.2). |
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

---

## 1. Product summary

### 1.1 Name, tagline, one sentence

- **Name:** MIA (Mobile Intelligence Agent)
- **Tagline (draft):** *"All your app growth data. One MCP. Your server."*
- **One sentence:** MIA is an open-source data layer that collects mobile app developers' ad, revenue, store, analytics and code data into a single historized database on their own servers, exposes it to any AI agent through a single MCP, and applies the ad changes the agent proposes with human approval.

### 1.2 Five promises

1. **Your data stays with you.** The installation runs on your server. There is no telemetry. MIA sends no data to BubiApps or to any third party. **Honest note:** If your agent is a cloud LLM, the results of the agent's queries go to that provider. You choose this; you also decide, field by field, whether personal and restricted fields are shown over MCP (S-10).
2. **Everything in one place, with its history.** Ad, revenue, store, analytics and ad revenue data are stored together with their history. Even if a source changes past figures, old versions are not lost.
3. **One MCP, every agent.** Claude, ChatGPT, Cursor, Codex: all of them access the same data with the same tools.
4. **The agent proposes, you approve, MIA applies safely.** Limited, audit-logged and reversible write actions.
5. **It sees the code too.** Each app is linked to its GitHub repo; the agent can examine data and code together.

### 1.3 Who it is for

- **Primary:** Indie developers and small studios with more than one mobile app. Teams that use RevenueCat/Adapty/Superwall, use Firebase, advertise on Google Ads, Meta, Apple Ads and TikTok, and work with an agent such as Claude Code. BubiApps itself is the first user.
- **Secondary:** Growth consultants and one-person marketing operators. They manage several client apps in their own installation; however, there is no multi-tenant structure in v1 (D-06).
- **Not for:** Enterprise BI teams, those looking for an attribution engine to replace an MMP, and those who want a ready-made dashboard without an LLM.

### 1.4 What MIA is not

- It is not an analytics tool or a dashboard. It does not compute metrics and does not offer a chart board (U-01).
- It is not an MMP or an attribution engine. It stores the attribution claims reported by sources as they are and does not arbitrate between them.
- It is not an SDK. It does not add code to apps and does not collect events.
- It is not a chat app. There is no LLM inside it.
- It is not a notification or alerting system.
- It is not a tool for creating campaigns or producing creatives. Write actions are limited to the list in §12.2.
- It is not a hosted SaaS (v1).

### 1.5 Ownership and license

- **Copyright holder:** BUBIAPPS BILGI TEKNOLOJILERI ARGE LTD. STI.
- **Repo:** `github.com/BubiApps-LTD/mia`. Private first; made public in P12.
- **License:** AGPL-3.0-only. Rationale: anyone can install and use it for free, but if someone turns MIA into a closed cloud service, they must open their code. The door stays open for BubiApps to build its own hosted edition later.
- **Contribution model: CLA** (Contributor License Agreement; product owner decision, D-17). The product owner plans a paid edition in the future: if the star count rises, hosted MIA and/or team/enterprise features. The CLA makes it possible to also offer the code, including external contributions, under a commercial license. The CLA bot (CLA Assistant) is set up **before** the first external PR (M-13); a PR without a CLA is not merged.
- **Trademark:** Registering the word "MIA" on its own is difficult. A trademark search is recommended for the phrase "MIA – Mobile Intelligence Agent" and for the logo (M-09).

---

## 2. Market research: findings that affect decisions

### 2.1 Demand signals

- `iosdevmax/mobile-ads-agent`, a single-commit draft (Google Ads + Apple Ads + RevenueCat + Firebase/BigQuery, Claude Code slash commands), got 50 stars in a short time. People are looking for exactly this combination.
- Supermetrics, a paid product, released its own MCP server in April 2026. The market leader is turning toward "data for agents".
- Platforms are publishing official MCP servers one by one: Google Ads (read-only, GAQL), Meta Ads (April 2026, open beta), RevenueCat, Google Analytics (experimental), BigQuery. Ad management with agents has become mainstream.

### 2.2 Competitive map

| Option | What it does | Gap |
|---|---|---|
| Supermetrics, Windsor, Funnel, Coupler | Multi-source marketing data, now with MCP too | Paid; data passes through a third party's servers; not mobile-specific (no store, RevenueCat or code) |
| Official platform MCPs | A single platform | No cross-source joining; the question "day-7 revenue of this ad set on Meta" cannot be answered |
| Community MCPs (ASA, TikTok, ASC) | A single platform | Most are poorly maintained; no joining |
| Airbyte, dlt | General ETL | No mobile-specific schema, MCP, approved writes or code context; Airbyte's self-host installation is heavy |
| mobile-ads-agent | Closest as an idea | Single commit; BigQuery and Google Cloud required; narrow source coverage |
| MMPs (AppsFlyer, Adjust, Tenjin) | Attribution + cost | Paid tiers; data on their servers; no MCP; no code |

### 2.3 Positioning

**"Self-hosted, mobile-native, MCP-first growth data layer."** MIA fills the only product category that has no competitor on the open-source side: a data layer specific to mobile apps that runs on your own server, opens to agents through a single MCP, and can perform approved writes.

### 2.4 Why now

- With the 2026-07-28 specification, MCP became stateless and mature. All major clients support remote MCP.
- Google Ads removed the developer token requirement on 2026-09-09. Connecting to your own account became easier.
- Meta does not require App Review for those who manage their own accounts (Standard access).
- DuckDB 2.0 LTS (2026-10-21) provides a serious analytical engine in a single file that needs no server.
- Agents can read code. Combining data and code in the same context is practical for the first time.

### 2.5 Unknowns from the research (to be closed by measurement)

- Which credential step users get stuck on most in a self-host installation. This sets the priority of the panel's setup guides; it is measured in the P11 pilot.
- How long TikTok's company onboarding process takes for BubiApps (SP-11).
- The real historical depth of Apple Analytics Reports (SP-06).

---

## 3. Product philosophy and scope boundary

### 3.1 One-sentence principle

> **MIA pulls, stores, links, serves data, and applies approved changes. It does not interpret, compute or recommend.**

All analysis, comparison, computation and decision-making happen in the agent. MIA's value is that the data is accurate, complete, historized, provenance-tracked and fast to query.

### 3.2 The line between normalization and computation

Because this distinction will come up again and again throughout development, it is given as a definitive table. The `metrics:guard` gate and code review decide based on this table.

| Allowed (normalization and linking) | Forbidden (computation) |
|---|---|
| Type conversion: string → date, micros → decimal (the raw value is also stored) | ROAS, LTV, ARPU, CPI, CPA, CTR, CVR, retention rate, churn |
| Converting timestamps to UTC; storing the source's local date and time zone separately | Cohort maturity, D7/D30 cumulative revenue |
| Storing money amounts in the source's currency and providing a **separate** exchange rate table | Currency-converted totals (the agent converts) |
| Serving the metrics that sources report themselves as they are (`spend`, `installs`, `impressions`, and the platform's own `roas` field, if it exists, in raw form with the `vendor_reported` label) | Scores, signals, anomaly flags, "scale / turn off" labels |
| Removing duplicate records; applying the source's restatement (replacement rule: the newest source revision for the same scope wins, V-02) | Predictions, projections, regression, statistical confidence |
| Entity matching: campaign → app, store ID → app, user IDs | Cross-source attribution arbitration (deciding "Meta brought this user") |
| Carrying event names and values as they are in the source; mapping enums to a shared dictionary (the raw value is also stored) | Producing derived columns with `SUM/AVG/ratio` over a table (the agent does this at query time) |
| Operational metadata: last pull time, row count, errors, restatement window | Summary tables that contain business metrics (such as `daily_roas`) |

**Values the source computes itself:** Data such as RevenueCat Charts, the GA4 funnel report and the Adapty analytics export are the source's own product. They are stored and served like raw data, but they always carry the `vendor_computed = true` label (D-10). MIA does not merge, correct or recompute them.

### 3.3 Where guidance to the agent ends

The MCP server's `instructions` field and the optional MCP prompts (§11.6) tell the agent how to work: read the data dictionary, check provenance and warnings, account for restatement windows, remember that cohorts have not matured yet, and inspect the repo and current official sources when there are matching problems. These are **method guidance; they are not calculations or ready-made results.** The guidance text contains no rule tables, threshold values or fixed recommendation sentences.

---

### 3.4 Project isolation (U-09, D-21)

The user thinks in terms of products: "How is tROAS doing in my Twitter video download project?" MIA works the same way.

**Hierarchy:**

```
Project: Twitter Video Downloader   (aliases: "tw", "twitter indirici")
├── Apps: iOS (com.bubi.twdl) · Android (com.bubi.twdl)
├── Data sources (bindings)
│   ├── RevenueCat      → project key (this project only)
│   ├── Firebase / GA4  → property 123456 (iOS + Android streams)
│   ├── App Store       → this app, from the account connection "BubiApps ASC"
│   ├── Google Play     → this package, from the account connection "BubiApps Play"
│   ├── Meta Ads        → account connection "BubiApps BM" → ad account X → campaigns promoting this app
│   ├── Apple Ads       → account connection → this app's campaigns
│   └── AdMob / MAX     → this app's ad units
└── Repos: example-org/clip-downloader (+ backend)
```

**Why connections and bindings are separate:** Some credentials by nature see **many projects**. Examples: a single App Store Connect API key sees all apps in the team, a single Play service account sees all packages, and a single Meta Business account sees the campaigns of many apps. Re-entering these for every project both tires the user and wastes source quotas (ASC 3,500 requests per hour per key, Google Ads daily operations quota). Therefore:

| Connection type | Sources | What the user does |
|---|---|---|
| **Project-level** (the credential sees only one project) | RevenueCat (project key), Adapty (app key), Superwall (app), Firebase/GA4 (property), BigQuery bridge (dataset), Tenjin/AppsFlyer/Adjust app IDs | Inside the project, "Add source" → enters the key; the connection belongs to that project |
| **Account-level** (the credential sees many projects) | App Store Connect, Google Play, Google Ads, Meta Ads, Apple Ads, TikTok, AdMob, AppLovin MAX, MMP account tokens, GitHub PAT | The connection is created when it is first added in a project; in later projects the user selects "use existing connection" and marks only **the part that belongs to this project** (app, ad account, campaigns) |

What the user sees is always **the project's own source list.** Account-level connections are listed separately under Settings (key rotation, expiry).

**Campaign assignment:** Campaigns are assigned to the project automatically. The campaign's `app_id` is used in Google Ads, `promoted_object` / the store URL in Meta, the `promotedObjectId` of campaigns with `promotedObjectType = APPSTORE_APP` in Apple Ads (the app's Adam ID; scoped to the ad account), and `app_id` in TikTok. Other promotion types (e.g. Apple Maps brands) are explicitly stored as "unsupported". Campaigns that cannot be assigned automatically (e.g. web traffic campaigns) fall into the "Unassigned" list, and the user assigns them manually. Data from an unassigned campaign never mixes into any project.

**What isolation means:**

- `project_id` is **not written** to raw data; it is computed in `core` during modeling from the bindings (`core.project_bindings`, `link.campaign_app`). This way, if a campaign is later assigned to another project, a rebuild also moves its history to the correct project (§8.4).
- On MCP, data tools work **in project scope**. The agent first finds the project with `project_resolve("twitter video download")`; all later calls are limited to that project (§11.4, §11.5).
- A write proposal can only be made on entities **assigned to that project**. A proposal on another project's campaign is rejected (§12.1).
- Portfolio questions ("which of my projects is doing best?") are possible, but the agent must request this explicitly with `scope: "portfolio"`. Project-scoped tokens do not have this scope.
- An MCP token can optionally be limited to a single project (e.g. to open only one project to a consultant).

## 4. User journeys (end-to-end acceptance flows)

Each journey is a scenario test (§19.2). The "Acceptance" column is verified by machine or by a human during the pilot.

| # | Journey | Steps | Acceptance |
|---|---|---|---|
| J-01 | **Installation and first data** | `docker compose up` → admin password in the panel → master key backup warning → demo mode or first source → copying the MCP connection details → first query from Claude Code | On a clean machine, the first query answer within 5 minutes with demo mode and within 15 minutes with one real source (for large sources, the last 30 days first; the rest of the history in the background) |
| J-02 | **Connecting a source** | Source card → step-by-step credential guide that leads to the official console → enter the credentials → connection test → account and app discovery → select streams → backfill starts | A successful test and a progress indicator for every source; on error, a clear reason and a link to the fix |
| J-03 | **Creating a project** | "New project" → name and aliases → apps (iOS/Android; selected from an account connection or by entering a bundle/package name) → project sources (enter a project-level key or select this project's part from an existing account connection) → campaigns are assigned automatically, the user checks them → GitHub repo | Account connections are not re-entered for the second project; unassigned campaigns are in "Unassigned"; manual assignment persists |
| J-04 | **"What is the tROAS in my Twitter video download project?"** | Agent `project_resolve` → (in project scope) `catalog_*` → `sql_query` (spend + revenue + attribution tables) → computes it itself and explains the provenance | In its answer, the agent can show the tables it used, freshness information and warnings (U-03) |
| J-05 | **Turn-off / scale proposal and execution** | Agent analyzes → current state with `live_entity_get` → `actions_propose` (rationale + evidence queries) → approval in the panel → execution → verification by read-back → audit log | Execution without approval is impossible; if the state changed after approval, the action becomes "stale" and is canceled; success is proven by read-back |
| J-06 | **Funnel break** | **Standard mode:** The agent requests the GA4 funnel report (`source_query_ga4`; aggregated, no user ID) and compares it **at the aggregate level** with RevenueCat's aggregated purchase steps; user-level joining is not possible (`meta.capabilities` says so). **Deep mode:** the event table and RevenueCat events can be joined by user ID → finds the breaking step → reads the code of the relevant screen in the repo (`repo_search`/`repo_read`) → suggests a change | The agent can answer with a code file and line reference |
| J-07 | **Country and keyword opportunity** | The agent queries store, revenue and ad data by country, and Apple Ads search term and impression share data → evaluates it itself → optionally creates a `targeting_countries`/`keywords_add` proposal | The required data exists with a country breakdown; the proposal goes through the J-05 flow |
| J-08 | **Attribution gap** | The agent itself computes the share of unmatched users in the link tables → inspects the repo (e.g. Meta Install Referrer is not read) → searches the current official documentation → gives the user fix instructions | On the MIA side: link tables and source fields are complete; `instructions` describes this behavior |
| J-09 | **Credential expired** | Pull error → the source card turns red in the panel → `mia_overview` and `sync_status` report the stale data and the reason → the user renews → the missed window is pulled again automatically | No gap remains (restatement window + gap scan) |
| J-10 | **Backup, restore and upgrade** | `mia backup` → `mia restore` on a new machine → new version image → automatic backup + migration at startup | Zero raw data loss; if the migration fails, it is possible to roll back to the previous version |
| J-11 | **Querying past state ("as of")** | The agent asks "what was that day's spend according to the pull from 15 days ago" or "when did the budget change" → `hist` tables or `sql_query(as_of=…)` | Versions and SCD2 records are complete |
| J-12 | **Project isolation** | While working in project A, the agent tries to query project B's data or to make a proposal on B's campaign | The query returns only A's data; the proposal is rejected; portfolio scope cannot be requested with a project-scoped token |

---

## 5. Core question set and data coverage matrix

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

---

## 6. MVP (v1) scope

### 6.1 In v1

- A single Docker image: backend, MCP server, panel, scheduler and CLI.
- All 17 sources in §10 (C-01…C-17). TikTok is only for users who have a company account (§10.13).
- Raw (Parquet) + normalized (DuckDB) + history + link layers, data dictionary.
- MCP: read tools, sandboxed SQL, live entity reads, GA4 on-demand reports, repo tools, proposal tools, optional prompts.
- Approved writes: 4 action families × 4 ad networks (§12.2).
- Connecting and reading GitHub repos.
- Panel: setup wizard, sources, apps, data explorer, approvals, MCP, settings.
- Demo mode (synthetic data).
- Backup, restore and upgrade.
- OAuth 2.1 support for claude.ai and ChatGPT (P10).
- getmia.dev landing page and documentation (P12).

### 6.2 Out of scope (not in v1)

| Topic | Reason | Deferred? |
|---|---|---|
| Metrics, dashboards, scores, forecasts | U-01 | No; by philosophy, this will never exist |
| LLM chat in the panel | Product owner decision | No |
| Notifications and alerts | Product owner decision | No |
| MIA SDK and event collector | Product owner decision | No |
| Multiple users, roles, multi-tenancy | Product owner decision (single person) | Yes, §23.2 |
| Hosted MIA | The license keeps the door open; not v1 | Yes, §23.2 |
| Creating campaigns, ads and creatives | Risk and scope | Yes, §23.2 |
| Using ClickHouse, Postgres or BigQuery as the primary storage | D-03 | Yes, §23.2 |
| Additional ad networks such as Unity Ads, ironSource, Mintegral | Community contribution | Open through the Connector SDK |
| Ready-made attribution code recipes | D-09 | No |

### 6.3 Product and user experience invariants

| # | Invariant | Enforcement |
|---|---|---|
| U-01 | MIA does **not compute** business metrics, scores, signals or forecasts. The `core`, `link` and `hist` layers have no derived business metric columns. Values that the source computes itself are presented raw, with the `vendor_computed` label. | `metrics:guard` (forbidden column name and expression patterns, warehouse SQL scan) + review checklist |
| U-02 | Nothing is written to any ad account without a human approval that is recorded in the panel and given per action. MCP has no approval tool. | `writes:guard` (the executor can only be called from the approval service; static import check) + scenario test |
| U-03 | Every result given to the agent carries provenance: tables used, last pull time, restatement window, source caveats. | `mcp:conformance` (output schema) |
| U-04 | Raw data is never modified or deleted (except under the retention policy). The normalized layer can always be rebuilt from raw. | `warehouse:rebuild` test |
| U-05 | There is no telemetry and no "phone home". Every outbound HTTP request passes through the domain allowlist that the connector declares. Update checks are off by default and opt-in. | `egress:test` |
| U-06 | The installation runs with a single container and a single data folder. No additional service (database server, queue) is required. | `verify:smoke` (in a clean environment) |
| U-07 | The panel and MCP language is English; all text in the repo is English. | `lang:check` (scan for Turkish characters in docs and UI strings) |
| U-08 | Once the user's credentials are saved, they are never shown in plain text again, neither in the panel nor in MCP. | Scenario test + S-01 |
| U-09 | Project isolation: every `core`/`hist`/`link` row carries a `project_id` derived in the model; MCP data tools, resources, metadata, sample rows, error messages and caches return no data outside the selected project; write proposals can only be made on entities assigned to the project; portfolio scope must be requested explicitly. | `isolation:test` + `scn_project_isolation` |

---

## 7. System architecture

### 7.1 Overview

```
                      ┌───────────────────────── MIA container (single process) ──────────────────────────┐
 Ad networks    ───►  │  Scheduler ─► Connectors ─► Lake writer ─► /data/lake (Parquet, append-only)      │
 Stores         ───►  │                                     │                                             │
 Revenue/paywall ──►  │                                     ▼                                             │
 GA4 / BigQuery ───►  │                         Warehouse builder (SQL models)                            │
 Ad revenue     ───►  │                                     ▼                                             │
 MMP / FX       ───►  │                     /data/mia.duckdb  (core · hist · link · meta)                 │
                      │                                     ▲                                             │
 GitHub repos   ───►  │  Repo sync ─► /data/repos (shallow clone)                                         │
                      │                                     │                                             │
                      │  MCP server (/mcp) ◄────────────────┼──── Agents (Claude, ChatGPT, Cursor…)       │
                      │  Panel API + React panel (/)  ◄─────┘──── User (browser)                          │
                      │  Action engine ─► (approved) write ─► Ad networks                                 │
                      │  State: /data/state.sqlite (settings, encrypted secrets, jobs, proposals, audit)  │
                      └───────────────────────────────────────────────────────────────────────────────────┘
```

### 7.2 Components

| Component | Responsibility | Note |
|---|---|---|
| **Scheduler** | Runs streams on schedule while respecting per-source rate limits; advances backfill chunk by chunk; runs gap scans | In-process asyncio; job queue in `state.sqlite` (D-04) |
| **Connectors** | Source-specific authentication, discovery, pull and (where available) write | Common contract §9 |
| **Lake writer** | Atomically writes pull results as Arrow → Parquet (ZSTD) into a hive-partitioned folder; records a pull manifest | A file is not visible until the write completes (tmp → rename) |
| **Warehouse builder** | Incrementally updates the `core`, `hist` and `link` layers by running the models under `warehouse/sql/` | Per-model dependency graph; only changed partitions are rebuilt |
| **Catalog** | Data dictionary: for each table and column, its description, grain, keys, sources, restatement window, caveats | `warehouse/catalog/*.yaml` → `meta.*` |
| **MCP server** | Agent interface; MCP spec 2026-07-28 (+ 2025-11-25 compatibility), streamable HTTP | §11 |
| **Query worker** (separate process) | Runs agent SQL on the read-only **data generation** that the writer publishes, with its own DuckDB instance and its own limits | §11.4, S-02, D-22 |
| **Action engine** | Proposal → validation → approval → execution → read-back → audit | §12 |
| **Repo sync** | Updates shallow clones of GitHub repos; search and read | §13 |
| **Panel** | React SPA; static files served by FastAPI | §14 |
| **Vault** | Stores credentials with envelope encryption | §15.3 |
| **CLI (`mia`)** | `init`, `backup`, `restore`, `rotate-key`, `reset-password`, `rebuild-warehouse`, `doctor`, `demo` | Run inside the container: `docker exec mia mia …` |

### 7.3 Process model

- **Two processes, one container (T-01, D-22).** DuckDB settings (`memory_limit`, `threads`, `enable_external_access`, `allowed_directories`, `lock_configuration`, `max_execution_time`) are **global** for a DuckDB instance; separate limits and sandboxing per connection are not possible (verified on 2026-10-30). Therefore:
  - The **writer process** (API, scheduler, connectors, lake writer, warehouse builder) is the sole owner of `mia.duckdb`.
  - After each successful warehouse run, the writer publishes a consistent **published generation** of `core/hist/link/meta` (`/data/published/gen-<n>.duckdb`, checkpoint + atomic copy or a new file) and atomically switches the "current generation" pointer in `state.sqlite`.
  - The **query worker process** (under a supervisor, in the same container) opens the current generation `READ_ONLY`; it runs with its own `memory_limit`, `threads`, `max_execution_time` values and locked security settings. Access to raw Parquet is possible only through `allowed_directories = lake root`.
  - Old generations are deleted once no query is using them (by default, the last 2 generations are kept).
  - If the worker crashes (OOM), the writer and ingestion are not affected; the supervisor restarts it.
- **Resource budget:** Within the container limits (cgroup), the writer and the worker each get their own `memory_limit`/`threads` (default for the worker: 40% of RAM and half of the cores). The worker has a concurrent query admission limit in front of it (default 2) (§17).
- **Asynchronous I/O:** Connectors use `httpx` (async). CPU-heavy transformations run inside DuckDB.
- **Scale escape hatch:** DuckDB 2.0's "Quack" client/server protocol and a ClickHouse adapter are deferred decisions (§23.2).

### 7.4 Main data flows

1. **Pull:** Scheduler → connector `fetch(stream, window)` → Arrow batches + metadata → lake writer → `meta.pulls` record.
2. **Modeling:** New pull → the warehouse builder incrementally runs the relevant models → `core` (views and tables with the V-02 replacement rule applied), `hist` (versions), `link`.
3. **Query:** Agent → MCP `sql_query` → sandbox → DuckDB → result + provenance.
4. **Live read:** Agent → `live_entity_get` → connector → source API → result (also recorded into `hist`).
5. **Write:** Agent → `actions_propose` → action engine (live state + guardrails) → panel approval → execution → read-back → audit → targeted re-pull of the relevant stream.

### 7.5 Network, ports and access

- The container exposes a single port: `8790` (panel, panel API and `/mcp`).
- **Default bind:** `127.0.0.1:8790`. Local clients (Claude Code, Cursor, Codex, Gemini CLI) connect directly.
- **Remote access** (claude.ai, ChatGPT, another machine) is the user's choice. Documented options:
  - Automatic HTTPS with Caddy (compose profile `public`)
  - Cloudflare Tunnel
  - Tailscale Funnel
- For remote access, S-03, S-06 and S-09 are mandatory.
- The MCP SDK's host validation (`transport_security` allowed host list) is filled automatically from the "public URL" set in the panel. Otherwise the SDK returns 421 on real hostnames.

### 7.6 Directory layout (data volume)

```
/data
├── lake/                         # Raw layer (V-01): append-only Parquet
│   └── source=<connector>/stream=<stream>/account=<acct>/month=<YYYY-MM>/pull=<pulled_at>-<uuid>.parquet
│       # one file per pull; source_date as a column (no per-day folders → no small-file explosion)
├── mia.duckdb                    # core · hist · link · meta (+ WAL); optionally encrypted (D-12)
├── state.sqlite                  # Settings, encrypted secrets, job queue, proposals, audit log
├── repos/<owner>/<repo>/         # Shallow git clones
├── exports/                      # Local staging copy of the sources' bucket files (temporary; cleaned up)
├── backups/                      # Local automatic backups (retention count is configurable)
└── logs/                         # Rotating logs (secrets redacted)
/run/secrets/mia_master_key       # Master key: separate file, 0400 (S-01)
```

### 7.7 Technical invariants

| # | Invariant | Enforcement |
|---|---|---|
| T-01 | Only the writer process writes to `mia.duckdb`. Agent queries run only in the query worker, on the published read-only generation. | Architecture test + `sandbox:test` + SP-01 (ingestion continues during a worker OOM) |
| T-02 | Every connector is idempotent: pulling the same window twice does not change the `core` result (V-02 replacement rule); it only adds a version to `hist`. | `connector:contract` |
| T-03 | Every stream **declares** its restatement window, history depth, cursor type and rate limit policy; the scheduler follows them. | Connector schema validation |
| T-04 | Warehouse models are deterministic and can be rebuilt from raw, from scratch. | `warehouse:rebuild` |
| T-05 | Schema changes are versioned; migrations are forward-only and are tested with fixture data from the previous version. | `migrations:test` |
| T-06 | Dependency versions are locked (`uv.lock`, `pnpm-lock.yaml`). The DuckDB version is the stable release approved in the ADR: initially **2.0.0** (on 2026-10-30, 2.0.1 is only a dev pre-release); when a patch release ships, it is upgraded if the SP-01 tests pass. MCP Python SDK 2.x. | `deps:check` (against the version list in the ADR) |
| T-07 | External API calls are made only from the connector layer; no other module opens an HTTP client directly. | Import rule (import-linter) |
| T-08 | Each external API version is defined in a single constant inside the connector; a version migration is a single PR. | `connector:contract` |

---

## 8. Storage and data model

### 8.1 Why DuckDB + Parquet + SQLite (D-03)

| Requirement | How it is met |
|---|---|
| Analytical workload: funnel, cohort, campaign × day × country | DuckDB is columnar and vectorized. For these queries it is 10-100 times faster than row-based Postgres, and it stores data much more compactly. |
| Easy self-hosting | No separate server; one file and one folder |
| Dated, orderly raw archive | Hive-partitioned Parquet: source/stream/account/date. The folder structure is readable on its own. It can also be opened with other tools (Python, Spark, ClickHouse). |
| Historical versions | Each pull is a separate file; `hist` views |
| Application state (OLTP) | SQLite: small and frequent writes, WAL |
| Large deep mode data | Parquet partition pruning + DuckDB's out-of-core execution |

**Rejected:**

- **Postgres:** Requires an additional service; slow for analytical queries.
- **ClickHouse:** Additional service, high RAM requirement; unnecessary at single-user scale.
- **NoSQL:** Does not fit the need for relational joins and analytical SQL.
- **DuckLake:** Time travel is nice, but it takes ownership of the files and does not work with an encrypted catalog. v1 uses plain hive Parquet; DuckLake is a deferred decision.

### 8.2 Layers

| Schema | Contents | Agent access |
|---|---|---|
| `raw` | Views over lake files (one `raw.<source>__<stream>` per stream), all pulls, raw columns | Read (for debugging and special needs) |
| `core` | Normalized, replacement rule applied (V-02), common schema; **the agent's main workspace** | Read |
| `hist` | All pull versions of facts (`*_versions`) and SCD2 history of entities | Read |
| `link` | Cross-source matches and attribution claims | Read |
| `meta` | Catalog, column dictionary, pull records, stream status, source caveats, coverage | Read |
| `state` (SQLite, not ATTACHed) | Secrets, proposals, settings | **None** (S-02) |

### 8.3 Data invariants

| # | Invariant | Enforcement |
|---|---|---|
| V-01 | A raw pull file is written once and never modified. **Two exceptions:** (1) the user's retention policy, (2) a personal data erasure request (`mia purge --user-key …`): the affected Parquet files are rewritten by following the identity mappings; derived tables, caches, proposal evidence and logs are cleaned; a "suppress on restore" list is kept for backups; the same record is not ingested again on re-pull. Each erasure is written to `meta.retention_log` as a record that does not contain the erased content. Compaction (V-08) does not break this rule: the merged file is a new object with a manifest. | Lake writer API + `erasure:test` |
| V-02 | Every fact row carries `source`, `stream`, `account_id`, `pulled_at`, `pull_id`, `source_revision`. Every stream declares a **replacement rule**: `append` (event log), `keyed_upsert` (the newest source revision per key) or `replace_scope` (a scope, e.g. account × day, is replaced **in full** on each pull). For `replace_scope` streams, `core` consists of the rows of the **newest completed pull** that covers that scope; a row that disappears in a new pull leaves `core` and stays in `hist` with `retracted_at`. Precedence is determined not by `pulled_at` but by the source's own revision order (`processingDate`, GCS `generation`, report time). An empty result is also an explicit "empty scope" record. An incomplete pull (with truncated pagination) is never published. | Model template + `catalog:check` + `replacement:test` (disappearing row, truncated pagination, out-of-order download, `as_of`) |
| V-03 | Time: every event timestamp is stored as UTC `TIMESTAMPTZ`. The day the source reports, `source_date` (in the source's time zone), and `source_tz` are also stored separately. No model redistributes days across time zones. | Model template + test |
| V-04 | Money: amounts are stored as `DECIMAL(38,9)` + `currency` (ISO 4217), in the currency the source provides. If the source also provides the USD equivalent, it is kept in a separate column (`*_usd`) and marked `vendor_reported`. MIA does not convert currencies; it provides `core.fx_rates`. | `metrics:guard` + schema test |
| V-05 | The source's privacy and thresholding warnings (GA4 `subjectToThresholding`/`samplingMetadatas`, Apple's <5 user threshold, AppsFlyer row limit warning) are stored at the row or pull level and are visible in the catalog. | `connector:contract` |
| V-06 | Sources with short retention (MAX 45 days, AppsFlyer raw 31-60 days, ASC Analytics ~35 days, BigQuery sandbox 60 days, Google Ads `change_event` 30 days, Apple Ads change history 6 months, Meta `activities`) are pulled at least daily. A missed day is retried automatically before the window closes; if the window closes, the day is written to `meta.gaps` as a permanent gap. | Scheduler test + `meta.gaps` |
| V-07 | Identity matching (link) is done only from keys that the sources report themselves. No probabilistic (fingerprint) matching is done. | Review + test |
| V-08 | The number of lake files is bounded: one file per pull, month partitions, compaction on by default, no file for an unchanged pull. | `perf:bench` (file count and open time) |

### 8.4 Common columns (in every fact table)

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

### 8.5 `core` tables

The grain and natural key of each table are defined in the catalog. The list below is the complete list for v1.

**Entities and mapping**

| Table | Grain | Important columns |
|---|---|---|
| `core.projects` | Project | `project_id`, `name`, `aliases` (list), `description`, `reporting_currency_hint`, `created_at` |
| `core.connections` | Connection (view without secrets) | `connection_id`, `source`, `level` (account/project), `owner_project_id` (if project-level), `display_name`, `status`, `expires_at` |
| `core.project_bindings` | Project × connection × part | `project_id`, `connection_id`, `source`, `selector_type` (store_app / ad_account / campaign / rc_project / ga4_property / bq_dataset / ad_unit / mmp_app / repo), `selector_value`, `method` (auto/manual) |
| `core.apps` | App | `app_id`, `project_id`, `name`, `platform` (ios/android), `bundle_id`/`package_name`, `apple_adam_id`, `play_package`, `revenuecat_app_id`, `adapty_app_id`, `superwall_app_id`, `ga4_property_id`, `ga4_stream_id`, `bq_dataset`, `admob_app_id`, `max_package`, `appsflyer_app_id`, `adjust_app_token`, `tenjin_app_id`, `reporting_tz` (informational) |
| `core.project_repos` | Project × repo | `project_id`, `repo`, `default_branch`, `paths` (monorepo subpath), `role` (app/backend/shared) |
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
| `core.ad_apple_attribution_daily` | source (network/MMP) × campaign × day × postback | `framework` (`skan` / `aak`), `version`, `postback_sequence`, `coarse_value`, `fine_value`, `source_identifier` (hierarchical), `winning`, `conversion_type` (download / re-engagement), `date_basis`; unsupported fields are NULL and stated explicitly in the catalog |
| `hist.conversion_value_schemas` | app × schema version × validity range | SKAN/AAK conversion value schema (from the GA4 Admin API, the MMP or entered by the user); what a value such as `24` meant on that date |
| `core.asa_search_terms_daily` | ad group × search term × day × country | `impressions`, `taps`, `installs_reported`, `spend` |
| `core.asa_impression_share` | app × search term × week/day × country | `share_low`, `share_high`, `rank`, `search_popularity` (as Apple provides it) |
| `core.asa_search_term_popularity` | search term × country × genre × period | Apple Ads Platform API search term popularity: rank and popularity (1-5 and 1-100 scales in separate columns); for seeing keyword candidates **outside** the existing campaigns; `vendor_computed` |
| `core.ad_change_events` | platform × event | The platforms' own change history: Google Ads `change_event` (last 30 days), Apple Ads audit/change history (6 months), Meta account `activities`. Columns: `effective_at`, `actor_type` (ui/api/automation), `actor`, `entity`, `field`, `old_value`, `new_value`, `client_type` |

**Store**

| Table | Grain | Source |
|---|---|---|
| `core.store_engagement_daily` | app × day × country × source type (`source_type`) | ASC Analytics (impressions, page views, taps), Play `store_performance` (visitors, acquisitions) |
| `core.store_installs_daily` | app × day × country × dimension (device, version, source; whichever the store provides) | ASC Analytics Downloads, Play `installs` |
| `core.store_sales` | sales row (ASC Sales & Trends / Play sales/earnings) | Units, `proceeds`, `currency`, country, SKU |
| `core.store_reviews` | review | Rating, text, country, version, date, reply |
| `core.store_vitals_daily` | app × day × metric | Play Vitals, ASC Crashes (opt-in) |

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
| `core.vendor_charts` | provider chart × day × segment | RevenueCat Charts, Adapty analytics export; **always `vendor_computed = true`** |

**Analytics (Firebase / GA4)**

| Table | Grain | Note |
|---|---|---|
| `core.ga4_report_rows` | report definition × row | `report_def_id`, `dimensions` (STRUCT/MAP), `metrics`, `thresholded`, `sampled`, `other_row_loss`; definitions in `meta.ga4_report_defs` |
| `core.firebase_events` | event (deep mode) | `event_ts`, `event_name`, `user_pseudo_id`, `user_id`, `platform`, `app_version`, `country`, `traffic_source_*`, `params` (MAP), `user_props` (MAP); partitioned by `app_id/date` |

**Ad revenue**

| Table | Grain | Source |
|---|---|---|
| `core.ad_revenue_daily` | app × day × country × format × network × ad unit | AdMob (network/mediation), MAX Revenue Reporting |
| `core.user_ad_revenue` | user × day × ad unit | MAX User-Level (IDFA/GAID, IDFV, `user_id`, impressions, revenue) |

**MMP**

| Table | Grain | Source |
|---|---|---|
| `core.mmp_aggregate_daily` | MMP × app × day × media source × campaign × country | AppsFlyer aggregate, Adjust Report Service, Tenjin |
| `core.mmp_installs` | attributed install (raw) | AppsFlyer raw, Adjust bucket |
| `core.mmp_events` | in-app event (raw) | Same |

**Other**

| Table | Note |
|---|---|
| `core.fx_rates` | ECB daily reference rates (`date`, `base`, `quote`, `rate`). A source that requires no credentials (C-17). |

### 8.6 `hist` layer

- **`hist.<fact>_versions`:** All pull versions of every `core` fact table (replacement rule not applied); `retracted_at` marks rows that disappeared in a newer pull.
- **`hist.ad_entity_changes`:** SCD2 history of campaign, ad set, ad and keyword fields: `entity`, `field`, `old_value`, `new_value`, `effective_at` (the platform's change time; if known), `observed_at` (when MIA saw the difference), `actor`, `evidence` (`change_event` | `snapshot_diff` | `mia_action:<id>`). The source is the union of `core.ad_change_events` (the platform's own history) and snapshot diffs. A change seen only through snapshots is an **interval** (between the previous and the next observation), and its actor is unknown; the agent must not present it as an exact time.
- **Configuration history (SCD2):** `hist.product_prices` (store × product × country × price point × validity; ASC price schedules and Play base plan regional prices), `hist.offerings` (RevenueCat offerings, packages and targeting), `hist.paywall_config` (Superwall/Adapty paywall and placement configuration), `hist.app_builds` (app version × build × release date × repo commit; from store and repo tags).
- **Time travel:** A `sql_query(as_of => TIMESTAMP)` call replaces the `core` views with the latest version where `pulled_at <= as_of`. Implementation: DuckDB table macros (`core_as_of.<table>(ts)`) and schema redirection inside the sandbox (within the scope of SP-07).

### 8.7 `link` layer

| Table | Contents | How it is built (V-07) |
|---|---|---|
| `link.campaign_app` | platform × campaign → `app_id` → `project_id` | Automatic: Google Ads `app_campaign_setting.app_id`, Meta `promoted_object.application_id`/store URL, Apple Ads `promotedObjectId` (only `APPSTORE_APP`), TikTok `app_id`. Manual correction in the panel. `method` = auto/manual. |
| `link.store_app` | store IDs → `app_id` | Discovery + manual approval |
| `link.user_alias` | provider customer × alias | RevenueCat aliases and transfers (`first_seen`, `last_seen`, `merged_into`, transfer evidence) |
| `link.acquisition_episodes` | user × acquisition episode | Install / reinstall / re-engagement: `touch_at`, `install_at`, `conversion_type`, re-engagement window, the provider's primary attribution flag (e.g. AppsFlyer `is_primary_attribution`). Attribution claims are attached to the episode; this way, all of a user's revenue is not multiplied by all of the claims |
| `link.user_identity` | `app_id` × provider namespace × ID type A × value A ↔ B (with observation and validity times) | Mappings that the sources report themselves. Examples: RevenueCat `$firebaseAppInstanceId`, `$idfv`, `$gpsAdId`, `$appsflyerId`, `$adjustId` attributes; MAX `user_id`/IDFV; Adapty `customer_user_id`; GA4 `user_id` |
| `link.attribution_claims` | user × acquisition episode × attribution claim | **A user can have more than one claim.** Each claim: `claim_source` (revenuecat_attr / asa_adservices / meta_install_referrer / ga4_first_user / appsflyer / adjust / tenjin), `platform`, `campaign_id`, `adset_id`, `ad_id`, `keyword_id`, `claimed_at`, `claim_type` (click/view), raw evidence reference. MIA does not arbitrate. |

### 8.8 `meta` layer

| Table | Contents |
|---|---|
| `meta.datasets` | Tables and views: description, grain, keys, sources, layer |
| `meta.columns` | Column dictionary: type, description, unit, example, `vendor_computed`, equivalent source field name, **`additivity`** (`sum_safe` / `not_additive` / `overlaps_with:<column>`; a documentation property, not a calculation), **`pii_class`** (`none` / `pseudonymous_id` / `ad_id` / `direct`), **`mcp_exposure`** (`show` / `hash` / `hide`; S-10) |
| `meta.sources` | Connected sources, accounts, status (including token expiry) |
| `meta.streams` | Stream: cursor, last success, restatement window, history depth, backfill progress, schedule |
| `meta.pulls` | Each pull: window, row count, duration, error, warnings, API version |
| `meta.gaps` | Permanent or temporary gaps (source, stream, date, reason) |
| `meta.caveats` | Known limits per source (in natural language, in English): thresholding, latency, restatement |
| `meta.coverage` | Source × app × date range: which data exists for which day (plain counts; not a business metric) |
| `meta.capabilities` | Source × platform × question type: `user_level_join`, `aggregate_only`, `campaign_cohort_ad_revenue`, `ios_user_level_attribution`… → `available` / `restricted` / `observed` / `vendor_modeled` / `unavailable`, effective date, evidence link. Filled automatically from the user's connections and plan detection. |
| `meta.ga4_report_defs` | GA4 report definitions in standard mode (the default set + the ones the agent creates on demand) |

### 8.9 Retention and size

- **Default:** The raw and normalized layers are retained indefinitely.
- **Deep mode Firebase events:** Default 25 months, configurable in the panel. Deletion is recorded according to V-01.
- **Compaction (V-08, on by default):** For months whose windows have closed, pull files are merged in the background into one file per month (new object + manifest record; content and version information are preserved). No new file is written for a pull whose content is identical to the previous pull; "unchanged" (content hash) is recorded in `meta.pulls`. Reducing the intermediate versions in `hist.*_versions` to "first and last" is optional (`mia compact --versions`).
- **Size estimate** (to be validated with SP-12):
  - Ad, revenue and store data: hundreds of MB per app per year.
  - Deep mode: ~60-150 bytes per event in ZSTD Parquet. 1M events per day (the daily export limit of a standard GA4 property) ≈ ~2-4 GB per month; larger volumes only on properties without that limit (GA4 360).

### 8.10 Catalog and data dictionary

- Every `core`, `hist`, `link` and `meta` table is documented by a `warehouse/catalog/<table>.yaml` file: description, grain, key, columns (description + unit + source field), join recipes, known pitfalls.
- `catalog:check` gate: undocumented columns are not allowed.
- The catalog is exposed in MCP through `catalog_list` and `catalog_describe`, and in the panel through the data explorer.
- **Join recipes** contain no business metric formulas. They only show which tables are joined on which keys. Example: "`core.revenue_events` ↔ `link.attribution_claims` ↔ `core.ad_campaigns`, via `user_key` and `campaign_id`".

---

## 9. Connector framework

### 9.1 Contract

Each connector lives under `mia/connectors/<id>/` and declares the following (Python class + `connector.yaml`):

| Field | Content |
|---|---|
| `id`, `display_name`, `category` | E.g. `meta_ads`, "Meta Ads", `ads` |
| `api_version` | A single pinned version (T-08) |
| `auth` | Type (`oauth2_user` / `service_account` / `api_key` / `jwt_es256` / `none`) + credential JSON schema (the panel form is generated from it) + links to the official setup guides |
| `egress_domains` | Allowed domain names (U-05) |
| `discover()` | Finds accounts, apps, properties and campaigns |
| `test_connection()` | Verifies the credential and permissions with a minimal call; reports a missing permission by name |
| `streams[]` | List of streams (below) |
| `live_get(entity)` | Live entity read (ad networks only) |
| `writes[]` | Supported write actions; each has `validate()`, `build_payload()`, `apply()`, `read_back()`, `inverse()` (§12) |
| `rate_limit` | Bucket policy: requests/second, requests/hour, quota headers, backoff |

**Stream declaration:**

| Field | Meaning |
|---|---|
| `name` | E.g. `insights_daily_country` |
| `cursor` | `date_window` / `updated_since` / `file_listing` / `report_instance` / `full_snapshot` |
| `max_window` | Maximum number of days in a single request (TikTok 30, Apple Ads daily 90, MAX 45…) |
| `backfill_depth` | Oldest date the source allows (Meta 37 months, ASC Sales daily 365 days…) |
| `restatement_days` | Number of days re-read backward on each pull (publication delay and the source's restatement policy) |
| `replacement` | `append` / `keyed_upsert` / `replace_scope` + scope definition (e.g. `account × source_date`) and the `source_revision` field (V-02) |
| `attribution_lookback` | Attribution/conversion window at the source (e.g. up to 90 days per conversion action in Google). The restatement window is **separate** from this: publication delay ≠ attribution maturity. Where possible, the window is derived from the user's actual settings (e.g. `ConversionAction.click_through_lookback_window_days`). |
| `deep_reconcile` | Infrequent deep re-pull for older periods outside the restatement window (default: once a month, last 90 days); differences enter `hist` as a new revision |
| `schedule` | Default frequency (e.g. every 6 hours) and the source's data publication time (e.g. ASC daily reports ~08:00 PT) |
| `retention_window` | Period after which data disappears at the source (V-06) |
| `schema` | Arrow schema + raw field mapping |
| `caveats` | `meta.caveats` text |

### 9.2 Pull loop

1. When a stream's `next_due` time arrives, the scheduler queues the job.
2. The window is computed: `[last_successful_end − restatement_days, today]`, split into `max_window` chunks.
3. `fetch` is called for each chunk. Arrow batches stream to the lake writer (the full data set is not held in memory).
4. A successful chunk is written to `meta.pulls`, and the cursor advances.
5. When all chunks of the stream are done, the warehouse builder runs the related models incrementally.
6. Backfill proceeds backward from the newest day, at low priority. This way a new user sees current data in the first hour.
7. **Gap scan:** Daily, `meta.coverage` is compared with the expected days; missing days are re-queued (V-06).

### 9.3 Errors and retries

| Situation | Behavior |
|---|---|
| Rate limit (429, `RESOURCE_EXHAUSTED`, Meta BUC, TikTok 40100) | Wait according to the source's header (`Retry-After`, `RateLimit-Reset`, `X-FB-Ads-Insights-Throttle`); adapt the bucket policy |
| Transient error (5xx, timeout) | Exponential backoff + jitter, at most 5 attempts |
| Credential error (401/403, revoked token) | Stop the stream; set the source status to `auth_error`; the panel and `mia_overview` report it (J-09) |
| Missing permission | `test_connection` message + the name of the missing permission |
| Schema change (unexpected column) | Raw data is still written (flexible types); the normalized model ignores the unknown column; `meta.pulls.warnings` |
| Report not ready yet (ASC 404, MAX before 08:00 UTC) | "Not yet published" status; retry at the next publication time |

### 9.4 Authentication types

| Type | Sources | Panel flow |
|---|---|---|
| OAuth2 (the user's own Google Cloud OAuth client) | Google Ads, AdMob, (optional) GA4/BigQuery | The user creates their own OAuth client (guide). MIA performs the redirect with loopback/PKCE and stores the refresh token. In a remote install, the redirect address is set up through the "public URL". |
| Service account JSON | GA4, BigQuery, Google Play (GCS + Reporting API + Publisher API) | Upload the file; MIA lists the required roles and tests them |
| ES256 JWT | App Store Connect (API key), Apple Ads (client secret JWT) | Upload or paste the `.p8` + IDs; MIA regenerates the token on every run |
| Long-lived token | Meta (system user), TikTok (advertiser OAuth → permanent token), RevenueCat v2 secret, Adapty, Superwall, MAX report key, AppsFlyer v2, Adjust, Tenjin, GitHub fine-grained PAT | Paste + test |
| Cloud bucket credential | RevenueCat Scheduled Export, Adapty S3/GCS, Adjust raw | Read-only credential for the user's own bucket (S3/GCS/Azure) |
| None | ECB FX | — |

**Connection level (§3.4):** Each connector declares `connection_level` (`account` or `project`). An account-level connection is set up once and can be bound to many projects; the pull runs once per connection, and rows get a `project_id` according to the bindings. A project-level connection writes only to the project that owns it.

**Write credentials are separate (D-13).** Different tokens or scopes can be kept for reading and writing. The write scope is requested only when the user completes the "enable writing" step. Examples: Meta `ads_management`, the Apple Ads "API Read & Write" role, Google Ads OAuth (same scope; writing can be disabled per action).

### 9.5 Test infrastructure

- **Recorded responses (fixtures):** For each stream, recordings of responses taken from the real API, with secrets and personal data removed (`tests/fixtures/<connector>/…`). The recording tool (`mia dev record`) enforces redaction.
- **Contract tests** (`connector:contract`): Schema mapping, pagination, window splitting, idempotency (T-02), error mapping, rejection of calls outside `egress_domains`.
- **Golden file tests:** `core` rows produced from the fixture are compared with the expected file.
- **Demo generator:** `mia demo` produces synthetic data in the same raw format: 3 projects, 4 ad networks, 12 months, consistent IDs and attribution claims, deliberate matching gaps. It also produces a **known truths** file (actual spend, installs, cohort revenue). Traps are added on purpose: late refunds, missing IDs, privacy suppression, reinstalls, mixed time zones and currencies, rows that disappear in a restatement, measurement products that overlap with each other. It is the input for J-01, for the MCP/panel E2E tests and for the agent evaluation suite (§19.2). **MIA does not compute** the known truths; the generator writes them as the seed of the synthetic data.
- **Live smoke test** (optional, manual): `mia dev live-check <connector>` pulls a single window with the developer's own credential. It does not run in CI.

---

## 10. Source catalog

The information in this section was verified against official documentation on 2026-10-30 (references §29). The "(SP-xx)" mark indicates a point that could not be verified and will be closed by a spike. Each connector's `connector.yaml` file is generated from this section; changes require an ADR.

### 10.1 Summary table

| # | Source | Category | Credential | Main streams | History | Restatement | Write | Phase |
|---|---|---|---|---|---|---|---|---|
| C-01 | RevenueCat | Revenue | v2 secret key (+ bucket) | Export files / customers, subscriptions, transactions, attributes; Charts (vendor) | As much as the export contains; REST: all | Export `updated_at`; REST 7 days | — | P4 |
| C-02 | Adapty | Revenue | API key + bucket | S3/GCS daily events; analytics export (vendor) | Manual date-range export | 3 days | — | P6 |
| C-03 | Superwall | Paywall + revenue | Org API key (`data:read`) | Query API (ClickHouse SQL): events, transactions, subscription status | As much as the provider retains (SP-14) | 48 hours | — | P6 |
| C-04 | App Store Connect | Store | ES256 API key | Sales & Trends, Analytics Reports, Finance, reviews | Daily sales 365 days; Analytics ~35 days (SP-06) | Analytics: the newest `processingDate` applies | — | P4 |
| C-05 | Google Play | Store | Service account | GCS report bucket, Reporting API (vitals), voided purchases, reviews | Everything in the bucket | The month file changes entirely | — | P4 |
| C-06 | Firebase / GA4 (standard mode) | Analytics | Service account / OAuth | runReport (report definitions), runFunnelReport (alpha), cohort | Aggregate reports can also be older than 14 months; funnels are limited by the retention period | 14 days | — | P5 |
| C-07 | Firebase / BigQuery bridge (deep mode) | Analytics | Service account | `events_YYYYMMDD` → Parquet | Whatever is in BigQuery | D-1…D-3 | — | P5 |
| C-08 | Google Ads | Ads | OAuth (the user's Cloud project) | GAQL: campaign, ad group, asset, country, conversion action, SKAN | Daily 37 months | 30 days | ✓ | P4 |
| C-09 | Meta Ads | Ads | System user token | Insights (async): account, campaign, set, ad × country × action; entities | 37 months | 28 days | ✓ | P4 |
| C-10 | Apple Ads | Ads | OAuth client credentials (ES256 JWT) | Campaign, ad group, ad, keyword and search term reports; impression share | Daily chunks 90 days/request; hourly 365 days | 7 days | ✓ | P4 |
| C-11 | TikTok Ads | Ads | Advertiser OAuth → permanent token | Integrated report (campaign, set, ad × country) | SP-11 | 2 days | ✓ | P6 |
| C-12 | AdMob | Ad revenue | OAuth | Network and mediation reports | SP-13 | 30 days | — | P5 |
| C-13 | AppLovin MAX | Ad revenue | Report key | Revenue Reporting, User-Level Ad Revenue | **45 days** (V-06) | 7 days | — | P5 |
| C-14 | AppsFlyer | MMP | v2 bearer token | Aggregate (geo-by-date, partners-by-date), raw installs and events (if the plan allows) | Aggregate 25 months; raw 31-60/90 days | 14 days | — | P6 |
| C-15 | Adjust | MMP | API token (+ bucket) | Report Service (Parquet); raw data from the user's bucket | SP-15 | 14 days | — | P6 |
| C-16 | Tenjin | MMP | API token | Reporting Metrics API tables | SP-15 | 7 days (cohort 37) | — | P6 |
| C-17 | ECB FX | Reference | — | Daily reference rates | Since 1999 | — | — | P4 |

### 10.2 Common notes

- **Source schedule:** Each stream is scheduled according to the source's data publication time. No unnecessary calls are made; quota is preserved.
- **Priority on first connection:** Short-retention streams and streams that "accumulate from today on" (ASC Analytics ONGOING request, MAX user-level) are started at connection time. The panel states this clearly.
- **App discovery:** Each connector's `discover()` result produces candidates for `link.store_app` and `link.campaign_app`. The user approves them in the panel (J-03).

### 10.3 C-01 RevenueCat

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

### 10.4 C-02 Adapty

- **Main path:** Daily (04:00 UTC) CSV export to the user's S3 or GCS bucket. Events of the previous UTC day + a separate paywall visits table.
  - Columns: `profile_id`, `customer_user_id`, `event_type`, `event_datetime`, transaction IDs, revenue/proceeds/net/tax in USD and local currency, `attribution_*`, paywall and A/B fields, IDFA/IDFV.
  - Deduplication uses `profile_event_id` or the transaction ID.
  - History: a manual date-range export is taken from the Adapty dashboard; MIA ingests every file it finds in the bucket.
  - Plan requirement (SP-15).
- **Analytics Export API** (optional, vendor): `POST /api/v1/client-api/metrics/{analytics|cohort|conversion|funnel|ltv|retention}`, key per app, 2 requests/s per app → `core.vendor_charts`.
- **The server API has no bulk list.** A REST scan is therefore not possible.

### 10.5 C-03 Superwall

- **Query API:** Read-only ClickHouse SQL is sent to `POST https://api.superwall.com/v2/organizations/{org}/query`.
  - Available on all plans. Limit of 300 s and 20 GB read per query.
  - Tables: `sw.events_rep` (raw SDK events), `open_revenue.attributed_events_by_ts_rep` (transactions), `sw.subscription_status_rep`, `sw.user_attributes_rep`, `sw.user_aliases_rep`, `sw.applications_rep`, hourly summaries.
  - Some tables require `FINAL` to get the most current row version.
- **Strategy:** Hourly incremental pull. Timestamp watermark + 48-hour overlap; deduplication by event ID. History is pulled in date chunks that stay under the 20 GB limit.
- **Webhooks v2:** Through Svix, optional, and only if there is a public URL.
- **Note:** Superwall's hourly summary tables are the source's own aggregation; they carry the `vendor_computed` label.

### 10.6 C-04 App Store Connect

- **Credential:** ES256 JWT, `aud = appstoreconnect-v1`. Most endpoints reject a token with a lifetime longer than 20 minutes; MIA generates a token on every run.
  - Creating the Analytics report request **for the first time requires the Admin role**. After that, the "Sales and Reports" or "Finance" role is enough to download.
  - The panel recommends doing the setup once with an Admin key and then switching to a narrower key (D-13).
- **Rate limit:** 3,500 requests per rolling hour per API key (`X-Rate-Limit` header).
- **Sales & Trends** (`/v1/salesReports`, gzip TSV):
  - Report types: SALES/SUMMARY (daily), SUBSCRIPTION, SUBSCRIPTION_EVENT, SUBSCRIBER (daily, version 1_3).
  - Daily reports are ready the next day at ~08:00 PT. Daily, weekly and monthly reports are kept for 1 year, yearly reports for 10 years.
  - For a new user, history is at most 365 days (daily) + yearly reports.
  - Each file is treated as immutable; its key is (vendor, type, frequency, date, version).
- **Analytics Reports API:**
  - At connection time an `ONGOING` request is created (first data within 24-48 hours) and a `ONE_TIME_SNAPSHOT` is taken.
  - Categories: App Store engagement (impressions, page views, taps; breakdown by source type and country), commerce (Downloads, Purchases, Subscription Event/State), app usage (Sessions, Crashes, Installations/Deletions; opt-in users only).
  - According to Apple, the commerce subscription reports are replacing the old Sales & Trends subscription reports. Both are pulled; a note is added to the catalog.
  - **Restatement rule:** An instance that carries a newer `processingDate` for the same `Date` **replaces** the older rows. Instances are not summed. The stream's rule is `replace_scope` (scope: report × `Date`); the revision order is `processingDate`. A row that is not in the new instance drops out of `core` (V-02).
  - Privacy: rows with fewer than 5 users are dropped, and noise is added (V-05).
  - Backfill depth is unclear; instances are reported to drop off after ~35 days (SP-06).
  - A request being stopped after a long period of non-use (`stoppedDueToInactivity`) is monitored, and the request is recreated if needed.
- **Finance:** Monthly, per region (parameter details are within the scope of SP-06).
- **Reviews:** `/v1/apps/{id}/customerReviews`. Read from the newest backward, up to the last seen ID.

### 10.7 C-05 Google Play

- **Credential:** Service account. It is invited as a user in Play Console.
  - "View app information" (Global) for aggregate reports, "View financial data" (Global) for financial reports.
  - Scopes: `devstorage.read_only`, `playdeveloperreporting`, `androidpublisher`.
- **GCS report bucket** (`gs://pubsite_prod_rev_*`, monthly CSV, UTF-16):
  - `stats/installs/` (breakdowns by version, carrier, country, device, language, OS)
  - `stats/ratings/`, `stats/crashes/`
  - `stats/store_performance/` (country and traffic source)
  - `reviews/`, `sales/`, `earnings/` (around the 5th of each month), `financial-stats/subscriptions/`, `subscriptions/cancellations/`
  - **Strategy:** Daily object listing. A file whose GCS `generation` has changed is downloaded again. The current and previous month's files change completely every time; each download is a new version.
  - UTF-16 → UTF-8. The column count is not trusted; mapping is done by header name.
  - History: everything in the bucket.
- **Play Developer Reporting API:** Vitals only (crash, ANR, slow startup…). Daily (America/Los_Angeles) or hourly (UTC). 10 QPS. There is no install or acquisition data; the bucket is the only source.
- **Android Publisher API:**
  - Voided purchases: last 30 days, daily pull with a 30-day overlap.
  - The Reviews API returns only the last 7 days; the bucket is the primary source.

### 10.8 C-06 Firebase / GA4 (standard mode)

- **Credential:** The service account is added to the property as a user; or OAuth.
- **API:** Data API `v1beta` (runReport, runRealtimeReport); `runFunnelReport` is still **`v1alpha`**.
  - runReport returns at most 250,000 rows per request.
  - Cohort: `cohortSpec`, `firstSessionDate` only.
- **Quota (standard property):** 200,000 tokens per day per property, 40,000 per hour. 14,000 per hour per project × property. 10 concurrent requests. 120 "potentially thresholded" requests per hour. MIA tracks the remaining quota with `returnPropertyQuota` on every response and adjusts the bucket policy accordingly.
- **Default report definitions** (`meta.ga4_report_defs`; kept low-dimensional so that thresholding and "(other)" rows are reduced):
  1. Day × event name × platform × app version → `eventCount`, `activeUsers`
  2. Day × country × platform → `activeUsers`, `newUsers`, `totalRevenue`, `totalAdRevenue`
  3. Day × `firstUserSource`/`firstUserMedium`/`firstUserCampaignName` × platform → `newUsers`, `activeUsers`
  4. Day × `firstUserGoogleAdsCampaignName` × country → `newUsers`
  5. Cohort (`firstSessionDate`, daily, 30 days) × `firstUserCampaignName` → `activeUsers`
- **Optional reports:** The agent can run its own report or funnel definition with the `source_query_ga4` tool (§11.5). The result is written to `core.ga4_report_rows` (with a new `report_def_id`), and the saved definition can optionally be added to the schedule. Quota protection: a token budget per tool.
- **Freshness and restatement:** Daily data arrives in ~12 hours. Processing can take 24-48 hours, and some data arrives 7 days late. Key event attribution changes for up to 12 days. That is why the restatement window is 14 days. Thresholding, sampling and "(other)" flags are stored on every row (V-05).
- **Retention:** Event-level data is retained for 2 or 14 months, and this affects only funnels and explorations. Aggregate runReport can also return older data.

### 10.9 C-07 Firebase / BigQuery bridge (deep mode, optional)

- **Prerequisite:** BigQuery export is enabled in the user's Firebase project. Daily export is recommended; streaming export is paid and lacks attribution fields.
- **Read path:** With the BigQuery **Storage Read API** (Arrow), `events_YYYYMMDD` is written directly to Parquet. Reads of up to 300 TiB per month are free. Column selection and simple row filters are supported.
  - Network egress cost is unclear (SP-05).
  - Fallback path: Parquet to the user's GCS bucket through an extract job (no processing fee), then download. GCS egress is free for the first 100 GB/month (North America), then ~$0.12/GiB.
- **Restatement:** Late events are added to the daily table for up to 3 days. That is why D-1…D-3 are re-pulled.
- **Warnings** (panel and `meta.caveats`):
  - In the sandbox, tables are deleted after 60 days. If MIA does not pull daily, data is lost.
  - On a standard property, the daily export limit is 1M events/day. If it is exceeded, the export stops and past days are not reprocessed.
  - Making the table in BigQuery short-lived (e.g. a 7-day table expiration) keeps the cost at ~0. The panel recommends this but does not do it on the user's behalf.
- **Schema:** The GA4 BigQuery schema goes into the raw layer as is; it is normalized into `core.firebase_events` (params and user_properties as MAP).

### 10.10 C-08 Google Ads

- **Version:** v26.1 (2026-10-28). Version pin T-08.
- **Credential:**
  - The developer token was removed on 2026-09-09; it is ignored even if sent. It will be rejected entirely in a future version; MIA does not send it.
  - The access level comes from the Google Cloud project that issues the OAuth credential:
    - Test: test accounts only.
    - Explorer: ~2,880 operations/day on production accounts; automatic approval in most cases.
    - Basic: 15,000 operations/day; brand verification required.
    - Standard: unlimited; manual review.
  - For a single user, Explorer + `SearchStream` is enough (each request is one operation; pages are not counted). The panel guide explains this.
  - **Known behavior:** If the OAuth consent screen is in "Testing" status, the refresh token expires in 7 days. The setup guide makes the "In production" status (with the unverified app warning) a mandatory step; when the connection test sees `invalid_grant`, it shows this as the first likely cause.
- **Reading:**
  - Campaign filter: `advertising_channel_type = MULTI_CHANNEL` and the subtypes `APP_CAMPAIGN`, `APP_CAMPAIGN_FOR_ENGAGEMENT`, `APP_CAMPAIGN_FOR_PRE_REGISTRATION`.
  - Resources: `campaign`, `ad_group`, `ad_group_ad_asset_view` (asset level), `app_top_combination_view`.
  - Conversions with the `segments.conversion_action` breakdown. Country: `segments.geo_target_country`. Lag: `segments.conversion_lag_bucket`. iOS: `metrics.sk_ad_network_installs`, `segments.sk_ad_network_fine_conversion_value`.
- **History:** Daily, weekly and hourly segments 37 months; monthly and above 11 years.
- **Restatement and attribution window:** 3 days for publication delay; the attribution maturity window is derived from the `click_through_lookback_window_days` value of the user's conversion actions (up to 90 days). In addition, a monthly deep reconciliation.
- **Change history:** `change_event` (last 30 days; delayed by a few minutes; Editor changes out of scope) → `core.ad_change_events`, daily pull (V-06).
- **Write (§12.2):**
  - Campaign, ad group and ad status.
  - Campaign budget (budgets cannot be shared in App campaigns).
  - tCPA/tROAS **value** (the strategy type cannot be changed: in an App campaign, `bidding_strategy_goal_type` is fixed at creation, and portfolio strategies are not allowed).
  - Location targeting (add/remove `CampaignCriterion`).
  - Ad group pausing in App campaigns (SP-09).
  - Legacy App campaigns are managed only through the UI; MIA rejects the write action.
- **Quotas:** A mutate request counts as its number of operations; at most 10,000 per request. Response limit 64 MB.

### 10.11 C-09 Meta Ads

- **Version:** Graph/Marketing API v26.0 (2026-07-29). Versions live ~12-13 months. Version pin T-08; migration is a maintenance task outside the P phases (R-01).
- **Credential:**
  - A system user token in the user's own Business Manager.
  - For the user's own ad accounts only, `ads_read` / `ads_management` Standard access is enough; **no App Review is needed**.
  - The default "Limited Access" tier has strict rate limits. "Full Access" requires App Review, 500+ calls in 15 days and an error rate below 15%. Whether the Limited tier is sufficient is measured with SP-02.
  - 1 system user + 1 admin system user in the Limited tier.
- **Insights:**
  - Account, campaign, set and ad level. Async job: POST → `report_run_id` → poll until "Job Completed" (the job can take up to 1 hour, the ID is valid for 30 days).
  - Breakdowns: `country` (can be combined with `action_type`), `skan_conversion_id`/`skan_campaign_id` for SKAN.
  - Attribution windows: `1d_click`, `7d_click`, `28d_click`, `1d_ev`, `1d_view`. `7d_view` and `28d_view` were removed on 2026-01-12.
  - Data is in the account's time zone. It refreshes every 15 minutes and **does not change after 28 days** → restatement window 28 days.
  - If a breakdown is used with a start date older than 13 months, reach/frequency is dropped. At most 37 months back.
- **Entities:** Campaign, set and ad fields (status, budget, bid, targeting summary, `promoted_object`) are read daily and after every write action → `hist.ad_entity_changes`.
- **Rate limit (Business Use Case):**
  - Hourly `ads_management` score per ad account = (300 on Limited / 100,000 on Full) + 40 × active ads. A read costs 1 point, a write 3 points.
  - **A set's budget can change at most 4 times per hour** (error 613/1487632); the action engine enforces this itself.
  - For Insights, the `X-FB-Ads-Insights-Throttle` header is monitored.
- **Write (§12.2):**
  - Status.
  - `daily_budget`: on the campaign if Advantage campaign budget is on, otherwise on the set.
  - `bid_strategy` + `bid_amount` / `roas_average_floor`. In iOS 14.5 campaigns, these limits must run for at least 3 days.
  - Set `targeting.geo_locations`. Whether the entire targeting object changes is verified in SP-02; MIA always reads the entire object and writes it back with only the country field changed.
- **Advantage+ fact (verified on 2026-10-30):** Starting with v25.0 (in all versions after 2026-05-19), Meta closed **creation and updates** of legacy Advantage+ Shopping/App campaigns (ASC/AAC) through the Marketing API; those with ECBC can be edited until v26.0, and the rest are stopped in v26.0. In Advantage+ app campaigns with the new structure, budget, audience and placement are automatic.
  - Read: `core.ad_campaigns`/`core.ad_sets` carry these fields: `smart_promotion_type`, `advantage_state`, budget level, targeting mode.
  - Write: `actions_capabilities` reports, for each campaign type, which actions are possible through the API, based on the SP-02 results. If the API rejects an action, it falls back to `manual_required` (§12.1).
  - In the Advantage+ structure, country targeting and set-level bidding may not always be possible; MIA reads the entire targeting object and writes it with only the country field changed, and rejects the action if it is not supported.
- **Insights quota and historical data:** The Limited tier also has an hourly Insights quota (600 + 400 × active ads) and an app-level Insights limit (error 4, subcodes 1504022/1504039). Backfill is split into day and campaign chunks; on a "request less data" error, the chunk is made smaller. Metric sets are separated by retention period (totals 37 months; unique counts and hourly breakdowns 13 months; frequency 6 months). First the last 30 days, then backward.
- **Meta Install Referrer:** MIA does not resolve this in the app (no SDK). If the app resolves it and writes the values as a RevenueCat attribute or a Firebase user property, those values are carried into `link.attribution_claims` as `meta_install_referrer`.

### 10.12 C-10 Apple Ads

- **Version: Apple Ads Platform API 1.0** (`https://api.ads.apple.com/v1/`). Released in August 2026. It replaces Campaign Management API v5; **v5 shuts down on 2027-01-26. MIA uses only the Platform API (D-14).**
- **Credential:**
  - OAuth2 client credentials. The user generates an ES256 (prime256v1) key pair and uploads the public key to Account Settings > API.
  - The client secret is a JWT: `aud = https://appleid.apple.com`, lifetime shorter than 180 days. MIA renews it and shows it in the panel when it nears expiry.
  - Token: `appleid.apple.com/auth/oauth2/token`, `scope=searchadsorg`, valid for 1 hour.
  - `X-AP-Context: adAccountId=…` header on every request.
  - Roles: "API Account Read Only" or "Limited Access: API Read Only" for reading; "API Read & Write" for writing. There is no App Review.
- **Reports:** `POST /v1/reports/apps/{campaigns|adgroups|ads|keywords|searchterms}/query`
  - Daily: 90 days per request. Hourly: 7-day range, within the last 365 days; not available at the ad and search term level.
  - `groupBy`: `countryOrRegion`, `deviceClass`, `ageRange`, `gender`, `adminArea`, `locality`. 5,000 rows per page.
  - Search terms arrive only in the organization time zone (ORTZ).
- **Search term popularity:** The Platform API's search term popularity and ranking endpoint by country and type → `core.asa_search_term_popularity` (weekly/monthly; retention per the schema). For keyword discovery (Q-05).
- **Change history:** Audit/change history endpoints (6 months) → `core.ad_change_events` (V-06).
- **Impression share:** `POST /v1/insights/apps/impression-share/query`. Synchronous; daily 30 days or weekly 4 weeks, UTC. Low/high share, `rank`, `searchPopularity1to5`.
- **Rate limit:** No number is published. `RateLimit-*` headers and `Retry-After` on 429.
- **Write (§12.2):**
  - `PUT /v1/campaigns/{id}`: `status`, `dailyBudget`, `targeting.countryOrRegion`.
  - `PUT /v1/adgroups/{id}`: `status`, `bidStrategy` (`MANUAL_CPT` + `bid`). With `MAX_CONVERSIONS`, keyword bids are ignored; MIA warns about this during validation.
  - Keyword: add, status, bid. Negative keyword: `/v1/negative-keywords`.
- **AdServices:** The app sends the token to Apple through RevenueCat. The returned fields (`campaignId`, `adGroupId`, `keywordId`, `adId`, `countryOrRegion`, `conversionType`, `claimType`…) reach MIA as RevenueCat attributes (C-01).

### 10.13 C-11 TikTok Ads

- **Version:** API for Business v1.3 (`business-api.tiktok.com/open_api/v1.3/`).
- **Important constraint (R-03):** TikTok does not accept individual developers. A verified company-domain email address and a company website are required. Each MIA user opens their own developer app; review takes 2-3 business days. The panel states this clearly on the source card. SP-11 for BubiApps.
- **Credential:** Advertiser authorization → `auth_code` (1 hour, single-use) → permanent access token (does not expire; the advertiser can revoke it).
- **Report:** `GET /report/integrated/get/`
  - `data_level`: AUCTION_CAMPAIGN, AUCTION_ADGROUP, AUCTION_AD.
  - 30 days per request with `stat_time_day`; a `country_code` dimension is available. At most 1,000 rows per page. Async task endpoint for large jobs.
  - Real-time data is restated the next day; some metrics lag by ~16 hours. Publication restatement: 2 days; for attribution maturity, a separate, longer window for engagement-dated reports (SP-11) and a monthly deep reconciliation.
- **Rate limit:** Per app, Basic 10 QPS / 600 QPM / 864,000 QPD. Error 40100: a 5-minute wait at the per-minute limit, a wait until 00:00 UTC at the daily limit.
- **Write (§12.2):**
  - Status: `/campaign|adgroup|ad/status/update/`.
  - Budget: `/campaign/update/` and `/adgroup/budget/update/`. If CBO is on, the set budget cannot be changed.
  - Bid: `/adgroup/update/` → `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` (0.01-10).
  - Location: `location_ids` (at most 3,000).

### 10.14 C-12 AdMob

- **Credential:** OAuth2 only. Service accounts are not supported (officially: SP-13). Scopes `admob.readonly` and `admob.report`. If the OAuth client is in "Testing" mode, the refresh token can expire in 7 days; the guide recommends the "In production" publishing status.
- **Reports:**
  - `networkReport:generate`: dimensions DATE, APP, AD_UNIT, AD_TYPE, COUNTRY, FORMAT, PLATFORM, APP_VERSION_NAME…; metrics ESTIMATED_EARNINGS (micros), IMPRESSIONS, IMPRESSION_RPM, CLICKS, AD_REQUESTS, MATCHED_REQUESTS.
  - `mediationReport:generate`: additional dimensions AD_SOURCE, AD_SOURCE_INSTANCE, MEDIATION_GROUP.
  - 100,000 rows per request, streamed response. Time zone America/Los_Angeles.
- **Restatement:** Estimated earnings are finalized later → 30-day window. Quota and backfill depth: SP-13.
- **Capability limit:** AdMob reports have no user, campaign or install cohort dimension; ad revenue by campaign **does not come from this source** (`meta.capabilities`). In deep mode, Firebase `ad_impression` events (impression-level revenue) or MAX user-level data and MMP ad revenue streams can fill this gap.

### 10.15 C-13 AppLovin MAX

- **Revenue Reporting API:** `GET https://r.applovin.com/maxReport?api_key=…`
  - Columns: `day`, `hour`, `application`, `package_name`, `platform`, `country`, `ad_format`, `network`, `max_ad_unit_id`, `impressions`, `estimated_revenue`, `ecpm`…
  - Dates must be **within a 45-day window**; hourly data 30 days. UTC.
- **User-Level Ad Revenue API:** `GET https://r.applovin.com/max/userAdRevenueReport` → CSV link.
  - Columns: ad unit, IDFA/GAID, IDFV, User Id, impressions, revenue (USD).
  - Ready the next day at 08:00 UTC, retained for **45 days**.
  - Default `aggregated=true` (one row per user); impression level is optional (volume).
- **Strategy (V-06):** Pulled every day after ~09:00 UTC; a missed day is filled in before the 45 days run out. `ecpm` is the source's own value (`vendor_reported`).

### 10.16 C-14 AppsFlyer

- **Credential:** V2 bearer token. Tokens created before 2026-03-10 were revoked; the guide asks for a new token.
- **Plan fact:** The free "Zero" plan **does not measure attribution** (only clicks and impressions). Raw Pull API data is accessible only if the package includes it. MIA detects the plan with a test call and enables only the accessible streams.
- **Aggregate Pull API:** geo-by-date, partners-by-date, daily. If the range is 3 days or more, 24 calls per day per app. 25 months of history. Cost data only for UA.
- **Raw Pull API:** `installs_report/v5`, in-app events, organic, uninstalls, ad revenue. CSV, at most 1M rows; if the result equals the limit, it is split into hour chunks. Per app per day, 24 calls for installs and 12 for events. Installs can be retrieved for 60 of the last 90 days, events for 31 (V-06).
- **Restatement:** Aggregate 14 days; raw D-1 + one day of overlap.

### 10.17 C-15 Adjust

- **Report Service API:** `GET https://automate.adjust.com/reports-service/report`, Parquet output.
  - Dimensions: app, partner, network, campaign, country, os…
  - `cohort_maturity` is given explicitly, `attribution_source` first/dynamic.
  - 50 requests/s per IP.
- **Raw data:** There is no Pull API. If the user points Adjust's cloud upload to their own S3/GCS bucket, MIA ingests the hourly CSVs.
- **Restatement:** 14 days. Plan and backfill depth: SP-15.

### 10.18 C-16 Tenjin

- **Reporting Metrics API:** The token is created with the "Reporting Metrics API" permission. Tables: `app_report`, `campaign_report`, `ad_revenue_report`, `sk_ad_network_report`, `campaign_cohort_report`, `campaign_country_report`, `ad_placement_report`.
  - Endpoint details: SP-15. API access on the free plan is unclear.
  - Restatement: 7 days, cohort tables 37 days.
- **DataVault (paid SQL access):** Deferred connector.
- **Note:** Cohort tables are Tenjin's own computation (`vendor_computed`).

### 10.19 C-17 ECB exchange rates

- **Source:** European Central Bank daily reference rates (XML/CSV). No credential required.
- **Scope:** ~30 currencies against EUR; since 1999. Published daily at ~16:00 CET.
- **Usage:** `core.fx_rates`. Cross-rate calculation belongs to the agent (U-01). The catalog example shows only the join key.
- **Note:** Adding a source for currencies that ECB does not cover is a deferred decision.

---

## 11. MCP server

### 11.1 Protocol and connection

- **Spec:** MCP 2026-07-28 (stateless; `server/discover` mandatory) + 2025-11-25 backward compatibility. Python SDK `mcp` 2.x, with the `MCPServer` class (the old `FastMCP` name was removed in v2).
- **Local bridge:** `mia mcp-stdio` (P3): a small stdio bridge for clients that support only stdio and for Claude Desktop; it connects to the local HTTP endpoint with the same bearer token; later a `.mcpb` package. This way Claude Desktop uses MIA over `127.0.0.1` without exposing MIA to the internet. Exposing it to the internet is needed only for claude.ai web and ChatGPT, and it is optional.
- **Transport:** Streamable HTTP only, `/mcp`. The old HTTP+SSE transport is not supported. It is mounted into FastAPI with `mcp.streamable_http_app()`. `session_manager.run()` runs inside the lifespan.
- **Statelessness and handles:** State between calls is carried only through explicit IDs: `proposal_id`, `query_id` (pages of a large result), `report_run_id`. This matches the stateless spec exactly.
- **List order:** `tools/list` is deterministically ordered, and cache hints (`ttlMs`) are provided.

### 11.2 Authentication

| Path | For whom | Details |
|---|---|---|
| **Bearer token** (default, v1 P3) | Claude Code, Cursor, Codex CLI, Gemini CLI | Tokens are created and revoked in the panel. Scopes: `read` (read tools) and `propose` (proposals and sync requests). Project restriction: "all projects" (default; includes portfolio scope) or selected projects. Only the token's hash is stored. The panel generates a ready-to-use configuration line for each client (e.g. `claude mcp add --transport http mia https://…/mcp --header "Authorization: Bearer …"`). |
| **OAuth 2.1** (P10) | claude.ai / Claude Desktop custom connectors, ChatGPT developer mode | MIA ships its own small authorization server: RFC 9728 protected resource metadata, `401 + WWW-Authenticate`, PKCE, RFC 8707 resource indicator, RFC 9207 `iss`. Client registration: Client ID Metadata Documents (CIMD) + pre-registration. DCR is deprecated in the spec; it can optionally be enabled for compatibility. Consent screen = panel login (single user). Requires a public HTTPS URL (§7.5). |

**Rule (S-03):** The MCP endpoint is never exposed without authentication, in any configuration. This includes local installations.

### 11.3 Server instructions (`instructions`)

The instruction text in the `server/discover` response lives in the `mia/mcp/instructions.md` file (English, ≤ 2,500 tokens). Content headings:

1. **What MIA is and is not:** A data layer; it does not compute metrics; all computation is done by you (the agent).
2. **How to start:** Find the project the user mentions with `project_resolve` (if you are not sure, show the options with `projects_list` and ask) → `project_overview` → `catalog_list` → `catalog_describe` → `sql_query`. Pass `project` in every call. If you need to compare multiple projects, request `scope: "portfolio"` and tell the user.
3. **Provenance discipline:** In your answer, state the tables you used, the last pull time and the `meta.caveats` warnings.
4. **Time and money:** `source_date`/`source_tz` differences; currencies may be mixed, convert them yourself with `core.fx_rates`.
5. **Restatement and maturity:** The last N days can change at the source (`meta.streams.restatement_days`). Revenue of new cohorts has not accumulated yet; state this explicitly when you draw conclusions.
6. **Attribution and capabilities:** `link.attribution_claims` can contain multiple claims for one user; MIA does not arbitrate. Before you answer a question, check `meta.capabilities`: which question type (aggregate / per user / none) can be answered with which source. If the data does not support a question, say so explicitly; do not present an observation as causation.
7. **Matching problems:** If identity or attribution matching is weak, show the reason in the data, inspect the app's connected repo (`repo_*`), research the relevant platform's **current official documentation**, and give the user current, actionable instructions to fix their setup. MIA has no fixed recipe document.
8. **Writes:** First read the current state with `live_entity_get`. Respect the `actions_capabilities` limits. Attach the rationale and evidence queries with `actions_propose`. Approval is given only by a human, in the panel; do not ask for approval, do not simulate approval.
9. **Code:** For a funnel or paywall question, inspect the code of the relevant screen with `repo_search`/`repo_read`; give file and line references.
10. **Limits:** Query timeout, row limit, GA4 quota; for large results, do the aggregation or filtering in SQL.

The instruction text contains no rule tables, no threshold values and no fixed decision sentences of the "turn it off in this case" type (§3.3). `instructions:lint` checks this with a list of forbidden patterns.

### 11.4 Query sandbox (S-02)

- **Where it runs:** The query worker process, on the published generation (§7.3). Only the `raw`, `core`, `hist`, `link` and `meta` schemas exist. `state.sqlite` is never ATTACHed.
- **DuckDB settings** (applied once when the worker instance is opened, then `lock_configuration = true`):
  - `enable_external_access = false`, `allowed_directories` = the lake root only
  - `autoinstall_known_extensions = false`, `autoload_known_extensions = false`, `allow_community_extensions = false`
  - `memory_limit`, `threads` (§17), `max_temp_directory_size`, `max_execution_time` (query timeout)
- **Project scope (U-09):** A filtered view alone is not a security boundary (catalog-qualified names, table functions, statistics). Therefore:
  - **Permission-aware SQL compiler:** The query is parsed (sqlglot, DuckDB dialect). Each relation and function is resolved against the allowlist. The agent can use only project-scoped logical names (`core.ad_campaigns` etc.); the compiler rewrites them into physical expressions filtered by `project_id = <project>`. Catalog-qualified names, `information_schema`/`duckdb_*` system views, dynamic SQL and functions outside the allowlist are rejected.
  - **Mixed pulls:** Account-level pulls (`raw`) that contain multiple projects are filtered **at row level** in project scope; raw streams that cannot be filtered are not visible in project scope (only in the portfolio).
  - **Cache and handles:** `query_id` and cached results are bound to the token + project + permission version; they cannot be opened with another token or project.
  - **Out-of-scope surfaces:** `catalog_describe` sample rows, `meta.*`, MCP resources, proposal evidence and error messages also pass through the project filter.
  - `scope: "portfolio"` is possible only with a token that has portfolio permission.
- **SQL pre-check:** Single-statement check with the parser. Only `SELECT`/`WITH`/`DESCRIBE`/`SUMMARIZE`/`EXPLAIN` are allowed. `COPY`, `ATTACH`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`, `CREATE`, `INSERT`, `UPDATE`, `DELETE`, `EXPORT`, `CALL` are forbidden. File reading functions (`read_*`, `glob`) are rejected.
- **Limits:**
  - Timeout: default 30 s, maximum 120 s (`max_execution_time`; `interrupt()` as a fallback).
  - **Token budget** (clients truncate large output; the Claude Code default is 25,000 tokens): the row count is adjusted so that the response fits in ~8,000 tokens by default and in ~20,000 tokens at most; the remainder is paginated by tokens with `query_id`, and a "filter/aggregate in SQL" warning is returned.
  - A short form of the provenance information is **at the start of the response**; truncation does not drop it.
  - The result is returned as text, as a compact table (CSV-like); a full text copy of the JSON is not repeated. For clients that support `structuredContent`, a structured result is also provided.
- **Provenance footer:** Each result adds the tables it touches (from plan analysis), the `meta.streams` freshness of those tables and the related `meta.caveats` records (U-03).
- **Evidence:** In the `sandbox:test` gate, more than 40 malicious queries (file reads, extension loading, multiple statements, infinite-loop CTE, memory blowup) must be rejected.

### 11.5 Tools

All data tools (except `catalog_*`) take a mandatory `project` field; its value is a project ID or (if permitted) `"portfolio"`. All tools have an `inputSchema` and an `outputSchema`. Structured content (`structuredContent`) and the text form of the same JSON are returned together. Annotations reflect actual behavior. ChatGPT treats a tool without `readOnlyHint` as a write; this hint is mandatory on read tools.

| Tool | Scope | Annotations | What it does |
|---|---|---|---|
| `mia_overview` | read | readOnly | Setup summary (portfolio): apps, connected sources, stream freshness, error and token expiry warnings, pending proposal count, MIA version |
| `projects_list` | read | readOnly | Projects: name, aliases, apps, connected source summary |
| `project_resolve` | read | readOnly | Finds the project from free text ("twitter video download" → Twitter Video Downloader). Fuzzy matching on name, alias, bundle/package name and repo name; if ambiguous, returns candidates and confidence information; it does not guess |
| `project_overview` | read | readOnly | The project's apps, bound sources and their freshness, campaign counts, repos, pending proposals, warnings |
| `catalog_list` | read | readOnly | List of tables and views: layer, description, grain, sources, freshness (filterable) |
| `catalog_describe` | read | readOnly | Columns (type, description, unit, source field), keys, example joins, warnings, sample rows |
| `sql_query` | read | readOnly | SQL in the sandbox; `params`, `max_rows`, `as_of`; result + provenance + `query_id` |
| `sql_page` | read | readOnly | Next page by `query_id` |
| `sync_status` | read | readOnly | Per source or stream: last pulls, cursors, errors, gaps, backfill progress |
| `entity_history` | read | readOnly | Field change history of an ad entity (`hist.ad_entity_changes`) |
| `live_entity_get` | read | readOnly, openWorld | Current entity state from the source API: campaign, ad set, ad, keyword. The result is also written to `hist`. |
| `source_query_ga4` | read | readOnly, openWorld | Runs a GA4 runReport or runFunnelReport definition (quota-budgeted); the result is written to `core.ga4_report_rows`; optionally added to the schedule |
| `repo_list` | read | readOnly | Repos connected to the project, last sync, default branch |
| `repo_tree` | read | readOnly | Directory tree (path-filtered, depth-limited) |
| `repo_search` | read | readOnly | ripgrep: regex, glob, context lines; limited results |
| `repo_read` | read | readOnly | File read (line range; size limit; binary files rejected) |
| `repo_log` | read | readOnly | Commit history (path-filtered). Example: "when did the paywall change" |
| `actions_capabilities` | read | readOnly | Platform × action type: whether it is enabled, guardrails, platform constraints (Meta 4 budget changes per hour, App campaign strategy lock…) |
| `actions_list` / `actions_get` | read | readOnly | Proposals and their statuses, execution results, audit log |
| `sync_request` | propose | idempotent | Priority re-pull for a stream or window (internal to MIA; does not write to the ad account) |
| `actions_propose` | propose | destructive: false (no effect without approval), openWorld | Records one or more write actions as a proposal. Returns: `proposal_id`, validation result, before/after diff, guardrail checks, panel link |
| `actions_cancel` | propose | idempotent | Cancels a pending proposal |

**Deliberately absent tool:** `actions_approve` / `actions_execute`. Approval is given only in the panel (U-02).

### 11.6 Prompts and resources

- **Resources:**
  - `mia://catalog` (catalog summary, Markdown)
  - `mia://caveats` (all source caveats)
  - `mia://projects/{project_id}` (project card: apps, IDs, bound sources, repos)
- **Prompts (optional starter templates; D-11):** `growth_review`, `adset_triage`, `funnel_investigation`, `country_expansion`, `keyword_opportunities`, `attribution_health`. Each prompt gives the agent a **method**: which tables to look at, which warnings to check, when to do code review, reading the live state before creating a proposal. **They contain no formulas, thresholds or ready-made decisions** (§3.3). `instructions:lint` checks these too.

### 11.7 Audit and observability

- Each MCP call is written to `state.sqlite` → the `mcp_calls` table: time, token ID, tool, argument summary (including the full SQL text), duration, row count, error. No field contains secrets.
- Recent calls are visible in the "MCP" tab of the panel. The user can watch what the agent asks.

---

## 12. Write actions and approval engine

### 12.1 Flow

```
Agent: actions_propose (project = P, idempotency_key)
  → MIA: is the entity bound to project P? If not → reject (U-09)
  → MIA: reads the live state (live_get)
  → platform constraint validation + guardrails
  → proposal record: status = pending_approval
      (payload, before/after diff, rationale, evidence queries and result snapshot, inverse action)
Panel: the user reviews → approval or rejection per action
  (the proposal rationale is shown as PLAIN TEXT, BELOW the before/after diff read from the platform; S-08)
  (re-authentication with password or TOTP for high-risk actions)
  → the approval is consumed as single-use; the payload digest is bound to the approval
  → MIA: guardrails, the write master switch and the project binding are checked AGAIN;
         the account limit is RESERVED, including pending and unknown-outcome actions
  → MIA: reads the live state AGAIN (only the fields the action touches + status)
      → if it changed since the proposal time → status = stale (not executed)
  → a durable dispatch intent is written → per-entity lock (no concurrent actions on the same entity)
  → execution (connector.apply; with an idempotency key if the provider supports it)
      → response lost / timeout / crash → status = unknown → RECONCILIATION (live read);
        NO retry until the outcome is clear
  → read-back (read_back) → comparison with the expected value → status = applied | failed | partially_applied (per-action outcome)
  → hist.ad_entity_changes (observed_by = mia_action:<id>) + audit log
  → targeted re-pull for the related streams
```

- **Proposal lifetime:** 24 hours by default; then `expired`.
- **Batch proposal:** The agent can propose multiple actions in one "plan". In the panel, each action is approved or rejected separately. "Approve all" can be used only for actions that stay below the guardrails and do not require re-authentication, for at most 10 actions, and only after the list has been expanded and seen; it creates a separate approval record for each action.
- **State machine:** `pending_approval → approved → dispatching → applied | failed | partially_applied | unknown → reconciled_* | stale | expired | rejected | manual_required`. No new action is sent to the same entity until an action in the `unknown` state has been reconciled.
- **Manual application fallback (`manual_required`):** If the platform API rejects the action (e.g. legacy Advantage+ campaigns for which Meta disabled updates through the API, §10.11), the proposal turns into an "apply manually in the platform UI" step: the panel shows the change and a direct link, the user applies it, and MIA verifies it by reading back and writes it to the audit log.
- **Undo:** An inverse action (`inverse()`) is stored for each applied action. "Undo" in the panel creates a new proposal, which goes through the same approval flow.

### 12.2 v1 action catalog

| Action | Google Ads | Meta | Apple Ads | TikTok |
|---|---|---|---|---|
| `set_status` (pause/start) | Campaign, ad group (App: SP-09), ad | Campaign, ad set, ad | Campaign, ad group, keyword | Campaign, ad set, ad |
| `set_daily_budget` | Campaign budget | Campaign (Advantage budget) or ad set | Campaign `dailyBudget` | Campaign or ad set (depending on CBO) |
| `set_bid_target` | tCPA/tROAS value (the strategy type does not change) | `bid_amount`, `roas_average_floor` (within the existing strategy type) | Ad group `bid` (MANUAL_CPT), keyword `bid` | `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` |
| `keywords_add` / `negative_keywords_add` / keyword status and bid | — | — | ✓ | — |
| `targeting_countries` (add/remove) | Campaign location criterion | Ad set `geo_locations.countries` | Campaign `countryOrRegion` | Ad set `location_ids` |

Every action outside this table is rejected: campaign creation, creatives, strategy type changes, audiences.

### 12.3 Guardrails (S-05)

The user sets them in the panel; the defaults are on the safe side. Guardrails are safety rules, not business metrics; they do not conflict with U-01.

| Limit | Default |
|---|---|
| Write master switch (kill switch) | **Off.** The user enables it explicitly. |
| Enablement per platform and per action type | All off; enabled one by one |
| Budget increase in a single action | At most 30% |
| Budget decrease in a single action | At most 50% |
| Absolute daily budget ceiling per entity | No budget increase can be proposed until the user enters it |
| Total daily budget increase per account | Defined by the user |
| Bid and target change | At most 25% in a single action |
| Adding countries | At most 5 countries in a single action |
| Adding keywords | At most 50 in a single action |
| Number of actions applied per day | 50 |
| Starting a paused entity | Counts as a budget increase: the daily budget of the started entity is included in the account's daily increase limit |
| Actions that require re-authentication | Budget increase, adding countries, starting a paused campaign |
| Budget semantics | The panel states the platform's budget semantics explicitly (e.g. "average daily budget" on Google; daily spend can reach 2 times this amount). Every proposal states that undo does not bring back money already spent or the learning state. |
| Platform constraints (fixed) | Meta: at most 4 budget changes per ad set per hour; Google App: strategy type lock; TikTok CBO constraint; Apple Ads `MAX_CONVERSIONS` warning |

### 12.4 Security properties

- **Executor isolation:** `mia/actions/executor.py` can be called only by `ApprovalService.execute(approval_id)`. The approval record carries the ID of the panel session and an HMAC signature of the approval time. The `writes:guard` gate statically forbids any other caller.
- **Write credential separation** (D-13): A write-scoped credential is not requested or stored until the user completes the "enable writes" step.
- **Staleness protection:** After approval, if the fields the action touches or the status differ from those at proposal time, the action is not executed. Unrelated fields changed by platform automation do not count as staleness.
- **Recovery tests:** Crash scenarios before dispatch, and after remote application but before local acknowledgement, are proven in the `writes:recovery` test; the same action cannot be applied twice.
- **Audit:** Every proposal and outcome is kept as an immutable record. It cannot be deleted; it is only archived according to the retention period.

---

## 13. GitHub integration

- **Connection:** Fine-grained PAT (Contents: read, Metadata: read). It is scoped to a single owner or organization; multiple tokens can be added for multiple organizations. The expiry date is shown in the panel.
- **GitHub App** (for longer-lived and multi-organization use): Deferred decision.
- **Project → repo binding:** Multiple repos can be connected to one project (app, backend, shared package). For a monorepo, subpaths (`paths`) are defined.
- **Sync:** A shallow copy is taken under `/data/repos` with `git clone --depth 1 --filter=blob:none`. Hourly `fetch`, or immediately with `sync_request`. For `repo_log`, the history depth can optionally be increased (default 500 commits).
- **Read tools:** §11.5. Search is done with ripgrep; the GitHub code search API is not used (10 requests per minute, default branch only, 384 KB file limit).
- **Security (S-04):**
  - Only registered repos are read. Paths are normalized, and `..`/symlink escapes are blocked.
  - A read deny list is applied to `.env`, key and certificate files (the user can extend it).
  - Code is not sent anywhere outside MCP.
  - MIA **does not write** to the repo: it does not create commits, PRs or issues. Proposing code changes is the agent's own job.

---

## 14. Panel

### 14.1 Principles

- The panel is a **setup and control** surface; it is not an analysis surface. It has no business metric charts (U-01). It has only operational visuals: freshness, row counts, storage, quota.
- Single user. The session cookie is `HttpOnly`, `Secure` (on HTTPS), `SameSite=Strict`. Optional TOTP.
- Accessible (WCAG 2.2 AA), usable with the keyboard, light/dark theme.

### 14.2 Setup wizard (first launch)

1. **Welcome:** What MIA does and does not do, in 3 points.
2. **Admin password** (+ optional TOTP).
3. **Master key:** Generated on first launch if `/run/secrets/mia_master_key` does not exist. A "Back up this key; if you lose it, you will have to re-enter your credentials" warning and a one-time download.
4. **Mode selection:** "Try with demo data" or "Connect a source".
5. **First project:** Name and aliases → apps (iOS/Android).
6. **The project's sources:** In category order: revenue → store → ads → analytics → ad revenue → MMP. For a project-level source, a key is entered; for an account-level source, a connection is created (or an existing connection is selected) and the part that belongs to this project is marked. Each card: a step-by-step guide to the official console (credential setup only; not an attribution recipe), form, test, discovery.
7. **GitHub:** Connect the project's repo (can be skipped).
   Later projects are added from the Projects page with the same flow; account-level connections are not asked for again.
8. **Connect your agent:** Create a token; copyable commands for Claude Code, Cursor, Codex and Gemini CLI. Public URL and OAuth guide for claude.ai and ChatGPT.
9. **Done:** "Ask your agent: *What's connected in MIA and how fresh is the data?*"

### 14.3 Information architecture

| Section | Content |
|---|---|
| **Projects** (home page) | Project cards: apps, source statuses (green/yellow/red), pending approvals. Project page tabs: **Sources** (the project's sources and bindings), **Apps**, **Campaigns** (bound campaigns), **Repos**, **Actions** (the project's proposals), **Data** (project-scoped catalog and SQL console) |
| **Connections** | Account-level connections and the projects they are bound to; credentials (hidden, "change" only); streams (on/off, schedule, restatement window information); backfill progress; recent errors; token expiry dates |
| **Unassigned** | Campaigns, store apps and ad units that could not be bound to any project; one-click binding to a project |
| **Data** | Catalog browser, table preview, column dictionary, freshness, `meta.gaps`; read-only SQL console (the same sandbox as MCP) |
| **Actions** (all projects) | Pending proposals with project labels (rationale, evidence, before/after diff, guardrail results, approve/reject), history, undo, guardrail settings, write master switch |
| **MCP** | Endpoint, tokens (create, revoke, scope), client configuration snippets, OAuth settings, recent calls |
| **Settings** | Public URL, backups, retention, security (password, TOTP, key rotation), update check (off by default), logs, "about" |

---

## 15. Security

### 15.1 Threat model (summary)

| Threat | Mitigation |
|---|---|
| The agent or a prompt injection making unauthorized ad changes | U-02: no approval tool in MCP; panel approval, staleness protection, guardrails |
| The agent accessing the file system or secrets through SQL | S-02 sandbox; `state.sqlite` kept separate; external access disabled |
| Prompt injection through malicious text in source data (reviews, campaign names) | Marked as data; a separate "untrusted data" field in tool outputs; a warning in the instructions |
| Credential leakage (logs, backups, MCP) | S-01 envelope encryption, redaction, U-08 |
| The MCP endpoint being exposed to the internet without authentication | S-03 |
| Secrets being read through a repo | S-04 read deny list |
| Panel session hijacking | S-06 |
| Malicious update or dependency | Signed image (cosign), SBOM, locked dependencies, Dependabot (alerts only) |

### 15.2 Security invariants

| # | Invariant | Enforcement |
|---|---|---|
| S-01 | All credentials are stored in `state.sqlite` with envelope encryption (a data key per record, AES-256-GCM, wrapped with the master key; rotatable via `key_id`). The master key is in a file separate from the data (`0400`). Secrets are not logged and are not read back through MCP or the panel. | `secrets:test` (log redaction, API response scan) + gitleaks |
| S-02 | Agent SQL cannot be run through any path other than the §11.4 sandbox. | `sandbox:test` |
| S-03 | MCP and the panel always require authentication. The panel binds to `127.0.0.1` by default. | `verify:smoke` + configuration test |
| S-04 | Repo reads happen only on registered repos and with protection against path escapes; denied file patterns are not read. | `repo:test` |
| S-05 | Write actions do not count as "applied" until they have passed the guardrails, the staleness check and read-back. The write master switch is off by default. | `writes:guard` + scenario tests |
| S-06 | The panel password is stored with argon2id. Sessions are server-side, time-limited and revocable. Login attempts are rate-limited. CSRF protection is in place. | `panel:security` tests |
| S-07 | The container runs as a non-root user, with a read-only root file system (only `/data` and `/tmp` are writable) and with `no-new-privileges`. | Compose and image test |
| S-08 | Free text from source data (reviews, campaign names, event parameters) **and repo content** (code comments, README, file contents) is marked as "untrusted data" in tool output. The instructions warn the agent not to follow commands in these texts. In the panel, the proposal rationale appears as plain text, below the before/after diff read from the platform, and separately from it. | `mcp:conformance` (including the injection set with repo content) |
| S-10 | Personal and restricted data: each column has a `pii_class` and an `mcp_exposure` (`show` / consistent `hash` / `hide`) value. Defaults: advertising IDs (IDFA/GAID) and direct identifiers are `hash`; fields whose contract restricts onward sharing (e.g. Meta AMM row-level data) are `hide` until M-12 is resolved. There is a per-token table allowlist and a "turn off user-level tables" switch. The hash is consistent; the agent can do joins. | `isolation:test` + `secrets:test` extension |
| S-11 | All network paths are inventoried: connector HTTP, gRPC (BigQuery Storage), git subprocesses, OAuth/CIMD metadata fetches, signed report download URLs. Every redirect and every resolved address is validated; private and link-local addresses are blocked; credentials are not forwarded on a redirect to a different host. A separate, restricted fetcher is used for CIMD (SSRF). | `egress:test` + `ssrf:test` |
| S-09 | HTTPS is mandatory for remote access. The panel does not accept a public URL over HTTP. | Configuration validation |

### 15.3 Secrets and keys

- **Master key:** A 32-byte random value, `/run/secrets/mia_master_key` (Docker secret or bind mount, `0400`). An environment variable is accepted only if the user insists, and with a warning.
- **Rotation:** `mia rotate-key` rewraps all data keys with the new key. The old key is kept, if the user chooses, so that old backups can be opened.
- **DuckDB encryption (optional, D-12):** AES-256-GCM with `ATTACH … (ENCRYPTION_KEY …)` (file, WAL and temporary files). Parquet lake files are not encrypted by DuckDB; disk encryption (LUKS/FileVault) is recommended. Note: DuckDB encryption is not NIST-compliant yet.

---

## 16. Installation, operations, backup and upgrade

### 16.1 Deployment

- **Image:** `ghcr.io/bubiapps-ltd/mia:<semver>` (multi-arch: amd64, arm64). Target size < 400 MB. Cosign signature and SBOM.
- **Compose file** (`deploy/compose.yaml` in the repo):
  - `mia` service; volume `mia-data:/data`; secret `mia_master_key`; port `127.0.0.1:8790:8790`; `read_only: true`, `tmpfs: /tmp`, `user: 10001`, `security_opt: no-new-privileges`.
  - `public` profile: automatic HTTPS with Caddy (domain name from an environment variable).
- **One-command installation:** `curl -fsSL https://getmia.download/install.sh | sh`
  - It checks Docker, creates a `~/mia` folder, generates the master key, downloads the compose file, starts it and prints the panel address.
  - The script is short and readable; it lives in the repo. The installation docs link to it with a "read it first" note.
- **Minimum hardware:**
  - Without deep mode: 2 vCPU, 2 GB RAM, 10 GB disk.
  - With deep mode: 4 vCPU, 8 GB RAM, disk according to event volume (§8.9).
- **Supported environments:** Linux VPS, home server, macOS (Docker Desktop/OrbStack), Windows (WSL2). Coolify, Railway and Render templates are a deferred decision.

### 16.2 Backup and restore

- **Consistency boundary:** A backup is taken at a **published generation** boundary: the writer stops publishing new pulls behind a short barrier; `state.sqlite` (online backup API), that generation's DuckDB file and the lake manifest committed up to that generation are saved together; during the backup, the lake files in the manifest are pinned against deletion.
- **Automatic:** Daily local backup (`/data/backups`, retention count 7 by default). This local backup is "metadata recovery" (on the same disk). For **full recovery**, the lake must also be backed up: `mia backup` takes an incremental lake copy to another disk or to a remote target (the user's S3/B2/rsync target).
- **Manual:** `mia backup --out <file|target>`. Lake (Parquet) + `state.sqlite` + generation DuckDB + manual bindings and model version; the master key is **not included** (it is stored separately).
- **Restore:** `mia restore <file>` → integrity check → if DuckDB is missing or corrupt, rebuild from the lake (`mia rebuild-warehouse`).
- **Rule:** Raw data (the lake) is the source of truth; DuckDB can always be rebuilt (U-04, T-04).

### 16.3 Upgrade

- New image → version check at startup → automatic pre-upgrade backup (`state.sqlite` + DuckDB) → migrations → if warehouse models changed, rebuild of the affected tables (in the background; the old tables keep serving until the new ones are ready).
- If a migration fails, the pre-upgrade backup is restored and instructions for returning to the previous image version are logged.
- **Version policy:** SemVer. The raw lake format is versioned (`lake_format_version`); a converter is provided for major versions.

### 16.4 Diagnostics

`mia doctor` checks the following and produces a shareable report with secrets redacted: disk, memory, clock sync, master key access, DuckDB integrity, source statuses, open ports and bind address.

---

## 17. Performance and resource targets (NFR)

| Target | Value | Measurement |
|---|---|---|
| Container start → panel ready | < 10 s (empty), < 30 s (100 GB lake) | `verify:smoke` + perf test |
| Demo mode → first MCP answer | < 5 min (J-01) | Scenario test |
| `sql_query` p95 (core tables, 20 apps, 2 years of ad and revenue data) | < 1.5 s | `perf:bench` (synthetic data) |
| `sql_query` p95 (deep mode, funnel-shaped query: user × time-ordered, under concurrent ingestion) | The target is set by the SP-12 measurement; initial target < 15 s for 100M events / a 30-day range (4 vCPU / 8 GB) | `perf:bench` + SP-12 |
| Daily incremental sync (20 apps, all sources) | < 30 min | `perf:bench` |
| Idle memory | < 300 MB | `perf:bench` |
| Agent query share | The query worker is a separate process: by default 40% of RAM, half of the cores, at most 2 concurrent queries; a worker OOM does not stop ingestion | Load test + SP-01 |
| Panel first load | < 300 KB JS (gzip), LCP < 1.5 s (local) | Lighthouse CI (manual) |
| Image size | < 400 MB | `image:size` |

---

## 18. Technology stack, repo structure, critical paths

### 18.1 Stack (D-05)

| Layer | Choice | Rationale |
|---|---|---|
| Language (backend) | Python 3.13, `uv` | Data ecosystem; Google, Meta and Apple API examples; first-class Arrow/DuckDB/Parquet; official MCP Python SDK |
| Web | FastAPI + Uvicorn | ASGI; the MCP SDK is mounted into the same app |
| MCP | `mcp` 2.x (`MCPServer`, streamable HTTP) | Official SDK; 2026-07-28 + 2025-11-25 |
| Analytics | DuckDB 2.0.0 (locked by ADR; patch versions after tests), PyArrow | §8.1 |
| State | SQLite (WAL) + SQLAlchemy Core + Alembic | Small and robust; migrations |
| HTTP | `httpx` (async) | Uniform client; allowlist wrapper (U-05). Official SDKs only where the protocol requires them: BigQuery Storage Read API (`google-cloud-bigquery-storage`). |
| Encryption | `cryptography` (AESGCM), `argon2-cffi` | S-01, S-06 |
| Scheduler | In-process asyncio + `state.sqlite` job table | No extra service (U-06) |
| Panel | React 19 + Vite + TypeScript (strict) + Tailwind + shadcn/ui + TanStack Router/Query | Static build; served by FastAPI |
| Panel ↔ API | OpenAPI → generated TypeScript client | Type safety |
| Test | pytest, pytest-asyncio, hypothesis (normalization models), Playwright (panel E2E), MCP SDK client (end-to-end tool tests) | §19 |
| Lint and format | ruff, mypy (strict), import-linter (T-07); eslint, prettier, tsc | |
| Packaging | Multi-stage Dockerfile (panel build → Python wheel → distroless-like runtime image); buildx multi-arch | < 400 MB |
| Documentation site | Astro Starlight (getmia.dev) | Static; `site/` in the repo |

### 18.2 Repo structure

```
mia/
├── AGENTS.md · CLAUDE.md · TODO.md · RUNLOG.md · ARCHITECTURE.md      # blueprint-system skeleton
├── README.md · LICENSE (AGPL-3.0) · SECURITY.md · CONTRIBUTING.md · CODE_OF_CONDUCT.md
├── backend/
│   ├── pyproject.toml · uv.lock
│   ├── mia/
│   │   ├── app.py                 # FastAPI setup, lifespan, mounts
│   │   ├── config.py
│   │   ├── cli.py                 # mia init|backup|restore|rotate-key|doctor|demo|rebuild-warehouse|compact
│   │   ├── vault/                 # S-01
│   │   ├── scheduler/
│   │   ├── lake/                  # Parquet writer, manifest, retention
│   │   ├── warehouse/             # Model runner, as-of, catalog loader
│   │   ├── connectors/
│   │   │   ├── base/              # Contract, http wrapper, rate limit, window splitting
│   │   │   ├── revenuecat/ adapty/ superwall/ appstoreconnect/ googleplay/
│   │   │   ├── ga4/ bigquery_bridge/ googleads/ meta/ appleads/ tiktok/
│   │   │   ├── admob/ applovin_max/ appsflyer/ adjust/ tenjin/ ecb_fx/
│   │   ├── mcp/                   # MCPServer, tools, sandbox, instructions.md, prompts/
│   │   ├── actions/               # Proposal, validation, guardrails, approval, executor, audit
│   │   ├── repos/                 # Git sync, ripgrep, path protection
│   │   ├── panel_api/             # Panel REST endpoints
│   │   ├── oauth/                 # P10: authorization server
│   │   └── demo/                  # Synthetic data generator
│   └── tests/ (unit · contract · golden · scenario · sandbox · perf)
├── warehouse/
│   ├── sql/<layer>/<model>.sql    # core, hist, link models
│   └── catalog/<table>.yaml       # Data dictionary
├── panel/                         # React SPA
├── deploy/ (Dockerfile · compose.yaml · Caddyfile · install.sh)
├── site/                          # getmia.dev (Astro Starlight)
├── docs/                          # blueprint-system docs tree (English)
└── infra/scripts/                 # Gates: next_task.py, doc_budget.py, ci_guard.py, metrics_guard.py…
```

### 18.3 Critical paths

Areas where mistakes are expensive or irreversible. Each one gets a `.claude/rules/<area>.md` file and an extra gate.

| Critical path | File paths | Extra gate |
|---|---|---|
| Write and approval engine | `backend/mia/actions/**`, `backend/mia/connectors/*/writes.py` | `writes:guard`, write scenario tests |
| Query sandbox | `backend/mia/mcp/sandbox/**` | `sandbox:test` |
| Secrets | `backend/mia/vault/**` | `secrets:test` |
| Lake and migrations | `backend/mia/lake/**`, `backend/migrations/**`, `warehouse/sql/**` | `warehouse:rebuild`, `migrations:test`, `metrics:guard` |
| MCP contract | `backend/mia/mcp/**` | `mcp:conformance`, `instructions:lint` |
| Repo reading | `backend/mia/repos/**` | `repo:test` |
| OAuth | `backend/mia/oauth/**` | `oauth:test` (spec compliance) |

### 18.4 Code rules (summary; details in `docs/development/conventions.md`)

- Everything is in English (U-07). Docstrings only when needed; no comments that repeat the code.
- Connectors use only the `connectors/base` interfaces. `httpx.AsyncClient()` is never opened directly (T-07).
- Money is `Decimal`/`DECIMAL`, time is `datetime` (tz-aware). `float` is forbidden for money.
- Warehouse SQL: uses CTEs, one model per file, `-- grain:` and `-- keys:` comments in the header (read by `catalog:check`).
- Panel: shadcn components; theme tokens; no raw color or spacing values.

### 18.5 Environments

- **Development:** `make dev`. Backend `uvicorn --reload`, panel `vite`, demo data. No credentials needed.
- **Live check:** `mia dev live-check` with the developer's own credentials (local, manual).
- **Pilot (P11):** A real installation on BubiApps' own server (M-04).

### 18.6 CI/CD

- Self-hosted runner only: `runs-on: [self-hosted, linux, mia-ci]`. The only trigger is `workflow_dispatch` (blueprint-system v3 K3). The runner's location is decided in M-03.
- **Security note for when the repo becomes public:** GitHub states that running a self-hosted runner with code from fork PRs is risky in public repos. Therefore a PR/push trigger is **never** added, `workflow_dispatch` is run only by maintainers, and the runner lives in an isolated VM (D-16).
- **Release:** `v*` tag → `release` workflow triggered manually by a maintainer → image build (buildx), cosign signature, SBOM, GitHub Release notes.

---

## 19. Verification strategy and gates

### 19.1 Layers (blueprint-system v3)

| Layer | What | When |
|---|---|---|
| K1 | Narrow per-task tests: the relevant unit, contract and golden tests; docs if they changed | Every task |
| K2 | Full gate set + `verify:smoke` (start the container in demo mode; panel health check; call all read tools with an MCP client; create a proposal, approve it with the panel API, execute it with the fake connector and read it back) | End of phase; **merge gate** |
| K3 | Self-hosted CI, triggered manually | On request |
| K4 | Human eye: pilot acceptance (P11), panel usability | In the specified phases |

### 19.2 Scenario registry

| Scenario | Journey | Phase where it is a gate |
|---|---|---|
| `scn_install_demo` | J-01 | P3 |
| `scn_connect_source_fixture` (with a fixture server for each connector) | J-02 | P4 |
| `scn_app_registry_mapping` | J-03 | P2 |
| `scn_project_isolation` | J-12 | P3 (query), P9 (write) |
| `scn_agent_troas_data_path` (the MCP client finds the tables needed for Q-01 in the demo data, queries them and gets provenance) | J-04 | P7 |
| `scn_propose_approve_execute` (fake ad API; staleness, guardrail, read-back, rollback) | J-05 | P9 |
| `scn_funnel_with_repo` (GA4 fixture + repo fixture) | J-06 | P8 |
| `scn_expired_credential_recovery` | J-09 | P4 |
| `scn_backup_restore_upgrade` (restore after the original volume is destroyed; crash between ingestion steps) | J-10 | P10 (before P11) |
| `scn_as_of_query` | J-11 | P7 |
| `scn_oauth_remote_client` (write tools cannot be reached with a read-only token) | — | P10 |
| `eval_agent_pack` (a fixed agent answers questions Q-01…Q-08 over MCP on the demo data; an external evaluator compares the numbers with the known truths; expected refusal on unsupported questions) | J-04, J-06, J-07 | P11 |

### 19.3 Gates and their evidence

When each gate is created, it is proven **once** that it turns red on a deliberate violation (RUNLOG entry).

| Gate | What it enforces |
|---|---|
| `metrics:guard` | U-01: forbidden column names (`roas`, `ltv`, `arpu`, `cpi`, `cpa`, `ctr`, `cvr`, `retention`, `churn`, `score`, `signal`, `forecast`, `predicted`…) and division/ratio expressions between columns in `warehouse/sql` and `catalog`. Exception: a `vendor_computed` source field that is explicitly marked in the catalog. |
| `writes:guard` | U-02/S-05: executor call graph; no approval/execution tool in the MCP tool list |
| `sandbox:test` | S-02 malicious query set |
| `secrets:test` | S-01: log redaction; secret scanning in API and MCP responses; gitleaks |
| `egress:test` | U-05/S-11: no outbound connections in demo mode; calls and redirects outside the allowlist are rejected on the connector, git, gRPC and OAuth paths |
| `ssrf:test` | S-11: private address, redirect and DNS rebinding attempts in CIMD and download URLs are rejected |
| `erasure:test` | V-01 exception: after erasure, no record remains in the lake, core, cache, evidence or logs; it does not come back after a restore or a re-pull |
| `replacement:test` | V-02: missing row, truncated pagination, out-of-order download, empty scope, `as_of` |
| `writes:recovery` | §12.4 crash and ambiguous outcome scenarios; no double application |
| `mcp:budget` | §11.4: a large query result stays under the token budget; provenance information is always at the start of the response |
| `catalog:check` | No undocumented table or column; `grain`/`keys` headers are consistent |
| `connector:contract` | §9.5 |
| `warehouse:rebuild` | Build from raw from scratch = incremental build (same result) |
| `migrations:test` | Upgrade from the previous version's fixture data |
| `mcp:conformance` | Deterministic tool list, valid schemas, correct annotations, unauthenticated request gets 401, provenance attachment present |
| `instructions:lint` | Forbidden patterns in `instructions.md` and prompts (threshold numbers, "turn off/scale" decisions, formulas) |
| `repo:test` | S-04 path escape, rejected files |
| `isolation:test` | U-09: a project-scoped query does not return another project's rows (two projects in the fixture, a shared account connection); escape attempts through catalog-qualified names, system views and table functions are rejected; a `query_id` cannot be opened with another token/project; no leaks in sample rows, meta, sources or error messages; a proposal on another project's entity is rejected; a project-restricted token cannot request the portfolio; after reassignment, historical rows move to the new project |
| `lang:check` | U-07 |
| `image:size` | < 400 MB |
| `deps:check` | Lock files, the DuckDB version in the ADR, license compatibility (no dependency incompatible with AGPL) |
| `docs:check`, `blueprint:check`, `invariants:check` | blueprint-system standard gates |
| `ci_guard.py` | Only self-hosted runners and `workflow_dispatch` |

---

## 20. Open source governance, versioning, release

- **Visibility:** The repo is private throughout P0-P11. It becomes public after P12 acceptance (D-15).
- **License:** AGPL-3.0-only. An SPDX header in every source file (`SPDX-License-Identifier: AGPL-3.0-only`).
- **Contribution:** CLA (CLA Assistant bot; an unsigned PR is not merged). `CONTRIBUTING.md`: new connector guide (contract, fixture recording, contract test, catalog file), code rules, PR template.
- **Security policy:** `SECURITY.md` and GitHub private vulnerability reporting.
- **Versioning:** SemVer; `CHANGELOG.md` (Keep a Changelog). API version transitions of connectors get a separate heading in the changelog.
- **Support channel:** GitHub Discussions (Q&A, Ideas, Show and tell). Issue templates: bug, connector request, docs.
- **Roadmap:** GitHub Projects (public). Deferred decisions (§23.2) are roadmap candidates.
- **Brand assets:** Logo, color and typography in P12. `site/` and the README use the same assets.

---

## 21. getmia.dev and launch

### 21.1 Site

- **Technology:** Astro Starlight; `site/` in the repo; static build. Hosting: Cloudflare Pages or GitHub Pages (M-02).
- **Landing structure:**
  1. Hero section: one sentence + "self-hosted · open source · MCP" badges + install command
  2. Problem: the data is in 10 different dashboards, and the agent cannot see any of them together
  3. How it works: a simplified version of the §7.1 diagram
  4. Talk to your agent: a short recording of a real Claude Code session (demo data)
  5. Source logos (17 sources). Brand usage guidelines are followed (M-08).
  6. Security: your data stays with you, approved writes, no telemetry
  7. Installation (3 steps)
  8. GitHub star button
- **Documentation:**
  - Installation (Docker, VPS, macOS, Windows)
  - Remote access (Caddy, Cloudflare Tunnel, Tailscale)
  - Credential guide for each source (an expanded version of the panel guide)
  - Connecting agents (each client)
  - Data dictionary (generated automatically from the catalog)
  - MCP tool reference (generated automatically from the schemas)
  - Write actions and guardrails
  - Backup and upgrade
  - Connector development
  - FAQ: "Why doesn't it compute metrics?"
- **Analytics:** The site may use a cookieless, privacy-friendly counter (e.g. Plausible or Cloudflare Web Analytics). This decision is made in M-02. **It is not product telemetry** (U-05).

### 21.2 Launch sequence (undated)

1. Pilot acceptance (P11) → repo public (P12)
2. Show HN, r/iOSProgramming, r/androiddev, r/FlutterDev, r/SideProject, Indie Hackers
3. MCP directories: the official MCP registry, Glama, PulseMCP, mcp.so, Smithery (listing only)
4. RevenueCat community, indie developer newsletters
5. A post about BubiApps's own experience: "With MIA, we opened the growth data of 12 apps to a single agent"

---

## 22. Invariants index

| ID | Short name | Section |
|---|---|---|
| U-01 | MIA does not compute | §6.3, §3.2 |
| U-02 | No writes without approval; no approval tool in MCP | §6.3, §12 |
| U-03 | Every result carries provenance | §6.3, §11.4 |
| U-04 | Raw data is immutable; the normalized layer can be rebuilt | §6.3 |
| U-05 | No telemetry; outbound calls are on the allowlist | §6.3 |
| U-06 | Single container, single data folder | §6.3 |
| U-07 | Everything in the repo is in English | §6.3 |
| U-08 | Secrets are never shown back | §6.3 |
| U-09 | Project isolation | §3.4, §6.3 |
| S-10, S-11 | Personal/restricted data exposure policy; network path inventory and SSRF | §15.2 |
| V-08 | Lake file count limit | §8.3 |
| T-01…T-08 | Process model, idempotency, stream declaration, determinism, migration, version lock, HTTP layer, API version constant | §7.7 |
| V-01…V-08 | Append-only raw (with the erasure exception), replacement rules + provenance, time, money, caveats, short-retention sources, deterministic matching | §8.3 |
| S-01…S-09 | Secrets, sandbox, authentication, repo, write protection, panel, container, untrusted text, HTTPS | §15.2 |

---

## 23. Decisions (ADR seeds) and deferred decisions

### 23.1 Decisions

| # | Decision | Rationale | Alternative (rejected) |
|---|---|---|---|
| D-01 | Product name MIA (Mobile Intelligence Agent); the initials of a national intelligence service are not used | 50 U.S.C. §3513, trademark registration, OAuth/App Review impersonation risk, conflict with the "your data stays with you" trust message, searchability | An earlier three-letter working name, AppSigint, AppDossier |
| D-02 | MIA does not compute; it is a data warehouse and an entry and exit point | Product owner decision; consistency lives in the agent; the scope stays small; the product does not become outdated as agents improve | Metric + signal layer, LTV projection |
| D-03 | Storage: DuckDB + hive Parquet lake + SQLite | §8.1 | Postgres, ClickHouse, NoSQL, mandatory BigQuery, DuckLake (v1) |
| D-04 | In-process scheduler; no external queue | U-06 | Celery/Redis, Temporal |
| D-05 | Python backend + React panel, single image | §18.1 | Fully TypeScript (no official libraries for Google Ads and BigQuery Storage), Go (weak data ecosystem) |
| D-06 | Single user; no roles and no multi-tenancy | Product owner decision | Single team with many members, agency workspaces |
| D-07 | Chat only through MCP; no LLM in the panel | Product owner decision | BYO-key chat in the panel |
| D-08 | Firebase: GA4 Data API (standard) + optional BigQuery bridge (deep); no SDK | Product owner decision; use without BigQuery | Mandatory BigQuery, a MIA SDK |
| D-09 | No attribution setup recipe; the agent suggests one by examining the repo and current sources | Product owner decision; recipes go stale quickly | Official code recipes, small packages |
| D-10 | Values that a source computes itself are presented raw with the `vendor_computed` label | Source data is stored, but it does not count as a MIA computation | Not ingesting them at all |
| D-11 | MCP prompts are optional method templates; they contain no formulas and no thresholds | A quick start for the user; consistent with U-01 | No prompts at all |
| D-12 | DuckDB encryption is optional; disk encryption is recommended | Parquet is not encrypted; performance | Mandatory encryption |
| D-13 | Read and write credentials are separate; write scope is requested only when it is enabled | Least privilege | Single credential |
| D-14 | Only Platform API 1.0 for Apple Ads | v5 shuts down on 2027-01-26 | v5 + migration |
| D-15 | Private repo first; public after pilot acceptance | A strong first impression | Public from the first commit |
| D-16 | CI only self-hosted, only `workflow_dispatch`; never a PR trigger in the public repo | The user's machine rules; fork PR security | GitHub-hosted runner |
| D-17 | License AGPL-3.0-only + **CLA** (the dual-licensing right stays with BubiApps) | Protection against closed SaaS; keeps the door open for a paid hosted/enterprise version later | MIT, Apache-2.0; DCO (makes a commercial license impossible) |
| D-18 | MCP authentication: bearer (P3) + OAuth 2.1 / CIMD (P10) | Local clients right away; claude.ai and ChatGPT later | Bearer only |
| D-19 | A local shallow clone + ripgrep for reading repos; GitHub code search is not used | Rate limit, branch and file size restrictions | Code search API |
| D-20 | No notifications | Product owner decision | Telegram/email alerts |
| D-21 | The main unit is the project; connections are at account or project level, and projects pick parts of them through assignments; MCP and writes are project-scoped | Users think in terms of their products; entering account-level keys again wears out both the quota and the user | Install-level shared sources (no isolation); separate credentials for each source in each project |
| D-22 | Writer process + separate query worker process + read-only published generations (single container) | DuckDB settings are global; agent queries must not choke ingestion, and sandbox settings must not restrict the writer; generations also give a boundary for backup consistency and for `as_of` | Single process + connection pool (not feasible), client/server with Quack (SP-01 fallback) |
| D-23 | The privacy promise was made honest as "MIA sends data to no one; the user chooses what goes to the agent's LLM provider"; per-field `mcp_exposure`; erasure exception | A cloud agent sees query results; platform terms may restrict onward sharing | "No data goes to any third party" (would be false); collecting restricted data in MIA and serving summaries (violates U-01) |

### 23.2 Deferred decisions and their triggers

| Topic | Trigger |
|---|---|
| Multiple users and roles | Demand for team use (≥ 10 votes in Discussions) |
| Multi-tenant agency mode | Concrete demand from agency users |
| Paid version: hosted MIA and/or team-enterprise features (multiple users, roles, SSO, audit export) | When the star count and enterprise demand rise clearly (product owner decision). Thanks to the CLA, there is no license obstacle. No feature is withdrawn from the open source core. |
| Multiple processes with ClickHouse or Quack | > 2 billion events in deep mode, or the p95 target is missed |
| Time travel with DuckLake | If `hist` views are not enough for the `as_of` need |
| GitHub App | Demand from users with multiple organizations |
| Unity Ads, ironSource, Mintegral, Snap, Reddit Ads connectors | Community demand or contribution |
| Tenjin DataVault, AppsFlyer Data Locker | User demand |
| Campaign and creative creation | Re-evaluation after the write engine has run without problems for 6 months |
| Coolify, Railway, Render templates | Demand after P12 |
| Exchange rate source other than ECB | Demand for a currency that is not in ECB |

---

## 24. Phases and transition gates (undated; dependency order only)

Order: **P0 → P1 → (P2 ∥ P3) → P4 → (P5 ∥ P6 ∥ P7 ∥ P8) → P9 → P10 → P11 → P12**

### P0 — Foundation, gates and desk spikes

- **Goal:** Repo skeleton, toolchain, machine gates, the first version of the demo generator, and the spikes that can be closed with documentation.
- **Scope:**
  - Repo (`BubiApps-LTD/mia`, private), §18.2 skeleton, `uv`, `pnpm`, ruff/mypy/eslint/tsc, pytest, Playwright skeleton.
  - License files, SPDX headers, `lang:check`.
  - Dockerfile + compose (empty app), `image:size`.
  - Gate skeletons: `metrics:guard`, `writes:guard`, `writes:recovery`, `sandbox:test`, `secrets:test`, `egress:test`, `ssrf:test`, `replacement:test`, `erasure:test`, `mcp:budget`, `deprecations:check`, `catalog:check`, `instructions:lint`, `ci_guard.py`, `deps:check`.
  - Spikes: SP-01 (DuckDB 2.0.x selection), SP-07 (as-of design), SP-08 (MCP SDK + FastAPI + bearer).
- **Acceptance:** `verify:batch` PASS; each gate showed FAIL once on a deliberate violation; spike results recorded as ADRs.
- **Manual:** ⏸M-01 (repo), ⏸M-03 (runner).

### P1 — Core platform · *Critical path*

- **Goal:** The skeleton in which data can be written and read safely.
- **Scope:**
  - Vault (S-01), master key flow, `mia rotate-key`.
  - `state.sqlite` schema + Alembic.
  - Lake writer (atomic, manifest, V-01, V-02).
  - Warehouse builder (model graph, incremental runs, `warehouse:rebuild`).
  - Catalog loader, `meta.*`.
  - Project model: `core.projects`, `core.connections`, `core.project_bindings`, minimal `link.campaign_app`; deriving `project_id` in the model (U-09).
  - Writer + query worker processes and published generations (D-22); replacement rules (V-02).
  - Scheduler (job queue, priority, per-source bucket, gap scan).
  - Connector contract and `connectors/base` (httpx allowlist wrapper, window splitting, retry, fixture recording tool).
  - Demo generator v1 (raw format).
  - CLI skeleton (`init`, `doctor`, `demo`, `rebuild-warehouse`).
- **Acceptance:** Demo data goes through the lake → core → catalog path end to end; `warehouse:rebuild` equality; `egress:test` green.

### P2 — Panel shell and setup wizard

- **Goal:** A panel in which the user can complete the setup.
- **Scope:** Authentication (S-06, optional TOTP), wizard (§14.2), Projects (project creation, aliases, apps, project sources and assignments), Connections, Unassigned, source card framework (form generation from JSON schema), Data (catalog explorer + read-only SQL console), Settings, OpenAPI → TS client.
- **Acceptance:** Playwright: the wizard end to end in demo mode; accessibility audit (axe) with zero critical issues.

### P3 — MCP core · *Critical path*

- **Goal:** The agent can query the demo data.
- **Scope:**
  - `MCPServer` mount, `server/discover` + `instructions.md`.
  - Read tools: overview, `projects_list`, `project_resolve`, `project_overview`, catalog, sql (project-scoped, permission-aware SQL compiler, token budget), sync_status, entity_history; project-restricted tokens; `isolation:test`, `mcp:budget`.
  - `mia mcp-stdio` local bridge.
  - Sandbox (S-02), provenance attachment (U-03), bearer token management (panel MCP tab), client configuration snippets, `mcp_calls` audit, `mcp:conformance`.
- **Acceptance:** `scn_install_demo`; a real connection test with Claude Code, Cursor and Codex CLI (K4, screenshot as evidence).

### P4 — Connector wave 1 (critical for the pilot) · *Critical path*

- **Goal:** The main data for Q-01…Q-05.
- **Scope:** C-01 RevenueCat, C-04 App Store Connect, C-05 Google Play, C-08 Google Ads, C-09 Meta Ads, C-10 Apple Ads, C-17 ECB FX. For each one: auth, discover, test, streams, normalized models, catalog, fixtures, contract and golden tests, `live_get`. Panel setup guides.
- **Acceptance:** Every connector passes `connector:contract` + `scn_connect_source_fixture`; `scn_expired_credential_recovery`; `live-check` with the developer's own account (K4).
- **Manual:** ⏸M-04 (pilot credentials).

### P5 — Connector wave 2: analytics and ad revenue

- **Scope:** C-06 GA4 (default report definitions, `source_query_ga4`), C-07 BigQuery bridge (Storage Read API), C-12 AdMob, C-13 AppLovin MAX (short retention, V-06).
- **Acceptance:** Contract and golden tests; GA4 quota protection test; MAX missed-day recovery test.

### P6 — Connector wave 3: revenue alternatives, TikTok and MMPs

- **Scope:** C-02 Adapty, C-03 Superwall, C-11 TikTok, C-14 AppsFlyer (plan detection), C-15 Adjust, C-16 Tenjin.
- **Acceptance:** Contract and golden tests; plan detection turns off the streams that cannot be reached.
- **Manual:** ⏸M-05 (TikTok developer approval, optional).

### P7 — Link layer and automatic assignment

- **Scope:** `link.campaign_app` (automatic + manual; campaign → app → project), `link.store_app`, `link.user_identity`, `link.attribution_claims`; panel Unassigned flow; `hist.ad_entity_changes`; `as_of` queries; example joins in the catalog.
- **Acceptance:** `scn_app_registry_mapping`, `scn_agent_troas_data_path`, `scn_as_of_query`; V-07 test (no probabilistic matching).

### P8 — GitHub integration

- **Scope:** PAT connection (account level), project ↔ repo assignment, shallow clone sync, `repo_*` tools, S-04.
- **Acceptance:** `repo:test`, `scn_funnel_with_repo`.

### P9 — Approved write engine · *Critical path*

- **Scope:**
  - Proposal, validation, guardrails, approval (panel Actions section, revalidation), executor, staleness check, read-back, reverse action, audit.
  - §12.2 action catalog: 4 platforms; TikTok only if P6 is complete.
  - `actions_*` tools, separation of the write credential (D-13), write master key.
- **Acceptance:**
  - `writes:guard`, `scn_propose_approve_execute` (all action types with fake APIs; stale, guardrail violation, partial success, rollback).
  - At least one small, reversible action on a real account (K4; it can also be done together with P11).

### P10 — Remote access and OAuth

- **Scope:** OAuth 2.1 authorization server (RFC 9728, PKCE, RFC 8707, RFC 9207, CIMD + pre-registration, optional DCR), compose `public` profile (Caddy), Cloudflare Tunnel and Tailscale guides, S-09.
- **Acceptance:** `scn_oauth_remote_client`; a real connection with a claude.ai custom connector and ChatGPT developer mode (K4).

### P11 — Pilot: BubiApps's own apps · *Critical path*

- **Goal:** Proof that v1 is useful with real data.
- **Scope:**
  - Installation on a BubiApps server.
  - Connecting all sources of the pilot apps (M-06) and completing the historical data pull.
  - A session with Claude Code for each of Q-01…Q-08.
  - At least one approved write action.
  - Error and friction log → fixes.
- **Acceptance (K4, product owner):**
  - **Reconciliation:** For a 30-day period, spend (per network), store revenue and RevenueCat revenue in MIA match the totals in the platform UIs within tolerance (default ±2%; with a list of known causes). This is an ingestion quality test, not a MIA metric; the test script computes the totals.
  - `eval_agent_pack` passed.
  - The agent answered each of the Q-01…Q-08 questions with MIA data, showing provenance, in a way that the product owner found correct; it stated the unsupported parts explicitly.
  - Validation and read-back semantics were documented for each platform × action type combination (continuation of P9 acceptance).
  - An approved write action was applied and verified.
  - Setup friction points were listed and closed before P12.

### P12 — Open source launch preparation

- **Scope:**
  - README (GIF/short video, installation in 3 steps), CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, issue/PR templates, Discussions, CLA bot (M-13).
  - Maintainer live check routine and `docs/deprecations.yaml` (R-01).
  - `mcp_exposure` defaults resulting from the legal review (M-12, S-10).
  - getmia.dev (§21), `install.sh`.
  - Release workflow (image, cosign, SBOM), `scn_backup_restore_upgrade`.
  - Brand assets.
  - Making the repo public (M-07 approval).
- **Acceptance:** A new person (or a fresh agent) who follows the README on a clean machine completes J-01 without help; all gates green; product owner approval.
- **Manual:** ⏸M-02 (domain), ⏸M-07, ⏸M-08, ⏸M-09.

---

## 25. Manual tasks and external dependencies

The agent does not do these tasks; the product owner does them (the manual table in `TODO.md`).

| # | Task | Blocks | Note |
|---|---|---|---|
| M-01 | Approve the creation of the private `BubiApps-LTD/mia` repo (the agent can create it with `gh`) | P0 | |
| M-02 | Register the `getmia.dev` domain; decide on hosting (Cloudflare Pages / GitHub Pages) and site analytics | P12 | RDAP showed it as available on 2026-10-30. **Registering it early is recommended.** Optional: `usemia.dev` |
| M-03 | Location of the CI runner: this machine or a separate VM; label `[self-hosted, linux, mia-ci]` | P0 | blueprint-system setup question. When the repo becomes public, the runner should be on an isolated VM (D-16). |
| M-04 | Pilot credentials: RevenueCat v2 key (+ export bucket), ASC API key (Admin for the initial setup), Play service account, Google Cloud OAuth client (Google Ads + AdMob), Meta system user token, Apple Ads API user + ES256 key, GA4 service account, MAX report key, MMP tokens if any | P4, P5, P6 | Read credentials first; write credentials in P9 |
| M-05 | TikTok for Business developer registration and app approval (company email and website) | P6 (TikTok) | 2-3 business days of review (SP-11) |
| M-06 | Pilot app list (suggestion: 2-3 apps; at least one on iOS + Android, at least one with ad revenue) | P11 | |
| M-07 | Approval to make the repo public | P12 | |
| M-08 | Approve the usage guidelines for source logos (landing) | P12 | |
| M-09 | Trademark search for "MIA – Mobile Intelligence Agent" (TÜRKPATENT, EUIPO/WIPO) | — | Recommended; "MIA" on its own is weak |
| M-10 | Pilot server (one of BubiApps's existing servers or this machine) and, if needed, a public HTTPS name (for the P10 test) | P10, P11 | |
| M-11 | GitHub fine-grained PAT (pilot repos; Contents: read, Metadata: read) | P8, P11 | |
| M-12 | Legal review: the data usage terms of Meta, Google, Apple, TikTok and AppsFlyer/Adjust/Tenjin, and platform data going over MCP to the LLM provider the user chooses (D-23) | P12 | Sets the `mcp_exposure` defaults for personal data and restricted fields |
| M-13 | Approve the CLA text and set up the CLA Assistant bot | P12 (before the first external PR) | D-17 |

---

## 26. Spikes (assumptions to validate)

| # | Question | Method | Success criterion | If it fails | Phase |
|---|---|---|---|---|---|
| SP-01 | Writer + query worker + published generations (DuckDB 2.0.0): generation publish time and disk cost, `READ_ONLY` opening, reading Parquet with locked settings, ingestion continuing during a worker OOM/spill, `max_execution_time` | Load test (demo data ×100) | Ingestion is not affected; generation publish < 30 s (10 GB); p95 targets | Parquet export instead of generations, or a single server with DuckDB "Quack" (ADR) | P0 |
| SP-02 | Meta: (a) are the Limited tier limits enough for a daily sync + 20 writes/day; (b) duration, job count and error codes of the 12-month ad × country × action historical pull; (c) are status, budget, bid and country writes possible through the API for three campaign types (old Advantage+ / new Advantage+ app / manual app); (d) behavior of a `geo_locations` update | Trial with a real account | (a)–(d) documented; `actions_capabilities` matrix filled in | Full Access application guide; spread writes with a queue; `manual_required` for unsupported types | P4 |
| SP-03 | RevenueCat: mapping of the export columns to `core.transactions`, `core.customer_attributes` and the attribution fields (in particular, are `$mediaSource`, `$campaign`, `$appleAds*` present in the JSON); REST scan duration (10k, 100k, 1M customers) | Real project + measurement (**first task of P4**) | Mapping table complete; 100k customers < 6 hours | REST required for missing fields; webhook path for large projects | P4 |
| SP-04 | GA4 quota budget: do 20 apps × the default report set × a 14-day correction fit into the daily quota? | Calculation + trial | < 40% of the daily quota per property | Shrink the report set; reduce the correction to 7 days | P5 |
| SP-05 | Real cost of the BigQuery Storage Read API (read + network egress) | Real project, invoice | < $2 per month for 1M events per day | Extract → GCS path as the default | P5 |
| SP-06 | ASC Analytics Reports historical depth, snapshot frequency, inactivity stop rule; Finance parameters | Real account | Behavior documented | Emphasis on starting at connection time; gap record | P4 |
| SP-07 | Best practice for `as_of`: table macros, schema redirection, or DuckLake | Prototype | Correct result + < 2× query time | Manual filter through `hist.*_versions` only | P0 |
| SP-08 | MCP SDK 2.x: FastAPI mount, bearer validation hook, host validation, compatibility with 2025-11-25 clients; connection from Claude Code, Cursor, Codex, Gemini CLI | Prototype | Four clients connect and call tools | Our own ASGI bearer middleware | P0 |
| SP-09 | Google Ads: pausing an ad group in an App campaign; deriving the attribution window from conversion action settings; `change_event` scope; whether the Explorer quota is enough | Real account + documentation | Behavior documented | Reduce the action to campaign level only; "In production" mandatory in the guide | P4 |
| SP-10 | Apple Ads Platform API: report and write endpoints on a real account; rate limit behavior | Real account | §10.12 verified | Adaptation ADR | P4 |
| SP-11 | TikTok: BubiApps developer onboarding time; report history depth; correction window | Application + trial | Approval + behavior documented | TikTok with an "experimental" label | P6 |
| SP-12 | Deep mode storage and query: Parquet size per event, lake file count and open time, duration of funnel-shaped queries under concurrent ingestion (real BubiApps data) | Measurement | §8.9 estimates within ±50%; §17 target finalized | Partitioning or compression setting ADR | P5 |
| SP-13 | AdMob: service account support (official), quota, historical depth, time until estimated earnings become final | Documentation + trial | Documented | Extend the correction window | P5 |
| SP-14 | Superwall Query API data retention period and stability of the table schemas | Documentation + trial | Documented | Additional webhook path | P6 |
| SP-15 | Adjust and Tenjin: API access per plan, endpoints, history; Adapty export plan requirement | Documentation + trial account | Documented | Mark the connector "experimental" | P6 |
| SP-16 | Are Apple custom product pages and Product Page Optimization results, and Google Play store listing experiments, available in the API or in analytics reports? Do Apple Ads ads come with a product page reference? | Documentation + real account | Documented; a stream if available, otherwise a `meta.caveats` + `meta.capabilities` record | Documented as out of scope | P4 |
| SP-17 | SKAN/AAK report streams of the MMPs (AppsFlyer, Adjust, Tenjin), and access to Meta AMM data through the MMP and its terms of use | Documentation + trial account | Stream definitions + restriction notes | Only the networks' own SKAN data | P6 |

---

## 27. Risks

| # | Risk | Likelihood / Impact | Mitigation | Trigger and response |
|---|---|---|---|---|
| R-01 | External API changes (at least 4 breaking changes in the last 12 months: Meta's old Advantage+ API shutdown and attribution window removal, the end of the Google developer token, the Apple Ads v5 shutdown, the Apple age/gender attribution change) | High / Medium | T-08 single constant; contract tests; **scheduled live check on the maintainer side** (`live-check` for each connector with BubiApps accounts, a `/home/mahir/routines` routine; the result is a `connector-health` report); **`docs/deprecations.yaml`** (date + owner; `deprecations:check` compares it with the T-08 constants); `api_version` and the known shutdown date in `meta.streams` | A maintenance task opens automatically 60 days before a shutdown |
| R-02 | Setup friction: users get stuck at credential steps (OAuth client, ES256 keys, service account roles) | High / High | Step-by-step panel guides, the name of the missing permission in the test message, demo mode, measurement during the pilot | Additional automation for the 3 steps where users get stuck most during the pilot |
| R-03 | TikTok does not accept individual developers | Certain / Low-medium | Explicit warning on the source card; TikTok is optional | — |
| R-04 | The agent proposes a bad write based on a flawed analysis | Medium / High | Mandatory approval, guardrails, evidence queries in the panel, rollback, writes off by default | A pattern in the audit log → tighten the guardrail defaults |
| R-05 | Prompt injection (through a campaign name or comment text) | Medium / Medium | S-08, U-02 (at worst, an injection creates a proposal; it cannot execute it) | — |
| R-06 | Open source maintenance load (issues, connector requests) | Medium / Medium | Connector SDK and guide, contribution templates, an explicit "out of scope" list (§6.2) | Increase the number of maintainers |
| R-07 | Searchability of the "MIA" name and name collisions (e.g. Memory Intelligence Agent) | Medium / Low | Full name + getmia.dev; trademark search (M-09) | Renaming ADR |
| R-08 | Scale: a large event volume in deep mode strains single-process DuckDB | Low-medium / Medium | Partition pruning, out-of-core execution, retention policy, SP-12 | The deferred ClickHouse/Quack decision |
| R-09 | Platform policy: restrictions on automated ad changes, or account risk | Low / High | Human approval, compliance with rate limits, platform restrictions hard-coded | Turn off writes per platform |
| R-10 | AGPL and the CLA slow down adoption by some companies and contributors | Medium / Low | The target audience is indie developers and small studios; self-hosted use is not affected by AGPL; the CLA text is short and clear | A commercial license if requested (possible thanks to the CLA) |
| R-11 | The GA4 Data API funnel endpoint is alpha; it may change | Medium / Low | `source_query_ga4` version constant; deep mode as an alternative | Update when the endpoint changes |

---

## 28. Open questions for the product owner

These questions do not block the blueprint; work continues with the default choice, and each question is settled in the relevant phase.

1. **Pilot apps (M-06):** Which 2-3 apps? Default: the agent lists the apps in the BubiApps repos that use RevenueCat and Firebase and have ad spend, and suggests them.
2. **CI runner location (M-03):** Default: this machine, with the `mia-ci` label. It is moved to an isolated VM before the repo becomes public.
3. ~~Contribution model~~ **Decided:** CLA (D-17).
4. **Site analytics (getmia.dev):** Default: cookieless Cloudflare Web Analytics, or no analytics at all.

---

## 29. Bibliography

Accessed on 2026-10-30.

**Product and market**
- Supermetrics alternatives: https://segmentstream.com/blog/articles/supermetrics-alternatives
- MCP guide for marketing: https://www.growthspreeofficial.com/blogs/mcp-servers-b2b-saas-marketing-complete-guide
- mobile-ads-agent: https://github.com/iosdevmax/mobile-ads-agent
- 50 U.S.C. §3513: https://www.law.cornell.edu/uscode/text/50/3513

**Ad networks**
- Google Ads release notes: https://developers.google.com/google-ads/api/docs/release-notes
- End of the Google Ads developer token: https://developers.google.com/google-ads/api/docs/api-policy/developer-token
- Google Ads quotas: https://developers.google.com/google-ads/api/docs/best-practices/quotas
- Google Ads App campaign reporting: https://developers.google.com/google-ads/api/docs/app-campaigns/reporting
- Google Ads App campaign creation: https://developers.google.com/google-ads/api/docs/app-campaigns/create-campaign
- Google Ads date ranges: https://developers.google.com/google-ads/api/docs/query/date-ranges
- Google Ads MCP: https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server
- Meta Graph API changelog: https://developers.facebook.com/docs/graph-api/changelog
- Meta authorization: https://developers.facebook.com/docs/marketing-api/get-started/authorization
- Meta Insights best practices: https://developers.facebook.com/docs/marketing-api/insights/best-practices
- Meta rate limits: https://developers.facebook.com/documentation/ads-commerce/marketing-api/overview/rate-limiting.md
- Meta budgets: https://developers.facebook.com/documentation/ads-commerce/marketing-api/bidding/overview/budgets.md
- Meta bid strategies: https://developers.facebook.com/documentation/ads-commerce/marketing-api/bidding/overview/bid-strategy.md
- Meta attribution windows update: https://developers.facebook.com/blog/post/2025/10/16/ads-insights-api-metric-availability-updates/
- Meta Install Referrer: https://developers.facebook.com/docs/app-ads/meta-install-referrer
- TikTok API v1.3: https://business-api.tiktok.com/portal/docs/marketing-api/v1.3
- TikTok rate limits: https://business-api.tiktok.com/portal/docs/rate-limits/v1.3
- Apple Ads Platform API changelog: https://developer.apple.com/documentation/apple-ads-platform-api/changelog-apple-ads-platform-api
- Apple Ads OAuth: https://developer.apple.com/documentation/apple-ads-platform-api/implementing-oauth-for-the-apple-ads-platform-api
- Apple Ads reports: https://developer.apple.com/documentation/apple-ads-platform-api/reports
- Apple Ads rate limits: https://developer.apple.com/documentation/apple-ads-platform-api/rate-limits
- AdServices attribution token: https://developer.apple.com/documentation/adservices/aaattribution/attributiontoken()

**Store and revenue**
- ASC token generation: https://developer.apple.com/documentation/appstoreconnectapi/generating-tokens-for-api-requests
- ASC rate limits: https://developer.apple.com/documentation/appstoreconnectapi/identifying-rate-limits
- ASC Sales reports: https://developer.apple.com/documentation/appstoreconnectapi/get-v1-salesreports
- ASC report availability times: https://developer.apple.com/help/app-store-connect/reference/sales-and-trends-reports-availability
- ASC Analytics Reports API: https://developer.apple.com/help/app-store-connect-analytics/overview/analytics-reports-api
- ASC data corrections: https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections
- Google Play report download (bucket): https://support.google.com/googleplay/android-developer/answer/6135870
- Play Developer Reporting API: https://developers.google.com/play/developer/reporting/metricset-intro
- Play voided purchases: https://developers.google.com/android-publisher/voided-purchases
- RevenueCat API v2: https://www.revenuecat.com/docs/api-v2
- RevenueCat customer attributes: https://www.revenuecat.com/docs/customers/customer-attributes
- RevenueCat Apple Ads: https://www.revenuecat.com/docs/integrations/attribution/apple-search-ads
- RevenueCat webhooks: https://www.revenuecat.com/docs/integrations/webhooks
- RevenueCat Scheduled Data Exports: https://www.revenuecat.com/docs/integrations/scheduled-data-exports
- Adapty export analytics: https://adapty.io/docs/export-analytics-api-authorization
- Adapty S3 export: https://adapty.io/docs/s3-exports
- Superwall Query API: https://superwall.com/docs/dashboard/guides/query-clickhouse
- Superwall webhooks v2: https://superwall.com/docs/integrations/webhooks/v2

**Analytics, ad revenue, MMP**
- GA4 runReport: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport
- GA4 runFunnelReport: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1alpha/properties/runFunnelReport
- GA4 quotas: https://developers.google.com/analytics/devguides/reporting/data/v1/quotas
- GA4 API schema: https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema
- GA4 freshness: https://support.google.com/analytics/answer/11198161
- GA4 data retention: https://support.google.com/analytics/answer/7667196
- GA4 BigQuery export: https://support.google.com/analytics/answer/9358801
- GA4 export limits: https://support.google.com/analytics/answer/9823238
- BigQuery pricing: https://cloud.google.com/bigquery/pricing
- BigQuery sandbox: https://docs.cloud.google.com/bigquery/docs/sandbox
- BigQuery data export: https://docs.cloud.google.com/bigquery/docs/exporting-data
- AdMob network report: https://developers.google.com/admob/api/v1/reference/rest/v1/accounts.networkReport/generate
- AppLovin MAX Revenue Reporting: https://support.applovin.com/en/max/reporting-apis/revenue-reporting-api/
- AppLovin MAX User-Level: https://support.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api/
- AppsFlyer raw installs: https://dev.appsflyer.com/hc/reference/get_app-id-installs-report-v5
- AppsFlyer quotas: https://support.appsflyer.com/hc/en-us/articles/207034366
- AppsFlyer plans: https://support.appsflyer.com/hc/en-us/articles/115000136303
- Adjust Report Service: https://dev.adjust.com/en/api/rs-api/
- Adjust raw data: https://help.adjust.com/en/article/raw-data-exports
- Tenjin pricing: https://tenjin.com/pricing
- Tenjin DataVault: https://tenjin.com/docs/datavault

**Platform technology**
- MCP versioning: https://modelcontextprotocol.io/specification/versioning
- MCP 2026-07-28 changelog: https://modelcontextprotocol.io/specification/2026-07-28/changelog
- MCP authorization: https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization
- MCP tools: https://modelcontextprotocol.io/specification/2026-07-28/server/tools
- MCP Python SDK: https://pypi.org/project/mcp/
- Claude Code MCP: https://code.claude.com/docs/en/mcp
- Claude custom connectors: https://claude.com/docs/connectors/custom
- Cursor MCP: https://cursor.com/docs/context/mcp
- DuckDB 2.0 announcement: https://duckdb.org/2026/10/21/announcing-duckdb-200
- DuckDB concurrency: https://duckdb.org/docs/2.0/connect/concurrency.html
- DuckDB security: https://duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview.html
- DuckDB hive partitioning: https://duckdb.org/docs/2.0/data/partitioning/hive_partitioning
- DuckLake time travel: https://ducklake.select/docs/stable/duckdb/usage/time_travel
- GitHub PAT: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens
- GitHub code search: https://docs.github.com/en/rest/search/search
- OWASP Cryptographic Storage: https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html
