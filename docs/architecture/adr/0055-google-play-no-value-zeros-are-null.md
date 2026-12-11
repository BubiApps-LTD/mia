# ADR-0055: Google Play statistics read a no-value 0 as NULL

> Last updated: 2026-12-10 — P15.20 · Status: Accepted · Keeps U-01, U-04 and V-02 ([Google Play](../../connectors/google-play.md), [task](../../product/pilot-leftovers-tasks.md#p1520))

## Context
MIA casts and renames source cells and computes nothing (U-01). In the P14 pilot chat test `daily_average_rating` was 0 on a recent day in `core.play_stats_daily` and `core.store_ratings_daily`, and `total_user_installs` was 0 on every installs line. Both are Google's own cells: older rating files write `NA` for a day without ratings, newer ones write `0`; Google keeps the legacy `Total User Installs` column in the installs files but no longer fills it. A faithful cast turns these into a real-looking 0-star average and a 0 running total, which an agent reads as data. Neither value can be real: a store star average lies in 1 to 5, and a running total of users who still have the app cannot be 0 on a line whose `Active Device Installs` is positive.

## Alternatives (options considered)
- **(A) Read the 0 as NULL in exactly three columns, raw kept as written (chosen).** Pros: the core and hist tables say "no value" the way the catalog already promised for `NA`; raw keeps Google's cell as the audit trail (U-04). Cons: a documented normalization of a source cell, so it is limited to columns where 0 is impossible as a value.
- **(B) Keep the 0 and only add a pitfall.** Rejected: agents act on the value; a 0 average drags any reading of the series and the pitfall would be the only defence.
- **(C) Drop `total_user_installs`.** Rejected: older files may still carry a real total; removing a column breaks saved agent SQL.

## Decision
**Accepted:** (A), the owner default of the P15.20 question.
- In `core.play_stats_daily`, `core.store_ratings_daily`, `hist.play_stats_daily_versions` and `hist.store_ratings_daily_versions`, `daily_average_rating` and `total_average_rating` are `nullif(TRY_CAST(cell AS DECIMAL(38, 9)), 0)`; `total_user_installs` is `nullif(TRY_CAST(cell AS BIGINT), 0)`. `NA` and `''` stay NULL as before.
- Every other 0 (installs, uninstalls, upgrades, events, crashes, ANRs, visitors, acquisitions) stays 0: there 0 is a real count.
- Raw is never changed: `fields_json` keeps Google's `0`, `0.00` or `NA`.
- The catalogs of the four tables carry pitfalls: "Google writes 0 (newer files) or NA (older files) for a day without ratings; both are NULL here." and "Google no longer fills Total User Installs in its installs files (0 in every line): NULL here; use active_device_installs (devices) or the daily user installs and uninstalls."
- MIA's installs header list has no `Total User Uninstalls` column; whether live files carry one is unconfirmed until it is read on the pilot (key names only). If they do, it is added like `total_user_installs`.

## Consequences
- A sentinel normalization needs an ADR and a column-level reason; this ADR is the only one for Google Play statistics.
- The next rebuild applies the rule to every stored pull; nothing is re-downloaded.

## Enforcement
`backend/tests/unit/test_play_stats_daily.py::test_googles_no_value_zeros_are_null` (red before the fix: the 0 cells came back as 0) asserts core and hist values, a real 0 uninstall count kept, the raw cells unchanged and the catalog pitfalls; `warehouse:rebuild`, `catalog:check`, `metrics:guard`.
