# ADR-0026: SP-07 result — `as_of` through validity intervals on `hist` versions and `core_as_of` table macros

> Last updated: 2026-10-30 — P0.16 · Status: Accepted · Spike SP-07 ([spikes](../../reference/spikes.md)); builds on [ADR-0022](0022-writer-worker-published-generations.md), [ADR-0025](0025-sp01-generation-publish-and-worker-settings.md)

## Context
`sql_query(as_of => TIMESTAMP)` must answer from `core` as it would have been with only the complete pulls made up to that instant ([hist layer](../../data/hist-layer.md), V-02): replacement rule per scope, precedence by the source's own revision (not `pulled_at`), truncated pulls never visible, empty scopes empty, retracted rows gone. SP-07 asked which mechanism does this best: table macros, schema redirection, or DuckLake. Success criterion: correct results at < 2x the query time of plain `core`. Fallback: manual filter through `hist.*_versions` only.

Harness: `backend/spikes/sp07.py` (`python -m spikes.sp07 load --scale N [--ducklake-days D]`); acceptance suite: `backend/tests/spikes/test_sp07_as_of.py` (runs in `verify:batch`). The synthetic `replace_scope` fact has the demo shape (6 ad accounts x 2 years, account x day scopes, campaign x country rows, DECIMAL money, provenance columns). Each scope is re-pulled daily over a 7-day correction window; some re-downloads return a stale revision (out-of-order), about 1 in 17 pulls is truncated, rows disappear in later revisions and some scopes become empty. Every pull's rows are kept in `hist` (no "unchanged content" dedupe), the worst case for version volume. Queries ran in the locked `READ_ONLY` worker on a published generation (ADR-0025).

Designs compared:
1. **resolve** — table macro that applies the replacement rule at query time (`arg_max` of the precedence over `meta.pull_scopes` with `pulled_at <= ts`, semi-join into the versions).
2. **macro** — the writer derives a validity interval per version while building `hist` (`valid_from` = `pulled_at` of the pull at which the version won its scope, `valid_to` = `pulled_at` of the next winning pull or `'infinity'`; stale versions get none), stores versions sorted by (`valid_to`, `source_date`), and a persisted table macro `core_as_of.ad_daily(ts)` filters `valid_from <= ts AND valid_to > ts`.
3. **redirect** — the same storage behind views in a shadow schema that read `getvariable('mia_as_of')`; the worker runs `SET VARIABLE` before the query and the compiler swaps the schema.
4. **DuckLake** — replay of the pulls into a DuckLake table, one snapshot per pull, mapped from `pulled_at` and read with `AT (VERSION => n)`.

Host: shared 20-core Linux box (load average 9–13 during the runs), DuckDB 2.0.0, worker 512 MB / 2 threads.

## Results

demo x10: 42.9 M version rows, 6.16 M `core` rows, 30,534 pull scopes, generation 560 MB, build 69 s. Median of 7 runs; ratio = as-of time / plain `core` time.

| Query | `core` | resolve (now / -15 d / -365 d) | macro (now / -15 d / -365 d) | redirect (now / -15 d / -365 d) |
|---|---|---|---|---|
| Spend by account x month (full scan) | 0.100 s | 6.2x / 6.0x / 3.2x | 1.03x / 1.05x / 0.55x | 1.04x / 1.03x / 0.57x |
| Installs top countries, 120-day window | 0.006 s | 13.9x / 13.6x / 1.6x | 1.13x / 1.21x / 0.31x | 1.26x / 1.32x / 0.58x |
| One account, one day | 0.005 s | 3.0x / 2.7x / 1.7x | 1.14x / 1.24x / 0.35x | 1.30x / 1.28x / 0.47x |

Rows read by the table scan after zone-map pruning (`SELECT sum(spend)`): `core` 6.16 M; macro 6.20 M (now), 6.27 M (-15 d), 3.32 M (-365 d); resolve reads all 42.9 M versions.

