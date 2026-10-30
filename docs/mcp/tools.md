# MCP tools

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §11.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

All data tools (except `catalog_*`) take a mandatory `project` field; its value is a project ID or (if permitted) `"portfolio"`. All tools have an `inputSchema` and an `outputSchema`. Structured content (`structuredContent`) and the text form of the same JSON are returned together. Annotations reflect actual behavior. ChatGPT treats a tool without `readOnlyHint` as a write; this hint is mandatory on read tools.

| Tool | Scope | Annotations | What it does |
|---|---|---|---|
| `mia_overview` | read | readOnly | Setup summary (portfolio): apps, connected sources, stream freshness, error and token expiry warnings, pending proposal count, MIA version |
| `projects_list` | read | readOnly | Projects: name, aliases, apps, connected source summary |
| `project_resolve` | read | readOnly | Finds the project from free text ("twitter video download" → Twitter Video Downloader). Fuzzy matching on name, alias, bundle/package name and repo name; if ambiguous, returns candidates and confidence information; it does not guess |
| `project_overview` | read | readOnly | The project's apps, bound sources and their freshness, campaign counts, repos, pending proposals, warnings |
| `catalog_list` | read | readOnly | List of tables and views: layer, description, grain, sources, freshness (filterable) |
| `catalog_describe` | read | readOnly | Columns (type, description, unit, source field), keys, example joins, warnings, sample rows |
| `sql_query` | read | readOnly | SQL in the sandbox; `params`, `max_rows`, `as_of`; result + provenance + `query_id` |
| `sql_page` | read | readOnly | Next page by `query_id` |
| `sync_status` | read | readOnly | Per source or stream: last pulls, cursors, errors, gaps, backfill progress |
| `entity_history` | read | readOnly | Field change history of an ad entity (`hist.ad_entity_changes`) |
| `live_entity_get` | read | readOnly, openWorld | Current entity state from the source API: campaign, ad set, ad, keyword. The result is also written to `hist`. |
| `source_query_ga4` | read | readOnly, openWorld | Runs a GA4 runReport or runFunnelReport definition (quota-budgeted); the result is written to `core.ga4_report_rows`; optionally added to the schedule |
| `repo_list` | read | readOnly | Repos connected to the project, last sync, default branch |
| `repo_tree` | read | readOnly | Directory tree (path-filtered, depth-limited) |
| `repo_search` | read | readOnly | ripgrep: regex, glob, context lines; limited results |
| `repo_read` | read | readOnly | File read (line range; size limit; binary files rejected) |
| `repo_log` | read | readOnly | Commit history (path-filtered). Example: "when did the paywall change" |
| `actions_capabilities` | read | readOnly | Platform × action type: whether it is enabled, guardrails, platform constraints (Meta 4 budget changes per hour, App campaign strategy lock…) |
| `actions_list` / `actions_get` | read | readOnly | Proposals and their statuses, execution results, audit log |
| `sync_request` | propose | idempotent | Priority re-pull for a stream or window (internal to MIA; does not write to the ad account) |
| `actions_propose` | propose | destructive: false (no effect without approval), openWorld | Records one or more write actions as a proposal. Returns: `proposal_id`, validation result, before/after diff, guardrail checks, panel link |
| `actions_cancel` | propose | idempotent | Cancels a pending proposal |

**Deliberately absent tool:** `actions_approve` / `actions_execute`. Approval is given only in the panel (U-02).
