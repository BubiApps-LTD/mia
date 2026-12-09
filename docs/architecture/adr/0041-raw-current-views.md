# ADR-0041: A separate `__current` raw layer applies each stream's replacement rule

> Last updated: 2026-12-08 — P14.18 · Status: Accepted · Keeps U-04/V-01 ([ADR-0003](0003-duckdb-parquet-sqlite-storage.md)) and V-02; the P14 default in [chat-readiness-tasks](../../product/chat-readiness-tasks.md#defaults-taken-where-docs-and-adrs-were-silent)

## Context
`raw.<source>__<stream>` is a `UNION ALL BY NAME` over every published pull, which is right for the audit trail (U-04, V-01). The replacement rule each stream declares (`connector.yaml` `replacement`, V-02) was applied only inside individual core models (e.g. the Play `play_winners` CTE of `core.store_installs_daily`). Streams without a core model (Play ratings, crashes, store performance, sales, earnings, subscriptions, cancellations, ASC subscription reports and others) had no layer that applied it: on the pilot `raw.google_play__sales_reports` held three to four generations of one monthly file, a naive `SUM` was about three times too high, and every agent wrote its own latest-pull dedupe.

## Decision
- **Separate views:** `attach_lake` creates `raw.<source>__<stream>__current` next to every raw view whose stream declares a replacement rule. `raw.*` stays the untouched audit trail.
- **One builder:** `mia.warehouse.raw_current.current_sql` writes every such view from the declared rule: `append` keeps every row; `replace_scope` by `[account]` keeps the newest pull per account; by `[account, source_date]` the newest pull per account day among the pulls whose window covers it (an empty pull blanks the day); by `[account, object_name]` the newest generation per object (an empty newer generation blanks the object); by other columns the newest pull per scope value among the pulls holding rows for it; `keyed_upsert` the newest pull's row per account and key. Pulls rank by a row-level revision column when the stream declares one, then `source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC`, read from `raw.published_pulls` (an `unchanged` pull ranks with its own revision and time, V-08).
- **Same columns, same scope:** a `__current` view has exactly its raw view's columns, so the sandbox compiler gives it the same project-scope rule. In a `replace_scope` or `keyed_upsert` view `pull_id`, `pulled_at` and `source_revision` name the winning pull.
- **Models read it:** models that need a stream's current rows read the `__current` view instead of ranking pulls themselves (first `core.store_installs_daily` and `core.store_reviews` for the Play report files), so they cannot drift. `hist` versions models keep reading `raw.*`, which they need for every version. The as-of oracle rebuilds a `__current` view from the cut raw view at each instant.
- Every raw view whose `__current` exists carries the caveat "Rows of superseded pulls are kept; use `<view>__current`".

## Alternatives
- **`raw.*` shows only current rows, plus `raw_all.*` for history:** changes what `raw` means for every existing reader and moves the audit trail to a new schema.
- **Leave deduplication to core models only:** most streams have no core model, and agents read raw.

## Consequences
- An empty pull can blank only a scope it names: an account, an account day or an object. A pull of a row-keyed scope (e.g. `[account, customer_id]`) without rows names no value and blanks nothing.
- The other core models keep their own winner CTEs until they are moved onto the views; `test_core_replace_scope.py` and the as-of oracle keep both paths honest.

## Enforcement
`backend/tests/unit/test_raw_current_views.py` (object, account-day, keyed-upsert and snapshot rules; a view per declared stream with the raw columns and the same compiler rule; `core.store_installs_daily` Play rows equal the view).
