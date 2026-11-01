# MCP tools

> Last updated: 2026-10-31 — P8.02 · Source: blueprint §11.5 ([frozen copy](../blueprint/mia-blueprint-v1.md))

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
| `source_query_ga4` | read | readOnly, openWorld | Runs a GA4 runReport or runFunnelReport definition (quota-budgeted); the result is written to `core.ga4_report_rows`; optionally added to the schedule (built in P5.02, [below](#source_query_ga4-as-built-p502)) |
| `repo_list` | read | readOnly | Repos connected to the project, last sync, default branch |
| `repo_tree` | read | readOnly | Directory tree (path-filtered, depth-limited) |
| `repo_search` | read | readOnly | ripgrep: regex, glob, context lines; limited results |
| `repo_read` | read | readOnly | File read (line range; size limit; binary files rejected) |
| `repo_log` | read | readOnly | Commit history (path-filtered). Example: "when did the paywall change" |
| `actions_capabilities` | read | readOnly | Platform × action type: whether it is enabled, guardrails, platform constraints (Meta 4 budget changes per hour, App campaign strategy lock…) |
| `actions_list` / `actions_get` | read | readOnly | Proposals and their statuses, execution results, audit log |
| `sync_request` | propose | idempotent | Priority re-pull for a stream or window (internal to MIA; does not write to the ad account). Built for repositories in P8.02 ([below](#sync_request-as-built-p802)) |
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

## source_query_ga4 as built (P5.02)

`mia.mcp.ga4_tool` registers the tool in `mia.app.create_app` (logic `Ga4QueryService`); connector side in [GA4](../connectors/ga4.md#source_query_ga4-p502).

- **Contract:** `inputSchema`/`outputSchema` (the result page of `sql_query` plus `report`); annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: false` (every run spends GA4 quota and writes a new pull), `openWorldHint: true`. Needs the `read` scope and one `project` the token may read; `portfolio` is refused. The property is one of the project's `ga4_property` bindings (`property_id` when it has several); a connection on `auth_error` is refused.
- **Input:** `definition` (a report: up to 9 dimensions, 1 to 10 metrics, optional `dimension_filter`; a funnel: 2 to 10 `steps` with a GA4 funnel filter each, at most one breakdown dimension, `open_funnel`), a range (`start_date`/`end_date` before today, or `last_days` ending yesterday; at most 366 days) and `limit` (10,000 rows, at most 100,000; a larger answer is refused, never cut); or `saved_report_id`. `save` keeps the definition, `schedule` true/false puts it on or off the daily `agent_reports` pull. With neither a definition nor a saved id the tool lists the project's saved definitions and calls nothing.
- **Result:** the answer is written as one lake pull, the warehouse is rebuilt and published, and the page is read back from `core.ga4_report_rows` through the query worker and compiler: provenance first, the token budget (8k default, 20k max) and a `query_id` for `sql_page` (U-03). `report` names the `report_def_id`, range, pull, saved/scheduled state and the GA4 quota tokens the tool spent on the property today and this hour.
- **Quota protection:** see [GA4](../connectors/ga4.md#source_query_ga4-p502); a refusal is a tool error naming the wait, and no request is sent.
- Acceptance: `backend/tests/unit/test_ga4_source_query.py`; `mcp:conformance` checks the annotations and the refusal without a bound property.

## sync_request as built (P8.02)

- **Contract:** `backend/mia/mcp/sync_tool.py`; annotations `readOnlyHint: false` (it changes MIA's own copy), `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: true` (it reaches GitHub). Needs the `propose` scope and one `project` the token may use; `portfolio` is refused (U-09).
- **Input:** `project`, `repo` (a repository bound to the project, `owner/name`, case-insensitive) and optional `log_depth` (commits kept for `repo_log`, 1..10,000; default 500). A repository bound only to another project is refused as not bound.
- **Effect:** the repository is fetched from GitHub now as a manual-priority `repo_sync` job (an hourly job already queued for it is taken over); the job is recorded like the scheduler's, so `sync_status` shows it, and the hourly clock restarts. See [GitHub](../integrations/github.md#implementation).
- **Result:** `provenance` first, `untrusted` (`repo.error`), `repo`: `status`, `branch`, `head_commit`, `commits`, `log_depth`, `synced_at`, `attempted_at`, `error` (git output, redacted and escaped onto one line). Stream and window re-pulls are not built yet.
