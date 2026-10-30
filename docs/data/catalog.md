# Catalog and data dictionary

> Last updated: 2026-10-30 — P0.01 · Source: blueprint §8.10 ([frozen copy](../blueprint/mia-blueprint-v1.md))

- Every `core`, `hist`, `link` and `meta` table is documented by a `warehouse/catalog/<table>.yaml` file: description, grain, key, columns (description + unit + source field), join recipes, known pitfalls.
- `catalog:check` gate: undocumented columns are not allowed.
- The catalog is exposed in MCP through `catalog_list` and `catalog_describe`, and in the panel through the data explorer.
- **Join recipes** contain no business metric formulas. They only show which tables are joined on which keys. Example: "`core.revenue_events` ↔ `link.attribution_claims` ↔ `core.ad_campaigns`, via `user_key` and `campaign_id`".
