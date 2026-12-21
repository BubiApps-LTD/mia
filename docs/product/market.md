# Market research

> Last updated: 2026-12-21 — public-readiness plan · Source: blueprint §2.1, §2.2, §2.3, §2.4, §2.5 ([frozen copy](../blueprint/mia-blueprint-v1.md)); competitor facts re-checked on 2026-12-21, detail and fetch notes in the [public-readiness research pack](../research/public-readiness-2026-12/alternatives.md)

Claims marked *(2026-12-21)* were re-checked on that date against the linked vendor or repository page. Vendor features change monthly; re-check a row before quoting it in the README or on the site. Facts the research saw only in a search-engine summary are left out or named as unconfirmed.

## Demand signals

- `iosdevmax/mobile-ads-agent`, a single-commit draft (Google Ads + Apple Ads + RevenueCat + Firebase/BigQuery, Claude Code slash commands), got 50 stars in a short time. People are looking for exactly this combination. *(2026-12-21)* It is unchanged: 50 stars, one commit (2026-04-19), no MCP server ([repo](https://github.com/iosdevmax/mobile-ads-agent)).
- Supermetrics, a paid product, released its own MCP server in 2026 ([docs](https://docs.supermetrics.com/docs/supermetrics-mcp-server.md)). Paid marketing-data vendors are turning toward "data for agents".
- Platforms publish official MCP servers one by one. *(2026-12-21)* Google Ads is "read and partial mutate" (labels, negative keywords, assets, with propose-and-confirm; no campaign, budget or bid changes) ([docs](https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server)); Meta Ads is hosted at `mcp.facebook.com/ads` and creates and edits campaigns, ad sets and ads ([overview](https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-overview)); TikTok for Business, RevenueCat, Google Analytics 4 and Stripe have their own ([TikTok](https://ads.tiktok.com/resources/help/article/about-tiktok-for-business-mcp-server?lang=en), [RevenueCat](https://www.revenuecat.com/docs/tools/mcp), [GA4](https://github.com/googleanalytics/google-analytics-mcp), [Stripe](https://docs.stripe.com/mcp)). AdMob's is "in early testing" ([Google blog, 2026-11-16](https://blog.google/products/publisher-connections/new-google-admob-tools/)). No official App Store Connect, Google Play or Apple Ads MCP server was found. Ad management with agents has become mainstream.
- *(2026-12-21)* A wave of hosted products now puts a mobile app's data behind one MCP server: Seametric ([README](https://github.com/seametric/seametric), [pricing](https://seametric.io/pricing/)), HeyMetra ([README](https://github.com/zeisoft/heymetra-mcp), [pricing](https://heymetra.com/pricing/)) and Ertori ([README](https://github.com/yuryuryury-dsgnr/ertori-mcp), [pricing](https://ertori.com/pricing)). The idea "all your app numbers in one MCP" is no longer open.

## Competitive map

Updated 2026-12-21. Full per-vendor table with prices, sources and maintenance state: [research pack](../research/public-readiness-2026-12/alternatives.md).

| Option | What it does | Gap |
|---|---|---|
| Hosted app-data MCPs: Seametric, HeyMetra, Ertori *(2026-12-21)* | Stores, RevenueCat and some ad networks behind one hosted MCP; Seametric keeps "a year of daily history"; HeyMetra has 24 write tools confirmed in the client; Seametric and Ertori are read-only ([Seametric](https://github.com/seametric/seametric), [HeyMetra](https://github.com/zeisoft/heymetra-mcp), [Ertori](https://github.com/yuryuryury-dsgnr/ertori-mcp)) | Data on the vendor's servers; pre-shaped reports rather than SQL; no code reading; no project memory; write confirmation (where offered) happens in the chat |
| PostHog Cloud data warehouse + MCP *(2026-12-21)* | The closest hosted alternative in the research: the warehouse syncs App Store Connect, Google Play Console, RevenueCat, Apple Ads, Google/Meta/TikTok Ads, AdMob, AppLovin, AppsFlyer, Adjust and GitHub; the free MCP runs SQL with joins ([sources](https://posthog.com/docs/data-warehouse/sources), [pricing](https://posthog.com/pricing)) | Runs in PostHog's cloud (self-hosted PostHog is officially unsupported, [self-host](https://posthog.com/docs/self-host)); does not read code; no agent memory; no approved ad writes |
| Supermetrics, Windsor.ai, Coupler.io, Funnel | Multi-source marketing data, now with MCP too ([Supermetrics](https://docs.supermetrics.com/docs/supermetrics-mcp-server.md), [Windsor.ai](https://github.com/windsor-ai/windsor_mcp), [Coupler.io](https://www.coupler.io/pricing), [Funnel](https://funnel.io/pricing)) | Paid; data passes through a third party's servers. *(2026-12-21)* Partly mobile now: Coupler.io has a RevenueCat connector ([page](https://www.coupler.io/sources/revenuecat-connector)), Supermetrics has Google Play Console ([connectors](https://supermetrics.com/connectors)); no App Store Connect on the Supermetrics or Windsor.ai lists; none reads code. Windsor.ai's spend confirmations happen in the chat ([README](https://github.com/windsor-ai/windsor_mcp)) |
| Official vendor MCPs (Google Ads, Meta Ads, TikTok, RevenueCat, GA4, Stripe) *(2026-12-21)* | A single platform, live; deeper per-vendor actions than MIA (RevenueCat: 77 write tools, [tools](https://www.revenuecat.com/docs/tools/mcp/tools-reference)) | No cross-source joining; the question "day-7 revenue of this ad set on Meta" cannot be answered without pulling rows from several servers into the context. No history beyond each API's window (RevenueCat's overview: last 28 days). Confirmations happen in the chat; Stripe is the only one found with an out-of-chat confirmation page ([docs](https://docs.stripe.com/mcp)) |
| Community MCPs (App Store Connect, Google Play, Apple Ads, TikTok) *(2026-12-21)* | A single platform; for App Store Connect and Google Play mostly publishing (builds, TestFlight, metadata), not reporting history | Mixed maintenance: several App Store Connect servers are active (for example [zelentsov-dev/asc-mcp](https://github.com/zelentsov-dev/asc-mcp), [tunaarikaya/magaza-mcp](https://github.com/tunaarikaya/magaza-mcp)), while two well-known early ones are archived ([JoshuaRileyDev](https://github.com/JoshuaRileyDev/app-store-connect-mcp-server), [antoniolg](https://github.com/antoniolg/play-store-mcp)); some Apple Ads servers target Campaign Management API v5, which shuts down on 2027-01-26 ([9to5Mac](https://9to5mac.com/2026/04/02/apple-details-plan-to-sunset-ads-campaign-management-api-in-2027/)); no joining |
| DIY: Airbyte or dlt + DuckDB + your own MCP *(2026-12-21)* | General ETL; Airbyte has App Store Connect and RevenueCat sources ([ASC](https://docs.airbyte.com/integrations/sources/app-store-connect)); dlt is a Python library | You still build a mobile schema that links store apps, products and campaigns, currency conversion, an MCP with provenance and a query sandbox, a history model, memory and an approval flow. Airbyte's self-host install creates a Kubernetes cluster in Docker and recommends at least 4 CPU and 8 GB RAM ([quickstart](https://docs.airbyte.com/platform/using-airbyte/getting-started/oss-quickstart)) |
| MMPs (AppsFlyer, Adjust, Tenjin) | Attribution + cost | Paid tiers; data on their servers; no code. *(2026-12-21)* "No MCP" no longer holds: all three appear to publish an MCP server, but the research saw this only in search summaries and has not confirmed it on a fetched page |
| mobile-ads-agent | Claude Code slash commands over BigQuery | *(2026-12-21)* No longer the closest project (see the hosted app-data MCPs above): single commit, no MCP server, BigQuery and Google Cloud required, narrow source coverage ([repo](https://github.com/iosdevmax/mobile-ads-agent)) |

## Positioning

**"Self-hosted, mobile-native, MCP-first growth data layer."** *(2026-12-21)* "One MCP for app data" is no longer a gap: hosted products and PostHog Cloud already offer it. MIA's verifiable difference is the combination, which no product in the research offers in one install ([research pack](../research/public-readiness-2026-12/alternatives.md), §6):

- **Self-hosted:** open source, one container on a machine you control.
- **As-of history:** MIA stores the rows it pulls, so an agent can read the numbers as they stood on an earlier date.
- **Repository reads:** the app's source repository (tree, search, file contents, commit log) in the same conversation as the data.
- **Project memory:** per-project notes the agent writes and reads, kept next to that project's data.
- **Ad changes approved outside the chat:** an agent can only propose an ad change; it runs after a human approves that one action in the panel, and there is no approve tool in MCP (U-02).

MIA computes no metric (U-01); a single-source question is often better served by that vendor's own MCP server, and MIA is meant to sit beside them in the same client.

## Why now

- With the 2026-07-28 specification, MCP became stateless and mature. All major clients support remote MCP.
- Google Ads removed the developer token requirement on 2026-09-09. Connecting to your own account became easier.
- Meta does not require App Review for those who manage their own accounts (Standard access).
- DuckDB 2.0 LTS (2026-10-21) provides a serious analytical engine in a single file that needs no server.
- Agents can read code. Combining data and code in the same context is practical for the first time.

## Unknowns from the research (to be closed by measurement)

- Which credential step users get stuck on most in a self-host installation. This sets the priority of the panel's setup guides; it is measured in the P11 pilot.
- How long TikTok's company onboarding process takes for BubiApps (SP-11).
- The real historical depth of Apple Analytics Reports (SP-06).
- *(2026-12-21)* Whether PostHog's data warehouse works on self-hosted PostHog (not checked), and the exact state of the AppsFlyer, Adjust and Tenjin MCP servers (search summaries only).