DuckLake (180 days, same campaigns; 1,005 snapshots, replay 76 s, 2,154 Parquet files): results match the macro, but 12.5–14.1x (full scan), 21–26x (window) and 3.6–4.1x (point) of `core`, before any compaction.

Correctness: resolve, macro and redirect return identical rows at now, -15 d and -365 d, and `as_of(newest pull)` equals `core` (x10 and x1). The suite checks every design against an independent Python oracle of the replacement rule at every pull instant and just before, on data containing truncated pulls, stale out-of-order downloads, disappearing rows and empty scopes; a "latest pull wins" interval and a macro without the `valid_to` bound both fail it.

Behaviour found:
1. Table macros and views are copied into the generation by `COPY FROM DATABASE` and run in the locked `READ_ONLY` worker; the worker cannot create new ones.
2. `SET VARIABLE` still works after `lock_configuration = true`, but a query routed to the shadow schema without the variable returns **zero rows without an error**.
3. DuckLake needs its extension downloaded at build time (the worker has autoload/autoinstall off and locked: `LOAD ducklake` fails), a catalog database plus one or more Parquet files per commit, and its snapshot time is the commit time, so `pulled_at` needs a mapping table and a rebuild from raw rewrites every snapshot.

## Decision
- `as_of` uses **validity intervals on `hist.<fact>_versions` read through persisted table macros `core_as_of.<table>(ts)`**. Measured at 0.99–1.24x of `core` (criterion < 2x).
- The warehouse builder derives `valid_from`/`valid_to` deterministically from `meta` pull records while building `hist` (T-04); the unit is the replacement scope for `replace_scope`, the key for `keyed_upsert` and the row for `append` (`valid_to` stays `'infinity'`). The spike measured `replace_scope`; P7.06 adds the other two rules to the same suite and `replacement:test`.
- Versions are stored sorted by (`valid_to`, `source_date`). `core.<table>` equals the versions whose `valid_to` is `'infinity'`.
- The sandbox compiler (P7.06) rewrites every `core.<table>` in an `as_of` query into `core_as_of.<table>(TIMESTAMPTZ '<as_of>')`; the agent never names the macros. No session state.

## Alternatives
- **resolve** (replacement rule at query time): rejected, 3–14x of `core` for recent `as_of` because it reads every version.
- **redirect** (shadow schema + session variable): same storage and speed as the macro, rejected because a missing or leaked variable fails silently (empty or wrong-instant result) and per-query state on a pooled worker connection is one more thing to reset.
- **DuckLake**: rejected, 4–26x slower on this shape, needs a bundled extension, breaks the single-file published generation (ADR-0022/0025) and ties `as_of` to commit time instead of `pulled_at`. The deferred "Time travel with DuckLake" row in `ARCHITECTURE.md` keeps its trigger; it has not fired.
- **Spike fallback** (manual filter through `hist.*_versions` only): not needed.

## Consequences
- `hist.<fact>_versions` gains `valid_from`/`valid_to` columns and a sort order; the catalog documents them (P7.06). A rebuild recomputes them from `meta` and the versions.
- Storage: every pull's rows are kept; at a 7-day window this is about 7x the `core` rows of the fact. Compaction (V-08, `mia compact --versions`) may later drop never-visible versions; intervals of kept versions do not change.
- `core_as_of.*` macros become part of the generation schema and of the sandbox allowlist only through the compiler rewrite.

## Revisit when
- A real store shows an `as_of` query above 2x its `core` time (for example a much longer correction window or many intra-day re-pulls): add a `valid_from` sort key or partition versions by month.
- A DuckDB release changes table macro inlining or zone-map pruning: rerun the acceptance suite (T-06).

## Enforcement
`backend/tests/spikes/test_sp07_as_of.py` (pytest, part of `verify:batch`): oracle match for all three designs, `as_of(newest) == core`, macro in the locked worker, scan within 1.5x of `core`, macro time < 2x `core`, redirect's silent empty result. `replacement:test` keeps the `as_of` case (P0.10).
