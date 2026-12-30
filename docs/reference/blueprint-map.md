# Blueprint traceability map

> Last updated: 2026-10-30 — P0.01

Every section of the frozen blueprint ([mia-blueprint-v1.md](../blueprint/mia-blueprint-v1.md)) maps to the living document(s) that now own it. `docs:check` fails if a blueprint heading has no row here or a target is missing. Loss = 0 is the acceptance rule.

| Section | Title | Target | Complete |
|---|---|---|---|
| §0 | About this document | [docs/blueprint/README.md](../blueprint/README.md) | Yes |
| §0.1 | Purpose | [docs/product/overview.md](../product/overview.md) | Yes |
| §0.2 | ID rules | [docs/reference/ids.md](ids.md) | Yes |
| §0.3 | Source precedence | [AGENTS.md](../../AGENTS.md) | Yes |
| §0.4 | What this document deliberately leaves out | [docs/product/scope.md](../product/scope.md) | Yes |
| §0.5 | How this document was produced | [docs/product/owner-decisions.md](../product/owner-decisions.md) | Yes |
| §0.6 | Glossary | [docs/reference/glossary.md](glossary.md) | Yes |
| §1 | Product summary | [docs/product/overview.md](../product/overview.md) | Yes |
| §1.1 | Name, tagline, one sentence | [docs/product/overview.md](../product/overview.md) | Yes |
| §1.2 | Five promises | [docs/product/overview.md](../product/overview.md) | Yes |
| §1.3 | Who it is for | [docs/product/overview.md](../product/overview.md) | Yes |
| §1.4 | What MIA is not | [docs/product/overview.md](../product/overview.md) | Yes |
| §1.5 | Ownership and license | [docs/product/overview.md](../product/overview.md) | Yes |
| §2 | Market research: findings that affect decisions | [docs/product/market.md](../product/market.md) | Yes |
| §2.1 | Demand signals | [docs/product/market.md](../product/market.md) | Yes |
| §2.2 | Competitive map | [docs/product/market.md](../product/market.md) | Yes |
| §2.3 | Positioning | [docs/product/market.md](../product/market.md) | Yes |
| §2.4 | Why now | [docs/product/market.md](../product/market.md) | Yes |
| §2.5 | Unknowns from the research (to be closed by measurement) | [docs/product/market.md](../product/market.md) | Yes |
| §3 | Product philosophy and scope boundary | [docs/product/philosophy.md](../product/philosophy.md) | Yes |
| §3.1 | One-sentence principle | [docs/product/philosophy.md](../product/philosophy.md) | Yes |
| §3.2 | The line between normalization and computation | [docs/product/philosophy.md](../product/philosophy.md) | Yes |
| §3.3 | Where guidance to the agent ends | [docs/product/philosophy.md](../product/philosophy.md) | Yes |
| §3.4 | Project isolation (U-09, D-21) | [docs/product/project-isolation.md](../product/project-isolation.md) | Yes |
| §4 | User journeys (end-to-end acceptance flows) | [docs/product/user-journeys.md](../product/user-journeys.md) | Yes |
| §5 | Core question set and data coverage matrix | [docs/product/core-questions.md](../product/core-questions.md) | Yes |
| §6 | MVP (v1) scope | [docs/product/scope.md](../product/scope.md) | Yes |
| §6.1 | In v1 | [docs/product/scope.md](../product/scope.md) | Yes |
| §6.2 | Out of scope (not in v1) | [docs/product/scope.md](../product/scope.md) | Yes |
| §6.3 | Product and user experience invariants | [docs/architecture/invariants.md](../architecture/invariants.md) | Yes |
| §7 | System architecture | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.1 | Overview | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.2 | Components | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.3 | Process model | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.4 | Main data flows | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.5 | Network, ports and access | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.6 | Directory layout (data volume) | [docs/architecture/overview.md](../architecture/overview.md) | Yes |
| §7.7 | Technical invariants | [docs/architecture/invariants.md](../architecture/invariants.md) | Yes |
| §8 | Storage and data model | [docs/data/storage.md](../data/storage.md) | Yes |
| §8.1 | Why DuckDB + Parquet + SQLite (D-03) | [docs/data/storage.md](../data/storage.md) | Yes |
| §8.2 | Layers | [docs/data/storage.md](../data/storage.md) | Yes |
| §8.3 | Data invariants | [docs/architecture/invariants.md](../architecture/invariants.md) | Yes |
| §8.4 | Common columns (in every fact table) | [docs/data/core-tables.md](../data/core-tables.md) | Yes |
| §8.5 | `core` tables | [docs/data/core-tables.md](../data/core-tables.md) | Yes |
| §8.6 | `hist` layer | [docs/data/hist-layer.md](../data/hist-layer.md) | Yes |
| §8.7 | `link` layer | [docs/data/link-layer.md](../data/link-layer.md) | Yes |
| §8.8 | `meta` layer | [docs/data/meta-layer.md](../data/meta-layer.md) | Yes |
| §8.9 | Retention and size | [docs/data/storage.md](../data/storage.md) | Yes |
| §8.10 | Catalog and data dictionary | [docs/data/catalog.md](../data/catalog.md) | Yes |
| §9 | Connector framework | [docs/connectors/framework.md](../connectors/framework.md) | Yes |
| §9.1 | Contract | [docs/connectors/framework.md](../connectors/framework.md) | Yes |
| §9.2 | Pull loop | [docs/connectors/framework.md](../connectors/framework.md) | Yes |
| §9.3 | Errors and retries | [docs/connectors/framework.md](../connectors/framework.md) | Yes |
| §9.4 | Authentication types | [docs/connectors/framework.md](../connectors/framework.md) | Yes |
| §9.5 | Test infrastructure | [docs/connectors/testing.md](../connectors/testing.md) | Yes |
| §10 | Source catalog | [docs/connectors/README.md](../connectors/README.md) | Yes |
| §10.1 | Summary table | [docs/connectors/README.md](../connectors/README.md) | Yes |
| §10.2 | Common notes | [docs/connectors/README.md](../connectors/README.md) | Yes |
| §10.3 | C-01 RevenueCat | [docs/connectors/revenuecat.md](../connectors/revenuecat.md) | Yes |
| §10.4 | C-02 Adapty | [docs/connectors/adapty.md](../connectors/adapty.md) | Yes |
| §10.5 | C-03 Superwall | [docs/connectors/superwall.md](../connectors/superwall.md) | Yes |
| §10.6 | C-04 App Store Connect | [docs/connectors/app-store-connect.md](../connectors/app-store-connect.md) | Yes |
| §10.7 | C-05 Google Play | [docs/connectors/google-play.md](../connectors/google-play.md) | Yes |
| §10.8 | C-06 Firebase / GA4 (standard mode) | [docs/connectors/ga4.md](../connectors/ga4.md) | Yes |
| §10.9 | C-07 Firebase / BigQuery bridge (deep mode, optional) | [docs/connectors/bigquery-bridge.md](../connectors/bigquery-bridge.md) | Yes |
| §10.10 | C-08 Google Ads | [docs/connectors/google-ads.md](../connectors/google-ads.md) | Yes |
| §10.11 | C-09 Meta Ads | [docs/connectors/meta-ads.md](../connectors/meta-ads.md) | Yes |
| §10.12 | C-10 Apple Ads | [docs/connectors/apple-ads.md](../connectors/apple-ads.md) | Yes |
| §10.13 | C-11 TikTok Ads | [docs/connectors/tiktok-ads.md](../connectors/tiktok-ads.md) | Yes |
| §10.14 | C-12 AdMob | [docs/connectors/admob.md](../connectors/admob.md) | Yes |
| §10.15 | C-13 AppLovin MAX | [docs/connectors/applovin-max.md](../connectors/applovin-max.md) | Yes |
| §10.16 | C-14 AppsFlyer | [docs/connectors/appsflyer.md](../connectors/appsflyer.md) | Yes |
| §10.17 | C-15 Adjust | [docs/connectors/adjust.md](../connectors/adjust.md) | Yes |
| §10.18 | C-16 Tenjin | [docs/connectors/tenjin.md](../connectors/tenjin.md) | Yes |
| §10.19 | C-17 ECB exchange rates | [docs/connectors/ecb-fx.md](../connectors/ecb-fx.md) | Yes |
| §11 | MCP server | [docs/mcp/server.md](../mcp/server.md) | Yes |
| §11.1 | Protocol and connection | [docs/mcp/server.md](../mcp/server.md) | Yes |
| §11.2 | Authentication | [docs/mcp/server.md](../mcp/server.md) | Yes |
| §11.3 | Server instructions (`instructions`) | [docs/mcp/instructions.md](../mcp/instructions.md) | Yes |
| §11.4 | Query sandbox (S-02) | [docs/mcp/sandbox.md](../mcp/sandbox.md) | Yes |
| §11.5 | Tools | [docs/mcp/tools.md](../mcp/tools.md) | Yes |
| §11.6 | Prompts and resources | [docs/mcp/instructions.md](../mcp/instructions.md) | Yes |
| §11.7 | Audit and observability | [docs/mcp/server.md](../mcp/server.md) | Yes |
| §12 | Write actions and approval engine | [docs/writes/approval-engine.md](../writes/approval-engine.md) | Yes |
| §12.1 | Flow | [docs/writes/approval-engine.md](../writes/approval-engine.md) | Yes |
| §12.2 | v1 action catalog | [docs/writes/action-catalog.md](../writes/action-catalog.md) | Yes |
| §12.3 | Guardrails (S-05) | [docs/writes/guardrails.md](../writes/guardrails.md) | Yes |
| §12.4 | Security properties | [docs/writes/approval-engine.md](../writes/approval-engine.md) | Yes |
| §13 | GitHub integration | [docs/integrations/github.md](../integrations/github.md) | Yes |
| §14 | Panel | [docs/panel/panel.md](../panel/panel.md) | Yes |
| §14.1 | Principles | [docs/panel/panel.md](../panel/panel.md) | Yes |
| §14.2 | Setup wizard (first launch) | [docs/panel/panel.md](../panel/panel.md) | Yes |
| §14.3 | Information architecture | [docs/panel/panel.md](../panel/panel.md) | Yes |
| §15 | Security | [docs/security/threat-model.md](../security/threat-model.md) | Yes |
| §15.1 | Threat model (summary) | [docs/security/threat-model.md](../security/threat-model.md) | Yes |
| §15.2 | Security invariants | [docs/architecture/invariants.md](../architecture/invariants.md) | Yes |
| §15.3 | Secrets and keys | [docs/security/secrets.md](../security/secrets.md) | Yes |
| §16 | Installation, operations, backup and upgrade | [docs/operations/deployment.md](../operations/deployment.md) | Yes |
| §16.1 | Deployment | [docs/operations/deployment.md](../operations/deployment.md) | Yes |
| §16.2 | Backup and restore | [docs/operations/backup-restore.md](../operations/backup-restore.md) | Yes |
| §16.3 | Upgrade | [docs/operations/upgrade-diagnostics.md](../operations/upgrade-diagnostics.md) | Yes |
| §16.4 | Diagnostics | [docs/operations/upgrade-diagnostics.md](../operations/upgrade-diagnostics.md) | Yes |
| §17 | Performance and resource targets (NFR) | [docs/operations/performance.md](../operations/performance.md) | Yes |
| §18 | Technology stack, repo structure, critical paths | [docs/development/stack.md](../development/stack.md) | Yes |
| §18.1 | Stack (D-05) | [docs/development/stack.md](../development/stack.md) | Yes |
| §18.2 | Repo structure | [docs/development/stack.md](../development/stack.md) | Yes |
| §18.3 | Critical paths | [AGENTS.md](../../AGENTS.md), [.claude/rules/](../../.claude/rules/) | Yes |
| §18.4 | Code rules (summary; details in `docs/development/conventions.md`) | [docs/development/conventions.md](../development/conventions.md) | Yes |
| §18.5 | Environments | [docs/development/setup.md](../development/setup.md) | Yes |
| §18.6 | CI/CD | [docs/development/ci.md](../development/ci.md) | Yes |
| §19 | Verification strategy and gates | [docs/development/verification.md](../development/verification.md) | Yes |
| §19.1 | Layers (blueprint-system v3) | [docs/development/verification.md](../development/verification.md) | Yes |
| §19.2 | Scenario registry | [docs/development/gates.md](../development/gates.md) | Yes |
| §19.3 | Gates and their evidence | [docs/development/gates.md](../development/gates.md) | Yes |
| §20 | Open source governance, versioning, release | [docs/product/open-source.md](../product/open-source.md) | Yes |
| §21 | getmia.download and launch | [docs/product/launch.md](../product/launch.md) | Yes |
| §21.1 | Site | [docs/product/launch.md](../product/launch.md) | Yes |
| §21.2 | Launch sequence (undated) | [docs/product/launch.md](../product/launch.md) | Yes |
| §22 | Invariants index | [docs/architecture/invariants.md](../architecture/invariants.md) | Yes |
| §23 | Decisions (ADR seeds) and deferred decisions | [ARCHITECTURE.md](../../ARCHITECTURE.md) | Yes |
| §23.1 | Decisions | [docs/architecture/adr/](../architecture/adr/), [ARCHITECTURE.md](../../ARCHITECTURE.md) | Yes |
| §23.2 | Deferred decisions and their triggers | [ARCHITECTURE.md](../../ARCHITECTURE.md) | Yes |
| §24 | Phases and transition gates (undated; dependency order only) | [TODO.md](../../TODO.md) | Yes |
| §24 P0 | Foundation, gates and desk spikes | [TODO.md](../../TODO.md) | Yes |
| §24 P1 | Core platform · *Critical path* | [TODO.md](../../TODO.md) | Yes |
| §24 P2 | Panel shell and setup wizard | [TODO.md](../../TODO.md) | Yes |
| §24 P3 | MCP core · *Critical path* | [TODO.md](../../TODO.md) | Yes |
| §24 P4 | Connector wave 1 (critical for the pilot) · *Critical path* | [TODO.md](../../TODO.md) | Yes |
| §24 P5 | Connector wave 2: analytics and ad revenue | [TODO.md](../../TODO.md) | Yes |
| §24 P6 | Connector wave 3: revenue alternatives, TikTok and MMPs | [TODO.md](../../TODO.md) | Yes |
| §24 P7 | Link layer and automatic assignment | [TODO.md](../../TODO.md) | Yes |
| §24 P8 | GitHub integration | [TODO.md](../../TODO.md) | Yes |
| §24 P9 | Approved write engine · *Critical path* | [TODO.md](../../TODO.md) | Yes |
| §24 P10 | Remote access and OAuth | [TODO.md](../../TODO.md) | Yes |
| §24 P11 | Pilot: BubiApps's own apps · *Critical path* | [TODO.md](../../TODO.md) | Yes |
| §24 P12 | Open source launch preparation | [TODO.md](../../TODO.md) | Yes |
| §25 | Manual tasks and external dependencies | [TODO.md](../../TODO.md) | Yes |
| §26 | Spikes (assumptions to validate) | [docs/reference/spikes.md](spikes.md) | Yes |
| §27 | Risks | [docs/reference/risks.md](risks.md) | Yes |
| §28 | Open questions for the product owner | [TODO.md](../../TODO.md) | Yes |
| §29 | Bibliography | [docs/reference/bibliography.md](bibliography.md) | Yes |
