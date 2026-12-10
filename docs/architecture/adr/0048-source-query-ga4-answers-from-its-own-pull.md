# ADR-0048: source_query_ga4 answers from its own pull

> Last updated: 2026-12-10 — P15.18 · Status: Accepted · Amends [ADR-0037](0037-coalesced-warehouse-publishing.md) ("source_query_ga4 calls Publisher.publish and reads back"); keeps U-01, U-03, U-09, S-08, S-10 and T-01 ([tools](../../mcp/tools.md#source_query_ga4-as-built-p502), [GA4](../../connectors/ga4.md))

## Context
In the 2026-12-09 pilot chat test a `source_query_ga4` funnel came back as a `publish_pending` error although the pull was in the lake. The tool built its page only from the published warehouse: it started a full rebuild after the pull and waited for what was left of its 40 s call budget, while a pilot rebuild takes 4 to 7 minutes. The handle's `read_sql` then returned an empty, error-free page until the publish landed, so the agent answered with a different funnel than the owner asked for.

For one pull, `hist.ga4_report_rows_versions` is a pure projection of the raw rows (`warehouse/sql/hist/ga4_report_rows_versions.sql`: `dimensions_json` renamed `dimensions`, `value` cast to `DECIMAL(38, 9)`), and the connector holds those rows in memory when it writes the pull.

## Alternatives (options considered)
- **(A) Answer from the call's own pull (chosen):** the connector returns the rows it wrote; the tool projects them like the hist model and pages them through `ReadService.rows_page` with that relation's provenance and caveats, naming the lake pull while it is unpublished; the publish runs in the background. Pros: the agent always gets its answer within the call; the published read later returns the identical rows. Cons: a second projection of the hist columns must stay equal to the model (held by the regression test).
- **(B) A faster partial publish of only the GA4 models.** Rejected: publishing is one generation of the whole warehouse (ADR-0022); a partial generation breaks the published-generation model.
- **(C) Keep the handle and wait longer.** Rejected: MCP clients time out at 60 s.

## Decision
**Accepted:** (A).
- `Ga4Connector.pull_agent_report_to_lake` returns `AgentPull(record, batch)`: the exact Arrow batch it passed to `write_pull` (also for an unchanged pull, V-08, identical by content hash).
- `mia.warehouse.agent_pull.pull_rows` projects that batch with the hist model's own expressions in an in-memory DuckDB (no database file, no agent SQL; T-01): `RESULT_COLUMNS`, `value` as `DECIMAL(38, 9)`, ordered by `source_date`, `dimensions`, `metric`. Nothing is computed (U-01).
- `ReadService.rows_page` applies the generation's `mcp_exposure` of the relation (table refusal, `hide`, `hash`; S-10) and takes `pending` (pull id, pull time, raw relation): the provenance summary and `provenance.answer` then say "this answer: lake pull <pull_id> (raw.ga4__agent_reports), pulled <time>, not yet in a published warehouse generation", with the catalog caveats of `hist.ga4_report_rows_versions` kept (U-03).
- The call starts the publish and never waits for it. `report.published` is true only when that publish had finished before the page was built; `report.read_sql` reads the same rows from `hist.ga4_report_rows_versions` once published. While publishing is on backoff the page carries a warning with the classified reason and retry time. The `publish_pending` and `pulled_not_published` errors are removed.
- **Owner default (P15.18 question):** a GA4 property bound to more than one project is refused before any request. The warehouse assigns such a property's rows to no project (`project_id` NULL), so the published read would be empty in project scope; the in-session page must never show rows the published warehouse hides (U-09).

## Consequences
- Tests that asserted the old contract (`publish_pending` handle, `pulled_not_published` error) were changed because the requirement changed; the RUNLOG row of P15.18 records it.
- A test or client that reads the warehouse right after a call must wait for the publish (`sync_status`, or `Ga4QueryService.published()` in tests).

## Enforcement
`backend/tests/unit/test_ga4_live_funnel.py::test_a_held_publish_still_answers_with_the_pulls_own_rows` (red before the fix: `publish_pending`, no rows) asserts the page while the publish is held and that the published `read_sql` rows equal the page's rows in order; `test_a_property_bound_to_two_projects_is_refused_before_any_request`; `mcp:conformance` and `isolation:test`.
