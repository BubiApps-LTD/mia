# ADR-0040: Open months are compacted above a file threshold

> Last updated: 2026-12-07 — P11.77; 2026-12-05 — P11.31 · Status: Accepted · Amends the "closed months only" compaction rule of P1.15 ([storage](../../data/storage.md#retention-and-size), V-08) within [ADR-0003](0003-duckdb-parquet-sqlite-storage.md); keeps V-01/U-04 and [ADR-0026](0026-sp07-as-of-validity-intervals-and-table-macros.md)

## Context
P1.15 merges only months whose last day plus the close window (at least 31 days, P11.30) has passed. Google rewrites the current and the previous month's Play report files daily, and the connector writes one pull, so one file, per new object generation (V-01, V-08). An open month therefore grows by about one file per report object a day for up to two months. Measured on the pilot from the lake `_manifest` pull records (2026-12-05, one bound package, `example.atlantica.vpn`, two daily Play pulls after the 2026-12-03 redeploy): `stats_installs` gained 0 files on 12-04 and 7 on 12-05 (new generations of the seven `202611` breakdown files), `stats_ratings` 0 and 7 (the first `202612` files); objects with more than one generation: 7 of 5,103 and 170 of 6,498. The growth is real but per package: about 7 files a day per bound package per stream, so about 7 × 62 ≈ 430 files per open month for one package and several thousand for 16 packages, past the open-file limits P11.29 hit at 1,500–5,200 files per raw view.

## Decision
- **Open months are compacted when they hold more than `OPEN_MONTH_FILE_THRESHOLD` (64) live files** (`mia.lake.compaction.Compactor`, `open_threshold`). The new `compact=` file replaces the month's earlier compaction file and the newer pull files, as for a closed month, and keeps every row and provenance column.
- **No thinning in open months:** `mia compact --versions` drops never-visible versions only in closed months; an open month's versions can still change.
- It runs where compaction already runs: the daily `lake_maintenance` job under the warehouse refresh lock (P11.30) and `mia compact`. Replaced files are released only when no reader names them (unchanged).
- At or below the threshold an open month stays as written, so a month is rewritten at most once per 64 new files.

## Alternatives
- **Keep the closed-month rule:** the measurement shows daily churn that scales with the bound packages.
- **Merge every open month on every run:** rewrites the whole month daily for one or two new files.
- **Download only changed lines:** the bucket gives whole files; each generation is the source's version (V-01).

## Consequences
- Live files per stream stay at most months + open_months × threshold after maintenance (`perf:bench`): the threshold applies per month partition, and Play keeps two months open (the current and the previous, through the 31-day close window), so a Play stream holds about (months − 2) + 2 × 64 live files, roughly 130 for six months, when both open months sit just under the threshold.
- A pull record of an open month may now point at files a compaction replaced; readers already go through `LakeIndex`, and the writer's `unchanged` baseline already follows compactions.

## Revisit when
- A source writes far more than 64 files a day into one partition (the threshold would be passed between maintenance runs), or open-month rewrites become a measurable share of maintenance time.

## Enforcement
`backend/tests/scenarios/test_scn_lake_maintenance.py::test_an_open_month_of_200_generations_compacts_to_one_file_and_again_later` (200 generations of one object compact to one file; raw, `core.store_installs_daily` and `hist.store_installs_daily_versions` unchanged; a later pull adds one file the next run over the threshold merges again), `backend/tests/unit/test_lake_compaction.py::test_an_open_month_is_merged_only_above_the_file_threshold`, `backend/tests/perf/test_perf_bench.py::test_an_uncompacted_daily_churn_lake_stays_bounded_after_maintenance`.
