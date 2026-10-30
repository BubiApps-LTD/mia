# Market research

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §2.1, §2.2, §2.3, §2.4, §2.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Demand signals

- `iosdevmax/mobile-ads-agent`, a single-commit draft (Google Ads + Apple Ads + RevenueCat + Firebase/BigQuery, Claude Code slash commands), got 50 stars in a short time. People are looking for exactly this combination.
- Supermetrics, a paid product, released its own MCP server in April 2026. The market leader is turning toward "data for agents".
- Platforms are publishing official MCP servers one by one: Google Ads (read-only, GAQL), Meta Ads (April 2026, open beta), RevenueCat, Google Analytics (experimental), BigQuery. Ad management with agents has become mainstream.

## Competitive map

| Option | What it does | Gap |
|---|---|---|
| Supermetrics, Windsor, Funnel, Coupler | Multi-source marketing data, now with MCP too | Paid; data passes through a third party's servers; not mobile-specific (no store, RevenueCat or code) |
| Official platform MCPs | A single platform | No cross-source joining; the question "day-7 revenue of this ad set on Meta" cannot be answered |
| Community MCPs (ASA, TikTok, ASC) | A single platform | Most are poorly maintained; no joining |
| Airbyte, dlt | General ETL | No mobile-specific schema, MCP, approved writes or code context; Airbyte's self-host installation is heavy |
| mobile-ads-agent | Closest as an idea | Single commit; BigQuery and Google Cloud required; narrow source coverage |
| MMPs (AppsFlyer, Adjust, Tenjin) | Attribution + cost | Paid tiers; data on their servers; no MCP; no code |

## Positioning

**"Self-hosted, mobile-native, MCP-first growth data layer."** MIA fills the only product category that has no competitor on the open-source side: a data layer specific to mobile apps that runs on your own server, opens to agents through a single MCP, and can perform approved writes.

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
