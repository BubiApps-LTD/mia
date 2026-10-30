# Owner decisions and how the blueprint was produced

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §0.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

The following were done, in order, in the conversation thread:

1. Market and tool research: Supermetrics and alternatives, official and community MCP servers, open-source ETL tools.
2. BigQuery cost analysis.
3. Evaluation of the open-source product idea.
4. 4 rounds of questions with the product owner (16 decisions).
5. 4 parallel research tracks: ad networks; store and revenue platforms; analytics, ad revenue and MMPs; MCP, DuckDB and GitHub. More than 230 official documentation calls were made in total.

The product owner's decisions:

| Topic | Decision |
|---|---|
| Name | MIA (Mobile Intelligence Agent). the initials of a national intelligence service are not used (US 50 U.S.C. §3513, trademark registration, platform reviews, trust message). |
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
| Project isolation | The main unit is the **project** (e.g. "Twitter Video Downloader"). Each project has its own apps (iOS/Android), data sources, repos and campaigns. The agent first finds the project, then works only with that project's data ([§3.4](project-isolation.md), U-09). |
| Additional sources (v1) | AdMob, AppLovin MAX, AppsFlyer/Adjust/Tenjin, Adapty/Superwall |
| Language | Everything in the repo is in English. This Turkish draft is translated after approval. |
| Website | getmia.dev (landing and documentation) |
