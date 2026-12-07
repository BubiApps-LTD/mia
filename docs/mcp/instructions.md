# MCP server instructions, prompts and resources

> Last updated: 2026-12-07 — P14.07 (unbuilt tables, restatement window); 2026-11-27 — P11.46 · Source: blueprint §11.3, §11.6 ([frozen copy](../blueprint/mia-blueprint-v1.md))

## Server instructions (`instructions`)

The instruction text in the `server/discover` response lives in the `mia/mcp/instructions.md` file (English, ≤ 2,500 tokens). Content headings:

1. **What MIA is and is not:** A data layer; it does not compute metrics; all computation is done by you (the agent).
2. **How to start:** Find the project the user mentions with `project_resolve` (if you are not sure, show the options with `projects_list` and ask) → `project_overview` → `catalog_list` → `catalog_describe` (a table with `in_generation: false` cannot be queried yet; `not_built_reason` says why) → `sql_query`. Pass `project` in every call. If you need to compare multiple projects, request `scope: "portfolio"` and tell the user.
3. **Provenance discipline:** In your answer, state the tables you used, the last pull time and the `meta.caveats` warnings. If a needed source is stale, call `sync_request` and poll `sync_status` a bounded number of times instead of looping (P11.46).
4. **Time and money:** `source_date`/`source_tz` differences; currencies may be mixed, convert them yourself with `core.fx_rates`.
5. **Restatement and maturity:** The last N days can change at the source (the table's `restatement_window` in `catalog_describe`). Revenue of new cohorts has not accumulated yet; state this explicitly when you draw conclusions.
6. **Attribution and capabilities:** `link.attribution_claims` can contain multiple claims for one user; MIA does not arbitrate. Before you answer a question, check `meta.capabilities`: which question type (aggregate / per user / none) can be answered with which source. If the data does not support a question, say so explicitly; do not present an observation as causation. (As built, P5.06: the section names the table's columns and statuses; see [meta layer](../data/meta-layer.md#metacapabilities-as-built-p506).)
7. **Matching problems:** If identity or attribution matching is weak, show the reason in the data, inspect the app's connected repo (`repo_*`), research the relevant platform's **current official documentation**, and give the user current, actionable instructions to fix their setup. MIA has no fixed recipe document.
8. **Writes:** First read the current state with `live_entity_get`. Respect the `actions_capabilities` limits. Attach the rationale and evidence queries with `actions_propose`. Approval is given only by a human, in the panel; do not ask for approval, do not simulate approval.
9. **Code:** For a funnel or paywall question, inspect the code of the relevant screen with `repo_search`/`repo_read`; give file and line references.
10. **Limits:** Query timeout, row limit, GA4 quota; for large results, do the aggregation or filtering in SQL.

**As built (P3.03):** the file uses these ten titles, in this order, as its `## ` headings; `mia.mcp.server.load_instructions` reads it from the package and `build_server` passes it to `MCPServer`, so the text arrives in the 2025-11-25 `initialize` result and in the 2026-07-28 `server/discover` result. Acceptance: `backend/tests/unit/test_mcp_instructions.py`.

The instruction text contains no rule tables, no threshold values and no fixed decision sentences of the "turn it off in this case" type ([§3.3](../product/philosophy.md)). `instructions:lint` checks this with a list of forbidden patterns.

## Prompts and resources

- **Resources:**
  - `mia://catalog` (catalog summary, Markdown)
  - `mia://caveats` (all source caveats)
  - `mia://projects/{project_id}` (project card: apps, IDs, bound sources, repos)
- **Prompts (optional starter templates; D-11):** `growth_review`, `adset_triage`, `funnel_investigation`, `country_expansion`, `keyword_opportunities`, `attribution_health`. Each prompt gives the agent a **method**: which tables to look at, which warnings to check, when to do code review, reading the live state before creating a proposal. **They contain no formulas, thresholds or ready-made decisions** ([§3.3](../product/philosophy.md)). `instructions:lint` checks these too.

**As built (P3.08):** `mia.mcp.resources` registers the three resources as Markdown (`text/markdown`), each starting with its provenance line (U-03) and requiring the token's `read` scope. `mia://catalog` renders `catalog_list` grouped by layer; `mia://caveats` lists the catalog pitfalls of every table (until `meta.caveats` exists); `mia://projects/{project_id}` renders `project_overview` and follows U-09 (a restricted token reads only its own projects; `portfolio` is refused). The six prompts are packaged text files `mia/mcp/prompts/<name>.md` with one optional `project` argument; the rendered user message names the project or asks the agent to resolve it first. `prompts/list`, `resources/list` and `resources/templates/list` are ordered by name. Acceptance: `backend/tests/unit/test_mcp_resources.py`.
