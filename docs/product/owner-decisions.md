# Owner decisions and how the blueprint was produced

> Last updated: 2026-12-30 — site domain getmia.download; 2026-12-25 — approval point 2 (M43); 2026-12-23 — P23.04 (service initials removed, [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md)); 2026-12-21 — public-readiness plan (section "2026-12-21 — public-readiness round"); 2026-10-30 — P0.01 · Source: blueprint §0.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
| Project isolation | The main unit is the **project** (e.g. "Twitter Video Downloader"). Each project has its own apps (iOS/Android), data sources, repos and campaigns. The agent first finds the project, then works only with that project's data ([§3.4](project-isolation.md), U-09). |
| Additional sources (v1) | AdMob, AppLovin MAX, AppsFlyer/Adjust/Tenjin, Adapty/Superwall |
| Language | Everything in the repo is in English. This Turkish draft is translated after approval. |
| Website | getmia.download (landing and documentation) |

## 2026-12-21 — public-readiness round

The owner approved the CEO plan of 2026-12-21 (agent-first setup, a demo story, a brand system, a panel console, then the README and media built from real recordings; research and decisions in the [research pack](../research/public-readiness-2026-12/README.md)). Going public, publishing the image, the domain, registry and directory listings, permission emails and every post still need the owner's explicit approval each time. Work: phases P20–P25 in [TODO.md](../../TODO.md).

| Topic | Decision | Record |
|---|---|---|
| Plan | Approved as written, including its defaults that the owner did not change: three demo apps renamed, demo tried in a throwaway container and no "remove demo data" this round, README main line "Talk to your app data.", Home at `/` and Projects at `/projects` with one administrator, repository description and topics applied only when the repository goes public, a 60–90 s video without music, deferred items (hosted read-only demo, Product Hunt, paid listings, an extra second factor for large budget cuts) | [ADR-0059](../architecture/adr/0059-demo-story-rolling-window-local-repo-and-sandbox-platforms.md), [ADR-0060](../architecture/adr/0060-panel-information-architecture-home-activity-system.md), [ADR-0061](../architecture/adr/0061-readme-truth-gate-and-media-pipeline.md) |
| Source marks (S1, M08) | Real vendor logos, unmodified, in their official colours, static, in a "works with" context, with a trademark footnote; the Apple logo is never used (Apple sources are a text tile in the same tile shape); one flag switches every surface to the permission-free text variant | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md) |
| Approval over MCP (M31) | Option 1: an agent may send a single-use link to a per-action review page on MIA's own site, with re-authentication every time; MCP still has no approve tool (U-02) | [ADR-0044](../architecture/adr/0044-human-approval-over-mcp.md), task P16.01 |
| Printed link (M32) | Option 1: a client that cannot open MIA's page itself gets a printed single-use link; the key is typed on MIA's page, never in the chat | [ADR-0043](../architecture/adr/0043-secret-entry-through-url-elicitation.md), task P16.02 |
| Setup token (M33) | Option 2: the setup token comes only from `mia setup-token` and is never printed to logs; plus the token-less header helper `mia agent-header`, and the setup principal may read demo data while the install holds only demo data | [ADR-0058](../architecture/adr/0058-agent-header-helper-and-demo-reads-for-setup.md), [ADR-0045](../architecture/adr/0045-mcp-bootstrap-and-admin-scopes.md), task P16.03 |
| Agent memory writes (M40) | The TODO recommendation: new knowledge is written directly and labelled; a change to owner-confirmed text is held for review | [ADR-0052](../architecture/adr/0052-agent-memory-writes-direct-revisioned-labelled.md), task P18.01 |
| Figures in memory (M41) | The TODO recommendation: a figure is stored only with a date and a source | [ADR-0053](../architecture/adr/0053-figures-in-project-memory.md), task P18.02 |
| Logo (S3) | The judges' pick was rejected; the owner chose the nameplate: `M.I.A` in heavy condensed sans capitals with `MOBILE INTELLIGENCE AGENT` beneath, inside a double-ruled rectangle | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md) |
| Logo colour and square mark | After seeing the drawn draft (three brass variants, seven square reductions): the all-bone variant, with no brass in the logo, and the `M` alone inside the double rule for favicon, sidebar and avatar | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md), [draft](../research/public-readiness-2026-12/logo-v3/README.md), task P23.01 |
| Frozen blueprint | No objection to redacting the four rows that hold the initials of a real intelligence service, with refreshed integrity pins; nothing else in the frozen files changes | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md), task P23.04 |
| Palette and spelling (S6) | Ink `#0b1220`, paper `#f6f5f0`, one brass `#d2aa55` (brass text on light `#7f5c12`); violet retired. Prose writes "MIA"; drawn lockups write `M.I.A` with two stops and no trailing stop | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md) |
| Approval point 2 (M43, 2026-12-25) | Approved as built: the README, the hero, the logo files, the panel and the demo app names (Saffron Ladder, Cedar Ritual, Mossy Riddle). The judge scores stayed under the mean of 8 after the allowed two rounds; the owner accepts the built state, so G-JUDGE passes by the owner's choice | [scores and fixes](public-readiness-panel-polish-tasks.md), [launch polish](public-readiness-launch-polish-tasks.md), tasks P24.08, P25.10 |
| Sidebar brand (M43) | The panel sidebar keeps the nameplate, as built. The square mark stays for the favicon and the avatar. This replaces "sidebar" in the row "Logo colour and square mark" above | [ADR-0057](../architecture/adr/0057-brand-system-nameplate-and-source-marks.md), task P25.10 |
| Sources that cannot be connected yet (M43) | Meta Ads, TikTok Ads, Adapty and Firebase raw events go public marked "not yet"; making them connectable is roadmap work, not a condition of going public | [README](../../README.md), [source catalog](../connectors/README.md), task P25.23 |

## 2026-12-31 — README introduction

| Topic | Decision |
|---|---|
| Why MIA exists | The README says it under the introduction, as a coloured note: BubiApps is a mobile app publisher with more than 50 million downloads to date (the owner's figure), needed an in-house tool to analyze its data and shares it |
| Addresses | `getmia.download` and `bubiapps.com` stand under the logo |
| README length | The word share of the truth gate goes from 70% to 72% for this note; nothing else may use the room |
