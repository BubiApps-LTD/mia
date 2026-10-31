# `meta` layer

> Last updated: 2026-10-31 — P1.07 · Source: blueprint §8.8 ([frozen copy](../blueprint/mia-blueprint-v1.md))

| Table | Contents |
|---|---|
| `meta.datasets` | Tables and views: description, grain, keys, sources, layer (plus join recipes, pitfalls, restatement window and the catalog file); loaded from `warehouse/catalog` on every build ([catalog](catalog.md)) |
| `meta.columns` | Column dictionary: type, description, unit, example, `vendor_computed`, equivalent source field name, **`additivity`** (`sum_safe` / `not_additive` / `overlaps_with:<column>`; a documentation property, not a calculation), **`pii_class`** (`none` / `pseudonymous_id` / `ad_id` / `direct`), **`mcp_exposure`** (`show` / `hash` / `hide`; S-10) |
| `meta.sources` | Connected sources, accounts, status (including token expiry) |
| `meta.streams` | Stream: cursor, last success, restatement window, history depth, backfill progress, schedule |
| `meta.pulls` | Each pull: window, row count, duration, error, warnings, API version |
| `meta.gaps` | Permanent or temporary gaps (source, stream, date, reason); written by the scheduler's daily gap scan into `state.sqlite` `gaps` ([scheduler](../connectors/framework.md#scheduler)) |
| `meta.caveats` | Known limits per source (in natural language, in English): thresholding, latency, restatement |
| `meta.coverage` | Source × app × date range: which data exists for which day (plain counts; not a business metric) |
| `meta.capabilities` | Source × platform × question type: `user_level_join`, `aggregate_only`, `campaign_cohort_ad_revenue`, `ios_user_level_attribution`… → `available` / `restricted` / `observed` / `vendor_modeled` / `unavailable`, effective date, evidence link. Filled automatically from the user's connections and plan detection. |
| `meta.ga4_report_defs` | GA4 report definitions in standard mode (the default set + the ones the agent creates on demand) |
