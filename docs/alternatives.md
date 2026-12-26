# MIA and its alternatives

> Last updated: 2026-12-25 — P25.23 (sources that cannot be connected yet); 2026-12-23 — P25.05 · Source: [alternatives research](research/public-readiness-2026-12/alternatives.md) (every vendor claim links the page it came from there)

*As of December 2026. Vendor features change monthly; corrections are welcome as issues.*

## The short version

If you ask one question about one source, use that vendor's own MCP server. If you want a dashboard, use a dashboard. MIA is for the questions that cross sources (store, subscriptions, ads, analytics and your code), asked by an agent you already use, on data that stays on your server and keeps its history.

## Comparison

| | Runs on your server | Store, revenue and ads in one SQL query | Keeps its own history ("as of") | Reads your repo | Per-project agent memory |
|---|---|---|---|---|---|
| **MIA** | ✓ | ✓ | ✓ | ✓ tree, search, files, commit log | ✓ |
| [Vendor MCP servers side by side](research/public-readiness-2026-12/alternatives.md#2b-official-vendor-mcp-servers-one-source-each) (Google Ads, Meta, RevenueCat, GA4…) | partial: GA4 and Google Ads run locally, the others are hosted | — one source per server | — live API windows | — | — |
| [Hosted marketing-data MCPs](research/public-readiness-2026-12/alternatives.md#2a-marketing-data-pipelines-with-mcp) (Supermetrics, Windsor.ai, Coupler.io) | — | partial: no App Store Connect on their lists | not stated | — | — |
| [Hosted app-data MCPs](research/public-readiness-2026-12/alternatives.md#6-closest-projects-open-source-and-new-hosted-ones) (Seametric, HeyMetra, Ertori) | — | partial: pre-shaped reports, no SQL | partial | — | — |
| [PostHog Cloud data warehouse + MCP](research/public-readiness-2026-12/alternatives.md#2d-open-source-etl-and-bi-with-ai) | — self-hosted PostHog is unsupported | ✓ HogQL joins | partial: synced tables | — | — |

We found no other tool that combines these five:

- Runs on your server
- Store, revenue and ads in one SQL query
- Keeps its own history ("as of")
- Reads your repo
- Per-project agent memory

Ad changes in MIA run only after you approve each one in the panel; there is no approve tool the agent could call ([approval engine](writes/approval-engine.md)).

## Vendor MCP servers

Google Ads, Meta Ads, TikTok, RevenueCat, Google Analytics, Firebase, AppsFlyer, Adjust, Tenjin and Stripe publish MCP servers. App Store Connect, Google Play and Apple Ads do not. <!-- not a MIA source -->

**Good at:** live data, no hosting, deep vendor-specific actions. **Hard for:** questions that need more than one source. Each server returns its own rows for its own time window and your agent joins them inside its context window; there is no shared key between a store app, a subscription app and a campaign; every client signs in to every server; nothing remembers last week's conclusions. **MIA's take:** keep the vendor servers for vendor work and add MIA for the joined, historical view; they run side by side in the same client.

## Hosted marketing-data platforms

Supermetrics, Windsor.ai, Coupler.io, Funnel, Improvado and Adverity expose their data over MCP. **Good at:** hundreds of ad and marketing connectors, no servers. **Hard for:** mobile: on their public lists we found no App Store Connect, and RevenueCat only at Coupler.io. Your data lives on their servers; none reads code or keeps agent memory.

## Hosted app-data MCPs

Seametric, HeyMetra, Ertori and others connect the stores, RevenueCat and ad networks to one hosted MCP; Appeeky Desktop does it locally on a Mac. **Good at:** a quick setup and ready-made weekly comparisons. **Hard for:** anything outside the shapes they pre-compute; most keep your data on their servers, and none reads your repository or keeps per-project memory.

## PostHog data warehouse

PostHog Cloud syncs App Store Connect, Google Play, RevenueCat, Apple Ads, the large ad networks and the MMPs into its warehouse, and its MCP runs SQL with joins. If you already live in PostHog, this is the closest thing to MIA. It runs in PostHog's cloud, does not read your code and keeps no agent memory.

## Build it yourself

Airbyte has App Store Connect and RevenueCat sources; dlt lets you write any source in Python. You would still need a schema that links store apps, products and campaigns, currency conversion, an MCP server with provenance and a query sandbox, a history model, memory and an approval flow for writes. That is roughly what MIA is.

## Agent memory tools

`CLAUDE.md`/`AGENTS.md`, Claude's memory, mem0, basic-memory, Obsidian MCP servers, Letta and Zep give an agent memory. MIA's [memory](memory.md) is narrower: notes per project, next to that project's data, with revisions, size limits and an Obsidian export. If you only need memory, use one of those.

## When MIA is the wrong choice

- You will not run a server.
- You want dashboards or metrics computed for you: MIA computes none; your agent does.
- You want an agent that changes campaigns on its own: MIA always waits for a human.
- You need a connector checked only against the vendor's documentation (AdMob, Superwall, AppsFlyer, Adjust, Tenjin) for decisions today, or one that cannot be connected yet (Meta Ads, TikTok Ads, Adapty, the BigQuery bridge: no scheduled sync in this version) ([sources](connectors/README.md)).
- You need team roles or SSO: MIA has one administrator.
- You cannot use AGPL-3.0 software ([FAQ](faq.md#can-my-company-run-it-internally-without-publishing-anything)).
