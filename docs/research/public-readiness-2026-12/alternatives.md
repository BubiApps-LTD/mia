> Last updated: 2026-12-21 — public-readiness plan · Source: copied from the CEO research round of 2026-12-21 and cleaned for the repo (paths, plan IDs, logo direction)
> Source: web research on 2026-12-21 (primary pages listed per row; fetch log in `raw/alternatives/sources-fetched-2026-12-21.txt`), GitHub API data (`raw/alternatives/gh-repos-2026-12-21.tsv`, `gh-search-*.tsv`, `readmes/`), this repo (`docs/product/market.md`, `docs/blueprint/mia-blueprint-v1.md:165-202`, `docs/connectors/README.md`, `docs/mcp/tools.md`, `docs/research/project-memory-2026-12/README.md`), `diagnosis.md`. Owner items O-03, O-08.

# Alternatives and honest positioning (December 2026)

## 0. What changed since `docs/product/market.md` (2026-10-30)

The competitive map in `docs/product/market.md` and blueprint §2.2 is now partly wrong. Fix these before anything goes into the README:

| Old claim (market.md / blueprint §2) | December 2026 reality | Source |
|---|---|---|
| Google Ads official MCP is read-only | "Read and partial mutate": labels, negative keywords, assets; mutations go through propose-and-confirm or a read-only mode; it still cannot change campaigns, budgets or bids | https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server |
| Meta Ads MCP is an open beta | Remote-hosted at `mcp.facebook.com/ads`; creates and edits campaigns, ad sets, ads, A/B tests | https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-overview |
| MMPs (AppsFlyer, Adjust, Tenjin): "no MCP" | All three have an official MCP. Tenjin added writes (campaign create/update/delete) in July 2026 | AppsFlyer https://support.appsflyer.com/hc/en-us/articles/36349070304785 · Adjust https://help.adjust.com/en/article/adjust-mcp/ · Tenjin https://tenjin.com/blog/new-tenjin-mcp-server/ (search summaries) |
| Multi-source pipelines are "not mobile-specific (no store, RevenueCat or code)" | Partly true. Coupler.io has a live RevenueCat connector; Supermetrics has Google Play Console; PostHog Cloud's warehouse has App Store Connect, Google Play Console, RevenueCat, Apple Ads, Google/Meta/TikTok Ads, AdMob, AppLovin, AppsFlyer, Adjust and GitHub. None reads code. | https://www.coupler.io/sources/revenuecat-connector · https://supermetrics.com/connectors · https://posthog.com/docs/data-warehouse/sources |
| "MIA fills the only product category that has no competitor" | No longer true as written. In 2026 a wave of **hosted** "all your app data in one MCP" services appeared (Seametric, HeyMetra, Ertori, Fload, Crossdeck Prism) plus **local-first** ones (Appeeky Desktop for Mac, indie-metrics-mcp, HiwiKInsight). What is still unoccupied: open-source + self-hosted + a versioned history store + repo reading + project memory + out-of-band human approval, in one install. | §6 below |
| `iosdevmax/mobile-ads-agent` as the closest idea | Still 50 stars, still one commit (2026-04-19), no MCP server (Claude Code slash commands + BigQuery). It is no longer the closest project. | `gh api repos/iosdevmax/mobile-ads-agent/commits` → 1 commit |
| "Community MCPs (ASA, TikTok, ASC): most are poorly maintained" | Mixed. App Store Connect has several active servers (asc-mcp, Heimdall, magaza-mcp, all pushed in December 2026). The two best-known early ones are archived (JoshuaRileyDev ASC, antoniolg Play). Apple Ads servers are small (≤13 stars) and some target Campaign Management API v5, which shuts down on 2027-01-26. | §3 below; https://9to5mac.com/2026/04/02/apple-details-plan-to-sunset-ads-campaign-management-api-in-2027/ |

