# ADR-0042: The text footer quotes only the caveats of the columns a query references

> Last updated: 2026-12-08 — P14.23 (no count cap on a targeted footer); 2026-12-08 — P14.22 · Status: Accepted · Refines the text-form wording of U-03 ([invariants](../invariants.md)); the P14 default in [chat-readiness-tasks](../../product/chat-readiness-tasks.md#defaults-taken-where-docs-and-adrs-were-silent)

## Context
U-03 says every result served to an agent carries provenance: tables used, last pull time, restatement window and source caveats. `sql_query` quoted every pitfall of every touched table in the text footer (9 to 12 caveats, about 1-3k characters on the GA4, store install and vendor chart tables) on every call. The one caveat that mattered for a query (GA4 user counts are not additive) was lost among them, and MIA's own catalog notes were headed "source text, untrusted". The server runs `stateless_http`, so a once-per-session footer is impossible.

## Decision
- **Structured form unchanged in coverage:** `structuredContent.provenance.caveats` lists every caveat of every touched table, each with an `id` (`<table>#<n>`), its `columns`, `always` and `untrusted`. U-03 holds through it and through `catalog_describe`.
- **Targeted, deterministic text form:** a catalog pitfall may name the `columns` it concerns or be marked `always` (`warehouse/catalog`, published as `meta.datasets.pitfall_tags`). The compiler records the columns a query references (`Compiled.referenced`; `*` in a select list references every column, `count(*)` none). The text footer quotes the `always` caveats, the caveats tagged with a referenced column and a raw view's source caveat, then one line per table: `<table>: N more caveats (structuredContent, catalog_describe)`. The same query always gets the same footer; no session state is kept.
- **Labels:** catalog pitfalls are MIA's text and are headed `catalog notes (MIA)` (`untrusted: false`); connector and source text stays `caveats (source text, untrusted)`. Both are escaped and never executed (S-08).
- **Not additive and own LIMIT:** a `sum`/`avg` of a column whose `meta.columns.additivity` is `not_additive` or `overlaps_with:<x>` adds a warning that quotes the pitfall tagged with the column (else its description) right after the untrusted marker and in `warnings`; a result with exactly as many rows as the statement's own outermost LIMIT adds `limit_reached` and a note. Both quote documentation or state a count; nothing is computed (U-01, D-11).
- A tool that serves whole tables without SQL (no referenced columns known) still quotes every caveat.

## Alternatives
- **Once per session:** impossible with `stateless_http`, and a client that drops context would lose the caveat for good.
- **Quote every caveat, shorter:** still buries the relevant one and costs context on every call.
- **Quote untagged pitfalls too:** keeps the noise on tables that are not tagged yet; untagged pitfalls are counted, and tagging a pitfall makes it quoted.

## Consequences
- A pitfall nobody tagged would never be quoted in the text form, so every pitfall of every layer is tagged (P14.22 check) and `catalog:check` refuses an untagged one as well as bad tags (documented columns, exactly one of `columns` or `always`); a table-wide or unclear pitfall is `always`.
- A targeted text footer quotes every relevant note with no count cap (P14.23): the revenue join core.transactions with core.fx_rates has more than ten, and folding two of them hid a warning; it stays inside the mcp:budget token limit. Only an untargeted footer (columns unknown) still quotes at most 10 notes per kind and folds the rest into `+N more in structuredContent`.
- An older generation without `pitfall_tags` reads every pitfall as untagged.

## Enforcement
`backend/tests/unit/test_mcp_budget_render.py::test_footer_quotes_only_caveats_for_referenced_columns`, `backend/tests/unit/test_mcp_read_tools.py` (`test_footer_quotes_only_caveats_for_referenced_columns`, `test_sum_over_not_additive_column_warns`, `test_own_limit_reached_is_noted`), `backend/tests/gates/test_mcp_conformance.py` (escaped catalog note), `catalog:check`.
