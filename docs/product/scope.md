# MVP (v1) scope

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §0.4, §6.1, §6.2 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## What this document deliberately leaves out

- **No calendar, dates or time estimates.** Phases are ordered only by dependency.
- **No model or account names.** Which agent does which task lives in the `/faz` workflow.
- **No metric formulas.** Definitions such as ROAS, LTV and CPI are not MIA's job (U-01). The document only describes where the raw data lives.
- **No attribution setup recipes.** Ready-made code recipes for Meta Install Referrer, AdServices or identity matching are not provided. MIA provides the data; the agent finds the gaps by inspecting the linked repo and current official sources, and recommends fixes to the user (D-09).

## In v1

- A single Docker image: backend, MCP server, panel, scheduler and CLI.
- All 17 sources in [§10](../connectors/README.md) (C-01…C-17). TikTok is only for users who have a company account ([§10.13](../connectors/tiktok-ads.md)).
- Raw (Parquet) + normalized (DuckDB) + history + link layers, data dictionary.
- MCP: read tools, sandboxed SQL, live entity reads, GA4 on-demand reports, repo tools, proposal tools, optional prompts.
- Approved writes: 4 action families × 4 ad networks ([§12.2](../writes/action-catalog.md)).
- Connecting and reading GitHub repos.
- Panel: setup wizard, sources, apps, data explorer, approvals, MCP, settings.
- Demo mode (synthetic data).
- Backup, restore and upgrade.
- OAuth 2.1 support for claude.ai and ChatGPT (P10).
- getmia.download landing page and documentation (P12).

## Out of scope (not in v1)

| Topic | Reason | Deferred? |
|---|---|---|
| Metrics, dashboards, scores, forecasts | U-01 | No; by philosophy, this will never exist |
| LLM chat in the panel | Product owner decision | No |
| Notifications and alerts | Product owner decision | No |
| MIA SDK and event collector | Product owner decision | No |
| Multiple users, roles, multi-tenancy | Product owner decision (single person) | Yes, [§23.2](../../ARCHITECTURE.md) |
| Hosted MIA | The license keeps the door open; not v1 | Yes, [§23.2](../../ARCHITECTURE.md) |
| Creating campaigns, ads and creatives | Risk and scope | Yes, [§23.2](../../ARCHITECTURE.md) |
| Using ClickHouse, Postgres or BigQuery as the primary storage | D-03 | Yes, [§23.2](../../ARCHITECTURE.md) |
| Additional ad networks such as Unity Ads, ironSource, Mintegral | Community contribution | Open through the Connector SDK |
| Ready-made attribution code recipes | D-09 | No |
