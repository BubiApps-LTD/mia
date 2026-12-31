# Changelog

All notable changes to MIA are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). A change of a connector's pinned source API version gets its own heading, "Connector API versions", in the release it ships in.

## [Unreleased]

## [0.1.0] - 2026-12-31

The first release. The sources Meta Ads, TikTok Ads, Adapty and Firebase raw events (BigQuery) are built but cannot be connected yet.

### Added

- One container and one data folder: DuckDB + Parquet lake with write-once raw pulls, a rebuildable warehouse (`core`, `hist`, `link`, `meta`) and published generations, with `mia init`, `mia doctor`, `mia demo`, `mia rebuild-warehouse`, `mia backup` and `mia restore`.
- Connectors for 17 sources: RevenueCat, Adapty, Superwall, App Store Connect, Google Play, Firebase / GA4 (standard and BigQuery deep mode), Google Ads, Meta Ads, Apple Ads, TikTok Ads, AdMob, AppLovin MAX, AppsFlyer, Adjust, Tenjin and ECB reference FX rates; GitHub repositories per project.
- An authenticated MCP server (bearer tokens, OAuth for remote clients) with read tools, a sandboxed read-only SQL tool, repo tools and proposal tools; provenance on every result and project-scoped tokens.
- Ad changes proposed by an agent and applied only after a per-action approval in the panel, within guardrails, with a staleness check and read-back; the master switch is off by default.
- The panel: setup wizard with demo mode, projects and apps, source cards, repositories, proposals, MCP tokens and settings.
- Public repository files: README with a three-step install, CONTRIBUTING with the connector guide, Code of Conduct, security policy, issue and pull request templates and this changelog.
- A docs-verified label for the connectors not yet checked on a real account (AdMob, Meta Ads, TikTok Ads, Adapty, Superwall, AppsFlyer, Adjust, Tenjin, BigQuery bridge) in the source catalog, README, site and panel, and a connector report issue form.
- `mia reset-password` for a forgotten panel admin password (`docker exec -it mia mia reset-password`): prompts twice without echo, signs out every panel session and keeps two-factor sign-in; the sign-in page names the command.

### Changed

- The panel opens on Home at `/` (what needs you, agent activity, freshness per project and source, memory changes). The Projects list moved to `/projects`; update a bookmark of `/` that meant the project list. This note stays for one release.
- A project's tabs are Overview, Memory, Sources, Apps & code and Settings; Repositories and SKAN are sections of Apps & code at the same URLs. The Overview shows sources, code, memory and approvals at a glance, a Ready list and questions to copy for your agent. Connections are grouped by state; a connection page shows its last runs and one fix for a failing key or feed, and `connection_get` returns the same `recent_runs`. Memory history shows an inline diff by default. The Memory tab has Notes, Brief, Runlog and History views; History lists the project's memory changes across notes with a link to each diff. A save conflict shows only the changed lines, with both full texts in a disclosure. The Data page's project scope is the sidebar's project switcher.
- The one-line `docker run` keeps the master key in the key volume `mia-keys` (`-v mia-keys:/keys`); MIA creates it on the first start. A compose install keeps the file secret `mia_master_key` beside `deploy/compose.yaml` as before, so it upgrades with the same command and the same key: `deploy/install.sh` creates that file, a source checkout creates it by hand ([ADR-0062](docs/architecture/adr/0062-compose-keeps-the-file-secret-key-volume-is-the-docker-run-path.md)). MIA never generates a new key over saved credentials.

### Security

- Credentials envelope-encrypted under a master key kept outside the data volume, never shown again after saving; no telemetry, and every outbound call limited to the connector's domain allowlist.

[Unreleased]: https://github.com/BubiApps-LTD/mia/compare/v0.1.0...main
[0.1.0]: https://github.com/BubiApps-LTD/mia/releases/tag/v0.1.0