Still true: no official App Store Connect, Google Play or Apple Ads MCP server was found (searches 2026-12-21; Apple's only first-party MCP mentioned is inside Xcode, for crash logs, per a single blog post — not verified). AdMob's official MCP is "in early testing and will be expanding to more developers early next year" (https://blog.google/products/publisher-connections/new-google-admob-tools/, 2026-11-16).

## 1. Method and limits

- **Method.** One pass per category from the task: (1) marketing-data pipelines, (2) official vendor MCPs, (3) community MCPs, (4) open-source ETL/BI, (5) mobile growth SaaS, (6) closest open-source and new projects, (7) agent memory. Pricing and capability claims come from the vendor's own pricing/docs page where it was fetched (listed in the fetch log). GitHub stars, last push, archive state and licence come from the GitHub REST API at about 00:00 UTC on 2026-12-21. GitHub search used the queries from the brief plus per-source queries (`app store connect mcp`, `apple ads mcp`, `google play mcp`, `tiktok ads mcp`, `admob mcp`, `revenuecat mcp`, `appsflyer mcp`, `indie app metrics mcp`, `firebase analytics mcp`…).
- **Two levels of evidence.** "Fetched" = I opened the primary page. "Search summary" = only a search engine summary of a vendor page was seen; marked *(search summary)*. Treat those as leads, not facts.
- **Limits.**
  - The fetch tool summarises pages with a small model; numbers were requested verbatim, but a misreading is possible. Prices are list prices on 2026-12-21, in the currency shown, without tax.
  - Connector coverage was checked on each vendor's public list only. "Not listed" means not on that page, not proven absent (Windsor and Coupler have long catalogues; Coupler's guessed App Store Connect and Google Play URLs returned 404).
  - GitHub stars can be inflated; one repo (`irinabuht12-oss/google-ads-meta-ads-mcp`, 9,816 stars, created 2026-04-06) has an unusual count for its age and was not audited — it is not used as evidence.
  - Nothing was signed up for or installed. No hosted MCP was called. "Read/write" is what the vendor documents, not what I observed.
  - Memory-option facts (§7) are reused from `docs/research/project-memory-2026-12/README.md` (fetched 2026-12-09); only star counts were refreshed today.
  - Not checked: Funnel's mobile connector list; Appfigures' own pricing page (only a third-party snapshot); Sensor Tower and AppsFlyer MCP prices; whether PostHog's warehouse works on self-hosted PostHog.

## 2. Landscape table

Legend: **Self-hosted** = the data store runs on a machine you control. **Cross-source joins** = one query can combine store + revenue + ads rows. **History** = the tool keeps its own copy over time (so last month's numbers are still there next month and an "as of" view is possible). **Code** = reads the app's source repository. **Memory** = durable per-project notes the agent writes and reads. **Approved writes** = ad/account changes happen only after a human approves that one action outside the agent's own chat. "n/s" = not stated on the pages read. Prices are the cheapest paid entry with MCP access.

### 2a. Marketing-data pipelines with MCP

| Option | What it is | Entry price | Self-hosted? | Mobile sources | Cross-source joins | History | Code | Memory | Approved writes | MCP |
|---|---|---|---|---|---|---|---|---|---|---|
| Supermetrics | SaaS connector platform; MCP since 2026 | Starter €39/mo yearly (€52 monthly), 2 sources, 1 destination ([pricing](https://supermetrics.com/product/pricing)); MCP needs a plan with Supermetrics API access ([docs](https://docs.supermetrics.com/docs/supermetrics-mcp-server.md)) | No | Apple Search Ads, Google Play Console, AppsFlyer, Adjust, Axon; **no App Store Connect, RevenueCat, AdMob, Firebase** on the list ([connectors](https://supermetrics.com/connectors)) | Inside Supermetrics (n/s for MCP) | Storage / warehousing only on Enterprise ([pricing](https://supermetrics.com/product/pricing)) | No | No | Campaign writes; "new campaigns start in a paused state"; approval settings in Supermetrics Hub ([docs](https://docs.supermetrics.com/docs/supermetrics-mcp-server.md)) | Hosted |
| Windsor.ai | SaaS ELT, 350+ sources, hosted MCP | Free: 1 source; Basic $19/mo yearly ($23 monthly), 3 sources; MCP on all plans ([pricing](https://windsor.ai/pricing/)) | No | Apple Search Ads, AppsFlyer, Adjust, Axon; **no ASC, Google Play, RevenueCat, AdMob, Firebase** listed ([data sources](https://windsor.ai/data-sources/)) | n/s | Pulls on demand (`get_data` date ranges; default last 3 days) ([README](https://github.com/windsor-ai/windsor_mcp)) | No | No | 160+ write actions; spend increases need a `confirmation_token` the agent passes back after the user says yes **in the chat** ([README](https://github.com/windsor-ai/windsor_mcp)) | Hosted |
| Coupler.io | SaaS data flows to sheets/BI/AI | Free: 1 account; Starter $24/mo yearly ($32 monthly), 3 accounts, daily refresh ([pricing](https://www.coupler.io/pricing)) | No | **RevenueCat** (15 entities incl. metrics overview) ([page](https://www.coupler.io/sources/revenuecat-connector)), Apple Search Ads ([docs](https://docs.coupler.io/sources/category/ppc/apple-search-ads)); ASC / Google Play pages 404 | Per data flow (n/s) | Copies on its refresh schedule | No | No | n/s | Custom MCP destination |
| Funnel | SaaS marketing data hub | Starter $300/mo billed annually; "Work with your data in ChatGPT, Claude and Gemini through the Funnel MCP" ([pricing](https://funnel.io/pricing)) | No | Not checked | Yes inside Funnel (its own model) *(search summary)* | Yes (stored hub) | No | No | Read and write tools *(search summary, [help](https://help.funnel.io/en/articles/15502539-connect-funnel-mcp-from-funnel-ai))* | Hosted, Global/EU |
| Improvado | Enterprise marketing ETL | "MCP Only $100/mo"; Starter from $20,000/yr ([pricing](https://improvado.io/pricing)) | No | 1,400+ sources claimed; mobile not checked | Yes ("46,000+ unified metrics") ([update](https://improvado.io/product-updates/improvado-mcp-connect-your-ai-agent-to-your-marketing-data)) | Yes | No | No | Read & write incl. ETL management ([update](https://improvado.io/product-updates/improvado-mcp-connect-your-ai-agent-to-your-marketing-data)) | Hosted, 84 tools |
| Adverity | Enterprise marketing data platform | Quote only ([pricing](https://www.adverity.com/pricing)) | No | Not checked | Yes (its warehouse) | Yes | No | No | Pipeline management via MCP *(search summary, [docs](https://docs.adverity.com/guides/mcp/using-mcp.html))* | Hosted, beta since 2025-12-15 |

### 2b. Official vendor MCP servers (one source each)

| Vendor MCP | Exposes | Read / write | Hosted or local | Source |
|---|---|---|---|---|
| Google Ads | GAQL `search`, field metadata; mutations: assets, labels, negative keywords | Read + partial mutate with propose-and-confirm; no campaign/budget/bid changes | Local stdio or self-deployed HTTP (Cloud Run); repo `googleads/google-ads-mcp` 1,331★, pushed 2026-12-18 | [docs](https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server) |
| Meta Ads | Reporting, campaign/ad set/ad create & edit, A/B tests, lift studies | Read + write | Hosted `mcp.facebook.com/ads` | [overview](https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-overview) |
| TikTok for Business | ~400 tools (flat) or ~40 core (layered): campaigns, reports, audiences, creatives | Read + write; "without human intervention at every step" | Hosted `business-api.tiktok.com/open_mcp/…` | [help](https://ads.tiktok.com/resources/help/article/about-tiktok-for-business-mcp-server?lang=en) |
| RevenueCat | 155 tools: 78 read, 77 write (apps, products, offerings, paywalls, store product state, charts, experiments); `get-overview-metrics` = last 28 days | Read + write | Hosted `mcp.revenuecat.ai` | [docs](https://www.revenuecat.com/docs/tools/mcp), [tools](https://www.revenuecat.com/docs/tools/mcp/tools-reference) |
| Google Analytics 4 | `run_report`, funnel, conversions, realtime | Read; 3 opt-in writes with `--allow-write` | Local stdio or self-hosted HTTP; 4,024★, pushed 2026-12-14 | [repo](https://github.com/googleanalytics/google-analytics-mcp) |
| Firebase | Firestore, Auth, Crashlytics, Remote Config, Messaging… — **no Analytics tools** | Read + write | Local (`firebase-tools mcp`) | [docs](https://firebase.google.com/docs/cli/mcp-server) |
| BigQuery | SQL over your datasets; results capped at 3,000 rows | Read (query) | Hosted `bigquery.googleapis.com/mcp`; preview as of 2026-01 | [docs](https://docs.cloud.google.com/bigquery/docs/use-bigquery-mcp) *(search summary)* |
| AppsFlyer | AppsFlyer reporting APIs | Read (+ campaign execution per PR) | Hosted `mcp.appsflyer.com`; beta vs GA unclear | [support](https://support.appsflyer.com/hc/en-us/articles/36349070304785) *(search summary)* |
| Adjust | Aggregated reporting only | Read | Hosted | [help](https://help.adjust.com/en/article/adjust-mcp/) *(search summary)* |
| Tenjin | Attribution, monetisation; campaigns | Read (Mar 2026) + write (Jul 2026) | Hosted | [blog](https://tenjin.com/blog/new-tenjin-mcp-server/) *(search summary)* |
| AppLovin | Ads Manager campaigns and reports | Read + write; limited beta, allow-list | `applovin-mcp` package | [support](https://support.applovin.com/en/growth/introduction/applovin-mcp) *(search summary)* |
| AdMob | Planned: read account data, write ad units, mediation, with review before push | Not released ("early testing") | — | [Google blog, 2026-11-16](https://blog.google/products/publisher-connections/new-google-admob-tools/) |
| Stripe | Any API GET/POST via `stripe_api_read`/`_write`; analytics (preview) | Read + write; some actions need "Human confirmation" in the Dashboard | Hosted `mcp.stripe.com`; OAuth refresh expires after 14 days | [docs](https://docs.stripe.com/mcp) |
| App Store Connect / Google Play / Apple Ads | — | **No official MCP found** | — | searches 2026-12-21 |

Note: Stripe is the only vendor found whose human confirmation happens outside the chat (a Dashboard link). That is the same idea as MIA's panel approval (U-02), and worth citing as precedent.

### 2c. Mobile growth analytics SaaS

| Option | What it is | Price | MCP | AI features | Source |
|---|---|---|---|---|---|
| RevenueCat Charts + Rico | Subscription analytics inside RevenueCat | Part of RevenueCat (MCP price n/s) | Hosted, 155 tools | Rico: plain-language questions, SOSA benchmarks, scheduled reports; public beta, dashboard + Slack | [Rico docs](https://www.revenuecat.com/docs/tools/rico) *(search summary)* |
| Appfigures | Store analytics, ASO, reviews | Not verified on own page | Hosted `mcp.appfigures.com/mcp`, account sign-in | — | [help](https://help.appfigures.com/en/article/appfigures-for-ai-agents-1chf6wf/) *(search summary)* |
| AppFollow | Reviews, ratings, ASO | n/s | Hosted, ~30 tools; open-source "AI Toolkit" for Claude Code/Codex | — | [MCP page](https://appfollow.io/appfollow-mcp) *(search summary)* |
| Sensor Tower | Market intelligence (competitors, not your own revenue) | API subscription | Official MCP (July 2026) for API subscribers | — | [blog](https://sensortower.com/blog/introducing-the-sensor-tower-mcp-server) *(search summary)* |
| Tenjin | MMP + cost/revenue aggregation | From $200/mo | Read + write | — | [tenjin.com](https://tenjin.com/) *(search summary)* |
| AppsFlyer / Adjust | MMPs | Paid tiers (n/s) | Official MCPs (2b) | AppsFlyer Agent Hub; Adjust Growth Copilot | 2b |

None of these reads your code or keeps agent memory; each sees only its own data (an MMP sees cost + attribution, RevenueCat sees subscriptions, Appfigures sees the stores).

### 2d. Open-source ETL and BI with AI

| Option | What it is | Self-host effort | Mobile sources | MCP | What you still build to match MIA | Source |
|---|---|---|---|---|---|---|
| Airbyte (22,554★) | ELT platform | `abctl` creates a Kubernetes cluster in Docker; recommends ≥4 CPU, 8 GB RAM | App Store Connect (Marketplace tier, ~59 streams, partly incremental), RevenueCat (0.1.55); Google Play not found | `airbyte-agent-mcp` (Oct 2026) exposes connector operations | A warehouse, a mobile schema (store app ↔ campaign ↔ product IDs), FX, an MCP over your warehouse with provenance, memory, repo reading, approvals | [ASC](https://docs.airbyte.com/integrations/sources/app-store-connect), [quickstart](https://docs.airbyte.com/platform/using-airbyte/getting-started/oss-quickstart), [MCP](https://docs.airbyte.com/ai-agents/mcp-server/) *(search summary)* |
| dlt (6,233★) | Python library for pipelines | Your own code + scheduler | Whatever you write (verified sources not checked) | Workspace MCP for pipelines and SQL ("dlthub ai") | Every connector, scheduling, schema, MCP semantics | [dlthub](https://dlthub.com/docs/hub/features/mcp-server) *(search summary)* |
| Meltano (2,703★) | Singer-based ELT | Your own runner | Singer taps (not checked) | None found | Same as dlt | GitHub API |
| Metabase (51,029★) | BI; built-in MCP on every plan incl. open source | One container + a DB | None (BI over your warehouse) | `/api/metabase-mcp`, OAuth | The whole ingestion layer | [docs](https://www.metabase.com/docs/latest/ai/mcp) *(search summary)* |
| PostHog (41,673★) | Product analytics + data warehouse; Cloud | Self-hosted "hobby" deploy is officially unsupported; warehouse on self-host not confirmed | **Widest mobile list found:** App Store Connect (sales, subscriptions, 11 analytics tables), Google Play Console, RevenueCat, Apple Ads, Google/Meta/TikTok Ads, AdMob, AppLovin, AppsFlyer, Adjust, GitHub, Stripe | Free MCP; `execute-sql` (HogQL with joins) | Self-hosting; project memory; repo reading; approvals. Pricing: 1M synced rows/month free, then $15 per million | [sources](https://posthog.com/docs/data-warehouse/sources), [ASC](https://posthog.com/docs/data-warehouse/sources/app-store-connect), [pricing](https://posthog.com/pricing), [self-host](https://posthog.com/docs/self-host) |
| Grafana (`mcp-grafana` 3,804★) | Dashboards/observability | Self-host or Cloud | None for mobile growth | Official MCP | Ingestion and model | [docs](https://grafana.com/docs/grafana/latest/ai-tools/mcp/reference/mcp-tools-table.md) *(search summary)* |

**PostHog Cloud is the most serious "one place for mobile data + MCP" alternative today.** A mobile team that already uses PostHog can get store, revenue and ad tables joined in SQL over MCP without running anything. It does not run on your server (in a supported way), does not read code, and keeps no agent memory.

## 3. Community MCP servers (maintenance state)

GitHub API, 2026-12-21. "Pushed" = last push to any branch.

| Area | Repo | ★ | Pushed | State | Note |
|---|---|---|---|---|---|
| App Store Connect | JoshuaRileyDev/app-store-connect-mcp-server | 331 | 2025-09-02 | **archived** | Best-known early server |
| App Store Connect | zelentsov-dev/asc-mcp | 95 | 2026-12-07 | active | "502 tools" |
| App Store Connect | erayendes/app-store-connect-mcp (Heimdall) | 76 | 2026-12-16 | active | "786 tools in 14 profiles" |
| App Store Connect | ryaker/appstore-connect-mcp | 68 | 2026-10-29 | active | |
| ASC + Play | tunaarikaya/magaza-mcp | 115 | 2026-12-14 | active | Both stores |
| ASC + Play | mikusnuz/app-publish-mcp | 46 | 2026-10-19 | active | Publishing focus |
| ASC (macOS app) | blitzdotdev/blitz-mac | 1,772 | 2026-12-08 | active | Submission tool, not analytics |
| Google Play | antoniolg/play-store-mcp | 168 | 2026-11-06 | **archived** | |
| Google Play | lusky3/play-store-mcp | 36 | 2026-12-19 | active | |
| Google Play | appeeky/google-play-console-cli | 43 | 2026-12-20 | active | CLI + MCP |
| Apple Ads | AppVisionOS/apple-search-ads-mcp | 13 | 2026-05-03 | stale | Campaign Management **v5** (sunset 2027-01-26) |
| Apple Ads | zelentsov-dev/apple-ads-mcp | 8 | 2026-12-08 | active | Platform API v1 |
| Apple Ads | Happygallo/apple-ads-mcp | 7 | 2026-03-17 | stale | v5 |
| TikTok Ads | AdsMCP/tiktok-ads-mcp-server | 57 | 2026-12-06 | active | |
| TikTok Ads | ysntony/tiktok-ads-mcp | 46 | 2026-09-17 | quiet | |
| AdMob | ParkSangGwon/admob-mcp-server | 9 | 2026-08-03 | quiet | |
| AdMob | nicomoscoloni/admob-mcp | 3 | 2026-12-12 | new | |
| Meta Ads | pipeboard-co/meta-ads-mcp | 1,418 | 2026-12-01 | **archived** | Largest community Meta server, now archived |
| Google Ads | cohnen/mcp-google-ads | 731 | 2025-10-16 | stale | |
| Multi-ads | amekala/ads-mcp | 112 | 2026-12-19 | active | Google/Meta/LinkedIn/TikTok |
| RevenueCat | iamhenry/revenuecat-mcp | 3 | 2025-06-17 | stale | Superseded by the official server |

Reading: App Store Connect and Google Play community servers are mostly about **publishing** (builds, TestFlight, metadata), not reporting history. Each one needs its own key file in each client's config. MIA's Apple Ads connector is already on Platform API v1 (`backend/mia/connectors/apple_ads/connector.py:33-34,123-127`), which is a small, real point against v5-based servers.

## 4. The DIY baseline: "just add six vendor MCP servers to Claude Code"

The realistic set: Google Ads (official), Meta Ads (official), RevenueCat (official), GA4 (official), one App Store Connect server and one Google Play server (community, because no official one exists).

**What works — say it plainly in the docs:**
- Zero hosting. Remote ones are a URL plus OAuth.
- Live data, straight from the vendor, so it is as fresh as the vendor.
- Deeper per-vendor actions than MIA will ever have: RevenueCat's 77 write tools configure products, offerings and paywalls; Meta and TikTok manage whole campaigns.
- Tool-definition bloat is mostly solved in Claude Code: tool search is on by default and loads only tool names at start ([Claude Code MCP docs](https://code.claude.com/docs/en/mcp)).
- For a one-source question ("what was MRR last month?") a vendor MCP is the better tool.

**What breaks for cross-source questions:**
1. **No joins.** Each server returns its own rows. "Which campaign's installs became paying subscribers?" means pulling raw rows from three servers into the context and joining them there. Claude Code caps a tool result at 25,000 tokens by default and warns above 10,000 ([docs](https://code.claude.com/docs/en/mcp)); BigQuery's MCP caps results at 3,000 rows. Airbyte's own guide: "Each server sees only its own platform" and historical cross-source joins need "pre-materialized data rather than runtime tool calls" ([Airbyte, 2026-11-04](https://airbyte.com/agentic-data/mcp-for-marketing)).
2. **No history and no "as of".** Vendor APIs answer for a window they choose: RevenueCat's overview is the last 28 days ([tools](https://www.revenuecat.com/docs/tools/mcp/tools-reference)); AppLovin MAX user-level revenue keeps 45 days; App Store Connect analytics reports only accumulate after a report request exists (`docs/connectors/README.md:14,23,36`). Nothing records what a campaign's budget was last Tuesday unless something stored it.
3. **No shared identifiers.** The store app ID, the RevenueCat app, the GA4 property and the campaigns' app are different keys in different systems. "Those systems do not provide a shared cross-platform key, so identity resolution falls to the agent" ([Airbyte](https://airbyte.com/agentic-data/mcp-for-marketing)), and it is redone in every conversation.
4. **Rate limits, every time.** Each question re-pulls live data under each vendor's quota ("marketing APIs throttle by design", same source).
5. **Tokens in every client.** Each of Claude Code, Codex and Cursor holds its own OAuth sign-in or key file for each server; community ASC/Play servers want a `.p8` or service-account file path in each config. Stripe's OAuth refresh expires after 14 days ([docs](https://docs.stripe.com/mcp)).
6. **No memory.** None of these servers keeps what the agent learned about this app (the paywall change, the campaign naming convention, last week's conclusion).
7. **Approvals live in the chat.** Google Ads uses propose-and-confirm inside the conversation; Windsor returns a confirmation token the agent passes back; TikTok's server is built to act "without human intervention at every step". Only Stripe sends some actions to an out-of-chat confirmation page.
8. **Uneven maintenance** for the three mobile-specific sources that have no official server (§3: two prominent servers archived in 2026).

## 5. Where MIA is worse (honest list)

- **Self-hosting effort.** Today: Docker Compose, build from source (no published image or tag yet), a master key, a `chown`, and a panel or shell step for the first MCP token (`diagnosis.md` §1; `README.md:32,43-53`). Every hosted alternative above is a URL.
- **Nine of seventeen connectors are docs-verified only** (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) and **no real ad-account write has been sent yet**; the approval engine is tested against fake platform APIs (`docs/connectors/README.md:31`; `docs/writes/approval-engine.md:56,69,79`).
- **Not live by default.** MIA serves synced data; freshness follows each source's schedule (`sync_request` forces a refresh). A vendor MCP is always current.
- **Shallower per-vendor actions.** MIA writes a small catalogue of ad actions (Google Ads, Meta, Apple Ads, TikTok) after approval; it does not configure RevenueCat products or paywalls, publish builds, or answer reviews.
- **No dashboards and no computed metrics, by design** (U-01). Someone who wants a ROAS chart every morning without an agent should use Appfigures, RevenueCat Charts, Tenjin or a BI tool.
- **Repo reading is partial:** tree, search, file contents, commit log — no diffs, PRs, issues or releases (`diagnosis.md` §2).
- **Young project:** private repo, no release tag, no external users, no stars yet; demo data has no planted story and no GA4/repo/trials (`diagnosis.md` §2).
- **AGPL-3.0 + CLA.** Free to self-host and modify; anyone who offers a modified MIA as a network service must publish those changes, and some company policies refuse AGPL software outright (`docs/blueprint/mia-blueprint-v1.md:159-160`; a paid edition is an owner plan, not a product today).
- **One container, one machine.** No team roles beyond the owner; no SSO.

## 6. Closest projects (open source and new hosted ones)

| Project | Model | Sources | History | Code | Memory | Writes | Price / licence | Source |
|---|---|---|---|---|---|---|---|---|
| **Seametric** | Hosted MCP + dashboard; server code not published | GA4/Firebase, AdMob, RevenueCat, Adapty, ASC, Google Play (vitals only), Google/Meta/TikTok/Snapchat Ads | "a year of daily history" | No | No | Read-only | $79–299/mo, 7-day trial ([pricing](https://seametric.io/pricing/)) | [README](https://github.com/seametric/seametric) |
| **HeyMetra** | Hosted MCP | ASC, RevenueCat, Adapty, AppsFlyer, Google Ads, Meta Ads (TikTok, Apple Ads not listed) | n/s | No | No | 24 write tools; "Your AI app asks you before any of the 24 runs" (in-client) | $19–99/mo ([pricing](https://heymetra.com/pricing/)) | [README](https://github.com/zeisoft/heymetra-mcp) |
| **Ertori** | Hosted MCP + dashboard | ASC, Google Play, GA4, Search Console, RevenueCat, Stripe | Daily totals per app/site only, no per-country breakdown | No | No | Read-only | Free (paid plan "isn't on sale yet") ([pricing](https://ertori.com/pricing)) | [README](https://github.com/yuryuryury-dsgnr/ertori-mcp) |
| **Appeeky Desktop** | Local-first Mac app, MCP pairing | ASC, Google Play, Apple Search Ads, RevenueCat, Meta, TikTok | "full history" in a local cache | No | No | n/s | Free with an Appeeky account; macOS only; licence not stated | [page](https://appeeky.com/desktop) |
| **indie-metrics-mcp** | Local stdio, MIT, 0★ | ASC sales, RevenueCat, PostHog | None (1–30 day windows) | No | No | Read-only | MIT | [repo](https://github.com/inzention-team/indie-metrics-mcp) |
| **HiwiKInsight** | Self-hosted Go binary + SQLite, MIT, 1★ | Its own iOS SDK events, App Store Server Notifications, ASC reports | Yes (own DB) | No | No | Read-only | MIT; iOS only | [repo](https://github.com/RedHiwiK/HiwiKInsight) |
| Crossdeck Prism | Hosted MCP over Crossdeck's own platform | Crossdeck SDK data (revenue, errors, analytics) | Platform | No | No | Read-only | Crossdeck plans | [repo](https://github.com/Crossdeckhq/crossdeck-prism) |
| iosdevmax/mobile-ads-agent | Claude Code slash commands + BigQuery | Google Ads, Apple Search Ads, RevenueCat, Firebase | BigQuery | No | No | Read-only | 50★, 1 commit, no licence file | [repo](https://github.com/iosdevmax/mobile-ads-agent) |
| appeeky/ua-skills | Agent skills on the Appeeky API | Meta, TikTok, Apple Search Ads, RevenueCat | Appeeky | No | No | n/s | 76★ | [repo](https://github.com/appeeky/ua-skills) |

Pattern: the market has converged on "all your app numbers in one MCP". **Nobody found combines** (a) open source you run yourself, (b) a stored, versioned history you can query "as of", (c) the app's repo in the same conversation, (d) per-project agent memory, and (e) ad writes approved outside the chat. That combination, not "one MCP for app data", is MIA's honest claim.

## 7. Agent-memory options instead of MIA's project memory

Facts from `docs/research/project-memory-2026-12/README.md` (2026-12-09); stars from the GitHub API today.

| Option | Where it lives | Fit for "remember this app's history" | Gap vs MIA memory |
|---|---|---|---|
| `CLAUDE.md` / `AGENTS.md` in the repo | Repo files | Good for code conventions; Codex stops at 32 KiB, Claude Code loads 200 lines / 25 KB of `MEMORY.md` | Not tied to data; per tool; silent truncation |
| Claude memory tool / auto memory | Client-side files | Works in one client | Per account and per checkout path; other agents do not see it |
| mem0 (70,761★) | Vector store | Fact extraction | Base variant loses history on update; no project isolation by data source |
| basic-memory (5,041★, AGPL) | Markdown + SQLite, Obsidian-compatible | Closest in spirit | No write-side size limit; not linked to data or provenance |
| Obsidian MCP servers (e.g. `MarkusPfundstein/mcp-obsidian`, 4,591★) | Your vault | Human-curated notes | Needs Obsidian running; no budgets, no screening |
| Letta (25,786★, pushed 2026-10-18) | Agent platform, memory blocks / MemFS | Strong, but you adopt Letta as the agent runtime | Not your existing Claude/Codex |
| Zep / Graphiti (33,703★) | Temporal knowledge graph | Good at "valid from/to" facts | Another service to run; no mobile data |

MIA's difference is not that memory is new. It is that the notes sit next to the data they describe, in the same project boundary, with provenance, revisions, size limits refused at write time and secret/injection screening, and are exported as an Obsidian vault (`diagnosis.md` §2). For a solo developer already happy with `CLAUDE.md` + basic-memory, MIA's memory alone is not a reason to switch.

## 8. When NOT to use MIA

- You have one source and one question at a time → use that vendor's MCP (RevenueCat, GA4, Meta…).
- You want a dashboard or a daily KPI email with no agent → RevenueCat Charts, Appfigures, Tenjin, Seametric, a BI tool. MIA computes no metric (U-01).
- You will not run a server, even a small one → a hosted option (Seametric, HeyMetra, Ertori, Windsor, Supermetrics) or PostHog Cloud.
- You already run a warehouse (BigQuery/Snowflake) with Airbyte/Fivetran and a semantic layer → put an MCP on it (BigQuery MCP, Metabase MCP); MIA would duplicate it.
- You want an agent to manage campaigns autonomously → MIA will refuse by design; every write waits for a human in the panel.
- You need a connector MIA marks docs-verified for production decisions today → wait for a real-account report or test it yourself first.
- Your company cannot accept AGPL software.
- You need team features (roles, SSO, multiple owners) → not available.

## 9. README-ready comparison table

Rules: ✓ only where verified on a primary page or in this repo; "partial" says what exists; "—" means verified absent or not offered; "not stated" means the pages read did not say.

```markdown
| | Runs on your server | Store + revenue + ads in one SQL query | Keeps its own history ("as of") | Reads your repo | Per-project agent memory |
|---|---|---|---|---|---|
| **MIA** | ✓ | ✓ | ✓ | ✓ (tree, search, files, commit log) | ✓ |
| Vendor MCP servers side by side (Google Ads, Meta, RevenueCat, GA4…) | partial (GA4, Google Ads run locally; Meta, RevenueCat, TikTok are hosted) | — (one source per server) | — (live API windows) | — | — |
| Hosted marketing-data MCPs (Supermetrics, Windsor.ai, Coupler.io) | — | partial (no App Store Connect on their lists) | not stated | — | — |
| Hosted app-data MCPs (Seametric, HeyMetra, Ertori) | — | partial (pre-shaped reports, no SQL) | partial (Seametric: 1 year of daily data) | — | — |
| PostHog Cloud data warehouse + MCP | — (self-hosted PostHog is unsupported) | ✓ (HogQL joins) | partial (synced tables) | — | — |
| Open-source ETL (Airbyte, dlt) + your own MCP | ✓ | you build it | you build it | — | — |
```

Under the table, one sentence (no checkmark claim): "Ad changes in MIA run only after you approve each one in the panel; there is no approve tool the agent could call."

Check before publishing: "Reads your repo — ✓" for MIA must stay worded as "tree, search, files, commit log" (no diffs/PRs). If the README shows the table before a published image exists, the "Runs on your server" row still holds (build from source).

## 10. Draft for `docs/alternatives.md`

> Draft text below; English; to be moved into `docs/alternatives.md` with the standard header. Keep vendor claims dated ("as of December 2026") and linked.

---

# MIA and its alternatives

*As of December 2026. Vendor features change monthly; every claim links to the page it came from. Corrections welcome as issues.*

## The short version

If you ask one question about one source, use that vendor's own MCP server. If you want a dashboard, use a dashboard. MIA is for the questions that cross sources — store, subscriptions, ads, analytics and your code — asked by an agent you already use, on data that stays on your server and keeps its history.

## Option 1: connect each vendor's MCP server directly

Google Ads, Meta Ads, TikTok, RevenueCat, Google Analytics, Firebase, AppsFlyer, Adjust, Tenjin and Stripe all publish MCP servers. App Store Connect, Google Play and Apple Ads do not; community servers fill the gap.

**Good at:** live data, zero hosting, deep vendor-specific actions (RevenueCat alone has 77 write tools).
**Hard for:** questions that need more than one source. Each server returns its own rows; your agent has to join them inside its context window (Claude Code caps a tool result at 25,000 tokens by default). APIs answer for their own windows (RevenueCat's overview covers the last 28 days), there is no shared key between a store app, a RevenueCat app and a campaign, every client needs its own sign-in to every server, nothing remembers last week's conclusions, and write confirmations happen inside the chat.

**MIA's take:** keep the vendor servers for vendor work. Add MIA for the joined, historical view. They live side by side in the same client.

## Option 2: a hosted marketing-data platform with MCP

Supermetrics (from €39/month), Windsor.ai (free for one source, from $19/month), Coupler.io (from $24/month), Funnel (from $300/month), Improvado and Adverity now expose their data over MCP.

**Good at:** hundreds of ad and marketing connectors, no servers, write actions on ad platforms.
**Hard for:** mobile. On their public lists we found Apple Search Ads, AppsFlyer and Adjust, but no App Store Connect, and RevenueCat only at Coupler.io. Data lives on the vendor's servers. None reads code or keeps agent memory.

## Option 3: a hosted "all my app data" MCP

New in 2026: Seametric, HeyMetra, Ertori and others connect the stores, RevenueCat and ad networks to one hosted MCP; Appeeky Desktop does it locally on a Mac.

**Good at:** a five-minute setup and ready-made weekly comparisons.
**Hard for:** anything outside the shapes they pre-compute (most return reports, not SQL), and they keep your data on their servers (except Appeeky Desktop). None reads your repository or keeps per-project memory.

## Option 4: PostHog data warehouse + PostHog MCP

PostHog Cloud syncs App Store Connect, Google Play, RevenueCat, Apple Ads, Google/Meta/TikTok Ads, AdMob, AppLovin, AppsFlyer and Adjust into its warehouse, and its MCP runs SQL with joins. If you already live in PostHog, this is the closest thing to MIA.
**Differences:** it runs in PostHog's cloud (self-hosted PostHog is officially unsupported), it does not read your code, and it keeps no agent memory.

## Option 5: build it yourself with Airbyte or dlt

Airbyte has App Store Connect and RevenueCat sources; dlt lets you write any source in Python. You would then still need a schema that links store apps, products and campaigns, currency conversion, an MCP server with provenance and a query sandbox, a history model, memory, and an approval flow for writes. That is roughly what MIA is.

## Option 6: agent memory tools

`CLAUDE.md`/`AGENTS.md`, Claude's memory, mem0, basic-memory, Obsidian MCP servers, Letta and Zep all give an agent memory. MIA's memory is narrower: notes per project, next to that project's data, with revisions, size limits and an Obsidian export. If you only need memory, use one of those.

## When MIA is the wrong choice

- You will not run a server.
- You want dashboards or metrics computed for you — MIA computes none; your agent does.
- You want an agent that changes campaigns on its own — MIA always waits for a human.
- You need a connector we have only verified against documentation (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) for decisions today.
- You cannot use AGPL-3.0 software.

## Comparison

*(the table from §9)*

---

## 11. Positioning — the three most truthful sentences

1. **MIA is an open-source data layer you run on your own server that keeps a dated history of your app's store, subscription, ad and analytics data in one SQL-queryable place, and serves it — with your repo and the project's notes — to the agent you already use, through one MCP server.**
2. **Vendor MCP servers answer one source live; MIA answers across sources and over time, because it stores the rows, links the IDs and lets the agent join them — it computes no metric itself.**
3. **Your agent can read everything and propose ad changes, but nothing changes in an ad account until you approve that one action in MIA's panel; there is no approve tool for the agent to call.**

Words to avoid in the README, because the evidence does not support them today: "the only", "no competitor", "production-ready connectors" (9 of 17 docs-verified), "live data", "autonomous".
