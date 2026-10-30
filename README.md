# MIA (Mobile Intelligence Agent)

**All your app growth data. One MCP. Your server.**

MIA is a self-hosted, open-source data layer for mobile app developers. It pulls data from these sources into a local, versioned DuckDB + Parquet store on your own server:

- **Ads:** Google Ads, Meta, Apple Ads, TikTok
- **Revenue:** RevenueCat, Adapty, Superwall
- **Stores:** App Store Connect, Google Play
- **Analytics:** Firebase / GA4
- **Ad revenue:** AdMob, AppLovin MAX
- **Attribution (MMPs):** AppsFlyer, Adjust, Tenjin

Each project is linked to its GitHub repositories. Any AI agent (Claude, ChatGPT, Cursor, Codex…) reaches all of this through a single MCP server.

- **MIA does not compute metrics.** Your agent does the analysis. MIA delivers complete, historical, provenance-tagged data.
- **Human-approved writes.** Your agent can propose ad changes (pause, budget, bid, keywords, countries). MIA applies them only after you approve each one in the panel, within guardrails, and verifies the result.
- **Project isolation.** Ask about "my Twitter video downloader app" and the agent only sees that project's data.

> Status: pre-development. The blueprint is in `docs/blueprint/`. This repository stays private until the pilot on BubiApps' own apps passes.

## License

AGPL-3.0-only. Contributions require signing a CLA.
