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

> Status: pre-development (P0). The frozen blueprint is [docs/blueprint/mia-blueprint-v1.md](docs/blueprint/mia-blueprint-v1.md). This repository stays private until the pilot on BubiApps' own apps passes.

## Development

- Agents and contributors start with [AGENTS.md](AGENTS.md); the documentation map is [docs/README.md](docs/README.md).
- Plan and status: [TODO.md](TODO.md) (phases P0–P12, manual tasks); log: [RUNLOG.md](RUNLOG.md).
- Every gate runs through `infra/scripts/gate <command>`, e.g. `infra/scripts/gate next` and `infra/scripts/gate verify:batch` ([commands](docs/development/commands.md)).

## License

AGPL-3.0-only. Contributions require signing a CLA.
