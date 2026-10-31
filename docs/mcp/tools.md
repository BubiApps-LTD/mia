# MCP tools

> Last updated: 2026-10-31 — P3.17 · Source: blueprint §11.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

All data tools (except `catalog_*`) take a mandatory `project` field; its value is a project ID or (if permitted) `"portfolio"`. All tools have an `inputSchema` and an `outputSchema`. Structured content (`structuredContent`) and the text form of the same JSON are returned together. Annotations reflect actual behavior. ChatGPT treats a tool without `readOnlyHint` as a write; this hint is mandatory on read tools. Every result carries `provenance` first and `untrusted` second: the columns or fields that hold source or repo text (S-08, [untrusted data](server.md#untrusted-data)).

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

## Read tools as built (P3.07)

`mia.mcp.read_tools` registers the first ten read tools of the table (`mia_overview` to `entity_history`) on the server in `mia.app.create_app`; the logic is `mia.mcp.reader.ReadService`. The panel's Data page (P2.08) uses the same service: `ReadService.query` is `sql_query` without the token budget and paging, and `ReadService.gaps` lists the `meta.gaps` records of a scope.

- **Contract:** every tool has `inputSchema`, `outputSchema` (pydantic models) and the annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`. The token needs the `read` scope. `project_overview`, `sql_query`, `sql_page`, `sync_status` and `entity_history` require `project` (a project ID or `"portfolio"`, which only a token for all projects may use); `catalog_describe` takes an optional `project` for sample rows. `mia_overview`, `projects_list`, `project_resolve` and `catalog_list` show only the projects, connections and sources the token may read.
- **Provenance first (U-03):** the JSON tools return `structuredContent` and the same JSON as text, `provenance` first (what was read and when). `sql_query`, `sql_page` and `entity_history` return a result page (`mia.mcp.budget`): text = provenance line + CSV page, `structuredContent` = the page's structured form.
- **Sources:** the project model, schedule, jobs and gaps come from `state.sqlite`; tables, catalog (`meta.datasets`, `meta.columns`) and pulls (`meta.pulls`) from the published generation through the query worker. A table's freshness is the last complete pull of the `<source>/<stream>` entries in its catalog `sources` (in project scope only the sources bound to the project); tables built from MIA's own state carry the generation's publish time; caveats are the table's catalog pitfalls until `meta.caveats` exists.
- **`project_resolve`:** matches the text against name, aliases, project ID, `store_app`/`mmp_app` selectors (bundle or package names) and `repo` selectors: exact, word-prefix, run-together and spelling matches give a confidence 0..1. Status `resolved` only when the best project is confident and clearly ahead of the next; otherwise `ambiguous` with up to five candidates, or `no_match`. It never guesses.
- **`sql_query`:** compiled for the scope (`mia.mcp.sandbox.compiler`), run in the worker with the sandbox timeout (`timeout_s`, 30 s default, 120 s max), `max_rows` 10,000 by default (at most 100,000). `params` fill `$1…` (list) or `$name` (object) placeholders with literals built by the SQL parser, keeping an `EXPLAIN [ANALYZE]`, `DESCRIBE` or `SUMMARIZE` keyword (P3.17); `?` is refused. `as_of` is refused until the hist rewrite exists (P7.06). `sql_page` opens a `query_id` only with the same token, project and permission version.
- **`catalog_describe` samples:** three rows of the project through the compiler, so `hash` columns come back hashed and `hide` columns are left out ([exposure policy](sandbox.md), S-10). A table outside the token's table access is not listed by `catalog_list` and refused by `catalog_describe`.
- **`entity_history`:** reads `hist.ad_entity_changes` in the project scope; while the warehouse has no such table it returns an empty page with a warning.
- **Warnings (J-09):** `mia_overview` and `project_overview` warn for a connection that is not `active`; for `auth_error` the warning says the source rejected the credential, so its streams are stopped and their data ends at the last successful pull until the credential is renewed. "last job failed" is warned only while a stream's most recent finished job (by `finished_at`, then job ID; not enqueue order) failed (a later finishing successful job clears it). Both tools report only the current failure state: `failed_jobs` counts the failed jobs of streams whose most recent finished job failed (since their last `done` job), and `sync_status` shows a stream's `last_error` text (untrusted data) only while it is failing (`null` once a later job is `done`); its job counts (`jobs`, full history), gaps and overdue `next_due` stay.
- **Pending proposals** are reported as 0 until proposals exist (P9).
- Acceptance: `backend/tests/unit/test_mcp_read_tools.py` (demo data in a published generation, real socket, issued tokens).
